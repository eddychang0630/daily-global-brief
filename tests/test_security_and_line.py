"""Security & formatting verification tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.config import load_config
from src.curator import (
    CuratedCategorySection,
    CuratedNewsItem,
    DailyBriefing,
    _LLMCuratedCategorySection,
    _LLMCuratedNewsItem,
    _LLMDailyBriefing,
    load_recent_published_history,
    resolve_llm_briefing,
)
from src.fetcher import RawArticle
from src.line_notifier import build_line_flex_payload
from src.security import escape_html, redact_secrets, sanitize_url, scan_directory_for_secrets
from src.web_generator import generate_static_site


class SecurityAndPipelineTests(unittest.TestCase):
    def test_sanitize_url_blocks_unsafe_schemes(self) -> None:
        self.assertIsNone(sanitize_url("javascript:alert(1)"))
        self.assertIsNone(sanitize_url("data:text/html,<script>alert(1)</script>"))
        self.assertIsNone(sanitize_url("file:///C:/Windows/win.ini"))
        self.assertIsNone(sanitize_url("https://example.com/bad url"))
        self.assertEqual(sanitize_url("https://example.com/news/1"), "https://example.com/news/1")

    def test_escape_html_prevents_xss(self) -> None:
        escaped = escape_html('<script>alert("xss")</script>')
        self.assertNotIn("<script>", escaped)
        self.assertIn("&lt;script&gt;", escaped)

    def test_secret_scanner_detects_leaked_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Synthetic fake key matching Google API key prefix pattern
            fake_key = "AIzaSy" + "A" * 33
            (tmp_path / "index.html").write_text(f"<p>{fake_key}</p>", encoding="utf-8")
            findings = scan_directory_for_secrets(tmp_path)
            self.assertTrue(len(findings) >= 1)

    def test_redact_secrets_masks_patterns(self) -> None:
        fake_key = "AIzaSy" + "B" * 33
        redacted = redact_secrets(f"Request failed with key={fake_key}")
        self.assertNotIn(fake_key, redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_web_and_line_payload_with_xss_attempt(self) -> None:
        cfg = load_config()
        briefing = DailyBriefing(
            date="2026-12-10",
            executive_summary="測試總結 <script>alert(1)</script>",
            top_highlights=["焦點一", "焦點二", "焦點三"],
            sections=[
                CuratedCategorySection(
                    category_id="disasters",
                    items=[
                        CuratedNewsItem(
                            title='測試地震 <img src=x onerror=alert(1)>',
                            summary="地震摘要內容",
                            why_it_matters="對供應鏈影響評估",
                            region_tag="日本",
                            source_name="USGS",
                            url="javascript:alert(1)",
                            importance=5,
                        )
                    ],
                )
            ],
        )

        # Verify LINE Flex payload never includes unsafe URI or empty text
        payload = build_line_flex_payload(cfg, briefing)
        bubbles = payload["messages"][0]["contents"]["contents"]
        self.assertEqual(len(bubbles), len(cfg.categories) + 1)
        payload_str = str(payload)
        self.assertNotIn("javascript:", payload_str)

        # Verify generated HTML escapes tags and drops unsafe href
        with tempfile.TemporaryDirectory() as tmp:
            index_path = generate_static_site(cfg, briefing, docs_dir=Path(tmp))
            html_content = index_path.read_text(encoding="utf-8")
            self.assertNotIn("<script>alert(1)</script>", html_content)
            self.assertNotIn("javascript:alert(1)", html_content)
            self.assertIn("Content-Security-Policy", html_content)

    def test_article_id_resolution_and_dedup(self) -> None:
        cfg = load_config()
        now = datetime.now(tz=timezone.utc)
        id_map = {
            1: RawArticle("ai_models", "OpenAI", "GPT-X", "Summary", "https://openai.com/x", now),
            2: RawArticle("disasters", "USGS", "Quake", "Summary", "https://earthquake.usgs.gov/q", now),
        }
        llm_out = _LLMDailyBriefing(
            date="2026-12-10",
            executive_summary="測試總覽",
            top_highlights=["焦點一"],
            sections=[
                _LLMCuratedCategorySection(
                    category_id="ai_models",
                    items=[
                        _LLMCuratedNewsItem(
                            article_id=1,
                            title="OpenAI 新模型",
                            summary="摘要",
                            why_it_matters="影響",
                            region_tag="美國",
                            source_name="OpenAI",
                            importance=5,
                        ),
                        _LLMCuratedNewsItem(
                            article_id=999,  # non-existent ID must be dropped
                            title="幻覺新聞",
                            summary="摘要",
                            why_it_matters="影響",
                            region_tag="全球",
                            source_name="Fake",
                            importance=3,
                        ),
                    ],
                ),
                _LLMCuratedCategorySection(
                    category_id="tech_ai",
                    items=[
                        _LLMCuratedNewsItem(
                            article_id=1,  # duplicate ID across sections must be skipped
                            title="重複收錄",
                            summary="摘要",
                            why_it_matters="影響",
                            region_tag="美國",
                            source_name="OpenAI",
                            importance=4,
                        ),
                    ],
                ),
            ],
        )
        resolved = resolve_llm_briefing(llm_out, cfg, id_map, "2026-12-10")
        sec_map = {s.category_id: s.items for s in resolved.sections}
        self.assertEqual(len(sec_map["ai_models"]), 1)
        self.assertEqual(sec_map["ai_models"][0].url, "https://openai.com/x")
        self.assertEqual(len(sec_map["tech_ai"]), 0)

    def test_cross_day_history_loader(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True)
            yesterday = {
                "date": "2026-12-09",
                "sections": [
                    {
                        "category_id": "ai_models",
                        "items": [{"title": "昨日新聞", "url": "https://example.com/old"}],
                    }
                ],
            }
            today = {
                "date": "2026-12-10",
                "sections": [
                    {
                        "category_id": "ai_models",
                        "items": [{"title": "今日新聞", "url": "https://example.com/today"}],
                    }
                ],
            }
            (data_dir / "2026-12-09.json").write_text(json.dumps(yesterday), encoding="utf-8")
            (data_dir / "2026-12-10.json").write_text(json.dumps(today), encoding="utf-8")

            urls, titles = load_recent_published_history(Path(tmp), "2026-12-10", lookback_days=2)
            self.assertIn("https://example.com/old", urls)
            self.assertNotIn("https://example.com/today", urls)
            self.assertTrue(any("昨日新聞" in t for t in titles))


if __name__ == "__main__":
    unittest.main()
