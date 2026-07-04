"""HTML templates for article footer follow cards and mind maps."""

from __future__ import annotations

import html
import json
import re
from typing import Any, Optional

FOOTER_CARD_WIDTH = 750
FOOTER_CARD_HEIGHT = 280
MINDMAP_WIDTH = 750
MINDMAP_HEIGHT = 520

FOLLOW_CARD_STYLES: dict[str, dict[str, str]] = {
    "simple": {
        "label": "简约",
        "bg": "#ffffff",
        "border": "#e5e7eb",
        "title_color": "#111827",
        "text_color": "#6b7280",
        "accent": "#5e6ad2",
        "qr_bg": "#f3f4f6",
    },
    "business": {
        "label": "商务",
        "bg": "linear-gradient(135deg, #0f172a 0%, #1e293b 100%)",
        "border": "#334155",
        "title_color": "#f8fafc",
        "text_color": "#94a3b8",
        "accent": "#38bdf8",
        "qr_bg": "rgba(255,255,255,0.08)",
    },
    "lively": {
        "label": "活泼",
        "bg": "linear-gradient(135deg, #fdf2f8 0%, #fff7ed 50%, #ecfeff 100%)",
        "border": "#fbcfe8",
        "title_color": "#9d174d",
        "text_color": "#be185d",
        "accent": "#f97316",
        "qr_bg": "#ffffff",
    },
}


def _escape(text: str) -> str:
    return html.escape((text or "").strip())


def _truncate(text: str, max_len: int) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def _img_block(url: Optional[str], alt: str, size: int = 120) -> str:
    if url:
        return (
            f'<img src="{_escape(url)}" alt="{_escape(alt)}" '
            f'style="width:{size}px;height:{size}px;object-fit:cover;border-radius:12px;display:block;" />'
        )
    return (
        f'<div style="width:{size}px;height:{size}px;border-radius:12px;'
        f"background:{_escape('#e5e7eb')};display:flex;align-items:center;"
        f'justify-content:center;font-size:12px;color:#9ca3af;">QR</div>'
    )


def render_follow_card_html(
    *,
    account_name: str,
    guide_text: str,
    account_slogan: str = "",
    avatar_url: Optional[str] = None,
    qr_code_url: Optional[str] = None,
    style: str = "simple",
) -> str:
    """Render follow/share guidance card at 750×280."""
    preset = FOLLOW_CARD_STYLES.get(style) or FOLLOW_CARD_STYLES["simple"]
    name = _escape(_truncate(account_name or "关注我们", 18))
    guide = _escape(_truncate(guide_text or "长按识别二维码，关注公众号获取更多精彩内容", 42))
    slogan = _escape(_truncate(account_slogan, 28)) if account_slogan else ""
    avatar = _img_block(avatar_url, account_name, 56)
    qr = _img_block(qr_code_url, "公众号二维码", 112)
    bg = preset["bg"]

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{
    width: {FOOTER_CARD_WIDTH}px;
    height: {FOOTER_CARD_HEIGHT}px;
    overflow: hidden;
    font-family: "PingFang SC", "Microsoft YaHei", sans-serif;
  }}
  .card {{
    width: {FOOTER_CARD_WIDTH}px;
    height: {FOOTER_CARD_HEIGHT}px;
    background: {bg};
    border: 2px solid {preset["border"]};
    border-radius: 16px;
    display: flex;
    align-items: center;
    padding: 28px 32px;
    gap: 24px;
  }}
  .left {{ flex: 1; min-width: 0; }}
  .row {{ display: flex; align-items: center; gap: 14px; margin-bottom: 14px; }}
  .name {{ font-size: 22px; font-weight: 700; color: {preset["title_color"]}; }}
  .slogan {{ font-size: 13px; color: {preset["text_color"]}; margin-top: 4px; }}
  .guide {{ font-size: 15px; line-height: 1.6; color: {preset["text_color"]}; }}
  .badge {{
    display: inline-block;
    margin-top: 14px;
    padding: 6px 14px;
    border-radius: 999px;
    background: {preset["accent"]};
    color: #fff;
    font-size: 12px;
    font-weight: 600;
  }}
  .qr-wrap {{
    flex-shrink: 0;
    padding: 10px;
    border-radius: 14px;
    background: {preset["qr_bg"]};
    border: 1px dashed {preset["border"]};
  }}
</style>
</head>
<body>
  <div class="card">
    <div class="left">
      <div class="row">
        {avatar}
        <div>
          <div class="name">{name}</div>
          {"<div class='slogan'>" + slogan + "</div>" if slogan else ""}
        </div>
      </div>
      <div class="guide">{guide}</div>
      <span class="badge">👍 点赞 · 转发 · 关注</span>
    </div>
    <div class="qr-wrap">{qr}</div>
  </div>
</body>
</html>"""


def _render_tree_nodes(node: dict[str, Any], depth: int = 0) -> str:
    label = _escape(_truncate(str(node.get("label") or node.get("title") or "要点"), 24))
    children = node.get("children") or []
    child_html = ""
    if children:
        items = "".join(_render_tree_nodes(c, depth + 1) for c in children[:4])
        child_html = f'<ul style="list-style:none;padding-left:18px;margin-top:8px;">{items}</ul>'
    accent = "#5e6ad2" if depth == 0 else "#6366f1" if depth == 1 else "#818cf8"
    return (
        f'<li style="margin-bottom:8px;">'
        f'<span style="display:inline-block;padding:6px 12px;border-radius:8px;'
        f"background:{accent};color:#fff;font-size:{14 - depth}px;font-weight:600;"
        f'">{label}</span>{child_html}</li>'
    )


def _render_radial_nodes(node: dict[str, Any], index: int, total: int) -> str:
    label = _escape(_truncate(str(node.get("label") or node.get("title") or "要点"), 16))
    angle = (360 / max(total, 1)) * index - 90
    radius = 170
    import math

    x = 375 + radius * math.cos(math.radians(angle))
    y = 260 + radius * math.sin(math.radians(angle))
    return (
        f'<div style="position:absolute;left:{x - 70}px;top:{y - 18}px;width:140px;'
        f"text-align:center;padding:8px 10px;border-radius:10px;background:#eef2ff;"
        f'border:1px solid #c7d2fe;font-size:13px;color:#3730a3;font-weight:600;">{label}</div>'
    )


def render_mindmap_html(
    outline: dict[str, Any],
    *,
    style: str = "tree",
    title: str = "",
) -> str:
    """Render mind map summary HTML."""
    root_label = _escape(_truncate(outline.get("title") or title or "文章要点", 20))
    children = outline.get("children") or []
    style_key = style if style in ("tree", "radial") else "tree"

    if style_key == "radial":
        center = (
            f'<div style="position:absolute;left:295px;top:210px;width:160px;padding:14px;'
            f"border-radius:50%;background:#5e6ad2;color:#fff;text-align:center;"
            f'font-size:16px;font-weight:700;line-height:1.3;">{root_label}</div>'
        )
        branches = "".join(_render_radial_nodes(c, i, len(children[:6])) for i, c in enumerate(children[:6]))
        body = f'<div style="position:relative;width:{MINDMAP_WIDTH}px;height:{MINDMAP_HEIGHT}px;">{center}{branches}</div>'
    else:
        tree_items = "".join(_render_tree_nodes(c) for c in children[:6])
        body = (
            f'<div style="padding:24px 28px;">'
            f'<div style="font-size:18px;font-weight:700;color:#111827;margin-bottom:16px;">'
            f"📌 {_escape('思维导图总结')}</div>"
            f'<div style="display:inline-block;padding:10px 16px;border-radius:10px;background:#5e6ad2;'
            f'color:#fff;font-size:15px;font-weight:700;margin-bottom:12px;">{root_label}</div>'
            f'<ul style="list-style:none;padding-left:0;">{tree_items}</ul></div>'
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{
    width: {MINDMAP_WIDTH}px;
    height: {MINDMAP_HEIGHT}px;
    overflow: hidden;
    font-family: "PingFang SC", "Microsoft YaHei", sans-serif;
    background: linear-gradient(180deg, #fafafa 0%, #f3f4f6 100%);
  }}
  .wrap {{
    width: {MINDMAP_WIDTH}px;
    height: {MINDMAP_HEIGHT}px;
    border-radius: 16px;
    border: 1px solid #e5e7eb;
    overflow: hidden;
  }}
</style>
</head>
<body><div class="wrap">{body}</div></body>
</html>"""


def parse_outline_json(text: str) -> Optional[dict[str, Any]]:
    """Parse LLM JSON outline response."""
    if not text:
        return None
    text = text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if "children" not in data and "title" not in data:
        return None
    return data
