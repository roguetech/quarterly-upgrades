"""Discover the latest release of a GitHub-hosted tool and mine its changelog."""

from __future__ import annotations

import requests

from ..changelog import collect_signals
from ..models import ChangelogEntry, ResourceSpec, VersionInfo
from ..notes import github_summary
from ..versions import normalize, parse
from .base import Provider, ProviderContext, ProviderError

_API = "https://api.github.com"
_PER_PAGE = 100


class GitHubProvider(Provider):
    kind = "github"

    def latest(self, spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
        repo = spec.options.get("repo")
        if not repo:
            raise ProviderError(f"{spec.name}: missing `repo` for github type.")

        releases = self._fetch_releases(repo, ctx)
        if not releases:
            raise ProviderError(f"{spec.name}: no releases found for {repo}.")

        # Stable, parseable releases sorted newest-first.
        stable = [r for r in releases if not r["prerelease"] and parse(r["tag"]) is not None]
        if not stable:
            raise ProviderError(f"{spec.name}: no stable parseable releases for {repo}.")
        stable.sort(key=lambda r: parse(r["tag"]), reverse=True)

        latest = stable[0]
        latest_v = parse(latest["tag"])
        current_v = parse(spec.current_version)

        available = [normalize(r["tag"]) for r in stable]

        # Releases strictly newer than current make up both the changelog and
        # the pool we mine for breaking-change signals.
        newer = (
            [r for r in stable if (rv := parse(r["tag"])) is not None and rv > current_v]
            if current_v is not None
            else [latest]
        )

        notes_source = [
            {"version": normalize(r["tag"]), "body": r["body"], "url": r["url"]} for r in newer
        ]
        signals = collect_signals(notes_source)

        # Changelog ascending (current -> latest): each release the upgrade crosses.
        changelog = [
            ChangelogEntry(
                version=normalize(r["tag"]),
                title=(r["name"] or r["tag"]),
                date=(r["date"][:10] if r.get("date") else None),
                url=r["url"],
                summary=github_summary(r["body"]),
                summary_source="GitHub release notes",
            )
            for r in sorted(newer, key=lambda r: parse(r["tag"]))
        ]

        return VersionInfo(
            latest=normalize(latest["tag"]),
            available=available,
            source_url=latest["url"],
            breaking_signals=signals,
            changelog=changelog,
            notes=[f"Latest release: {latest['tag']}"],
        )

    def _fetch_releases(self, repo: str, ctx: ProviderContext) -> list[dict]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if ctx.github_token:
            headers["Authorization"] = f"Bearer {ctx.github_token}"
        url = f"{_API}/repos/{repo}/releases"
        try:
            resp = requests.get(
                url, headers=headers, params={"per_page": _PER_PAGE}, timeout=ctx.timeout
            )
        except requests.RequestException as exc:
            raise ProviderError(f"GitHub request failed for {repo}: {exc}") from exc

        if resp.status_code == 404:
            raise ProviderError(f"GitHub repo not found: {repo}.")
        if resp.status_code == 403 and "rate limit" in resp.text.lower():
            raise ProviderError(
                f"GitHub rate limit hit for {repo}; set GITHUB_TOKEN to raise the limit."
            )
        if resp.status_code != 200:
            raise ProviderError(f"GitHub returned {resp.status_code} for {repo}.")

        out = []
        for item in resp.json():
            if item.get("draft"):
                continue
            out.append(
                {
                    "tag": item.get("tag_name") or item.get("name") or "",
                    "name": item.get("name") or item.get("tag_name") or "",
                    "prerelease": bool(item.get("prerelease")),
                    "body": item.get("body") or "",
                    "url": item.get("html_url"),
                    "date": item.get("published_at"),
                }
            )
        return [r for r in out if r["tag"]]
