from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field


class AccountCreate(BaseModel):
    name: str
    auth_type: str = "appid"
    app_id: Optional[str] = None
    app_secret: Optional[str] = None
    cookie: Optional[str] = None
    avatar_url: Optional[str] = None
    qr_code_url: Optional[str] = None
    guide_text: Optional[str] = None
    account_slogan: Optional[str] = None


class AccountUpdate(BaseModel):
    name: Optional[str] = None
    auth_type: Optional[str] = None
    app_id: Optional[str] = None
    app_secret: Optional[str] = None
    cookie: Optional[str] = None
    status: Optional[str] = None
    avatar_url: Optional[str] = None
    qr_code_url: Optional[str] = None
    guide_text: Optional[str] = None
    account_slogan: Optional[str] = None


class AccountTestRequest(BaseModel):
    name: Optional[str] = None
    auth_type: str = "appid"
    app_id: Optional[str] = None
    app_secret: Optional[str] = None
    cookie: Optional[str] = None


class SettingsUpdate(BaseModel):
    settings: dict[str, Any]


class TaskStartRequest(BaseModel):
    account_id: Optional[int] = None
    profile_id: Optional[int] = None


class ProfileCreate(BaseModel):
    name: str
    account_id: int
    enabled: bool = True
    rss_feeds: list[str] = Field(default_factory=list)
    crawl_urls: list[str] = Field(default_factory=list)
    schedule_cron: Optional[str] = None
    prompt_override: Optional[str] = None
    publish_mode: Optional[str] = None
    footer_follow_enabled: Optional[bool] = None
    footer_mindmap_enabled: Optional[bool] = None
    footer_card_style: Optional[str] = None


class ProfileUpdate(BaseModel):
    name: Optional[str] = None
    account_id: Optional[int] = None
    enabled: Optional[bool] = None
    rss_feeds: Optional[list[str]] = None
    crawl_urls: Optional[list[str]] = None
    schedule_cron: Optional[str] = None
    prompt_override: Optional[str] = None
    publish_mode: Optional[str] = None
    footer_follow_enabled: Optional[bool] = None
    footer_mindmap_enabled: Optional[bool] = None
    footer_card_style: Optional[str] = None


class AICommandRequest(BaseModel):
    message: str


class ScheduleUpdate(BaseModel):
    enabled: bool
    times: list[str] = Field(default_factory=list)
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])


class ModelTestRequest(BaseModel):
    type: Optional[str] = None
    env: str = "local"
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None


class CollectRssTestRequest(BaseModel):
    feeds: list[str] = Field(default_factory=list)


class CollectCrawlTestRequest(BaseModel):
    urls: list[str] = Field(default_factory=list)
    playwright_enabled: bool = False
    wewe_rss_enabled: bool = False
    wewe_rss_base: Optional[str] = None
    wewe_rss_feeds: list[str] = Field(default_factory=list)
    wewe_rss_feed_id: Optional[str] = None


class ArticleCreate(BaseModel):
    title: str
    content: Optional[str] = None
    summary: Optional[str] = None
    status: str = "draft"
    account_id: Optional[int] = None
    source: Optional[str] = None
    source_url: Optional[str] = None
    cover_url: Optional[str] = None


class ArticleUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    summary: Optional[str] = None
    status: Optional[str] = None
    account_id: Optional[int] = None
    cover_url: Optional[str] = None


class ArticleBulkDelete(BaseModel):
    ids: Optional[list[int]] = None
    status: Optional[str] = None


class FormatWechatRequest(BaseModel):
    content: str = ""
