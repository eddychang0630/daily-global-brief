"""CLI entrypoint for the Daily Global News Briefing pipeline."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from src.config import DOCS_DIR, load_config
from src.curator import build_mock_briefing, curate_with_gemini
from src.fetcher import fetch_all_news
from src.line_notifier import build_line_flex_payload, send_line_briefing
from src.security import redact_secrets, scan_directory_for_secrets
from src.web_generator import generate_static_site


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="每日國際新聞整理：抓取 RSS/USGS → Gemini 整理 → LINE 推播 & 靜態網頁日報"
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="不呼叫 Gemini API，使用真實抓回的新聞產生預覽版日報（適合免金鑰測試版型）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只跑抓取、整理與產生網頁，不實際推送 LINE（會檢查 Flex Payload 結構）",
    )
    parser.add_argument(
        "--skip-line",
        action="store_true",
        help="跳過 LINE 推播步驟",
    )
    parser.add_argument(
        "--skip-web",
        action="store_true",
        help="跳過產生 docs/ 靜態網頁",
    )
    parser.add_argument(
        "--scan-only",
        action="store_true",
        help="僅執行 docs/ 目錄資安外流掃描（供 CI 檢查用）",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="顯示詳細除錯日誌",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _setup_logging(args.verbose)
    logger = logging.getLogger("main")

    if args.scan_only:
        leaks = scan_directory_for_secrets(DOCS_DIR)
        if leaks:
            logger.error("資安掃描失敗！發現潛在外流：%s", "; ".join(leaks))
            return 2
        logger.info("資安掃描通過：%s 無任何機密資訊外流。", DOCS_DIR)
        return 0

    try:
        config = load_config()
        logger.info("Step 1/4: 開始抓取全球新聞與災害情報...")
        raw_by_category = fetch_all_news(config)
        total_raw = sum(len(v) for v in raw_by_category.values())
        logger.info("共抓回 %d 則去重後的原始新聞。", total_raw)

        if total_raw == 0:
            logger.error("所有新聞來源皆未取得資料，請檢查網路連線或 sources.yaml。")
            return 1

        logger.info("Step 2/4: 進行新聞整理與結構化摘要...")
        if args.mock:
            briefing = build_mock_briefing(config, raw_by_category)
        else:
            briefing = curate_with_gemini(config, raw_by_category)

        total_curated = sum(len(s.items) for s in briefing.sections)
        logger.info("早報完成：%s，共精選 %d 則重點新聞。", briefing.date, total_curated)

        if not args.skip_web:
            logger.info("Step 3/4: 產生安全靜態網頁日報 (docs/)...")
            index_path = generate_static_site(config, briefing)
            logger.info("靜態網頁已生成：%s", Path(index_path).resolve())
        else:
            logger.info("Step 3/4: 已跳過靜態網頁生成 (--skip-web)。")

        if args.dry_run or args.skip_line:
            payload = build_line_flex_payload(config, briefing)
            payload_size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            bubbles_count = len(payload["messages"][0]["contents"]["contents"])
            logger.info(
                "Step 4/4: 已跳過實際 LINE 推播。Flex Carousel 檢查通過：%d 張卡片，總大小 %.1f KB。",
                bubbles_count,
                payload_size / 1024.0,
            )
        else:
            logger.info("Step 4/4: 推送每日早報至 LINE 官方帳號...")
            send_line_briefing(config, briefing)

        logger.info("✅ 全部流程執行完成！")
        return 0

    except Exception as exc:
        logger.error("執行失敗：%s", redact_secrets(str(exc)))
        return 1


if __name__ == "__main__":
    sys.exit(main())
