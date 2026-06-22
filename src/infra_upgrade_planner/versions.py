"""Version parsing/comparison helpers built on :mod:`packaging`."""

from __future__ import annotations

from dataclasses import dataclass

from packaging.version import InvalidVersion, Version


def normalize(raw: str) -> str:
    """Strip common prefixes (``v``, ``release-``) so versions compare cleanly."""

    s = str(raw).strip()
    for prefix in ("release-", "v"):
        if s.lower().startswith(prefix):
            s = s[len(prefix):]
            break
    return s


def parse(raw: str) -> Version | None:
    try:
        return Version(normalize(raw))
    except InvalidVersion:
        return None


def is_stable(raw: str) -> bool:
    """True for final releases (no rc/beta/alpha/dev pre-release segment)."""

    v = parse(raw)
    return bool(v) and not (v.is_prerelease or v.is_devrelease)


@dataclass
class Delta:
    major: int  # whole major versions gained
    minor: int  # minor versions gained when major is unchanged, else 0
    is_upgrade: bool
    comparable: bool  # False if either version could not be parsed


def delta(current: str, latest: str) -> Delta:
    """Describe the jump from ``current`` to ``latest``."""

    c, l = parse(current), parse(latest)
    if c is None or l is None:
        return Delta(major=0, minor=0, is_upgrade=str(current) != str(latest), comparable=False)
    if l <= c:
        return Delta(major=0, minor=0, is_upgrade=False, comparable=True)

    cr, lr = c.release, l.release
    c_major = cr[0] if len(cr) > 0 else 0
    l_major = lr[0] if len(lr) > 0 else 0
    c_minor = cr[1] if len(cr) > 1 else 0
    l_minor = lr[1] if len(lr) > 1 else 0

    major = max(l_major - c_major, 0)
    minor = (l_minor - c_minor) if major == 0 else 0
    return Delta(major=major, minor=max(minor, 0), is_upgrade=True, comparable=True)


def pick_latest(versions: list[str], *, stable_only: bool = True) -> str | None:
    """Return the highest parseable version from ``versions``."""

    candidates = []
    for raw in versions:
        v = parse(raw)
        if v is None:
            continue
        if stable_only and (v.is_prerelease or v.is_devrelease):
            continue
        candidates.append((v, raw))
    if not candidates:
        return None
    return max(candidates, key=lambda t: t[0])[1]


def between(
    current: str, latest: str, candidates: list[str], *, stable_only: bool = True
) -> list[str]:
    """Versions ``v`` with ``current < v <= latest``, ascending and de-duplicated."""

    c, l = parse(current), parse(latest)
    if c is None or l is None:
        return []
    chosen: dict = {}
    for raw in candidates:
        v = parse(raw)
        if v is None or v <= c or v > l:
            continue
        if stable_only and (v.is_prerelease or v.is_devrelease):
            continue
        chosen.setdefault(v, raw)  # keep first representation for a given version
    return [chosen[v] for v in sorted(chosen)]


def count_newer(current: str, available: list[str], *, stable_only: bool = True) -> int:
    """How many distinct available versions are strictly newer than ``current``."""

    c = parse(current)
    if c is None:
        return 0
    newer = set()
    for raw in available:
        v = parse(raw)
        if v is None or v <= c:
            continue
        if stable_only and (v.is_prerelease or v.is_devrelease):
            continue
        newer.add(v)
    return len(newer)
