from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from backend.api.routes import app
    from backend.database import init_db

    init_db()
    with TestClient(app) as c:
        yield c


def _mock_response(status_code=200, text="<rss><channel><title>Test</title><item><title>A</title></item></channel></rss>"):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        resp.raise_for_status.side_effect = Exception(f"HTTP {status_code}")
    return resp


def test_collect_rss_empty(client):
    r = client.post("/api/collect/test/rss", json={"feeds": []})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False
    assert "未配置" in data["message"]


def test_collect_rss_mock_mode(client):
    r = client.post("/api/collect/test/rss", json={"feeds": ["https://example.com/feed.xml"]})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["detail"] == "mock"
    assert len(data["results"]) == 1


@patch("backend.services.collector.CollectorService._http_get")
def test_collect_rss_live_ok(mock_get, client, monkeypatch):
    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    mock_get.return_value = _mock_response(
        text='<?xml version="1.0"?><rss><channel><title>Live</title><item><title>One</title></item></channel></rss>'
    )

    r = client.post("/api/collect/test/rss", json={"feeds": ["https://example.com/feed.xml"]})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["results"][0]["ok"] is True
    assert "1 条" in data["results"][0]["detail"]


def test_collect_crawl_empty(client):
    r = client.post("/api/collect/test/crawl", json={"urls": [], "wewe_rss_enabled": False})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False


def test_collect_crawl_mock_mode(client):
    r = client.post(
        "/api/collect/test/crawl",
        json={"urls": ["https://example.com"], "wewe_rss_enabled": True},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert len(data["results"]) == 2


@patch("backend.services.collector.CollectorService._fetch_page_html")
def test_collect_crawl_live_ok(mock_fetch, client, monkeypatch):
    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    mock_fetch.return_value = "<html><head><title>Example</title></head><body>Hello</body></html>"

    r = client.post(
        "/api/collect/test/crawl",
        json={"urls": ["https://example.com"], "playwright_enabled": False},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["results"][0]["title"] == "Example"
    assert "HTTP" in data["results"][0]["detail"]


@patch("backend.services.collector.CollectorService._http_get")
def test_collect_wewe_rss_base_ping(mock_get, client, monkeypatch):
    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    mock_get.return_value = _mock_response(text="ok")

    r = client.post(
        "/api/collect/test/crawl",
        json={"urls": [], "wewe_rss_enabled": True, "wewe_rss_base": "http://127.0.0.1:4000"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["results"][0]["title"] == "wewe-rss"
