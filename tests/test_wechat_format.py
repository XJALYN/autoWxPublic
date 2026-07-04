from backend.wechat_format import MARKER, format_wechat_html


def test_format_plain_text():
    html = format_wechat_html("第一段内容。\n\n第二段内容。")
    assert MARKER in html
    assert 'font-size:16px' in html
    assert 'line-height:1.75' in html
    assert 'color:#3f3f3f' in html
    assert "第一段内容。" in html
    assert "第二段内容。" in html


def test_format_markdown_headings_and_list():
    md = """## 小节标题

这是正文段落。

- 要点一
- 要点二

> 引用内容
"""
    html = format_wechat_html(md)
    assert "<h2" in html
    assert "小节标题" in html
    assert "<ul" in html
    assert "要点一" in html
    assert "<blockquote" in html
    assert "#576b95" in html


def test_format_highlight_box():
    html = format_wechat_html("【重点】这是关键结论。")
    assert "#fffbf0" in html
    assert "这是关键结论。" in html


def test_format_idempotent():
    first = format_wechat_html("Hello world")
    second = format_wechat_html(first)
    assert first == second


def test_format_markdown_separator():
    html = format_wechat_html("上文\n\n---\n\n下文")
    assert "<hr" in html
    assert "上文" in html
    assert "下文" in html


def test_format_html_enhances_existing_tags():
    html = format_wechat_html("<p>已有段落</p><h2>标题</h2>")
    assert MARKER in html
    assert 'style="' in html
    assert "已有段落" in html
