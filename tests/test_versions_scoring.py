import unittest

from infra_upgrade_planner.models import BreakingSignal, RiskBand
from infra_upgrade_planner import scoring
from infra_upgrade_planner import versions as V


class VersionTests(unittest.TestCase):
    def test_normalize_strips_prefixes(self):
        self.assertEqual(V.normalize("v1.2.3"), "1.2.3")
        self.assertEqual(V.normalize("release-2.0.0"), "2.0.0")
        self.assertEqual(V.normalize("  7.0  "), "7.0")

    def test_delta_major(self):
        d = V.delta("2.8.4", "3.0.0")
        self.assertTrue(d.is_upgrade)
        self.assertEqual(d.major, 1)
        self.assertEqual(d.minor, 0)

    def test_delta_minor_only(self):
        d = V.delta("1.27", "1.30")
        self.assertEqual(d.major, 0)
        self.assertEqual(d.minor, 3)

    def test_delta_no_upgrade(self):
        self.assertFalse(V.delta("2.0.0", "2.0.0").is_upgrade)
        self.assertFalse(V.delta("2.1.0", "2.0.0").is_upgrade)

    def test_delta_uncomparable(self):
        d = V.delta("garbage", "also-bad")
        self.assertFalse(d.comparable)

    def test_pick_latest_ignores_prereleases(self):
        self.assertEqual(
            V.pick_latest(["1.0.0", "2.0.0-rc1", "1.9.0"]), "1.9.0"
        )
        self.assertEqual(
            V.pick_latest(["1.0.0", "2.0.0-rc1"], stable_only=False), "2.0.0-rc1"
        )

    def test_count_newer(self):
        self.assertEqual(V.count_newer("1.0.0", ["1.0.0", "1.1.0", "2.0.0"]), 2)


class ScoringTests(unittest.TestCase):
    def test_no_upgrade_is_zero(self):
        d = V.delta("1.0.0", "1.0.0")
        s = scoring.score_upgrade("github", "argocd", d, 0)
        self.assertEqual(s.breaking, 0.0)
        self.assertEqual(s.downtime, 0.0)
        self.assertEqual(s.band, RiskBand.NONE)

    def test_major_bump_scores_breaking(self):
        d = V.delta("2.8.4", "3.0.0")
        b, _ = scoring.breaking_score("github", d)
        self.assertGreaterEqual(b, 4.0)

    def test_rds_major_flag_floors_breaking(self):
        d = V.delta("14.7", "14.10")  # minor numerically, but provider says major
        b, _ = scoring.breaking_score("rds", d, provider_is_major=True)
        self.assertGreaterEqual(b, 6.0)

    def test_eks_minors_add_breaking(self):
        d = V.delta("1.27", "1.30")
        b, _ = scoring.breaking_score("eks", d)
        self.assertGreater(b, 5.0)  # 3 minors * 2.5

    def test_signals_add_breaking(self):
        d = V.delta("1.0.0", "1.1.0")  # minor, no major contribution
        sigs = [BreakingSignal("1.1.0", x) for x in ("a", "b", "c")]
        b, _ = scoring.breaking_score("github", d, signals=sigs)
        self.assertGreater(b, 0.0)

    def test_rds_multi_az_lowers_downtime(self):
        d = V.delta("14.7", "15.0")
        single, _ = scoring.downtime_score("rds", "prod-db", d, provider_is_major=True, options={})
        multi, _ = scoring.downtime_score(
            "rds", "prod-db", d, provider_is_major=True, options={"multi_az": True}
        )
        self.assertLess(multi, single)

    def test_argocd_downtime_low(self):
        d = V.delta("2.8.0", "2.9.0")
        score, _ = scoring.downtime_score("github", "argocd", d)
        self.assertLessEqual(score, 2.0)

    def test_risk_band_thresholds(self):
        self.assertEqual(scoring.risk_band(8, 8, True)[0], RiskBand.CRITICAL)
        self.assertEqual(scoring.risk_band(6, 5, True)[0], RiskBand.HIGH)
        self.assertEqual(scoring.risk_band(3, 3, True)[0], RiskBand.MEDIUM)
        self.assertEqual(scoring.risk_band(1, 1, True)[0], RiskBand.LOW)
        self.assertEqual(scoring.risk_band(9, 9, False)[0], RiskBand.NONE)


if __name__ == "__main__":
    unittest.main()
