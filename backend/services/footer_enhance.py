"""Article footer enhancement: follow cards and mind map summaries."""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from backend.config import IMAGES_DIR
from backend.database import add_log, get_config, get_conn
from backend.services.cover import cover_api_url
from backend.services.cover_html import html_to_image
from backend.services.footer_templates import (
    FOOTER_CARD_HEIGHT,
    FOOTER_CARD_WIDTH,
    MINDMAP_HEIGHT,
    MINDMAP_WIDTH,
    parse_outline_json,
    render_follow_card_html,
    render_mindmap_html,
)
from backend.services.llm import LLMService

logger = logging.getLogger(__name__)


@dataclass
class FooterConfig:
    follow_enabled: bool = True
    follow_style: str = "simple"
    mindmap_enabled: bool = False
    mindmap_style: str = "tree"
    account_name: str = ""
    avatar_url: Optional[str] = None
    qr_code_url: Optional[str] = None
    guide_text: str = ""
    account_slogan: str = ""


class FooterEnhanceError(Exception):
    """Raised when footer enhancement cannot complete."""


def resolve_footer_config(
    account_id: Optional[int],
    profile: Optional[dict] = None,
) -> FooterConfig:
    """Merge global → profile → account footer settings."""
    follow_enabled = bool(get_config("footer.follow_card_enabled", True))
    follow_style = str(get_config("footer.follow_card_style", "simple") or "simple")
    mindmap_enabled = bool(get_config("footer.mindmap_enabled", False))
    mindmap_style = str(get_config("footer.mindmap_style", "tree") or "tree")

    if profile:
        if profile.get("footer_follow_enabled") is not None:
            follow_enabled = bool(profile["footer_follow_enabled"])
        if profile.get("footer_mindmap_enabled") is not None:
            mindmap_enabled = bool(profile["footer_mindmap_enabled"])
        if profile.get("footer_card_style"):
            follow_style = str(profile["footer_card_style"])

    account_name = ""
    avatar_url = None
    qr_code_url = None
    guide_text = ""
    account_slogan = ""

    if account_id:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if row:
            account = dict(row)
            account_name = account.get("name") or ""
            avatar_url = account.get("avatar_url") or None
            qr_code_url = account.get("qr_code_url") or None
            guide_text = account.get("guide_text") or ""
            account_slogan = account.get("account_slogan") or ""

    if not guide_text:
        guide_text = "长按识别二维码，关注公众号获取更多精彩内容"

    return FooterConfig(
        follow_enabled=follow_enabled,
        follow_style=follow_style if follow_style in ("simple", "business", "lively") else "simple",
        mindmap_enabled=mindmap_enabled,
        mindmap_style=mindmap_style if mindmap_style in ("tree", "radial") else "tree",
        account_name=account_name,
        avatar_url=avatar_url,
        qr_code_url=qr_code_url,
        guide_text=guide_text,
        account_slogan=account_slogan,
    )


def _save_footer_image(article_id: int, prefix: str, image_bytes: bytes) -> str:
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"footer_{prefix}_{article_id}_{uuid.uuid4().hex[:8]}.jpg"
    path = IMAGES_DIR / filename
    path.write_bytes(image_bytes)
    return cover_api_url(filename)


def _render_html_to_image(
    html_content: str,
    *,
    width: int,
    height: int,
    fallback_title: str = "",
) -> tuple[bytes, str]:
    return html_to_image(
        html_content,
        title=fallback_title,
        category="generic",
        width=width,
        height=height,
    )


def _outline_from_headings(title: str, content: str) -> dict[str, Any]:
    headings = re.findall(r"<h[1-3][^>]*>(.*?)</h[1-3]>", content or "", re.IGNORECASE | re.DOTALL)
    labels: list[str] = []
    for raw in headings:
        text = re.sub(r"<[^>]+>", "", raw)
        text = re.sub(r"\s+", " ", text).strip()
        if text and text not in labels:
            labels.append(text)
        if len(labels) >= 6:
            break

    if not labels:
        plain = re.sub(r"<[^>]+>", " ", content or "")
        plain = re.sub(r"\s+", " ", plain).strip()
        sentences = [s.strip() for s in re.split(r"[。！？!?]", plain) if len(s.strip()) >= 8]
        labels = sentences[:4]

    if not labels:
        labels = ["核心观点", "关键信息", "延伸阅读"]

    return {
        "title": title or "文章要点",
        "children": [{"label": label} for label in labels[:6]],
    }


def _try_llm_outline(title: str, content: str) -> Optional[dict[str, Any]]:
    plain = re.sub(r"<[^>]+>", " ", content or "")
    plain = re.sub(r"\s+", " ", plain).strip()[:2800]
    prompt = (
        "请根据以下文章生成思维导图 JSON，仅输出 JSON，不要其他文字。\n"
        '格式: {"title":"主题","children":[{"label":"要点","children":[{"label":"子要点"}]}]}\n'
        f"标题: {title}\n正文: {plain}"
    )
    try:
        llm = LLMService()
        reply = llm.complete(prompt)
        outline = parse_outline_json(reply or "")
        if outline:
            if not outline.get("title"):
                outline["title"] = title
            return outline
    except Exception as exc:
        logger.debug("LLM mind map outline failed: %s", exc)
    return None


def generate_mindmap_outline(title: str, content: str) -> dict[str, Any]:
    """Generate structured outline; falls back to heading heuristics."""
    outline = _try_llm_outline(title, content)
    if outline:
        return outline
    return _outline_from_headings(title, content)


def build_footer_html_block(img_url: str, alt: str) -> str:
    """WeChat-compatible inline-styled image block."""
    return (
        f'<p style="margin:24px 0 8px;text-align:center;">'
        f'<img src="{img_url}" alt="{alt}" '
        f'style="max-width:100%;height:auto;display:block;margin:0 auto;border-radius:12px;" />'
        f"</p>"
    )


class FooterEnhanceService:
    """Generate and append footer images to article HTML."""

    def enhance(
        self,
        article_id: int,
        title: str,
        content: str,
        account_id: Optional[int],
        profile: Optional[dict] = None,
    ) -> dict[str, Any]:
        cfg = resolve_footer_config(account_id, profile)
        result: dict[str, Any] = {
            "content": content,
            "follow_card_url": None,
            "mindmap_url": None,
            "follow_enabled": cfg.follow_enabled,
            "mindmap_enabled": cfg.mindmap_enabled,
            "items": [],
            "skipped": True,
        }

        if not cfg.follow_enabled and not cfg.mindmap_enabled:
            result["skipped"] = True
            result["reason"] = "footer disabled"
            return result

        blocks: list[str] = []
        result["skipped"] = False

        if cfg.mindmap_enabled:
            mind_item = self._build_mindmap(article_id, title, content, cfg)
            result["items"].append(mind_item)
            if mind_item.get("url"):
                result["mindmap_url"] = mind_item["url"]
                blocks.append(build_footer_html_block(mind_item["url"], "思维导图总结"))

        if cfg.follow_enabled:
            card_item = self._build_follow_card(article_id, cfg)
            result["items"].append(card_item)
            if card_item.get("url"):
                result["follow_card_url"] = card_item["url"]
                blocks.append(build_footer_html_block(card_item["url"], "关注引导"))

        if blocks:
            separator = '<p style="margin:32px 0 16px;border-top:1px solid #eee;"></p>'
            result["content"] = (content or "").rstrip() + separator + "".join(blocks)
            add_log(
                "info",
                "footer",
                f"文章 #{article_id} 文末增强: "
                f"{'关注卡 ' if result['follow_card_url'] else ''}"
                f"{'思维导图' if result['mindmap_url'] else ''}".strip(),
            )
        else:
            result["skipped"] = True
            result["reason"] = "no images generated"

        return result

    def _build_follow_card(self, article_id: int, cfg: FooterConfig) -> dict[str, Any]:
        item: dict[str, Any] = {"type": "follow_card", "style": cfg.follow_style, "url": None, "status": "skipped"}
        try:
            html_content = render_follow_card_html(
                account_name=cfg.account_name,
                guide_text=cfg.guide_text,
                account_slogan=cfg.account_slogan,
                avatar_url=cfg.avatar_url,
                qr_code_url=cfg.qr_code_url,
                style=cfg.follow_style,
            )
            image_bytes, renderer = _render_html_to_image(
                html_content,
                width=FOOTER_CARD_WIDTH,
                height=FOOTER_CARD_HEIGHT,
                fallback_title=cfg.account_name,
            )
            url = _save_footer_image(article_id, "card", image_bytes)
            item.update({"url": url, "status": "ok", "renderer": renderer})
        except Exception as exc:
            logger.warning("Follow card generation failed for #%s: %s", article_id, exc)
            item["status"] = "failed"
            item["error"] = str(exc)
        return item

    def _build_mindmap(self, article_id: int, title: str, content: str, cfg: FooterConfig) -> dict[str, Any]:
        item: dict[str, Any] = {"type": "mindmap", "style": cfg.mindmap_style, "url": None, "status": "skipped"}
        try:
            outline = generate_mindmap_outline(title, content)
            html_content = render_mindmap_html(outline, style=cfg.mindmap_style, title=title)
            image_bytes, renderer = _render_html_to_image(
                html_content,
                width=MINDMAP_WIDTH,
                height=MINDMAP_HEIGHT,
                fallback_title=title,
            )
            url = _save_footer_image(article_id, "mindmap", image_bytes)
            item.update({"url": url, "status": "ok", "renderer": renderer, "outline": outline})
        except Exception as exc:
            logger.warning("Mind map generation failed for #%s: %s", article_id, exc)
            item["status"] = "failed"
            item["error"] = str(exc)
        return item
