from backend.crypto_util import decrypt_text, encrypt_text
from backend.database import get_all_config, get_config, set_config


def test_encryption_roundtrip():
    plain = "super-secret-app-secret"
    enc = encrypt_text(plain)
    assert enc != plain
    assert decrypt_text(enc) == plain


def test_config_persistence():
    set_config("collect.rss_enabled", False)
    assert get_config("collect.rss_enabled") is False
    all_cfg = get_all_config()
    assert "collect.rss_enabled" in all_cfg


def test_default_config_seeded():
    feeds = get_config("collect.rss_feeds")
    assert isinstance(feeds, list)
    assert len(feeds) >= 1
