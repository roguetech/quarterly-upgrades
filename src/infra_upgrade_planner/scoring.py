"""Breaking-change and downtime scoring heuristics.

The scoring *logic* lives in code (not a shipped dataset), consistent with the
"fully live" discovery model: we compute risk from the version delta, any
provider-asserted major-upgrade flag, and breaking-change signals mined from
changelogs at run time.
"""

from __future__ import annotations

from .models import BreakingSignal, RiskBand, Score
from .versions import Delta

# Baseline downtime exposure per resource/tool, on a 0..10 scale, *given an
# upgrade is performed*. Keyed first by tool name, then by kind.
_DOWNTIME_PROFILE: dict[str, float] = {
    # AWS kinds
    "eks": 3.0,          # control plane is low-impact; node group rolls are the cost
    "rds": 5.0,          # engine upgrade reboots the instance
    "elasticache": 4.0,  # failover blip on replicated clusters
    # well-known tools (override the generic "github" default)
    "argocd": 1.0,       # control-plane only; managed apps keep running
    "fluentbit": 2.0,    # DaemonSet roll; brief gap in log shipping
    "karpenter": 5.0,    # drives node churn -> workload disruption
    "github": 3.0,       # generic tool default
}

_MAX_KEYWORD_CONTRIB = 4.0


def _clamp(x: float, lo: float = 0.0, hi: float = 10.0) -> float:
    return round(max(lo, min(hi, x)), 1)


def breaking_score(
    kind: str,
    delta: Delta,
    *,
    provider_is_major: bool | None = None,
    signals: list[BreakingSignal] | None = None,
) -> tuple[float, list[str]]:
    """Score breaking-change risk on 0..10 with a list of rationale strings."""

    rationale: list[str] = []
    score = 0.0

    if not delta.is_upgrade:
        return 0.0, ["Already on the latest version."]

    if not delta.comparable:
        # We know there's a change but can't reason about its size; be cautious.
        rationale.append("Versions are not semver-comparable; assigned a moderate baseline.")
        score = 4.0

    if delta.major > 0:
        contrib = delta.major * 4.0
        score += contrib
        rationale.append(
            f"Crosses {delta.major} major version(s) (+{contrib:.0f}); APIs/behaviour may change."
        )

    if provider_is_major:
        score = max(score, 6.0)
        rationale.append("Provider flags this as a major-version upgrade (floor 6.0).")

    if kind == "eks" and delta.minor > 0:
        # Kubernetes minor bumps are sequential and routinely remove deprecated APIs.
        contrib = delta.minor * 2.5
        score += contrib
        rationale.append(
            f"{delta.minor} Kubernetes minor version(s) behind (+{contrib:.1f}); "
            "expect deprecated API removals."
        )

    n = len(signals or [])
    if n:
        contrib = min(n, 5) * 1.0
        score += min(contrib, _MAX_KEYWORD_CONTRIB)
        rationale.append(
            f"{n} breaking-change signal(s) found in release notes "
            f"(+{min(min(contrib, _MAX_KEYWORD_CONTRIB), _MAX_KEYWORD_CONTRIB):.0f})."
        )

    return _clamp(score), rationale


def downtime_score(
    kind: str,
    name: str,
    delta: Delta,
    *,
    provider_is_major: bool | None = None,
    options: dict | None = None,
) -> tuple[float, list[str]]:
    """Score expected downtime on 0..10 with rationale."""

    if not delta.is_upgrade:
        return 0.0, ["No upgrade required."]

    options = options or {}
    rationale: list[str] = []
    base = _DOWNTIME_PROFILE.get(name.lower(), _DOWNTIME_PROFILE.get(kind, 3.0))
    rationale.append(f"Baseline downtime profile for {name or kind}: {base:.0f}.")
    score = base

    if kind == "rds":
        if provider_is_major or delta.major > 0:
            score += 2.0
            rationale.append("Major engine upgrade requires a longer maintenance window (+2).")
        if options.get("multi_az"):
            score -= 2.0
            rationale.append("Multi-AZ deployment reduces failover downtime (-2).")
        else:
            score += 1.0
            rationale.append("Single-AZ: the instance is unavailable during the upgrade (+1).")

    if kind == "eks" and delta.minor > 1:
        # Multiple sequential minor jumps mean repeated node-group rolls.
        score += 1.0
        rationale.append("Multiple sequential Kubernetes upgrades multiply node-roll windows (+1).")

    return _clamp(score), rationale


def risk_band(breaking: float, downtime: float, is_upgrade: bool) -> tuple[RiskBand, float]:
    """Blend the two sub-scores into an overall band + composite (0..10)."""

    if not is_upgrade:
        return RiskBand.NONE, 0.0
    composite = round(0.6 * breaking + 0.4 * downtime, 1)
    if composite >= 7.0:
        band = RiskBand.CRITICAL
    elif composite >= 5.0:
        band = RiskBand.HIGH
    elif composite >= 2.5:
        band = RiskBand.MEDIUM
    else:
        band = RiskBand.LOW
    return band, composite


def score_upgrade(
    kind: str,
    name: str,
    delta: Delta,
    versions_behind: int,
    *,
    provider_is_major: bool | None = None,
    signals: list[BreakingSignal] | None = None,
    options: dict | None = None,
) -> Score:
    """Convenience wrapper producing a fully populated :class:`Score`."""

    b, b_rat = breaking_score(kind, delta, provider_is_major=provider_is_major, signals=signals)
    d, d_rat = downtime_score(kind, name, delta, provider_is_major=provider_is_major, options=options)
    band, composite = risk_band(b, d, delta.is_upgrade)
    return Score(
        breaking=b,
        downtime=d,
        composite=composite,
        band=band,
        versions_behind=versions_behind,
        rationale=b_rat + d_rat,
    )
