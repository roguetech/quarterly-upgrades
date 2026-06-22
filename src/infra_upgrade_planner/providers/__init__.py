"""Provider registry mapping a spec ``kind`` to its implementation."""

from __future__ import annotations

from .aws_eks import EksProvider
from .aws_elasticache import ElastiCacheProvider
from .aws_rds import RdsProvider
from .base import Provider, ProviderContext, ProviderError
from .github_tool import GitHubProvider

_REGISTRY: dict[str, Provider] = {
    "eks": EksProvider(),
    "rds": RdsProvider(),
    "elasticache": ElastiCacheProvider(),
    "github": GitHubProvider(),
}


def get_provider(kind: str) -> Provider:
    try:
        return _REGISTRY[kind]
    except KeyError as exc:
        raise ProviderError(f"No provider registered for kind `{kind}`.") from exc


__all__ = ["get_provider", "Provider", "ProviderContext", "ProviderError"]
