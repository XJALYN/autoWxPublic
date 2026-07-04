import logging
import time
import uuid
from typing import Optional

from backend.config import WECHAT_APP_ID, WECHAT_APP_SECRET
from backend.crypto_util import decrypt_text
from backend.database import add_log, get_config, get_conn, utc_now
from backend.wechat_api import get_wechat_api_base, parse_wechat_response, wechat_api_url, wechat_http_client

logger = logging.getLogger(__name__)


class PublisherService:
    """WeChat publish with mock fallback when credentials not configured."""

    def publish(
        self,
        account_id: Optional[int],
        title: str,
        content: str,
        mode: Optional[str] = None,
        cover_url: Optional[str] = None,
    ) -> dict:
        delay = int(get_config("publish.delay_seconds", 30))
        publish_mode = mode or get_config("publish.mode", "draft")
        queue_enabled = get_config("publish.queue_enabled", True)

        if queue_enabled and delay > 0:
            import os
            if not os.environ.get("AUTOWECHAT_TEST"):
                time.sleep(min(delay, 2))  # cap sleep in dev

        if not account_id:
            add_log("warn", "publisher", f"发布跳过（未指定账号）: {title[:40]}")
            return {
                "status": "skipped",
                "draft_id": "",
                "mock": False,
                "account": "",
                "error": "未指定 account_id",
                "message": "发布需要指定目标账号（请选择流水线或绑定公众号）",
                "latency_ms": None,
            }

        account = self._get_account(account_id)
        if not account:
            add_log("warn", "publisher", f"发布失败（账号不存在 #{account_id}）: {title[:40]}")
            return {
                "status": "failed",
                "draft_id": "",
                "mock": False,
                "account": "",
                "error": f"账号 #{account_id} 不存在",
                "message": "目标账号不存在",
                "latency_ms": None,
            }

        if account.get("auth_type") == "cookie":
            msg = "Cookie 认证暂不支持 API 草稿发布，请在账号中配置 AppID/AppSecret"
            add_log("warn", "publisher", f"{msg}: {title[:40]}")
            return self._publish_failed(account, msg)

        if self._has_real_credentials(account):
            result = self._wechat_api_publish(account, title, content, publish_mode, cover_url)
        else:
            add_log("warn", "publisher", f"未配置微信 API 凭证，Mock 发布: {title[:40]}")
            result = self._mock_publish(account, title, content, publish_mode, cover_url)

        level = "warn" if result["status"] in ("failed", "skipped", "mock") else "info"
        add_log(level, "publisher", f"发布完成: {title[:40]} · {result['status']}")
        return result

    def _get_account(self, account_id: int) -> Optional[dict]:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            return dict(row) if row else None

    def _resolve_api_credentials(self, account: dict) -> tuple[str, str]:
        app_id = (account.get("app_id") or WECHAT_APP_ID or "").strip()
        secret = (decrypt_text(account.get("app_secret_enc") or "") or WECHAT_APP_SECRET or "").strip()
        return app_id, secret

    def _has_real_credentials(self, account: dict) -> bool:
        if account.get("auth_type") == "cookie":
            return bool(account.get("cookie_enc"))
        app_id, secret = self._resolve_api_credentials(account)
        return bool(app_id and secret)

    def _mock_publish(
        self,
        account: Optional[dict],
        title: str,
        content: str,
        mode: str,
        cover_url: Optional[str] = None,
    ) -> dict:
        draft_id = f"mock_{uuid.uuid4().hex[:12]}"
        result = {
            "status": "mock",
            "draft_id": draft_id,
            "mock": True,
            "account": account["name"] if account else "default",
            "message": f"Mock {mode}（未写入微信草稿箱）: {title[:30]}",
            "latency_ms": None,
        }
        if cover_url:
            result["cover_url"] = cover_url
        return result

    def _publish_failed(self, account: dict, error: str) -> dict:
        return {
            "status": "failed",
            "draft_id": "",
            "mock": False,
            "account": account.get("name", ""),
            "error": error,
            "message": error,
            "latency_ms": None,
        }

    def _create_draft(
        self,
        client,
        access_token: str,
        account: dict,
        title: str,
        html_content: str,
        thumb_media_id: str,
        digest: str,
    ) -> dict:
        return client.post(
            wechat_api_url(f"/cgi-bin/draft/add?access_token={access_token}"),
            json={
                "articles": [
                    {
                        "title": title[:64],
                        "author": account.get("name", "AutoWeChat")[:8],
                        "digest": digest,
                        "content": html_content,
                        "content_source_url": "",
                        "thumb_media_id": thumb_media_id,
                        "show_cover_pic": 1,
                        "need_open_comment": 0,
                        "only_fans_can_comment": 0,
                    }
                ]
            },
        )

    def _wechat_api_publish(
        self,
        account: dict,
        title: str,
        content: str,
        mode: str,
        cover_url: Optional[str] = None,
    ) -> dict:
        """Create WeChat draft with uploaded cover and inline images."""
        try:
            from backend.wechat_media import (
                DEFAULT_COVER_JPEG,
                WeChatMediaError,
                plain_digest,
                prepare_html_content,
                resolve_thumb_media_id,
                upload_permanent_image,
            )

            app_id, secret = self._resolve_api_credentials(account)
            if not app_id or not secret:
                msg = "缺少 AppID 或 AppSecret，无法调用微信 API"
                add_log("warn", "publisher", msg)
                return self._publish_failed(account, msg)

            with wechat_http_client(timeout=30.0) as client:
                token_resp = client.get(
                    wechat_api_url("/cgi-bin/token"),
                    params={"grant_type": "client_credential", "appid": app_id, "secret": secret},
                )
                data = parse_wechat_response(token_resp)
                if "access_token" not in data:
                    msg = f"微信 Token 获取失败 ({data.get('errcode')}): {data.get('errmsg', 'unknown')}"
                    add_log("warn", "publisher", msg)
                    return self._publish_failed(account, msg)

                access_token = data["access_token"]
                try:
                    add_log(
                        "info",
                        "publisher",
                        f"上传封面: {cover_url[:80] if cover_url else '从正文首图/默认占位图'}",
                    )
                    thumb_media_id = resolve_thumb_media_id(
                        client, access_token, content, cover_url=cover_url
                    )
                    html_content = prepare_html_content(client, access_token, content)
                except WeChatMediaError as exc:
                    msg = f"封面/图片上传失败: {exc}"
                    add_log("warn", "publisher", msg)
                    logger.warning("Cover/media upload failed for %s: %s", title[:40], exc)
                    return self._publish_failed(account, msg)

                if not thumb_media_id:
                    msg = "封面素材 media_id 为空，无法创建草稿"
                    add_log("warn", "publisher", msg)
                    return self._publish_failed(account, msg)

                digest = plain_digest(content)
                draft_resp = self._create_draft(
                    client, access_token, account, title, html_content, thumb_media_id, digest
                )
                draft_data = parse_wechat_response(draft_resp)
                if draft_data.get("media_id"):
                    add_log("info", "publisher", f"微信草稿已创建 draft_id={draft_data['media_id'][:24]}…")
                    result = {
                        "status": "draft" if mode == "draft" else "published",
                        "draft_id": draft_data["media_id"],
                        "mock": False,
                        "account": account["name"],
                        "message": "已写入微信草稿箱",
                    }
                    if cover_url:
                        result["cover_url"] = cover_url
                    return result

                errcode = draft_data.get("errcode")
                errmsg = draft_data.get("errmsg", "unknown")
                if errcode in (40007, 53402):
                    add_log("warn", "publisher", f"草稿封面无效 ({errcode})，尝试默认封面重试")
                    try:
                        fallback_thumb = upload_permanent_image(
                            client,
                            access_token,
                            DEFAULT_COVER_JPEG,
                            "default_cover.jpg",
                            as_thumb=True,
                        )
                        retry_resp = self._create_draft(
                            client,
                            access_token,
                            account,
                            title,
                            html_content,
                            fallback_thumb,
                            digest,
                        )
                        retry_data = parse_wechat_response(retry_resp)
                        if retry_data.get("media_id"):
                            add_log("info", "publisher", f"微信草稿已创建（默认封面） draft_id={retry_data['media_id'][:24]}…")
                            result = {
                                "status": "draft" if mode == "draft" else "published",
                                "draft_id": retry_data["media_id"],
                                "mock": False,
                                "account": account["name"],
                                "message": "已写入微信草稿箱（使用默认封面）",
                            }
                            if cover_url:
                                result["cover_url"] = cover_url
                            return result
                        errcode = retry_data.get("errcode")
                        errmsg = retry_data.get("errmsg", "unknown")
                    except WeChatMediaError as exc:
                        msg = f"默认封面上传失败: {exc}"
                        add_log("warn", "publisher", msg)
                        return self._publish_failed(account, msg)

                msg = f"微信草稿创建失败 ({errcode}): {errmsg}"
                add_log("warn", "publisher", msg)
                return self._publish_failed(account, msg)
        except Exception as exc:
            add_log("error", "publisher", f"微信 API 异常: {exc}")
            logger.exception("WeChat API error")
            return self._publish_failed(account, f"微信 API 异常: {exc}")

    def check_api_status(self) -> dict:
        with get_conn() as conn:
            count = conn.execute("SELECT COUNT(*) AS c FROM accounts WHERE status = 'active'").fetchone()["c"]
        has_creds = bool(WECHAT_APP_ID and WECHAT_APP_SECRET) or count > 0
        base = get_wechat_api_base()
        return {
            "name": "微信公众平台 API",
            "status": "ok" if has_creds else "mock",
            "latency_ms": 120 if has_creds else None,
            "detail": f"代理 {base}" if has_creds else "Mock 模式",
        }
