"""Latest RDS engine version discovery via ``describe_db_engine_versions``."""

from __future__ import annotations

from .. import notes
from ..models import ResourceSpec, VersionInfo
from ..versions import parse, pick_latest
from . import web_sources
from .aws_common import aws_call, make_client
from .base import Provider, ProviderContext, ProviderError


class RdsProvider(Provider):
    kind = "rds"

    def latest(self, spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
        engine = spec.options.get("engine")
        if not engine:
            raise ProviderError(f"{spec.name}: missing `engine` for rds type.")
        try:
            info = self._via_boto3(spec, ctx)
        except ProviderError as boto_exc:
            try:
                info = web_sources.rds_latest(spec, ctx)
            except ProviderError as web_exc:
                raise ProviderError(f"{boto_exc} | {web_exc}") from web_exc
        # Link each step to AWS release notes; summarise from community engine notes.
        notes.enrich_rds(str(engine), info.changelog, fetch=ctx.enrich_notes, timeout=ctx.timeout)
        return info

    def _via_boto3(self, spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
        engine = spec.options["engine"]
        client = make_client("rds", ctx)

        # Page through every published version for this engine.
        versions: list[str] = []
        upgrade_targets: dict[str, bool] = {}  # target version -> is_major
        paginator = client.get_paginator("describe_db_engine_versions")
        pages = aws_call(
            lambda: list(paginator.paginate(Engine=engine, IncludeAll=False))
        )
        for page in pages:
            for ev in page.get("DBEngineVersions", []):
                v = ev.get("EngineVersion")
                if v:
                    versions.append(v)
                if ev.get("EngineVersion") == spec.current_version:
                    for tgt in ev.get("ValidUpgradeTarget", []):
                        upgrade_targets[tgt["EngineVersion"]] = bool(
                            tgt.get("IsMajorVersionUpgrade")
                        )

        if not versions:
            raise ProviderError(f"{spec.name}: no engine versions returned for {engine}.")

        latest = pick_latest(versions) or max(versions)

        # Prefer the provider's own assertion about whether reaching `latest`
        # is a major upgrade; fall back to comparing major components.
        is_major = upgrade_targets.get(latest)
        if is_major is None:
            cur, lat = parse(spec.current_version), parse(latest)
            if cur and lat:
                is_major = lat.release[:1] != cur.release[:1]

        docs = "https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/"
        return VersionInfo(
            latest=latest,
            available=sorted(set(versions)),
            is_major_upgrade=is_major,
            source_url=docs,
            changelog=web_sources.simple_changelog(
                spec.current_version, latest, versions, url=docs
            ),
            notes=[f"Engine: {engine}"],
        )
