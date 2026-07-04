"""HTML cover templates and HTML → image rendering for WeChat thumb (2.55:1)."""

from __future__ import annotations

import html
import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFont

from backend.database import get_config

logger = logging.getLogger(__name__)

# WeChat thumb ~900×353; design canvas 1020×400 (ratio 2.55:1)
COVER_WIDTH = 1020
COVER_HEIGHT = 400

STYLE_PRESETS: dict[str, dict[str, str]] = {
    "tech": {
        "label": "科技",
        "accent": "#5e6ad2",
        "accent2": "#22d3ee",
        "bg_base": "#0a0a0f",
        "mesh_a": "rgba(94, 106, 210, 0.45)",
        "mesh_b": "rgba(34, 211, 238, 0.22)",
        "mesh_c": "rgba(99, 102, 241, 0.18)",
        "panel_border": "rgba(94, 106, 210, 0.28)",
        "tag_bg": "rgba(94, 106, 210, 0.14)",
        "tag_text": "#a5b4fc",
        "summary_color": "rgba(226, 232, 240, 0.72)",
        "deco_stroke": "rgba(94, 106, 210, 0.35)",
    },
    "finance": {
        "label": "财经",
        "accent": "#f59e0b",
        "accent2": "#34d399",
        "bg_base": "#0a0a0a",
        "mesh_a": "rgba(245, 158, 11, 0.32)",
        "mesh_b": "rgba(52, 211, 153, 0.18)",
        "mesh_c": "rgba(180, 83, 9, 0.12)",
        "panel_border": "rgba(245, 158, 11, 0.24)",
        "tag_bg": "rgba(245, 158, 11, 0.12)",
        "tag_text": "#fcd34d",
        "summary_color": "rgba(226, 232, 240, 0.68)",
        "deco_stroke": "rgba(245, 158, 11, 0.32)",
    },
    "life": {
        "label": "生活",
        "accent": "#f97316",
        "accent2": "#fb7185",
        "bg_base": "#0f0a0a",
        "mesh_a": "rgba(249, 115, 22, 0.34)",
        "mesh_b": "rgba(251, 113, 133, 0.22)",
        "mesh_c": "rgba(190, 18, 60, 0.14)",
        "panel_border": "rgba(249, 115, 22, 0.26)",
        "tag_bg": "rgba(249, 115, 22, 0.12)",
        "tag_text": "#fdba74",
        "summary_color": "rgba(254, 226, 226, 0.72)",
        "deco_stroke": "rgba(251, 113, 133, 0.34)",
    },
    "generic": {
        "label": "资讯",
        "accent": "#5e6ad2",
        "accent2": "#a78bfa",
        "bg_base": "#0e0e10",
        "mesh_a": "rgba(94, 106, 210, 0.28)",
        "mesh_b": "rgba(167, 139, 250, 0.16)",
        "mesh_c": "rgba(63, 63, 70, 0.35)",
        "panel_border": "rgba(255, 255, 255, 0.08)",
        "tag_bg": "rgba(255, 255, 255, 0.06)",
        "tag_text": "#c4b5fd",
        "summary_color": "rgba(212, 212, 216, 0.72)",
        "deco_stroke": "rgba(167, 139, 250, 0.28)",
    },
}

_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "tech": (
        "科技", "ai", "人工智能", "软件", "程序", "开发", "互联网", "芯片", "数码",
        "手机", "电脑", "算法", "数据", "云计算", "开源", "编程", "robot", "gpt",
    ),
    "finance": (
        "财经", "股票", "基金", "经济", "投资", "金融", "银行", "利率", "货币",
        "市场", "财报", "上市", "债券", "理财", "消费", "gdp", "通胀",
    ),
    "life": (
        "生活", "健康", "美食", "旅行", "旅游", "家居", "育儿", "情感", "运动",
        "健身", "穿搭", "美妆", "宠物", "养生", "心理", "职场", "教育",
    ),
}


def detect_category(title: str, content: str = "", style_override: str = "") -> str:
    """Pick cover style from config override or keyword heuristics."""
    override = (style_override or get_config("cover.html_style", "auto") or "auto").strip().lower()
    if override and override != "auto" and override in STYLE_PRESETS:
        return override

    blob = f"{title}\n{content}".lower()
    scores = {key: 0 for key in _CATEGORY_KEYWORDS}
    for key, words in _CATEGORY_KEYWORDS.items():
        for word in words:
            if word.lower() in blob:
                scores[key] += 1
    best = max(scores, key=scores.get)
    if scores[best] > 0:
        return best
    return "generic"


def _escape(text: str) -> str:
    return html.escape((text or "").strip())


_HTML_TAG_RE = re.compile(r"<[^>]*>", re.IGNORECASE)
_MD_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_MD_ITALIC_RE = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")
_MD_CODE_RE = re.compile(r"`([^`]+)`")
_MD_HEADING_RE = re.compile(r"^#+\s*", re.MULTILINE)


def _strip_html_markup(raw: str) -> str:
    """Remove HTML tags, including truncated fragments from mid-string cuts."""
    if not raw:
        return ""
    try:
        from bs4 import BeautifulSoup

        raw = BeautifulSoup(raw, "html.parser").get_text(separator=" ")
    except Exception:
        pass
    raw = _HTML_TAG_RE.sub(" ", raw)
    raw = re.sub(r"</?[a-zA-Z][\w:.-]*(?:\s+[^>]*)?", " ", raw)
    raw = re.sub(r"</[\w:.-]*", " ", raw)
    return raw


def _normalize_display_text(text: str) -> str:
    """Strip markup/entities so cover text is plain Chinese, not visible HTML."""
    raw = (text or "").strip()
    if not raw:
        return ""

    for _ in range(4):
        unescaped = html.unescape(raw)
        if unescaped == raw:
            break
        raw = unescaped

    raw = re.sub(r"(?i)&nbsp;?", " ", raw)
    raw = raw.replace("\xa0", " ")

    for _ in range(3):
        prev = raw
        if "<" in raw or "&lt;" in raw:
            raw = html.unescape(raw)
            raw = _strip_html_markup(raw)
        raw = _MD_BOLD_RE.sub(r"\1", raw)
        raw = _MD_ITALIC_RE.sub(r"\1", raw)
        raw = _MD_CODE_RE.sub(r"\1", raw)
        raw = _MD_HEADING_RE.sub("", raw)
        raw = raw.replace("\xa0", " ")
        raw = re.sub(r"\s+", " ", raw).strip()
        if raw == prev:
            break

    return raw.strip()


_CHINESE_FONT_STACK = (
    '"Noto Sans SC", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", '
    '"Source Han Sans SC", "WenQuanYi Micro Hei", sans-serif'
)

_BREAK_CHARS = "，。、；：！？·—…「」『』（）【】《》"


def _truncate(text: str, max_len: int) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def _wrap_title_lines(title: str, max_lines: int = 3) -> list[str]:
    """Wrap Chinese/Latin titles at punctuation or width for readable cover lines."""
    text = re.sub(r"\s+", " ", (title or "AutoWeChat").strip()) or "AutoWeChat"
    if len(text) <= 12:
        return [text]

    target = 14 if len(text) <= 28 else 12
    lines: list[str] = []
    idx = 0
    while idx < len(text) and len(lines) < max_lines:
        remaining = len(text) - idx
        if remaining <= target:
            lines.append(text[idx:])
            idx = len(text)
            break
        chunk_end = idx + target
        window = text[idx:chunk_end + 4]
        split_at = -1
        for pos, ch in enumerate(window):
            if ch not in _BREAK_CHARS:
                continue
            if ch in "：:，,；;" and pos >= 4:
                split_at = pos + 1
                break
            if pos >= max(4, target - 4):
                split_at = pos + 1
                break
        if split_at > 0:
            lines.append(text[idx : idx + split_at].strip())
            idx += split_at
        else:
            lines.append(text[idx:chunk_end])
            idx = chunk_end

    if idx < len(text) and lines:
        tail = text[idx:].strip()
        if tail:
            lines[-1] = lines[-1].rstrip("，。、；：") + "…"
    return lines or ["AutoWeChat"]


def _title_layout(title: str) -> dict[str, Any]:
    """Compute dynamic type scale and line breaks for the cover title."""
    plain = _normalize_display_text(title) or "AutoWeChat"
    lines = _wrap_title_lines(plain)
    length = len(plain)
    if length <= 10:
        size, lh = 46, 1.18
    elif length <= 18:
        size, lh = 40, 1.22
    elif length <= 28:
        size, lh = 34, 1.24
    else:
        size, lh = 28, 1.28
    if len(lines) >= 3 and size > 30:
        size -= 2
    return {"lines": lines, "font_size": size, "line_height": lh}


def render_cover_html(
    title: str,
    summary: str = "",
    category: str = "generic",
    accent_color: Optional[str] = None,
) -> str:
    """Render inline-CSS HTML cover at 1020×400 (2.55:1)."""
    style_key = category if category in STYLE_PRESETS else "generic"
    preset = STYLE_PRESETS[style_key]
    accent = accent_color or preset["accent"]
    accent2 = preset["accent2"]
    tag_label = preset["label"]
    plain_title = _normalize_display_text(title) or "AutoWeChat"
    plain_summary = _normalize_display_text(summary)
    layout = _title_layout(plain_title)
    title_lines = [_escape(line) for line in layout["lines"]]
    title_html = "<br />".join(title_lines)
    summary_text = _escape(_truncate(plain_summary, 72)) if plain_summary else ""
    title_size = layout["font_size"]
    title_lh = layout["line_height"]

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta http-equiv="Content-Type" content="text/html; charset=UTF-8" />
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Noto+Sans+SC:wght@400;500;700;800&display=swap" rel="stylesheet" />
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{
    width: {COVER_WIDTH}px;
    height: {COVER_HEIGHT}px;
    overflow: hidden;
    font-family: {_CHINESE_FONT_STACK};
    -webkit-font-smoothing: antialiased;
  }}
  .cover {{
    width: {COVER_WIDTH}px;
    height: {COVER_HEIGHT}px;
    position: relative;
    background: {preset["bg_base"]};
    color: #fff;
    overflow: hidden;
  }}
  .mesh {{
    position: absolute;
    inset: 0;
    background:
      radial-gradient(ellipse 72% 88% at 88% 18%, {preset["mesh_a"]} 0%, transparent 58%),
      radial-gradient(ellipse 58% 70% at 12% 92%, {preset["mesh_b"]} 0%, transparent 55%),
      radial-gradient(ellipse 48% 52% at 62% 58%, {preset["mesh_c"]} 0%, transparent 62%),
      linear-gradient(128deg, {preset["bg_base"]} 0%, #141418 42%, #1a1a22 100%);
  }}
  .grid {{
    position: absolute;
    inset: 0;
    opacity: 0.22;
    background-image:
      linear-gradient(rgba(255,255,255,0.035) 1px, transparent 1px),
      linear-gradient(90deg, rgba(255,255,255,0.035) 1px, transparent 1px);
    background-size: 28px 28px;
    mask-image: radial-gradient(ellipse 85% 95% at 35% 50%, black 20%, transparent 78%);
    -webkit-mask-image: radial-gradient(ellipse 85% 95% at 35% 50%, black 20%, transparent 78%);
  }}
  .accent-bar {{
    position: absolute;
    left: 0;
    top: 0;
    width: 4px;
    height: 100%;
    background: linear-gradient(180deg, {accent} 0%, {accent2} 55%, transparent 100%);
    box-shadow: 0 0 24px {accent}55;
  }}
  .frame {{
    position: absolute;
    inset: 18px 22px;
    border: 1px solid rgba(255,255,255,0.05);
    border-radius: 14px;
    pointer-events: none;
  }}
  .content {{
    position: relative;
    z-index: 2;
    height: 100%;
    display: flex;
    align-items: center;
    padding: 0 64px 0 72px;
  }}
  .panel {{
    max-width: 700px;
    padding: 28px 34px;
    border-radius: 16px;
    background: linear-gradient(135deg, rgba(255,255,255,0.07) 0%, rgba(255,255,255,0.02) 100%);
    border: 1px solid {preset["panel_border"]};
    box-shadow:
      0 18px 48px rgba(0,0,0,0.28),
      inset 0 1px 0 rgba(255,255,255,0.06);
    backdrop-filter: blur(12px);
    -webkit-backdrop-filter: blur(12px);
  }}
  .tag {{
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.14em;
    padding: 7px 14px 7px 12px;
    border-radius: 999px;
    background: {preset["tag_bg"]};
    color: {preset["tag_text"]};
    border: 1px solid rgba(255,255,255,0.1);
    margin-bottom: 20px;
  }}
  .tag-dot {{
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: linear-gradient(135deg, {accent} 0%, {accent2} 100%);
    box-shadow: 0 0 10px {accent}88;
    flex-shrink: 0;
  }}
  .title {{
    font-size: {title_size}px;
    font-weight: 800;
    line-height: {title_lh};
    letter-spacing: 0.01em;
    color: #f8fafc;
    text-shadow: 0 2px 28px rgba(0,0,0,0.42);
    word-break: keep-all;
  }}
  .title-accent {{
    display: block;
    width: 52px;
    height: 3px;
    margin-bottom: 18px;
    border-radius: 999px;
    background: linear-gradient(90deg, {accent} 0%, {accent2} 100%);
    box-shadow: 0 0 16px {accent}66;
  }}
  .summary {{
    margin-top: 18px;
    padding-left: 14px;
    border-left: 2px solid rgba(255,255,255,0.14);
    font-size: 17px;
    font-weight: 400;
    line-height: 1.55;
    color: {preset["summary_color"]};
    max-width: 620px;
  }}
  .deco {{
    position: absolute;
    right: 56px;
    top: 50%;
    transform: translateY(-50%);
    width: 220px;
    height: 220px;
    opacity: 0.9;
    pointer-events: none;
  }}
  .deco-ring {{
    position: absolute;
    border-radius: 50%;
    border: 1px solid {preset["deco_stroke"]};
  }}
  .deco-ring-a {{
    width: 180px;
    height: 180px;
    right: 20px;
    top: 20px;
    background: radial-gradient(circle at 30% 30%, {preset["mesh_a"]} 0%, transparent 68%);
  }}
  .deco-ring-b {{
    width: 112px;
    height: 112px;
    right: 84px;
    top: 84px;
    border-color: rgba(255,255,255,0.08);
    background: radial-gradient(circle at 40% 40%, {preset["mesh_b"]} 0%, transparent 70%);
  }}
  .deco-line {{
    position: absolute;
    right: 0;
    top: 50%;
    width: 96px;
    height: 1px;
    background: linear-gradient(90deg, transparent 0%, {accent}88 50%, transparent 100%);
    transform: translateY(-50%);
  }}
  .vignette {{
    position: absolute;
    inset: 0;
    background: radial-gradient(ellipse 120% 100% at 50% 50%, transparent 45%, rgba(0,0,0,0.35) 100%);
    pointer-events: none;
  }}
</style>
</head>
<body>
  <div class="cover">
    <div class="mesh"></div>
    <div class="grid"></div>
    <div class="accent-bar"></div>
    <div class="frame"></div>
    <div class="deco" aria-hidden="true">
      <div class="deco-ring deco-ring-a"></div>
      <div class="deco-ring deco-ring-b"></div>
      <div class="deco-line"></div>
    </div>
    <div class="content">
      <div class="panel">
        <div class="tag"><span class="tag-dot"></span>{_escape(tag_label)}</div>
        <span class="title-accent"></span>
        <div class="title">{title_html}</div>
        {"<div class='summary'>" + summary_text + "</div>" if summary_text else ""}
      </div>
    </div>
    <div class="vignette"></div>
  </div>
</body>
</html>"""


def _load_title_font(size: int = 40) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _pillow_from_html_context(title: str, category: str, accent_color: Optional[str]) -> bytes:
    """Raster fallback when browser renderers are unavailable."""
    import io

    style_key = category if category in STYLE_PRESETS else "generic"
    preset = STYLE_PRESETS[style_key]
    accent = accent_color or preset["accent"]
    accent_rgb = _hex_to_rgb(accent)
    accent2_rgb = _hex_to_rgb(preset["accent2"])
    base_rgb = _hex_to_rgb(preset["bg_base"].lstrip("#") if preset["bg_base"].startswith("#") else "0e0e10")
    plain_title = _normalize_display_text(title) or "AutoWeChat"
    layout = _title_layout(plain_title)
    lines = layout["lines"]

    img = Image.new("RGB", (COVER_WIDTH, COVER_HEIGHT), base_rgb)
    draw = ImageDraw.Draw(img)
    for y in range(COVER_HEIGHT):
        ratio = y / max(COVER_HEIGHT - 1, 1)
        mid = tuple(int(base_rgb[i] + (accent_rgb[i] - base_rgb[i]) * ratio * 0.35) for i in range(3))
        edge = tuple(int(mid[i] + (accent2_rgb[i] - mid[i]) * (ratio * 0.25)) for i in range(3))
        draw.line([(0, y), (COVER_WIDTH, y)], fill=edge)

    glow = Image.new("RGBA", (COVER_WIDTH, COVER_HEIGHT), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    glow_draw.ellipse(
        [COVER_WIDTH - 280, -40, COVER_WIDTH + 40, 240],
        fill=(*accent_rgb, 48),
    )
    glow_draw.ellipse(
        [-60, COVER_HEIGHT - 180, 220, COVER_HEIGHT + 40],
        fill=(*accent2_rgb, 36),
    )
    img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
    draw = ImageDraw.Draw(img)

    panel_top = 72
    panel_bottom = COVER_HEIGHT - 72
    panel_left = 56
    panel_right = 760
    draw.rounded_rectangle(
        [panel_left, panel_top, panel_right, panel_bottom],
        radius=16,
        fill=(28, 28, 34),
        outline=accent_rgb,
        width=1,
    )
    draw.rectangle([0, 0, 4, COVER_HEIGHT], fill=accent_rgb)
    draw.rectangle([panel_left + 28, panel_top + 28, panel_left + 80, panel_top + 31], fill=accent_rgb)

    tag_font = _load_title_font(14)
    title_font = _load_title_font(max(24, layout["font_size"] - 4))
    summary_font = _load_title_font(16)
    draw.rounded_rectangle(
        [panel_left + 28, panel_top + 42, panel_left + 118, panel_top + 68],
        radius=12,
        fill=(36, 36, 44),
        outline=accent_rgb,
        width=1,
    )
    draw.ellipse([panel_left + 38, panel_top + 52, panel_left + 46, panel_top + 60], fill=accent_rgb)
    draw.text((panel_left + 54, panel_top + 48), preset["label"], fill=accent2_rgb, font=tag_font)

    line_height = int(layout["font_size"] * layout["line_height"])
    y_start = panel_top + 88
    for i, line in enumerate(lines):
        draw.text((panel_left + 28, y_start + i * line_height), line, fill=(248, 250, 252), font=title_font)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    if len(value) != 6:
        return (94, 106, 210)
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def _wrap_title(title: str, max_chars: int = 14, max_lines: int = 3) -> list[str]:
    return _wrap_title_lines(title, max_lines=max_lines)


def _render_with_playwright(html_content: str, width: int, height: int) -> bytes:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
            )
            with tempfile.TemporaryDirectory() as tmp:
                html_path = Path(tmp) / "cover.html"
                html_path.write_text(html_content, encoding="utf-8")
                page.goto(html_path.as_uri(), wait_until="networkidle", timeout=20_000)
                page.evaluate("() => document.fonts.ready")
                page.wait_for_timeout(350)
            data = page.screenshot(type="jpeg", quality=90, full_page=False)
            if not data:
                raise RuntimeError("Playwright screenshot empty")
            return data
        finally:
            browser.close()


def _render_with_wkhtml(html_content: str, width: int, height: int) -> bytes:
    wkhtml = shutil.which("wkhtmltoimage")
    if not wkhtml:
        raise RuntimeError("wkhtmltoimage not found")

    with tempfile.TemporaryDirectory() as tmp:
        html_path = Path(tmp) / "cover.html"
        out_path = Path(tmp) / "cover.jpg"
        html_path.write_text(html_content, encoding="utf-8")
        cmd = [
            wkhtml,
            "--width",
            str(width),
            "--height",
            str(height),
            "--quality",
            "90",
            "--disable-javascript",
            str(html_path),
            str(out_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        if proc.returncode != 0 or not out_path.is_file():
            err = (proc.stderr or proc.stdout or "").strip()[:200]
            raise RuntimeError(f"wkhtmltoimage failed: {err or proc.returncode}")
        return out_path.read_bytes()


def html_to_image(
    html_content: str,
    *,
    title: str = "",
    category: str = "generic",
    accent_color: Optional[str] = None,
    renderer: Optional[str] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> tuple[bytes, str]:
    """Convert HTML to JPEG bytes. Returns (bytes, renderer_label)."""
    render_width = width or COVER_WIDTH
    render_height = height or COVER_HEIGHT
    choice = (renderer or get_config("cover.html_renderer", "auto") or "auto").strip().lower()
    chain: list[str]
    if choice == "auto":
        chain = ["playwright", "wkhtml", "pillow"]
    else:
        chain = [choice, "pillow"] if choice != "pillow" else ["pillow"]

    last_error: Optional[Exception] = None
    for name in chain:
        try:
            if name == "playwright":
                return _render_with_playwright(html_content, render_width, render_height), "Playwright"
            if name == "wkhtml":
                return _render_with_wkhtml(html_content, render_width, render_height), "wkhtmltoimage"
            if name == "pillow":
                if render_width != COVER_WIDTH or render_height != COVER_HEIGHT:
                    raise RuntimeError("Pillow fallback only supports cover dimensions")
                return (
                    _pillow_from_html_context(title, category, accent_color),
                    "Pillow（HTML 回退）",
                )
        except Exception as exc:
            last_error = exc
            logger.debug("Cover HTML renderer %s unavailable: %s", name, exc)
            continue

    raise RuntimeError(f"All HTML renderers failed: {last_error}")


def generate_html_cover(
    title: str,
    summary: str = "",
    content: str = "",
    category: str = "",
    accent_color: Optional[str] = None,
) -> dict[str, Any]:
    """Build HTML cover and rasterize to JPEG bytes."""
    plain_title = _normalize_display_text(title) or "AutoWeChat"
    plain_summary = _normalize_display_text(summary)
    style = detect_category(plain_title, content, category)
    html_content = render_cover_html(plain_title, plain_summary, style, accent_color)
    image_bytes, renderer = html_to_image(
        html_content,
        title=plain_title,
        category=style,
        accent_color=accent_color,
    )
    return {
        "image_bytes": image_bytes,
        "template": style,
        "renderer": renderer,
        "html": html_content,
    }
