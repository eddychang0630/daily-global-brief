"""LINE Messaging API Flex Message Carousel builder and push notifier."""

from __future__ import annotations

import logging
from typing import Any

import requests

from src.config import AppConfig, CategoryConfig
from src.curator import CuratedNewsItem, DailyBriefing
from src.security import redact_secrets, sanitize_url

logger = logging.getLogger(__name__)

LINE_PUSH_ENDPOINT = "https://api.line.me/v2/bot/message/push"


def _safe_text(value: str | None, fallback: str = "—", max_len: int = 240) -> str:
    """LINE Flex Message rejects empty strings; guarantee non-empty bounded text."""
    text = (value or "").strip()
    if not text:
        return fallback
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def _build_cover_bubble(
    briefing: DailyBriefing,
    public_site_url: str | None,
    category_count: int,
) -> dict[str, Any]:
    """Build the first executive overview bubble in the LINE Carousel."""
    highlight_rows: list[dict[str, Any]] = []
    for idx, hl in enumerate(briefing.top_highlights[:3], 1):
        highlight_rows.append(
            {
                "type": "box",
                "layout": "baseline",
                "spacing": "sm",
                "margin": "sm" if idx > 1 else "none",
                "contents": [
                    {
                        "type": "text",
                        "text": f"0{idx}",
                        "color": "#38BDF8",
                        "size": "xs",
                        "weight": "bold",
                        "flex": 0,
                    },
                    {
                        "type": "text",
                        "text": _safe_text(hl, max_len=80),
                        "color": "#E2E8F0",
                        "size": "xs",
                        "wrap": True,
                        "flex": 1,
                    },
                ],
            }
        )

    bubble: dict[str, Any] = {
        "type": "bubble",
        "size": "kilo",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#0F172A",
            "paddingAll": "18px",
            "contents": [
                {
                    "type": "text",
                    "text": "DAILY GLOBAL BRIEF",
                    "color": "#38BDF8",
                    "size": "xxs",
                    "weight": "bold",
                },
                {
                    "type": "text",
                    "text": "🌐 每日國際早報",
                    "color": "#FFFFFF",
                    "size": "xl",
                    "weight": "bold",
                    "margin": "xs",
                },
                {
                    "type": "text",
                    "text": _safe_text(briefing.date),
                    "color": "#94A3B8",
                    "size": "xs",
                    "margin": "xs",
                },
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#1E293B",
            "paddingAll": "16px",
            "spacing": "md",
            "contents": [
                {
                    "type": "text",
                    "text": _safe_text(briefing.executive_summary, max_len=140),
                    "color": "#F8FAFC",
                    "size": "sm",
                    "weight": "bold",
                    "wrap": True,
                },
                {"type": "separator", "color": "#334155"},
                {
                    "type": "text",
                    "text": "今日三大焦點",
                    "color": "#94A3B8",
                    "size": "xxs",
                    "weight": "bold",
                },
                {
                    "type": "box",
                    "layout": "vertical",
                    "contents": highlight_rows
                    or [
                        {
                            "type": "text",
                            "text": "向右滑動查看各領域精選整理 👉",
                            "color": "#CBD5E1",
                            "size": "xs",
                            "wrap": True,
                        }
                    ],
                },
                {
                    "type": "text",
                    "text": f"👉 左右滑動瀏覽 {category_count} 大板塊卡片",
                    "color": "#64748B",
                    "size": "xxs",
                    "margin": "md",
                },
            ],
        },
    }

    safe_site = sanitize_url(public_site_url)
    if safe_site:
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#0F172A",
            "paddingAll": "12px",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#0284C7",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "閱讀完整網頁日報",
                        "uri": safe_site,
                    },
                }
            ],
        }

    return bubble


def _build_news_block(item: CuratedNewsItem, is_first: bool) -> dict[str, Any]:
    """Build one news entry inside a category bubble."""
    safe_link = sanitize_url(item.url)
    meta_text = f"[{_safe_text(item.region_tag, '國際', 12)}] · {_safe_text(item.source_name, '外媒', 24)}"

    contents: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": meta_text,
            "size": "xxs",
            "color": "#64748B",
            "weight": "bold",
        },
        {
            "type": "text",
            "text": _safe_text(item.title, max_len=70),
            "size": "sm",
            "weight": "bold",
            "color": "#0F172A",
            "wrap": True,
            "margin": "xs",
        },
        {
            "type": "text",
            "text": _safe_text(item.summary, max_len=130),
            "size": "xs",
            "color": "#334155",
            "wrap": True,
            "margin": "xs",
        },
        {
            "type": "text",
            "text": f"💡 {_safe_text(item.why_it_matters, max_len=90)}",
            "size": "xxs",
            "color": "#475569",
            "wrap": True,
            "margin": "xs",
        },
    ]

    if safe_link:
        contents.append(
            {
                "type": "text",
                "text": "閱讀原文 ↗",
                "size": "xxs",
                "color": "#0284C7",
                "weight": "bold",
                "margin": "xs",
                "action": {
                    "type": "uri",
                    "label": "閱讀原文",
                    "uri": safe_link,
                },
            }
        )

    box: dict[str, Any] = {
        "type": "box",
        "layout": "vertical",
        "margin": "none" if is_first else "md",
        "contents": contents,
    }
    if safe_link:
        box["action"] = {
            "type": "uri",
            "label": "閱讀原文",
            "uri": safe_link,
        }
    return box


def _build_category_bubble(
    cat: CategoryConfig,
    items: list[CuratedNewsItem],
    public_site_url: str | None,
    date_str: str,
) -> dict[str, Any]:
    """Build one category card bubble."""
    body_contents: list[dict[str, Any]] = []
    if not items:
        body_contents.append(
            {
                "type": "text",
                "text": "過去 24 小時內本板塊無重大突發異常事件。",
                "size": "xs",
                "color": "#64748B",
                "wrap": True,
            }
        )
    else:
        for idx, item in enumerate(items[:3]):
            if idx > 0:
                body_contents.append({"type": "separator", "margin": "md", "color": "#E2E8F0"})
            body_contents.append(_build_news_block(item, is_first=(idx == 0)))

    bubble: dict[str, Any] = {
        "type": "bubble",
        "size": "kilo",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": cat.color,
            "paddingAll": "14px",
            "contents": [
                {
                    "type": "text",
                    "text": f"{cat.emoji} {_safe_text(cat.name, max_len=24)}",
                    "color": "#FFFFFF",
                    "size": "md",
                    "weight": "bold",
                },
                {
                    "type": "text",
                    "text": f"精選 {len(items[:3])} 則 · {date_str}",
                    "color": "#F1F5F9",
                    "size": "xxs",
                    "margin": "xs",
                },
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "14px",
            "contents": body_contents,
        },
    }

    safe_site = sanitize_url(f"{public_site_url}/archive/{date_str}.html") if public_site_url else None
    if safe_site:
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "10px",
            "contents": [
                {
                    "type": "button",
                    "style": "link",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "看完整版與歷史存檔",
                        "uri": safe_site,
                    },
                }
            ],
        }

    return bubble


def build_line_flex_payload(config: AppConfig, briefing: DailyBriefing) -> dict[str, Any]:
    """Assemble the complete LINE Push API request payload (1 carousel = 1 quota unit)."""
    cat_map = {cat.id: cat for cat in config.categories}
    sec_map = {sec.category_id: sec.items for sec in briefing.sections}

    bubbles: list[dict[str, Any]] = [
        _build_cover_bubble(briefing, config.public_site_url, len(config.categories))
    ]
    for cat in config.categories:
        items = sec_map.get(cat.id, [])
        bubbles.append(
            _build_category_bubble(cat_map[cat.id], items, config.public_site_url, briefing.date)
        )

    alt_text = _safe_text(
        f"🌐 {briefing.date} 每日國際早報｜{briefing.executive_summary}",
        fallback=f"🌐 {briefing.date} 每日國際早報已送達",
        max_len=380,
    )

    return {
        "to": config.line_user_id,
        "messages": [
            {
                "type": "flex",
                "altText": alt_text,
                "contents": {
                    "type": "carousel",
                    "contents": bubbles[:12],
                },
            }
        ],
    }


def send_line_briefing(config: AppConfig, briefing: DailyBriefing) -> None:
    """Push the daily Flex Message Carousel to the configured LINE user."""
    if not config.line_channel_access_token or not config.line_user_id:
        raise RuntimeError(
            "缺少 LINE_CHANNEL_ACCESS_TOKEN 或 LINE_USER_ID。請在 .env 或 GitHub Secrets 中設定。"
        )

    payload = build_line_flex_payload(config, briefing)
    headers = {
        "Authorization": f"Bearer {config.line_channel_access_token}",
        "Content-Type": "application/json",
    }

    try:
        resp = requests.post(
            LINE_PUSH_ENDPOINT,
            headers=headers,
            json=payload,
            timeout=20,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"LINE API 連線失敗: {redact_secrets(str(exc))}") from exc

    if resp.status_code >= 400:
        safe_body = redact_secrets(resp.text[:500])
        raise RuntimeError(f"LINE API 推播失敗 (HTTP {resp.status_code}): {safe_body}")

    logger.info("Successfully pushed daily Flex Carousel to LINE (1 message quota used).")
