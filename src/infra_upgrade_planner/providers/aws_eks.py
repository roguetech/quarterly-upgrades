"""Latest supported EKS control-plane version via ``describe_cluster_versions``."""

from __future__ import annotations

from .. import notes
from ..models import ResourceSpec, VersionInfo
from ..versions import pick_latest
from . import web_sources
from .aws_common import aws_call, make_client
from .base import Provider, ProviderContext, ProviderError


class EksProvider(Provider):
    kind = "eks"

    def latest(self, spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
        try:
            info = self._via_boto3(spec, ctx)
        except ProviderError as boto_exc:
            try:
                info = web_sources.eks_latest(spec, ctx)
            except ProviderError as web_exc:
                raise ProviderError(f"{boto_exc} | {web_exc}") from web_exc
        # Link each step to AWS release notes; summarise from the K8s CHANGELOG.
        notes.enrich_eks(info.changelog, fetch=ctx.enrich_notes, timeout=ctx.timeout)
        return info

    def _via_boto3(self, spec: ResourceSpec, ctx: ProviderContext) -> VersionInfo:
        client = make_client("eks", ctx)

        if not hasattr(client, "describe_cluster_versions"):
            raise ProviderError(
                f"{spec.name}: installed boto3/botocore is too old for "
                "`describe_cluster_versions`; upgrade boto3 to discover EKS versions."
            )

        versions: list[str] = []
        notes: list[str] = []
        token = None
        while True:
            kwargs = {"status": "STANDARD_SUPPORT"}
            if token:
                kwargs["nextToken"] = token
            resp = aws_call(client.describe_cluster_versions, **kwargs)
            for cv in resp.get("clusterVersions", []):
                v = cv.get("clusterVersion")
                if v:
                    versions.append(v)
            token = resp.get("nextToken")
            if not token:
                break

        if not versions:
            # Some accounts/regions only return extended-support entries.
            resp = aws_call(client.describe_cluster_versions)
            versions = [
                cv.get("clusterVersion")
                for cv in resp.get("clusterVersions", [])
                if cv.get("clusterVersion")
            ]

        if not versions:
            raise ProviderError(f"{spec.name}: no supported EKS versions returned.")

        latest = pick_latest(versions) or max(versions)
        notes.append("Kubernetes minor upgrades must be applied sequentially.")
        return VersionInfo(
            latest=latest,
            available=sorted(set(versions)),
            source_url="https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html",
            changelog=web_sources.eks_changelog(spec.current_version, latest, versions),
            notes=notes,
        )
