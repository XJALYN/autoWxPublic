import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "model_catalog.json"


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    with open(CATALOG_PATH, encoding="utf-8") as f:
        return json.load(f)


def get_catalog() -> dict[str, Any]:
    return load_catalog()


def list_providers(category: str, env: str) -> list[dict[str, Any]]:
    catalog = load_catalog()
    section = catalog.get(category, {})
    return section.get(env, [])


def find_provider(category: str, env: str, provider_id: str) -> Optional[dict[str, Any]]:
    for provider in list_providers(category, env):
        if provider["id"] == provider_id:
            return provider
    return None


def normalize_openai_base_url(base_url: str) -> str:
    """Normalize OpenAI-compatible API base URL to the /v1 prefix used by callers."""
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return "https://api.openai.com/v1"
    if "api.deepseek.com" in base:
        base = "https://api.deepseek.com"
    if not base.endswith("/v1"):
        base = f"{base}/v1"
    return base


def resolve_endpoint(category: str, env: str, provider_id: str) -> Optional[dict[str, Any]]:
    """Return api_type, base_url/default_url for a provider."""
    provider = find_provider(category, env, provider_id)
    if not provider:
        return None
    url = provider.get("base_url") or provider.get("default_url")
    if provider_id == "deepseek" and url:
        url = "https://api.deepseek.com"
    return {
        "api_type": provider.get("api_type", "openai_compatible"),
        "url": url,
        "provider": provider,
    }


def count_providers() -> dict[str, int]:
    catalog = load_catalog()
    counts: dict[str, set[str]] = {}
    for category in ("text", "reasoning", "image"):
        ids: set[str] = set()
        for env in ("cloud", "local"):
            for p in catalog.get(category, {}).get(env, []):
                ids.add(p["id"])
        counts[category] = len(ids)
    all_ids: set[str] = set()
    for category in ("text", "reasoning", "image"):
        for env in ("cloud", "local"):
            for p in catalog.get(category, {}).get(env, []):
                all_ids.add(p["id"])
    counts["unique_total"] = len(all_ids)
    return counts
