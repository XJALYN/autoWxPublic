"""In-memory pub/sub for LLM generation streams, backed by task step_details in DB."""

from __future__ import annotations

import json
import queue
import threading
from typing import Any, Iterator, Optional

from backend.database import get_conn

_STREAM_LOCK = threading.Lock()
_SUBSCRIBERS: dict[int, list[queue.Queue]] = {}


def _empty_current() -> dict[str, Any]:
    return {
        "article_id": None,
        "original_title": "",
        "stream_text": "",
        "stream_status": "idle",
        "index": 0,
    }


def get_generate_block(task_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT step_details FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row or not row["step_details"]:
        return {"status": "pending", "model": "", "items": [], "current": _empty_current()}
    try:
        details = json.loads(row["step_details"])
    except json.JSONDecodeError:
        return {"status": "pending", "model": "", "items": [], "current": _empty_current()}
    block = details.get("generate") or {}
    block.setdefault("items", [])
    block.setdefault("current", _empty_current())
    return block


def stream_snapshot(task_id: int) -> dict[str, Any]:
    block = get_generate_block(task_id)
    return {
        "task_id": task_id,
        "status": block.get("status", "pending"),
        "model": block.get("model", ""),
        "current": block.get("current") or _empty_current(),
        "items": block.get("items") or [],
    }


def publish(task_id: int, event: str, data: Optional[dict[str, Any]] = None) -> None:
    payload = {"event": event, "task_id": task_id, **(data or {})}
    with _STREAM_LOCK:
        subs = list(_SUBSCRIBERS.get(task_id, []))
    for q in subs:
        try:
            q.put_nowait(payload)
        except queue.Full:
            pass


def subscribe(task_id: int) -> queue.Queue:
    q: queue.Queue = queue.Queue(maxsize=256)
    with _STREAM_LOCK:
        _SUBSCRIBERS.setdefault(task_id, []).append(q)
    return q


def unsubscribe(task_id: int, q: queue.Queue) -> None:
    with _STREAM_LOCK:
        subs = _SUBSCRIBERS.get(task_id, [])
        if q in subs:
            subs.remove(q)
        if not subs:
            _SUBSCRIBERS.pop(task_id, None)


def iter_events(task_id: int, timeout: float = 30.0, *, skip_snapshot: bool = False) -> Iterator[dict[str, Any]]:
    """Yield SSE payloads: snapshot first, then live events until terminal."""
    if not skip_snapshot:
        yield {"event": "snapshot", "task_id": task_id, **stream_snapshot(task_id)}
    snap = stream_snapshot(task_id)
    if snap.get("status") == "done":
        yield {"event": "done", "task_id": task_id}
        return
    q = subscribe(task_id)
    try:
        while True:
            try:
                item = q.get(timeout=timeout)
            except queue.Empty:
                yield {"event": "ping", "task_id": task_id}
                block = get_generate_block(task_id)
                if block.get("status") == "done":
                    yield {"event": "snapshot", "task_id": task_id, **stream_snapshot(task_id)}
                    yield {"event": "done", "task_id": task_id}
                    break
                continue
            yield item
            if item.get("event") in ("done", "error"):
                break
    finally:
        unsubscribe(task_id, q)
