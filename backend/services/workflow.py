import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

from backend.database import add_log, get_config, get_conn, utc_now
from backend.services.collector import CollectorService, CollectOverrides
from backend.services.cover import CoverGenerationError, CoverService
from backend.services.footer_enhance import FooterEnhanceService
from backend.services.generation_stream import publish as stream_publish
from backend.services.llm import LLMService
from backend.services.publisher import PublisherService
from backend.services.quality import check_quality
from backend.wechat_format import format_wechat_html

logger = logging.getLogger(__name__)


class WorkflowCancelled(Exception):
    """Raised when a running workflow is cancelled mid-step."""


def _empty_step_details() -> dict[str, Any]:
    return {
        "collect": {"status": "pending", "count": 0, "source": "", "items": []},
        "generate": {
            "status": "pending",
            "model": "",
            "items": [],
            "current": {
                "article_id": None,
                "original_title": "",
                "stream_text": "",
                "stream_status": "idle",
                "index": 0,
            },
        },
        "quality": {"status": "pending", "items": []},
        "footer": {"status": "pending", "items": []},
        "cover": {"status": "pending", "method": "html", "items": []},
        "publish": {"status": "pending", "items": []},
    }


def _snippet(text: str, max_len: int = 120) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1] + "…"


def _cover_snippet(text: str, max_len: int = 120) -> str:
    """Plain-text snippet for cover rendering (never truncate raw HTML mid-tag)."""
    from backend.services.text_processor import clean_html

    return _snippet(clean_html(text), max_len=max_len)


class WorkflowEngine:
    _instance: Optional["WorkflowEngine"] = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self.collector = CollectorService()
        self.llm = LLMService()
        self.cover = CoverService()
        self.footer = FooterEnhanceService()
        self.publisher = PublisherService()
        self._executor: Optional[ThreadPoolExecutor] = None
        self._active_tasks: dict[int, threading.Event] = {}
        self._paused_tasks: set[int] = set()

    @classmethod
    def get(cls) -> "WorkflowEngine":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def _get_executor(self) -> ThreadPoolExecutor:
        max_workers = int(get_config("system.concurrency", 2))
        if self._executor is None or self._executor._max_workers != max_workers:
            if self._executor:
                self._executor.shutdown(wait=False)
            self._executor = ThreadPoolExecutor(max_workers=max_workers)
        return self._executor

    def start_task(
        self,
        trigger_type: str = "manual",
        account_id: Optional[int] = None,
        profile_id: Optional[int] = None,
    ) -> int:
        task_id = self._create_task(trigger_type, account_id, profile_id)
        cancel_event = threading.Event()
        self._active_tasks[task_id] = cancel_event
        self._get_executor().submit(
            self._run_workflow, task_id, account_id, profile_id, cancel_event
        )
        label = f"profile #{profile_id}" if profile_id else f"account #{account_id}" if account_id else "global"
        add_log("info", "scheduler", f"任务 #{task_id} 已启动 ({trigger_type}, {label})")
        return task_id

    def cancel_task(self, task_id: int) -> bool:
        event = self._active_tasks.get(task_id)
        if event:
            event.set()
            self._update_task(task_id, status="cancelled", message="用户取消")
            add_log("warn", "scheduler", f"任务 #{task_id} 已取消")
            return True
        with get_conn() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row and row["status"] in ("queued", "running"):
                self._update_task(task_id, status="cancelled", message="用户取消")
                return True
        return False

    def pause_task(self, task_id: int) -> bool:
        if task_id in self._active_tasks:
            self._paused_tasks.add(task_id)
            self._update_task(task_id, message="已暂停")
            add_log("info", "scheduler", f"任务 #{task_id} 已暂停")
            return True
        with get_conn() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row and row["status"] in ("queued", "running"):
                self._update_task(task_id, status="cancelled", message="已停止（任务未在运行）")
                add_log("warn", "scheduler", f"任务 #{task_id} 已强制停止")
                return True
        return False

    def resume_task(self, task_id: int) -> bool:
        if task_id in self._paused_tasks:
            self._paused_tasks.discard(task_id)
            self._update_task(task_id, message="已恢复")
            return True
        return False

    def _create_task(
        self, trigger_type: str, account_id: Optional[int], profile_id: Optional[int] = None
    ) -> int:
        now = utc_now()
        details = json.dumps(_empty_step_details(), ensure_ascii=False)
        with get_conn() as conn:
            cur = conn.execute(
                """INSERT INTO tasks (trigger_type, status, account_id, profile_id, step_details, created_at, started_at)
                   VALUES (?, 'queued', ?, ?, ?, ?, ?)""",
                (trigger_type, account_id, profile_id, details, now, now),
            )
            return cur.lastrowid

    def _update_task(self, task_id: int, **fields) -> None:
        if not fields:
            return
        fields["updated"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in fields if k != "updated")
        vals = [v for k, v in fields.items() if k != "updated"]
        with get_conn() as conn:
            conn.execute(f"UPDATE tasks SET {cols} WHERE id = ?", (*vals, task_id))

    def _get_step_details(self, task_id: int) -> dict[str, Any]:
        with get_conn() as conn:
            row = conn.execute("SELECT step_details FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row or not row["step_details"]:
            return _empty_step_details()
        try:
            return json.loads(row["step_details"])
        except json.JSONDecodeError:
            return _empty_step_details()

    def _save_step_details(self, task_id: int, details: dict[str, Any]) -> None:
        self._update_task(task_id, step_details=json.dumps(details, ensure_ascii=False))

    def _model_label(self) -> str:
        model = get_config("models.text_model", "mock")
        env = get_config("models.text_env", "local")
        provider = get_config("models.text_provider", "")
        if model == "mock":
            return "mock (local)"
        if provider:
            return f"{model} ({env}/{provider})"
        return f"{model} ({env})"

    def _collect_source_label(self) -> str:
        parts = []
        if get_config("collect.rss_enabled", True):
            parts.append("RSS")
        if get_config("collect.crawl_enabled", False):
            parts.append("爬虫")
        if get_config("collect.wewe_rss_enabled", False):
            parts.append("wewe-rss")
        return " · ".join(parts) if parts else "Mock"

    def _append_pipeline(self, article_id: int, stage: str, data: dict[str, Any]) -> None:
        now = utc_now()
        entry = {"stage": stage, "at": now, **data}
        with get_conn() as conn:
            row = conn.execute("SELECT pipeline_detail FROM articles WHERE id = ?", (article_id,)).fetchone()
            if not row:
                return
            try:
                pipeline = json.loads(row["pipeline_detail"]) if row["pipeline_detail"] else {"transitions": []}
            except json.JSONDecodeError:
                pipeline = {"transitions": []}
            pipeline.setdefault("transitions", []).append(entry)
            conn.execute(
                "UPDATE articles SET pipeline_detail = ?, updated_at = ? WHERE id = ?",
                (json.dumps(pipeline, ensure_ascii=False), now, article_id),
            )

    def _set_progress(self, task_id: int, stage: str, pct: int) -> None:
        col = f"progress_{stage}"
        with get_conn() as conn:
            conn.execute(f"UPDATE tasks SET {col} = ? WHERE id = ?", (pct, task_id))

    def _wait_if_paused(self, task_id: int, cancel_event: threading.Event) -> bool:
        while task_id in self._paused_tasks:
            if cancel_event.is_set():
                return False
            time.sleep(0.2)
        return not cancel_event.is_set()

    def _load_profile(self, profile_id: Optional[int]) -> Optional[dict]:
        if not profile_id:
            return None
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM task_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["enabled"] = bool(item.get("enabled", 1))
        try:
            item["rss_feeds"] = json.loads(item["rss_feeds"]) if item.get("rss_feeds") else []
        except json.JSONDecodeError:
            item["rss_feeds"] = []
        try:
            item["crawl_urls"] = json.loads(item["crawl_urls"]) if item.get("crawl_urls") else []
        except json.JSONDecodeError:
            item["crawl_urls"] = []
        return item

    def _collect_overrides_from_profile(self, profile: Optional[dict]) -> Optional[CollectOverrides]:
        if not profile:
            return None
        rss = profile.get("rss_feeds") or []
        crawl = profile.get("crawl_urls") or []
        if not rss and not crawl:
            return None
        return CollectOverrides(
            rss_feeds=rss if rss else None,
            crawl_urls=crawl if crawl else None,
        )

    def _run_workflow(
        self,
        task_id: int,
        account_id: Optional[int],
        profile_id: Optional[int],
        cancel_event: threading.Event,
    ) -> None:
        start = time.time()
        step_details = _empty_step_details()
        profile = self._load_profile(profile_id)
        if profile and not account_id:
            account_id = profile.get("account_id")
        if not account_id:
            from backend.api.repository import get_default_publish_context

            default_account_id, default_profile_id = get_default_publish_context()
            account_id = account_id or default_account_id
            profile_id = profile_id or default_profile_id
            if default_account_id and not profile:
                profile = self._load_profile(default_profile_id)
        collect_overrides = self._collect_overrides_from_profile(profile)
        prompt_override = profile.get("prompt_override") if profile else None
        publish_mode = profile.get("publish_mode") if profile else None
        try:
            self._update_task(task_id, status="running", message="采集中...")
            if not self._wait_if_paused(task_id, cancel_event):
                return self._finish_cancelled(task_id)

            # Stage 1: Collect
            step_details["collect"]["status"] = "running"
            self._save_step_details(task_id, step_details)
            self._set_progress(task_id, "collect", 10)
            articles = self.collector.collect(collect_overrides)
            if cancel_event.is_set():
                return self._finish_cancelled(task_id)

            if articles and str(getattr(articles[0], "source", "")).startswith("Mock"):
                step_details["collect"]["source"] = "Mock（无真实源或未启用采集）"
            else:
                sources = sorted({a.source for a in articles if a.source})
                step_details["collect"]["source"] = " · ".join(sources) if sources else self._collect_source_label()
            collected = 0
            published = 0
            article_ids: dict[str, int] = {}

            for i, art in enumerate(articles):
                if cancel_event.is_set():
                    return self._finish_cancelled(task_id)
                if not self._wait_if_paused(task_id, cancel_event):
                    return self._finish_cancelled(task_id)

                article_id = self._save_article(art, task_id, account_id)
                article_ids[art.source_url] = article_id
                collected += 1
                step_details["collect"]["items"].append(
                    {
                        "title": art.title,
                        "url": art.source_url,
                        "source": art.source,
                        "article_id": article_id,
                    }
                )
                step_details["collect"]["count"] = collected
                self._save_step_details(task_id, step_details)
                self._append_pipeline(
                    article_id,
                    "collect",
                    {
                        "status": "collected",
                        "title": art.title,
                        "source": art.source,
                        "url": art.source_url,
                    },
                )
                pct = int((i + 1) / max(len(articles), 1) * 100)
                self._set_progress(task_id, "collect", pct)
                self._update_task(task_id, collected_count=collected, message=f"已采集 {collected} 篇")

            step_details["collect"]["status"] = "done" if articles else "done"
            self._save_step_details(task_id, step_details)

            if not articles:
                self._set_progress(task_id, "collect", 100)
                self._update_task(task_id, status="completed", message="无新文章", finished_at=utc_now())
                add_log("info", "workflow", f"任务 #{task_id} 完成，无新内容")
                return

            # Stage 2: Generate
            model_label = self._model_label()
            step_details["generate"]["status"] = "running"
            step_details["generate"]["model"] = model_label
            self._save_step_details(task_id, step_details)
            self._set_progress(task_id, "generate", 1)
            self._update_task(task_id, message="AI 生成中...")
            for i, art in enumerate(articles):
                if cancel_event.is_set():
                    return self._finish_cancelled(task_id)
                if not self._wait_if_paused(task_id, cancel_event):
                    return self._finish_cancelled(task_id)
                original_title = art.title
                aid = article_ids.get(art.source_url)
                step_details["generate"]["current"] = {
                    "article_id": aid,
                    "original_title": original_title,
                    "stream_text": "",
                    "stream_status": "streaming",
                    "index": i,
                }
                self._save_step_details(task_id, step_details)
                stream_publish(
                    task_id,
                    "article_start",
                    {
                        "article_id": aid,
                        "original_title": original_title,
                        "index": i,
                        "total": len(articles),
                    },
                )

                last_persist = time.monotonic()
                buffer: list[str] = []

                def on_chunk(chunk: str) -> None:
                    nonlocal last_persist
                    if cancel_event.is_set():
                        raise WorkflowCancelled()
                    buffer.append(chunk)
                    step_details["generate"]["current"]["stream_text"] = "".join(buffer)
                    now = time.monotonic()
                    if now - last_persist >= 0.35:
                        self._save_step_details(task_id, step_details)
                        last_persist = now
                    stream_publish(
                        task_id,
                        "chunk",
                        {
                            "article_id": aid,
                            "delta": chunk,
                            "stream_text": step_details["generate"]["current"]["stream_text"],
                            "index": i,
                        },
                    )

                try:
                    new_title, new_content = self.llm.rewrite(
                        art.title, art.content, on_chunk=on_chunk, prompt_override=prompt_override
                    )
                except WorkflowCancelled:
                    return self._finish_cancelled(task_id)
                new_content = format_wechat_html(new_content)
                step_details["generate"]["current"]["stream_status"] = "done"
                step_details["generate"]["current"]["stream_text"] = f"{new_title}\n\n{new_content}"
                self._update_article_content(art.source_url, original_title, new_title, new_content, "generated")
                gen_item = {
                    "article_id": aid,
                    "original_title": original_title,
                    "rewritten_title": new_title,
                    "summary": _snippet(new_content),
                    "model": model_label,
                    "stream_text": step_details["generate"]["current"]["stream_text"],
                }
                step_details["generate"]["items"].append(gen_item)
                step_details["generate"]["current"] = {
                    "article_id": None,
                    "original_title": "",
                    "stream_text": "",
                    "stream_status": "idle",
                    "index": i + 1,
                }
                self._save_step_details(task_id, step_details)
                stream_publish(
                    task_id,
                    "article_done",
                    {
                        "article_id": aid,
                        "original_title": original_title,
                        "rewritten_title": new_title,
                        "summary": _snippet(new_content),
                        "index": i,
                    },
                )
                if aid:
                    self._append_pipeline(
                        aid,
                        "generate",
                        {
                            "status": "generated",
                            "original_title": original_title,
                            "rewritten_title": new_title,
                            "summary": _snippet(new_content),
                            "model": model_label,
                        },
                    )
                pct = int((i + 1) / len(articles) * 100)
                self._set_progress(task_id, "generate", pct)

            step_details["generate"]["status"] = "done"
            self._save_step_details(task_id, step_details)
            stream_publish(task_id, "done", {"total": len(articles)})

            # Stage 3: Cover
            cover_method = str(get_config("cover.method", "html") or "html")
            step_details["cover"]["status"] = "running"
            step_details["cover"]["method"] = cover_method
            self._save_step_details(task_id, step_details)
            self._set_progress(task_id, "cover", 1)
            self._update_task(task_id, message="封面生成中...")
            for i, art in enumerate(articles):
                if cancel_event.is_set():
                    return self._finish_cancelled(task_id)
                if not self._wait_if_paused(task_id, cancel_event):
                    return self._finish_cancelled(task_id)

                article_row = self._get_article_by_url(art.source_url)
                title = article_row["title"] if article_row else art.title
                content = article_row["content"] if article_row else art.content
                summary = _cover_snippet(content)
                aid = article_ids.get(art.source_url)
                cover_url = None
                cover_source = ""
                cover_renderer = ""
                cover_template = ""
                if aid:
                    cover_url, cover_source, cover_renderer, cover_template = (
                        self._prepare_article_cover(aid, title, summary=summary, content=content)
                    )
                cover_item = {
                    "article_id": aid,
                    "title": title,
                    "cover_url": cover_url,
                    "source": cover_source,
                    "method": cover_renderer,
                    "template": cover_template,
                }
                step_details["cover"]["items"].append(cover_item)
                self._save_step_details(task_id, step_details)
                if aid:
                    self._append_pipeline(
                        aid,
                        "cover",
                        {
                            "status": "cover_ready" if cover_url else "cover_failed",
                            "cover_url": cover_url,
                            "source": cover_source,
                            "method": cover_renderer,
                            "template": cover_template,
                        },
                    )
                pct = int((i + 1) / len(articles) * 100)
                self._set_progress(task_id, "cover", pct)

            step_details["cover"]["status"] = "done"
            self._save_step_details(task_id, step_details)

            # Stage 4: Quality
            step_details["quality"]["status"] = "running"
            self._save_step_details(task_id, step_details)
            self._set_progress(task_id, "quality", 1)
            self._update_task(task_id, message="质量检查中...")
            passed_articles: list[tuple[str, str, Optional[int], Optional[str]]] = []
            for i, art in enumerate(articles):
                if cancel_event.is_set():
                    return self._finish_cancelled(task_id)
                article_row = self._get_article_by_url(art.source_url)
                title = article_row["title"] if article_row else art.title
                content = article_row["content"] if article_row else art.content
                result = check_quality(title, content)
                sensitive = [issue.replace("敏感词: ", "") for issue in result.issues if issue.startswith("敏感词:")]
                aid = article_ids.get(art.source_url)
                cover_url = article_row.get("cover_url") if article_row else None
                q_item = {
                    "article_id": aid,
                    "title": title,
                    "passed": result.passed,
                    "score": result.score,
                    "issues": result.issues,
                    "sensitive_words": sensitive,
                    "reason": "; ".join(result.issues) if result.issues else "",
                }
                step_details["quality"]["items"].append(q_item)
                self._save_step_details(task_id, step_details)
                if result.passed:
                    self._update_article_status(art.source_url, "quality_passed")
                    passed_articles.append((title, content, aid, cover_url))
                else:
                    self._update_article_status(art.source_url, "blocked")
                    add_log("warn", "quality", f"文章未通过: {title[:30]} · {result.issues}")
                if aid:
                    self._append_pipeline(
                        aid,
                        "quality",
                        {
                            "status": "quality_passed" if result.passed else "blocked",
                            "passed": result.passed,
                            "score": result.score,
                            "issues": result.issues,
                            "sensitive_words": sensitive,
                        },
                    )
                pct = int((i + 1) / len(articles) * 100)
                self._set_progress(task_id, "quality", pct)

            step_details["quality"]["status"] = "done"
            self._save_step_details(task_id, step_details)

            # Stage 5: Footer enhance
            step_details["footer"]["status"] = "running"
            self._save_step_details(task_id, step_details)
            self._update_task(task_id, message="文末增强中...")
            enhanced_articles: list[tuple[str, str, Optional[int], Optional[str]]] = []
            for i, (title, content, aid, cover_url) in enumerate(passed_articles):
                if cancel_event.is_set():
                    return self._finish_cancelled(task_id)
                enhanced_content = content
                footer_item: dict[str, Any] = {
                    "article_id": aid,
                    "title": title,
                    "follow_card_url": None,
                    "mindmap_url": None,
                    "skipped": True,
                    "items": [],
                }
                if aid:
                    try:
                        footer_result = self.footer.enhance(
                            aid, title, content, account_id, profile=profile
                        )
                        enhanced_content = footer_result.get("content") or content
                        footer_item.update(
                            {
                                "follow_card_url": footer_result.get("follow_card_url"),
                                "mindmap_url": footer_result.get("mindmap_url"),
                                "skipped": footer_result.get("skipped", True),
                                "items": footer_result.get("items") or [],
                            }
                        )
                        if enhanced_content != content:
                            self._update_article_content_by_id(aid, enhanced_content)
                        self._append_pipeline(
                            aid,
                            "footer",
                            {
                                "status": "skipped" if footer_result.get("skipped") else "done",
                                "follow_card_url": footer_result.get("follow_card_url"),
                                "mindmap_url": footer_result.get("mindmap_url"),
                                "items": footer_result.get("items") or [],
                            },
                        )
                    except Exception as exc:
                        logger.warning("Footer enhance failed for article #%s: %s", aid, exc)
                        footer_item["error"] = str(exc)
                        add_log("warn", "footer", f"文章 #{aid} 文末增强跳过: {exc}")
                enhanced_articles.append((title, enhanced_content, aid, cover_url))
                step_details["footer"]["items"].append(footer_item)
                self._save_step_details(task_id, step_details)

            step_details["footer"]["status"] = "done"
            self._save_step_details(task_id, step_details)
            passed_articles = enhanced_articles

            # Stage 6: Publish
            step_details["publish"]["status"] = "running"
            self._save_step_details(task_id, step_details)
            self._set_progress(task_id, "publish", 1)
            self._update_task(task_id, message="发布队列中...")
            for i, (title, content, aid, cover_url) in enumerate(passed_articles):
                if cancel_event.is_set():
                    return self._finish_cancelled(task_id)
                if not cover_url and aid:
                    cover_url, _, _, _ = self._prepare_article_cover(
                        aid, title, summary=_cover_snippet(content), content=content
                    )
                pub_result = self.publisher.publish(
                    account_id, title, content, mode=publish_mode, cover_url=cover_url
                )
                pub_status = pub_result.get("status", "failed")
                if pub_result.get("mock") or pub_status == "mock":
                    status = "mock"
                elif pub_status == "skipped":
                    status = "skipped"
                elif pub_status in ("published", "draft"):
                    status = pub_status
                else:
                    status = "failed"
                self._update_article_by_title(title, status, pub_result, cover_url=cover_url)
                if status in ("published", "draft"):
                    published += 1
                p_item = {
                    "article_id": aid,
                    "title": title,
                    "account": pub_result.get("account", ""),
                    "draft_id": pub_result.get("draft_id", ""),
                    "status": pub_result.get("status", status),
                    "mock": pub_result.get("mock", False),
                    "error": pub_result.get("error"),
                    "message": pub_result.get("message", ""),
                    "cover_url": pub_result.get("cover_url") or cover_url,
                }
                step_details["publish"]["items"].append(p_item)
                self._save_step_details(task_id, step_details)
                if aid:
                    self._append_pipeline(
                        aid,
                        "publish",
                        {
                            "status": status,
                            "account": pub_result.get("account", ""),
                            "draft_id": pub_result.get("draft_id", ""),
                            "mock": pub_result.get("mock", False),
                            "error": pub_result.get("error"),
                        },
                    )
                pct = int((i + 1) / max(len(passed_articles), 1) * 100)
                self._set_progress(task_id, "publish", pct)
                self._update_task(task_id, published_count=published)

            step_details["publish"]["status"] = "done"
            self._save_step_details(task_id, step_details)

            elapsed = round(time.time() - start, 2)
            self._update_task(
                task_id,
                status="completed",
                progress_collect=100,
                progress_generate=100,
                progress_cover=100,
                progress_quality=100,
                progress_publish=100,
                collected_count=collected,
                published_count=published,
                message=f"完成 · 采集 {collected} · 发布 {published}",
                finished_at=utc_now(),
            )
            add_log("info", "workflow", f"任务 #{task_id} 完成，耗时 {elapsed}s")
        except Exception as exc:
            logger.exception("Workflow failed")
            self._update_task(task_id, status="failed", error=str(exc), finished_at=utc_now())
            add_log("error", "workflow", f"任务 #{task_id} 失败: {exc}")
        finally:
            self._active_tasks.pop(task_id, None)
            self._paused_tasks.discard(task_id)

    def _finish_cancelled(self, task_id: int) -> None:
        self._update_task(task_id, status="cancelled", finished_at=utc_now())

    def _save_article(self, art, task_id: int, account_id: Optional[int]) -> int:
        now = utc_now()
        with get_conn() as conn:
            cur = conn.execute(
                """INSERT INTO articles (title, original_title, source, source_url, content, status, simhash,
                   account_id, task_id, pipeline_detail, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'collected', ?, ?, ?, ?, ?, ?)""",
                (
                    art.title,
                    art.title,
                    art.source,
                    art.source_url,
                    art.content,
                    art.simhash,
                    account_id,
                    task_id,
                    json.dumps({"transitions": []}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            return cur.lastrowid

    def _update_article_content_by_id(self, article_id: int, content: str) -> None:
        with get_conn() as conn:
            conn.execute(
                "UPDATE articles SET content = ?, updated_at = ? WHERE id = ?",
                (content, utc_now(), article_id),
            )

    def _update_article_content(
        self, source_url: str, original_title: str, title: str, content: str, status: str
    ) -> None:
        with get_conn() as conn:
            conn.execute(
                """UPDATE articles SET title = ?, original_title = ?, content = ?, status = ?, updated_at = ?
                   WHERE source_url = ?""",
                (title, original_title, content, status, utc_now(), source_url),
            )

    def _update_article_status(self, source_url: str, status: str) -> None:
        with get_conn() as conn:
            conn.execute(
                "UPDATE articles SET status = ?, updated_at = ? WHERE source_url = ?",
                (status, utc_now(), source_url),
            )

    def _prepare_article_cover(
        self,
        article_id: int,
        title: str,
        summary: str = "",
        content: str = "",
    ) -> tuple[Optional[str], str, str, str]:
        try:
            result = self.cover.generate_for_article(
                article_id, title, summary=summary, content=content
            )
            cover_url = result.get("cover_url")
            if cover_url:
                self._update_article_cover(article_id, cover_url)
            return (
                cover_url,
                str(result.get("source") or ""),
                str(result.get("method") or ""),
                str(result.get("template") or ""),
            )
        except CoverGenerationError as exc:
            add_log("warn", "cover", f"文章 #{article_id} 封面未生成: {exc}")
            return None, "failed", "", ""

    def _update_article_cover(self, article_id: int, cover_url: str) -> None:
        with get_conn() as conn:
            conn.execute(
                "UPDATE articles SET cover_url = ?, updated_at = ? WHERE id = ?",
                (cover_url, utc_now(), article_id),
            )

    def _update_article_by_title(
        self,
        title: str,
        status: str,
        pub_result: Optional[dict] = None,
        cover_url: Optional[str] = None,
    ) -> None:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT id FROM articles WHERE title = ? ORDER BY id DESC LIMIT 1",
                (title,),
            ).fetchone()
            if row:
                resolved_cover = (pub_result or {}).get("cover_url") or cover_url
                if resolved_cover:
                    conn.execute(
                        "UPDATE articles SET status = ?, cover_url = ?, updated_at = ? WHERE id = ?",
                        (status, resolved_cover, utc_now(), row["id"]),
                    )
                else:
                    conn.execute(
                        "UPDATE articles SET status = ?, updated_at = ? WHERE id = ?",
                        (status, utc_now(), row["id"]),
                    )

    def _get_article_by_url(self, source_url: str) -> Optional[dict]:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM articles WHERE source_url = ? ORDER BY id DESC LIMIT 1",
                (source_url,),
            ).fetchone()
            return dict(row) if row else None
