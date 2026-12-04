"""FreeModel catalog access and free-plan model metadata.

The live catalog controls which IDs this account may request. FreeModel itself
enforces whether the account has free or prepaid plan tokens for each model.
"""
from __future__ import annotations

import time

import httpx

FREE_PLAN_MODEL_IDS = frozenset({
    "claude-haiku-5.5",
    "gpt-6-luna",
    "gpt-6.2-astra",
    "grok-4.7",
    "glm-5.3-flash",
    "deepseek-v4.1-flash-1017",
})
DEFAULT_FREE_PLAN_MODEL = "claude-haiku-5.5"
_CATALOG_TTL_SECONDS = 60
_catalog_cache: dict = {"base_url": "", "expires_at": 0.0, "models": []}


async def list_freemodel_models(base_url: str, api_key: str, *, refresh: bool = False) -> list[dict]:
    """Return a normalized account catalog; never return credentials or raw payloads."""
    if not base_url or not api_key:
        raise RuntimeError("FreeModel is not configured")

    normalized_url = base_url.rstrip("/")
    now = time.monotonic()
    if (
        not refresh
        and _catalog_cache["base_url"] == normalized_url
        and now < _catalog_cache["expires_at"]
    ):
        return [dict(item) for item in _catalog_cache["models"]]

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=5.0)) as client:
            response = await client.get(
                f"{normalized_url}/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            response.raise_for_status()
            payload = response.json()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 403:
            raise RuntimeError("FreeModel catalog access requires the models:read API-key scope") from exc
        if exc.response.status_code == 401:
            raise RuntimeError("FreeModel rejected the API key; verify that it is active") from exc
        raise RuntimeError(f"FreeModel catalog request failed with HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError("Could not retrieve the FreeModel model catalog") from exc

    raw_models = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        raise RuntimeError("FreeModel returned an invalid model catalog")

    models = []
    seen = set()
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id.strip() or model_id in seen:
            continue
        seen.add(model_id)
        normalized = {"id": model_id, "name": str(item.get("name") or model_id)[:200]}
        model_type = item.get("type")
        if isinstance(model_type, str):
            normalized["type"] = model_type[:40]
        for field in ("context_window", "max_input_tokens", "max_output_tokens"):
            value = item.get(field)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                normalized[field] = value
        capabilities = item.get("capabilities")
        if isinstance(capabilities, list):
            normalized["capabilities"] = [
                str(value)[:80] for value in capabilities[:40] if isinstance(value, (str, int, float))
            ]
        pricing = item.get("pricing")
        if isinstance(pricing, dict):
            safe_pricing = {}
            for field in ("input_per_1k", "output_per_1k", "prompt", "completion"):
                value = pricing.get(field)
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                    safe_pricing[field] = value
            if safe_pricing:
                normalized["pricing"] = safe_pricing
        models.append(normalized)

    if not models:
        raise RuntimeError("FreeModel returned an empty model catalog")

    _catalog_cache.update({
        "base_url": normalized_url,
        "expires_at": now + _CATALOG_TTL_SECONDS,
        "models": models,
    })
    return [dict(item) for item in models]
