import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import urljoin

import feedparser
import httpx
from bs4 import BeautifulSoup

from backend.database import add_log, get_config, get_conn
from backend.services.dedup import simhash
from backend.services.text_processor import clean_html

logger = logging.getLogger(__name__)

_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


@dataclass
class CollectOverrides:
    rss_feeds: Optional[list[str]] = None
    crawl_urls: Optional[list[str]] = None


@dataclass
class CollectedArticle:
    title: str
    content: str
    source: str
    source_url: str
    simhash: str


class CollectorService:
    def collect(self, overrides: Optional[CollectOverrides] = None) -> list[CollectedArticle]:
        articles: list[CollectedArticle] = []
        dedup_enabled = get_config("collect.dedup_enabled", True)

        existing_hashes: list[str] = []
        if dedup_enabled:
            with get_conn() as conn:
                rows = conn.execute("SELECT simhash FROM articles WHERE simhash IS NOT NULL").fetchall()
                existing_hashes = [r["simhash"] for r in rows]

        if os.environ.get("AUTOWECHAT_TEST"):
            articles.extend(self._fallback_mock(existing_hashes, dedup_enabled))
            add_log("info", "collector", f"测试模式采集，共 {len(articles)} 篇")
            return articles

        profile_rss = overrides.rss_feeds if overrides and overrides.rss_feeds else None
        profile_crawl = overrides.crawl_urls if overrides and overrides.crawl_urls else None

        rss_feeds = profile_rss if profile_rss else get_config("collect.rss_feeds", [])
        crawl_urls = profile_crawl if profile_crawl else (get_config("collect.crawl_urls", []) or [])
        rss_enabled = bool(profile_rss) or get_config("collect.rss_enabled", True)
        crawl_enabled = bool(profile_crawl) or get_config("collect.crawl_enabled", False)

        if rss_enabled:
            if not rss_feeds:
                add_log("warn", "collector", "RSS 已启用但未配置订阅地址")
            for feed_url in rss_feeds:
                try:
                    batch = self._parse_rss(feed_url, existing_hashes, dedup_enabled)
                    articles.extend(batch)
                    if not batch:
                        add_log("warn", "collector", f"RSS 无新条目: {feed_url}")
                except Exception as exc:
                    add_log("warn", "collector", f"RSS 解析失败 {feed_url}: {exc}")
                    logger.warning("RSS failed %s: %s", feed_url, exc)

        if crawl_enabled:
            if get_config("collect.wewe_rss_enabled", False):
                try:
                    articles.extend(self._collect_wewe_rss(existing_hashes, dedup_enabled))
                except Exception as exc:
                    add_log("warn", "collector", f"wewe-rss 桥接失败: {exc}")
                    logger.warning("wewe-rss failed: %s", exc)

            crawl_urls = crawl_urls or []
            if crawl_urls:
                try:
                    articles.extend(self._crawl_urls(crawl_urls, existing_hashes, dedup_enabled))
                except Exception as exc:
                    add_log("warn", "collector", f"网页抓取失败: {exc}")
                    logger.warning("Crawl failed: %s", exc)
            elif not get_config("collect.wewe_rss_enabled", False):
                add_log("warn", "collector", "网页抓取已启用但未配置 URL 列表")

        if not articles and not rss_enabled and not crawl_enabled:
            add_log("warn", "collector", "采集功能未启用：请在设置中开启 RSS 或网页抓取")
        elif not articles:
            add_log(
                "warn",
                "collector",
                "真实采集无新文章（源暂无更新、已全部去重或请求失败），未使用 Mock 回退",
            )

        add_log("info", "collector", f"采集完成，共 {len(articles)} 篇新文章")
        return articles

    def test_rss_feeds(self, feeds: list[str]) -> dict[str, Any]:
        start = time.perf_counter()
        feeds = [f.strip() for f in feeds if f and f.strip()]
        if not feeds:
            return {
                "ok": False,
                "message": "未配置 RSS 地址",
                "latency_ms": 0,
                "results": [],
            }

        if os.environ.get("AUTOWECHAT_TEST"):
            latency = int((time.perf_counter() - start) * 1000)
            return {
                "ok": True,
                "message": "测试模式：RSS 格式有效",
                "latency_ms": latency,
                "detail": "mock",
                "results": [
                    {"url": url, "ok": True, "latency_ms": 1, "detail": "mock", "title": "Mock Feed"}
                    for url in feeds
                ],
            }

        results: list[dict[str, Any]] = []
        for feed_url in feeds:
            item_start = time.perf_counter()
            try:
                info = self._probe_rss_feed(feed_url)
                results.append(
                    {
                        "url": feed_url,
                        "ok": True,
                        "latency_ms": int((time.perf_counter() - item_start) * 1000),
                        "detail": f"{info['entry_count']} 条",
                        "title": info["title"],
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "url": feed_url,
                        "ok": False,
                        "latency_ms": int((time.perf_counter() - item_start) * 1000),
                        "detail": str(exc),
                    }
                )

        ok_count = sum(1 for item in results if item["ok"])
        total = len(results)
        return {
            "ok": ok_count == total and total > 0,
            "message": f"{ok_count}/{total} 源可用" if ok_count else "全部 RSS 源不可用",
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "results": results,
        }

    def test_crawl(
        self,
        urls: list[str],
        playwright_enabled: bool = False,
        wewe_rss_enabled: bool = False,
        wewe_rss_base: Optional[str] = None,
        wewe_rss_feeds: Optional[list[str]] = None,
        wewe_rss_feed_id: Optional[str] = None,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        urls = [u.strip() for u in urls if u and u.strip()]
        wewe_rss_feeds = wewe_rss_feeds or []

        if not urls and not wewe_rss_enabled:
            return {
                "ok": False,
                "message": "未配置抓取 URL，且未启用 wewe-rss",
                "latency_ms": 0,
                "results": [],
            }

        if os.environ.get("AUTOWECHAT_TEST"):
            latency = int((time.perf_counter() - start) * 1000)
            results = [
                {"url": url, "ok": True, "latency_ms": 1, "detail": "mock", "title": "Mock Page"}
                for url in urls
            ]
            if wewe_rss_enabled:
                results.append(
                    {
                        "url": wewe_rss_base or "http://127.0.0.1:4000",
                        "ok": True,
                        "latency_ms": 1,
                        "detail": "mock",
                        "title": "wewe-rss",
                    }
                )
            return {
                "ok": True,
                "message": "测试模式：抓取配置有效",
                "latency_ms": latency,
                "detail": "mock",
                "results": results,
            }

        results: list[dict[str, Any]] = []
        for url in urls:
            item_start = time.perf_counter()
            try:
                info = self._probe_crawl_url(url, playwright_enabled)
                results.append(
                    {
                        "url": url,
                        "ok": True,
                        "latency_ms": int((time.perf_counter() - item_start) * 1000),
                        "detail": info["detail"],
                        "title": info["title"],
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "url": url,
                        "ok": False,
                        "latency_ms": int((time.perf_counter() - item_start) * 1000),
                        "detail": str(exc),
                    }
                )

        if wewe_rss_enabled:
            item_start = time.perf_counter()
            try:
                info = self._probe_wewe_rss(wewe_rss_base, wewe_rss_feeds, wewe_rss_feed_id or "")
                results.append(
                    {
                        "url": info["url"],
                        "ok": True,
                        "latency_ms": int((time.perf_counter() - item_start) * 1000),
                        "detail": info["detail"],
                        "title": "wewe-rss",
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "url": (wewe_rss_base or "http://127.0.0.1:4000").rstrip("/"),
                        "ok": False,
                        "latency_ms": int((time.perf_counter() - item_start) * 1000),
                        "detail": str(exc),
                        "title": "wewe-rss",
                    }
                )

        ok_count = sum(1 for item in results if item["ok"])
        total = len(results)
        return {
            "ok": ok_count == total and total > 0,
            "message": f"{ok_count}/{total} 项可用" if ok_count else "全部抓取项不可用",
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "results": results,
        }

    def _probe_rss_feed(self, feed_url: str) -> dict[str, Any]:
        resp = self._http_get(feed_url, timeout=15.0)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.text)

        if parsed.bozo and not parsed.entries:
            exc = getattr(parsed, "bozo_exception", None)
            raise RuntimeError(str(exc) if exc else "feed 解析失败或无条目")

        return {
            "title": (parsed.feed.get("title") or feed_url)[:80],
            "entry_count": len(parsed.entries),
        }

    def _probe_crawl_url(self, url: str, playwright_enabled: bool) -> dict[str, Any]:
        html = self._fetch_page_html(url, playwright=playwright_enabled)
        soup = BeautifulSoup(html, "html.parser")
        title = ""
        if soup.title and soup.title.string:
            title = soup.title.string.strip()
        if not title:
            title = url
        mode = "Playwright" if playwright_enabled else "HTTP"
        return {"title": title[:80], "detail": f"{mode} · {len(html)} 字节"}

    def _probe_wewe_rss(
        self, base: Optional[str], feeds: list[str], feed_id: str
    ) -> dict[str, Any]:
        base = (base or get_config("collect.wewe_rss_base", "http://127.0.0.1:4000") or "").rstrip("/")
        resolved: list[str] = []
        for feed_url in feeds:
            if feed_url.startswith("/"):
                resolved.append(urljoin(f"{base}/", feed_url.lstrip("/")))
            elif feed_url.startswith("http"):
                resolved.append(feed_url)
            else:
                resolved.append(f"{base}/feeds/{feed_url}.rss")
        if not resolved and feed_id:
            resolved = [f"{base}/feeds/{feed_id}.rss"]

        if resolved:
            probe = self._probe_rss_feed(resolved[0])
            return {
                "url": resolved[0],
                "detail": f"{probe['entry_count']} 条 · {probe['title'][:40]}",
            }

        resp = self._http_get(base, timeout=10.0)
        resp.raise_for_status()
        return {"url": base, "detail": f"HTTP {resp.status_code}"}

    def _http_get(self, url: str, timeout: float = 30.0) -> httpx.Response:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers=_HTTP_HEADERS,
            trust_env=False,
        ) as client:
            return client.get(url)

    def _fetch_page_html(self, url: str, playwright: Optional[bool] = None) -> str:
        use_playwright = (
            get_config("collect.playwright_enabled", False)
            if playwright is None
            else playwright
        )
        if use_playwright:
            html = self._fetch_with_playwright(url)
            if html:
                return html
        resp = self._http_get(url)
        resp.raise_for_status()
        return resp.text

    def _fetch_with_playwright(self, url: str) -> Optional[str]:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            add_log("warn", "collector", "Playwright 未安装，使用 HTTP 抓取（pip install playwright && playwright install）")
            return None

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                html = page.content()
                browser.close()
                return html
        except Exception as exc:
            add_log("warn", "collector", f"Playwright 抓取失败，回退 HTTP: {exc}")
            return None

    def _parse_rss(
        self, feed_url: str, existing_hashes: list[str], dedup_enabled: bool
    ) -> list[CollectedArticle]:
        result: list[CollectedArticle] = []
        resp = self._http_get(feed_url, timeout=20.0)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.text)

        if parsed.bozo and not parsed.entries:
            exc = getattr(parsed, "bozo_exception", None)
            raise RuntimeError(str(exc) if exc else "feed 解析失败或无条目")

        source_name = (parsed.feed.get("title") or feed_url)[:40]

        for entry in parsed.entries[:5]:
            title = entry.get("title", "Untitled")
            link = entry.get("link", "")
            summary = entry.get("summary", entry.get("description", ""))
            content = clean_html(summary) or title

            h = simhash(f"{title}\n{content}")
            if dedup_enabled and h in existing_hashes:
                continue
            if dedup_enabled:
                existing_hashes.append(h)

            result.append(
                CollectedArticle(
                    title=title[:200],
                    content=content[:5000],
                    source=f"RSS · {source_name}",
                    source_url=link or feed_url,
                    simhash=h,
                )
            )
        return result

    def _crawl_urls(
        self, urls: list[str], existing_hashes: list[str], dedup_enabled: bool
    ) -> list[CollectedArticle]:
        result: list[CollectedArticle] = []
        for url in urls:
            url = (url or "").strip()
            if not url:
                continue
            try:
                article = self._crawl_page(url)
            except Exception as exc:
                add_log("warn", "collector", f"抓取失败 {url}: {exc}")
                continue
            if not article:
                continue
            if dedup_enabled and article.simhash in existing_hashes:
                continue
            if dedup_enabled:
                existing_hashes.append(article.simhash)
            result.append(article)
        return result

    def _crawl_page(self, url: str) -> Optional[CollectedArticle]:
        html = self._fetch_page_html(url)
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()

        title = ""
        if soup.title and soup.title.string:
            title = soup.title.string.strip()
        og_title = soup.find("meta", property="og:title")
        if og_title and og_title.get("content"):
            title = og_title["content"].strip()
        if not title:
            title = url

        content = ""
        for selector in ("article", "main", '[role="main"]', ".article", ".post", "#content"):
            node = soup.select_one(selector)
            if node:
                content = clean_html(str(node))
                if len(content) >= 80:
                    break
        if len(content) < 80 and soup.body:
            content = clean_html(str(soup.body))
        if not content:
            content = title

        h = simhash(f"{title}\n{content}")
        return CollectedArticle(
            title=title[:200],
            content=content[:5000],
            source="网页爬虫",
            source_url=url,
            simhash=h,
        )

    def _collect_wewe_rss(self, existing_hashes: list[str], dedup_enabled: bool) -> list[CollectedArticle]:
        base = (get_config("collect.wewe_rss_base", "http://127.0.0.1:4000") or "").rstrip("/")
        feeds = get_config("collect.wewe_rss_feeds", []) or []
        if not feeds:
            feed_id = get_config("collect.wewe_rss_feed_id", "")
            if feed_id:
                feeds = [f"{base}/feeds/{feed_id}.rss"]
            else:
                add_log("warn", "collector", "wewe-rss 已启用但未配置 feed ID 或 RSS 地址")
                return []

        articles: list[CollectedArticle] = []
        for feed_url in feeds:
            if feed_url.startswith("/"):
                feed_url = urljoin(f"{base}/", feed_url.lstrip("/"))
            elif not feed_url.startswith("http"):
                feed_url = f"{base}/feeds/{feed_url}.rss"
            batch = self._parse_rss(feed_url, existing_hashes, dedup_enabled)
            for item in batch:
                item.source = item.source.replace("RSS ·", "wewe-rss ·", 1)
            articles.extend(batch)
        return articles

    def _fallback_mock(self, existing_hashes: list[str], dedup_enabled: bool) -> list[CollectedArticle]:
        ts = int(time.time())
        sample = CollectedArticle(
            title=f"本地 Mock 采集文章 #{ts % 10000}",
            content="RSS/网页源暂不可用或已全部去重，使用本地 Mock 数据继续工作流测试。",
            source="Mock · Local",
            source_url=f"mock://local/{ts}",
            simhash="",
        )
        sample.simhash = simhash(f"{sample.title}\n{sample.content}")
        if dedup_enabled and sample.simhash in existing_hashes:
            return []
        add_log("warn", "collector", "真实采集无结果，已回退 Mock 数据")
        return [sample]
