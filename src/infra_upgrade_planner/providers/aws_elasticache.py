"""Latest ElastiCache engine version via ``describe_cache_engine_versions``."""

from __future__ import annotations

from ..models import ResourceSpec, VersionInfo
from ..versions import pick_latest
from . import web_sources
from .aws_common import aws_call, make_client
from .base import Provider, ProviderContext, ProviderError


class ElastiCacheProvider(Provider):
    kind = "elasticache"

    def latest(self, spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
        try:
            return self._via_boto3(spec, ctx)
        except ProviderError as boto_exc:
            try:
                return web_sources.elasticache_latest(spec, ctx)
            except ProviderError as web_exc:
                raise ProviderError(f"{boto_exc} | {web_exc}") from web_exc

    def _via_boto3(self, spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
        engine = spec.options.get("engine", "redis")
        client = make_client("elasticache", ctx)
        versions: list[str] = []
        paginator = client.get_paginator("describe_cache_engine_versions")
        pages = aws_call(lambda: list(paginator.paginate(Engine=engine)))
        for page in pages:
            for ev in page.get("CacheEngineVersions", []):
                v = ev.get("EngineVersion")
                if v:
                    versions.append(v)

        if not versions:
            raise ProviderError(f"{spec.name}: no engine versions returned for {engine}.")

        latest = pick_latest(versions) or max(versions)
        docs = "https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/"
        return VersionInfo(
            latest=latest,
            available=sorted(set(versions)),
            source_url=docs,
            changelog=web_sources.simple_changelog(
                spec.current_version, latest, versions, url=docs
            ),
            notes=[f"Engine: {engine}"],
        )
