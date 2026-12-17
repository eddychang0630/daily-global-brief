"""Configuration loader for sources.yaml and environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from src.security import sanitize_url

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "sources.yaml"
DOCS_DIR = PROJECT_ROOT / "docs"


@dataclass(frozen=True)
class FeedConfig:
    name: str
    url: str
    feed_type: str = "rss"


@dataclass(frozen=True)
class CategoryConfig:
    id: str
    name: str
    short_name: str
    emoji: str
    color: str
    target_items: int
    description: str
    feeds: list[FeedConfig] = field(default_factory=list)


@dataclass(frozen=True)
class AppSettings:
    lookback_hours: int = 36
    max_items_per_feed: int = 12
    request_timeout_sec: int = 15
    min_earthquake_mag_global: float = 5.5
    min_earthquake_mag_asia: float = 5.0


@dataclass(frozen=True)
class AppConfig:
    settings: AppSettings
    focus_regions: list[str]
    categories: list[CategoryConfig]
    gemini_api_key: str
    gemini_model: str
    line_channel_access_token: str
    line_user_id: str
    public_site_url: str | None
    timezone: str


def load_config(config_path: Path | None = None) -> AppConfig:
    """Load YAML configuration and .env environment variables."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    path = config_path or DEFAULT_CONFIG_PATH
    with path.open("r", encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f) or {}

    raw_settings = raw.get("settings", {})
    settings = AppSettings(
        lookback_hours=int(raw_settings.get("lookback_hours", 36)),
        max_items_per_feed=int(raw_settings.get("max_items_per_feed", 12)),
        request_timeout_sec=int(raw_settings.get("request_timeout_sec", 15)),
        min_earthquake_mag_global=float(raw_settings.get("min_earthquake_mag_global", 5.5)),
        min_earthquake_mag_asia=float(raw_settings.get("min_earthquake_mag_asia", 5.0)),
    )

    categories: list[CategoryConfig] = []
    for cat in raw.get("categories", []):
        feeds = [
            FeedConfig(
                name=str(fd["name"]),
                url=str(fd["url"]),
                feed_type=str(fd.get("type", "rss")),
            )
            for fd in cat.get("feeds", [])
        ]
        categories.append(
            CategoryConfig(
                id=str(cat["id"]),
                name=str(cat["name"]),
                short_name=str(cat.get("short_name", cat["name"])),
                emoji=str(cat.get("emoji", "📰")),
                color=str(cat.get("color", "#1E293B")),
                target_items=int(cat.get("target_items", 2)),
                description=str(cat.get("description", "")),
                feeds=feeds,
            )
        )

    raw_public_url = os.getenv("PUBLIC_SITE_URL", "").strip().rstrip("/")
    public_site_url = sanitize_url(raw_public_url) if raw_public_url else None

    return AppConfig(
        settings=settings,
        focus_regions=[str(r) for r in raw.get("focus_regions", [])],
        categories=categories,
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite",
        line_channel_access_token=os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip(),
        line_user_id=os.getenv("LINE_USER_ID", "").strip(),
        public_site_url=public_site_url,
        timezone=os.getenv("TIMEZONE", "Asia/Taipei").strip() or "Asia/Taipei",
    )
