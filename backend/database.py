import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Optional

from backend.config import get_data_dir, get_db_path, DEFAULT_RSS_FEEDS, MAX_CONCURRENCY


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                auth_type TEXT NOT NULL DEFAULT 'appid',
                app_id TEXT,
                app_secret_enc TEXT,
                cookie_enc TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                last_refresh TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS articles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                source TEXT,
                source_url TEXT,
                content TEXT,
                summary TEXT,
                status TEXT NOT NULL DEFAULT 'collected',
                simhash TEXT,
                account_id INTEGER,
                task_id INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trigger_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                progress_collect INTEGER DEFAULT 0,
                progress_generate INTEGER DEFAULT 0,
                progress_cover INTEGER DEFAULT 0,
                progress_quality INTEGER DEFAULT 0,
                progress_publish INTEGER DEFAULT 0,
                account_id INTEGER,
                collected_count INTEGER DEFAULT 0,
                published_count INTEGER DEFAULT 0,
                message TEXT,
                error TEXT,
                started_at TEXT,
                finished_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT NOT NULL,
                module TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS url_hashes (
                hash TEXT PRIMARY KEY,
                url TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS task_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                account_id INTEGER NOT NULL,
                enabled INTEGER DEFAULT 1,
                rss_feeds TEXT,
                crawl_urls TEXT,
                schedule_cron TEXT,
                prompt_override TEXT,
                publish_mode TEXT,
                created_at TEXT,
                updated_at TEXT
            );
            """
        )
        _migrate_schema(conn)
        _seed_defaults(conn)


def _migrate_schema(conn: sqlite3.Connection) -> None:
    task_cols = {row[1] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()}
    if "step_details" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN step_details TEXT")
    if "profile_id" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN profile_id INTEGER")
    if "progress_cover" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN progress_cover INTEGER DEFAULT 0")

    article_cols = {row[1] for row in conn.execute("PRAGMA table_info(articles)").fetchall()}
    if "pipeline_detail" not in article_cols:
        conn.execute("ALTER TABLE articles ADD COLUMN pipeline_detail TEXT")
    if "original_title" not in article_cols:
        conn.execute("ALTER TABLE articles ADD COLUMN original_title TEXT")
    if "cover_url" not in article_cols:
        conn.execute("ALTER TABLE articles ADD COLUMN cover_url TEXT")

    account_cols = {row[1] for row in conn.execute("PRAGMA table_info(accounts)").fetchall()}
    for col, ddl in (
        ("avatar_url", "ALTER TABLE accounts ADD COLUMN avatar_url TEXT"),
        ("qr_code_url", "ALTER TABLE accounts ADD COLUMN qr_code_url TEXT"),
        ("guide_text", "ALTER TABLE accounts ADD COLUMN guide_text TEXT"),
        ("account_slogan", "ALTER TABLE accounts ADD COLUMN account_slogan TEXT"),
    ):
        if col not in account_cols:
            conn.execute(ddl)

    profile_cols = {row[1] for row in conn.execute("PRAGMA table_info(task_profiles)").fetchall()}
    for col, ddl in (
        ("footer_follow_enabled", "ALTER TABLE task_profiles ADD COLUMN footer_follow_enabled INTEGER"),
        ("footer_mindmap_enabled", "ALTER TABLE task_profiles ADD COLUMN footer_mindmap_enabled INTEGER"),
        ("footer_card_style", "ALTER TABLE task_profiles ADD COLUMN footer_card_style TEXT"),
    ):
        if col not in profile_cols:
            conn.execute(ddl)


def _seed_defaults(conn: sqlite3.Connection) -> None:
    defaults = {
        "collect.rss_enabled": True,
        "collect.crawl_enabled": False,
        "collect.rss_feeds": DEFAULT_RSS_FEEDS,
        "collect.crawl_urls": [],
        "collect.playwright_enabled": False,
        "collect.wewe_rss_enabled": False,
        "collect.wewe_rss_base": "http://127.0.0.1:4000",
        "collect.wewe_rss_feeds": [],
        "collect.dedup_enabled": True,
        "models.text_enabled": True,
        "models.text_env": "local",
        "models.text_engine": "ollama",
        "models.text_provider": "",
        "models.text_model": "mock",
        "models.text_base_url": "http://127.0.0.1:11434",
        "models.text_api_key": "",
        "models.reason_enabled": False,
        "models.reason_env": "local",
        "models.reason_engine": "ollama",
        "models.reason_provider": "",
        "models.reason_model": "deepseek-r1:7b",
        "models.reason_base_url": "http://127.0.0.1:11434",
        "models.reason_api_key": "",
        "models.image_enabled": True,
        "models.image_env": "local",
        "models.image_engine": "sdwebui",
        "models.image_provider": "",
        "models.image_model": "dreamshaper_8",
        "models.image_base_url": "http://127.0.0.1:7860",
        "models.image_api_key": "",
        "cover.prompt_template": (
            "Minimal editorial cover for article about {title}, clean modern style, no text"
        ),
        "cover.method": "html",
        "cover.html_style": "auto",
        "cover.html_renderer": "auto",
        "footer.follow_card_enabled": True,
        "footer.follow_card_style": "simple",
        "footer.mindmap_enabled": False,
        "footer.mindmap_style": "tree",
        "schedule.enabled": False,
        "schedule.times": ["08:00", "12:00"],
        "schedule.weekdays": [0, 1, 2, 3, 4, 5, 6],
        "schedule.cron": "0 8,12 * * *",
        "publish.mode": "draft",
        "publish.delay_seconds": 30,
        "publish.queue_enabled": True,
        "publish.wechat_api_base": "http://api.weixin.linquaner.com",
        "system.concurrency": MAX_CONCURRENCY,
        "system.log_level": "INFO",
    }
    now = utc_now()
    for key, value in defaults.items():
        row = conn.execute("SELECT key FROM config WHERE key = ?", (key,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?)",
                (key, json.dumps(value), now),
            )


@contextmanager
def get_conn():
    conn = sqlite3.connect(get_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_config(key: str, default: Any = None) -> Any:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        return json.loads(row["value"])


def set_config(key: str, value: Any) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, json.dumps(value), utc_now()),
        )


def get_all_config() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM config").fetchall()
        return {row["key"]: json.loads(row["value"]) for row in rows}


def update_config(patch: dict[str, Any]) -> dict[str, Any]:
    for key, value in patch.items():
        set_config(key, value)
    return get_all_config()


def add_log(level: str, module: str, message: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO logs (level, module, message, created_at) VALUES (?, ?, ?, ?)",
            (level, module, message, utc_now()),
        )


def get_logs(limit: int = 200, level: Optional[str] = None) -> list[dict]:
    with get_conn() as conn:
        if level and level != "all":
            rows = conn.execute(
                "SELECT * FROM logs WHERE level = ? ORDER BY id DESC LIMIT ?",
                (level, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]


def clear_logs() -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM logs")
