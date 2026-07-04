import tempfile
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    test_data = Path(tempfile.mkdtemp(prefix="autowechat_test_"))
    monkeypatch.setenv("AUTOWECHAT_DATA_DIR", str(test_data))
    monkeypatch.setenv("AUTOWECHAT_TEST", "1")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parent.parent))

    from backend.services import scheduler_service as sched_mod
    from backend.services import workflow as wf_mod

    wf_mod.WorkflowEngine._instance = None
    sched_mod.SchedulerService._instance = None

    from backend.database import init_db

    init_db()
    yield
