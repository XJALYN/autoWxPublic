from unittest.mock import MagicMock, patch

import json
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from backend.api.routes import app
    from backend.database import init_db

    init_db()
    with TestClient(app) as c:
        yield c


def _mock_response(status_code=200, json_data=None, text=""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    resp.text = text or (json.dumps(json_data) if json_data is not None else "")
    return resp


@patch("backend.services.llm._http_client")
def test_model_test_text_ollama_ok(mock_http_client, client):
    mock_client = MagicMock()
    mock_http_client.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = _mock_response(
        200, {"models": [{"name": "qwen2.5:14b"}], "version": "0.5.0"}
    )

    r = client.post(
        "/api/models/test/text",
        json={
            "env": "local",
            "provider": "Ollama",
            "model": "qwen2.5:14b",
            "base_url": "http://127.0.0.1:11434",
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert "Ollama" in data["message"]
    assert "latency_ms" in data


@patch("backend.services.llm._http_client")
def test_model_test_text_ollama_missing_model(mock_http_client, client):
    mock_client = MagicMock()
    mock_http_client.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = _mock_response(200, {"models": [{"name": "llama3.1:8b"}]})

    r = client.post(
        "/api/models/test/text",
        json={"env": "local", "provider": "Ollama", "model": "qwen2.5:14b", "base_url": "http://127.0.0.1:11434"},
    )
    data = r.json()
    assert data["ok"] is False
    assert "未安装" in data["message"]


def test_model_test_cloud_no_api_key(client):
    r = client.post(
        "/api/models/test/text",
        json={"env": "cloud", "provider": "OpenAI", "model": "gpt-4o-mini", "api_key": ""},
    )
    data = r.json()
    assert data["ok"] is True
    assert "Mock" in data["message"]


@patch("backend.services.llm._http_client")
def test_model_test_cloud_openai_ok(mock_http_client, client):
    mock_client = MagicMock()
    mock_http_client.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = _mock_response(200, {"data": [{"id": "gpt-4o-mini"}]})

    r = client.post(
        "/api/models/test/reason",
        json={
            "env": "cloud",
            "provider": "OpenAI",
            "model": "gpt-4o-mini",
            "api_key": "sk-test",
            "base_url": "https://api.openai.com/v1",
        },
    )
    data = r.json()
    assert data["ok"] is True
    assert "连接成功" in data["message"]


@patch("backend.services.llm._http_client")
def test_model_test_cloud_deepseek_ok(mock_http_client, client):
    mock_client = MagicMock()
    mock_http_client.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = _mock_response(
        200,
        {
            "data": [
                {"id": "deepseek-v4-flash"},
                {"id": "deepseek-chat"},
                {"id": "deepseek-reasoner"},
            ]
        },
    )

    r = client.post(
        "/api/models/test/text",
        json={
            "env": "cloud",
            "provider": "DeepSeek",
            "model": "deepseek-chat",
            "api_key": "sk-test",
        },
    )
    data = r.json()
    assert data["ok"] is True
    assert "连接成功" in data["message"]
    mock_client.get.assert_called_once()
    called_url = mock_client.get.call_args[0][0]
    assert called_url == "https://api.deepseek.com/v1/models"


@patch("backend.services.llm._http_client")
def test_model_test_cloud_deepseek_uses_chat_fallback(mock_http_client, client):
    mock_client = MagicMock()
    mock_http_client.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = _mock_response(404, {})
    mock_client.post.return_value = _mock_response(200, {"choices": [{"message": {"content": "pong"}}]})

    r = client.post(
        "/api/models/test/text",
        json={
            "env": "cloud",
            "provider": "deepseek",
            "model": "deepseek-v4-flash",
            "api_key": "sk-test",
        },
    )
    data = r.json()
    assert data["ok"] is True
    mock_client.post.assert_called_once()
    called_url = mock_client.post.call_args[0][0]
    assert called_url == "https://api.deepseek.com/v1/chat/completions"


@patch("backend.services.llm._http_client")
def test_model_test_image_sd_webui_ok(mock_http_client, client):
    mock_client = MagicMock()
    mock_http_client.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = _mock_response(200, {"sd_model_checkpoint": "dreamshaper_8.safetensors"})

    r = client.post(
        "/api/models/test/image",
        json={
            "env": "local",
            "provider": "Stable Diffusion WebUI",
            "model": "dreamshaper_8",
            "base_url": "http://127.0.0.1:7860",
        },
    )
    data = r.json()
    assert data["ok"] is True
    assert "SD WebUI" in data["message"]


def test_model_test_unified_endpoint(client):
    r = client.post("/api/models/test", json={"type": "text", "env": "cloud", "api_key": ""})
    assert r.status_code == 200
    assert r.json()["ok"] is True


@patch("backend.services.llm._http_client")
def test_model_test_ollama_endpoint(mock_http_client, client):
    mock_client = MagicMock()
    mock_http_client.return_value.__enter__.return_value = mock_client
    mock_client.get.side_effect = [
        _mock_response(404),
        _mock_response(200, {"version": "0.5.0", "models": []}),
    ]

    r = client.post("/api/models/test/ollama", json={"base_url": "http://127.0.0.1:11434"})
    data = r.json()
    assert data["ok"] is True


def test_account_test_mock(client):
    r = client.post(
        "/api/accounts",
        json={"name": "测试号", "auth_type": "appid", "app_id": "wx_test", "app_secret": "secret"},
    )
    acc_id = r.json()["id"]

    r = client.post(f"/api/accounts/{acc_id}/test")
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True


def test_account_test_not_found(client):
    r = client.post("/api/accounts/99999/test")
    assert r.status_code == 404


def test_account_test_draft_mock(client):
    r = client.post("/api/accounts/test", json={"auth_type": "appid"})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert "Mock" in data["message"]


def test_account_test_draft_appid_credentials(client):
    r = client.post(
        "/api/accounts/test",
        json={"auth_type": "appid", "app_id": "wx_test", "app_secret": "secret"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert "latency_ms" in data


def test_account_test_draft_cookie_ok(client):
    r = client.post(
        "/api/accounts/test",
        json={"auth_type": "cookie", "cookie": "token=abc123; uuid=xyz"},
    )
    data = r.json()
    assert data["ok"] is True
    assert "Cookie" in data["message"]


def test_account_test_draft_cookie_invalid(client):
    r = client.post("/api/accounts/test", json={"auth_type": "cookie", "cookie": "bad"})
    data = r.json()
    assert data["ok"] is False
    assert "格式" in data["message"]


@patch("backend.wechat_api.wechat_http_client")
def test_account_test_draft_wechat_ok(mock_client_factory, client, monkeypatch):
    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    mock_client = MagicMock()
    mock_client_factory.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = _mock_response(200, {"access_token": "tok", "expires_in": 7200})

    r = client.post(
        "/api/accounts/test",
        json={"auth_type": "appid", "app_id": "wx_real", "app_secret": "real_secret"},
    )
    data = r.json()
    assert data["ok"] is True
    assert data["token_expires_in"] == 7200
    assert "连接成功" in data["message"]


@patch("backend.wechat_api.wechat_http_client")
def test_account_test_draft_wechat_fail(mock_client_factory, client, monkeypatch):
    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    mock_client = MagicMock()
    mock_client_factory.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = _mock_response(200, {"errcode": 40013, "errmsg": "invalid appid"})

    r = client.post(
        "/api/accounts/test",
        json={"auth_type": "appid", "app_id": "wx_bad", "app_secret": "bad"},
    )
    data = r.json()
    assert data["ok"] is False
    assert "验证失败" in data["message"]
