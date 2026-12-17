"""AI news curation engine powered by Google Gemini structured output.

Features:
- Integer article_id mapping (eliminates LLM URL typos/hallucinations and cuts token usage)
- Cross-day deduplication against the past 2 days of docs/data/*.json
- Automatic retry + multi-model fallback across available Gemini Flash models
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from src.config import AppConfig, DOCS_DIR
from src.fetcher import RawArticle
from src.security import redact_secrets, sanitize_url

logger = logging.getLogger(__name__)

DATE_JSON_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# Public, persisted briefing models (used by web_generator and line_notifier)
class CuratedNewsItem(BaseModel):
    title: str = Field(description="繁體中文精煉標題（15-28字，直指重點）")
    summary: str = Field(description="繁體中文事件重點（45-85字，說明發生了什麼事）")
    why_it_matters: str = Field(description="繁體中文影響分析（25-55字，說明對市場、產業、供應鏈或台灣的潛在影響）")
    region_tag: str = Field(description="國家或地區標籤，例如：美國、日本、歐盟、中東、美中、全球、台灣")
    source_name: str = Field(description="主要報導來源名稱，例如：BBC、CNBC、USGS、OpenAI")
    url: str = Field(description="對應原文網址")
    importance: int = Field(ge=1, le=5, description="重要度評分 1-5（5為全球最高級頭條）")


class CuratedCategorySection(BaseModel):
    category_id: str = Field(description="對應分類 ID")
    items: list[CuratedNewsItem] = Field(default_factory=list)


class DailyBriefing(BaseModel):
    date: str = Field(description="日報日期 YYYY-MM-DD")
    executive_summary: str = Field(description="今日全球局勢一句話總結（40-75字繁體中文）")
    top_highlights: list[str] = Field(
        description="今日最關鍵的 3 個頭條速覽，每點 18-32 字繁體中文",
        min_length=1,
        max_length=4,
    )
    sections: list[CuratedCategorySection] = Field(default_factory=list)


# Internal LLM output models: AI returns integer article_id instead of copying long URLs
class _LLMCuratedNewsItem(BaseModel):
    article_id: int = Field(description="候選清單中對應新聞的整數編號 ID（例如 12），不可編造")
    title: str = Field(description="繁體中文精煉標題（15-28字，直指重點）")
    summary: str = Field(description="繁體中文事件重點（45-85字，說明發生了什麼事）")
    why_it_matters: str = Field(description="繁體中文影響分析（25-55字，說明對市場、產業、供應鏈或台灣的潛在影響）")
    region_tag: str = Field(description="國家或地區標籤，例如：美國、日本、歐盟、中東、美中、全球、台灣")
    source_name: str = Field(description="主要報導來源名稱，例如：BBC、CNBC、USGS、OpenAI")
    importance: int = Field(ge=1, le=5, description="重要度評分 1-5（5為全球最高級頭條）")


class _LLMCuratedCategorySection(BaseModel):
    category_id: str = Field(description="對應分類 ID，必須與輸入一致")
    items: list[_LLMCuratedNewsItem] = Field(default_factory=list)


class _LLMDailyBriefing(BaseModel):
    date: str = Field(description="日報日期 YYYY-MM-DD")
    executive_summary: str = Field(description="今日全球局勢一句話總結（40-75字繁體中文）")
    top_highlights: list[str] = Field(
        description="今日最關鍵的 3 個頭條速覽，每點 18-32 字繁體中文",
        min_length=1,
        max_length=4,
    )
    sections: list[_LLMCuratedCategorySection] = Field(default_factory=list)


def load_recent_published_history(
    docs_dir: Path,
    today_str: str,
    lookback_days: int = 2,
) -> tuple[set[str], list[str]]:
    """Load URLs and titles from previous days' JSON archives to prevent repeat stories."""
    data_dir = docs_dir / "data"
    if not data_dir.exists():
        return set(), []

    try:
        today_dt = datetime.strptime(today_str, "%Y-%m-%d").date()
    except ValueError:
        return set(), []

    min_date = today_dt - timedelta(days=lookback_days)
    recent_urls: set[str] = set()
    recent_titles: list[str] = []

    for json_file in sorted(data_dir.glob("*.json"), reverse=True):
        if not DATE_JSON_RE.match(json_file.stem):
            continue
        try:
            file_date = datetime.strptime(json_file.stem, "%Y-%m-%d").date()
        except ValueError:
            continue
        # Only compare against strictly previous days (not today, so re-running today still works)
        if not (min_date <= file_date < today_dt):
            continue

        try:
            payload = json.loads(json_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue

        for sec in payload.get("sections", []):
            for item in sec.get("items", []):
                url = item.get("url")
                title = item.get("title")
                if isinstance(url, str) and url:
                    recent_urls.add(url)
                if isinstance(title, str) and title:
                    recent_titles.append(f"[{json_file.stem}] {title}")

    return recent_urls, recent_titles[:40]


def _build_prompt_and_index(
    config: AppConfig,
    raw_by_category: dict[str, list[RawArticle]],
    date_str: str,
    recent_urls: set[str],
    recent_titles: list[str],
) -> tuple[str, dict[int, RawArticle]]:
    """Build editorial prompt with compact integer IDs and return {article_id: RawArticle} map."""
    regions_text = "\n".join(f"- {r}" for r in config.focus_regions)

    category_specs: list[str] = []
    candidate_blocks: list[str] = []
    id_to_article: dict[int, RawArticle] = {}
    next_id = 1
    skipped_recent = 0

    for cat in config.categories:
        category_specs.append(
            f"- category_id: `{cat.id}` | 名稱: {cat.name} | 精選則數: {cat.target_items} 則 | 範圍: {cat.description}"
        )
        fresh_items: list[RawArticle] = []
        for art in raw_by_category.get(cat.id, []):
            if art.url in recent_urls:
                skipped_recent += 1
                continue
            fresh_items.append(art)
            if len(fresh_items) >= 28:
                break

        lines = [f"### [{cat.id}] {cat.name} (候選 {len(fresh_items)} 則)"]
        if not fresh_items:
            lines.append("(本日無候選資料)")
        else:
            for art in fresh_items:
                art_id = next_id
                next_id += 1
                id_to_article[art_id] = art
                pub_str = art.published_at.strftime("%Y-%m-%d %H:%M UTC")
                desc = f" | 摘要: {art.summary}" if art.summary else ""
                lines.append(f"[ID:{art_id}] [{art.source}] ({pub_str}) {art.title}{desc}")
        candidate_blocks.append("\n".join(lines))

    if skipped_recent:
        logger.info("Cross-day dedup filtered out %d previously published URLs.", skipped_recent)

    history_block = ""
    if recent_titles:
        joined = "\n".join(f"- {t}" for t in recent_titles)
        history_block = f"""
## 前兩日已報導過的主題（重要：除非今日有重大新進展，否則請勿重複選入同一事件）
{joined}
"""

    prompt = f"""你是一位資深的國際新聞總編輯，正在為一位關注全球時事、AI 模型、半導體科技、美股財經與重大災害的台灣讀者編寫 {date_str} 的《每日國際早報》。

## 編輯原則（務必嚴格遵守）
1. **語言**：一律使用自然流暢的**繁體中文（台灣慣用語，例如：人工智慧/AI、半導體、聯準會、晶片、軟體、資料中心）**。
2. **去重與聚合**：若多家媒體報導同一事件，請合併成 1 則最具代表性的新聞，不要跨板塊重複收錄同一則新聞或同一個 `article_id`。
3. **寧缺勿濫**：優先挑選影響力大、具結構性意義的新聞，排除八卦、促銷廣告與瑣碎快訊。
4. **編號真實性（極度重要）**：每則新聞的 `article_id` **必須是下方候選清單中真實存在的整數 ID（例如 `[ID:12]` 填 `12`）**，絕對不可編造不存在的編號！
5. **跨區視角**：特別留意以下重點國家與區域的關鍵動態：
{regions_text}
{history_block}
## 輸出分類規格
請為以下 {len(config.categories)} 個 `category_id` 依序產出精選新聞（若某分類確實沒有重大事件，可少於目標則數，但不可杜撰）：
{chr(10).join(category_specs)}

## 今日原始新聞候選清單
{chr(10).join(candidate_blocks)}
"""
    return prompt, id_to_article


def _extract_json_text(raw_text: str) -> str:
    """Strip markdown code fences if a model wraps JSON output."""
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    return text


def resolve_llm_briefing(
    llm_briefing: _LLMDailyBriefing,
    config: AppConfig,
    id_to_article: dict[int, RawArticle],
    date_str: str,
) -> DailyBriefing:
    """Resolve integer article_ids back to exact, verified URLs and deduplicate across sections."""
    section_map = {sec.category_id: sec for sec in llm_briefing.sections}
    cleaned_sections: list[CuratedCategorySection] = []
    used_ids: set[int] = set()

    for cat in config.categories:
        sec = section_map.get(cat.id)
        cleaned_items: list[CuratedNewsItem] = []
        if sec:
            for item in sec.items:
                if item.article_id in used_ids:
                    logger.warning("Skipping duplicate article_id %d across sections.", item.article_id)
                    continue
                raw_art = id_to_article.get(item.article_id)
                if raw_art is None:
                    logger.warning("Dropping unknown article_id from AI output: %s", item.article_id)
                    continue
                safe_url = sanitize_url(raw_art.url)
                if not safe_url:
                    continue
                used_ids.add(item.article_id)
                cleaned_items.append(
                    CuratedNewsItem(
                        title=item.title,
                        summary=item.summary,
                        why_it_matters=item.why_it_matters,
                        region_tag=item.region_tag,
                        source_name=item.source_name or raw_art.source,
                        url=safe_url,
                        importance=item.importance,
                    )
                )
                if len(cleaned_items) >= cat.target_items:
                    break

        cleaned_sections.append(
            CuratedCategorySection(category_id=cat.id, items=cleaned_items)
        )

    return DailyBriefing(
        date=date_str,
        executive_summary=llm_briefing.executive_summary,
        top_highlights=llm_briefing.top_highlights,
        sections=cleaned_sections,
    )


def curate_with_gemini(
    config: AppConfig,
    raw_by_category: dict[str, list[RawArticle]],
    date_str: str | None = None,
    docs_dir: Path | None = None,
) -> DailyBriefing:
    """Curate and summarize fetched raw news using Google Gemini API."""
    if not config.gemini_api_key:
        raise RuntimeError(
            "缺少 GEMINI_API_KEY 環境變數。請先在 .env 或 GitHub Secrets 中設定。"
        )

    tz = ZoneInfo(config.timezone)
    today_str = date_str or datetime.now(tz=tz).strftime("%Y-%m-%d")

    recent_urls, recent_titles = load_recent_published_history(
        docs_dir or DOCS_DIR,
        today_str=today_str,
        lookback_days=2,
    )
    prompt, id_to_article = _build_prompt_and_index(
        config=config,
        raw_by_category=raw_by_category,
        date_str=today_str,
        recent_urls=recent_urls,
        recent_titles=recent_titles,
    )

    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError("請先安裝 google-genai：pip install -r requirements.txt") from exc

    client = genai.Client(api_key=config.gemini_api_key)

    # Automatic fallback chain so transient 503 spikes or deprecated models never break the morning brief
    fallback_models = [
        config.gemini_model,
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.8-flash",
        "gemini-3.1-flash-lite",
    ]
    candidate_models = list(dict.fromkeys(m for m in fallback_models if m))

    response = None
    last_error = ""
    for model_name in candidate_models:
        for attempt in range(1, 3):
            logger.info(
                "Calling Gemini model '%s' (attempt %d/2) to curate briefing for %s...",
                model_name,
                attempt,
                today_str,
            )
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.2,
                        response_mime_type="application/json",
                        response_schema=_LLMDailyBriefing,
                    ),
                )
                break
            except Exception as exc:
                err_str = redact_secrets(str(exc))
                last_error = f"[{model_name}] {err_str}"
                is_transient = any(
                    code in err_str for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")
                )
                if is_transient and attempt == 1:
                    logger.warning("Model '%s' busy (attempt 1), retrying in 3s...", model_name)
                    time.sleep(3)
                    continue
                logger.warning(
                    "Model '%s' failed, trying next fallback model: %s",
                    model_name,
                    err_str[:180],
                )
                break
        if response is not None:
            break

    if response is None:
        raise RuntimeError(f"所有 Gemini 模型皆呼叫失敗: {last_error}")

    raw_text = getattr(response, "text", None) or ""
    if not raw_text:
        raise RuntimeError("Gemini 回傳空白內容，無法產生早報。")

    try:
        parsed_json = json.loads(_extract_json_text(raw_text))
        llm_briefing = _LLMDailyBriefing.model_validate(parsed_json)
    except Exception as exc:
        raise RuntimeError(f"Gemini JSON 格式解析失敗: {redact_secrets(str(exc))}") from exc

    return resolve_llm_briefing(llm_briefing, config, id_to_article, today_str)


def build_mock_briefing(config: AppConfig, raw_by_category: dict[str, list[RawArticle]]) -> DailyBriefing:
    """Build a deterministic preview briefing from real fetched RSS items (no API key needed)."""
    tz = ZoneInfo(config.timezone)
    today_str = datetime.now(tz=tz).strftime("%Y-%m-%d")

    sections: list[CuratedCategorySection] = []
    highlights: list[str] = []

    for cat in config.categories:
        raw_items = raw_by_category.get(cat.id, [])[: cat.target_items]
        curated: list[CuratedNewsItem] = []
        for art in raw_items:
            curated.append(
                CuratedNewsItem(
                    title=art.title[:60],
                    summary=art.summary[:120] or f"來自 {art.source} 的最新國際焦點報導（測試預覽模式）。",
                    why_it_matters="（測試預覽模式：接上 Gemini API 後，此處會自動生成繁中深度影響分析）",
                    region_tag="國際",
                    source_name=art.source,
                    url=art.url,
                    importance=4,
                )
            )
            if len(highlights) < 3:
                highlights.append(f"{cat.emoji} {art.title[:36]}")
        sections.append(CuratedCategorySection(category_id=cat.id, items=curated))

    if not highlights:
        highlights = ["今日預覽模式已完成抓取與版型渲染驗證"]

    return DailyBriefing(
        date=today_str,
        executive_summary="【本機預覽模式】已成功從全球 RSS 與 USGS 抓取真實即時新聞，填入 GEMINI_API_KEY 後即自動啟用繁體中文 AI 總編輯整理。",
        top_highlights=highlights,
        sections=sections,
    )
