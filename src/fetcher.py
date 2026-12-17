"""Concurrent news ingestion from RSS feeds and USGS Earthquake GeoJSON API."""

from __future__ import annotations

import calendar
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import feedparser
import requests

from src.config import AppConfig, CategoryConfig, FeedConfig
from src.security import redact_secrets, sanitize_url, strip_html

logger = logging.getLogger(__name__)

USER_AGENT = "DailyGlobalBriefBot/1.0 (+https://github.com)"


@dataclass
class RawArticle:
    category_id: str
    source: str
    title: str
    summary: str
    url: str
    published_at: datetime


def _is_east_asia_pacific(lon: float, lat: float) -> bool:
    """Rough bounding box covering Taiwan, Japan, Philippines, South Korea, East China Sea."""
    return 115.0 <= lon <= 150.0 and 15.0 <= lat <= 48.0


def _parse_entry_time(entry: dict) -> datetime | None:
    """Parse RSS/Atom published or updated timestamp as timezone-aware UTC datetime."""
    for key in ("published_parsed", "updated_parsed"):
        ts = entry.get(key)
        if ts:
            try:
                epoch = calendar.timegm(ts)
                return datetime.fromtimestamp(epoch, tz=timezone.utc)
            except (TypeError, ValueError, OverflowError):
                continue
    return None


def _fetch_usgs_earthquakes(
    category_id: str,
    feed: FeedConfig,
    config: AppConfig,
    cutoff_utc: datetime,
) -> list[RawArticle]:
    """Fetch significant recent earthquakes from USGS GeoJSON feed."""
    articles: list[RawArticle] = []
    resp = requests.get(
        feed.url,
        timeout=config.settings.request_timeout_sec,
        headers={"User-Agent": USER_AGENT},
    )
    resp.raise_for_status()
    data = resp.json()

    for feature in data.get("features", []):
        props = feature.get("properties") or {}
        geom = feature.get("geometry") or {}
        coords = geom.get("coordinates") or [0.0, 0.0, 0.0]

        mag = props.get("mag")
        if mag is None:
            continue
        mag_val = float(mag)
        lon, lat = float(coords[0]), float(coords[1])
        depth_km = float(coords[2]) if len(coords) > 2 and coords[2] is not None else 0.0

        min_mag = (
            config.settings.min_earthquake_mag_asia
            if _is_east_asia_pacific(lon, lat)
            else config.settings.min_earthquake_mag_global
        )
        if mag_val < min_mag:
            continue

        time_ms = props.get("time")
        published_at = (
            datetime.fromtimestamp(time_ms / 1000.0, tz=timezone.utc)
            if time_ms
            else datetime.now(tz=timezone.utc)
        )
        if published_at < cutoff_utc:
            continue

        place = str(props.get("place") or "Unknown location")
        url = sanitize_url(props.get("url"))
        if not url:
            continue

        tsunami_flag = " [Tsunami Alert]" if props.get("tsunami") else ""
        alert_level = f" (PAGER: {props['alert']})" if props.get("alert") else ""
        title = f"M{mag_val:.1f} Earthquake - {place}{tsunami_flag}{alert_level}"
        summary = (
            f"USGS reported a magnitude {mag_val:.1f} earthquake at {place}, "
            f"depth {depth_km:.1f} km. Coordinates: {lat:.2f}, {lon:.2f}."
        )
        articles.append(
            RawArticle(
                category_id=category_id,
                source=feed.name,
                title=title,
                summary=summary,
                url=url,
                published_at=published_at,
            )
        )

    articles.sort(key=lambda a: a.published_at, reverse=True)
    return articles[: config.settings.max_items_per_feed]


def _fetch_rss_feed(
    category_id: str,
    feed: FeedConfig,
    config: AppConfig,
    cutoff_utc: datetime,
) -> list[RawArticle]:
    """Fetch and parse a standard RSS/Atom feed."""
    articles: list[RawArticle] = []
    resp = requests.get(
        feed.url,
        timeout=config.settings.request_timeout_sec,
        headers={"User-Agent": USER_AGENT},
    )
    resp.raise_for_status()

    parsed = feedparser.parse(resp.content)
    now_utc = datetime.now(tz=timezone.utc)

    for entry in parsed.entries:
        title = strip_html(entry.get("title"), max_len=200)
        url = sanitize_url(entry.get("link"))
        if not title or not url:
            continue

        published_at = _parse_entry_time(entry) or now_utc
        if published_at < cutoff_utc:
            continue

        raw_desc = entry.get("summary") or entry.get("description") or ""
        summary = strip_html(raw_desc, max_len=320)

        articles.append(
            RawArticle(
                category_id=category_id,
                source=feed.name,
                title=title,
                summary=summary,
                url=url,
                published_at=published_at,
            )
        )
        if len(articles) >= config.settings.max_items_per_feed:
            break

    return articles


def _fetch_hackernews_api(
    category_id: str,
    feed: FeedConfig,
    config: AppConfig,
    cutoff_utc: datetime,
) -> list[RawArticle]:
    """Fetch top stories directly from Hacker News official Firebase API (fast, no rate limit)."""
    resp = requests.get(
        feed.url,
        timeout=config.settings.request_timeout_sec,
        headers={"User-Agent": USER_AGENT},
    )
    resp.raise_for_status()
    story_ids = (resp.json() or [])[: config.settings.max_items_per_feed + 6]

    def _get_item(sid: int) -> RawArticle | None:
        item_url = f"https://hacker-news.firebaseio.com/v0/item/{sid}.json"
        r = requests.get(item_url, timeout=8, headers={"User-Agent": USER_AGENT})
        if r.status_code != 200:
            return None
        data = r.json() or {}
        if data.get("type") != "story" or data.get("deleted") or data.get("dead"):
            return None
        title = strip_html(data.get("title"), max_len=200)
        url = sanitize_url(data.get("url")) or f"https://news.ycombinator.com/item?id={sid}"
        if not title:
            return None
        ts = data.get("time")
        published_at = (
            datetime.fromtimestamp(int(ts), tz=timezone.utc)
            if ts
            else datetime.now(tz=timezone.utc)
        )
        if published_at < cutoff_utc:
            return None
        score = int(data.get("score") or 0)
        comments = int(data.get("descendants") or 0)
        summary = f"Hacker News top story (score: {score}, comments: {comments})."
        return RawArticle(
            category_id=category_id,
            source=feed.name,
            title=title,
            summary=summary,
            url=url,
            published_at=published_at,
        )

    articles: list[RawArticle] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for art in pool.map(_get_item, story_ids):
            if art is not None:
                articles.append(art)
            if len(articles) >= config.settings.max_items_per_feed:
                break
    return articles


def _fetch_single_feed(
    category: CategoryConfig,
    feed: FeedConfig,
    config: AppConfig,
    cutoff_utc: datetime,
) -> tuple[str, list[RawArticle], str | None]:
    """Wrapper to fetch one feed safely without crashing the whole pipeline."""
    try:
        if feed.feed_type == "usgs_geojson":
            items = _fetch_usgs_earthquakes(category.id, feed, config, cutoff_utc)
        elif feed.feed_type == "hackernews_api":
            items = _fetch_hackernews_api(category.id, feed, config, cutoff_utc)
        else:
            items = _fetch_rss_feed(category.id, feed, config, cutoff_utc)
        return feed.name, items, None
    except Exception as exc:
        return feed.name, [], redact_secrets(f"{type(exc).__name__}: {exc}")


def fetch_all_news(config: AppConfig) -> dict[str, list[RawArticle]]:
    """Fetch news concurrently across all configured categories and deduplicate."""
    cutoff_utc = datetime.now(tz=timezone.utc) - timedelta(hours=config.settings.lookback_hours)
    by_category: dict[str, list[RawArticle]] = {cat.id: [] for cat in config.categories}

    tasks = [(cat, fd) for cat in config.categories for fd in cat.feeds]
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()

    with ThreadPoolExecutor(max_workers=8) as executor:
        future_map = {
            executor.submit(_fetch_single_feed, cat, fd, config, cutoff_utc): (cat, fd)
            for cat, fd in tasks
        }
        for future in as_completed(future_map):
            cat, fd = future_map[future]
            feed_name, items, err = future.result()
            if err:
                logger.warning("[%s] %s failed: %s", cat.id, feed_name, err)
                continue
            added = 0
            for item in items:
                norm_title = item.title.lower().strip()
                if item.url in seen_urls or norm_title in seen_titles:
                    continue
                seen_urls.add(item.url)
                seen_titles.add(norm_title)
                by_category[cat.id].append(item)
                added += 1
            logger.info("[%s] %s: fetched %d items (%d unique)", cat.id, feed_name, len(items), added)

    for cat_id, items in by_category.items():
        items.sort(key=lambda a: a.published_at, reverse=True)

    return by_category
