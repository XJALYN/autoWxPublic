from unittest.mock import MagicMock, patch

from backend.config import IMAGES_DIR
from backend.services.cover import CoverService, cover_api_url, resolve_cover_path
from backend.wechat_media import make_thumb_jpeg, resolve_thumb_media_id


def test_cover_template_generation_writes_file():
    svc = CoverService()
    with patch.object(svc, "_generate_html", return_value=(svc._generate_template("x"), "html", "Pillow", "generic")):
        result = svc.generate_for_article(42, "测试文章标题示例")
    assert result["cover_url"].startswith("/api/covers/")
    assert result["source"] == "html"
    path = IMAGES_DIR / result["cover_url"].split("/api/covers/", 1)[1]
    assert path.is_file()
    assert path.stat().st_size > 0


def test_cover_uses_ai_when_method_is_ai():
    svc = CoverService()
    fake_bytes = svc._generate_template("placeholder")
    with patch("backend.services.cover.get_config") as mock_cfg:
        mock_cfg.side_effect = lambda key, default=None: {
            "cover.method": "ai",
            "models.image_enabled": True,
        }.get(key, default)
        with patch.object(svc, "_is_image_configured", return_value=True):
            with patch.object(svc, "_generate_ai", return_value=fake_bytes) as mock_ai:
                result = svc.generate_for_article(7, "AI 封面标题")
    assert result["source"] == "ai"
    mock_ai.assert_called_once_with("AI 封面标题")


def test_cover_falls_back_to_template_when_ai_fails():
    svc = CoverService()
    with patch("backend.services.cover.get_config") as mock_cfg:
        mock_cfg.side_effect = lambda key, default=None: {"cover.method": "ai"}.get(key, default)
        with patch.object(svc, "_should_use_ai", return_value=True):
            with patch.object(svc, "_generate_ai", side_effect=RuntimeError("api down")):
                with patch.object(
                    svc,
                    "_generate_html",
                    return_value=(svc._generate_template("x"), "html", "Pillow", "generic"),
                ):
                    result = svc.generate_for_article(8, "回退标题")
    assert result["source"] == "html"


@patch("backend.services.cover.get_config")
def test_should_use_ai_respects_toggle_and_cloud_config(mock_get_config):
    svc = CoverService()
    base = {
        "models.image_env": "cloud",
        "models.image_provider": "dashscope",
        "models.image_api_key": "sk-test",
        "models.image_model": "wanx2.1-t2i-turbo",
        "models.image_base_url": "",
        "models.image_engine": "",
        "models.text_env": "local",
        "models.text_provider": "",
        "models.text_api_key": "",
    }

    mock_get_config.side_effect = lambda key, default=None: {
        **base,
        "models.image_enabled": False,
    }.get(key, default)
    assert svc._should_use_ai() is False

    mock_get_config.side_effect = lambda key, default=None: {
        **base,
        "models.image_enabled": True,
    }.get(key, default)
    assert svc._should_use_ai() is True


@patch("backend.services.cover._http_client")
def test_dashscope_image_downloads_result_url(mock_http_client):
    svc = CoverService()
    mock_client = MagicMock()
    mock_http_client.return_value.__enter__.return_value = mock_client

    submit_resp = MagicMock()
    submit_resp.status_code = 200
    submit_resp.json.return_value = {"output": {"task_id": "task-1"}}

    task_resp = MagicMock()
    task_resp.status_code = 200
    task_resp.json.return_value = {
        "output": {
            "task_status": "SUCCEEDED",
            "results": [{"url": "https://example.com/cover.png"}],
        }
    }

    img_resp = MagicMock()
    img_resp.content = b"png-bytes"
    img_resp.raise_for_status = MagicMock()

    mock_client.post.return_value = submit_resp
    mock_client.get.side_effect = [task_resp, img_resp]

    data = svc._dashscope_image(
        "https://dashscope.aliyuncs.com/api/v1",
        "sk-test",
        "test prompt",
        "wanx2.1-t2i-turbo",
    )
    assert data == b"png-bytes"


def test_resolve_cover_path_roundtrip():
    filename = "cover_test_roundtrip.jpg"
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    target = IMAGES_DIR / filename
    target.write_bytes(b"fake")
    url = cover_api_url(filename)
    assert resolve_cover_path(url) == target


@patch("backend.wechat_media.upload_cover_thumb", return_value="MEDIA_FROM_COVER")
@patch("backend.wechat_media.load_cover_image_bytes", return_value=(b"jpeg", "image/jpeg"))
def test_resolve_thumb_media_id_prefers_cover_url(mock_load, mock_upload):
    from unittest.mock import MagicMock

    client = MagicMock()
    media_id = resolve_thumb_media_id(client, "token", "纯文本", cover_url="/api/covers/cover_1.jpg")
    assert media_id == "MEDIA_FROM_COVER"
    mock_load.assert_called_once()
    mock_upload.assert_called_once()


def test_cover_template_strips_html_from_title():
    from backend.services.cover_html import _normalize_display_text

    assert _normalize_display_text("<p>纯文本标题</p><br/>") == "纯文本标题"
    svc = CoverService()
    raw = svc._generate_template("<p>纯文本标题</p><br/>")
    assert len(raw) > 0


def test_make_thumb_jpeg_from_template_cover():
    svc = CoverService()
    raw = svc._generate_template("Hello Cover")
    thumb = make_thumb_jpeg(raw)
    assert len(thumb) <= 64 * 1024


def test_cover_html_detect_category():
    from backend.services.cover_html import detect_category, render_cover_html

    assert detect_category("2026 AI 编程趋势", "人工智能与软件开发") == "tech"
    assert detect_category("今日股市行情分析", "基金投资") == "finance"
    assert detect_category("周末美食探店", "旅行攻略") == "life"
    html_doc = render_cover_html("测试标题", summary="摘要内容", category="tech")
    assert "测试标题" in html_doc
    assert "1020px" in html_doc


def test_cover_html_chinese_title_without_html_entities():
    from backend.services.cover_html import (
        _normalize_display_text,
        generate_html_cover,
        render_cover_html,
    )

    title = "测试标题科技资讯"
    assert _normalize_display_text("<p>测试标题科技资讯</p>") == title
    assert _normalize_display_text("&lt;div&gt;测试&lt;/div&gt;") == "测试"
    assert _normalize_display_text("&amp;nbsp;测试&amp;nbsp;") == "测试"
    assert _normalize_display_text("&nbsp;测试&nbsp;") == "测试"
    assert _normalize_display_text("<br/>换行测试") == "换行测试"
    assert _normalize_display_text("**粗体**测试") == "粗体测试"
    assert _normalize_display_text("<p>段落</p><br/>摘要&nbsp;内容") == "段落 摘要 内容"
    assert _normalize_display_text("&NBSP;测试&NBSP;") == "测试"
    assert _normalize_display_text("<![CDATA[<p>x</p>]]>标题") == "x 标题"
    assert _normalize_display_text('</sect…') == "…"

    html_doc = render_cover_html(title, category="tech")
    title_part = html_doc.split('class="title">', 1)[1].split("</div>", 1)[0]
    assert title in title_part
    assert "&lt;" not in title_part
    assert "&nbsp;" not in title_part
    assert 'charset="UTF-8"' in html_doc
    assert "Noto Sans SC" in html_doc

    html_with_tags = render_cover_html(f"<h1>{title}</h1>", category="tech")
    tagged_part = html_with_tags.split('class="title">', 1)[1].split("</div>", 1)[0]
    assert title in tagged_part
    assert "&lt;" not in tagged_part
    assert "&nbsp;" not in tagged_part

    summary_html = render_cover_html(
        title,
        summary="<p>摘要</p><br/>&amp;nbsp;正文&amp;nbsp;",
        category="tech",
    )
    summary_part = summary_html.split("class='summary'>", 1)[1].split("</div>", 1)[0]
    assert "摘要" in summary_part
    assert "正文" in summary_part
    assert "&lt;" not in summary_part
    assert "&nbsp;" not in summary_part
    assert "&amp;" not in summary_part

    result = generate_html_cover(title, category="tech")
    assert result["image_bytes"][:3] == b"\xff\xd8\xff"
    assert result["renderer"] in ("Playwright", "wkhtmltoimage", "Pillow（HTML 回退）")
    assert title in result["html"]


def test_cover_summary_from_truncated_html():
    from backend.services.cover_html import render_cover_html
    from backend.services.workflow import _cover_snippet, _snippet

    content = (
        '<section style="margin-bottom: 20px;"><section style="text-align: center;">'
        '<img src="https://example.com/a.jpg"/></section>'
        "<p>这是一段正文内容，讲述AI编程的趋势。</p></section>"
    )
    bad_summary = _snippet(content)
    good_summary = _cover_snippet(content)

    bad_html = render_cover_html("测试标题", summary=bad_summary, category="tech")
    good_html = render_cover_html("测试标题", summary=good_summary, category="tech")

    bad_part = bad_html.split("class='summary'>", 1)[1].split("</div>", 1)[0]
    good_part = good_html.split("class='summary'>", 1)[1].split("</div>", 1)[0]

    assert "&lt;" not in bad_part
    assert "<" not in bad_part
    assert "sect" not in bad_part.lower()
    assert "这是一段正文内容" in good_part
    assert "&lt;" not in good_part


@patch("backend.services.cover_html.html_to_image")
def test_cover_html_generation_via_service(mock_html_to_image):
    mock_html_to_image.return_value = (b"\xff\xd8\xff" + b"x" * 100, "Pillow（HTML 回退）")
    svc = CoverService()
    with patch("backend.services.cover.get_config") as mock_cfg:
        mock_cfg.side_effect = lambda key, default=None: {"cover.method": "html"}.get(key, default)
        with patch.object(svc, "_generate_html") as mock_gen:
            mock_gen.return_value = (svc._generate_template("HTML Cover"), "html", "Pillow", "tech")
            result = svc.generate_for_article(99, "HTML 封面测试", summary="摘要")
    assert result["source"] == "html"
    assert result["template"] == "tech"
    assert result["cover_url"].startswith("/api/covers/")
