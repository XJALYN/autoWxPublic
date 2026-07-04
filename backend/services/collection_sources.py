import json
from functools import lru_cache
from pathlib import Path
from typing import Any

SOURCES_PATH = Path(__file__).resolve().parent.parent / "data" / "collection_sources.json"


@lru_cache(maxsize=1)
def load_sources() -> dict[str, Any]:
    with open(SOURCES_PATH, encoding="utf-8") as f:
        return json.load(f)


def get_sources_catalog() -> dict[str, Any]:
    data = load_sources()
    total = sum(len(cat.get("sources", [])) for cat in data.get("categories", []))
    return {
        "version": data.get("version", "1.0.0"),
        "categories": data.get("categories", []),
        "total": total,
    }
