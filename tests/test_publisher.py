from unittest.mock import MagicMock, patch

from backend.services.publisher import PublisherService
from backend.wechat_media import WeChatMediaError


@patch("backend.services.publisher.wechat_http_client")
@patch("backend.wechat_media.resolve_thumb_media_id", return_value="THUMB_ID")
@patch("backend.wechat_media.prepare_html_content", return_value="<p>body</p>")
def test_wechat_publish_includes_thumb_media_id(mock_prepare, mock_thumb, mock_client_factory):
    mock_client = MagicMock()
    mock_client_factory.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = MagicMock(
        text='{"access_token":"tok"}',
        json=lambda: {"access_token": "tok"},
    )
    mock_client.post.return_value = MagicMock(
        text='{"media_id":"draft_123"}',
        json=lambda: {"media_id": "draft_123"},
    )

    account = {
        "name": "测试号",
        "app_id": "wx_test",
        "app_secret_enc": "",
        "auth_type": "appid",
    }
    with patch("backend.services.publisher.WECHAT_APP_SECRET", "secret"):
        result = PublisherService()._wechat_api_publish(
            account, "标题", "正文", "draft", cover_url="/api/covers/cover_1.jpg"
        )

    assert result["status"] == "draft"
    assert result["draft_id"] == "draft_123"
    assert result["mock"] is False
    assert result["cover_url"] == "/api/covers/cover_1.jpg"

    payload = mock_client.post.call_args[1]["json"]["articles"][0]
    assert payload["thumb_media_id"] == "THUMB_ID"
    assert payload["content"] == "<p>body</p>"
    mock_thumb.assert_called_once()
    assert mock_thumb.call_args[0][2] == "正文"
    assert mock_thumb.call_args[1]["cover_url"] == "/api/covers/cover_1.jpg"
    mock_prepare.assert_called_once()


@patch("backend.services.publisher.wechat_http_client")
@patch("backend.wechat_media.resolve_thumb_media_id", side_effect=WeChatMediaError("upload fail"))
def test_wechat_publish_returns_failed_on_thumb_error(mock_thumb, mock_client_factory):
    mock_client = MagicMock()
    mock_client_factory.return_value.__enter__.return_value = mock_client
    mock_client.get.return_value = MagicMock(
        text='{"access_token":"tok"}',
        json=lambda: {"access_token": "tok"},
    )

    account = {"name": "测试号", "app_id": "wx_test", "app_secret_enc": "", "auth_type": "appid"}
    with patch("backend.services.publisher.WECHAT_APP_SECRET", "secret"):
        result = PublisherService()._wechat_api_publish(account, "标题", "正文", "draft")

    assert result["status"] == "failed"
    assert result["mock"] is False
    assert "upload fail" in result["error"]


def test_mock_publish_status_is_mock():
    account = {"name": "测试号", "app_id": "", "auth_type": "appid"}
    result = PublisherService()._mock_publish(account, "标题", "正文", "draft")
    assert result["status"] == "mock"
    assert result["mock"] is True
