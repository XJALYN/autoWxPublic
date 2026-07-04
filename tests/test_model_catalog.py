from backend.services.model_catalog import (
    find_provider,
    get_catalog,
    normalize_openai_base_url,
    resolve_endpoint,
)


def test_normalize_openai_base_url_deepseek():
    assert normalize_openai_base_url("https://api.deepseek.com") == "https://api.deepseek.com/v1"
    assert normalize_openai_base_url("https://api.deepseek.com/v1") == "https://api.deepseek.com/v1"
    assert normalize_openai_base_url("https://api.deepseek.com/v1/") == "https://api.deepseek.com/v1"


def test_resolve_endpoint_deepseek_text():
    endpoint = resolve_endpoint("text", "cloud", "deepseek")
    assert endpoint is not None
    assert endpoint["url"] == "https://api.deepseek.com"
    assert endpoint["api_type"] == "openai_compatible"


def test_resolve_endpoint_deepseek_reasoning():
    endpoint = resolve_endpoint("reasoning", "cloud", "deepseek")
    assert endpoint is not None
    assert endpoint["url"] == "https://api.deepseek.com"


def test_deepseek_text_models_complete():
    provider = find_provider("text", "cloud", "deepseek")
    assert provider is not None
    model_ids = {m["id"] for m in provider["models"]}
    assert {
        "deepseek-v4-flash",
        "deepseek-v4-pro",
        "deepseek-chat",
        "deepseek-reasoner",
        "deepseek-coder",
    }.issubset(model_ids)


def test_deepseek_reasoning_models_complete():
    provider = find_provider("reasoning", "cloud", "deepseek")
    assert provider is not None
    model_ids = {m["id"] for m in provider["models"]}
    assert "deepseek-reasoner" in model_ids
    assert "deepseek-v4-flash" in model_ids
    assert len(model_ids) >= 5


def test_catalog_static_fallback_synced():
    catalog = get_catalog()
    text_deepseek = find_provider("text", "cloud", "deepseek")
    assert text_deepseek["base_url"] == "https://api.deepseek.com"
