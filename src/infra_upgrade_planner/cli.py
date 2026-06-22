"""Command-line interface: ``iup plan`` and ``iup check``."""

from __future__ import annotations

import sys
from pathlib import Path

import click

from . import __version__
from .analyzer import AnalyzeOptions, analyze
from .config import ConfigError, load_config
from .models import Finding, RiskBand, Status
from .report.builder import render_html, render_json
from .report.pdf import PdfRenderError, render_pdf
from .versions import normalize

_BAND_COLOR = {
    RiskBand.CRITICAL: "red",
    RiskBand.HIGH: "yellow",
    RiskBand.MEDIUM: "yellow",
    RiskBand.LOW: "green",
    RiskBand.NONE: "white",
}


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="infra-upgrade-planner")
def main() -> None:
    """Research cloud infra / tool upgrades and score them by risk."""


def _load(config: str):
    try:
        return load_config(config)
    except ConfigError as exc:
        raise click.ClickException(str(exc)) from exc


def _opts(region, profile, timeout, notes) -> AnalyzeOptions:
    return AnalyzeOptions(region=region, profile=profile, timeout=timeout, enrich_notes=notes)


_common = [
    click.option("--config", "-c", required=True, type=click.Path(exists=False),
                 help="Path to the YAML config file."),
    click.option("--region", default=None, help="AWS region override."),
    click.option("--profile", default=None, help="AWS profile override."),
    click.option("--timeout", default=20.0, type=float, help="Per-request timeout (seconds)."),
    click.option("--notes/--no-notes", default=True,
                 help="Fetch upstream release notes to summarise each changelog step."),
]


def _add_common(fn):
    for opt in reversed(_common):
        fn = opt(fn)
    return fn


@main.command()
@_add_common
@click.option("--output", "-o", default="upgrade-report.pdf", help="Output file path.")
@click.option("--format", "-f", "fmt", type=click.Choice(["pdf", "html", "json"]),
              default="pdf", help="Output format.")
@click.option("--title", default="Infrastructure Upgrade Report", help="Report title.")
def plan(config, region, profile, timeout, notes, output, fmt, title):
    """Analyse everything and write a PDF/HTML/JSON report."""

    cfg = _load(config)
    findings = analyze(cfg, _opts(region, profile, timeout, notes))
    _print_table(findings)

    out = Path(output)
    if fmt == "pdf" and out.suffix.lower() != ".pdf":
        out = out.with_suffix(".pdf")

    try:
        if fmt == "json":
            out = _ensure_suffix(out, ".json")
            out.write_text(render_json(findings, title=title))
        elif fmt == "html":
            out = _ensure_suffix(out, ".html")
            out.write_text(render_html(findings, title=title))
        else:
            render_pdf(render_html(findings, title=title), out)
    except PdfRenderError as exc:
        raise click.ClickException(
            f"{exc}\nTip: re-run with `--format html` to still get a report."
        ) from exc

    click.secho(f"\nReport written to {out}", fg="green", bold=True)
    _exit_code(findings)


@main.command()
@_add_common
def check(config, region, profile, timeout, notes):
    """Print the risk table to stdout (no report file)."""

    cfg = _load(config)
    findings = analyze(cfg, _opts(region, profile, timeout, notes))
    _print_table(findings)
    _exit_code(findings)


def _ensure_suffix(path: Path, suffix: str) -> Path:
    return path if path.suffix.lower() == suffix else path.with_suffix(suffix)


def _print_table(findings: list[Finding]) -> None:
    header = f"{'COMPONENT':<16}{'TYPE':<13}{'CURRENT':<12}{'LATEST':<12}{'BEHIND':>7}  {'RISK':<10}"
    click.echo("")
    click.secho(header, bold=True)
    click.secho("-" * len(header), dim=True)
    for f in findings:
        current = normalize(f.current_version)
        latest = normalize(f.latest_version) if f.latest_version else "—"
        if f.status is Status.UNKNOWN:
            behind, risk, color = "—", "UNKNOWN", "white"
        elif f.status is Status.UP_TO_DATE:
            behind, risk, color = "0", "up-to-date", "green"
        else:
            behind = str(f.score.versions_behind)
            risk = f.band.value.upper()
            color = _BAND_COLOR.get(f.band, "white")
        line = f"{f.spec.name:<16}{f.spec.kind:<13}{current:<12}{latest:<12}{behind:>7}  "
        click.echo(line, nl=False)
        click.secho(f"{risk:<10}", fg=color, bold=(risk in {"CRITICAL", "HIGH"}))
        if f.status is Status.UNKNOWN and f.error:
            click.secho(f"    └─ {f.error}", dim=True)


def _exit_code(findings: list[Finding]) -> None:
    """Exit non-zero if any Critical/High upgrades exist (useful in CI)."""

    if any(f.band in {RiskBand.CRITICAL, RiskBand.HIGH} for f in findings):
        sys.exit(2)


if __name__ == "__main__":  # pragma: no cover
    main()
