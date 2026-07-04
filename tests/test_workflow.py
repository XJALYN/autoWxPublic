import time

from backend.database import get_conn
from backend.services.collector import CollectorService
from backend.services.dedup import is_duplicate, simhash
from backend.services.quality import check_quality
from backend.services.workflow import WorkflowEngine


def test_simhash_dedup():
    h1 = simhash("t\nhello world test article")
    h2 = simhash("t\nhello world test article")
    h3 = simhash("x\ncompletely different content here")
    assert h1 == h2
    assert is_duplicate("t", "hello world test article", [h3]) is False
    assert is_duplicate("t", "hello world test article", [h1]) is True


def test_quality_check_pass():
    result = check_quality(
        "正常文章标题示例",
        "这是一段足够长的正文内容，用于测试质量检查模块的可读性评分与敏感词过滤功能。" * 2,
    )
    assert result.passed is True
    assert result.score > 0


def test_quality_check_block_sensitive():
    result = check_quality("测试", "这段内容包含违禁词汇应该被拦截")
    assert result.passed is False
    assert any("敏感词" in i for i in result.issues)


def test_collector_returns_articles():
    articles = CollectorService().collect()
    assert len(articles) >= 1
    assert articles[0].title


def test_workflow_status_uses_step_details():
    """Dashboard stages should reflect step_details.status, not only progress_* columns."""
    import json

    from backend.api.repository import get_workflow_status
    from backend.database import get_conn, utc_now

    details = {
        "collect": {"status": "done", "count": 1, "source": "RSS", "items": [{"title": "A"}]},
        "generate": {"status": "running", "model": "deepseek-v4-pro (cloud/deepseek)", "items": []},
        "cover": {"status": "pending", "method": "html", "items": []},
        "quality": {"status": "pending", "items": []},
        "footer": {"status": "pending", "items": []},
        "publish": {"status": "pending", "items": []},
    }
    now = utc_now()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO tasks (
                trigger_type, status, step_details, created_at, started_at,
                progress_collect, progress_generate, progress_cover, progress_quality, progress_publish, message
            ) VALUES (?, 'running', ?, ?, ?, 100, 0, 0, 0, 0, ?)""",
            ("manual", json.dumps(details, ensure_ascii=False), now, now, "AI 生成中..."),
        )

    wf = get_workflow_status()
    assert wf["stages"][0]["status"] == "done"
    assert wf["stages"][1]["status"] == "running"
    assert wf["stages"][2]["status"] == "waiting"
    assert wf["stages"][3]["status"] == "waiting"
    assert wf["stages"][4]["status"] == "waiting"
    assert wf["stages"][5]["status"] == "waiting"
    assert wf["stages"][1]["detail"]["model"].startswith("deepseek-v4-pro")


def test_workflow_end_to_end():
    engine = WorkflowEngine.get()
    task_id = engine.start_task("manual")
    assert task_id > 0

    deadline = time.time() + 30
    status = "queued"
    while time.time() < deadline:
        with get_conn() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
            status = row["status"]
        if status in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.3)

    assert status == "completed", f"Task ended with {status}"

    with get_conn() as conn:
        articles = conn.execute(
            "SELECT COUNT(*) AS c FROM articles WHERE task_id = ?", (task_id,)
        ).fetchone()["c"]
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()

    assert articles >= 1
    assert task["progress_collect"] == 100
    assert task["progress_cover"] == 100

    with get_conn() as conn:
        row = conn.execute(
            "SELECT cover_url FROM articles WHERE task_id = ? ORDER BY id DESC LIMIT 1",
            (task_id,),
        ).fetchone()
    assert row and row["cover_url"], "workflow should persist generated cover_url"
    assert str(row["cover_url"]).startswith("/api/covers/")
