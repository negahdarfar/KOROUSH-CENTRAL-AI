"""Team-scoped tenant keys with optional stateless HMAC-signed identities.

Stateful mode persists only HMAC-SHA256 digests. Stateless mode keeps identity
claims in the signed bearer token so ephemeral deployments can revalidate keys.
Neither mode replaces the operator ALLOWED_REPOS boundary.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .quota_guard import _db_path


class TenantAuthError(ValueError):
    pass


def _pepper() -> bytes:
    value = os.getenv("TENANT_AUTH_PEPPER", "")
    if len(value) < 32:
        raise RuntimeError("TENANT_AUTH_PEPPER must contain at least 32 characters; tenant authentication is disabled")
    return value.encode("utf-8")


def _stateless_enabled() -> bool:
    configured = os.getenv("TENANT_AUTH_STATELESS")
    if configured is not None:
        return configured.strip().lower() in {"1", "true", "yes", "on"}
    # Railway has ephemeral local storage unless a Volume is attached. Default
    # to portable signed keys there; local/test deployments retain stateful mode.
    return bool(os.getenv("RAILWAY_SERVICE_ID"))


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _stateless_key(*, key_id: str, user_id: str, team_id: str,
                   repositories: list[str], scopes: list[str]) -> str:
    """Create a self-contained key whose signed identity survives ephemeral-disk resets."""
    claims = {
        "v": 1,
        "kid": key_id,
        "uid": user_id,
        "tid": team_id,
        "repos": repositories,
        "scp": scopes,
        "iat": int(datetime.now(timezone.utc).timestamp()),
    }
    payload = _b64url(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    signed = "kor_v1." + payload
    signature = _b64url(hmac.new(_pepper(), signed.encode("ascii"), hashlib.sha256).digest())
    return signed + "." + signature


def _decode_stateless_key(raw_key: str) -> dict[str, Any] | None:
    parts = raw_key.split(".")
    if len(parts) != 3 or parts[0] != "kor_v1":
        return None
    signed = parts[0] + "." + parts[1]
    expected = _b64url(hmac.new(_pepper(), signed.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, parts[2]):
        return None
    try:
        claims = json.loads(_unb64url(parts[1]).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(claims, dict) or claims.get("v") != 1:
        return None
    key_id, user, team = claims.get("kid"), claims.get("uid"), claims.get("tid")
    repos, scopes, issued_at = claims.get("repos"), claims.get("scp"), claims.get("iat")
    if not isinstance(key_id, str) or not re.fullmatch(r"[A-Fa-f0-9-]{36}", key_id):
        return None
    if not isinstance(user, str) or not user or len(user) > 128:
        return None
    if not isinstance(team, str) or not team or len(team) > 128:
        return None
    if not isinstance(repos, list) or not 1 <= len(repos) <= 50 or not all(isinstance(item, str) for item in repos):
        return None
    if not isinstance(scopes, list) or not scopes or not all(isinstance(item, str) for item in scopes):
        return None
    if isinstance(issued_at, bool) or not isinstance(issued_at, int) or issued_at > int(datetime.now(timezone.utc).timestamp()) + 60:
        return None
    repository_pattern = re.compile(
        r"[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?/"
        r"[a-z0-9](?:[a-z0-9._-]{0,98}[a-z0-9])?"
    )
    supported = {"inference:chat", "jobs:enqueue", "jobs:read", "evidence:write", "evidence:read", "registry:read", "events:publish", "events:consume", "events:read"}
    normalized_repos = sorted({item.strip().lower() for item in repos})
    normalized_scopes = sorted(set(scopes))
    if normalized_repos != repos or any(not repository_pattern.fullmatch(item) or item.endswith(".git") for item in repos):
        return None
    if normalized_scopes != scopes or not set(scopes).issubset(supported):
        return None
    return {
        "key_id": key_id,
        "user_id": user,
        "team_id": team,
        "repositories": repos,
        "scopes": scopes,
    }


def _rehydrate_stateless_identity(identity: dict[str, Any], raw_key: str) -> bool:
    """Best-effort runtime registry for job authorization and same-run revocation."""
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for repo in identity["repositories"]:
            row = conn.execute("SELECT team_id FROM tenant_repositories WHERE repository=?", (repo,)).fetchone()
            if row and row["team_id"] != identity["team_id"]:
                conn.rollback()
                return False
            conn.execute("INSERT OR IGNORE INTO tenant_repositories(repository,team_id) VALUES(?,?)",
                         (repo, identity["team_id"]))
        existing = conn.execute("SELECT key_hash,revoked_at FROM tenant_api_keys WHERE key_id=?",
                                (identity["key_id"],)).fetchone()
        if existing and existing["revoked_at"]:
            conn.rollback()
            return False
        if existing and not hmac.compare_digest(existing["key_hash"], _digest(raw_key)):
            conn.rollback()
            return False
        conn.execute(
            """INSERT OR IGNORE INTO tenant_api_keys
            (key_id,key_hash,key_prefix,user_id,team_id,repositories_json,scopes_json)
            VALUES(?,?,?,?,?,?,?)""",
            (identity["key_id"], _digest(raw_key), raw_key[:12], identity["user_id"],
             identity["team_id"], json.dumps(identity["repositories"]), json.dumps(identity["scopes"])),
        )
        conn.commit()
        return True
    finally:
        conn.close()


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tenant_repositories (
            repository TEXT PRIMARY KEY,
            team_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tenant_api_keys (
            key_id TEXT PRIMARY KEY,
            key_hash TEXT NOT NULL UNIQUE,
            key_prefix TEXT NOT NULL,
            user_id TEXT NOT NULL,
            team_id TEXT NOT NULL,
            repositories_json TEXT NOT NULL,
            scopes_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            revoked_at TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tenant_keys_team ON tenant_api_keys(team_id)")
    conn.commit()
    return conn


def _digest(raw_key: str) -> str:
    return hmac.new(_pepper(), raw_key.encode("utf-8"), hashlib.sha256).hexdigest()


def _store_key(identity: dict[str, Any], raw_key: str) -> None:
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for repo in identity["repositories"]:
            row = conn.execute("SELECT team_id FROM tenant_repositories WHERE repository=?", (repo,)).fetchone()
            if row and row["team_id"] != identity["team_id"]:
                raise TenantAuthError(f"Repository {repo} is already assigned to another team")
            conn.execute("INSERT OR IGNORE INTO tenant_repositories(repository,team_id) VALUES(?,?)",
                         (repo, identity["team_id"]))
        conn.execute(
            """INSERT INTO tenant_api_keys
            (key_id,key_hash,key_prefix,user_id,team_id,repositories_json,scopes_json)
            VALUES(?,?,?,?,?,?,?)""",
            (identity["key_id"], _digest(raw_key), raw_key[:12], identity["user_id"],
             identity["team_id"], json.dumps(identity["repositories"]), json.dumps(identity["scopes"])),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_tenant_key(*, user_id: str, team_id: str, repositories: list[str],
                      scopes: list[str] | None = None) -> dict[str, Any]:
    user = user_id.strip()
    team = team_id.strip().lower()
    repos = sorted({item.strip().lower() for item in repositories if isinstance(item, str) and item.strip()})
    allowed_scopes = sorted(set(scopes or ["inference:chat"]))
    if not user or len(user) > 128 or not team or len(team) > 128:
        raise TenantAuthError("user_id and team_id are required and must be at most 128 characters")
    if not repos:
        raise TenantAuthError("At least one approved repository is required")
    # Match GitHub's owner/repository path shape rather than merely counting
    # slashes. This rejects whitespace, URL paths, control characters and
    # malformed identities before they become tenant authorization boundaries.
    repository_pattern = re.compile(
        r"[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?/"
        r"[a-z0-9](?:[a-z0-9._-]{0,98}[a-z0-9])?"
    )
    for repo in repos:
        if not repository_pattern.fullmatch(repo) or repo.endswith(".git"):
            raise TenantAuthError("Repositories must use valid exact GitHub owner/repository identities")
    supported = {"inference:chat", "jobs:enqueue", "jobs:read", "evidence:write", "evidence:read", "registry:read", "events:publish", "events:consume", "events:read"}
    if not allowed_scopes or not set(allowed_scopes).issubset(supported):
        raise TenantAuthError("Unsupported or empty tenant scope")
    pepper = _pepper()
    del pepper  # validate configuration before creating any credential
    key_id = str(uuid.uuid4())
    raw_key = (
        _stateless_key(key_id=key_id, user_id=user, team_id=team, repositories=repos, scopes=allowed_scopes)
        if _stateless_enabled() else "kor_" + secrets.token_urlsafe(32)
    )
    identity = {
        "key_id": key_id,
        "user_id": user,
        "team_id": team,
        "repositories": repos,
        "scopes": allowed_scopes,
    }
    try:
        _store_key(identity, raw_key)
    except (sqlite3.Error, OSError):
        if not _stateless_enabled():
            raise
    return {
        "key_id": key_id,
        "api_key": raw_key,
        "key_prefix": raw_key[:12],
        "user_id": user,
        "team_id": team,
        "repositories": repos,
        "scopes": allowed_scopes,
        "warning": "This secret is shown once. Store it securely; it cannot be retrieved later.",
    }


def authenticate_tenant_key(raw_key: str | None) -> dict[str, Any] | None:
    if not isinstance(raw_key, str) or not raw_key.startswith("kor_") or len(raw_key) > 4096:
        return None
    if _stateless_enabled():
        identity = _decode_stateless_key(raw_key)
        if not identity:
            return None
        try:
            if not _rehydrate_stateless_identity(identity, raw_key):
                return None
        except (sqlite3.Error, OSError):
            # Chat inference can still authenticate without a writable disk.
            # SQLite-backed jobs and usage accounting remain best-effort.
            pass
        return identity
    digest = _digest(raw_key)
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM tenant_api_keys WHERE key_hash=? AND revoked_at IS NULL",
            (digest,),
        ).fetchone()
        if not row or not hmac.compare_digest(row["key_hash"], digest):
            return None
        return {
            "key_id": row["key_id"],
            "user_id": row["user_id"],
            "team_id": row["team_id"],
            "repositories": json.loads(row["repositories_json"]),
            "scopes": json.loads(row["scopes_json"]),
        }
    finally:
        conn.close()


def revoke_tenant_key(key_id: str) -> bool:
    conn = _connect()
    try:
        cursor = conn.execute(
            "UPDATE tenant_api_keys SET revoked_at=CURRENT_TIMESTAMP WHERE key_id=? AND revoked_at IS NULL",
            (key_id,),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def list_tenant_keys(team_id: str | None = None) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        if team_id:
            rows = conn.execute(
                "SELECT key_id,key_prefix,user_id,team_id,repositories_json,scopes_json,created_at,revoked_at "
                "FROM tenant_api_keys WHERE team_id=? ORDER BY created_at DESC",
                (team_id.strip().lower(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT key_id,key_prefix,user_id,team_id,repositories_json,scopes_json,created_at,revoked_at "
                "FROM tenant_api_keys ORDER BY created_at DESC"
            ).fetchall()
        return [{
            "key_id": row["key_id"], "key_prefix": row["key_prefix"],
            "user_id": row["user_id"], "team_id": row["team_id"],
            "repositories": json.loads(row["repositories_json"]),
            "scopes": json.loads(row["scopes_json"]),
            "created_at": row["created_at"], "revoked": bool(row["revoked_at"]),
        } for row in rows]
    finally:
        conn.close()


def authorize_tenant_inference(raw_key: str | None, repository: str | None) -> dict[str, Any]:
    identity = authenticate_tenant_key(raw_key)
    if not identity:
        raise TenantAuthError("Invalid or revoked tenant API key")
    if "inference:chat" not in identity["scopes"]:
        raise TenantAuthError("Tenant API key does not have inference:chat scope")
    repo = (repository or "").strip().lower()
    if not repo or repo not in identity["repositories"]:
        raise TenantAuthError("Repository is not assigned to this user/team API key")
    return identity


def authorize_job_execution(
    key_id: str | None, repository: str | None, team_id: str | None,
    job_type: str | None = None,
) -> bool:
    """Revalidate tenant identity and job-specific scopes immediately before execution."""
    if not key_id or not repository or not team_id:
        return False
    repo = repository.strip().lower()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT team_id,repositories_json,scopes_json FROM tenant_api_keys "
            "WHERE key_id=? AND revoked_at IS NULL", (key_id,)
        ).fetchone()
        if not row or row["team_id"] != team_id:
            return False
        scopes = set(json.loads(row["scopes_json"]))
        if repo not in json.loads(row["repositories_json"]) or "jobs:enqueue" not in scopes:
            return False
        if job_type in {"chat.completion", "agent.execute", "agent.workflow"} and "inference:chat" not in scopes:
            return False
        return True
    finally:
        conn.close()
