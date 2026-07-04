"""Article cover image generation (HTML template, AI, or Pillow fallback)."""

from __future__ import annotations

import base64
import io
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import httpx
from PIL import Image, ImageDraw, ImageFont

from backend.config import IMAGES_DIR
from backend.database import add_log, get_config
from backend.services.model_catalog import resolve_endpoint
from backend.wechat_media import THUMB_HEIGHT, THUMB_WIDTH, make_thumb_jpeg

logger = logging.getLogger(__name__)

DEFAULT_PROMPT = (
    "Minimal editorial cover for article about {title}, clean modern style, no text"
)

DEFAULT_USER_AGENT = "AutoWeChat/1.0"


class CoverGenerationError(Exception):
    """Raised when cover image cannot be generated."""


def cover_api_url(filename: str) -> str:
    return f"/api/covers/{filename}"


def resolve_cover_path(cover_url: str) -> Optional[Path]:
    """Map ``/api/covers/xxx.jpg`` to a local file under the data images dir."""
    if not cover_url:
        return None
    prefix = "/api/covers/"
    if not cover_url.startswith(prefix):
        return None
    name = cover_url[len(prefix) :].split("?", 1)[0].strip()
    if not name or ".." in name or "/" in name or "\\" in name:
        return None
    path = IMAGES_DIR / name
    return path if path.is_file() else None


def read_cover_bytes(cover_url: str) -> Optional[bytes]:
    path = resolve_cover_path(cover_url)
    if path:
        return path.read_bytes()
    return None


def _http_client(timeout: float = 60.0) -> httpx.Client:
    return httpx.Client(
        timeout=timeout,
        verify=True,
        http2=False,
        trust_env=False,
        headers={"User-Agent": DEFAULT_USER_AGENT},
    )


def _resolve_provider_id(category: str, env: str, provider: str) -> str:
    from backend.services.llm import _resolve_provider_id

    return _resolve_provider_id(category, env, provider)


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


def _wrap_title(title: str, max_chars: int = 14, max_lines: int = 3) -> list[str]:
    text = (title or "AutoWeChat").strip()
    lines: list[str] = []
    idx = 0
    while idx < len(text) and len(lines) < max_lines:
        lines.append(text[idx : idx + max_chars])
        idx += max_chars
    if idx < len(text) and lines:
        lines[-1] = lines[-1][:-1] + "…"
    return lines or ["AutoWeChat"]


class CoverService:
    """Generate WeChat-ready cover images and persist them for UI preview."""

    def generate_for_article(
        self,
        article_id: int,
        title: str,
        summary: str = "",
        content: str = "",
        category: str = "",
    ) -> dict[str, Any]:
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        filename = f"cover_{article_id}_{uuid.uuid4().hex[:8]}.jpg"
        out_path = IMAGES_DIR / filename
        source = "template"
        method_detail = "Pillow 模板"
        template_style = ""

        try:
            method = str(get_config("cover.method", "html") or "html").lower()
            if method == "ai" and self._should_use_ai():
                method_detail = self._ai_provider_label()
                try:
                    image_bytes = self._generate_ai(title)
                    source = "ai"
                except Exception as exc:
                    logger.warning(
                        "AI cover failed for article #%s (%s): %s",
                        article_id,
                        method_detail,
                        exc,
                        exc_info=True,
                    )
                    add_log(
                        "warn",
                        "cover",
                        f"AI 封面失败 (#{article_id}, {method_detail}): {exc}，改用 HTML 模板",
                    )
                    image_bytes, source, method_detail, template_style = self._generate_html(
                        title, summary, content, category
                    )
            elif method == "html":
                image_bytes, source, method_detail, template_style = self._generate_html(
                    title, summary, content, category
                )
            elif method == "template":
                image_bytes = self._generate_template(title)
                method_detail = "Pillow 模板"
                source = "template"
            elif self._should_use_ai():
                method_detail = self._ai_provider_label()
                image_bytes = self._generate_ai(title)
                source = "ai"
            else:
                image_bytes, source, method_detail, template_style = self._generate_html(
                    title, summary, content, category
                )

            thumb_bytes = make_thumb_jpeg(image_bytes)
            out_path.write_bytes(thumb_bytes)
            url = cover_api_url(filename)
            logger.info(
                "Cover generated for article #%s: source=%s method=%s template=%s title=%r",
                article_id,
                source,
                method_detail,
                template_style or "-",
                title[:60],
            )
            add_log("info", "cover", f"封面已生成 [{source}/{method_detail}]: {title[:40]}")
            result: dict[str, Any] = {
                "cover_url": url,
                "cover_path": str(out_path),
                "source": source,
                "method": method_detail,
            }
            if template_style:
                result["template"] = template_style
            return result
        except Exception as exc:
            logger.exception("Cover generation failed for article #%s", article_id)
            add_log("error", "cover", f"封面生成失败 (#{article_id}): {exc}")
            raise CoverGenerationError(str(exc)) from exc

    def _generate_html(
        self,
        title: str,
        summary: str,
        content: str,
        category: str,
    ) -> tuple[bytes, str, str, str]:
        from backend.services.cover_html import generate_html_cover

        try:
            result = generate_html_cover(title, summary=summary, content=content, category=category)
            return (
                result["image_bytes"],
                "html",
                str(result.get("renderer") or "HTML 模板"),
                str(result.get("template") or ""),
            )
        except Exception as exc:
            logger.warning("HTML cover failed, falling back to Pillow: %s", exc, exc_info=True)
            add_log("warn", "cover", f"HTML 封面失败: {exc}，改用 Pillow 模板")
            return self._generate_template(title), "template", "Pillow 模板（HTML 失败回退）", ""

    def _should_use_ai(self) -> bool:
        """Use text-to-image when configured; toggle off forces template-only."""
        if get_config("models.image_enabled", True) is False:
            return False
        return self._is_image_configured()

    def _is_image_configured(self) -> bool:
        cfg = self._image_config()
        env = str(cfg["env"]).lower()
        if env == "cloud":
            provider = str(cfg["provider"]).strip()
            return bool(provider and self._effective_api_key(cfg))
        engine = str(cfg["engine"]).strip()
        base_url = str(cfg["base_url"]).strip()
        return bool(engine and base_url)

    def _effective_api_key(self, cfg: dict[str, Any]) -> str:
        key = str(cfg.get("api_key") or "").strip()
        if key:
            return key
        provider = str(cfg.get("provider") or "").strip()
        if not provider:
            return ""
        if str(cfg.get("env")).lower() != "cloud":
            return ""
        text_env = str(get_config("models.text_env", "local")).lower()
        text_provider = str(get_config("models.text_provider", "")).strip()
        if text_env == "cloud" and text_provider == provider:
            return str(get_config("models.text_api_key", "") or "").strip()
        return ""

    def _ai_provider_label(self) -> str:
        cfg = self._image_config()
        env = str(cfg["env"]).lower()
        provider_field = str(cfg["engine"] if env == "local" else cfg["provider"]).strip()
        provider_id = _resolve_provider_id("image", env, provider_field)
        model = str(cfg["model"]).strip()
        label = provider_id or provider_field or "unknown"
        if model:
            return f"{label}/{model} ({env})"
        return f"{label} ({env})"

    def _prompt(self, title: str) -> str:
        from backend.services.cover_html import _normalize_display_text

        template = get_config("cover.prompt_template", DEFAULT_PROMPT)
        plain_title = _normalize_display_text(title) or "article"
        return str(template).replace("{title}", plain_title).strip()

    def _generate_template(self, title: str) -> bytes:
        from backend.services.cover_html import _load_title_font, _title_layout

        accent_rgb = (94, 106, 210)
        accent2_rgb = (34, 211, 238)
        base_rgb = (14, 14, 16)
        layout = _title_layout(title)
        lines = layout["lines"]

        img = Image.new("RGB", (THUMB_WIDTH, THUMB_HEIGHT), base_rgb)
        draw = ImageDraw.Draw(img)
        for y in range(THUMB_HEIGHT):
            ratio = y / max(THUMB_HEIGHT - 1, 1)
            color = tuple(
                int(base_rgb[i] + (accent_rgb[i] - base_rgb[i]) * ratio * 0.4)
                for i in range(3)
            )
            draw.line([(0, y), (THUMB_WIDTH, y)], fill=color)
        draw.rectangle([0, 0, 4, THUMB_HEIGHT], fill=accent_rgb)

        panel_top = 56
        panel_left = 40
        panel_right = THUMB_WIDTH - 40
        panel_bottom = THUMB_HEIGHT - 56
        draw.rounded_rectangle(
            [panel_left, panel_top, panel_right, panel_bottom],
            radius=12,
            fill=(28, 28, 34),
            outline=accent_rgb,
            width=1,
        )
        draw.rectangle([panel_left + 20, panel_top + 18, panel_left + 64, panel_top + 20], fill=accent_rgb)

        tag_font = _load_title_font(12)
        title_font = _load_title_font(max(20, layout["font_size"] - 8))
        draw.rounded_rectangle(
            [panel_left + 20, panel_top + 28, panel_left + 88, panel_top + 48],
            radius=10,
            fill=(36, 36, 44),
            outline=accent_rgb,
            width=1,
        )
        draw.text((panel_left + 28, panel_top + 31), "资讯", fill=accent2_rgb, font=tag_font)

        line_height = int(layout["font_size"] * layout["line_height"] * 0.82)
        y_start = panel_top + 58
        for i, line in enumerate(lines):
            draw.text((panel_left + 20, y_start + i * line_height), line, fill=(248, 250, 252), font=title_font)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
        return buf.getvalue()

    def _image_config(self) -> dict[str, Any]:
        return {
            "env": get_config("models.image_env", "local"),
            "provider": get_config("models.image_provider", ""),
            "model": get_config("models.image_model", "dreamshaper_8"),
            "base_url": get_config("models.image_base_url", "http://127.0.0.1:7860"),
            "api_key": get_config("models.image_api_key", ""),
            "engine": get_config("models.image_engine", "sdwebui"),
        }

    def _generate_ai(self, title: str) -> bytes:
        cfg = self._image_config()
        env = str(cfg["env"]).lower()
        provider_field = str(cfg["engine"] if env == "local" else cfg["provider"]).strip()
        provider_id = _resolve_provider_id("image", env, provider_field)
        endpoint = resolve_endpoint("image", env, provider_id)
        api_type = endpoint.get("api_type") if endpoint else ("sdwebui" if env == "local" else "")
        base = str(cfg["base_url"] or "").strip() or (
            endpoint.get("url", "") if endpoint else ""
        )
        api_key = self._effective_api_key(cfg)
        prompt = self._prompt(title)
        model = str(cfg["model"]).strip()

        if api_type == "sdwebui" or (env == "local" and api_type in ("sdwebui", "comfyui")):
            return self._sdwebui_txt2img(base, prompt, model)
        if api_type == "dashscope_image":
            return self._dashscope_image(base, api_key, prompt, model)
        if api_type == "openai_images" or api_type == "openai_compatible":
            return self._openai_image(base, api_key, prompt, model)
        raise CoverGenerationError(f"暂不支持的生图 API 类型: {api_type or provider_id}")

    def _sdwebui_txt2img(self, base_url: str, prompt: str, model: str) -> bytes:
        base = base_url.rstrip("/")
        payload: dict[str, Any] = {
            "prompt": prompt,
            "negative_prompt": "text, watermark, logo, blurry, low quality",
            "width": THUMB_WIDTH,
            "height": THUMB_HEIGHT,
            "steps": 20,
            "cfg_scale": 7,
            "sampler_name": "DPM++ 2M",
        }
        if model:
            payload["override_settings"] = {"sd_model_checkpoint": model}
            payload["override_settings_restore_afterwards"] = True

        with _http_client(120.0) as client:
            resp = client.post(f"{base}/sdapi/v1/txt2img", json=payload)
            resp.raise_for_status()
            data = resp.json()
        images = data.get("images") or []
        if not images:
            raise CoverGenerationError("SD WebUI 未返回图片")
        raw = base64.b64decode(images[0].split(",", 1)[-1])
        if not raw:
            raise CoverGenerationError("SD WebUI 返回空图片")
        return raw

    def _openai_image(self, base_url: str, api_key: str, prompt: str, model: str) -> bytes:
        from backend.services.model_catalog import normalize_openai_base_url

        if not api_key:
            raise CoverGenerationError("云端生图需要配置 API Key")

        v1 = normalize_openai_base_url(base_url or "https://api.openai.com/v1")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        body: dict[str, Any] = {
            "model": model or "dall-e-3",
            "prompt": prompt,
            "n": 1,
            "size": "1792x1024",
            "response_format": "b64_json",
        }
        with _http_client(120.0) as client:
            resp = client.post(f"{v1}/images/generations", headers=headers, json=body)
            if resp.status_code >= 400:
                raise CoverGenerationError(f"生图 API 失败 HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()

        items = data.get("data") or []
        if not items:
            raise CoverGenerationError("生图 API 未返回 data")
        item = items[0]
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"])
        url = item.get("url")
        if url:
            with _http_client(60.0) as client:
                img_resp = client.get(url)
                img_resp.raise_for_status()
                return img_resp.content
        raise CoverGenerationError("生图 API 响应缺少图片数据")

    def _dashscope_image(self, base_url: str, api_key: str, prompt: str, model: str) -> bytes:
        if not api_key:
            raise CoverGenerationError("通义万相需要配置 API Key")

        base = (base_url or "https://dashscope.aliyuncs.com/api/v1").rstrip("/")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-DashScope-Async": "enable",
        }
        body: dict[str, Any] = {
            "model": model or "wanx2.1-t2i-turbo",
            "input": {"prompt": prompt},
            "parameters": {
                "size": "1024*1024",
                "n": 1,
                "prompt_extend": True,
                "watermark": False,
            },
        }

        with _http_client(120.0) as client:
            resp = client.post(
                f"{base}/services/aigc/text2image/image-synthesis",
                headers=headers,
                json=body,
            )
            if resp.status_code >= 400:
                raise CoverGenerationError(
                    f"通义万相提交失败 HTTP {resp.status_code}: {resp.text[:200]}"
                )
            submit = resp.json()
            task_id = (submit.get("output") or {}).get("task_id")
            if not task_id:
                raise CoverGenerationError("通义万相未返回 task_id")

            deadline = time.time() + 120.0
            while time.time() < deadline:
                task_resp = client.get(f"{base}/tasks/{task_id}", headers=headers)
                if task_resp.status_code >= 400:
                    raise CoverGenerationError(
                        f"通义万相任务查询失败 HTTP {task_resp.status_code}: {task_resp.text[:200]}"
                    )
                task_data = task_resp.json()
                output = task_data.get("output") or {}
                status = str(output.get("task_status") or "").upper()
                if status in ("SUCCEEDED", "SUCCESS"):
                    results = output.get("results") or []
                    if not results:
                        raise CoverGenerationError("通义万相任务成功但未返回图片")
                    item = results[0]
                    if item.get("b64_image"):
                        return base64.b64decode(item["b64_image"])
                    url = item.get("url")
                    if url:
                        img_resp = client.get(url)
                        img_resp.raise_for_status()
                        return img_resp.content
                    raise CoverGenerationError("通义万相响应缺少图片数据")
                if status in ("FAILED", "CANCELED", "CANCELLED"):
                    message = output.get("message") or output.get("code") or status
                    raise CoverGenerationError(f"通义万相任务失败: {message}")
                time.sleep(2.0)

        raise CoverGenerationError("通义万相任务超时")
