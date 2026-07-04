from unittest.mock import patch

from backend.config import IMAGES_DIR
from backend.database import get_config, get_conn, set_config, utc_now
from backend.services.footer_enhance import (
    FooterEnhanceService,
    build_footer_html_block,
    generate_mindmap_outline,
    resolve_footer_config,
)
from backend.services.footer_templates import (
    parse_outline_json,
    render_follow_card_html,
    render_mindmap_html,
)


def test_resolve_footer_config_defaults():
    cfg = resolve_footer_config(None)
    assert cfg.follow_enabled is True
    assert cfg.follow_style == "simple"
    assert cfg.mindmap_enabled is False


def test_resolve_footer_config_profile_override():
    cfg = resolve_footer_config(
        None,
        profile={
            "footer_follow_enabled": False,
            "footer_mindmap_enabled": True,
            "footer_card_style": "business",
        },
    )
    assert cfg.follow_enabled is False
    assert cfg.mindmap_enabled is True
    assert cfg.follow_style == "business"


def test_resolve_footer_config_account_fields():
    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO accounts (name, auth_type, guide_text, account_slogan, created_at, updated_at)
               VALUES (?, 'appid', ?, ?, ?, ?)""",
            ("测试号", "扫码关注获取更多内容", "每日精选", now, now),
        )
        account_id = cur.lastrowid
    cfg = resolve_footer_config(account_id)
    assert cfg.account_name == "测试号"
    assert cfg.guide_text == "扫码关注获取更多内容"
    assert cfg.account_slogan == "每日精选"


def test_generate_mindmap_outline_from_headings():
    content = "<h2>第一部分</h2><p>正文</p><h2>第二部分</h2>"
    outline = generate_mindmap_outline("测试标题", content)
    assert outline["title"] == "测试标题"
    labels = [c["label"] for c in outline["children"]]
    assert "第一部分" in labels
    assert "第二部分" in labels


def test_parse_outline_json():
    raw = '说明文字 {"title":"主题","children":[{"label":"A"}]} 尾部'
    data = parse_outline_json(raw)
    assert data["title"] == "主题"
    assert data["children"][0]["label"] == "A"


def test_render_follow_card_html_contains_account():
    html = render_follow_card_html(
        account_name="AutoWeChat",
        guide_text="欢迎关注",
        style="simple",
    )
    assert "AutoWeChat" in html
    assert "欢迎关注" in html


def test_render_mindmap_html_tree():
    outline = {"title": "核心", "children": [{"label": "要点一"}]}
    html = render_mindmap_html(outline, style="tree", title="核心")
    assert "思维导图总结" in html
    assert "要点一" in html


def test_build_footer_html_block_inline_styles():
    block = build_footer_html_block("/api/covers/footer_test.jpg", "关注引导")
    assert 'style="' in block
    assert "/api/covers/footer_test.jpg" in block


@patch("backend.services.footer_enhance.html_to_image")
def test_footer_enhance_appends_follow_card(mock_html_to_image):
    mock_html_to_image.return_value = (b"\xff\xd8\xff" + b"x" * 100, "Playwright")
    set_config("footer.follow_card_enabled", True)
    set_config("footer.mindmap_enabled", False)

    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO accounts (name, auth_type, created_at, updated_at) VALUES (?, 'appid', ?, ?)""",
            ("Demo", now, now),
        )
        account_id = cur.lastrowid

    svc = FooterEnhanceService()
    result = svc.enhance(
        99,
        "测试文章",
        "<p>正文内容</p>",
        account_id,
    )
    assert result["follow_card_url"]
    assert result["follow_card_url"].startswith("/api/covers/")
    assert result["content"].count("<img") >= 1
    saved = IMAGES_DIR / result["follow_card_url"].split("/api/covers/", 1)[1]
    assert saved.is_file()


@patch("backend.services.footer_enhance.html_to_image")
def test_footer_enhance_skipped_when_disabled(mock_html_to_image):
    set_config("footer.follow_card_enabled", False)
    set_config("footer.mindmap_enabled", False)
    svc = FooterEnhanceService()
    result = svc.enhance(1, "标题", "<p>内容</p>", None)
    assert result["skipped"] is True
    mock_html_to_image.assert_not_called()


@patch("backend.services.footer_enhance._try_llm_outline", return_value=None)
@patch("backend.services.footer_enhance.html_to_image")
def test_footer_mindmap_graceful_fallback(mock_html_to_image, _mock_llm):
    mock_html_to_image.return_value = (b"\xff\xd8\xff" + b"y" * 100, "Playwright")
    set_config("footer.follow_card_enabled", False)
    set_config("footer.mindmap_enabled", True)

    svc = FooterEnhanceService()
    result = svc.enhance(
        100,
        "导图测试",
        "<h2>章节一</h2><p>内容</p>",
        None,
    )
    assert result["mindmap_url"]
    assert result["items"][0]["status"] == "ok"


def test_footer_global_config_keys_seeded():
    assert get_config("footer.follow_card_enabled") is True
    assert get_config("footer.follow_card_style") == "simple"
    assert get_config("footer.mindmap_enabled") is False
    assert get_config("footer.mindmap_style") == "tree"
