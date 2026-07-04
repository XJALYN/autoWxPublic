import json
import logging
import os
import time
from collections.abc import Callable
from typing import Any, Optional

import httpx

from backend.config import OLLAMA_BASE_URL, OPENAI_API_KEY
from backend.database import get_config
from backend.services.model_catalog import list_providers, normalize_openai_base_url, resolve_endpoint

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "AutoWeChat/1.0"


def _http_client(timeout: float = 15.0) -> httpx.Client:
    """Cloud/local API client. trust_env=False avoids broken system-proxy SSL EOF on macOS."""
    return httpx.Client(
        timeout=timeout,
        verify=True,
        http2=False,
        trust_env=False,
        headers={"User-Agent": DEFAULT_USER_AGENT},
    )


def _openai_v1_base(base_url: str) -> str:
    return normalize_openai_base_url(base_url or "https://api.openai.com/v1")


def _ssl_error_hint(detail: str) -> str:
    if "UNEXPECTED_EOF" in detail or "SSL" in detail.upper():
        return f"{detail} — 若已配置系统/环境代理，请检查代理可用性或暂时关闭后再试"
    return detail


def _elapsed_ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def _category_for_type(model_type: str) -> str:
    return {"text": "text", "reason": "reasoning", "image": "image", "ollama": "text"}.get(
        model_type, "text"
    )


def _resolve_provider_id(category: str, env: str, provider: str) -> str:
    if not provider:
        return ""
    pid = provider.strip().lower().replace(" ", "_").replace(".", "")
    for p in list_providers(category, env):
        if p["id"] == pid or p["name"].lower() == provider.strip().lower():
            return p["id"]
    lowered = provider.strip().lower()
    for p in list_providers(category, env):
        name = p["name"].lower()
        if lowered in name or name in lowered:
            return p["id"]
    return pid


class LLMService:
    def _rewrite_config(self) -> dict[str, Any]:
        return {
            "enabled": get_config("models.text_enabled", True),
            "env": get_config("models.text_env", "local"),
            "model": get_config("models.text_model", "mock"),
            "provider": get_config("models.text_provider", ""),
            "engine": get_config("models.text_engine", "ollama"),
            "base_url": get_config("models.text_base_url", OLLAMA_BASE_URL),
            "api_key": get_config("models.text_api_key", "") or OPENAI_API_KEY,
        }

    def rewrite(
        self,
        title: str,
        content: str,
        on_chunk: Optional[Callable[[str], None]] = None,
        prompt_override: Optional[str] = None,
    ) -> tuple[str, str]:
        """Returns (new_title, new_content). Uses mock if no provider configured."""
        cfg = self._rewrite_config()
        if not cfg["enabled"]:
            return title, content

        if on_chunk is not None:
            streamed = self.rewrite_stream(title, content, on_chunk, prompt_override=prompt_override)
            if streamed:
                return streamed

        if cfg["env"] == "cloud" and cfg["provider"] and cfg["model"] != "mock":
            if cfg["api_key"]:
                result = self._cloud_rewrite(
                    title, content, "text", cfg["provider"], cfg["model"], cfg["api_key"],
                    prompt_override=prompt_override,
                )
                if result:
                    return result

        if cfg["env"] == "local" and cfg["model"] != "mock":
            result = self._local_rewrite(
                title, content, "text", cfg["engine"], cfg["model"], cfg["base_url"],
                prompt_override=prompt_override,
            )
            if result:
                return result

        return self._mock_rewrite(title, content, on_chunk)

    def rewrite_stream(
        self,
        title: str,
        content: str,
        on_chunk: Callable[[str], None],
        prompt_override: Optional[str] = None,
    ) -> Optional[tuple[str, str]]:
        """Stream tokens via on_chunk; returns parsed (title, content) or None to fall back."""
        cfg = self._rewrite_config()
        if not cfg["enabled"]:
            return title, content

        if cfg["env"] == "cloud" and cfg["provider"] and cfg["model"] != "mock":
            if cfg["api_key"]:
                result = self._cloud_rewrite_stream(
                    title, content, "text", cfg["provider"], cfg["model"], cfg["api_key"], on_chunk,
                    prompt_override=prompt_override,
                )
                if result:
                    return result

        if cfg["env"] == "local" and cfg["model"] != "mock":
            result = self._local_rewrite_stream(
                title, content, "text", cfg["engine"], cfg["model"], cfg["base_url"], on_chunk,
                prompt_override=prompt_override,
            )
            if result:
                return result

        return self._mock_rewrite(title, content, on_chunk)

    def _split_rewrite_text(self, text: str, title: str, content: str) -> tuple[str, str]:
        lines = text.strip().split("\n", 1)
        new_title = lines[0].lstrip("# ").strip() or title
        new_content = lines[1].strip() if len(lines) > 1 else text.strip()
        return new_title, new_content or content

    def _emit_chunks(self, text: str, on_chunk: Optional[Callable[[str], None]]) -> None:
        if not on_chunk or not text:
            return
        step = max(1, len(text) // 24)
        delay = 0.0 if os.getenv("AUTOWECHAT_TEST") == "1" else 0.02
        for i in range(0, len(text), step):
            on_chunk(text[i : i + step])
            if delay:
                time.sleep(delay)

    def _mock_rewrite(
        self, title: str, content: str, on_chunk: Optional[Callable[[str], None]] = None
    ) -> tuple[str, str]:
        new_title = f"【精选】{title}" if not title.startswith("【") else title
        snippet = content[:200] if content else "暂无正文"
        new_content = f"{snippet}\n\n---\n本文由 AutoWeChat 本地 AI 改写（Mock 模式）。"
        full = f"{new_title}\n\n{new_content}"
        self._emit_chunks(full, on_chunk)
        return new_title, new_content

    def _local_rewrite(
        self,
        title: str,
        content: str,
        category: str,
        engine: str,
        model: str,
        base_url: str,
        prompt_override: Optional[str] = None,
    ) -> Optional[tuple[str, str]]:
        endpoint = resolve_endpoint(category, "local", engine)
        api_type = endpoint["api_type"] if endpoint else "ollama"
        if api_type == "ollama":
            return self._ollama_rewrite(title, content, model, base_url, prompt_override=prompt_override)
        return self._openai_compatible_rewrite(
            title, content, model, base_url, api_key="", category=category,
            prompt_override=prompt_override,
        )

    def _local_rewrite_stream(
        self,
        title: str,
        content: str,
        category: str,
        engine: str,
        model: str,
        base_url: str,
        on_chunk: Callable[[str], None],
        prompt_override: Optional[str] = None,
    ) -> Optional[tuple[str, str]]:
        endpoint = resolve_endpoint(category, "local", engine)
        api_type = endpoint["api_type"] if endpoint else "ollama"
        if api_type == "ollama":
            return self._ollama_rewrite_stream(
                title, content, model, base_url, on_chunk, prompt_override=prompt_override
            )
        return self._openai_compatible_rewrite_stream(
            title, content, model, base_url, api_key="", category=category, on_chunk=on_chunk,
            prompt_override=prompt_override,
        )

    def _cloud_rewrite(
        self,
        title: str,
        content: str,
        category: str,
        provider: str,
        model: str,
        api_key: str,
        prompt_override: Optional[str] = None,
    ) -> Optional[tuple[str, str]]:
        endpoint = resolve_endpoint(category, "cloud", provider)
        if not endpoint or not endpoint.get("url"):
            logger.warning("Unknown cloud provider: %s", provider)
            return None
        api_type = endpoint["api_type"]
        if api_type == "anthropic":
            return self._anthropic_rewrite(title, content, model, api_key, endpoint["url"])
        return self._openai_compatible_rewrite(
            title, content, model, endpoint["url"], api_key, category=category,
            prompt_override=prompt_override,
        )

    def _cloud_rewrite_stream(
        self,
        title: str,
        content: str,
        category: str,
        provider: str,
        model: str,
        api_key: str,
        on_chunk: Callable[[str], None],
        prompt_override: Optional[str] = None,
    ) -> Optional[tuple[str, str]]:
        endpoint = resolve_endpoint(category, "cloud", provider)
        if not endpoint or not endpoint.get("url"):
            logger.warning("Unknown cloud provider: %s", provider)
            return None
        api_type = endpoint["api_type"]
        if api_type == "anthropic":
            result = self._anthropic_rewrite(title, content, model, api_key, endpoint["url"])
            if result:
                self._emit_chunks(f"{result[0]}\n\n{result[1]}", on_chunk)
            return result
        return self._openai_compatible_rewrite_stream(
            title, content, model, endpoint["url"], api_key, category=category, on_chunk=on_chunk,
            prompt_override=prompt_override,
        )

    def _rewrite_user_prompt(self, title: str, content: str, prompt_override: Optional[str] = None) -> str:
        if prompt_override:
            return f"{prompt_override}\n\n标题: {title}\n正文: {content[:2000]}"
        return (
            "请将以下文章改写为适合微信公众号发布的风格。"
            "第一行输出标题，空一行后输出正文。"
            "正文使用 Markdown：## 小节标题、> 引用、- 列表、**加粗**；"
            "重要观点可用「【重点】」开头单独成段。不要输出 HTML。\n\n"
            f"标题: {title}\n\n{content[:2000]}"
        )

    def _ollama_rewrite(
        self,
        title: str,
        content: str,
        model: str,
        base_url: str = OLLAMA_BASE_URL,
        prompt_override: Optional[str] = None,
    ) -> Optional[tuple[str, str]]:
        if prompt_override:
            prompt = f"{prompt_override}\n\n标题: {title}\n正文: {content[:1500]}"
        else:
            prompt = (
                "请将以下文章改写为适合微信公众号发布的风格，输出 JSON 格式 "
                '{"title":"...", "content":"..."}。'
                "content 使用 Markdown（## 标题、> 引用、- 列表、**加粗**），不要 HTML。\n"
                f"标题: {title}\n正文: {content[:1500]}"
            )
        url = base_url.rstrip("/")
        try:
            with _http_client(30.0) as client:
                resp = client.post(
                    f"{url}/api/generate",
                    json={"model": model, "prompt": prompt, "stream": False},
                )
                if resp.status_code != 200:
                    logger.warning("Ollama unavailable: %s", resp.status_code)
                    return None
                text = resp.json().get("response", "")
                return self._parse_rewrite_response(text, title, content)
        except Exception as exc:
            logger.warning("Ollama call failed: %s", exc)
        return None

    def _ollama_rewrite_stream(
        self,
        title: str,
        content: str,
        model: str,
        base_url: str,
        on_chunk: Callable[[str], None],
        prompt_override: Optional[str] = None,
    ) -> Optional[tuple[str, str]]:
        if prompt_override:
            prompt = f"{prompt_override}\n\n标题: {title}\n正文: {content[:1500]}"
        else:
            prompt = (
                "请将以下文章改写为适合微信公众号发布的风格，输出 JSON 格式 "
                '{"title":"...", "content":"..."}。'
                "content 使用 Markdown（## 标题、> 引用、- 列表、**加粗**），不要 HTML。\n"
                f"标题: {title}\n正文: {content[:1500]}"
            )
        url = base_url.rstrip("/")
        parts: list[str] = []
        try:
            with _http_client(120.0) as client:
                with client.stream(
                    "POST",
                    f"{url}/api/generate",
                    json={"model": model, "prompt": prompt, "stream": True},
                ) as resp:
                    if resp.status_code != 200:
                        logger.warning("Ollama stream unavailable: %s", resp.status_code)
                        return None
                    for line in resp.iter_lines():
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        chunk = data.get("response", "")
                        if chunk:
                            parts.append(chunk)
                            on_chunk(chunk)
                        if data.get("done"):
                            break
            text = "".join(parts)
            parsed = self._parse_rewrite_response(text, title, content)
            if parsed:
                return parsed
            return self._split_rewrite_text(text, title, content)
        except Exception as exc:
            logger.warning("Ollama stream failed: %s", exc)
        return None

    def _openai_compatible_rewrite(
        self,
        title: str,
        content: str,
        model: str,
        base_url: str,
        api_key: str,
        category: str = "text",
        prompt_override: Optional[str] = None,
    ) -> Optional[tuple[str, str]]:
        v1_base = _openai_v1_base(base_url)
        chat_url = f"{v1_base}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            with _http_client(60.0) as client:
                resp = client.post(
                    chat_url,
                    headers=headers,
                    json={
                        "model": model or "gpt-4o-mini",
                        "messages": [{"role": "user", "content": self._rewrite_user_prompt(title, content, prompt_override)}],
                    },
                )
                if resp.status_code == 200:
                    text = resp.json()["choices"][0]["message"]["content"]
                    return self._split_rewrite_text(text, title, content)
                logger.warning("OpenAI-compatible call failed (%s): %s", category, resp.status_code)
        except Exception as exc:
            logger.warning("OpenAI-compatible call failed: %s", exc)
        return None

    def _openai_compatible_rewrite_stream(
        self,
        title: str,
        content: str,
        model: str,
        base_url: str,
        api_key: str,
        category: str = "text",
        on_chunk: Optional[Callable[[str], None]] = None,
        prompt_override: Optional[str] = None,
    ) -> Optional[tuple[str, str]]:
        v1_base = _openai_v1_base(base_url)
        chat_url = f"{v1_base}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        parts: list[str] = []
        try:
            with _http_client(120.0) as client:
                with client.stream(
                    "POST",
                    chat_url,
                    headers=headers,
                    json={
                        "model": model or "gpt-4o-mini",
                        "messages": [{"role": "user", "content": self._rewrite_user_prompt(title, content, prompt_override)}],
                        "stream": True,
                    },
                ) as resp:
                    if resp.status_code != 200:
                        logger.warning(
                            "OpenAI-compatible stream failed (%s): %s", category, resp.status_code
                        )
                        return None
                    for line in resp.iter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            data = json.loads(payload)
                        except json.JSONDecodeError:
                            continue
                        delta = data.get("choices", [{}])[0].get("delta", {})
                        chunk = delta.get("content") or ""
                        if chunk:
                            parts.append(chunk)
                            if on_chunk:
                                on_chunk(chunk)
            text = "".join(parts)
            if text:
                return self._split_rewrite_text(text, title, content)
        except Exception as exc:
            logger.warning("OpenAI-compatible stream failed: %s", exc)
        return None

    def _anthropic_rewrite(
        self, title: str, content: str, model: str, api_key: str, base_url: str
    ) -> Optional[tuple[str, str]]:
        url = f"{base_url.rstrip('/')}/v1/messages"
        try:
            with _http_client(60.0) as client:
                resp = client.post(
                    url,
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model or "claude-3-5-sonnet-20241022",
                        "max_tokens": 4096,
                        "messages": [
                            {
                                "role": "user",
                                "content": (
                                    f"Rewrite for WeChat article. Title on first line, body after.\n"
                                    f"Title: {title}\n\n{content[:2000]}"
                                ),
                            }
                        ],
                    },
                )
                if resp.status_code == 200:
                    text = resp.json()["content"][0]["text"]
                    lines = text.strip().split("\n", 1)
                    new_title = lines[0].lstrip("# ").strip()
                    new_content = lines[1].strip() if len(lines) > 1 else text
                    return new_title, new_content
                logger.warning("Anthropic call failed: %s", resp.status_code)
        except Exception as exc:
            logger.warning("Anthropic call failed: %s", exc)
        return None

    def _parse_rewrite_response(
        self, text: str, title: str, content: str
    ) -> Optional[tuple[str, str]]:
        if "title" in text and "content" in text:
            start = text.find("{")
            end = text.rfind("}") + 1
            if start >= 0 and end > start:
                try:
                    data = json.loads(text[start:end])
                    return data.get("title", title), data.get("content", content)
                except json.JSONDecodeError:
                    pass
        return None

    def complete(self, prompt: str) -> Optional[str]:
        """Single-turn text completion for auxiliary tasks (e.g. mind map JSON)."""
        cfg = self._rewrite_config()
        if not cfg["enabled"] or cfg["model"] == "mock":
            return None
        if cfg["env"] == "cloud" and cfg["provider"] and cfg["api_key"]:
            endpoint = resolve_endpoint("text", "cloud", cfg["provider"])
            if endpoint and endpoint.get("url"):
                base = _openai_v1_base(endpoint["url"])
                headers = {"Content-Type": "application/json", "Authorization": f"Bearer {cfg['api_key']}"}
                try:
                    with _http_client(60.0) as client:
                        resp = client.post(
                            f"{base}/chat/completions",
                            headers=headers,
                            json={
                                "model": cfg["model"],
                                "messages": [{"role": "user", "content": prompt}],
                            },
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            return data["choices"][0]["message"]["content"]
                except Exception as exc:
                    logger.warning("Cloud complete failed: %s", exc)
                    return None
        if cfg["env"] == "local" and cfg["model"] != "mock":
            url = (cfg["base_url"] or OLLAMA_BASE_URL).rstrip("/")
            try:
                with _http_client(90.0) as client:
                    resp = client.post(
                        f"{url}/api/generate",
                        json={"model": cfg["model"], "prompt": prompt, "stream": False},
                    )
                    if resp.status_code == 200:
                        return resp.json().get("response")
            except Exception as exc:
                logger.warning("Ollama complete failed: %s", exc)
        return None

    def chat(self, message: str) -> str:
        """Simple assistant reply for UI AI panel."""
        lower = message.lower()
        if any(k in lower for k in ["帮助", "help", "能做什么"]):
            return (
                "我可以帮你：\n"
                "• 导航到各页面（仪表盘、账号、任务、日志、设置）\n"
                "• 开始/取消任务\n"
                "• 查看当前状态\n"
                "• 切换设置开关\n"
                "试试：「打开任务监控」「开始任务」「当前状态」"
            )
        return f"收到：「{message}」。请使用具体指令，如「打开设置」「开始任务」。"

    def test_connection(self, config: dict[str, Any]) -> dict[str, Any]:
        model_type = (config.get("type") or "text").lower()
        env = (config.get("env") or "local").lower()
        provider = config.get("provider") or ""
        model = config.get("model") or ""
        base_url = (config.get("base_url") or "").strip()
        api_key = (config.get("api_key") or "").strip()
        category = _category_for_type(model_type)

        if env == "cloud":
            if not api_key:
                return {
                    "ok": True,
                    "message": "未配置 API Key，使用 Mock 模式",
                    "detail": "mock",
                }
            provider_id = _resolve_provider_id(category, "cloud", provider)
            endpoint = resolve_endpoint(category, "cloud", provider_id)
            base = base_url or (endpoint["url"] if endpoint else "")
            if endpoint and endpoint.get("api_type") == "anthropic":
                return self._test_anthropic(base, api_key, model)
            return self._test_openai_compatible(base, api_key, model)

        provider_id = _resolve_provider_id(category, "local", provider)
        endpoint = resolve_endpoint(category, "local", provider_id)
        base = base_url or (endpoint["url"] if endpoint else "") or OLLAMA_BASE_URL
        api_type = endpoint.get("api_type") if endpoint else "ollama"

        if api_type == "ollama" or model_type == "ollama":
            return self._test_ollama(base, model)
        if api_type == "sdwebui":
            return self._test_sd_webui(base, model)
        if api_type == "comfyui":
            return self._test_comfyui(base)
        return self._test_openai_compatible(base, "", model)

    def _test_ollama(self, base_url: str, model: Optional[str]) -> dict[str, Any]:
        base = base_url.rstrip("/")
        start = time.perf_counter()
        try:
            with _http_client(10.0) as client:
                resp = client.get(f"{base}/api/tags")
                if resp.status_code != 200:
                    resp = client.get(f"{base}/api/version")
                latency = _elapsed_ms(start)
                if resp.status_code != 200:
                    return {
                        "ok": False,
                        "message": "Ollama 连接失败",
                        "latency_ms": latency,
                        "detail": f"HTTP {resp.status_code}",
                    }
                data = resp.json()
                detail_parts = []
                if "version" in data:
                    detail_parts.append(f"version {data['version']}")
                models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                if model and models and model not in models:
                    return {
                        "ok": False,
                        "message": f"模型 {model} 未安装",
                        "latency_ms": latency,
                        "detail": f"已安装: {', '.join(models[:5])}"
                        + ("..." if len(models) > 5 else ""),
                    }
                if models:
                    detail_parts.append(f"{len(models)} 个模型")
                return {
                    "ok": True,
                    "message": "Ollama 连接成功",
                    "latency_ms": latency,
                    "detail": " · ".join(detail_parts) if detail_parts else None,
                }
        except Exception as exc:
            return {
                "ok": False,
                "message": "Ollama 连接失败",
                "latency_ms": _elapsed_ms(start),
                "detail": str(exc),
            }

    def _test_openai_compatible(
        self, base_url: str, api_key: str, model: Optional[str]
    ) -> dict[str, Any]:
        v1_base = _openai_v1_base(base_url)
        start = time.perf_counter()
        headers: dict[str, str] = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        test_model = model or "deepseek-chat" if "deepseek.com" in v1_base else (model or "gpt-4o-mini")
        try:
            with _http_client(15.0) as client:
                resp = client.get(f"{v1_base}/models", headers=headers)
                latency = _elapsed_ms(start)
                if resp.status_code == 401:
                    return {
                        "ok": False,
                        "message": "API Key 无效",
                        "latency_ms": latency,
                        "detail": "HTTP 401",
                    }
                if resp.status_code != 200:
                    resp = client.post(
                        f"{v1_base}/chat/completions",
                        headers={**headers, "Content-Type": "application/json"},
                        json={
                            "model": test_model,
                            "messages": [{"role": "user", "content": "ping"}],
                            "max_tokens": 1,
                        },
                    )
                    latency = _elapsed_ms(start)
                    if resp.status_code == 401:
                        return {
                            "ok": False,
                            "message": "API Key 无效",
                            "latency_ms": latency,
                            "detail": "HTTP 401",
                        }
                    if resp.status_code not in (200, 201):
                        return {
                            "ok": False,
                            "message": "云端 API 连接失败",
                            "latency_ms": latency,
                            "detail": f"HTTP {resp.status_code}",
                        }
                    return {
                        "ok": True,
                        "message": "API 连接成功",
                        "latency_ms": latency,
                        "detail": model or "chat/completions OK",
                    }

                payload = resp.json()
                model_ids = [
                    m.get("id", "")
                    for m in payload.get("data", [])
                    if isinstance(m, dict) and m.get("id")
                ]
                detail = f"{len(model_ids)} 个模型" if model_ids else "models OK"
                if model and model_ids and model not in model_ids:
                    detail = f"未在列表中找到 {model}，但 API 可用"
                return {
                    "ok": True,
                    "message": "API 连接成功",
                    "latency_ms": latency,
                    "detail": detail,
                }
        except Exception as exc:
            return {
                "ok": False,
                "message": "API 连接失败",
                "latency_ms": _elapsed_ms(start),
                "detail": _ssl_error_hint(str(exc)),
            }

    def _test_anthropic(self, base_url: str, api_key: str, model: Optional[str]) -> dict[str, Any]:
        base = base_url.rstrip("/")
        start = time.perf_counter()
        try:
            with _http_client(15.0) as client:
                resp = client.post(
                    f"{base}/v1/messages",
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model or "claude-3-5-haiku-20241022",
                        "max_tokens": 1,
                        "messages": [{"role": "user", "content": "ping"}],
                    },
                )
                latency = _elapsed_ms(start)
                if resp.status_code in (200, 201):
                    return {
                        "ok": True,
                        "message": "Anthropic API 连接成功",
                        "latency_ms": latency,
                        "detail": model or "messages OK",
                    }
                if resp.status_code == 401:
                    return {
                        "ok": False,
                        "message": "API Key 无效",
                        "latency_ms": latency,
                        "detail": "HTTP 401",
                    }
                return {
                    "ok": False,
                    "message": "Anthropic API 连接失败",
                    "latency_ms": latency,
                    "detail": f"HTTP {resp.status_code}",
                }
        except Exception as exc:
            return {
                "ok": False,
                "message": "Anthropic API 连接失败",
                "latency_ms": _elapsed_ms(start),
                "detail": str(exc),
            }

    def _test_sd_webui(self, base_url: str, model: Optional[str]) -> dict[str, Any]:
        base = base_url.rstrip("/")
        start = time.perf_counter()
        try:
            with _http_client(10.0) as client:
                resp = client.get(f"{base}/sdapi/v1/options")
                latency = _elapsed_ms(start)
                if resp.status_code != 200:
                    return {
                        "ok": False,
                        "message": "SD WebUI 连接失败",
                        "latency_ms": latency,
                        "detail": f"HTTP {resp.status_code}",
                    }
                checkpoint = resp.json().get("sd_model_checkpoint", "")
                detail = checkpoint or "options OK"
                if model and checkpoint and model.lower() not in checkpoint.lower():
                    detail = f"当前 checkpoint: {checkpoint}"
                return {
                    "ok": True,
                    "message": "SD WebUI 连接成功",
                    "latency_ms": latency,
                    "detail": detail,
                }
        except Exception as exc:
            return {
                "ok": False,
                "message": "SD WebUI 连接失败",
                "latency_ms": _elapsed_ms(start),
                "detail": str(exc),
            }

    def _test_comfyui(self, base_url: str) -> dict[str, Any]:
        base = base_url.rstrip("/")
        start = time.perf_counter()
        try:
            with _http_client(10.0) as client:
                resp = client.get(f"{base}/system_stats")
                latency = _elapsed_ms(start)
                if resp.status_code != 200:
                    resp = client.get(f"{base}/")
                    latency = _elapsed_ms(start)
                    if resp.status_code >= 400:
                        return {
                            "ok": False,
                            "message": "ComfyUI 连接失败",
                            "latency_ms": latency,
                            "detail": f"HTTP {resp.status_code}",
                        }
                return {
                    "ok": True,
                    "message": "ComfyUI 连接成功",
                    "latency_ms": latency,
                    "detail": "system_stats OK" if resp.status_code == 200 else "HTTP OK",
                }
        except Exception as exc:
            return {
                "ok": False,
                "message": "ComfyUI 连接失败",
                "latency_ms": _elapsed_ms(start),
                "detail": str(exc),
            }
