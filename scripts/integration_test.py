#!/usr/bin/env python3
"""End-to-end integration test script (no Electron required)."""

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TEST_DATA = tempfile.mkdtemp(prefix="autowechat_int_")
os.environ["AUTOWECHAT_DATA_DIR"] = TEST_DATA
os.environ["AUTOWECHAT_TEST"] = "1"

from backend.database import init_db, get_config, set_config  # noqa: E402
from backend.services.workflow import WorkflowEngine  # noqa: E402
from backend.database import get_conn  # noqa: E402


def main():
    print("AutoWeChat Integration Test")
    print("=" * 40)
    init_db()

    # Settings persist
    set_config("collect.rss_enabled", True)
    assert get_config("collect.rss_enabled") is True
    print("✓ Settings persist")

    # Workflow E2E
    task_id = WorkflowEngine.get().start_task("manual")
    print(f"✓ Task #{task_id} started")

    deadline = time.time() + 45
    status = "queued"
    while time.time() < deadline:
        with get_conn() as conn:
            row = conn.execute("SELECT status, collected_count, published_count FROM tasks WHERE id = ?", (task_id,)).fetchone()
            status = row["status"]
            if status in ("completed", "failed", "cancelled"):
                print(f"✓ Task finished: {status}, collected={row['collected_count']}, published={row['published_count']}")
                break
        time.sleep(0.5)

    if status != "completed":
        print(f"✗ Task did not complete: {status}")
        sys.exit(1)

    with get_conn() as conn:
        article_count = conn.execute("SELECT COUNT(*) AS c FROM articles").fetchone()["c"]
    print(f"✓ Articles in DB: {article_count}")
    print("\nAll integration checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
