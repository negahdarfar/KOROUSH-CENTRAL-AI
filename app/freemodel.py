"""FreeModel catalog access and free-plan model allowlist.

The allowlist mirrors the models listed in FreeModel's published free-plan
documentation. Catalog presence alone is not treated as proof of free access.
"""
from __future__ import annotations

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


async def list_freemodel_models(base_url: str, api_key: str) -> set[str]:
    """Return IDs visible to this FreeModel key without exposing provider data."""
    if not base_url or not api_key:
        raise RuntimeError("FreeModel is not configured")

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=5.0)) as client:
            response = await client.get(
                f"{base_url.rstrip('/')}/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError("Could not retrieve the FreeModel model catalog") from exc

    raw_models = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        raise RuntimeError("FreeModel returned an invalid model catalog")

    return {
        item["id"].strip()
        for item in raw_models
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and item["id"].strip()
    }
