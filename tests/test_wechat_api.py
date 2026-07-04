import os
from unittest.mock import MagicMock, patch

import pytest

from backend.database import set_config
from backend.wechat_api import DEFAULT_WECHAT_API_BASE, get_wechat_api_base, wechat_api_url


def test_wechat_api_base_default():
    assert get_wechat_api_base() == DEFAULT_WECHAT_API_BASE


def test_wechat_api_base_from_config():
    set_config("publish.wechat_api_base", "http://proxy.example.com")
    assert get_wechat_api_base() == "http://proxy.example.com"


def test_wechat_api_base_env_overrides_config(monkeypatch):
    set_config("publish.wechat_api_base", "http://proxy.example.com")
    monkeypatch.setenv("WECHAT_API_BASE", "http://env-proxy.example.com")
    assert get_wechat_api_base() == "http://env-proxy.example.com"


def test_wechat_api_base_strips_trailing_slash(monkeypatch):
    monkeypatch.setenv("WECHAT_API_BASE", "http://proxy.example.com/")
    assert get_wechat_api_base() == "http://proxy.example.com"


def test_wechat_api_url():
    set_config("publish.wechat_api_base", "http://api.weixin.linquaner.com")
    assert wechat_api_url("/cgi-bin/token") == "http://api.weixin.linquaner.com/cgi-bin/token"
    assert wechat_api_url("cgi-bin/draft/add") == "http://api.weixin.linquaner.com/cgi-bin/draft/add"


@patch("backend.wechat_api.httpx.Client")
def test_wechat_http_client_disables_system_proxy(mock_client_cls):
    from backend.wechat_api import wechat_http_client

    mock_client_cls.return_value.__enter__.return_value = MagicMock()
    with wechat_http_client(timeout=12.0):
        pass
    mock_client_cls.assert_called_once_with(timeout=12.0, trust_env=False)


@patch("backend.wechat_api.wechat_http_client")
def test_account_test_uses_proxy(mock_client_factory, monkeypatch):
    from backend.api.routes import app
    from backend.database import init_db
    from fastapi.testclient import TestClient

    monkeypatch.delenv("AUTOWECHAT_TEST", raising=False)
    init_db()
    set_config("publish.wechat_api_base", "http://api.weixin.linquaner.com")

    mock_client = MagicMock()
    mock_client_factory.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = MagicMock(
        json=lambda: {"access_token": "tok", "expires_in": 7200},
        text='{"access_token":"tok","expires_in":7200}',
    )

    with TestClient(app) as client:
        r = client.post(
            "/api/accounts",
            json={"name": "代理测试", "auth_type": "appid", "app_id": "wx_test", "app_secret": "secret"},
        )
        acc_id = r.json()["id"]
        r = client.post(f"/api/accounts/{acc_id}/test")
        assert r.status_code == 200
        assert r.json()["ok"] is True

    called_url = mock_client.get.call_args[0][0]
    assert called_url == "http://api.weixin.linquaner.com/cgi-bin/token"
