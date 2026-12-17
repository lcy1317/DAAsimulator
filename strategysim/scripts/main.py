from __future__ import annotations

import argparse
import math

from ..compare import TheoryVsSimConfig, compare_theory_vs_daasim
from ..optimize import ThresholdSearchConfig, threshold_profit_grid
from ..theory import AsertDiscreteApproxConfig, AsertPulseTheoryConfig, discrete_active_phase_report, discrete_cycle_report


def _format_value(value: float) -> str:
    if math.isinf(value):
        return "inf"
    return f"{value:.6f}"


def cmd_asert_theory(args) -> None:
    cfg = AsertPulseTheoryConfig(
        tau=args.tau,
        tau_half=args.asert_half_life,
        h_net=args.h_net,
        h_csp=args.h_csp,
        entry_eq_hash=args.entry_eq_hash,
        exit_eq_hash=args.exit_eq_hash,
        reentry_eq_hash=args.reentry_eq_hash,
    )

    approx = AsertDiscreteApproxConfig(grid_size=args.grid_size, idle_grid_size=args.idle_grid_size, u_upper=args.u_upper, u_lower=args.u_lower)
    discrete_report = discrete_active_phase_report(cfg, approx)
    cycle_report = discrete_cycle_report(cfg, approx)

    print("\n=== ASERT discrete active-phase report ===")
    for key, value in discrete_report.items():
        print(f"{key}: {_format_value(value)}")

    print("\n=== ASERT discrete cycle report ===")
    for key, value in cycle_report.items():
        print(f"{key}: {_format_value(value)}")


def cmd_compare_daasim(args) -> None:
    cfg = TheoryVsSimConfig(
        tau=args.tau,
        tau_half=args.asert_half_life,
        h_net=args.h_net,
        h_csp=args.h_csp,
        entry_eq_hash=args.entry_eq_hash,
        exit_eq_hash=args.exit_eq_hash,
        reentry_eq_hash=args.reentry_eq_hash,
        grid_size=args.grid_size,
        idle_grid_size=args.idle_grid_size,
        u_upper=args.u_upper,
        u_lower=args.u_lower,
        reps=args.reps,
        blocks=args.blocks,
        seed=args.seed,
        sim_output_dir=args.sim_output_dir,
        jobs=args.jobs,
    )
    theory, sim, df = compare_theory_vs_daasim(cfg)

    print("\n=== Theory Summary ===")
    for key, value in theory.items():
        print(f"{key}: {_format_value(value)}")

    print("\n=== Simulation Summary ===")
    for key, value in sim.items():
        print(f"{key}: {_format_value(value)}")

    print("\n=== Theory vs Simulation ===")
    print(df.to_string(index=False))


def cmd_optimize_thresholds(args) -> None:
    cfg = ThresholdSearchConfig(
        tau=args.tau,
        tau_half=args.asert_half_life,
        h_net=args.h_net,
        h_csp=args.h_csp,
        reentry_eq_hash=args.reentry_eq_hash,
        reward_per_block=args.reward_per_block,
        cost_per_hash_per_sec=args.cost_per_hash_per_sec,
        normalized_cost=args.normalized_cost,
        entry_min_eq_hash=args.entry_min_eq_hash,
        entry_max_eq_hash=args.entry_max_eq_hash,
        exit_min_eq_hash=args.exit_min_eq_hash,
        exit_max_eq_hash=args.exit_max_eq_hash,
        eq_hash_step=args.eq_hash_step,
        entry_step=args.entry_step,
        exit_step=args.exit_step,
        grid_size=args.grid_size,
        idle_grid_size=args.idle_grid_size,
        u_upper=args.u_upper,
        u_lower=args.u_lower,
        output_dir=args.output_dir,
    )
    df, best, csv_path, png_path = threshold_profit_grid(cfg)

    print("\n=== Best threshold pair ===")
    for key, value in best.items():
        if isinstance(value, (int, float)):
            print(f"{key}: {_format_value(float(value))}")
        else:
            print(f"{key}: {value}")

    print("\n=== Top candidates ===")
    print(df.head(10).to_string(index=False))
    print(f"\nSaved grid to: {csv_path}")
    print(f"Saved plot to: {png_path}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="strategysim", description="Discrete ASERT theory helpers for pulse-mining analysis")
    subparsers = parser.add_subparsers(dest="cmd", required=True)

    p = subparsers.add_parser("asert-theory")
    p.add_argument("--tau", type=float, default=60.0)
    p.add_argument("--asert-half-life", type=float, default=1800.0)
    p.add_argument("--h-net", type=float, default=100.0)
    p.add_argument("--h-csp", type=float, default=100.0)
    p.add_argument("--entry-eq-hash", type=float, default=100.0)
    p.add_argument("--exit-eq-hash", type=float, default=180.0)
    p.add_argument("--reentry-eq-hash", type=float, default=100.0)
    p.add_argument("--grid-size", type=int, default=2000)
    p.add_argument("--idle-grid-size", type=int, default=2000)
    p.add_argument("--u-upper", type=float, default=None)
    p.add_argument("--u-lower", type=float, default=None)
    p.set_defaults(func=cmd_asert_theory)

    c = subparsers.add_parser("compare", aliases=["compare-daasim"])
    c.add_argument("-j", "--jobs", type=int, default=1)
    c.add_argument("--tau", type=float, default=60.0)
    c.add_argument("--asert-half-life", type=float, default=1800.0)
    c.add_argument("--h-net", type=float, default=100.0)
    c.add_argument("--h-csp", type=float, default=100.0)
    c.add_argument("--entry-eq-hash", type=float, default=100.0)
    c.add_argument("--exit-eq-hash", type=float, default=150.0)
    c.add_argument("--reentry-eq-hash", type=float, default=100.0)
    c.add_argument("--grid-size", type=int, default=2500)
    c.add_argument("--idle-grid-size", type=int, default=2500)
    c.add_argument("--u-upper", type=float, default=None)
    c.add_argument("--u-lower", type=float, default=None)
    c.add_argument("--reps", type=int, default=10000)
    c.add_argument("--blocks", type=int, default=50000)
    c.add_argument("--seed", type=int, default=12345)
    c.add_argument("--sim-output-dir", type=str, default="strategysim_compare")
    c.set_defaults(func=cmd_compare_daasim)

    o = subparsers.add_parser("optimize-thresholds")
    o.add_argument("--tau", type=float, default=60.0)
    o.add_argument("--asert-half-life", type=float, default=1800.0)
    o.add_argument("--h-net", type=float, default=100.0)
    o.add_argument("--h-csp", type=float, default=100.0)
    o.add_argument("--reentry-eq-hash", type=float, default=None)
    o.add_argument("--reward-per-block", type=float, default=1.0)
    o.add_argument("--cost-per-hash-per-sec", type=float, default=0.0)
    o.add_argument("--normalized-cost", type=float, default=None)
    o.add_argument("--entry-min-eq-hash", type=float, default=100.1)
    o.add_argument("--entry-max-eq-hash", type=float, default=199.0)
    o.add_argument("--exit-min-eq-hash", type=float, default=101.0)
    o.add_argument("--exit-max-eq-hash", type=float, default=199.9)
    o.add_argument("--eq-hash-step", type=float, default=1.0)
    o.add_argument("--entry-step", type=float, default=None)
    o.add_argument("--exit-step", type=float, default=None)
    o.add_argument("--grid-size", type=int, default=500)
    o.add_argument("--idle-grid-size", type=int, default=500)
    o.add_argument("--u-upper", type=float, default=None)
    o.add_argument("--u-lower", type=float, default=None)
    o.add_argument("--output-dir", type=str, default="threshold_search")
    o.set_defaults(func=cmd_optimize_thresholds)
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
