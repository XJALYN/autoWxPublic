"""WeChat permanent material and content image upload helpers."""

from __future__ import annotations

import base64
import io
import logging
import mimetypes
import re
from typing import Optional
from urllib.parse import urlparse

from PIL import Image

import httpx

from backend.wechat_api import parse_wechat_response, wechat_api_url
from backend.wechat_format import format_wechat_html

logger = logging.getLogger(__name__)

# 900x383 placeholder JPEG (WeChat cover ratio) when article has no usable image.
DEFAULT_COVER_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEPERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCAF/A4QDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFgEBAQEAAAAAAAAAAAAAAAAAAAUH/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAwDAQACEQMRAD8AkgNWSQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAH/9k="
)

THUMB_WIDTH = 900
THUMB_HEIGHT = 383
THUMB_MAX_BYTES = 64 * 1024

IMG_SRC_RE = re.compile(r"""<img[^>]+src\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
MD_IMG_RE = re.compile(r"""!\[[^\]]*\]\(([^)]+)\)""")
WECHAT_IMG_HOSTS = ("mmbiz.qpic.cn", "mmbiz.qlogo.cn", "wx.qlogo.cn")


class WeChatMediaError(Exception):
    """Raised when image upload or media preparation fails."""


def extract_image_urls(content: str) -> list[str]:
    """Collect image URLs from HTML img tags and markdown image syntax."""
    if not content:
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for pattern in (IMG_SRC_RE, MD_IMG_RE):
        for match in pattern.finditer(content):
            url = (match.group(1) or "").strip()
            if url and url not in seen:
                seen.add(url)
                urls.append(url)
    return urls


def is_wechat_image_url(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return False
    return any(host.endswith(h) for h in WECHAT_IMG_HOSTS)


def guess_image_filename(url: str, content_type: str = "") -> str:
    path = urlparse(url).path
    name = path.rsplit("/", 1)[-1] if path else ""
    if name and "." in name:
        return name[:80]
    ext = mimetypes.guess_extension(content_type.split(";")[0].strip() or "image/jpeg") or ".jpg"
    return f"image{ext}"


def fetch_image_bytes(url: str, client: httpx.Client) -> tuple[bytes, str]:
    """Download remote image bytes. Raises WeChatMediaError on failure."""
    if not url or url.startswith("data:"):
        raise WeChatMediaError(f"无法使用的图片地址: {url or '(空)'}")
    if is_wechat_image_url(url):
        raise WeChatMediaError(f"图片已是微信 CDN 地址，无需重复上传: {url[:80]}")

    try:
        resp = client.get(url, follow_redirects=True)
        resp.raise_for_status()
    except Exception as exc:
        raise WeChatMediaError(f"下载图片失败 {url[:80]}: {exc}") from exc

    content_type = (resp.headers.get("content-type") or "image/jpeg").split(";")[0].strip()
    if not content_type.startswith("image/"):
        raise WeChatMediaError(f"非图片资源: {url[:80]} ({content_type})")

    data = resp.content
    if not data:
        raise WeChatMediaError(f"图片内容为空: {url[:80]}")
    if len(data) > 10 * 1024 * 1024:
        raise WeChatMediaError(f"图片过大（>10MB）: {url[:80]}")
    return data, content_type


def upload_permanent_image(
    client: httpx.Client,
    access_token: str,
    image_bytes: bytes,
    filename: str = "cover.jpg",
    *,
    as_thumb: bool = False,
) -> str:
    """Upload permanent material; returns media_id for thumb_media_id."""
    material_type = "thumb" if as_thumb else "image"
    max_size = 64 * 1024 if as_thumb else 10 * 1024 * 1024
    if len(image_bytes) > max_size:
        if as_thumb:
            raise WeChatMediaError(f"封面图超过 64KB，请换用小图或使用正文首图")
        raise WeChatMediaError("图片超过 10MB 永久素材限制")

    url = wechat_api_url(f"/cgi-bin/material/add_material?access_token={access_token}&type={material_type}")
    mime = mimetypes.guess_type(filename)[0] or "image/jpeg"
    resp = client.post(url, files={"media": (filename, image_bytes, mime)})
    data = parse_wechat_response(resp)
    media_id = data.get("media_id")
    if media_id:
        return str(media_id)
    err = data.get("errmsg") or data
    raise WeChatMediaError(f"永久素材上传失败: {err}")


def upload_content_image(
    client: httpx.Client,
    access_token: str,
    image_bytes: bytes,
    filename: str = "image.jpg",
) -> str:
    """Upload inline article image; returns WeChat CDN URL."""
    url = wechat_api_url(f"/cgi-bin/media/uploadimg?access_token={access_token}")
    mime = mimetypes.guess_type(filename)[0] or "image/jpeg"
    resp = client.post(url, files={"media": (filename, image_bytes, mime)})
    data = parse_wechat_response(resp)
    cdn_url = data.get("url")
    if cdn_url:
        return str(cdn_url)
    err = data.get("errmsg") or data
    raise WeChatMediaError(f"正文图片上传失败: {err}")


def _replace_url(content: str, old: str, new: str) -> str:
    return content.replace(old, new)


def upload_footer_image(
    client: httpx.Client,
    access_token: str,
    image_bytes: bytes,
    filename: str = "footer.jpg",
) -> str:
    """Upload footer inline image; returns WeChat CDN URL."""
    return upload_content_image(client, access_token, image_bytes, filename)


def prepare_html_content(client: httpx.Client, access_token: str, content: str) -> str:
    """Upload external inline images and replace URLs with WeChat CDN links."""
    if not content:
        return format_wechat_html("")

    html = format_wechat_html(content)
    for img_url in extract_image_urls(html):
        if is_wechat_image_url(img_url):
            continue
        try:
            image_bytes, content_type = fetch_image_bytes(img_url, client)
            filename = guess_image_filename(img_url, content_type)
            cdn_url = upload_content_image(client, access_token, image_bytes, filename)
            html = _replace_url(html, img_url, cdn_url)
        except WeChatMediaError as exc:
            logger.warning("Skip inline image %s: %s", img_url[:80], exc)
    return html


def make_thumb_jpeg(image_bytes: bytes) -> bytes:
    """Crop/resize to WeChat cover ratio (900x383) and compress under 64KB."""
    try:
        img = Image.open(io.BytesIO(image_bytes))
    except Exception as exc:
        raise WeChatMediaError(f"无法解析封面图片: {exc}") from exc

    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")

    target_ratio = THUMB_WIDTH / THUMB_HEIGHT
    width, height = img.size
    current_ratio = width / height
    if current_ratio > target_ratio:
        new_width = int(height * target_ratio)
        left = (width - new_width) // 2
        img = img.crop((left, 0, left + new_width, height))
    else:
        new_height = int(width / target_ratio)
        top = (height - new_height) // 2
        img = img.crop((0, top, width, top + new_height))

    img = img.resize((THUMB_WIDTH, THUMB_HEIGHT), Image.Resampling.LANCZOS)
    for quality in (85, 75, 65, 55, 45, 35):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= THUMB_MAX_BYTES:
            return data
    raise WeChatMediaError("封面图压缩后仍超过 64KB")


def upload_cover_thumb(
    client: httpx.Client,
    access_token: str,
    image_bytes: bytes,
    filename: str = "cover.jpg",
) -> str:
    """Upload a valid permanent thumb material for draft/add."""
    try:
        thumb_bytes = make_thumb_jpeg(image_bytes)
    except WeChatMediaError as exc:
        logger.warning("Cover prepare failed, using default: %s", exc)
        thumb_bytes = DEFAULT_COVER_JPEG
        filename = "default_cover.jpg"
    return upload_permanent_image(client, access_token, thumb_bytes, filename, as_thumb=True)


def load_cover_image_bytes(cover_url: str, client: httpx.Client) -> tuple[bytes, str]:
    """Load cover bytes from local ``/api/covers/`` path or remote URL."""
    from backend.services.cover import read_cover_bytes

    local = read_cover_bytes(cover_url)
    if local:
        return local, "image/jpeg"
    return fetch_image_bytes(cover_url, client)


def resolve_thumb_media_id(
    client: httpx.Client,
    access_token: str,
    content: str,
    cover_url: Optional[str] = None,
) -> str:
    """Resolve cover thumb_media_id from prepared cover, content image, or default."""
    if cover_url:
        try:
            image_bytes, content_type = load_cover_image_bytes(cover_url, client)
            filename = guess_image_filename(cover_url, content_type)
            media_id = upload_cover_thumb(client, access_token, image_bytes, filename)
            logger.info("Uploaded cover thumb from cover_url: %s", cover_url[:120])
            return media_id
        except WeChatMediaError as exc:
            logger.warning("Cover upload from cover_url failed (%s): %s", cover_url[:80], exc)

    for img_url in extract_image_urls(content):
        if is_wechat_image_url(img_url):
            continue
        try:
            image_bytes, content_type = fetch_image_bytes(img_url, client)
            filename = guess_image_filename(img_url, content_type)
            return upload_cover_thumb(client, access_token, image_bytes, filename)
        except WeChatMediaError as exc:
            logger.warning("Cover from content image %s failed: %s", img_url[:80], exc)
            continue

    logger.info("Using default placeholder cover (no cover_url or content images)")
    return upload_permanent_image(
        client, access_token, DEFAULT_COVER_JPEG, "default_cover.jpg", as_thumb=True
    )


def plain_digest(content: str, max_len: int = 120) -> str:
    text = re.sub(r"<[^>]+>", "", content or "")
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 3].rstrip() + "..."
