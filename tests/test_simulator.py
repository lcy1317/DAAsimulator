import unittest

import numpy as np

from simulator import (
    ASERTDAA, DAA, PulseMiningSimulator, PulseScenario,
    SUPPORTED_DAA_NAMES, make_daa, threshold_strategy,
)
from strategysim import theory


class FixedDifficulty(DAA):
    name = "fixed"

    def reset(self, initial_difficulty):
        self.initial = initial_difficulty

    def next_difficulty(self, difficulty, block_interval, tau):
        return self.initial


def two_on_one_off(scenario, active, eq_hash, blocks, elapsed):
    return blocks % 3 != 2


class SimulatorTests(unittest.TestCase):
    def test_switch_boundaries(self):
        cfg = PulseScenario(reentry_eq_hash=115)
        self.assertFalse(threshold_strategy(cfg, True, 150, 1, 60))
        self.assertTrue(threshold_strategy(cfg, True, 149.9, 1, 60))
        self.assertFalse(threshold_strategy(cfg, False, 115, 2, 120))
        self.assertTrue(threshold_strategy(cfg, False, 114.9, 2, 120))

    def test_custom_plugins_and_incomplete_tail(self):
        cfg = PulseScenario(blocks_per_run=8)
        sim = PulseMiningSimulator(cfg, FixedDifficulty(), strategy=two_on_one_off)
        run = sim.run_one(5, trace_limit=8)
        self.assertEqual([p.active for p in run.trace], [True, True, False] * 2 + [True, True])
        self.assertEqual(run.completed_cycles, 2)
        self.assertEqual(run.total_active_blocks, 4)
        self.assertEqual(run.total_idle_blocks, 2)
        self.assertAlmostEqual(run.cycle_time * 2, run.trace[5].end_time)
        self.assertEqual(run.total_active_reward, sum(p.csp_reward for p in run.trace[:6]))
        self.assertGreater(run.simulated_time, 2 * run.cycle_time)

    def test_daa_reset_between_runs(self):
        for name in SUPPORTED_DAA_NAMES:
            with self.subTest(daa=name):
                sim = PulseMiningSimulator(PulseScenario(blocks_per_run=80), make_daa(name, epoch_window=8))
                first = sim.run_one(123, trace_limit=80)
                second = sim.run_one(123, trace_limit=80)
                self.assertEqual(first.trace, second.trace)
                self.assertTrue(all(p.difficulty_after > 0 for p in first.trace))

    def test_parallel_reproducibility(self):
        cfg = PulseScenario(repetitions=4, blocks_per_run=1200)
        sim = PulseMiningSimulator(cfg, ASERTDAA())
        serial = sim.run_many(num_processes=1, show_progress=False)
        parallel = sim.run_many(num_processes=2, show_progress=False)
        self.assertEqual(serial, parallel)

    def test_trace_does_not_change_accounting(self):
        sim = PulseMiningSimulator(PulseScenario(blocks_per_run=1000), ASERTDAA())
        sampled = sim.run_one(42, trace_limit=30)
        self.assertEqual(len(sampled.trace), 30)
        self.assertGreater(sampled.completed_cycles, 0)
        self.assertEqual(sampled.as_dict(), sim.run_one(42).as_dict())


class TheoryTests(unittest.TestCase):
    def test_vectorized_cdf_and_transition_mass(self):
        cfg = theory.AsertPulseTheoryConfig()
        grid = theory.AsertDiscreteApproxConfig(120, 140)
        a, x, aa, g, _ = theory._active_transition_matrix(cfg, grid)
        b, y, bb, reentry, _, bins = theory._idle_waiting_matrix(cfg, grid)
        ab = theory._active_to_idle_matrix(cfg, a, y, g, bins)
        ba = theory._idle_to_active_matrix(cfg, b, x, reentry)
        np.testing.assert_allclose(aa.sum(1) + ab.sum(1), 1, rtol=1e-13)
        np.testing.assert_allclose(bb.sum(1) + ba.sum(1), 1, rtol=1e-13)
        for nodes, edges, rate in ((a, x, g), (b, y, 1.0)):
            scalar = [[theory.asert_transition_cdf(z, u, rate, cfg.tau, cfg.tau_half)
                       for z in edges] for u in nodes]
            np.testing.assert_allclose(theory._edge_cdf(cfg, nodes, edges, rate), scalar, atol=1e-14)

    def test_unreachable_exit_is_reported(self):
        cfg = theory.AsertPulseTheoryConfig(h_csp=300, exit_eq_hash=385)
        with self.assertRaises(theory.UnreachableExitError):
            theory.discrete_cycle_report(cfg, theory.AsertDiscreteApproxConfig(120, 120))
        report = theory.discrete_cycle_report(cfg, theory.AsertDiscreteApproxConfig(240, 240))
        self.assertGreater(report["idle_blocks"], 0)

    def test_zero_cost_profit_equals_expected_reward(self):
        report = theory.discrete_profit_rate_report(
            theory.AsertPulseTheoryConfig(), theory.AsertDiscreteApproxConfig(150, 150),
            normalized_cost=0.0, reward_per_block=2.5,
        )
        expected = 2.5 * report["active_blocks"]
        self.assertAlmostEqual(report["active_profit"], expected)
        self.assertAlmostEqual(report["profit_rate_per_second"], expected / report["cycle_time_seconds"])


if __name__ == "__main__":
    unittest.main()
