# Infra Upgrade Planner — Plan & Status

## Context
A CLI tool that helps platform engineers decide *what to upgrade next* across cloud
infrastructure and the app-layer tooling that runs on it. Figuring out how far behind a given
EKS cluster / RDS engine / Helm-deployed tool is — and how risky that upgrade is — is otherwise a
manual slog across AWS consoles, GitHub release pages, and changelogs.

The tool reads **current** versions from a YAML config, discovers the **latest** versions **live**,
computes the gap, **scores each upgrade by breaking-change risk and downtime**, lists the
**per-version changelog/upgrade path with summaries**, and emits a shareable **PDF report** (HTML→PDF).

**v1 scope:**
- Language **Python**; discovery **fully live**; current versions from a **YAML config** only.
- Resources: **EKS, RDS, ElastiCache**. Tools: **Karpenter, ArgoCD, FluentBit** (any GitHub repo).
- **Deferred:** ALB, CloudFront, WAF (not version-numbered).

---

## Implementation status (as built)

Implemented and verified end-to-end (47 unit tests pass; live PDF generated). Several things
evolved from the original plan — the notes below are the **current truth**:

### Version discovery — layered, boto3 is optional
- **boto3 is preferred** when installed + credentialed (richer, e.g. RDS `IsMajorVersionUpgrade`),
  but is **not required**. Each AWS provider falls back automatically to a **web source**:
  - **EKS** → `eks.describe_cluster_versions()`; fallback = the AWS Kubernetes-versions docs page
    rendered with **headless Chrome** (`browser.dump_dom`), parsing tag-wrapped `>1.NN<` cells.
  - **RDS** → `describe_db_engine_versions`; fallback = **endoflife.date** (`amazon-rds-*`).
  - **ElastiCache** → `describe_cache_engine_versions`; fallback = endoflife.date
    (`amazon-elasticache-redis`, `valkey`, `memcached`).
  - **GitHub tools** → GitHub Releases API (`requests`), with `GITHUB_TOKEN` when set.
- Failures degrade to `status: unknown` with the error, never a crash.

### Changelog + per-version summaries (`changelog.py`, `notes.py`)
- Each upgradeable component lists the **versions between current and latest**; the report shows the
  steps closest to `latest` (capped at 50) with a count of omitted earlier ones; full list in JSON.
- **EKS** path is the contiguous K8s minor sequence (`1.28 → … → 1.36`, since minors can't be
  skipped). Each step **links to AWS EKS release notes**, summarised from the Kubernetes CHANGELOG
  *Urgent Upgrade Notes*.
- **RDS PostgreSQL** steps **link to the AWS RDS PostgreSQL release-notes page anchored to the
  major** (`#postgresql-versionNN`); the summary is scraped from that page's per-minor section
  (overview + "General enhancements" change bullets). MySQL/MariaDB summarise from community notes.
- **GitHub tools** summarise from the release body (first real change under *Changes*/*Bug fixes*).
- `--notes/--no-notes` toggles the upstream fetches (default on).

### Pre-upgrade steps & rollback plan (`guidance.py`)
- Each upgradeable finding renders a **pre-upgrade checklist** and a **rollback plan**, keyed by
  resource kind / tool name and adjusted by the upgrade shape (major-vs-minor, RDS `multi_az`).
- Examples: RDS manual snapshot + parameter group + (major) `pg_upgrade` pre-check, and
  restore-to-new-instance rollback; EKS one-minor-at-a-time + deprecated-API scan, and
  "control plane can't be downgraded" rollback. Pure functions, no network; included in JSON too.

### Scoring (`scoring.py`)
Two 0–10 sub-scores → composite (`0.6·breaking + 0.4·downtime`) → **Low/Medium/High/Critical**.
- Breaking: major-version delta (`packaging`), RDS major flag, EKS minors-skipped, changelog
  breaking-keyword count.
- Downtime: per-resource profile adjusted by config (e.g. RDS `multi_az`).
- Findings sort by risk; `iup check`/`plan` exit `2` on any Critical/High (CI gating).

### Report (HTML → PDF)
- Jinja2 `report.html.j2` + `styles.css`: cover, summary table, per-finding detail (score rationale,
  breaking signals, changelog with summaries).
- `report/pdf.py` renders via **WeasyPrint if importable, else headless Chrome `--print-to-pdf`**
  (Chrome is the working path in this environment). `--format html|json` also supported.

### Actual module layout
```
src/infra_upgrade_planner/
  cli.py            config.py        models.py       analyzer.py
  scoring.py        versions.py      changelog.py    notes.py      browser.py
  providers/  base.py aws_common.py web_sources.py
              aws_eks.py aws_rds.py aws_elasticache.py github_tool.py
  report/     builder.py pdf.py templates/report.html.j2 templates/styles.css
tests/        test_versions_scoring.py test_config_changelog.py test_providers_analyzer.py
```
- Runtime deps: `click, PyYAML, requests, Jinja2, packaging`. Optional extras: `aws` (boto3),
  `pdf` (weasyprint). Tests use **stdlib `unittest`** (run `python3 -m unittest discover -s tests`),
  fully offline (boto3/HTTP/Chrome all mocked or stubbed).
- Environment note: this box has no pip/uv and no boto3/weasyprint, but `google-chrome` is present —
  hence Chrome-based PDF + the web-fallback discovery path. Run via `PYTHONPATH=src python3 -m
  infra_upgrade_planner.cli …`.

---

## Future improvements (suggested, roughly prioritised)

### High value
1. **Reconcile discovery sources with the notes source.** endoflife cycle "latest" can exceed what
   AWS actually offers (e.g. RDS PG `17.10` vs AWS's published minor), forcing a same-major summary
   fallback. Derive RDS/ElastiCache *available* versions from the AWS release-notes page / boto3 so
   the changelog versions always match reality.
2. **Cache + parallelise upstream fetches.** k8s CHANGELOGs (~400 KB each) and the AWS PG page
   (~544 KB) are re-fetched every run. Add a TTL on-disk cache keyed by URL, fetch the AWS PG page
   once per run (already done) and reuse across PG resources, and run providers concurrently
   (`ThreadPoolExecutor`). Makes `--notes` cheap enough to always leave on.
3. **EOL/end-of-support awareness in scoring.** endoflife exposes `eol`/`extendedSupport` and AWS
   publishes EKS/RDS support calendars — running past (or near) end-of-support should escalate risk
   and surface a hard deadline in the report.
4. **Security/CVE signals.** Boost urgency when a version fixes CVEs (GitHub Security Advisories,
   RDS/EKS security patches, k8s "Urgent Upgrade Notes" already hint at this).

### Scope expansion
5. **Deferred resources (ALB/CloudFront/WAF) as Terraform tracking.** Parse `required_providers`
   and module sources from `.tf` / `.terraform.lock.hcl` and compare against the Terraform Registry
   API; flag provider/module upgrades and their changelogs.
6. **Read current versions from Terraform** (HCL or `terraform.tfstate`/remote state) as an
   alternative/validation to the config file, eliminating config-vs-reality drift.
7. **More services & tools.** Aurora, OpenSearch, MSK, Lambda runtimes, RDS Oracle/SQL Server;
   common Helm tools (cert-manager, external-dns, cluster-autoscaler, Istio, Prometheus stack).

### Quality & robustness
8. **Harden the HTML scrapers.** The EKS rendered-DOM and RDS PG page parsers are fragile to AWS
   layout changes — add self-validation (e.g. "did we find ≥1 version/section?"), structured
   logging, and clear degraded-mode messaging. Consider AWS "What's New" RSS where it helps.
9. **Better breaking-change detection.** Replace keyword heuristics with structured data where it
   exists: per-version removed-API lists for k8s (à la `pluto`/`kubent`), project upgrade guides
   (Karpenter has versioned guides), and the RDS major-upgrade flag (already used).
10. **Configurable scoring.** Let the config set sub-score weights, downtime profiles, and risk-band
    thresholds per org risk appetite; let resources specify `multi_az`, replication, node count for
    sharper downtime estimates.

### Output & delivery
11. **More outputs:** a Markdown PR-comment summary, machine-readable schema/SARIF, a report
    table-of-contents and per-severity charts, and optional Slack/email delivery.
12. **CI integration:** a documented GitHub Action wrapper, plus a gated live "smoke" test and an
    HTML snapshot test in the suite.

---

## Verification
1. **Unit tests:** `python3 -m unittest discover -s tests -t .` — scoring bands, version math,
   config validation, changelog/notes parsing, providers (boto3 stubbed, GitHub/HTTP/Chrome mocked).
2. **End-to-end (live):** `PYTHONPATH=src python3 -m infra_upgrade_planner.cli plan -c
   config.example.yaml -o /tmp/report.pdf` → discovers versions, writes a valid multi-page PDF with
   AWS-linked changelog summaries. `iup check` prints the risk table and exits `2` on High/Critical.
3. **Offline/degraded:** unreachable resources come back `unknown` (no crash); `--no-notes` skips
   upstream fetches; `--format html|json` produce raw HTML / structured findings.
