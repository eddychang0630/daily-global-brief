"""Security utilities: URL validation, HTML sanitization, secret redaction, and leak scanning."""

from __future__ import annotations

import html
import os
import re
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

ALLOWED_URL_SCHEMES = {"http", "https"}

# Common secret patterns that must NEVER appear in generated static files or logs
SECRET_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z\-_]{30,}"), "Google/Gemini API Key pattern"),
    (re.compile(r"AQ\.[0-9A-Za-z\-_]{30,}"), "Google Gemini API Key (AQ) pattern"),
    (re.compile(r"Bearer\s+[A-Za-z0-9+/=._\-]{20,}"), "Bearer Token pattern"),
    (re.compile(r"ghp_[0-9A-Za-z]{30,}"), "GitHub PAT pattern"),
    (re.compile(r"github_pat_[0-9A-Za-z_]{30,}"), "GitHub Fine-Grained PAT pattern"),
    (re.compile(r"LINE_CHANNEL_ACCESS_TOKEN\s*=\s*\S+"), "LINE Token assignment"),
    (re.compile(r"GEMINI_API_KEY\s*=\s*\S+"), "Gemini Key assignment"),
    (re.compile(r"LINE_USER_ID\s*=\s*U[0-9a-fA-F]{32}"), "LINE User ID assignment"),
]

HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")


def sanitize_url(url: str | None, max_len: int = 1000) -> str | None:
    """Validate and return a safe http/https URL, or None if invalid/unsafe."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or len(cleaned) > max_len:
        return None
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return None
    if parsed.scheme.lower() not in ALLOWED_URL_SCHEMES:
        return None
    if not parsed.netloc:
        return None
    # Reject whitespace or control characters in URLs
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        return None
    return cleaned


def strip_html(text: str | None, max_len: int = 400) -> str:
    """Remove HTML tags, decode entities, normalize whitespace, and truncate cleanly."""
    if not text:
        return ""
    unescaped = html.unescape(str(text))
    no_tags = HTML_TAG_RE.sub(" ", unescaped)
    normalized = WHITESPACE_RE.sub(" ", no_tags).strip()
    if len(normalized) > max_len:
        return normalized[: max_len - 1].rstrip() + "…"
    return normalized


def escape_html(text: str | None) -> str:
    """Escape text for safe insertion into HTML body and attributes."""
    if not text:
        return ""
    return html.escape(str(text), quote=True)


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Redact known secret values and common token patterns before logging."""
    if not text:
        return ""
    result = str(text)
    env_secret_names = (
        "GEMINI_API_KEY",
        "LINE_CHANNEL_ACCESS_TOKEN",
        "LINE_USER_ID",
    )
    secrets_to_mask = list(extra_secrets)
    for name in env_secret_names:
        val = os.getenv(name, "").strip()
        if val and len(val) >= 8:
            secrets_to_mask.append(val)

    for secret in secrets_to_mask:
        if secret and secret in result:
            result = result.replace(secret, "[REDACTED]")

    for pattern, _ in SECRET_PATTERNS:
        result = pattern.sub("[REDACTED]", result)

    return result


def scan_directory_for_secrets(directory: Path) -> list[str]:
    """Scan generated static files to ensure zero secrets or tokens leaked."""
    findings: list[str] = []
    if not directory.exists():
        return findings

    exact_secrets: list[tuple[str, str]] = []
    for env_name in ("GEMINI_API_KEY", "LINE_CHANNEL_ACCESS_TOKEN", "LINE_USER_ID"):
        val = os.getenv(env_name, "").strip()
        if val and len(val) >= 8:
            exact_secrets.append((env_name, val))

    for file_path in directory.rglob("*"):
        if not file_path.is_file():
            continue
        if file_path.suffix.lower() not in {".html", ".json", ".js", ".css", ".md", ".txt", ".xml"}:
            continue
        try:
            content = file_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        rel = file_path.relative_to(directory)
        for env_name, val in exact_secrets:
            if val in content:
                findings.append(f"{rel}: contains value of {env_name}")

        for pattern, label in SECRET_PATTERNS:
            if pattern.search(content):
                findings.append(f"{rel}: matched {label}")

    return findings
