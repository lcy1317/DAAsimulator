import csv
import json
import math
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import numpy as np

from simulator.advisor.__main__ import market_from_args, parser, plan_from_args
from simulator.advisor.charts import MISSING, heatmap_layers
from simulator.advisor.market import Market, bch_market, spot, work_from_bits
from simulator.advisor.model import Plan, break_even, evaluate, example_path, first_switch, recommend, window
from simulator.advisor.report import write_report
from simulator.daa import ASERTDAA, EMADAA


DEMO = Market("Demo", 100, 100, 60, 100, "asert", 1800)


class Inputs(unittest.TestCase):
    def test_custom_difficulty_units_and_cost(self):
        args = parser().parse_args(
            "--project custom --name foo --tau 60 --daa asert --half-life 1800 "
            "--background 90 --difficulty 3 --hashes-per-diff 2000000000 "
            "--subsidy 4 --tx-fee-coins 1 --usd-per-coin 20 "
            "--capacity 40 --watts-per-mh 100 --electricity-kwh 0.2 --rent 0.04 --pool-pct 2".split())
        market = market_from_args(args)
        plan, costs = plan_from_args(args)
        self.assertEqual(market.current, 100)
        self.assertEqual(market.reward, 100)
        self.assertAlmostEqual(plan.cost, .06)
        self.assertAlmostEqual(costs["energy_per_mh_h"], .02)

    def test_no_double_count_or_silent_real_defaults(self):
        for inputs in ("--reward-usd 100 --tx-fee-coins 0.01 --usd-per-coin 22 --subsidy 4",
                       "--difficulty 1", "--current nan", "--project bch --background 100"):
            with self.assertRaises(ValueError):
                market_from_args(parser().parse_args(inputs.split()))
        for inputs in ("--unit-cost 1 --rent 1", "--watts-per-mh 30", "--pool-pct 100",
                       "--project bch --capacity 50", "--project bch --pool-pct 0 --capacity 10"):
            with self.assertRaises(ValueError):
                plan_from_args(parser().parse_args(inputs.split()))

    def test_bch_and_restored_snapshot(self):
        def feed(url):
            if url.endswith("/stats"):
                return {"data": {"best_block_height": 900001, "hashrate_24h": "5000000000000"}}
            if "blocks?" in url:
                return {"data": [dict(id=900001-i, time="2026-01-01 00:00:00",
                                      generation=312500000, fee_total=10000*i,
                                      reward=312500000+10000*i, difficulty=1, bits=0x1D00FFFF)
                                 for i in range(24)]}
            return {"data": {"amount": "250", "base": "BCH", "currency": "USD"}}
        m = bch_market(feed, lambda: datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc))
        self.assertEqual(m.background, 5e6)
        self.assertAlmostEqual(m.current, work_from_bits(0x1D00FFFF) / 600e6)
        self.assertAlmostEqual(m.reward, (3.125 + .00115) * 250)
        with self.assertRaisesRegex(ValueError, "stale"):
            bch_market(feed, lambda: datetime(2026, 1, 2, tzinfo=timezone.utc))
        with self.assertRaises(ValueError):
            spot("BTC", feed)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market.json"
            path.write_text(json.dumps(vars(m)), encoding="utf8")
            with patch("simulator.advisor.__main__.bch_market", side_effect=AssertionError):
                self.assertEqual(market_from_args(parser().parse_args(["--snapshot", str(path)])), m)

    def test_compact_target_rejects_bad_values(self):
        for bits in (0, -1, 0x1D80FFFF, 0x2300FFFF):
            with self.assertRaises(ValueError):
                work_from_bits(bits)


class Advisor(unittest.TestCase):
    def test_batch_matches_existing_daa(self):
        times = np.array([0., 2., 61., 170., 600., 1000.])
        for daa in (ASERTDAA(1800), EMADAA(30)):
            expected = [daa.next_difficulty(6100., t, 60.) for t in times]
            np.testing.assert_allclose(daa.next_difficulties(6100., times, 60.), expected)

    def test_continuous_reference(self):
        p = Plan(100, 36, 2, start_cost=15)
        row, = evaluate(DEMO, p, [(100., 0., 0.)], paths=4, warmup=40, blocks=50, stream=7)
        self.assertAlmostEqual(row["gross_h"], 3000.)
        self.assertAlmostEqual(row["pool_h"], 60.)
        self.assertAlmostEqual(row["net_h"], -660.)
        self.assertAlmostEqual(row["startup_h"], 0.)
        self.assertAlmostEqual(break_even(DEMO, p), 60 * 98 / 36)

    def test_window_deadline_and_no_reward_after_it(self):
        # A mock block interval longer than the window incurs cost but earns no reward.
        p = Plan(10, 5, 3, start_cost=8, minutes=1)
        with patch("simulator.advisor.model.np.random.default_rng") as rng:
            rng.return_value.standard_exponential.return_value = np.full((5, 1), 10.)
            row, = window(DEMO, p, [10.], paths=5)
        self.assertEqual(row["gross"], 0)
        self.assertAlmostEqual(row["net"], -8 - 50 / 60)
        self.assertAlmostEqual(row["minutes"], 1)
        self.assertAlmostEqual(row["net_per_mh_h"], row["net"] * 6)

    def test_no_mining_when_cost_is_excessive(self):
        plan = Plan(60, 1000, 2, steps=1)
        r = recommend(DEMO, plan)
        self.assertIsNone(r["short"])
        self.assertIsNone(r["long"])
        self.assertEqual(r["window"][0]["minutes"], 0)
        self.assertIsNone(r["first_switch"])
        self.assertTrue(all(x["added_mh"] == 0 for x in example_path(DEMO, plan, r["long"])))

    def test_startup_overrides_positive_spot_net(self):
        plan = Plan(30, 36, 2, start_cost=5000, steps=1)
        r = recommend(DEMO, plan)
        self.assertGreater(r["spot_gross_per_mh_h"] * plan.keep, plan.cost)
        self.assertIsNone(r["short"])
        self.assertEqual(r["long"]["mode"], "always")
        self.assertTrue(all(x["added_mh"] == 30 for x in example_path(DEMO, plan, r["long"])))
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            write_report(out, dict(r, mode="demo"))
            self.assertIn("Stay idle for this window", (out / "report.html").read_text(encoding="utf8"))

    def test_heatmap_missing_and_negative_cells(self):
        for net in (None, -1.5, 0.):
            layers, index = heatmap_layers(dict(
                long=None, by_load=[dict(mh=10., always_net_h=-3.)],
                heatmap=[dict(mh=10., entry=60., exit=80., net_h=net)]))
            cell = layers[index]["cells"][0]
            self.assertFalse(cell["mark"])
            self.assertEqual(cell["fill"] == MISSING, net is None)
            self.assertEqual(len(layers[index]["top"]), int(net is not None))

    def test_heatmap_uses_model_values_and_scaled_labels(self):
        rows = [dict(mh=25., entry=4e12, exit=4e12 + i*1e10, net_h=n)
                for i, n in enumerate([100., 99., 98.99, -20., None], 1)]
        layers, index = heatmap_layers(dict(long=None, by_load=[dict(mh=25., always_net_h=-4.)],
                                           heatmap=rows))
        self.assertEqual(layers[index]["unit"], "EH/s")
        self.assertEqual(layers[index]["labels"][:2], ["4", "4.01"])
        self.assertEqual([r["mark"] for r in layers[index]["cells"]], ["★", "●", "", "", ""])

    def test_cold_start_switches_and_hysteresis(self):
        plan = Plan(100, 36, 2)
        policy = dict(mode="pulse", mh=100., entry=125., exit=130.)
        for current, active in [(100, True), (125, False), (127, False), (130, False)]:
            market = Market("Demo", 100, current, 60, 100, "asert", 1800)
            first = first_switch(market, plan, policy, paths=32)
            self.assertEqual(first["active"], active)
            self.assertEqual(first["censored"], 0)
            self.assertGreater(first["mean_minutes"], 0)
            trace = example_path(market, plan, policy)
            self.assertEqual(trace[0]["added_mh"], 100 * active)
            for prev, step in zip(trace, trace[1:]):
                self.assertGreater(step["minute"], prev["minute"])
                expected = step["eq_mh"] < (130 if prev["added_mh"] else 125)
                self.assertEqual(step["added_mh"], 100 * expected)

    def test_operator_fee_is_charged_at_each_restart(self):
        args = dict(candidates=[(90., 120., 135.)], paths=10, warmup=500, blocks=1000, stream=3)
        row, = evaluate(DEMO, Plan(90, 24, 2), **args)
        extra, = evaluate(DEMO, Plan(90, 24, 2, start_cost=5), **args)
        self.assertAlmostEqual(row["net_h"] - extra["net_h"], row["starts_h"] * 5)
        self.assertAlmostEqual(row["on_min"] + row["wait_min"], 60 / row["starts_h"])
        self.assertEqual(row, evaluate(DEMO, Plan(90, 24, 2), **args)[0])

    def test_output_and_solver_agree_on_profitable_case(self):
        r = recommend(DEMO, Plan(100, 36, 2, steps=2))
        long = r["long"]
        self.assertEqual(long["mode"], "pulse")
        self.assertLess(long["entry"], long["exit"])
        self.assertTrue(0 < long["duty"] < 1)
        self.assertLess(abs(r["asert_check"]["net_h_960"] - long["net_h"]), 3 * long["half95"])
        self.assertAlmostEqual(long["net_h"], long["gross_h"] - long["pool_h"] -
                               long["running_h"] - long["startup_h"])
        self.assertAlmostEqual(long["net_per_mh_h"] * long["mh"], long["net_h"])
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            r.update(mode="demo", cost_inputs={})
            write_report(out, r)
            self.assertEqual(json.loads((out / "summary.json").read_text(encoding="utf8")), r)
            self.assertTrue((out / "strategy.png").read_bytes().startswith(b"\x89PNG"))
            self.assertTrue((out / "schedule.png").read_bytes().startswith(b"\x89PNG"))
            self.assertTrue((out / "heatmap.png").read_bytes().startswith(b"\x89PNG"))
            html = (out / "report.html").read_text(encoding="utf8")
            self.assertEqual(html.count("data:image/png;base64,"), 3)
            self.assertIn('<html lang="en">', html)
            self.assertNotRegex(html, r"[\u4e00-\u9fff]")
            self.assertIn("Restart and exit thresholds", html)
            data = json.loads(html.split('id="grid-data">')[1].split("</script>")[0])
            self.assertEqual(len(data["layers"]), 2)
            best = data["layers"][data["default"]]["top"][0]
            for key in ("mh", "entry", "exit", "net_h", "half95", "starts_h"):
                self.assertEqual(best[key], long[key])
            with (out / "heatmap.csv").open(encoding="utf-8-sig", newline="") as f:
                csv_rows = list(csv.DictReader(f))
            self.assertEqual(len(csv_rows) + 2, r["sampling"]["grid_points"])
            self.assertTrue(all(float(x["entry"]) < float(x["exit"]) for x in csv_rows))
            self.assertEqual(sum(bool(x["net_h"]) for x in csv_rows) + 2, r["sampling"]["eligible"])
            self.assertEqual(max(float(x["net_h"]) for x in csv_rows if x["net_h"]), long["net_h"])
            self.assertTrue((out / "schedule.csv").read_text(encoding="utf-8-sig").startswith("minute,eq_mh,added_mh"))
            self.assertEqual(len((out / "by_load.csv").read_text(encoding="utf-8-sig").splitlines()), 3)

    def test_ema_and_zero_cost(self):
        m = Market("Example EMA", 100, 112, 60, 20, "ema", 18)
        r = recommend(m, Plan(100, 0, 0, minutes=10, steps=1))
        self.assertIsNone(r["break_even"])
        self.assertIsNone(r["asert_check"])
        self.assertAlmostEqual(r["short"]["minutes"], 10)
        self.assertTrue(math.isfinite(r["long"]["net_h"]))
