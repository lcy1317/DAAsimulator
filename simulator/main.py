from __future__ import annotations

import argparse
import os

from .daa import SUPPORTED_DAA_NAMES, make_daa
from .pulse import PulseMiningSimulator, PulseScenario, trace_records_as_dicts


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="simulator", description="Pulse mining simulator")
    parser.add_argument("--daa", choices=SUPPORTED_DAA_NAMES, default="asert")
    parser.add_argument("--tau", type=float, default=60.0)
    parser.add_argument("--asert-half-life", type=float, default=1800.0)
    parser.add_argument("--epoch-window", type=int, default=2016)
    parser.add_argument("--lwma-window", type=int, default=70)
    parser.add_argument("--lwma-adjust", type=float, default=0.998)
    parser.add_argument("--lwma-min-lwma-divisor", type=float, default=20.0)
    parser.add_argument("--lwma-min-solvetime-factor", type=float, default=-7.0)
    parser.add_argument("--lwma-max-solvetime-factor", type=float, default=7.0)
    parser.add_argument("--ema-window", type=float, default=10.0)
    parser.add_argument("--ema-min-factor", type=float, default=1e-6)
    parser.add_argument("--ema-max-factor", type=float, default=1e6)
    parser.add_argument("--ema-min-solvetime-factor", type=float, default=0.0)
    parser.add_argument("--ema-max-solvetime-factor", type=float, default=10.0)
    parser.add_argument("--digishield-averaging-window", type=int, default=17)
    parser.add_argument("--digishield-damping-factor", type=float, default=4.0)
    parser.add_argument("--digishield-max-adjust-up", type=float, default=0.16)
    parser.add_argument("--digishield-max-adjust-down", type=float, default=0.32)
    parser.add_argument("--h-net", type=float, default=100.0)
    parser.add_argument("--h-csp", type=float, default=100.0)
    parser.add_argument("--entry-eq-hash", type=float, default=100.0)
    parser.add_argument("--exit-eq-hash", type=float, default=150.0)
    parser.add_argument("--reentry-eq-hash", type=float, default=None)
    parser.add_argument("--cost-multiplier", type=float, default=1.0)
    parser.add_argument("--reps", type=int, default=1000)
    parser.add_argument("--blocks", type=int, default=50000, help="Continuous blocks to simulate in each run")
    parser.add_argument("--seed", type=int, default=12345)
    parser.add_argument("--trace-limit", type=int, default=300)
    parser.add_argument(
        "--trace-all-reps",
        action="store_true",
        help="Record block-level traces for every repetition instead of only the first repetition.",
    )
    parser.add_argument("--no-progress", action="store_true")
    parser.add_argument("-j", "--jobs", type=int, default=None, help="Number of parallel processes, default to CPU count")
    parser.add_argument("--csv", action="store_true")
    parser.add_argument("--output-dir", type=str, default="simulator_results")
    return parser


def _make_daa(args):
    return make_daa(
        args.daa,
        asert_half_life=args.asert_half_life,
        epoch_window=args.epoch_window,
        lwma_window=args.lwma_window,
        lwma_adjust=args.lwma_adjust,
        lwma_min_lwma_divisor=args.lwma_min_lwma_divisor,
        lwma_min_solvetime_factor=args.lwma_min_solvetime_factor,
        lwma_max_solvetime_factor=args.lwma_max_solvetime_factor,
        ema_window=args.ema_window,
        ema_min_factor=args.ema_min_factor,
        ema_max_factor=args.ema_max_factor,
        ema_min_solvetime_factor=args.ema_min_solvetime_factor,
        ema_max_solvetime_factor=args.ema_max_solvetime_factor,
        digishield_averaging_window=args.digishield_averaging_window,
        digishield_damping_factor=args.digishield_damping_factor,
        digishield_max_adjust_up=args.digishield_max_adjust_up,
        digishield_max_adjust_down=args.digishield_max_adjust_down,
    )


def main() -> None:
    args = build_parser().parse_args()
    scenario = PulseScenario(
        h_net=args.h_net,
        h_csp=args.h_csp,
        tau=args.tau,
        entry_eq_hash=args.entry_eq_hash,
        exit_eq_hash=args.exit_eq_hash,
        reentry_eq_hash=args.reentry_eq_hash,
        cost_multiplier=args.cost_multiplier,
        repetitions=args.reps,
        blocks_per_run=args.blocks,
        base_seed=args.seed,
    )
    simulator = PulseMiningSimulator(scenario, _make_daa(args))
    summary, records = simulator.run_many(
        trace_limit=args.trace_limit,
        trace_all_repetitions=args.trace_all_reps,
        show_progress=not args.no_progress,
        progress_label="simulator",
        num_processes=args.jobs,
    )

    print("\n=== Scenario ===")
    for key, value in simulator.scenario_report().items():
        print(f"{key}: {value}")

    print("\n=== Summary ===")
    for metric, stats in summary.metrics.items():
        print(f"{metric}: mean={stats.mean}, std={stats.std}, ci95=[{stats.ci95_low}, {stats.ci95_high}]")
    print(f"cycle_completion_rate: {summary.completion_rate}")

    if args.csv:
        import pandas as pd

        output_dir = args.output_dir
        if not os.path.isabs(output_dir):
            output_dir = os.path.join(os.path.dirname(__file__), "results", output_dir)
        os.makedirs(output_dir, exist_ok=True)
        pd.DataFrame.from_records([record.as_dict() for record in records]).to_csv(
            os.path.join(output_dir, "pulse_cycle_per_run.csv"),
            index=False,
        )
        trace_rows = trace_records_as_dicts(records)
        if trace_rows:
            pd.DataFrame.from_records(trace_rows).to_csv(
                os.path.join(output_dir, "pulse_cycle_trace.csv"),
                index=False,
            )
        print(f"\nSaved outputs to: {os.path.abspath(output_dir)}")


if __name__ == "__main__":
    main()
