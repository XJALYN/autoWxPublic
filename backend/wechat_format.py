"""WeChat official account article HTML formatting with inline styles."""

from __future__ import annotations

import re
from html import escape, unescape

from bs4 import BeautifulSoup, NavigableString, Tag

MARKER = 'data-wechat-formatted="1"'

# Professional WeChat typography palette
_COLOR_TEXT = "#3f3f3f"
_COLOR_MUTED = "#595959"
_COLOR_HEADING = "#576b95"
_COLOR_STRONG = "#2c2c2c"
_COLOR_LINK = "#576b95"
_COLOR_QUOTE_BORDER = "#576b95"
_COLOR_QUOTE_BG = "#f7f8fa"
_COLOR_HIGHLIGHT_BG = "#fffbf0"
_COLOR_HIGHLIGHT_BORDER = "#f0ad4e"
_COLOR_SEPARATOR = "#e7e7eb"
_COLOR_CODE_BG = "#f5f5f5"

_FONT = (
    '-apple-system,BlinkMacSystemFont,"Helvetica Neue","PingFang SC",'
    '"Hiragino Sans GB","Microsoft YaHei",sans-serif'
)

SECTION_STYLE = f"max-width:100%;margin:0;padding:0;font-family:{_FONT};word-wrap:break-word;"
P_STYLE = (
    f"margin:0 0 1.2em;font-size:16px;line-height:1.75;color:{_COLOR_TEXT};"
    "letter-spacing:0.5px;text-align:justify;"
)
H2_STYLE = (
    f"margin:1.8em 0 0.8em;padding:0 0 0.5em;font-size:18px;font-weight:bold;"
    f"color:{_COLOR_HEADING};line-height:1.4;border-bottom:2px solid {_COLOR_HEADING};"
)
H3_STYLE = (
    f"margin:1.5em 0 0.6em;padding-left:10px;font-size:17px;font-weight:bold;"
    f"color:{_COLOR_HEADING};line-height:1.4;border-left:4px solid {_COLOR_HEADING};"
)
H4_STYLE = (
    f"margin:1.2em 0 0.5em;font-size:16px;font-weight:bold;color:{_COLOR_HEADING};line-height:1.4;"
)
BLOCKQUOTE_STYLE = (
    f"margin:1.2em 0;padding:12px 16px;border-left:4px solid {_COLOR_QUOTE_BORDER};"
    f"background:{_COLOR_QUOTE_BG};color:{_COLOR_MUTED};font-size:15px;line-height:1.7;"
)
HIGHLIGHT_STYLE = (
    f"margin:1.2em 0;padding:14px 16px;background:{_COLOR_HIGHLIGHT_BG};"
    f"border-left:4px solid {_COLOR_HIGHLIGHT_BORDER};border-radius:0 6px 6px 0;"
    f"color:{_COLOR_TEXT};font-size:15px;line-height:1.75;"
)
HR_STYLE = (
    f"margin:24px auto;border:none;height:1px;background:{_COLOR_SEPARATOR};"
    "max-width:60%;"
)
IMG_STYLE = "display:block;max-width:100%;height:auto;margin:16px auto;border-radius:6px;"
UL_STYLE = f"margin:0 0 1.2em;padding-left:1.4em;color:{_COLOR_TEXT};font-size:16px;line-height:1.75;"
OL_STYLE = UL_STYLE
LI_STYLE = "margin:0.35em 0;line-height:1.75;"
STRONG_STYLE = f"color:{_COLOR_STRONG};font-weight:bold;"
EM_STYLE = "font-style:italic;color:#555;"
A_STYLE = f"color:{_COLOR_LINK};text-decoration:none;border-bottom:1px dotted {_COLOR_LINK};"
CODE_STYLE = (
    f"background:{_COLOR_CODE_BG};padding:2px 6px;border-radius:3px;"
    "font-size:14px;font-family:Menlo,Consolas,monospace;"
)
PRE_STYLE = (
    f"margin:1.2em 0;padding:12px 16px;background:{_COLOR_CODE_BG};border-radius:6px;"
    "overflow-x:auto;font-size:14px;line-height:1.6;"
)

_TAG_STYLES: dict[str, str] = {
    "p": P_STYLE,
    "h2": H2_STYLE,
    "h3": H3_STYLE,
    "h4": H4_STYLE,
    "blockquote": BLOCKQUOTE_STYLE,
    "ul": UL_STYLE,
    "ol": OL_STYLE,
    "li": LI_STYLE,
    "strong": STRONG_STYLE,
    "b": STRONG_STYLE,
    "em": EM_STYLE,
    "i": EM_STYLE,
    "a": A_STYLE,
    "img": IMG_STYLE,
    "hr": HR_STYLE,
    "code": CODE_STYLE,
    "pre": PRE_STYLE,
}

_HTML_TAG_RE = re.compile(r"<\s*(html|body|div|p|h[1-6]|section|article|span|ul|ol|li|br|strong|em|a|img|blockquote|pre|code)\b", re.I)
_MD_HEADING_RE = re.compile(r"^#{1,4}\s+")
_MD_LIST_RE = re.compile(r"^(\s*[-*+]|\s*\d+\.)\s+")
_MD_BLOCKQUOTE_RE = re.compile(r"^>\s?")
_MD_HR_RE = re.compile(r"^(-{3,}|\*{3,}|_{3,})\s*$")
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_MD_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)|(?<!_)_(?!_)(.+?)(?<!_)_(?!_)")
_MD_CODE_RE = re.compile(r"`([^`]+)`")
_HIGHLIGHT_PREFIX_RE = re.compile(r"^(?:【(?:重点|要点|提示|总结)】|(?:\[)?(?:TIP|NOTE|重点)(?:\])?[:：]\s*)", re.I)


def _looks_like_html(content: str) -> bool:
    return bool(_HTML_TAG_RE.search(content))


def _looks_like_markdown(content: str) -> bool:
    if _looks_like_html(content):
        return False
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if (
            _MD_HEADING_RE.match(stripped)
            or _MD_BLOCKQUOTE_RE.match(stripped)
            or _MD_LIST_RE.match(stripped)
            or _MD_HR_RE.match(stripped)
            or _MD_IMAGE_RE.search(stripped)
            or _MD_LINK_RE.search(stripped)
            or "**" in stripped
            or "`" in stripped
        ):
            return True
    return False


def _merge_style(existing: str, style: str) -> str:
    existing = (existing or "").strip().rstrip(";")
    if not existing:
        return style
    if "font-size:16px" in existing and "font-size:16px" in style and existing.count("font-size") >= 1:
        return existing
    return f"{existing};{style}" if existing else style


def _apply_inline_styles(soup: BeautifulSoup) -> None:
    for tag_name, style in _TAG_STYLES.items():
        for tag in soup.find_all(tag_name):
            if not isinstance(tag, Tag):
                continue
            tag["style"] = _merge_style(tag.get("style", ""), style)

    for h1 in soup.find_all("h1"):
        h1.name = "h2"
        h1["style"] = _merge_style(h1.get("style", ""), H2_STYLE)

    for tag in soup.find_all(["section", "article", "div"]):
        if not isinstance(tag, Tag):
            continue
        if tag.get(MARKER.split("=")[0]) == "1":
            continue
        if tag.name in ("section", "article") and tag.get("style"):
            continue
        if tag.name == "div" and not tag.find(["p", "h2", "h3", "ul", "ol", "blockquote", "img"]):
            continue

    for blockquote in soup.find_all("blockquote"):
        text = blockquote.get_text(strip=True)
        if _HIGHLIGHT_PREFIX_RE.match(text):
            blockquote.name = "div"
            blockquote["style"] = HIGHLIGHT_STYLE
            inner = _HIGHLIGHT_PREFIX_RE.sub("", text, count=1).strip()
            blockquote.clear()
            blockquote.append(BeautifulSoup(f"<p style='{P_STYLE}'>{escape(inner)}</p>", "html.parser"))

    for img in soup.find_all("img"):
        if not img.get("style"):
            img["style"] = IMG_STYLE


def _inline_markdown(text: str) -> str:
    text = escape(text)
    text = _MD_IMAGE_RE.sub(
        lambda m: f'<img src="{escape(m.group(2), quote=True)}" alt="{escape(m.group(1))}" style="{IMG_STYLE}" />',
        text,
    )
    text = _MD_LINK_RE.sub(
        lambda m: f'<a href="{escape(m.group(2), quote=True)}" style="{A_STYLE}">{escape(m.group(1))}</a>',
        text,
    )
    text = _MD_BOLD_RE.sub(lambda m: f'<strong style="{STRONG_STYLE}">{m.group(1) or m.group(2)}</strong>', text)
    text = _MD_CODE_RE.sub(lambda m: f'<code style="{CODE_STYLE}">{m.group(1)}</code>', text)
    return text


def _markdown_to_html(text: str) -> str:
    lines = text.splitlines()
    parts: list[str] = []
    para_buf: list[str] = []
    list_buf: list[str] = []
    list_ordered = False
    in_code = False
    code_buf: list[str] = []

    def flush_para() -> None:
        nonlocal para_buf
        if para_buf:
            body = _inline_markdown("\n".join(para_buf).strip())
            if body:
                parts.append(f'<p style="{P_STYLE}">{body.replace(chr(10), "<br/>")}</p>')
            para_buf = []

    def flush_list() -> None:
        nonlocal list_buf, list_ordered
        if not list_buf:
            return
        tag = "ol" if list_ordered else "ul"
        style = OL_STYLE if list_ordered else UL_STYLE
        items = "".join(f'<li style="{LI_STYLE}">{_inline_markdown(item)}</li>' for item in list_buf)
        parts.append(f"<{tag} style=\"{style}\">{items}</{tag}>")
        list_buf = []
        list_ordered = False

    def flush_code() -> None:
        nonlocal code_buf
        if code_buf:
            code = escape("\n".join(code_buf))
            parts.append(f'<pre style="{PRE_STYLE}"><code style="{CODE_STYLE}">{code}</code></pre>')
            code_buf = []

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.startswith("```"):
            if in_code:
                flush_code()
                in_code = False
            else:
                flush_para()
                flush_list()
                in_code = True
            continue

        if in_code:
            code_buf.append(line)
            continue

        if not stripped:
            flush_para()
            flush_list()
            continue

        if _MD_HR_RE.match(stripped):
            flush_para()
            flush_list()
            parts.append(f'<hr style="{HR_STYLE}" />')
            continue

        heading = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if heading:
            flush_para()
            flush_list()
            level = len(heading.group(1))
            title = _inline_markdown(heading.group(2).strip())
            if level <= 2:
                parts.append(f'<h2 style="{H2_STYLE}">{title}</h2>')
            elif level == 3:
                parts.append(f'<h3 style="{H3_STYLE}">{title}</h3>')
            else:
                parts.append(f'<h4 style="{H4_STYLE}">{title}</h4>')
            continue

        if _MD_BLOCKQUOTE_RE.match(stripped):
            flush_para()
            flush_list()
            quote = _MD_BLOCKQUOTE_RE.sub("", stripped).strip()
            if _HIGHLIGHT_PREFIX_RE.match(quote):
                body = _inline_markdown(_HIGHLIGHT_PREFIX_RE.sub("", quote, count=1).strip())
                parts.append(f'<div style="{HIGHLIGHT_STYLE}"><p style="{P_STYLE}">{body}</p></div>')
            else:
                body = _inline_markdown(quote)
                parts.append(f'<blockquote style="{BLOCKQUOTE_STYLE}"><p style="margin:0;">{body}</p></blockquote>')
            continue

        if _HIGHLIGHT_PREFIX_RE.match(stripped):
            flush_para()
            flush_list()
            body = _inline_markdown(_HIGHLIGHT_PREFIX_RE.sub("", stripped, count=1).strip())
            parts.append(f'<div style="{HIGHLIGHT_STYLE}"><p style="{P_STYLE}">{body}</p></div>')
            continue

        ol_match = re.match(r"^\d+\.\s+(.+)$", stripped)
        if ol_match:
            flush_para()
            if list_buf and not list_ordered:
                flush_list()
            list_ordered = True
            list_buf.append(ol_match.group(1).strip())
            continue

        ul_match = re.match(r"^[-*+]\s+(.+)$", stripped)
        if ul_match:
            flush_para()
            if list_buf and list_ordered:
                flush_list()
            list_buf.append(ul_match.group(1).strip())
            continue

        para_buf.append(stripped)

    flush_para()
    flush_list()
    flush_code()
    return "".join(parts)


def _plain_text_to_html(text: str) -> str:
    blocks = re.split(r"\n\s*\n", text.strip())
    parts: list[str] = []
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        if _MD_HR_RE.match(block):
            parts.append(f'<hr style="{HR_STYLE}" />')
            continue
        if _HIGHLIGHT_PREFIX_RE.match(block):
            body = escape(_HIGHLIGHT_PREFIX_RE.sub("", block, count=1).strip())
            parts.append(f'<div style="{HIGHLIGHT_STYLE}"><p style="{P_STYLE}">{body}</p></div>')
            continue
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        body = "<br/>".join(escape(ln) for ln in lines)
        parts.append(f'<p style="{P_STYLE}">{body}</p>')
    return "".join(parts)


def _html_to_styled_html(content: str) -> str:
    soup = BeautifulSoup(content, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    body = soup.body or soup
    if soup.body:
        inner = "".join(str(child) for child in body.children)
    else:
        inner = str(soup)

    fragment = BeautifulSoup(inner, "html.parser")
    if not fragment.find(["p", "h1", "h2", "h3", "h4", "ul", "ol", "blockquote", "img", "div", "pre"]):
        text = fragment.get_text("\n", strip=True)
        return _plain_text_to_html(text)

    _apply_inline_styles(fragment)
    return "".join(str(child) for child in fragment.children)


def format_wechat_html(content: str) -> str:
    """Convert plain text, markdown, or HTML into WeChat-ready styled HTML."""
    raw = (content or "").strip()
    if not raw:
        return f'<section {MARKER} style="{SECTION_STYLE}"><p style="{P_STYLE}"></p></section>'
    if MARKER in raw:
        return raw

    if _looks_like_html(raw):
        inner = _html_to_styled_html(raw)
    elif _looks_like_markdown(raw):
        inner = _markdown_to_html(raw)
    else:
        inner = _plain_text_to_html(raw)

    if not inner.strip():
        inner = f'<p style="{P_STYLE}">{escape(unescape(raw))}</p>'

    return f'<section {MARKER} style="{SECTION_STYLE}">{inner}</section>'
