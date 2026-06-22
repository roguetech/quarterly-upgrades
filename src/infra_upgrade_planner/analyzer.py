"""Orchestrate discovery + scoring for every spec in a config."""

from __future__ import annotations

import os
from dataclasses import dataclass

from .config import Config
from .models import Finding, ResourceSpec, Status
from .providers import ProviderContext, ProviderError, get_provider
from .scoring import score_upgrade
from .versions import count_newer, delta


@dataclass
class AnalyzeOptions:
    region: str | None = None
    profile: str | None = None
    github_token: str | None = None
    timeout: float = 20.0
    enrich_notes: bool = True


def analyze(config: Config, opts: AnalyzeOptions | None = None) -> list[Finding]:
    """Analyse every spec and return findings sorted most-urgent-first."""

    opts = opts or AnalyzeOptions()
    ctx = ProviderContext(
        region=opts.region or config.aws.region,
        profile=opts.profile or config.aws.profile,
        github_token=opts.github_token or os.environ.get("GITHUB_TOKEN"),
        timeout=opts.timeout,
        enrich_notes=opts.enrich_notes,
    )

    findings = [analyze_spec(spec, ctx) for spec in config.specs]
    findings.sort(key=lambda f: f.sort_key(), reverse=True)
    return findings


def analyze_spec(spec: ResourceSpec, ctx: ProviderContext) -> Finding:
    """Analyse a single spec, never raising — failures become UNKNOWN findings."""

    try:
        provider = get_provider(spec.kind)
        info = provider.latest(spec, ctx)
    except ProviderError as exc:
        return Finding(
            spec=spec,
            status=Status.UNKNOWN,
            current_version=spec.current_version,
            error=str(exc),
        )
    except Exception as exc:  # defensive: a provider bug shouldn't kill the run
        return Finding(
            spec=spec,
            status=Status.UNKNOWN,
            current_version=spec.current_version,
            error=f"Unexpected error: {exc}",
        )

    d = delta(spec.current_version, info.latest)
    if not d.is_upgrade:
        return Finding(
            spec=spec,
            status=Status.UP_TO_DATE,
            current_version=spec.current_version,
            latest_version=info.latest,
            source_url=info.source_url,
            notes=info.notes,
        )

    versions_behind = count_newer(spec.current_version, info.available) or (
        d.major + d.minor if d.comparable else 1
    )
    score = score_upgrade(
        spec.kind,
        spec.name,
        d,
        versions_behind,
        provider_is_major=info.is_major_upgrade,
        signals=info.breaking_signals,
        options=spec.options,
    )
    return Finding(
        spec=spec,
        status=Status.UPGRADE,
        current_version=spec.current_version,
        latest_version=info.latest,
        score=score,
        breaking_signals=info.breaking_signals,
        changelog=info.changelog,
        source_url=info.source_url,
        notes=info.notes,
    )
