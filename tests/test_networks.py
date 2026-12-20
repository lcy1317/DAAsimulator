"""Independent retarget vectors, CLI selection and batch-path regression checks."""
from dataclasses import asdict
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np

from simulator import (
    BitcoinDAA, CryptoreDAA, EpochDAA, MoneroDAA, NETWORKS, QPoWDAA,
    WTEMADAA, get_network, make_daa,
)
from simulator.advisor.__main__ import market_from_args, parser, plan_from_args
from simulator.advisor.market import Market
from simulator.advisor.model import Plan, adjustment, evaluate, grid, recommend
from simulator.advisor.steps import advance
from simulator.main import _make_daa, build_parser
from simulator.networks import RULES, rule_from_args


class RuleTests(unittest.TestCase):
    def test_bitcoin_uses_first_and_last_timestamp_each_period(self):
        btc = BitcoinDAA()
        d = 60000.
        btc.reset(d)
        for first_interval in [1., 5e8]:
            self.assertEqual(btc.next_difficulty(d, first_interval, 600), d)
            for _ in range(2014):
                self.assertEqual(btc.next_difficulty(d, 600, 600), d)
            updated = btc.next_difficulty(d, 600, 600)
            self.assertAlmostEqual(updated, d * 2016 / 2015)
            d = updated
        legacy = EpochDAA()
        for _ in range(2016):
            self.assertEqual(legacy.next_difficulty(d, 600., 600), d)
        for dt, change in [(0., 4), (5000., .25)]:
            for _ in range(2016):
                value = btc.next_difficulty(100., dt, 600)
            self.assertEqual(value, 100 * change)

    def test_epoch_batch_accounts_for_first_block_but_omits_it_from_retarget(self):
        rng = Mock()
        rng.standard_gamma.return_value = np.array([[2015.]])
        rng.standard_exponential.return_value = np.array([[50.]])
        elapsed, implied = advance(BitcoinDAA(), rng, np.array([[100.]]), 100., 600., 2016)
        self.assertEqual(elapsed.item(), 2065 * 600)
        self.assertAlmostEqual(implied.item(), 100 * 2016 / 2015)
        rng.standard_gamma.assert_called_once_with(2015, (1, 1))

    def test_monero_matches_timestamp_and_cumulative_work_reference(self):
        rule = MoneroDAA()
        rule.reset(12.)
        # Build full history independently of the implementation's moving sums.
        seconds = [120 * i for i in range(735)]
        work = [12_000_000 * i for i in range(735)]
        for i in range(1500):
            dt, raw = 19 + i % 177, 13_000_000 + 97 * i
            seconds.append(seconds[-1] + dt)
            work.append(work[-1] + raw)
            stamps = sorted(seconds[-735:][:720])[60:-60]
            cumulative = work[-735:][:720][60:-60]
            delta = stamps[-1] - stamps[0]
            expected = ((cumulative[-1] - cumulative[0]) * 120 + delta - 1) // delta
            self.assertAlmostEqual(rule.next_difficulty(raw / 1e6, dt, 120), expected / 1e6, places=6)
        rule.reset(12.)
        values = [rule.next_difficulty(12., 240 if i == 0 else 120, 120) for i in range(675)]
        self.assertEqual(values[:75], [12.] * 75)
        self.assertAlmostEqual(values[75], 12 * 599 / 600)
        self.assertEqual(values[673], values[75])
        self.assertEqual(values[674], 12.)

    def test_pearl_wtema_is_reciprocal_and_does_not_clip_long_intervals(self):
        daa = WTEMADAA()
        self.assertEqual(daa.next_difficulty(100, 194, 194), 100)
        self.assertEqual(daa.next_difficulty(100, 604994, 194), 50)
        self.assertAlmostEqual(daa.next_difficulty(100, 94, 194), 100 * 604800 / 604700)

    def test_quantus_and_cryptore_buckets_minimum_and_uncles(self):
        for rule, tau, seconds, floor in [(QPoWDAA(), 12, 10, 131072),
                                          (CryptoreDAA(), 7, 5, 8192)]:
            raw = 2_048_123  # truncated increment is exactly 1000
            for interval, multiplier in [(0., 1), (seconds - .001, 1), (seconds, 0),
                                         (2 * seconds, -1), (1000 * seconds, -99)]:
                value = rule.next_difficulty(raw / 1e6, interval, tau)
                self.assertEqual(value, (raw + 1000 * multiplier) / 1e6)
            self.assertEqual(rule.next_difficulty(floor / 1e6, 60, tau), floor / 1e6)
            self.assertAlmostEqual(rule.threshold_scale(tau), seconds / (tau * math.log(2)))
        self.assertEqual(CryptoreDAA(True).next_difficulty(2.048, 5, 7), 2.049)
        self.assertEqual(QPoWDAA().next_difficulty(2.048, 0, .6), 2.048)

    def test_kryvon_and_bitcoin_cash_local_anchor(self):
        for key, tau, half in [("kryvon", 60, 1800), ("bch", 600, 172800)]:
            network = get_network(key)
            self.assertEqual((network.tau, network.parameter), (tau, half))
            rule = network.build()
            self.assertEqual(rule.next_difficulty(42, tau + half, tau), 21)

    def test_vector_matches_independent_paths_and_resets(self):
        for name in RULES:
            with self.subTest(name=name):
                steps = {"monero": 810, "bitcoin": 4032, "epoch": 4032}.get(name, 100)
                rng = np.random.default_rng(1337)
                intervals = rng.uniform(20, 110, (steps, 2))
                d = np.full(2, 6000.)
                vector = make_daa(name)
                scalar = [make_daa(name) for _ in d]
                expected = d.copy()
                for dt in intervals:
                    d = vector.next_difficulties(d, dt, 60.)
                    expected = np.array([r.next_difficulty(w, t, 60.)
                                         for r, w, t in zip(scalar, expected, dt)])
                np.testing.assert_allclose(d, expected, rtol=1e-10)
                vector.reset(6000.)
                initial = np.full(2, 6000.)
                np.testing.assert_allclose(vector.next_difficulties(initial, intervals[0], 60.),
                                           make_daa(name).next_difficulties(initial, intervals[0], 60.))


ECONOMICS = ("--background 100 --current 100 --reward-usd 100 --capacity 80 "
             "--pool-pct 2 --unit-cost 3 --steps 1").split()


class NetworkTests(unittest.TestCase):
    def test_presets_are_shared_and_offline(self):
        expected = {"quantus": ("qpow", 12), "pearl": ("wtema", 194), "bitcoin": ("bitcoin", 600),
                    "monero": ("monero", 120), "kryvon": ("asert", 60), "xcb": ("cryptore", 7),
                    "bch": ("asert", 600)}
        self.assertTrue(expected.keys() <= NETWORKS.keys())
        with patch("simulator.advisor.__main__.bch_market", side_effect=AssertionError):
            for name, pair in expected.items():
                with self.subTest(network=name):
                    opts = ["--network", name]
                    cli = build_parser().parse_args(opts)
                    self.assertEqual((_make_daa(cli).name, rule_from_args(cli).tau), pair)
                    args = parser().parse_args(opts + ECONOMICS)
                    market, (plan, _) = market_from_args(args), plan_from_args(args)
                    self.assertEqual((adjustment(market).name, market.tau), pair)
                    self.assertEqual(market.source["network"], name)
                    self.assertTrue(market.source["protocol_url"].startswith("https://"))
                    rows = evaluate(market, plan, [(40., 0., 0.)], paths=4,
                                    warmup=20, blocks=100, stream=3)
                    self.assertTrue(math.isfinite(rows[0]["net_h"]))

    def test_aliases_and_custom_parameters(self):
        for alias, name in [("BTC", "bitcoin"), ("XMR", "monero"), ("core", "xcb"),
                            ("Quantus Network", "quantus"), ("Pearl Network", "pearl")]:
            self.assertIs(get_network(alias), get_network(name))
        opts = build_parser().parse_args("--daa wtema --tau 100 --wtema-half-life 8000".split())
        self.assertEqual(_make_daa(opts).half_life, 8000)
        for flags, algorithm in [([], "asert"), (["--daa", "lwma-v2"], "lwma")]:
            self.assertEqual(_make_daa(build_parser().parse_args(flags)).name, algorithm)
        args = parser().parse_args("--network xcb --xcb-parent-uncles".split() + ECONOMICS)
        self.assertTrue(adjustment(market_from_args(args)).parent_uncles)

    def test_preset_rejects_conflicts_and_missing_market_fields(self):
        for flags in ["--network btc --tau 60", "--network pearl --daa ema",
                      "--network pearl --ema-window 10", "--network btc --xcb-parent-uncles",
                      "--network xmr --half-life 1800", "--daa wtema --wtema-half-life 60"]:
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                _make_daa(build_parser().parse_args(flags.split()))
            with self.assertRaises(ValueError):
                market_from_args(parser().parse_args(flags.split() + ECONOMICS))
        with self.assertRaises(ValueError):
            _make_daa(build_parser().parse_args("--network bch --lwma-adjust .9".split()))
        for f in [plan_from_args, market_from_args]:
            with self.assertRaises(ValueError):
                f(parser().parse_args(["--network", "btc"]))
        with self.assertRaises(ValueError):
            market_from_args(parser().parse_args(["--project", "bch", "--network", "btc"]))
        with self.assertRaises(ValueError):
            get_network("unknown")

    def test_saved_presets_replay_without_a_feed(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "market.json"
            for name in NETWORKS:
                m = market_from_args(parser().parse_args(["--network", name] + ECONOMICS))
                path.write_text(json.dumps(asdict(m)), encoding="utf-8")
                replay = market_from_args(parser().parse_args(["--snapshot", str(path)]))
                self.assertEqual(replay, m)
                with self.assertRaises(ValueError):
                    Market(**{**asdict(m), "tau": 999})
            with self.assertRaises(ValueError):
                market_from_args(parser().parse_args(["--snapshot", str(path), "--network", "bch"]))

    def test_search_centers_on_implied_hash_rate_for_quantus(self):
        m = market_from_args(parser().parse_args(["--network", "quantus"] + ECONOMICS))
        levels = {entry for _, entry, _ in grid(m, [1.]) if entry}
        self.assertTrue(any(abs(x - 120.22459) < .0001 for x in levels))
        with self.assertRaisesRegex(ValueError, "ASERT"):
            recommend(m, Plan(10, 1, 1), (100, 110, 1))

    def test_bitcoin_advisor_uses_complete_periods(self):
        args = parser().parse_args(["--network", "btc"] + ECONOMICS)
        result = recommend(market_from_args(args), plan_from_args(args)[0])
        self.assertEqual(result["sampling"]["final_blocks"] % 2016, 0)
        self.assertTrue(result["recommendations"])
        self.assertIsNone(result["asert_check"])
        self.assertGreater(result["recommendations"][0]["loss_cycles"], 0)


if __name__ == "__main__":
    unittest.main()
