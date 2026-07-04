import html
import json
import re
from datetime import datetime, timezone
from typing import Any, Optional

from backend.crypto_util import decrypt_text, encrypt_text, mask_secret
from backend.database import get_config, get_conn, utc_now
from backend.services.llm import LLMService


def _parse_json_field(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return default


def _format_task(row: dict) -> dict:
    item = dict(row)
    item["step_details"] = _parse_json_field(item.get("step_details"), None)
    return item


def _format_profile(row: dict) -> dict:
    item = dict(row)
    item["enabled"] = bool(item.get("enabled", 1))
    item["rss_feeds"] = _parse_json_field(item.get("rss_feeds"), [])
    item["crawl_urls"] = _parse_json_field(item.get("crawl_urls"), [])
    if item.get("footer_follow_enabled") is not None:
        item["footer_follow_enabled"] = bool(item["footer_follow_enabled"])
    if item.get("footer_mindmap_enabled") is not None:
        item["footer_mindmap_enabled"] = bool(item["footer_mindmap_enabled"])
    return item


def list_profiles() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT p.*, a.name AS account_name FROM task_profiles p
               LEFT JOIN accounts a ON p.account_id = a.id ORDER BY p.id"""
        ).fetchall()
    return [_format_profile(dict(r)) for r in rows]


def get_profile(profile_id: int) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute(
            """SELECT p.*, a.name AS account_name FROM task_profiles p
               LEFT JOIN accounts a ON p.account_id = a.id WHERE p.id = ?""",
            (profile_id,),
        ).fetchone()
    return _format_profile(dict(row)) if row else None


def create_profile(data: dict) -> dict:
    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO task_profiles (
                name, account_id, enabled, rss_feeds, crawl_urls, schedule_cron,
                prompt_override, publish_mode, footer_follow_enabled, footer_mindmap_enabled,
                footer_card_style, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                data["name"],
                data["account_id"],
                1 if data.get("enabled", True) else 0,
                json.dumps(data.get("rss_feeds") or []),
                json.dumps(data.get("crawl_urls") or []),
                data.get("schedule_cron"),
                data.get("prompt_override"),
                data.get("publish_mode"),
                None if data.get("footer_follow_enabled") is None else (1 if data["footer_follow_enabled"] else 0),
                None if data.get("footer_mindmap_enabled") is None else (1 if data["footer_mindmap_enabled"] else 0),
                data.get("footer_card_style"),
                now,
                now,
            ),
        )
        profile_id = cur.lastrowid
    return get_profile(profile_id)


def update_profile(profile_id: int, data: dict) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM task_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row:
            return None
        fields = []
        values = []
        for key in ("name", "account_id", "schedule_cron", "prompt_override", "publish_mode"):
            if key in data and data[key] is not None:
                fields.append(f"{key} = ?")
                values.append(data[key])
        if "enabled" in data and data["enabled"] is not None:
            fields.append("enabled = ?")
            values.append(1 if data["enabled"] else 0)
        if "rss_feeds" in data and data["rss_feeds"] is not None:
            fields.append("rss_feeds = ?")
            values.append(json.dumps(data["rss_feeds"]))
        if "crawl_urls" in data and data["crawl_urls"] is not None:
            fields.append("crawl_urls = ?")
            values.append(json.dumps(data["crawl_urls"]))
        if "footer_follow_enabled" in data:
            fields.append("footer_follow_enabled = ?")
            val = data["footer_follow_enabled"]
            values.append(None if val is None else (1 if val else 0))
        if "footer_mindmap_enabled" in data:
            fields.append("footer_mindmap_enabled = ?")
            val = data["footer_mindmap_enabled"]
            values.append(None if val is None else (1 if val else 0))
        if "footer_card_style" in data:
            fields.append("footer_card_style = ?")
            values.append(data["footer_card_style"])
        if not fields:
            return get_profile(profile_id)
        fields.append("updated_at = ?")
        values.append(utc_now())
        conn.execute(
            f"UPDATE task_profiles SET {', '.join(fields)} WHERE id = ?",
            (*values, profile_id),
        )
    return get_profile(profile_id)


def delete_profile(profile_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM task_profiles WHERE id = ?", (profile_id,))
        return cur.rowcount > 0


def get_default_publish_context() -> tuple[Optional[int], Optional[int]]:
    """Return (account_id, profile_id) from the first enabled task profile."""
    with get_conn() as conn:
        row = conn.execute(
            """SELECT id, account_id FROM task_profiles
               WHERE enabled = 1 AND account_id IS NOT NULL
               ORDER BY id LIMIT 1"""
        ).fetchone()
    if not row:
        return None, None
    return row["account_id"], row["id"]


def get_enabled_profiles_with_schedule() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT p.*, a.name AS account_name FROM task_profiles p
               LEFT JOIN accounts a ON p.account_id = a.id
               WHERE p.enabled = 1 AND p.schedule_cron IS NOT NULL AND p.schedule_cron != '' AND p.schedule_cron != '—'
               ORDER BY p.id"""
        ).fetchall()
    return [_format_profile(dict(r)) for r in rows]


def get_task(task_id: int) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute(
            """SELECT t.*, a.name AS account_name, p.name AS profile_name
               FROM tasks t
               LEFT JOIN accounts a ON t.account_id = a.id
               LEFT JOIN task_profiles p ON t.profile_id = p.id
               WHERE t.id = ?""",
            (task_id,),
        ).fetchone()
    return _format_task(dict(row)) if row else None


def get_article(article_id: int, include_content: bool = False) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute(
            """SELECT a.*, acc.name AS account_name, t.step_details AS task_step_details
               FROM articles a
               LEFT JOIN accounts acc ON a.account_id = acc.id
               LEFT JOIN tasks t ON a.task_id = t.id
               WHERE a.id = ?""",
            (article_id,),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["pipeline_detail"] = _parse_json_field(item.get("pipeline_detail"), {"transitions": []})
    task_steps = _parse_json_field(item.pop("task_step_details", None), None)
    content = item.get("content")
    if not include_content:
        item.pop("content", None)
        item["content_preview"] = _snippet_text(item.get("summary") or content or "", 200)
    else:
        item["content_preview"] = _snippet_text(item.get("summary") or content or "", 200)
    if task_steps and item.get("task_id"):
        aid = item["id"]
        item["pipeline_from_task"] = _article_pipeline_from_task(task_steps, aid, item)
    return item


def _format_article_list_item(row: dict) -> dict:
    item = dict(row)
    content = item.pop("content", None)
    item["content_preview"] = _snippet_text(item.get("summary") or content or "", 120)
    return item


def list_articles(
    page: int = 1,
    page_size: int = 20,
    search: Optional[str] = None,
    status: Optional[str] = None,
    account_id: Optional[int] = None,
) -> dict:
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    offset = (page - 1) * page_size
    where: list[str] = []
    params: list[Any] = []
    if search:
        where.append("(a.title LIKE ? OR a.summary LIKE ? OR a.source LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like])
    if status:
        where.append("a.status = ?")
        params.append(status)
    if account_id is not None:
        where.append("a.account_id = ?")
        params.append(account_id)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    with get_conn() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM articles a {clause}",
            params,
        ).fetchone()["c"]
        rows = conn.execute(
            f"""SELECT a.id, a.title, a.original_title, a.source, a.source_url, a.summary,
                       a.status, a.account_id, a.task_id, a.cover_url, a.created_at, a.updated_at,
                       a.content, acc.name AS account_name
                FROM articles a
                LEFT JOIN accounts acc ON a.account_id = acc.id
                {clause}
                ORDER BY a.id DESC
                LIMIT ? OFFSET ?""",
            (*params, page_size, offset),
        ).fetchall()
    return {
        "articles": [_format_article_list_item(dict(r)) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def create_article(data: dict) -> dict:
    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO articles (
                title, original_title, source, source_url, content, summary, status,
                account_id, cover_url, pipeline_detail, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                data["title"],
                data.get("original_title") or data["title"],
                data.get("source"),
                data.get("source_url"),
                data.get("content"),
                data.get("summary"),
                data.get("status") or "draft",
                data.get("account_id"),
                data.get("cover_url"),
                json.dumps({"transitions": []}, ensure_ascii=False),
                now,
                now,
            ),
        )
        article_id = cur.lastrowid
    return get_article(article_id, include_content=True)


def update_article(article_id: int, data: dict) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM articles WHERE id = ?", (article_id,)).fetchone()
        if not row:
            return None
        fields = []
        values = []
        for key in ("title", "content", "summary", "status", "account_id", "cover_url"):
            if key in data and data[key] is not None:
                fields.append(f"{key} = ?")
                values.append(data[key])
        if not fields:
            return get_article(article_id, include_content=True)
        fields.append("updated_at = ?")
        values.append(utc_now())
        conn.execute(
            f"UPDATE articles SET {', '.join(fields)} WHERE id = ?",
            (*values, article_id),
        )
    return get_article(article_id, include_content=True)


def delete_article(article_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
        return cur.rowcount > 0


def bulk_delete_articles(ids: Optional[list[int]] = None, status: Optional[str] = None) -> int:
    with get_conn() as conn:
        if ids:
            placeholders = ",".join("?" * len(ids))
            cur = conn.execute(f"DELETE FROM articles WHERE id IN ({placeholders})", ids)
            return cur.rowcount
        if status:
            cur = conn.execute("DELETE FROM articles WHERE status = ?", (status,))
            return cur.rowcount
    return 0


def _snippet_text(text: str, max_len: int = 120) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    raw = html.unescape(raw)
    if "<" in raw and ">" in raw:
        raw = re.sub(r"<[^>]+>", " ", raw)
    clean = re.sub(r"\s+", " ", raw).strip()
    if not clean:
        return ""
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def _article_pipeline_from_task(task_steps: dict, article_id: int, article: dict) -> dict:
    """Extract per-article pipeline slices from task step_details."""
    result: dict[str, Any] = {}
    for stage in ("collect", "generate", "cover", "quality", "footer", "publish"):
        block = task_steps.get(stage) or {}
        items = block.get("items") or []
        match = next((x for x in items if x.get("article_id") == article_id), None)
        if not match and stage == "collect":
            match = next(
                (
                    x
                    for x in items
                    if x.get("url") == article.get("source_url") or x.get("title") == article.get("title")
                ),
                None,
            )
        if match:
            result[stage] = match
    return result


def list_accounts() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM accounts ORDER BY id").fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["app_id_masked"] = mask_secret(item.get("app_id") or "")
        item.pop("app_secret_enc", None)
        item.pop("cookie_enc", None)
        result.append(item)
    return result


def create_account(data: dict) -> dict:
    now = utc_now()
    secret_enc = encrypt_text(data.get("app_secret") or "")
    cookie_enc = encrypt_text(data.get("cookie") or "")
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO accounts (name, auth_type, app_id, app_secret_enc, cookie_enc, status, last_refresh,
               avatar_url, qr_code_url, guide_text, account_slogan, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)""",
            (
                data["name"],
                data.get("auth_type", "appid"),
                data.get("app_id"),
                secret_enc,
                cookie_enc,
                now,
                data.get("avatar_url"),
                data.get("qr_code_url"),
                data.get("guide_text"),
                data.get("account_slogan"),
                now,
                now,
            ),
        )
        account_id = cur.lastrowid
        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    item = dict(row)
    item["app_id_masked"] = mask_secret(item.get("app_id") or "")
    item.pop("app_secret_enc", None)
    item.pop("cookie_enc", None)
    return item


def update_account(account_id: int, data: dict) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            return None
        fields = []
        values = []
        for key in ("name", "auth_type", "app_id", "status", "last_refresh", "avatar_url", "qr_code_url", "guide_text", "account_slogan"):
            if key in data and data[key] is not None:
                fields.append(f"{key} = ?")
                values.append(data[key])
        if data.get("app_secret"):
            fields.append("app_secret_enc = ?")
            values.append(encrypt_text(data["app_secret"]))
        if data.get("cookie"):
            fields.append("cookie_enc = ?")
            values.append(encrypt_text(data["cookie"]))
        if not fields:
            return dict(row)
        fields.append("updated_at = ?")
        values.append(utc_now())
        conn.execute(f"UPDATE accounts SET {', '.join(fields)} WHERE id = ?", (*values, account_id))
        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    item = dict(row)
    item["app_id_masked"] = mask_secret(item.get("app_id") or "")
    item.pop("app_secret_enc", None)
    item.pop("cookie_enc", None)
    return item


def delete_account(account_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        return cur.rowcount > 0


def refresh_account_token(account_id: int) -> Optional[dict]:
    now = utc_now()
    return update_account(account_id, {"status": "active", "last_refresh": now})


def _validate_cookie(cookie: str) -> dict:
    import time

    start = time.perf_counter()
    trimmed = (cookie or "").strip()
    if not trimmed:
        return {
            "ok": True,
            "message": "未配置 Cookie，使用 Mock 模式",
            "detail": "mock",
        }
    if len(trimmed) < 8 or "=" not in trimmed:
        return {
            "ok": False,
            "message": "Cookie 格式无效",
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "detail": "需为 key=value 键值对格式",
        }
    return {
        "ok": True,
        "message": "Cookie 已配置",
        "latency_ms": int((time.perf_counter() - start) * 1000),
        "detail": "格式有效（未向微信服务器验证）",
    }


def test_account_credentials(
    auth_type: str = "appid",
    app_id: Optional[str] = None,
    app_secret: Optional[str] = None,
    cookie: Optional[str] = None,
) -> dict:
    import os
    import time

    start = time.perf_counter()

    if auth_type == "cookie":
        return _validate_cookie(cookie or "")

    app_id = (app_id or "").strip()
    secret = (app_secret or "").strip()
    if not app_id or not secret:
        return {
            "ok": True,
            "message": "未配置 AppID/AppSecret，使用 Mock 模式",
            "detail": "mock",
        }

    if os.environ.get("AUTOWECHAT_TEST"):
        return {
            "ok": True,
            "message": "测试模式：凭证格式有效",
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "detail": "mock",
        }

    try:
        from backend.wechat_api import parse_wechat_response, wechat_api_url, wechat_http_client

        with wechat_http_client(timeout=15.0) as client:
            resp = client.get(
                wechat_api_url("/cgi-bin/token"),
                params={"grant_type": "client_credential", "appid": app_id, "secret": secret},
            )
            latency = int((time.perf_counter() - start) * 1000)
            data = parse_wechat_response(resp)
            if "access_token" in data:
                expires = data.get("expires_in")
                return {
                    "ok": True,
                    "message": "微信 API 连接成功",
                    "latency_ms": latency,
                    "detail": f"token 有效期 {expires or '?'}s",
                    "token_expires_in": expires,
                }
            err = data.get("errmsg") or data.get("errcode") or resp.text[:120]
            return {
                "ok": False,
                "message": "微信 API 验证失败",
                "latency_ms": latency,
                "detail": str(err),
            }
    except Exception as exc:
        return {
            "ok": False,
            "message": "微信 API 连接失败",
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "detail": str(exc),
        }


def test_account_connection(account_id: int) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if not row:
        return None

    account = dict(row)
    return test_account_credentials(
        auth_type=account.get("auth_type") or "appid",
        app_id=account.get("app_id"),
        app_secret=decrypt_text(account.get("app_secret_enc") or ""),
        cookie=decrypt_text(account.get("cookie_enc") or ""),
    )


def get_dashboard_stats() -> dict:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_conn() as conn:
        pending = conn.execute(
            "SELECT COUNT(*) AS c FROM articles WHERE status IN ('generated', 'quality_passed', 'draft') AND date(created_at) = date(?)",
            (today,),
        ).fetchone()["c"]
        published = conn.execute(
            "SELECT COUNT(*) AS c FROM articles WHERE status = 'published' AND date(created_at) = date(?)",
            (today,),
        ).fetchone()["c"]
        collected = conn.execute(
            "SELECT COUNT(*) AS c FROM articles WHERE date(created_at) = date(?)",
            (today,),
        ).fetchone()["c"]
        blocked = conn.execute(
            "SELECT COUNT(*) AS c FROM articles WHERE status = 'blocked' AND date(created_at) = date(?)",
            (today,),
        ).fetchone()["c"]
        recent = conn.execute(
            "SELECT id, title, source, status FROM articles ORDER BY id DESC LIMIT 5"
        ).fetchall()
        active_tasks = conn.execute(
            "SELECT COUNT(*) AS c FROM tasks WHERE status IN ('running', 'queued')"
        ).fetchone()["c"]
        account_count = conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"]

    from backend.config import MAX_CONCURRENCY
    from backend.services.publisher import PublisherService
    from backend.services.workflow import WorkflowEngine

    engine = WorkflowEngine.get()
    running = len(engine._active_tasks)

    return {
        "pending_publish": pending,
        "published_today": published,
        "collected_today": collected,
        "dedup_filtered": blocked,
        "active_tasks": active_tasks,
        "account_count": account_count,
        "cpu_percent": 38,
        "concurrency": {"running": running, "max": int(get_config_value("system.concurrency", MAX_CONCURRENCY))},
        "recent_articles": [dict(r) for r in recent],
        "external_apis": get_external_api_status(),
    }


def get_config_value(key: str, default: Any = None) -> Any:
    from backend.database import get_config
    return get_config(key, default)


def get_external_api_status() -> list[dict]:
    from backend.config import OLLAMA_BASE_URL, OPENAI_API_KEY
    from backend.database import get_config
    from backend.services.publisher import PublisherService

    pub = PublisherService().check_api_status()
    text_env = get_config("models.text_env", "local")
    llm_status = "ok" if (text_env == "cloud" and OPENAI_API_KEY) or text_env == "local" else "mock"

    rss_on = get_config("collect.rss_enabled", True)
    crawl_on = get_config("collect.crawl_enabled", False)
    rss_feeds = get_config("collect.rss_feeds", []) or []
    crawl_urls = get_config("collect.crawl_urls", []) or []
    if rss_on or crawl_on:
        parts = []
        if rss_on:
            parts.append(f"RSS×{len(rss_feeds)}")
        if crawl_on:
            parts.append(f"爬虫×{len(crawl_urls)}")
        collect_detail = " · ".join(parts) if parts else "已启用"
        collect_status = "ok" if (not rss_on or rss_feeds) and (not crawl_on or crawl_urls or get_config("collect.wewe_rss_enabled")) else "mock"
    else:
        collect_status = "disabled"
        collect_detail = "未启用"

    return [
        {
            "name": "内容采集",
            "status": collect_status,
            "detail": collect_detail,
            "latency_ms": None,
        },
        pub,
        {
            "name": "Ollama 本地 LLM",
            "status": llm_status,
            "detail": get_config("models.text_model", "mock"),
            "latency_ms": None,
        },
        {"name": "代理 IP 池", "status": "disabled", "detail": "未启用", "latency_ms": None},
        _cover_service_status(),
    ]


def _cover_service_status() -> dict:
    from backend.services.cover import CoverService

    method = str(get_config("cover.method", "html") or "html").lower()
    if method == "html":
        style = get_config("cover.html_style", "auto")
        renderer = get_config("cover.html_renderer", "auto")
        return {
            "name": "封面生成 API",
            "status": "ok",
            "detail": f"HTML 模板 · {style} · {renderer}",
            "latency_ms": None,
        }
    svc = CoverService()
    if method == "template" or not svc._should_use_ai():
        return {
            "name": "封面生成 API",
            "status": "ok",
            "detail": "Pillow 模板合成",
            "latency_ms": None,
        }
    label = svc._ai_provider_label()
    return {
        "name": "封面生成 API",
        "status": "ok",
        "detail": f"文生图 · {label}",
        "latency_ms": None,
    }


_TASK_SELECT = """SELECT t.*, a.name AS account_name, p.name AS profile_name
               FROM tasks t
               LEFT JOIN accounts a ON t.account_id = a.id
               LEFT JOIN task_profiles p ON t.profile_id = p.id"""


def list_tasks(limit: int = 50) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            f"""{_TASK_SELECT}
               ORDER BY t.id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return [_format_task(dict(r)) for r in rows]


def list_active_tasks() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            f"""{_TASK_SELECT}
               WHERE t.status IN ('running', 'queued')
               ORDER BY t.id DESC""",
        ).fetchall()
    return [_format_task(dict(r)) for r in rows]


def list_task_history(page: int = 1, page_size: int = 15) -> dict:
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    offset = (page - 1) * page_size
    with get_conn() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM tasks WHERE status NOT IN ('running', 'queued')"
        ).fetchone()["c"]
        rows = conn.execute(
            f"""{_TASK_SELECT}
               WHERE t.status NOT IN ('running', 'queued')
               ORDER BY t.id DESC
               LIMIT ? OFFSET ?""",
            (page_size, offset),
        ).fetchall()
    return {
        "tasks": [_format_task(dict(r)) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def _task_duration(task: dict) -> str:
    started = task.get("started_at") or task.get("created_at")
    finished = task.get("finished_at")
    if not started or not finished:
        return "—"
    try:
        s = datetime.fromisoformat(started.replace("Z", "+00:00"))
        f = datetime.fromisoformat(finished.replace("Z", "+00:00"))
        secs = int((f - s).total_seconds())
        if secs < 60:
            return f"{secs}s"
        return f"{secs // 60}m {secs % 60}s"
    except (ValueError, TypeError):
        return "—"


def get_workflow_status() -> dict:
    with get_conn() as conn:
        running = conn.execute(
            "SELECT * FROM tasks WHERE status IN ('running', 'queued') ORDER BY id DESC LIMIT 1"
        ).fetchone()
    stages = [
        {"name": "采集触发器", "key": "collect", "status": "idle"},
        {"name": "内容生成器", "key": "generate", "status": "idle"},
        {"name": "封面生成器", "key": "cover", "status": "idle"},
        {"name": "质量检查器", "key": "quality", "status": "idle"},
        {"name": "文末增强", "key": "footer", "status": "idle"},
        {"name": "发布执行器", "key": "publish", "status": "idle"},
    ]
    active_task = None
    if running:
        r = dict(running)
        r["step_details"] = _parse_json_field(r.get("step_details"), None)
        r["duration"] = _task_duration(r)
        active_task = r
        step_details = r.get("step_details") or {}
        for stage in stages:
            detail_block = step_details.get(stage["key"], {})
            step_status = detail_block.get("status", "pending")
            pct = r.get(f"progress_{stage['key']}", 0) or 0
            if step_status == "done" or pct >= 100:
                stage["status"] = "done"
            elif step_status == "running" or pct > 0:
                stage["status"] = "running"
            elif r["status"] == "running":
                stage["status"] = "waiting"
            stage["detail"] = detail_block
    else:
        active = len(WorkflowEngine_get_active())
        if active:
            stages[0]["status"] = "running"

    return {"stages": stages, "active_task": active_task}


def WorkflowEngine_get_active():
    from backend.services.workflow import WorkflowEngine
    return WorkflowEngine.get()._active_tasks


def parse_ai_intent(message: str) -> dict:
    t = message.lower().strip()
    raw = message.strip()

    if re.search(r"帮助中心|help center|打开帮助|产品价值|商业价值", t):
        return {"action": "navigate", "panel": "help"}

    if re.search(r"帮助|help|能做什么", t):
        return {"action": "help"}

    if re.search(r"状态|当前|概况|summary|status", t) and not re.search(
        r"开关|切换|打开|关闭|enable|disable", t
    ):
        return {"action": "state"}

    if re.search(r"开始|启动|运行|start", t) and re.search(r"任务|task|工作流", t):
        return {"action": "start_task"}
    if t in ("开始任务", "start task", "run"):
        return {"action": "start_task"}

    if re.search(r"清空|清除|clear", t) and re.search(r"日志|log", t):
        return {"action": "clear_logs"}

    if re.search(r"刷新|refresh", t):
        return {"action": "refresh"}

    panel_map = {
        "dashboard": ["仪表盘", "dashboard", "首页", "主页", "概览"],
        "accounts": ["账号", "accounts", "账户", "公众号"],
        "tasks": ["任务", "tasks", "监控", "进度"],
        "articles": ["文章", "articles", "文章库", "article"],
        "logs": ["日志", "logs", "log"],
        "settings": ["设置", "settings", "配置", "系统设置"],
        "help": ["帮助中心", "help center", "产品价值", "商业价值"],
    }
    settings_map = {
        "collect": ["采集", "rss", "爬虫"],
        "models": ["模型", "llm", "ai"],
        "schedule": ["定时", "cron", "调度"],
        "publish": ["发布"],
        "footer": ["文末", "footer", "增强"],
        "system": ["系统", "并发", "日志级别"],
    }

    for panel, keys in panel_map.items():
        if any(k in t for k in keys):
            if panel == "settings":
                for tab, tab_keys in settings_map.items():
                    if any(k in t for k in tab_keys):
                        return {"action": "navigate_settings", "tab": tab}
            return {"action": "navigate", "panel": panel}

    return {"action": "chat", "message": raw}


def execute_ai_command(message: str) -> dict:
    from backend.database import add_log, clear_logs, get_all_config
    from backend.services.workflow import WorkflowEngine

    intent = parse_ai_intent(message)
    action = intent.get("action")

    if action == "help":
        return {"ok": True, "message": LLMService().chat("帮助"), "action": action}
    if action == "state":
        cfg = get_all_config()
        summary = (
            f"RSS: {'开' if cfg.get('collect.rss_enabled') else '关'}\n"
            f"定时: {'开' if cfg.get('schedule.enabled') else '关'}\n"
            f"并发: {cfg.get('system.concurrency', 2)}"
        )
        return {"ok": True, "message": summary, "action": action}
    if action == "navigate":
        return {"ok": True, "message": f"切换到{intent['panel']}", "action": action, "panel": intent["panel"]}
    if action == "navigate_settings":
        return {
            "ok": True,
            "message": f"打开设置 · {intent['tab']}",
            "action": action,
            "panel": "settings",
            "settings_tab": intent["tab"],
        }
    if action == "start_task":
        account_id, profile_id = get_default_publish_context()
        if not account_id:
            return {
                "ok": False,
                "message": "无法启动任务：请先创建并启用至少一条流水线，并绑定公众号",
                "action": action,
            }
        task_id = WorkflowEngine.get().start_task("manual", account_id, profile_id)
        return {"ok": True, "message": f"已启动任务 #{task_id}", "action": action, "task_id": task_id}
    if action == "clear_logs":
        clear_logs()
        add_log("info", "ai", "AI 助手清空日志")
        return {"ok": True, "message": "日志已清空", "action": action}
    if action == "refresh":
        return {"ok": True, "message": "仪表盘已刷新", "action": action}

    reply = LLMService().chat(message)
    return {"ok": True, "message": reply, "action": "chat"}
