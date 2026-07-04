from unittest.mock import MagicMock, patch

import pytest

from backend.wechat_media import (
    DEFAULT_COVER_JPEG,
    WeChatMediaError,
    extract_image_urls,
    make_thumb_jpeg,
    plain_digest,
    prepare_html_content,
    resolve_thumb_media_id,
    upload_permanent_image,
)


def test_extract_image_urls_html_and_markdown():
    content = '<p>hi</p><img src="https://example.com/a.jpg" alt="a">'
    content += "\n![b](https://example.com/b.png)"
    urls = extract_image_urls(content)
    assert urls == ["https://example.com/a.jpg", "https://example.com/b.png"]


def test_plain_digest_strips_html():
    assert plain_digest("<p>Hello <b>world</b></p>") == "Hello world"


@patch("backend.wechat_media.upload_permanent_image", return_value="MEDIA_DEFAULT")
def test_resolve_thumb_media_id_uses_default_without_images(mock_upload):
    client = MagicMock()
    media_id = resolve_thumb_media_id(client, "token", "纯文本正文")
    assert media_id == "MEDIA_DEFAULT"
    mock_upload.assert_called_once()
    assert mock_upload.call_args[0][2] == DEFAULT_COVER_JPEG


@patch("backend.wechat_media.upload_cover_thumb", return_value="MEDIA_COVER_URL")
@patch("backend.wechat_media.load_cover_image_bytes", return_value=(b"img", "image/jpeg"))
def test_resolve_thumb_media_id_uses_cover_url_first(mock_load, mock_upload):
    client = MagicMock()
    media_id = resolve_thumb_media_id(
        client, "token", "纯文本正文", cover_url="/api/covers/cover_9.jpg"
    )
    assert media_id == "MEDIA_COVER_URL"
    mock_load.assert_called_once()
    mock_upload.assert_called_once()
    assert mock_upload.call_args[0][2] == b"img"


@patch("backend.wechat_media.fetch_image_bytes", return_value=(b"img", "image/jpeg"))
@patch("backend.wechat_media.upload_cover_thumb", return_value="MEDIA_COVER")
def test_resolve_thumb_media_id_from_first_image(mock_upload, mock_fetch):
    client = MagicMock()
    content = '<img src="https://example.com/cover.jpg">'
    media_id = resolve_thumb_media_id(client, "token", content)
    assert media_id == "MEDIA_COVER"
    mock_fetch.assert_called_once()
    mock_upload.assert_called_once()


@patch("backend.wechat_media.upload_content_image", return_value="https://mmbiz.qpic.cn/x")
@patch("backend.wechat_media.fetch_image_bytes", return_value=(b"img", "image/jpeg"))
def test_prepare_html_content_replaces_external_image(mock_fetch, mock_upload):
    client = MagicMock()
    html = prepare_html_content(client, "token", '<img src="https://example.com/pic.jpg">')
    assert "https://mmbiz.qpic.cn/x" in html
    assert "example.com" not in html


def test_make_thumb_jpeg_resizes_to_wechat_ratio():
    from PIL import Image
    import io

    img = Image.new("RGB", (1600, 900), color=(255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    thumb = make_thumb_jpeg(buf.getvalue())
    out = Image.open(io.BytesIO(thumb))
    assert out.size == (900, 383)
    assert len(thumb) <= 64 * 1024


def test_upload_permanent_image_raises_on_api_error():
    client = MagicMock()
    client.post.return_value = MagicMock(
        text='{"errcode":40007,"errmsg":"invalid media_id"}',
        json=lambda: {"errcode": 40007, "errmsg": "invalid media_id"},
    )
    with pytest.raises(WeChatMediaError, match="永久素材上传失败"):
        upload_permanent_image(client, "token", DEFAULT_COVER_JPEG, "cover.jpg", as_thumb=True)
