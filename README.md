# Infra Upgrade Planner (`iup`)

A command-line tool that researches **cloud infrastructure and tool upgrades**, scores each
one by **breaking-change risk** and **expected downtime**, and generates a shareable
**PDF report** (rendered from HTML).

It reads the versions you run today from a config file, discovers the latest versions **live**
(AWS APIs + GitHub releases), mines release notes for breaking-change signals, and ranks every
component from most to least urgent.

## Scope (v1)

| Source | Components |
| ------ | ---------- |
| AWS (boto3) | **EKS**, **RDS**, **ElastiCache** |
| GitHub releases | **Karpenter**, **ArgoCD**, **FluentBit** (any `owner/repo`) |

> ALB, CloudFront and WAF are not version-numbered resources and are deferred (they would be
> tracked via Terraform provider/module versions in a later iteration).

## Install

```bash
pip install -e .
```

Runtime dependencies: `click`, `PyYAML`, `requests`, `Jinja2`, `packaging`. `boto3` is optional.
PDF rendering uses **WeasyPrint** if installed, otherwise it falls back to a headless
**Chrome/Chromium** (`--print-to-pdf`) — at least one is present on most systems.

### How AWS latest versions are discovered

AWS resources use a layered strategy, so the tool works with **or without** boto3:

1. **boto3** (preferred when installed + credentialed) — authoritative and structured; provides
   extras such as the RDS `IsMajorVersionUpgrade` flag.
2. **Web fallback** (used automatically when boto3 is missing or has no credentials):
   - **EKS** → the official AWS Kubernetes-versions documentation, rendered with headless
     Chrome (the version table is populated by JavaScript).
   - **RDS / ElastiCache** → the [endoflife.date](https://endoflife.date) JSON API
     (`amazon-rds-postgresql`, `amazon-elasticache-redis`, …), which tracks the versions AWS
     offers per engine.

Each finding's **source** link in the report shows where its "latest" came from. If every path
fails (e.g. no network and no Chrome), the resource is reported as `unknown` rather than crashing.

## Usage

```bash
# Full PDF report (the default)
iup plan --config config.yaml --output upgrade-report.pdf

# Other formats
iup plan -c config.yaml -f html -o report.html
iup plan -c config.yaml -f json -o report.json

# Quick risk table in the terminal (no file), good for CI
iup check --config config.yaml
```

AWS credentials use the standard boto3 chain; override with `--profile` / `--region` or in the
config's `aws:` block. Set `GITHUB_TOKEN` to avoid GitHub API rate limits.

`iup check` and `iup plan` exit with code **2** when any **Critical/High** upgrade is found, so
they can gate a pipeline.

## Config

See [`config.example.yaml`](config.example.yaml). Each entry's `current_version` is the source of
truth for what you run today; everything else is discovered live.

## How scoring works

Each upgradeable component gets two 0–10 sub-scores and an overall risk band:

- **Breaking score** — major-version jumps, the RDS `IsMajorVersionUpgrade` flag, Kubernetes
  minor-version deprecations (EKS), and breaking-change keywords found in release notes.
- **Downtime score** — a per-component baseline (e.g. RDS engine reboot vs. ArgoCD control-plane)
  adjusted by config such as `multi_az`.
- **Composite** = `0.6 · breaking + 0.4 · downtime` → **Low / Medium / High / Critical**.

These are heuristics to help prioritise — always read the upstream upgrade guide before acting.

## Changelog (current → latest)

Every upgradeable component includes the **upgrade path** it must traverse — each step links to
release notes and carries a **one-line summary of what changed**:

- **GitHub tools** — each release between current and latest, summarised from its GitHub release
  body (first real change under the *Changes*/*Bug fixes* section).
- **EKS** — the contiguous Kubernetes minor sequence (`1.28 → … → 1.36`), since minor upgrades are
  sequential and can't be skipped. Each step **links to the AWS EKS release notes** and is
  summarised from the Kubernetes CHANGELOG's *Urgent Upgrade Notes* (the action-required items).
- **RDS** — the engine versions between current and latest, **linked to the AWS RDS release notes**
  (anchored to the major version). For **PostgreSQL** the summary is the RDS-specific change
  detail scraped from the AWS PostgreSQL release-notes page (`#postgresql-versionNN`); MySQL /
  MariaDB summaries come from the community engine notes.
- **ElastiCache** — the engine versions between current and latest (release dates from
  endoflife.date).

> AWS does not publish machine-readable per-version prose for EKS/RDS minors (their "release notes"
> pages are version/EOL calendars), so each step *links* to the AWS release notes while the summary
> text is drawn from the authoritative upstream notes AWS tracks. Pass `--no-notes` to skip the
> upstream fetches (faster; links are still set).

Long histories are capped in the report (the steps closest to `latest` are shown, with a count of
how many earlier ones were omitted); the full list is always available via `--format json`.

## Pre-upgrade steps & rollback plan

Every upgradeable component also gets a **pre-upgrade checklist** and a **rollback plan**, tailored
to the resource type and the upgrade shape:

- Generic steps (review changelog, back up, test in non-prod, schedule a window) plus type-specific
  ones — e.g. RDS manual snapshot + parameter group + (for majors) `pg_upgrade` pre-checks; EKS
  one-minor-at-a-time + deprecated-API scan; Karpenter/ArgoCD CRD backups.
- Multi-AZ RDS and major-version jumps add extra steps automatically.
- Rollback reflects reality — e.g. *RDS/ElastiCache can't downgrade in place: restore a snapshot to
  a new instance and repoint*; *the EKS control plane can't be downgraded*.

These are conservative defaults — always reconcile with the linked release notes.

## Development

```bash
python -m pytest          # or: python -m unittest discover -s tests
```

Tests stub boto3 and mock the GitHub API, so they run fully offline.
