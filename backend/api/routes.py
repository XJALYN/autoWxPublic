from typing import Optional
import json
import os

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.api import repository as repo
from backend.database import (
    add_log,
    clear_logs,
    get_all_config,
    get_logs,
    init_db,
    update_config,
)
from backend.models.schemas import (
    AccountCreate,
    AccountTestRequest,
    AccountUpdate,
    AICommandRequest,
    ArticleBulkDelete,
    ArticleCreate,
    ArticleUpdate,
    FormatWechatRequest,
    CollectCrawlTestRequest,
    CollectRssTestRequest,
    ModelTestRequest,
    ProfileCreate,
    ProfileUpdate,
    ScheduleUpdate,
    SettingsUpdate,
    TaskStartRequest,
)
from backend.config import IMAGES_DIR
from backend.services.collection_sources import get_sources_catalog
from backend.services.collector import CollectorService
from backend.services.generation_stream import iter_events, stream_snapshot
from backend.services.llm import LLMService
from backend.services.model_catalog import count_providers, get_catalog
from backend.services.scheduler_service import SchedulerService
from backend.services.workflow import WorkflowEngine
from backend.wechat_api import get_whitelist_info
from backend.wechat_format import format_wechat_html

app = FastAPI(title="AutoWeChat API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup() -> None:
    init_db()
    add_log("info", "system", "AutoWeChat 后端已启动")
    SchedulerService.get().start()


@app.on_event("shutdown")
def shutdown() -> None:
    SchedulerService.get().shutdown()


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "autowechat-backend"}


@app.get("/api/dashboard")
def dashboard():
    return repo.get_dashboard_stats()


@app.get("/api/workflow/status")
def workflow_status():
    return repo.get_workflow_status()


@app.get("/api/accounts")
def get_accounts():
    return {"accounts": repo.list_accounts()}


@app.post("/api/accounts")
def post_account(body: AccountCreate):
    account = repo.create_account(body.model_dump())
    add_log("info", "accounts", f"添加账号: {body.name}")
    return account


@app.put("/api/accounts/{account_id}")
def put_account(account_id: int, body: AccountUpdate):
    account = repo.update_account(account_id, body.model_dump(exclude_unset=True))
    if not account:
        raise HTTPException(404, "Account not found")
    return account


@app.delete("/api/accounts/{account_id}")
def remove_account(account_id: int):
    if not repo.delete_account(account_id):
        raise HTTPException(404, "Account not found")
    add_log("info", "accounts", f"删除账号 #{account_id}")
    return {"ok": True}


@app.post("/api/accounts/{account_id}/refresh")
def refresh_account(account_id: int):
    account = repo.refresh_account_token(account_id)
    if not account:
        raise HTTPException(404, "Account not found")
    add_log("info", "accounts", f"刷新 Token: {account['name']}")
    return account


@app.get("/api/tasks")
def get_tasks(scope: str | None = None, page: int = 1, page_size: int = 15):
    if scope == "active":
        return {"tasks": repo.list_active_tasks()}
    if scope == "history":
        return repo.list_task_history(page=page, page_size=page_size)
    return {"tasks": repo.list_tasks()}


@app.get("/api/tasks/{task_id}")
def get_task_detail(task_id: int):
    task = repo.get_task(task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    return task


@app.get("/api/tasks/{task_id}/generate/stream")
def task_generate_stream_snapshot(task_id: int):
    """Current generation stream state (for reconnect / polling fallback)."""
    task = repo.get_task(task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    return stream_snapshot(task_id)


@app.get("/api/tasks/{task_id}/generate/events")
def task_generate_stream_events(task_id: int):
    """SSE stream of LLM generation progress for workflow step ②."""
    task = repo.get_task(task_id)
    if not task:
        raise HTTPException(404, "Task not found")

    def event_generator():
        snap = stream_snapshot(task_id)
        yield f"data: {json.dumps({'event': 'snapshot', 'task_id': task_id, **snap}, ensure_ascii=False)}\n\n"
        if task.get("status") not in ("running", "queued") or snap.get("status") == "done":
            yield f"data: {json.dumps({'event': 'done', 'task_id': task_id}, ensure_ascii=False)}\n\n"
            return
        for payload in iter_events(task_id, skip_snapshot=True):
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/tasks/start")
def start_task(body: TaskStartRequest):
    account_id = body.account_id
    profile_id = body.profile_id
    if profile_id:
        profile = repo.get_profile(profile_id)
        if not profile:
            raise HTTPException(404, "Profile not found")
        account_id = profile["account_id"]
    elif not account_id:
        account_id, profile_id = repo.get_default_publish_context()
        if not account_id:
            raise HTTPException(
                400,
                "未指定流水线或账号。请在启动任务时选择流水线，或先创建并启用绑定公众号的流水线。",
            )
    task_id = WorkflowEngine.get().start_task("manual", account_id, profile_id)
    return {"task_id": task_id, "status": "started", "account_id": account_id, "profile_id": profile_id}


@app.post("/api/tasks/{task_id}/cancel")
def cancel_task(task_id: int):
    ok = WorkflowEngine.get().cancel_task(task_id)
    if not ok:
        raise HTTPException(404, "Task not found or not cancellable")
    return {"ok": True}


@app.post("/api/tasks/{task_id}/pause")
def pause_task(task_id: int):
    ok = WorkflowEngine.get().pause_task(task_id)
    if not ok:
        raise HTTPException(404, "Task not found or not pausable")
    return {"ok": True}


@app.post("/api/tasks/{task_id}/resume")
def resume_task(task_id: int):
    ok = WorkflowEngine.get().resume_task(task_id)
    if not ok:
        raise HTTPException(404, "Task not paused")
    return {"ok": True}


@app.get("/api/logs")
def logs(level: Optional[str] = None, limit: int = 200):
    return {"logs": get_logs(limit=limit, level=level)}


@app.delete("/api/logs")
def delete_logs():
    clear_logs()
    add_log("info", "system", "日志已清空")
    return {"ok": True}


@app.get("/api/models/catalog")
def models_catalog():
    return {"catalog": get_catalog(), "counts": count_providers()}


@app.get("/api/wechat/whitelist-info")
def wechat_whitelist_info():
    return get_whitelist_info()


@app.get("/api/settings")
def settings():
    return {"settings": get_all_config()}


@app.put("/api/settings")
def put_settings(body: SettingsUpdate):
    updated = update_config(body.settings)
    SchedulerService.get().reload_schedule()
    add_log("info", "settings", "配置已更新")
    return {"settings": updated}


@app.put("/api/settings/schedule")
def put_schedule(body: ScheduleUpdate):
    result = SchedulerService.get().update_schedule_settings(
        body.enabled, body.times, body.weekdays
    )
    return result


@app.post("/api/ai/command")
def ai_command(body: AICommandRequest):
    return repo.execute_ai_command(body.message)


def _run_model_test(model_type: str, body: ModelTestRequest) -> dict:
    config = body.model_dump()
    config["type"] = model_type
    return LLMService().test_connection(config)


@app.post("/api/models/test")
def test_model_unified(body: ModelTestRequest):
    model_type = (body.type or "text").lower()
    return _run_model_test(model_type, body)


@app.post("/api/models/test/text")
def test_model_text(body: ModelTestRequest):
    return _run_model_test("text", body)


@app.post("/api/models/test/reason")
def test_model_reason(body: ModelTestRequest):
    return _run_model_test("reason", body)


@app.post("/api/models/test/image")
def test_model_image(body: ModelTestRequest):
    return _run_model_test("image", body)


@app.post("/api/models/test/ollama")
def test_model_ollama(body: ModelTestRequest):
    return _run_model_test("ollama", body)


@app.post("/api/accounts/test")
def test_account_credentials(body: AccountTestRequest):
    return repo.test_account_credentials(
        auth_type=body.auth_type,
        app_id=body.app_id,
        app_secret=body.app_secret,
        cookie=body.cookie,
    )


@app.post("/api/accounts/{account_id}/test")
def test_account(account_id: int):
    result = repo.test_account_connection(account_id)
    if result is None:
        raise HTTPException(404, "Account not found")
    return result


@app.get("/api/collection/sources")
def collection_sources():
    return get_sources_catalog()


@app.post("/api/collect/test/rss")
def test_collect_rss(body: CollectRssTestRequest):
    return CollectorService().test_rss_feeds(body.feeds)


@app.post("/api/collect/test/crawl")
def test_collect_crawl(body: CollectCrawlTestRequest):
    return CollectorService().test_crawl(
        urls=body.urls,
        playwright_enabled=body.playwright_enabled,
        wewe_rss_enabled=body.wewe_rss_enabled,
        wewe_rss_base=body.wewe_rss_base,
        wewe_rss_feeds=body.wewe_rss_feeds,
        wewe_rss_feed_id=body.wewe_rss_feed_id,
    )


@app.get("/api/articles")
def get_articles(
    page: int = 1,
    page_size: int = 20,
    search: Optional[str] = None,
    status: Optional[str] = None,
    account_id: Optional[int] = None,
):
    return repo.list_articles(
        page=page,
        page_size=page_size,
        search=search,
        status=status,
        account_id=account_id,
    )


@app.get("/api/articles/{article_id}")
def get_article_detail(article_id: int, include_content: bool = False):
    article = repo.get_article(article_id, include_content=include_content)
    if not article:
        raise HTTPException(404, "Article not found")
    return article


@app.post("/api/format/wechat")
def format_wechat_content(body: FormatWechatRequest):
    return {"html": format_wechat_html(body.content)}


@app.post("/api/articles")
def post_article(body: ArticleCreate):
    article = repo.create_article(body.model_dump())
    add_log("info", "articles", f"创建文章: {body.title}")
    return article


@app.put("/api/articles/{article_id}")
def put_article(article_id: int, body: ArticleUpdate):
    article = repo.update_article(article_id, body.model_dump(exclude_unset=True))
    if not article:
        raise HTTPException(404, "Article not found")
    add_log("info", "articles", f"更新文章 #{article_id}")
    return article


@app.delete("/api/articles/{article_id}")
def remove_article(article_id: int):
    if not repo.delete_article(article_id):
        raise HTTPException(404, "Article not found")
    add_log("info", "articles", f"删除文章 #{article_id}")
    return {"ok": True}


@app.delete("/api/articles")
def bulk_remove_articles(body: Optional[ArticleBulkDelete] = None):
    payload = body.model_dump() if body else {}
    deleted = repo.bulk_delete_articles(payload.get("ids"), payload.get("status"))
    if deleted:
        add_log("info", "articles", f"批量删除 {deleted} 篇文章")
    return {"ok": True, "deleted": deleted}


@app.get("/api/profiles")
def get_profiles():
    return {"profiles": repo.list_profiles()}


@app.get("/api/profiles/{profile_id}")
def get_profile_detail(profile_id: int):
    profile = repo.get_profile(profile_id)
    if not profile:
        raise HTTPException(404, "Profile not found")
    return profile


@app.post("/api/profiles")
def post_profile(body: ProfileCreate):
    profile = repo.create_profile(body.model_dump())
    add_log("info", "profiles", f"创建流水线: {body.name}")
    SchedulerService.get().reload_schedule()
    return profile


@app.put("/api/profiles/{profile_id}")
def put_profile(profile_id: int, body: ProfileUpdate):
    profile = repo.update_profile(profile_id, body.model_dump(exclude_unset=True))
    if not profile:
        raise HTTPException(404, "Profile not found")
    SchedulerService.get().reload_schedule()
    return profile


@app.delete("/api/profiles/{profile_id}")
def remove_profile(profile_id: int):
    if not repo.delete_profile(profile_id):
        raise HTTPException(404, "Profile not found")
    add_log("info", "profiles", f"删除流水线 #{profile_id}")
    SchedulerService.get().reload_schedule()
    return {"ok": True}


@app.post("/api/profiles/{profile_id}/run")
def run_profile(profile_id: int):
    profile = repo.get_profile(profile_id)
    if not profile:
        raise HTTPException(404, "Profile not found")
    task_id = WorkflowEngine.get().start_task(
        "manual", profile["account_id"], profile_id
    )
    add_log("info", "profiles", f"手动运行流水线: {profile['name']} → 任务 #{task_id}")
    return {"task_id": task_id, "status": "started"}


@app.get("/api/covers/{filename}")
def get_cover_image(filename: str):
    if not filename or ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(400, "Invalid cover filename")
    path = IMAGES_DIR / filename
    if not path.is_file():
        raise HTTPException(404, "Cover not found")
    return FileResponse(path, media_type="image/jpeg")


APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "app"))
if os.path.isdir(APP_DIR):
    app.mount("/", StaticFiles(directory=APP_DIR, html=True), name="frontend")
