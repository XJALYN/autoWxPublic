import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from backend.api.routes import app
    from backend.database import init_db

    init_db()
    with TestClient(app) as c:
        yield c


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_accounts_crud(client):
    r = client.post(
        "/api/accounts",
        json={"name": "测试号", "auth_type": "appid", "app_id": "wx_test123", "app_secret": "secret"},
    )
    assert r.status_code == 200
    acc_id = r.json()["id"]

    r = client.get("/api/accounts")
    assert len(r.json()["accounts"]) == 1

    r = client.delete(f"/api/accounts/{acc_id}")
    assert r.status_code == 200


def test_settings_persist(client):
    r = client.put("/api/settings", json={"settings": {"collect.rss_enabled": False}})
    assert r.status_code == 200
    assert r.json()["settings"]["collect.rss_enabled"] is False

    r = client.get("/api/settings")
    assert r.json()["settings"]["collect.rss_enabled"] is False


def _create_test_profile(client):
    r = client.post(
        "/api/accounts",
        json={"name": "测试号", "auth_type": "appid", "app_id": "wx_test123", "app_secret": "secret"},
    )
    account_id = r.json()["id"]
    r = client.post(
        "/api/profiles",
        json={"name": "测试流水线", "account_id": account_id, "enabled": True},
    )
    return r.json()["id"]


def test_task_start_and_dashboard(client):
    profile_id = _create_test_profile(client)
    r = client.post("/api/tasks/start", json={"profile_id": profile_id})
    assert r.status_code == 200
    task_id = r.json()["task_id"]

    deadline = time.time() + 30
    t = None
    while time.time() < deadline:
        tasks = client.get("/api/tasks").json()["tasks"]
        t = next((x for x in tasks if x["id"] == task_id), None)
        if t and t["status"] in ("completed", "failed"):
            break
        time.sleep(0.3)

    assert t["status"] == "completed"

    detail = client.get(f"/api/tasks/{task_id}").json()
    assert detail["id"] == task_id
    assert detail.get("step_details") is not None
    assert "collect" in detail["step_details"]
    assert detail["step_details"]["collect"]["count"] >= 0

    dash = client.get("/api/dashboard").json()
    assert "collected_today" in dash

    wf = client.get("/api/workflow/status").json()
    assert "stages" in wf


def test_article_detail(client):
    profile_id = _create_test_profile(client)
    client.post("/api/tasks/start", json={"profile_id": profile_id})
    deadline = time.time() + 30
    while time.time() < deadline:
        arts = client.get("/api/articles").json()["articles"]
        if arts:
            break
        time.sleep(0.3)
    assert arts, "expected at least one article after task"
    art = client.get(f"/api/articles/{arts[0]['id']}").json()
    assert art["id"] == arts[0]["id"]
    assert "pipeline_detail" in art


def test_articles_crud(client):
    r = client.post(
        "/api/accounts",
        json={"name": "文章测试号", "auth_type": "appid", "app_id": "wx_art", "app_secret": "s"},
    )
    account_id = r.json()["id"]

    r = client.post(
        "/api/articles",
        json={
            "title": "测试文章",
            "content": "# Hello\n\nWorld",
            "summary": "摘要",
            "status": "draft",
            "account_id": account_id,
        },
    )
    assert r.status_code == 200
    art_id = r.json()["id"]
    assert r.json()["content"] == "# Hello\n\nWorld"

    r = client.get("/api/articles", params={"search": "测试", "status": "draft"})
    assert r.status_code == 200
    data = r.json()
    assert data["total"] >= 1
    assert any(a["id"] == art_id for a in data["articles"])

    r = client.get(f"/api/articles/{art_id}", params={"include_content": True})
    assert r.json()["title"] == "测试文章"
    assert r.json()["content"] == "# Hello\n\nWorld"

    r = client.put(
        f"/api/articles/{art_id}",
        json={"title": "更新标题", "status": "generated"},
    )
    assert r.json()["title"] == "更新标题"
    assert r.json()["status"] == "generated"

    r = client.delete(f"/api/articles/{art_id}")
    assert r.status_code == 200

    r = client.get(f"/api/articles/{art_id}")
    assert r.status_code == 404


def test_ai_command(client):
    r = client.post("/api/ai/command", json={"message": "帮助"})
    assert r.status_code == 200
    assert r.json()["ok"] is True

    _create_test_profile(client)
    r = client.post("/api/ai/command", json={"message": "开始任务"})
    assert r.json()["action"] == "start_task"


def test_wechat_whitelist_info(client):
    r = client.get("/api/wechat/whitelist-info")
    assert r.status_code == 200
    data = r.json()
    assert "proxy_host" in data
    assert "proxy_ips" in data
    assert "hint" in data
    assert isinstance(data["proxy_ips"], list)
    assert data["proxy_host"] == "api.weixin.linquaner.com"


def test_models_catalog(client):
    r = client.get("/api/models/catalog")
    assert r.status_code == 200
    data = r.json()
    assert "catalog" in data
    assert "text" in data["catalog"]
    assert "reasoning" in data["catalog"]
    assert "image" in data["catalog"]
    assert len(data["catalog"]["text"]["cloud"]) >= 10
    assert len(data["catalog"]["text"]["local"]) >= 3
    assert data["counts"]["unique_total"] >= 20
    openai = next(p for p in data["catalog"]["text"]["cloud"] if p["id"] == "openai")
    assert any(m["id"] == "gpt-4o" for m in openai["models"])
