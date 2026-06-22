"""Turn findings into a template context and render HTML / JSON."""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .. import guidance
from ..models import Finding, RiskBand, Status
from ..versions import delta, normalize

_TEMPLATE_DIR = Path(__file__).parent / "templates"

# Cap how many changelog steps we render so a component that is dozens of
# patch releases behind doesn't flood the report. We keep the steps closest
# to `latest` and note how many earlier ones were omitted.
_CHANGELOG_CAP = 50


def build_context(findings: list[Finding], *, title: str = "Infrastructure Upgrade Report") -> dict[str, Any]:
    """Assemble the dict consumed by the HTML template and JSON output."""

    band_counts = {b.value: 0 for b in RiskBand}
    upgrades = unknowns = up_to_date = 0
    for f in findings:
        if f.status is Status.UPGRADE:
            upgrades += 1
            band_counts[f.band.value] += 1
        elif f.status is Status.UNKNOWN:
            unknowns += 1
        else:
            up_to_date += 1

    return {
        "title": title,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "summary": {
            "total": len(findings),
            "upgrades": upgrades,
            "up_to_date": up_to_date,
            "unknown": unknowns,
            "bands": band_counts,
        },
        "findings": [_finding_view(f) for f in findings],
    }


def _finding_view(f: Finding) -> dict[str, Any]:
    is_upgrade = f.status is Status.UPGRADE
    is_major = bool(
        is_upgrade and f.latest_version and delta(f.current_version, f.latest_version).major > 0
    )
    pre_upgrade = guidance.pre_upgrade_steps(f.spec, is_major=is_major) if is_upgrade else []
    rollback = guidance.rollback_steps(f.spec, is_major=is_major) if is_upgrade else []
    return {
        "name": f.spec.name,
        "kind": f.spec.kind,
        "status": f.status.value,
        "current": normalize(f.current_version),
        "latest": normalize(f.latest_version) if f.latest_version else None,
        "band": f.band.value,
        "breaking": f.score.breaking if f.score else None,
        "downtime": f.score.downtime if f.score else None,
        "composite": f.score.composite if f.score else None,
        "versions_behind": f.score.versions_behind if f.score else None,
        "rationale": f.score.rationale if f.score else [],
        "signals": [
            {"version": s.version, "summary": s.summary, "url": s.source_url}
            for s in f.breaking_signals
        ],
        "changelog": _changelog_view(f.changelog),
        "changelog_total": len(f.changelog),
        "changelog_omitted": max(0, len(f.changelog) - _CHANGELOG_CAP),
        "pre_upgrade": pre_upgrade,
        "rollback": rollback,
        "notes": f.notes,
        "source_url": f.source_url,
        "error": f.error,
    }


def _changelog_view(entries: list) -> list[dict]:
    # Ascending (current -> latest); when over the cap, keep those closest to latest.
    shown = entries[-_CHANGELOG_CAP:] if len(entries) > _CHANGELOG_CAP else entries
    return [
        {
            "version": e.version,
            "title": e.title,
            "date": e.date,
            "url": e.url,
            "summary": e.summary,
            "summary_source": e.summary_source,
        }
        for e in shown
    ]


def _env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    return env


def render_html(findings: list[Finding], *, title: str = "Infrastructure Upgrade Report") -> str:
    ctx = build_context(findings, title=title)
    css = (_TEMPLATE_DIR / "styles.css").read_text()
    template = _env().get_template("report.html.j2")
    return template.render(css=css, **ctx)


def render_json(findings: list[Finding], *, title: str = "Infrastructure Upgrade Report") -> str:
    return json.dumps(build_context(findings, title=title), indent=2)


def findings_as_dicts(findings: list[Finding]) -> list[dict]:
    """Plain-dict view of findings (handy for tests/debugging)."""

    return [_finding_view(f) for f in findings]


__all__ = ["build_context", "render_html", "render_json", "findings_as_dicts"]
