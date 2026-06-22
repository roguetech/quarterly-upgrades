"""Core data structures shared across the planner."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class Status(str, Enum):
    """Outcome of analysing a single resource/tool."""

    UP_TO_DATE = "up_to_date"
    UPGRADE = "upgrade"
    UNKNOWN = "unknown"  # could not be checked (network, missing deps, bad config)


class RiskBand(str, Enum):
    NONE = "None"
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    CRITICAL = "Critical"


# Ordering used to sort findings from most to least urgent in the report.
RISK_ORDER = {
    RiskBand.CRITICAL: 4,
    RiskBand.HIGH: 3,
    RiskBand.MEDIUM: 2,
    RiskBand.LOW: 1,
    RiskBand.NONE: 0,
}


@dataclass
class ResourceSpec:
    """A single resource or tool to analyse, as declared in the config file."""

    name: str
    kind: str  # eks | rds | elasticache | github
    current_version: str
    # Kind-specific extras: engine, repo, multi_az, cluster_name, region, ...
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def is_aws(self) -> bool:
        return self.kind in {"eks", "rds", "elasticache"}


@dataclass
class BreakingSignal:
    """Evidence that an upgrade may break something."""

    version: str  # the release/version the signal came from
    summary: str  # short human-readable line of evidence
    source_url: Optional[str] = None


@dataclass
class ChangelogEntry:
    """One step on the upgrade path from current to latest."""

    version: str
    title: Optional[str] = None    # release name / headline, if any
    date: Optional[str] = None     # YYYY-MM-DD, if known
    url: Optional[str] = None      # release notes link (AWS for EKS/RDS)
    summary: Optional[str] = None  # one-line summary of what changed
    summary_source: Optional[str] = None  # where the summary text came from


@dataclass
class VersionInfo:
    """Result of looking up the latest version for a spec."""

    latest: str
    available: list[str] = field(default_factory=list)
    is_major_upgrade: Optional[bool] = None  # provider-asserted (e.g. RDS)
    source_url: Optional[str] = None
    notes: list[str] = field(default_factory=list)
    breaking_signals: list[BreakingSignal] = field(default_factory=list)
    changelog: list[ChangelogEntry] = field(default_factory=list)


@dataclass
class Score:
    breaking: float  # 0..10
    downtime: float  # 0..10
    composite: float  # 0..10 weighted blend
    band: RiskBand
    versions_behind: int
    rationale: list[str] = field(default_factory=list)


@dataclass
class Finding:
    """Everything we know about one resource/tool after analysis."""

    spec: ResourceSpec
    status: Status
    current_version: str
    latest_version: Optional[str] = None
    score: Optional[Score] = None
    breaking_signals: list[BreakingSignal] = field(default_factory=list)
    changelog: list[ChangelogEntry] = field(default_factory=list)
    source_url: Optional[str] = None
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    @property
    def band(self) -> RiskBand:
        return self.score.band if self.score else RiskBand.NONE

    def sort_key(self) -> tuple:
        # Most urgent first: by risk band, then composite, then versions behind.
        if self.score:
            return (RISK_ORDER[self.score.band], self.score.composite, self.score.versions_behind)
        # Unknowns sort just below real findings but above up-to-date ones.
        rank = 0.5 if self.status is Status.UNKNOWN else 0.0
        return (rank, 0.0, 0)
