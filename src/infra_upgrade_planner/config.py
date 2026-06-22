"""Load and validate the YAML config into ``ResourceSpec`` objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .models import ResourceSpec


class ConfigError(ValueError):
    """Raised when the config file is missing required fields or malformed."""


@dataclass
class AwsSettings:
    region: str | None = None
    profile: str | None = None


@dataclass
class Config:
    aws: AwsSettings = field(default_factory=AwsSettings)
    specs: list[ResourceSpec] = field(default_factory=list)


# Required keys per kind, beyond the always-required name + current_version.
_REQUIRED_EXTRA = {
    "eks": (),
    "rds": ("engine",),
    "elasticache": ("engine",),
    "github": ("repo",),
}

_RESERVED = {"name", "type", "current_version"}


def load_config(path: str | Path) -> Config:
    """Parse ``path`` and return a validated :class:`Config`."""

    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"Config file not found: {p}")

    try:
        data = yaml.safe_load(p.read_text()) or {}
    except yaml.YAMLError as exc:  # pragma: no cover - passthrough of parser msg
        raise ConfigError(f"Could not parse YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError("Top-level config must be a mapping.")

    aws_raw = data.get("aws") or {}
    if not isinstance(aws_raw, dict):
        raise ConfigError("`aws` section must be a mapping.")
    aws = AwsSettings(region=aws_raw.get("region"), profile=aws_raw.get("profile"))

    specs: list[ResourceSpec] = []
    seen: set[str] = set()
    for section in ("resources", "tools"):
        items = data.get(section) or []
        if not isinstance(items, list):
            raise ConfigError(f"`{section}` must be a list.")
        for raw in items:
            specs.append(_parse_spec(raw, section, seen))

    if not specs:
        raise ConfigError("Config declares no resources or tools to analyse.")

    return Config(aws=aws, specs=specs)


def _parse_spec(raw: Any, section: str, seen: set[str]) -> ResourceSpec:
    if not isinstance(raw, dict):
        raise ConfigError(f"Each entry in `{section}` must be a mapping, got {type(raw).__name__}.")

    name = raw.get("name")
    if not name:
        raise ConfigError(f"An entry in `{section}` is missing required field `name`.")
    if name in seen:
        raise ConfigError(f"Duplicate name `{name}` in config.")
    seen.add(name)

    kind = raw.get("type")
    if not kind:
        raise ConfigError(f"`{name}` is missing required field `type`.")
    if kind not in _REQUIRED_EXTRA:
        valid = ", ".join(sorted(_REQUIRED_EXTRA))
        raise ConfigError(f"`{name}` has unsupported type `{kind}`. Supported: {valid}.")

    current = raw.get("current_version")
    if current is None or str(current).strip() == "":
        raise ConfigError(f"`{name}` is missing required field `current_version`.")

    for req in _REQUIRED_EXTRA[kind]:
        if not raw.get(req):
            raise ConfigError(f"`{name}` (type {kind}) is missing required field `{req}`.")

    options = {k: v for k, v in raw.items() if k not in _RESERVED}
    return ResourceSpec(name=name, kind=kind, current_version=str(current), options=options)
