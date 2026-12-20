"""Figure 11 accounting, reference choices and reproducible ASERT vectors."""
import unittest

from simulator.advisor.__main__ import parser, plan_from_args
from simulator.advisor.asert_grid import _capacity_axis, capacity_levels
from simulator.advisor.capacity import analyze_load, cm_net
from simulator.advisor.market import Market
from simulator.advisor.model import Plan, recommend


MARKET = Market("ASERT", 100., 100., 60., 60., "asert", 1800.)
PLAN = Plan(100., 21.6, 0., steps=1)


class CapacityTests(unittest.TestCase):
    def test_original_reference_policies(self):
        # Recompute the two published pairs and the marginal policy with a
        # compact lattice around each. No figure files are needed at runtime.
        for lo, hi, effective, normalized in [(128.25, 128.50, 29.02130, .06012032),
                                               (117., 117.50, 19.94944, .05577492),
                                               (177.25, 179., 69.29980, .00006304)]:
            with self.subTest(entry=lo):
                result = recommend(MARKET, PLAN, (lo, hi, hi-lo), effective_budget=20)
                row = result["heatmap"][0]
                self.assertAlmostEqual(row["effective_mh"], effective, delta=.01)
                self.assertAlmostEqual(row["normalized_net"], normalized, delta=.00002)
                self.assertAlmostEqual(row["net_h"], row["normalized_net"] * 3600)
                self.assertAlmostEqual(row["net_h"], row["net_per_effective_mh_h"] * row["effective_mh"])
                self.assertAlmostEqual(row["gain_h"], row["net_h"] - row["cm_matched_net_h"])
                self.assertAlmostEqual(row["effective_mh"], 100 * row["on_min"] / row["cycle_min"])
                summary = result["capacity"][0]
                self.assertAlmostEqual(summary["cm_break_even_mh"], 200/3)
                self.assertAlmostEqual(summary["cm_break_even_total_mh"], 500/3)
                self.assertEqual(summary["network_limit_mh"], 200)
                self.assertAlmostEqual(summary["kappa"], 1.2)

    def test_rank_positive_pulses_with_average_constraint_and_start_cost(self):
        result = recommend(MARKET, Plan(200, 21.6, 0, start_cost=.1, steps=1),
                           (110, 145, 5), loads=[100], effective_budget=20)
        info, = result["capacity"]
        self.assertEqual(info["network_peak_mh"], 200)
        self.assertEqual(info["network_limit_mh"], 300)
        valid = [r for r in result["heatmap"] if r["net_h"] and r["net_h"] > 0]
        a, b, pm = result["capacity_choices"]
        self.assertEqual([a["role"], b["role"], pm["role"]], ["A", "B", "PM"])
        self.assertEqual(a["net_h"], max(r["net_h"] for r in valid))
        self.assertEqual(b["net_h"], max(r["net_h"] for r in valid if r["effective_mh"] <= 20))
        self.assertEqual(pm["effective_mh"], max(r["effective_mh"] for r in valid))
        self.assertAlmostEqual(info["pm_max_total_mh"], 100 + pm["effective_mh"])
        self.assertAlmostEqual(info["retained_pct"], 100 * b["net_h"] / a["net_h"])
        self.assertAlmostEqual(info["efficiency_change_pct"],
                               100 * (b["usd_per_million_hashes"] / a["usd_per_million_hashes"] - 1))
        self.assertGreater(b["loss_cycles"], 0)
        self.assertAlmostEqual(b["net_cycle"], b["net_h"] / b["starts_h"])
        self.assertIn("replay_half95", pm)

    def test_no_profitable_policy_and_zero_cost(self):
        for cost, expected in [(0., None), (100., 0.)]:
            summary, refs = analyze_load(MARKET, Plan(100, cost, 0),
                                         dict(mh=100., duty=1., net_h=0.), [], None)
            self.assertEqual(summary["cm_break_even_mh"], expected)
            self.assertIsNone(summary["pm_max_effective_mh"])
            self.assertEqual(summary["effective_budget_mh"], 20)
            self.assertEqual(refs, [])
        out = recommend(MARKET, PLAN, (115., 120., 5.), effective_budget=.001)
        self.assertEqual([r["role"] for r in out["capacity_choices"]], ["A", "PM"])
        self.assertIsNone(out["capacity"][0]["saved_pct"])

    def test_non_asert_continuous_rate_matches_simulated_baseline(self):
        m = Market("Pearl", 100., 100., 194., 100., "wtema", 604800.)
        baseline = dict(mh=80., gross_h=160., duty=1., net_h=72.)
        plan = Plan(80., 1., 5.)
        info, _ = analyze_load(m, plan, baseline, [], None)
        self.assertEqual(info["cm_basis"], "Simulated continuous block rate")
        self.assertAlmostEqual(cm_net(80., 100., info["cm_revenue_h"], 1.), 72.)
        self.assertEqual(info["cm_within_peak_mh"], 80.)

    def test_dense_sampling_options_and_bounds(self):
        import math
        args = parser().parse_args("--capacity 200 --capacity-step .25 --effective-budget 20".split())
        plan, _ = plan_from_args(args)
        self.assertEqual(plan.steps, 1)
        for peak, total in [(100, 79800), (200, 319600)]:
            levels = capacity_levels(100, peak, args.capacity_step)
            self.assertEqual(len(levels)*(len(levels)-1)//2, total)
            self.assertEqual(levels[-1], peak + 99.75)
            _, y, _, _ = _capacity_axis(levels, 100, math.log(2) / 30)
            self.assertEqual(len(y), 4002)
        for step in [0., -1., float("nan"), .01, 100.]:
            with self.assertRaises(ValueError):
                capacity_levels(100, 100, step)
        for budget in [0., -1., float("nan")]:
            with self.assertRaises(ValueError):
                recommend(MARKET, PLAN, effective_budget=budget)
        with self.assertRaisesRegex(ValueError, "capacity-step"):
            recommend(MARKET, PLAN, (110, 120, 1), capacity_step=1.)
        with self.assertRaisesRegex(ValueError, "ASERT"):
            recommend(Market("BTC", 100, 100, 600, 100, "bitcoin", 2016), PLAN, capacity_step=1.)
