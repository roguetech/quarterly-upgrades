"""Provider interface and shared context."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..models import ResourceSpec, VersionInfo


class ProviderError(Exception):
    """Recoverable failure looking up a version (network, auth, missing dep).

    The analyzer turns these into ``unknown`` findings rather than crashing.
    """


@dataclass
class ProviderContext:
    """Ambient settings a provider may need (AWS region/profile, GitHub token)."""

    region: str | None = None
    profile: str | None = None
    github_token: str | None = None
    timeout: float = 20.0
    # Fetch upstream release notes to summarise each changelog step. Disabled in
    # tests (and via `--no-notes`) to avoid network calls.
    enrich_notes: bool = True


class Provider(Protocol):
    """Looks up the latest version (and any breaking signals) for a spec."""

    kind: str

    def latest(self, spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo: ...
