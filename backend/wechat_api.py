"""WeChat Official Account API URL helpers."""

import json
import os
import socket
from urllib.parse import urlparse

import httpx

from backend.database import get_config

DEFAULT_WECHAT_API_BASE = "http://api.weixin.linquaner.com"
DEFAULT_PROXY_HOST = "api.weixin.linquaner.com"
# Used when DNS lookup fails (e.g. offline dev); update if proxy IP changes.
FALLBACK_PROXY_IPS: list[str] = []


def get_wechat_api_base() -> str:
    """Resolve WeChat API base URL: env WECHAT_API_BASE > SQLite config > default."""
    env_val = os.environ.get("WECHAT_API_BASE", "").strip()
    if env_val:
        return env_val.rstrip("/")
    config_val = get_config("publish.wechat_api_base", DEFAULT_WECHAT_API_BASE)
    if config_val:
        return str(config_val).strip().rstrip("/")
    return DEFAULT_WECHAT_API_BASE


def wechat_api_url(path: str) -> str:
    """Build full WeChat API URL. path should be like /cgi-bin/token."""
    base = get_wechat_api_base()
    if not path.startswith("/"):
        path = "/" + path
    return f"{base}{path}"


def parse_wechat_response(resp: httpx.Response) -> dict:
    """Parse WeChat proxy JSON; raise ValueError with actionable detail on failure."""
    text = (resp.text or "").strip()
    if not text:
        raise ValueError(
            f"微信 API 返回空响应 (HTTP {resp.status_code})，请检查代理地址与白名单: {get_wechat_api_base()}"
        )
    try:
        return resp.json()
    except json.JSONDecodeError as exc:
        snippet = text[:200].replace("\n", " ")
        raise ValueError(
            f"微信 API 返回非 JSON (HTTP {resp.status_code}): {snippet}"
        ) from exc


def wechat_http_client(timeout: float = 15.0) -> httpx.Client:
    """WeChat API HTTP client. trust_env=False avoids system proxy 502/empty responses."""
    return httpx.Client(timeout=timeout, trust_env=False)


def _resolve_host_ips(hostname: str) -> list[str]:
    ips: list[str] = []
    try:
        for res in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = res[4][0]
            if ip not in ips:
                ips.append(ip)
    except (socket.gaierror, OSError):
        pass
    return ips


def get_whitelist_info() -> dict:
    """Return proxy host/IPs for WeChat official account IP whitelist setup."""
    base = get_wechat_api_base()
    parsed = urlparse(base if "://" in base else f"http://{base}")
    host = parsed.hostname or DEFAULT_PROXY_HOST
    ips = _resolve_host_ips(host)
    if not ips and FALLBACK_PROXY_IPS:
        ips = list(FALLBACK_PROXY_IPS)
    hint = (
        f"通过代理 {base} 调用微信接口，需将代理服务器 IP 加入公众号白名单。"
    )
    return {
        "proxy_host": host,
        "proxy_base": base,
        "proxy_ips": ips,
        "hint": hint,
    }
