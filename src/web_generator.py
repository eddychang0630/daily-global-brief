"""Hardened static HTML generator for GitHub Pages (zero backend, zero secrets, strict CSP)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.config import AppConfig, CategoryConfig, DOCS_DIR
from src.curator import CuratedNewsItem, DailyBriefing
from src.security import escape_html, sanitize_url, scan_directory_for_secrets

logger = logging.getLogger(__name__)

DATE_FILE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

CSP_META = (
    "default-src 'none'; "
    "style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; "
    "img-src 'self' data:; "
    "base-uri 'none'; "
    "form-action 'none';"
)


def _list_archive_dates(archive_dir: Path) -> list[str]:
    """Return available archive dates sorted newest first."""
    if not archive_dir.exists():
        return []
    dates = [
        p.stem
        for p in archive_dir.glob("*.html")
        if DATE_FILE_RE.match(p.stem)
    ]
    dates.sort(reverse=True)
    return dates


def _render_importance_dots(level: int) -> str:
    clamped = max(1, min(5, int(level)))
    filled = "●" * clamped
    empty = "○" * (5 - clamped)
    return f'<span class="importance" title="重要度 {clamped}/5">{filled}{empty}</span>'


def _render_news_card(cat: CategoryConfig, item: CuratedNewsItem) -> str:
    safe_url = sanitize_url(item.url)
    title_html = escape_html(item.title)
    summary_html = escape_html(item.summary)
    impact_html = escape_html(item.why_it_matters)
    region_html = escape_html(item.region_tag or "國際")
    source_html = escape_html(item.source_name or "外媒")
    cat_id_html = escape_html(cat.id)

    if safe_url:
        link_html = (
            f'<a class="source-link" href="{escape_html(safe_url)}" '
            f'target="_blank" rel="noopener noreferrer">閱讀原文 ↗</a>'
        )
        title_block = (
            f'<h3><a href="{escape_html(safe_url)}" target="_blank" '
            f'rel="noopener noreferrer">{title_html}</a></h3>'
        )
    else:
        link_html = '<span class="source-link muted">無原文連結</span>'
        title_block = f"<h3>{title_html}</h3>"

    return f"""
      <article class="news-card" data-category="{cat_id_html}">
        <div class="card-meta">
          <span class="region-badge">{region_html}</span>
          <span class="source-name">{source_html}</span>
          {_render_importance_dots(item.importance)}
        </div>
        {title_block}
        <p class="summary">{summary_html}</p>
        <div class="impact-box">
          <span class="impact-label">💡 影響與脈絡</span>
          <p>{impact_html}</p>
        </div>
        <div class="card-footer">{link_html}</div>
      </article>"""


def _render_page_html(
    config: AppConfig,
    briefing: DailyBriefing,
    archive_dates: list[str],
    is_archive_page: bool,
    generated_at_str: str,
) -> str:
    """Render a standalone, security-hardened static HTML page."""
    prefix = "../" if is_archive_page else ""
    sec_map = {sec.category_id: sec.items for sec in briefing.sections}

    highlights_html = "".join(
        f'<li><span class="hl-num">0{i}</span><span>{escape_html(hl)}</span></li>'
        for i, hl in enumerate(briefing.top_highlights[:4], 1)
    )

    filter_buttons = ['<button class="filter-btn active" data-filter="all">全部板塊</button>']
    sections_html_parts: list[str] = []

    for cat in config.categories:
        items = sec_map.get(cat.id, [])
        safe_color = escape_html(cat.color)
        filter_buttons.append(
            f'<button class="filter-btn" data-filter="{escape_html(cat.id)}">'
            f"{escape_html(cat.emoji)} {escape_html(cat.short_name)} ({len(items)})</button>"
        )

        if items:
            cards_html = "".join(_render_news_card(cat, it) for it in items)
        else:
            cards_html = '<p class="empty-note">過去 24 小時內本板塊無重大突發異常事件。</p>'

        sections_html_parts.append(
            f"""
    <section class="category-section" data-category="{escape_html(cat.id)}">
      <div class="section-header" style="border-left-color: {safe_color};">
        <h2>{escape_html(cat.emoji)} {escape_html(cat.name)}</h2>
        <p class="section-desc">{escape_html(cat.description)}</p>
      </div>
      <div class="cards-grid">
        {cards_html}
      </div>
    </section>"""
        )

    archive_links = []
    for d in archive_dates[:90]:
        active_cls = " active" if d == briefing.date else ""
        href = f"{prefix}archive/{escape_html(d)}.html"
        archive_links.append(f'<a class="archive-chip{active_cls}" href="{href}">{escape_html(d)}</a>')
    archive_nav_html = "".join(archive_links) if archive_links else '<span class="muted">尚無歷史紀錄</span>'

    home_link = f'{prefix}index.html'
    safe_date = escape_html(briefing.date)

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta http-equiv="Content-Security-Policy" content="{CSP_META}">
  <meta name="referrer" content="no-referrer">
  <title>每日國際早報 · {safe_date}</title>
  <style>
    :root {{
      --bg: #0b1120;
      --surface: #111827;
      --surface-2: #1e293b;
      --border: #263248;
      --text: #f1f5f9;
      --text-muted: #94a3b8;
      --accent: #38bdf8;
      --impact-bg: rgba(56, 189, 248, 0.08);
      --shadow: 0 8px 24px rgba(0, 0, 0, 0.28);
    }}
    :root.light {{
      --bg: #f8fafc;
      --surface: #ffffff;
      --surface-2: #f1f5f9;
      --border: #e2e8f0;
      --text: #0f172a;
      --text-muted: #475569;
      --accent: #0284c7;
      --impact-bg: #f0f9ff;
      --shadow: 0 6px 20px rgba(15, 23, 42, 0.06);
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans TC", "Microsoft JhengHei", sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.65;
      min-height: 100vh;
    }}
    .container {{ max-width: 1080px; margin: 0 auto; padding: 24px 18px 64px; }}
    header.masthead {{
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
      gap: 12px; padding-bottom: 18px; border-bottom: 1px solid var(--border); margin-bottom: 24px;
    }}
    .brand {{ text-decoration: none; color: inherit; }}
    .brand-eyebrow {{ font-size: 11px; letter-spacing: 0.14em; color: var(--accent); font-weight: 700; text-transform: uppercase; }}
    .brand h1 {{ font-size: 1.75rem; font-weight: 800; margin-top: 2px; }}
    .header-actions {{ display: flex; align-items: center; gap: 10px; }}
    .date-pill {{
      background: var(--surface-2); border: 1px solid var(--border); color: var(--text);
      padding: 6px 14px; border-radius: 999px; font-size: 0.9rem; font-weight: 600;
    }}
    .theme-btn {{
      background: var(--surface); border: 1px solid var(--border); color: var(--text);
      padding: 6px 12px; border-radius: 999px; cursor: pointer; font-size: 0.85rem;
    }}
    .hero {{
      background: var(--surface); border: 1px solid var(--border); border-radius: 16px;
      padding: 22px 24px; margin-bottom: 24px; box-shadow: var(--shadow);
    }}
    .hero-label {{ font-size: 0.78rem; color: var(--accent); font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; }}
    .hero-summary {{ font-size: 1.15rem; font-weight: 700; margin: 8px 0 16px; }}
    .highlights {{ list-style: none; display: grid; gap: 10px; }}
    .highlights li {{
      display: flex; gap: 10px; align-items: baseline; background: var(--surface-2);
      padding: 10px 14px; border-radius: 10px; font-size: 0.95rem;
    }}
    .hl-num {{ color: var(--accent); font-weight: 800; font-size: 0.82rem; flex-shrink: 0; }}
    .filter-bar {{
      display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 26px;
    }}
    .filter-btn {{
      background: var(--surface); color: var(--text-muted); border: 1px solid var(--border);
      padding: 7px 14px; border-radius: 999px; cursor: pointer; font-size: 0.86rem; font-weight: 600;
      transition: all 0.15s ease;
    }}
    .filter-btn.active, .filter-btn:hover {{
      background: var(--accent); color: #ffffff; border-color: var(--accent);
    }}
    .category-section {{ margin-bottom: 34px; }}
    .category-section.hidden {{ display: none; }}
    .section-header {{
      border-left: 4px solid var(--accent); padding-left: 14px; margin-bottom: 16px;
    }}
    .section-header h2 {{ font-size: 1.25rem; font-weight: 800; }}
    .section-desc {{ font-size: 0.85rem; color: var(--text-muted); margin-top: 2px; }}
    .cards-grid {{
      display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 16px;
    }}
    .news-card {{
      background: var(--surface); border: 1px solid var(--border); border-radius: 14px;
      padding: 18px; display: flex; flex-direction: column; gap: 10px; box-shadow: var(--shadow);
    }}
    .card-meta {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 0.78rem; }}
    .region-badge {{
      background: var(--surface-2); color: var(--accent); padding: 2px 9px;
      border-radius: 999px; font-weight: 700;
    }}
    .source-name {{ color: var(--text-muted); font-weight: 600; }}
    .importance {{ margin-left: auto; color: #f59e0b; font-size: 0.72rem; letter-spacing: 1px; }}
    .news-card h3 {{ font-size: 1.04rem; line-height: 1.45; }}
    .news-card h3 a {{ color: var(--text); text-decoration: none; }}
    .news-card h3 a:hover {{ color: var(--accent); text-decoration: underline; }}
    .summary {{ font-size: 0.92rem; color: var(--text-muted); }}
    .impact-box {{
      background: var(--impact-bg); border-radius: 10px; padding: 10px 12px; font-size: 0.85rem;
    }}
    .impact-label {{ display: block; font-weight: 700; color: var(--accent); margin-bottom: 3px; font-size: 0.78rem; }}
    .card-footer {{ margin-top: auto; padding-top: 6px; }}
    .source-link {{ color: var(--accent); font-size: 0.85rem; font-weight: 700; text-decoration: none; }}
    .source-link:hover {{ text-decoration: underline; }}
    .empty-note, .muted {{ color: var(--text-muted); font-size: 0.9rem; }}
    .archive-panel {{
      margin-top: 42px; padding-top: 22px; border-top: 1px solid var(--border);
    }}
    .archive-panel h2 {{ font-size: 1.05rem; margin-bottom: 12px; }}
    .archive-list {{ display: flex; flex-wrap: wrap; gap: 8px; }}
    .archive-chip {{
      text-decoration: none; color: var(--text-muted); background: var(--surface);
      border: 1px solid var(--border); padding: 5px 12px; border-radius: 8px; font-size: 0.84rem;
    }}
    .archive-chip.active, .archive-chip:hover {{
      border-color: var(--accent); color: var(--accent); font-weight: 700;
    }}
    footer.site-footer {{
      margin-top: 36px; text-align: center; font-size: 0.8rem; color: var(--text-muted);
    }}
  </style>
</head>
<body>
  <div class="container">
    <header class="masthead">
      <a class="brand" href="{home_link}">
        <div class="brand-eyebrow">Daily Global Brief</div>
        <h1>🌐 每日國際早報</h1>
      </a>
      <div class="header-actions">
        <span class="date-pill">📅 {safe_date}</span>
        <button class="theme-btn" id="themeToggle" type="button">☀️ 切換模式</button>
      </div>
    </header>

    <section class="hero">
      <div class="hero-label">Executive Summary · 今日全球總覽</div>
      <p class="hero-summary">{escape_html(briefing.executive_summary)}</p>
      <ul class="highlights">{highlights_html}</ul>
    </section>

    <nav class="filter-bar" aria-label="板塊篩選">
      {"".join(filter_buttons)}
    </nav>

    <main>
      {"".join(sections_html_parts)}
    </main>

    <section class="archive-panel">
      <h2>📚 歷史日報存檔</h2>
      <div class="archive-list">{archive_nav_html}</div>
    </section>

    <footer class="site-footer">
      自動生成時間：{escape_html(generated_at_str)} · 純靜態網頁（無追蹤器、無後端金鑰）
    </footer>
  </div>

  <script>
    (function () {{
      const root = document.documentElement;
      const toggle = document.getElementById("themeToggle");
      if (localStorage.getItem("brief_theme") === "light") {{
        root.classList.add("light");
      }}
      toggle.addEventListener("click", function () {{
        root.classList.toggle("light");
        localStorage.setItem("brief_theme", root.classList.contains("light") ? "light" : "dark");
      }});

      const buttons = document.querySelectorAll(".filter-btn");
      const sections = document.querySelectorAll(".category-section");
      buttons.forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          const target = btn.getAttribute("data-filter");
          buttons.forEach(function (b) {{ b.classList.remove("active"); }});
          btn.classList.add("active");
          sections.forEach(function (sec) {{
            const match = target === "all" || sec.getAttribute("data-category") === target;
            sec.classList.toggle("hidden", !match);
          }});
        }});
      }});
    }})();
  </script>
</body>
</html>
"""


def generate_static_site(
    config: AppConfig,
    briefing: DailyBriefing,
    docs_dir: Path | None = None,
) -> Path:
    """Write static HTML & JSON archive into docs/ and verify zero secret leakage."""
    out_dir = docs_dir or DOCS_DIR
    archive_dir = out_dir / "archive"
    data_dir = out_dir / "data"
    archive_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    # Ensure GitHub Pages serves static files directly without Jekyll processing
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    # Save structured public news JSON (strictly public briefing model only)
    json_path = data_dir / f"{briefing.date}.json"
    json_path.write_text(
        json.dumps(briefing.model_dump(mode="json"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    tz = ZoneInfo(config.timezone)
    generated_at_str = datetime.now(tz=tz).strftime("%Y-%m-%d %H:%M %Z")

    # Collect archive dates including today
    archive_dates = sorted(set(_list_archive_dates(archive_dir) + [briefing.date]), reverse=True)

    archive_html = _render_page_html(
        config=config,
        briefing=briefing,
        archive_dates=archive_dates,
        is_archive_page=True,
        generated_at_str=generated_at_str,
    )
    archive_path = archive_dir / f"{briefing.date}.html"
    archive_path.write_text(archive_html, encoding="utf-8")

    index_html = _render_page_html(
        config=config,
        briefing=briefing,
        archive_dates=archive_dates,
        is_archive_page=False,
        generated_at_str=generated_at_str,
    )
    index_path = out_dir / "index.html"
    index_path.write_text(index_html, encoding="utf-8")

    # Built-in security assertion: refuse to leave leaked secrets in docs/
    leaks = scan_directory_for_secrets(out_dir)
    if leaks:
        raise RuntimeError(
            "資安檢查攔截！偵測到靜態輸出目錄可能包含機密資訊：" + "; ".join(leaks)
        )

    logger.info("Static site updated cleanly: %s and %s", index_path, archive_path)
    return index_path
