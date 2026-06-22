"""Fetch latest AWS versions over HTTP, with no dependency on boto3.

Used as an automatic fallback by the AWS providers when boto3 is unavailable
(not installed, or no credentials). Two sources are used:

* **EKS** — the official AWS documentation page, rendered with headless Chrome
  (its Kubernetes version table is populated by JavaScript).
* **RDS / ElastiCache** — the `endoflife.date` JSON API, which tracks the
  versions AWS offers for each engine and is stable + machine-readable.
"""

from __future__ import annotations

import re

import requests

from ..browser import BrowserError, dump_dom
from ..models import ChangelogEntry, ResourceSpec, VersionInfo
from ..versions import between, parse, pick_latest
from .base import ProviderContext, ProviderError

_K8S_CHANGELOG = (
    "https://github.com/kubernetes/kubernetes/blob/master/CHANGELOG/CHANGELOG-{ver}.md"
)

EKS_DOCS_URL = (
    "https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html"
)
_ENDOFLIFE_API = "https://endoflife.date/api"

# Kubernetes 1.NN version cells in the rendered EKS docs DOM. We require the
# token to be an element's text content (`>1.33<`) so we don't pick up numbers
# embedded in inline SVG paths or CSS values.
_K8S_RE = re.compile(r">\s*1\.(\d{2})(?:\.\d+)?\s*<")

# Engine -> endoflife.date product. ElastiCache Redis has an AWS-specific
# product; other engines fall back to the upstream project's versions.
_RDS_PRODUCTS = {
    "postgres": "amazon-rds-postgresql",
    "postgresql": "amazon-rds-postgresql",
    "mysql": "amazon-rds-mysql",
    "mariadb": "amazon-rds-mariadb",
}
_ELASTICACHE_PRODUCTS = {
    "redis": "amazon-elasticache-redis",
    "valkey": "valkey",
    "memcached": "memcached",
}


def eks_changelog(current: str, latest: str, versions: list[str]) -> list[ChangelogEntry]:
    """Upgrade path of Kubernetes minor versions, each linked to its changelog.

    Kubernetes minor upgrades are strictly sequential and cannot be skipped, so
    we emit the contiguous run ``1.(cur+1) .. 1.latest`` — including minors that
    are already end-of-life on EKS and thus absent from the docs version table.
    """

    cur, lat = parse(current), parse(latest)
    if cur and lat and len(cur.release) >= 2 and len(lat.release) >= 2 and (
        cur.release[0] == lat.release[0] == 1
    ):
        steps = [f"1.{m}" for m in range(cur.release[1] + 1, lat.release[1] + 1)]
    else:
        steps = between(current, latest, versions)
    return [
        ChangelogEntry(version=v, title=f"Kubernetes {v}", url=_K8S_CHANGELOG.format(ver=v))
        for v in steps
    ]


def simple_changelog(
    current: str, latest: str, versions: list[str], *, url: str | None = None
) -> list[ChangelogEntry]:
    """Bare version-by-version upgrade path (used when no per-version notes exist)."""

    return [ChangelogEntry(version=v, url=url) for v in between(current, latest, versions)]


def eks_latest(spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
    """Latest supported Kubernetes version from the AWS EKS docs page."""

    try:
        dom = dump_dom(EKS_DOCS_URL, timeout=max(ctx.timeout * 3, 60))
    except BrowserError as exc:
        raise ProviderError(f"EKS docs fallback failed: {exc}") from exc

    minors = {int(m) for m in _K8S_RE.findall(dom) if 18 <= int(m) <= 99}
    if not minors:
        raise ProviderError("EKS docs fallback: no Kubernetes versions found on the page.")

    versions = sorted(f"1.{m}" for m in minors)
    latest = pick_latest(versions) or max(versions)

    # Each sequential minor between current and latest is an upgrade step.
    changelog = eks_changelog(spec.current_version, latest, versions)
    return VersionInfo(
        latest=latest,
        available=versions,
        source_url=EKS_DOCS_URL,
        changelog=changelog,
        notes=["Latest version sourced from AWS documentation (no boto3)."],
    )


def rds_latest(spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
    engine = str(spec.options.get("engine", "")).lower()
    product = _RDS_PRODUCTS.get(engine) or f"amazon-rds-{engine}"
    return _endoflife_latest(product, spec.current_version, ctx, label=f"RDS {engine}")


def elasticache_latest(spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
    engine = str(spec.options.get("engine", "redis")).lower()
    product = _ELASTICACHE_PRODUCTS.get(engine, engine)
    return _endoflife_latest(product, spec.current_version, ctx, label=f"ElastiCache {engine}")


def _endoflife_latest(
    product: str, current: str, ctx: ProviderContext, *, label: str
) -> VersionInfo:
    url = f"{_ENDOFLIFE_API}/{product}.json"
    try:
        resp = requests.get(url, timeout=ctx.timeout)
    except requests.RequestException as exc:
        raise ProviderError(f"{label}: endoflife.date request failed: {exc}") from exc

    if resp.status_code == 404:
        raise ProviderError(
            f"{label}: no endoflife.date dataset for `{product}`; cannot determine latest."
        )
    if resp.status_code != 200:
        raise ProviderError(f"{label}: endoflife.date returned {resp.status_code}.")

    cycles = resp.json()
    if not isinstance(cycles, list) or not cycles:
        raise ProviderError(f"{label}: unexpected endoflife.date response.")

    # Each cycle's `latest` is its newest patch; `cycle` is the family. Keep the
    # version -> release-date mapping so the changelog can show dates.
    candidates: list[str] = []
    dates: dict[str, str] = {}
    for c in cycles:
        version = None
        for key in ("latest", "cycle"):
            v = c.get(key)
            if v and parse(str(v)) is not None:
                version = str(v)
                break
        if version is None:
            continue
        candidates.append(version)
        date = c.get("latestReleaseDate") or c.get("releaseDate")
        if date:
            dates[version] = str(date)[:10]

    latest = pick_latest(candidates)
    if not latest:
        raise ProviderError(f"{label}: no parseable versions from endoflife.date.")

    page = f"https://endoflife.date/{product}"
    changelog = [
        ChangelogEntry(version=v, date=dates.get(v), url=page)
        for v in between(current, latest, candidates)
    ]
    return VersionInfo(
        latest=latest,
        available=sorted(set(candidates)),
        source_url=page,
        changelog=changelog,
        notes=[f"Latest version sourced from endoflife.date ({product}); no boto3."],
    )
