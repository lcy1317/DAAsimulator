from __future__ import annotations

import argparse
import os

from .networks import add_rule_arguments, describe, rule_from_args
from .pulse import PulseMiningSimulator, PulseScenario, trace_records_as_dicts


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="simulator", description="Pulse mining simulator",
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    add_rule_arguments(parser)
    for name in ("lwma-adjust", "lwma-min-lwma-divisor", "lwma-min-solvetime-factor",
                 "lwma-max-solvetime-factor", "ema-min-factor", "ema-max-factor",
                 "ema-min-solvetime-factor", "ema-max-solvetime-factor",
                 "digishield-damping-factor", "digishield-max-adjust-up", "digishield-max-adjust-down"):
        parser.add_argument("--" + name, type=float)
    parser.add_argument("--h-net", type=float, default=100.0)
    parser.add_argument("--h-csp", type=float, default=100.0)
    parser.add_argument("--entry-eq-hash", type=float, help="Starting implied MH/s, also default re-entry")
    parser.add_argument("--exit-eq-hash", type=float, help="Stop at or above this implied MH/s")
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
    parser.add_argument("--output-dir", help="CSV directory, relative to simulator/results or absolute")
    return parser


def _make_daa(args, rule=None):
    rule = rule or rule_from_args(args)
    options = {}
    for name, value in vars(args).items():
        if value is None or not name.startswith(("lwma_", "ema_", "digishield_")):
            continue
        if args.network or not name.startswith(rule.daa + "_"):
            raise ValueError(f"--{name.replace('_', '-')} requires a matching custom DAA.")
        options[name] = value
    return rule.build(xcb_parent_uncles=args.xcb_parent_uncles, **options)


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        rule = rule_from_args(args)
        daa = _make_daa(args, rule)
    except ValueError as error:
        parser.error(str(error))
    entry, exit_at = 100., 150.
    if args.network:
        scale = daa.threshold_scale(rule.tau)
        entry, exit_at = scale * args.h_net, scale * (args.h_net + args.h_csp / 2)
    scenario = PulseScenario(
        h_net=args.h_net,
        h_csp=args.h_csp,
        tau=rule.tau,
        entry_eq_hash=entry if args.entry_eq_hash is None else args.entry_eq_hash,
        exit_eq_hash=exit_at if args.exit_eq_hash is None else args.exit_eq_hash,
        reentry_eq_hash=args.reentry_eq_hash,
        cost_multiplier=args.cost_multiplier,
        repetitions=args.reps,
        blocks_per_run=args.blocks,
        base_seed=args.seed,
    )
    simulator = PulseMiningSimulator(scenario, daa)
    summary, records = simulator.run_many(
        trace_limit=args.trace_limit,
        trace_all_repetitions=args.trace_all_reps,
        show_progress=not args.no_progress,
        progress_label="simulator",
        num_processes=args.jobs,
    )

    print("\n=== Scenario ===")
    print(f"network: {args.network or 'custom'}")
    print(f"daa: {describe(rule.daa, rule.parameter, args.xcb_parent_uncles)}")
    for key, value in simulator.scenario_report().items():
        print(f"{key}: {value}")

    print("\n=== Summary ===")
    for metric, stats in summary.metrics.items():
        print(f"{metric}: mean={stats.mean}, std={stats.std}, ci95=[{stats.ci95_low}, {stats.ci95_high}]")
    print(f"cycle_completion_rate: {summary.completion_rate}")
    if not summary.completion_rate:
        print("No complete cycles. Cycle averages are unavailable. Check implied entry and "
              "exit thresholds or increase --blocks.")

    if args.csv:
        import pandas as pd

        output_dir = args.output_dir or args.network or "simulator_results"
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
