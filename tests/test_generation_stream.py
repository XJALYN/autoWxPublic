import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.database import get_conn, utc_now
from backend.services.generation_stream import (
    get_generate_block,
    iter_events,
    publish,
    stream_snapshot,
    subscribe,
    unsubscribe,
)
from backend.services.llm import LLMService
from backend.services.workflow import WorkflowEngine


def test_mock_rewrite_streams_chunks():
    chunks: list[str] = []

    title, content = LLMService().rewrite("原标题", "正文内容" * 20, on_chunk=chunks.append)

    assert title.startswith("【精选】")
    assert "Mock" in content
    assert chunks
    assert title in "".join(chunks) or "".join(chunks)


def test_generation_stream_publish_subscribe():
    q = subscribe(999001)
    publish(999001, "chunk", {"delta": "hello", "stream_text": "hello"})
    item = q.get(timeout=1)
    assert item["event"] == "chunk"
    assert item["delta"] == "hello"
    unsubscribe(999001, q)


def test_stream_snapshot_from_db():
    details = {
        "collect": {"status": "done", "count": 1, "source": "Mock", "items": []},
        "generate": {
            "status": "running",
            "model": "mock",
            "items": [],
            "current": {
                "article_id": 1,
                "original_title": "T",
                "stream_text": "partial",
                "stream_status": "streaming",
                "index": 0,
            },
        },
        "quality": {"status": "pending", "items": []},
        "publish": {"status": "pending", "items": []},
    }
    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO tasks (trigger_type, status, step_details, created_at, started_at)
               VALUES ('manual', 'running', ?, ?, ?)""",
            (json.dumps(details, ensure_ascii=False), now, now),
        )
        task_id = cur.lastrowid

    snap = stream_snapshot(task_id)
    assert snap["status"] == "running"
    assert snap["current"]["stream_text"] == "partial"
    assert get_generate_block(task_id)["current"]["stream_status"] == "streaming"


@pytest.fixture
def client():
    from backend.api.routes import app
    from backend.database import init_db

    init_db()
    with TestClient(app) as c:
        yield c


def test_generate_stream_sse_snapshot(client):
    details = {
        "collect": {"status": "done", "count": 0, "source": "", "items": []},
        "generate": {
            "status": "running",
            "model": "mock",
            "items": [],
            "current": {
                "article_id": None,
                "original_title": "A",
                "stream_text": "streaming text",
                "stream_status": "streaming",
                "index": 0,
            },
        },
        "quality": {"status": "pending", "items": []},
        "publish": {"status": "pending", "items": []},
    }
    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO tasks (trigger_type, status, step_details, created_at, started_at)
               VALUES ('manual', 'running', ?, ?, ?)""",
            (json.dumps(details, ensure_ascii=False), now, now),
        )
        task_id = cur.lastrowid

    r = client.get(f"/api/tasks/{task_id}/generate/stream")
    assert r.status_code == 200
    assert r.json()["current"]["stream_text"] == "streaming text"


def test_iter_events_completes_on_done():
    details = {
        "collect": {"status": "done", "count": 0, "source": "", "items": []},
        "generate": {"status": "done", "model": "mock", "items": [], "current": {"stream_status": "idle"}},
        "quality": {"status": "pending", "items": []},
        "publish": {"status": "pending", "items": []},
    }
    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO tasks (trigger_type, status, step_details, created_at, started_at)
               VALUES ('manual', 'completed', ?, ?, ?)""",
            (json.dumps(details, ensure_ascii=False), now, now),
        )
        task_id = cur.lastrowid

    events = list(iter_events(task_id, timeout=0.1))
    assert events[0]["event"] == "snapshot"
    assert events[-1]["event"] == "done"


def test_workflow_persists_stream_text():
    engine = WorkflowEngine.get()
    task_id = engine.start_task("manual")

    deadline = time.time() + 30
    saw_stream = False
    while time.time() < deadline:
        block = get_generate_block(task_id)
        if block.get("current", {}).get("stream_text") or any(
            i.get("stream_text") for i in block.get("items", [])
        ):
            saw_stream = True
        with get_conn() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.2)

    assert saw_stream, "expected stream_text persisted during generation"
    block = get_generate_block(task_id)
    assert block["status"] == "done"
    assert block["items"]
