"""Per-version release-note summaries and AWS release-notes links.

AWS does not publish machine-readable per-version prose for EKS/RDS minors
(their "release notes" pages are version/EOL calendars). So each changelog entry
*links* to the relevant AWS release-notes page, while the one-line **summary** is
drawn from the authoritative upstream notes AWS tracks:

* EKS  -> the Kubernetes CHANGELOG ("Urgent Upgrade Notes").
* RDS  -> the community engine release notes (PostgreSQL / MySQL / MariaDB).
* GitHub tools -> their own GitHub release notes body.
"""

from __future__ import annotations

import html
import re

import requests

from .changelog import _clean
from .models import ChangelogEntry
from .versions import normalize, parse

# --- AWS release-notes landing pages (what each entry links to) --------------

EKS_RELEASE_NOTES = (
    "https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions-standard.html"
)
_PG_RELEASE_NOTES = (
    "https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-versions.html"
)
_RDS_RELEASE_NOTES = {
    "postgres": _PG_RELEASE_NOTES,
    "postgresql": _PG_RELEASE_NOTES,
    "mysql": "https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/MySQL.Concepts.VersionMgmt.html",
    "mariadb": "https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/MariaDB.Concepts.VersionMgmt.html",
}
_RDS_RELEASE_NOTES_DEFAULT = "https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/"

# Only fetch upstream summaries for the few entries closest to `latest`, to bound
# network cost; earlier entries still get an AWS link, just no fetched summary.
_MAX_FETCH = 15
_SUMMARY_MAX = 280

_PG = {"postgres", "postgresql"}


def rds_release_notes_url(engine: str, version: str | None = None) -> str:
    """AWS release-notes link for an engine, anchored to the major version."""

    base = _RDS_RELEASE_NOTES.get(engine.lower(), _RDS_RELEASE_NOTES_DEFAULT)
    if engine.lower() in _PG and version:
        v = parse(version)
        if v:
            return f"{base}#postgresql-version{v.release[0]}"
    return base


# --- GitHub: summarise from the release body ---------------------------------

_CHANGE_HEADING = re.compile(
    r"^#{1,6}\s*(change\s?log|changes|what'?s changed|bug\s?fixes|features|"
    r"enhancements|notable|highlights)\b",
    re.IGNORECASE,
)
_CODE_FENCE = re.compile(r"^\s*```")
_HASH_PREFIX = re.compile(r"^[0-9a-f]{7,40}:\s*")
_LIST_ITEM = re.compile(r"^\s*[-*]\s+(.*\S)")


def github_summary(body: str) -> str | None:
    """A one-line gist of a GitHub release body.

    Prefers the first bullet under a 'Changes'/'Changelog'/'Bug fixes' heading
    (skipping install/quick-start boilerplate and code blocks); otherwise falls
    back to the first meaningful prose line.
    """

    if not body:
        return None
    lines = body.splitlines()

    in_code = in_section = False
    for line in lines:
        if _CODE_FENCE.match(line):
            in_code = not in_code
            continue
        if in_code:
            continue
        if _CHANGE_HEADING.match(line):
            in_section = True
            continue
        if in_section:
            m = _LIST_ITEM.match(line)
            if m:
                text = _clean(_HASH_PREFIX.sub("", m.group(1)))
                if text:
                    return text[:_SUMMARY_MAX]

    in_code = False
    for line in lines:
        if _CODE_FENCE.match(line):
            in_code = not in_code
            continue
        if in_code:
            continue
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = _LIST_ITEM.match(line)
        cleaned = _clean(_HASH_PREFIX.sub("", m.group(1) if m else s))
        if cleaned:
            return cleaned[:_SUMMARY_MAX]
    return None


# --- EKS: summarise from the Kubernetes CHANGELOG ----------------------------

_K8S_CHANGELOG_RAW = (
    "https://raw.githubusercontent.com/kubernetes/kubernetes/master/CHANGELOG/CHANGELOG-{ver}.md"
)
_URGENT_HEADING = re.compile(r"^#{2,3}\s+Urgent Upgrade Notes\s*$", re.IGNORECASE)
_HEADING = re.compile(r"^#{1,3}\s+\S")
_BULLET = re.compile(r"^\s*-\s+(.*\S)")


def k8s_urgent_summary(version: str, timeout: float = 20.0) -> str | None:
    """Extract the first 'Urgent Upgrade Notes' bullets for a Kubernetes minor."""

    url = _K8S_CHANGELOG_RAW.format(ver=normalize(version))
    try:
        resp = requests.get(url, timeout=timeout)
    except requests.RequestException:
        return None
    if resp.status_code != 200:
        return None

    lines = resp.text.splitlines()
    note: str | None = None  # the first urgent note: its bullet + continuation lines
    capturing = False
    for line in lines:
        if _URGENT_HEADING.match(line):
            capturing = True
            continue
        if not capturing:
            continue
        # Stop at the next real section heading (allow the "(No, really…)" subhead).
        if _HEADING.match(line) and not line.lstrip("#").strip().startswith("("):
            break
        m = _BULLET.match(line)
        if note is None:
            if m:
                text = _clean(m.group(1))
                if text and "really" not in text.lower():
                    note = text
            continue
        # We have the first note; absorb its (possibly blank-separated) detail
        # lines, and stop when the next bullet/note begins.
        if m:
            break
        if line.strip():
            note = f"{note} {_clean(line)}".strip()

    if not note:
        return f"No urgent upgrade notes published for Kubernetes {normalize(version)}."
    return _truncate(note)


# --- RDS: summarise from community engine release notes ----------------------

def _http_overview(url: str, timeout: float) -> str | None:
    try:
        resp = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
    except requests.RequestException:
        return None
    if resp.status_code != 200:
        return None
    for para in re.findall(r"<p[^>]*>(.*?)</p>", resp.text, re.S):
        txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", para)).strip()
        if len(txt) > 40:
            return _truncate(txt)
    return None


# PostgreSQL on RDS: the AWS release-notes page is static HTML with an
# `<h3>PostgreSQL version X.Y on Amazon RDS</h3>` section per minor, followed by
# an overview paragraph describing the RDS-specific changes. We fetch it once and
# build a {version: summary} map.
_PG_SECTION = re.compile(r"<h3[^>]*>(.*?)</h3>(.*?)(?=<h3|</body|\Z)", re.S | re.I)
_PG_HEAD_VER = re.compile(r"PostgreSQL version (\d+\.\d+) on Amazon RDS", re.IGNORECASE)
_PG_PARA = re.compile(r"<p[^>]*>(.*?)</p>", re.S)
_PG_LI = re.compile(r"<li[^>]*>(.*?)</li>", re.S)
_PG_SUMMARY_MAX = 420


def _strip_tags(fragment: str) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(fragment)))
    return re.sub(r"\s+([.;,)])", r"\1", text).strip()  # tidy spaces left before punctuation


def fetch_pg_aws_notes(timeout: float = 20.0) -> dict[str, str]:
    """Map of ``{minor_version: AWS change summary}`` from the RDS PostgreSQL page.

    Each summary combines the section's overview sentence with its first concrete
    change bullets ("General enhancements"), so it reflects what actually changed.
    """

    try:
        resp = requests.get(
            _PG_RELEASE_NOTES, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"}
        )
    except requests.RequestException:
        return {}
    if resp.status_code != 200:
        return {}

    out: dict[str, str] = {}
    for section in _PG_SECTION.finditer(resp.text):
        hv = _PG_HEAD_VER.search(_strip_tags(section.group(1)))
        if not hv:
            continue
        body = section.group(2)
        pm = _PG_PARA.search(body)
        overview = _strip_tags(pm.group(1)) if pm else ""

        bullets = [_strip_tags(b) for b in _PG_LI.findall(body)]
        bullets = [b for b in bullets if len(b) > 8][:3]

        parts = [overview] if len(overview) > 30 else []
        if bullets:
            parts.append("Changes: " + "; ".join(bullets))
        summary = " ".join(parts).strip()
        if summary:
            out[hv.group(1)] = _truncate(summary, limit=_PG_SUMMARY_MAX)
    return out


def _pg_summary(notes_map: dict[str, str], version: str) -> str | None:
    """Look up a version's AWS summary, falling back to the latest same-major one."""

    v = parse(version)
    if v is None or len(v.release) < 2:
        return None
    key = f"{v.release[0]}.{v.release[1]}"
    if key in notes_map:
        return notes_map[key]
    same_major = [(parse(k), k) for k in notes_map if (pk := parse(k)) and pk.release[0] == v.release[0]]
    if same_major:
        return notes_map[max(same_major, key=lambda t: t[0])[1]]
    return None


def rds_engine_summary(engine: str, version: str, timeout: float = 20.0) -> str | None:
    """Community-notes summary for MySQL/MariaDB (PostgreSQL uses the AWS page)."""

    engine = engine.lower()
    v = parse(version)
    if v is None or len(v.release) < 3:
        return None
    major, minor, patch = v.release[0], v.release[1], v.release[2]
    if engine == "mysql":
        return _http_overview(
            f"https://dev.mysql.com/doc/relnotes/mysql/{major}.{minor}/en/"
            f"news-{major}-{minor}-{patch}.html",
            timeout,
        )
    if engine == "mariadb":
        return _http_overview(
            f"https://mariadb.com/kb/en/mariadb-{major}{minor}{patch}-release-notes/", timeout
        )
    return None


# --- Enrichers used by the AWS providers -------------------------------------

def enrich_eks(entries: list[ChangelogEntry], *, fetch: bool, timeout: float) -> None:
    fetch_from = max(0, len(entries) - _MAX_FETCH)
    for i, e in enumerate(entries):
        e.url = EKS_RELEASE_NOTES
        if fetch and i >= fetch_from:
            summary = k8s_urgent_summary(e.version, timeout)
            if summary:
                e.summary = summary
                e.summary_source = "Kubernetes CHANGELOG"


def enrich_rds(engine: str, entries: list[ChangelogEntry], *, fetch: bool, timeout: float) -> None:
    is_pg = engine.lower() in _PG
    # PostgreSQL: one page covers every version, so summarise them all from it.
    pg_map = fetch_pg_aws_notes(timeout) if (is_pg and fetch) else {}
    fetch_from = max(0, len(entries) - _MAX_FETCH)
    for i, e in enumerate(entries):
        e.url = rds_release_notes_url(engine, e.version)
        if not fetch:
            continue
        if is_pg:
            summary, source = _pg_summary(pg_map, e.version), "AWS RDS PostgreSQL release notes"
        elif i >= fetch_from:
            summary, source = rds_engine_summary(engine, e.version, timeout), f"{engine} release notes"
        else:
            summary = None
        if summary:
            e.summary = summary
            e.summary_source = source


def _truncate(text: str, *, limit: int = _SUMMARY_MAX) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
