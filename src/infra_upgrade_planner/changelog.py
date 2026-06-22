"""Mine release notes / changelogs for breaking-change signals."""

from __future__ import annotations

import re

from .models import BreakingSignal

# Phrases that, when present in a release note line, suggest action is required.
_KEYWORDS = (
    "breaking change",
    "breaking changes",
    "breaking",
    "backwards incompatible",
    "backward incompatible",
    "incompatible",
    "no longer",
    "removed",
    "removal",
    "dropped support",
    "drop support",
    "deprecated",
    "deprecation",
    "action required",
    "migration required",
    "must migrate",
    "you must",
    "upgrade notes",
)

_KEYWORD_RE = re.compile("|".join(re.escape(k) for k in _KEYWORDS), re.IGNORECASE)
_MAX_PER_RELEASE = 5
_MAX_LINE_LEN = 220


_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:[^)]+)\)")
_BARE_URL_RE = re.compile(r"https?://\S+")


def _clean(line: str) -> str:
    # Strip markdown bullets / heading markers / emphasis for a tidy summary.
    s = line.strip().lstrip("#>-*•").strip()
    s = _MD_LINK_RE.sub(r"\1", s)  # [text](url) -> text
    s = _BARE_URL_RE.sub("", s)     # drop any remaining bare URLs
    s = re.sub(r"\*\*|__|`", "", s)
    s = re.sub(r"\(\s*\)", "", s)   # tidy up parens emptied by URL removal
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > _MAX_LINE_LEN:
        s = s[: _MAX_LINE_LEN - 1].rstrip() + "…"
    return s


def extract_signals(version: str, body: str, *, source_url: str | None = None) -> list[BreakingSignal]:
    """Return breaking-change signals found in a single release ``body``."""

    if not body:
        return []
    signals: list[BreakingSignal] = []
    seen: set[str] = set()
    for raw_line in body.splitlines():
        if not _KEYWORD_RE.search(raw_line):
            continue
        summary = _clean(raw_line)
        if not summary or summary.lower() in seen:
            continue
        seen.add(summary.lower())
        signals.append(BreakingSignal(version=version, summary=summary, source_url=source_url))
        if len(signals) >= _MAX_PER_RELEASE:
            break
    return signals


def collect_signals(releases: list[dict]) -> list[BreakingSignal]:
    """Scan many releases.

    Each release dict is expected to have ``version``, ``body`` and optional
    ``url`` keys. Returns a flattened list of signals, newest releases first.
    """

    out: list[BreakingSignal] = []
    for rel in releases:
        out.extend(
            extract_signals(
                rel.get("version", "?"),
                rel.get("body", "") or "",
                source_url=rel.get("url"),
            )
        )
    return out
