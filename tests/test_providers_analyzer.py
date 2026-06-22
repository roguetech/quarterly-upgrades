import unittest
from unittest import mock

from infra_upgrade_planner import notes
from infra_upgrade_planner.analyzer import analyze_spec
from infra_upgrade_planner.models import ChangelogEntry, ResourceSpec, Status
from infra_upgrade_planner.providers import ProviderError, get_provider
from infra_upgrade_planner.providers.base import ProviderContext
from infra_upgrade_planner.providers.github_tool import GitHubProvider
from infra_upgrade_planner.report.builder import render_html, render_json


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else []
        self.text = text

    def json(self):
        return self._payload


_PG_NOTES_HTML = """
<h2 id="postgresql-version18">PostgreSQL version 18</h2>
<h3 id="a">PostgreSQL version 18.4 on Amazon RDS</h3>
<p>PostgreSQL version 18.4 is now available on Amazon RDS. This release contains several fixes.</p>
<p>General enhancements</p>
<h3 id="b">PostgreSQL version 18.3 on Amazon RDS</h3>
<p>PostgreSQL version 18.3 is now available on Amazon RDS. Contains earlier fixes.</p>
<h3 id="c">PostgreSQL version 18 Beta 1 in the Amazon RDS Preview environment</h3>
<p>Beta preview notes that should be ignored.</p>
"""

_RELEASES = [
    {"tag_name": "v3.0.0", "prerelease": False, "draft": False,
     "body": "BREAKING CHANGE: removed legacy reconciler. You must migrate values.",
     "html_url": "http://gh/3.0.0"},
    {"tag_name": "v2.10.0", "prerelease": False, "draft": False,
     "body": "- Added a feature\n- Deprecated old flag", "html_url": "http://gh/2.10.0"},
    {"tag_name": "v3.1.0-rc1", "prerelease": True, "draft": False,
     "body": "release candidate", "html_url": "http://gh/3.1.0rc1"},
    {"tag_name": "v2.8.4", "prerelease": False, "draft": False,
     "body": "current release", "html_url": "http://gh/2.8.4"},
]


class GitHubProviderTests(unittest.TestCase):
    def _spec(self):
        return ResourceSpec(name="argocd", kind="github", current_version="2.8.4",
                            options={"repo": "argoproj/argo-cd"})

    def test_latest_picks_highest_stable(self):
        with mock.patch("infra_upgrade_planner.providers.github_tool.requests.get",
                        return_value=_FakeResponse(200, _RELEASES)):
            info = GitHubProvider().latest(self._spec(), ProviderContext())
        self.assertEqual(info.latest, "3.0.0")  # not the rc
        # Signals gathered from releases newer than current (3.0.0, 2.10.0).
        self.assertTrue(info.breaking_signals)
        versions = {s.version for s in info.breaking_signals}
        self.assertIn("3.0.0", versions)

    def test_404_raises_provider_error(self):
        with mock.patch("infra_upgrade_planner.providers.github_tool.requests.get",
                        return_value=_FakeResponse(404, text="Not Found")):
            with self.assertRaises(ProviderError):
                GitHubProvider().latest(self._spec(), ProviderContext())

    def test_rate_limit_message(self):
        with mock.patch("infra_upgrade_planner.providers.github_tool.requests.get",
                        return_value=_FakeResponse(403, text="API rate limit exceeded")):
            with self.assertRaises(ProviderError) as cm:
                GitHubProvider().latest(self._spec(), ProviderContext())
        self.assertIn("rate limit", str(cm.exception).lower())


class AnalyzerTests(unittest.TestCase):
    def test_github_upgrade_finding(self):
        spec = ResourceSpec(name="argocd", kind="github", current_version="2.8.4",
                            options={"repo": "argoproj/argo-cd"})
        with mock.patch("infra_upgrade_planner.providers.github_tool.requests.get",
                        return_value=_FakeResponse(200, _RELEASES)):
            finding = analyze_spec(spec, ProviderContext())
        self.assertIs(finding.status, Status.UPGRADE)
        self.assertEqual(finding.latest_version, "3.0.0")
        self.assertIsNotNone(finding.score)
        self.assertGreater(finding.score.breaking, 0)
        # Changelog ascending from current (2.8.4) to latest (3.0.0).
        self.assertEqual([e.version for e in finding.changelog], ["2.10.0", "3.0.0"])
        self.assertTrue(all(e.url for e in finding.changelog))

    def test_up_to_date_finding(self):
        spec = ResourceSpec(name="argocd", kind="github", current_version="3.0.0",
                            options={"repo": "argoproj/argo-cd"})
        with mock.patch("infra_upgrade_planner.providers.github_tool.requests.get",
                        return_value=_FakeResponse(200, _RELEASES)):
            finding = analyze_spec(spec, ProviderContext())
        self.assertIs(finding.status, Status.UP_TO_DATE)

    def test_provider_error_becomes_unknown(self):
        spec = ResourceSpec(name="argocd", kind="github", current_version="2.8.4",
                            options={"repo": "argoproj/argo-cd"})
        with mock.patch("infra_upgrade_planner.providers.github_tool.requests.get",
                        side_effect=__import__("requests").RequestException("boom")):
            finding = analyze_spec(spec, ProviderContext())
        self.assertIs(finding.status, Status.UNKNOWN)
        self.assertIn("boom", finding.error)

    def test_rds_falls_back_to_web_when_boto3_unavailable(self):
        # boto3 path raises -> web (endoflife.date) fallback should resolve.
        spec = ResourceSpec(name="prod-db", kind="rds", current_version="14.7",
                            options={"engine": "postgres"})
        endoflife = [
            {"cycle": "16", "latest": "16.4"},
            {"cycle": "15", "latest": "15.8"},
            {"cycle": "14", "latest": "14.13"},
        ]
        with mock.patch("infra_upgrade_planner.providers.aws_rds.make_client",
                        side_effect=ProviderError("boto3 not installed")), \
             mock.patch("infra_upgrade_planner.providers.web_sources.requests.get",
                        return_value=_FakeResponse(200, endoflife)):
            finding = analyze_spec(spec, ProviderContext(region="us-east-1", enrich_notes=False))
        self.assertIs(finding.status, Status.UPGRADE)
        self.assertEqual(finding.latest_version, "16.4")
        self.assertIn("endoflife.date", " ".join(finding.notes))
        cl = [e.version for e in finding.changelog]
        self.assertEqual(cl, ["14.13", "15.8", "16.4"])  # ascending, current<v<=latest
        # Each step links to the AWS RDS release notes even without fetching summaries.
        self.assertTrue(all("PostgreSQLReleaseNotes" in e.url for e in finding.changelog))

    def test_eks_falls_back_to_rendered_docs(self):
        spec = ResourceSpec(name="prod-eks", kind="eks", current_version="1.27", options={})
        fake_dom = "<td>1.30</td><td>1.31</td><td>1.32</td><td>1.33</td>"
        with mock.patch("infra_upgrade_planner.providers.aws_eks.make_client",
                        side_effect=ProviderError("boto3 not installed")), \
             mock.patch("infra_upgrade_planner.providers.web_sources.dump_dom",
                        return_value=fake_dom):
            finding = analyze_spec(spec, ProviderContext(enrich_notes=False))
        self.assertIs(finding.status, Status.UPGRADE)
        self.assertEqual(finding.latest_version, "1.33")
        self.assertEqual(finding.source_url, "https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html")
        # Sequential K8s path from 1.27 -> 1.33 (incl. EOL minors not on the docs page).
        self.assertEqual(
            [e.version for e in finding.changelog],
            ["1.28", "1.29", "1.30", "1.31", "1.32", "1.33"],
        )
        # Each step links to the AWS EKS release notes page.
        self.assertTrue(all(e.url == notes.EKS_RELEASE_NOTES for e in finding.changelog))

    def test_aws_unknown_when_both_paths_fail(self):
        # No boto3 AND web source unreachable -> graceful UNKNOWN, never a crash.
        spec = ResourceSpec(name="prod-redis", kind="elasticache", current_version="7.0",
                            options={"engine": "redis"})
        with mock.patch("infra_upgrade_planner.providers.aws_elasticache.make_client",
                        side_effect=ProviderError("boto3 not installed")), \
             mock.patch("infra_upgrade_planner.providers.web_sources.requests.get",
                        return_value=_FakeResponse(404, text="not found")):
            finding = analyze_spec(spec, ProviderContext())
        self.assertIs(finding.status, Status.UNKNOWN)
        self.assertIn("boto3", finding.error)

    def test_unknown_kind(self):
        with self.assertRaises(ProviderError):
            get_provider("gitlab")


class NotesTests(unittest.TestCase):
    def test_github_summary_skips_headings(self):
        body = "## What's Changed\n\n- Fix [a bug](http://x) in the reconciler by @me\n"
        self.assertEqual(notes.github_summary(body), "Fix a bug in the reconciler by @me")

    def test_github_summary_empty(self):
        self.assertIsNone(notes.github_summary(""))

    def test_k8s_urgent_summary_parses_section(self):
        md = (
            "# v1.33.0\n\n"
            "## Urgent Upgrade Notes\n\n"
            "### (No, really, you MUST read this before you upgrade)\n\n"
            "- The legacy `--foo` flag was removed; migrate to `--bar`.\n"
            "- Another breaking item.\n\n"
            "## Changes by Kind\n- unrelated\n"
        )
        with mock.patch("infra_upgrade_planner.notes.requests.get",
                        return_value=_FakeResponse(200, text=md)):
            summary = notes.k8s_urgent_summary("1.33", timeout=1)
        self.assertIn("legacy", summary)
        self.assertNotIn("really", summary.lower())
        self.assertNotIn("unrelated", summary)

    def test_k8s_urgent_summary_none_section(self):
        with mock.patch("infra_upgrade_planner.notes.requests.get",
                        return_value=_FakeResponse(200, text="# v1.30.0\n## Changes by Kind\n- x")):
            summary = notes.k8s_urgent_summary("1.30", timeout=1)
        self.assertIn("No urgent upgrade notes", summary)

    def test_enrich_eks_sets_urls_without_fetch(self):
        entries = [ChangelogEntry(version="1.30"), ChangelogEntry(version="1.31")]
        notes.enrich_eks(entries, fetch=False, timeout=1)
        self.assertTrue(all(e.url == notes.EKS_RELEASE_NOTES for e in entries))
        self.assertTrue(all(e.summary is None for e in entries))

    def test_rds_release_notes_url(self):
        self.assertIn("PostgreSQLReleaseNotes", notes.rds_release_notes_url("postgres"))
        self.assertIn("AmazonRDS", notes.rds_release_notes_url("oracle-ee"))

    def test_rds_postgres_url_is_anchored_to_major(self):
        url = notes.rds_release_notes_url("postgres", "18.4")
        self.assertTrue(url.endswith("#postgresql-version18"))

    def test_fetch_pg_aws_notes_parses_sections(self):
        with mock.patch("infra_upgrade_planner.notes.requests.get",
                        return_value=_FakeResponse(200, text=_PG_NOTES_HTML)):
            m = notes.fetch_pg_aws_notes(timeout=1)
        self.assertIn("18.4", m)
        self.assertIn("18.3", m)
        self.assertNotIn("18", m)  # the "Beta 1 ... Preview" section is excluded
        self.assertIn("now available on Amazon RDS", m["18.4"])

    def test_pg_summary_same_major_fallback(self):
        m = {"18.4": "notes for 18.4", "18.3": "notes for 18.3"}
        self.assertEqual(notes._pg_summary(m, "18.4"), "notes for 18.4")
        # 18.9 isn't published yet -> fall back to the latest same-major (18.4).
        self.assertEqual(notes._pg_summary(m, "18.9"), "notes for 18.4")
        self.assertIsNone(notes._pg_summary(m, "15.1"))

    def test_enrich_rds_postgres_uses_aws_page(self):
        entries = [ChangelogEntry(version="18.3"), ChangelogEntry(version="18.4")]
        with mock.patch("infra_upgrade_planner.notes.requests.get",
                        return_value=_FakeResponse(200, text=_PG_NOTES_HTML)):
            notes.enrich_rds("postgres", entries, fetch=True, timeout=1)
        self.assertTrue(all(e.url.endswith("#postgresql-version18") for e in entries))
        self.assertTrue(all(e.summary for e in entries))
        self.assertEqual(entries[1].summary_source, "AWS RDS PostgreSQL release notes")


class GuidanceTests(unittest.TestCase):
    def test_rds_major_includes_snapshot_and_major_steps(self):
        from infra_upgrade_planner import guidance
        spec = ResourceSpec(name="prod-db", kind="rds", current_version="14.7",
                            options={"engine": "postgres", "multi_az": True})
        pre = " ".join(guidance.pre_upgrade_steps(spec, is_major=True)).lower()
        self.assertIn("snapshot", pre)
        self.assertIn("multi-az", pre)
        self.assertIn("major", pre)
        rb = " ".join(guidance.rollback_steps(spec, is_major=True)).lower()
        self.assertIn("cannot downgrade", rb)

    def test_eks_steps_mention_sequential_minors(self):
        from infra_upgrade_planner import guidance
        spec = ResourceSpec(name="prod-eks", kind="eks", current_version="1.27", options={})
        pre = " ".join(guidance.pre_upgrade_steps(spec, is_major=False)).lower()
        self.assertIn("one minor at a time", pre)
        rb = " ".join(guidance.rollback_steps(spec, is_major=False)).lower()
        self.assertIn("control plane cannot be downgraded", rb)

    def test_tool_name_keyed_guidance(self):
        from infra_upgrade_planner import guidance
        spec = ResourceSpec(name="karpenter", kind="github", current_version="0.32.1",
                            options={"repo": "aws/karpenter-provider-aws"})
        pre = " ".join(guidance.pre_upgrade_steps(spec, is_major=True)).lower()
        self.assertIn("crd", pre)


class ReportRenderTests(unittest.TestCase):
    def _findings(self):
        spec = ResourceSpec(name="argocd", kind="github", current_version="2.8.4",
                            options={"repo": "argoproj/argo-cd"})
        with mock.patch("infra_upgrade_planner.providers.github_tool.requests.get",
                        return_value=_FakeResponse(200, _RELEASES)):
            return [analyze_spec(spec, ProviderContext())]

    def test_html_contains_findings(self):
        html = render_html(self._findings())
        self.assertIn("argocd", html)
        self.assertIn("Infrastructure Upgrade Report", html)
        self.assertIn("<table", html)
        self.assertIn("Changelog", html)
        self.assertIn("2.10.0", html)
        self.assertIn("Pre-upgrade steps", html)
        self.assertIn("Rollback plan", html)

    def test_json_is_valid(self):
        import json
        data = json.loads(render_json(self._findings()))
        self.assertEqual(data["summary"]["total"], 1)
        self.assertEqual(data["findings"][0]["name"], "argocd")


if __name__ == "__main__":
    unittest.main()
