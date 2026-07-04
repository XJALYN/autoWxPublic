import pytest

from backend.database import init_db, set_config
from backend.services.collector import CollectorService


@pytest.fixture
def collector_db(monkeypatch):
    monkeypatch.setenv("AUTOWECHAT_DATA_DIR", "/tmp/autowechat-test-collector")
    init_db()
    yield


def test_collect_requires_enabled_source(collector_db, monkeypatch):
    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    set_config("collect.rss_enabled", False)
    set_config("collect.crawl_enabled", False)

    articles = CollectorService().collect()
    assert len(articles) == 0


def test_collect_no_mock_when_rss_enabled_but_empty(collector_db, monkeypatch):
    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    set_config("collect.rss_enabled", True)
    set_config("collect.crawl_enabled", False)
    set_config("collect.rss_feeds", [])

    articles = CollectorService().collect()
    assert len(articles) == 0


def test_crawl_urls_from_config(collector_db, monkeypatch):
    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    set_config("collect.rss_enabled", False)
    set_config("collect.crawl_enabled", True)
    set_config("collect.crawl_urls", ["http://example.com"])

    svc = CollectorService()
    monkeypatch.setattr(
        svc,
        "_fetch_page_html",
        lambda url: "<html><head><title>Example</title></head><body><article>Hello crawl</article></body></html>",
    )
    articles = svc.collect()
    assert articles
    assert articles[0].source == "网页爬虫"
    assert articles[0].title == "Example"


def test_test_mode_skips_network(collector_db, monkeypatch):
    monkeypatch.setenv("AUTOWECHAT_TEST", "1")
    set_config("collect.rss_enabled", True)
    articles = CollectorService().collect()
    assert len(articles) == 1
    assert articles[0].source == "Mock · Local"


def test_probe_rss_uses_http_client(collector_db, monkeypatch):
    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    svc = CollectorService()
    calls: list[str] = []

    def fake_get(url: str, timeout: float = 30.0):
        calls.append(url)

        class Resp:
            status_code = 200
            text = """<?xml version="1.0"?><rss><channel><title>T</title>
            <item><title>One</title><link>http://x</link><description>hi</description></item>
            </channel></rss>"""

            def raise_for_status(self):
                return None

        return Resp()

    monkeypatch.setattr(svc, "_http_get", fake_get)
    info = svc._probe_rss_feed("https://example.com/feed.xml")
    assert info["entry_count"] == 1
    assert calls == ["https://example.com/feed.xml"]
