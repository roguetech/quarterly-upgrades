import tempfile
import unittest
from pathlib import Path

from infra_upgrade_planner.changelog import extract_signals
from infra_upgrade_planner.config import ConfigError, load_config

_GOOD = """
aws:
  region: us-west-2
resources:
  - name: prod-eks
    type: eks
    current_version: "1.27"
  - name: prod-db
    type: rds
    engine: postgres
    current_version: "14.7"
    multi_az: true
tools:
  - name: argocd
    type: github
    repo: argoproj/argo-cd
    current_version: "2.8.4"
"""


def _write(text: str) -> str:
    f = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
    f.write(text)
    f.close()
    return f.name


class ConfigTests(unittest.TestCase):
    def test_loads_specs(self):
        cfg = load_config(_write(_GOOD))
        self.assertEqual(cfg.aws.region, "us-west-2")
        self.assertEqual(len(cfg.specs), 3)
        names = {s.name for s in cfg.specs}
        self.assertEqual(names, {"prod-eks", "prod-db", "argocd"})
        db = next(s for s in cfg.specs if s.name == "prod-db")
        self.assertTrue(db.options["multi_az"])
        self.assertEqual(db.options["engine"], "postgres")

    def test_missing_file(self):
        with self.assertRaises(ConfigError):
            load_config("/no/such/file.yaml")

    def test_missing_engine_for_rds(self):
        bad = 'resources:\n  - name: x\n    type: rds\n    current_version: "1"\n'
        with self.assertRaises(ConfigError):
            load_config(_write(bad))

    def test_unsupported_type(self):
        bad = 'tools:\n  - name: x\n    type: gitlab\n    current_version: "1"\n'
        with self.assertRaises(ConfigError):
            load_config(_write(bad))

    def test_duplicate_name(self):
        bad = (
            'tools:\n'
            '  - name: dup\n    type: github\n    repo: a/b\n    current_version: "1"\n'
            '  - name: dup\n    type: github\n    repo: a/c\n    current_version: "1"\n'
        )
        with self.assertRaises(ConfigError):
            load_config(_write(bad))

    def test_empty_config_rejected(self):
        with self.assertRaises(ConfigError):
            load_config(_write("aws:\n  region: us-east-1\n"))

    def test_example_config_is_valid(self):
        example = Path(__file__).resolve().parents[1] / "config.example.yaml"
        cfg = load_config(example)
        self.assertGreaterEqual(len(cfg.specs), 5)


class ChangelogTests(unittest.TestCase):
    def test_detects_breaking_keywords(self):
        body = (
            "## Changes\n"
            "- Added a shiny feature\n"
            "- **BREAKING CHANGE**: removed the old API\n"
            "- Deprecated the legacy flag\n"
        )
        sigs = extract_signals("3.0.0", body, source_url="http://x")
        summaries = " ".join(s.summary.lower() for s in sigs)
        self.assertIn("breaking", summaries)
        self.assertTrue(any("deprecated" in s.summary.lower() for s in sigs))
        self.assertTrue(all(s.version == "3.0.0" for s in sigs))

    def test_no_signals_on_clean_notes(self):
        self.assertEqual(extract_signals("1.1.0", "- Added feature\n- Fixed bug"), [])

    def test_empty_body(self):
        self.assertEqual(extract_signals("1.0.0", ""), [])


if __name__ == "__main__":
    unittest.main()
