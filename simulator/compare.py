from __future__ import annotations

import argparse
import os
from dataclasses import replace
from typing import Dict, List

from strategysim.theory import (
    AsertDiscreteApproxConfig,
    AsertPulseTheoryConfig,
    discrete_profit_rate_report,
)

from .daa import ASERTDAA
from .pulse import PulseMiningSimulator, PulseScenario


def _parse_csv_floats(raw: str) -> List[float]:
    return [float(part.strip()) for part in raw.split(",") if part.strip()]


def _safe_rel_err(sim_value: float, theory_value: float) -> float:
    if abs(theory_value) <= 1e-12:
        return float("nan")
    return float((sim_value - theory_value) / theory_value)


def _scenario_with_value(scenario: PulseScenario, field_name: str, value: float) -> PulseScenario:
    return replace(scenario, **{field_name: value})


def _theory_metrics(scenario: PulseScenario, grid_size: int) -> Dict[str, float]:
    theory_cfg = AsertPulseTheoryConfig(
        tau=scenario.tau,
        tau_half=args_holder.asert_half_life,
        h_net=scenario.h_net,
        h_csp=scenario.h_csp,
        entry_eq_hash=scenario.entry_eq_hash,
        exit_eq_hash=scenario.exit_eq_hash,
        reentry_eq_hash=scenario.resolved_reentry_eq_hash,
    )
    approx_cfg = AsertDiscreteApproxConfig(
        grid_size=grid_size,
        idle_grid_size=grid_size,
    )
    profit = discrete_profit_rate_report(
        theory_cfg,
        approx_cfg,
        normalized_cost=scenario.cost_multiplier,
        reward_per_block=scenario.normal_csp_reward_per_block,
    )
    cycle = profit
    active_reward = float(scenario.normal_csp_reward_per_block * cycle["active_blocks"])
    active_cost = float(active_reward - profit["active_profit"])
    active_profit = float(profit["active_profit"])
    active_gross_multiple = float(
        active_reward / (scenario.normal_csp_baseline_revenue_rate * cycle["active_time_seconds"])
    )
    active_net_multiple = float(
        active_profit / (scenario.normal_csp_baseline_revenue_rate * cycle["active_time_seconds"])
    )
    cycle_gross_multiple = float(
        active_reward / (scenario.normal_csp_baseline_revenue_rate * cycle["cycle_time_seconds"])
    )
    cycle_net_multiple = float(
        active_profit / (scenario.normal_csp_baseline_revenue_rate * cycle["cycle_time_seconds"])
    )
    profit_rate_per_hour = float(profit["profit_rate_per_hour"])
    excess_profit_rate_per_hour = float(
        profit_rate_per_hour - 3600.0 * scenario.always_on_net_profit_rate
    )
    return {
        "active_time": float(cycle["active_time_seconds"]),
        "active_blocks": float(cycle["active_blocks"]),
        "active_reward": active_reward,
        "active_cost": active_cost,
        "active_profit": active_profit,
        "idle_time": float(cycle["idle_time_seconds"]),
        "idle_blocks": float(cycle["idle_blocks"]),
        "cycle_time": float(cycle["cycle_time_seconds"]),
        "cycle_blocks": float(cycle["cycle_blocks"]),
        "gross_revenue_multiple": active_gross_multiple,
        "net_revenue_multiple": active_net_multiple,
        "cycle_gross_revenue_multiple": cycle_gross_multiple,
        "cycle_net_revenue_multiple": cycle_net_multiple,
        "excess_cycle_net_multiple": float(cycle_net_multiple - (1.0 - scenario.cost_multiplier)),
        "profit_rate_per_hour": profit_rate_per_hour,
        "excess_profit_rate_per_hour": excess_profit_rate_per_hour,
    }


def _simulation_means_and_stds(
    simulator: PulseMiningSimulator,
    *,
    show_progress: bool,
    progress_label: str,
    num_processes: int = None,
) -> Dict[str, float]:
    summary, _ = simulator.run_many(
        trace_limit=0,
        show_progress=show_progress,
        progress_label=progress_label,
        num_processes=num_processes,
    )
    result: Dict[str, float] = {"cycle_completion_rate": float(summary.completion_rate)}
    for metric, stats in summary.metrics.items():
        result[f"{metric}_mean"] = float(stats.mean)
        result[f"{metric}_std"] = float(stats.std)
        result[f"{metric}_ci95_low"] = float(stats.ci95_low)
        result[f"{metric}_ci95_high"] = float(stats.ci95_high)
    return result


def _build_comparison_rows(
    parameter_name: str,
    parameter_value: float,
    scenario: PulseScenario,
    asert_half_life: float,
    theory: Dict[str, float],
    simulation: Dict[str, float],
) -> List[Dict[str, float | str]]:
    metrics = list(theory.keys())
    rows: List[Dict[str, float | str]] = []
    for metric in metrics:
        sim_mean = float(simulation[f"{metric}_mean"])
        rows.append(
            {
                "parameter": parameter_name,
                "parameter_value": float(parameter_value),
                "tau": float(scenario.tau),
                "asert_half_life": float(asert_half_life),
                "h_net": float(scenario.h_net),
                "h_csp": float(scenario.h_csp),
                "h_active": float(scenario.h_active),
                "entry_eq_hash": float(scenario.entry_eq_hash),
                "exit_eq_hash": float(scenario.exit_eq_hash),
                "reentry_eq_hash": float(scenario.resolved_reentry_eq_hash),
                "cost_multiplier": float(scenario.cost_multiplier),
                "reps": float(scenario.repetitions),
                "blocks": float(scenario.blocks_per_run),
                "metric": metric,
                "theory": float(theory[metric]),
                "simulation_mean": sim_mean,
                "simulation_std": float(simulation[f"{metric}_std"]),
                "simulation_ci95_low": float(simulation[f"{metric}_ci95_low"]),
                "simulation_ci95_high": float(simulation[f"{metric}_ci95_high"]),
                "relative_error": _safe_rel_err(sim_mean, float(theory[metric])),
            }
        )
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="simulator.compare", description="Compare simulator vs strategysim theory")
    parser.add_argument("--tau", type=float, default=60.0)
    parser.add_argument("--asert-half-life", type=float, default=1800.0)
    parser.add_argument("--h-net", type=float, default=100.0)
    parser.add_argument("--h-csp", type=float, default=100.0)
    parser.add_argument("--entry-eq-hash", type=float, default=100.0)
    parser.add_argument("--exit-eq-hash", type=float, default=150.0)
    parser.add_argument("--reentry-eq-hash", type=float, default=100.0)
    parser.add_argument("--cost-multiplier", type=float, default=1.0)
    parser.add_argument("--reps", type=int, default=1000)
    parser.add_argument("--blocks", type=int, default=50000, help="Continuous blocks to simulate in each run")
    parser.add_argument("--seed", type=int, default=12345)
    parser.add_argument("--grid-size", type=int, default=2500)
    parser.add_argument(
        "--idle-grid-size",
        type=int,
        default=None,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--vary",
        choices=[
            "tau",
            "h_net",
            "h_csp",
            "entry_eq_hash",
            "exit_eq_hash",
            "reentry_eq_hash",
            "cost_multiplier",
        ],
        default="exit_eq_hash",
    )
    parser.add_argument("--values", type=str, default=None, help="Comma separated values for the varied parameter")
    parser.add_argument("--no-progress", action="store_true")
    parser.add_argument("-j", "--jobs", type=int, default=None, help="Number of parallel processes, default to CPU count")
    parser.add_argument("--csv", action="store_true")
    parser.add_argument("--output-dir", type=str, default="compare_results")
    return parser


class _ArgsHolder:
    asert_half_life: float = 1800.0


args_holder = _ArgsHolder()


def main() -> None:
    args = build_parser().parse_args()
    args_holder.asert_half_life = float(args.asert_half_life)
    if args.idle_grid_size is not None and args.idle_grid_size != args.grid_size:
        print(
            "Warning: --idle-grid-size is deprecated and ignored; "
            f"using --grid-size={args.grid_size} for both active and idle grids."
        )

    base_scenario = PulseScenario(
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

    values = _parse_csv_floats(args.values) if args.values else [float(getattr(base_scenario, args.vary))]
    rows: List[Dict[str, float | str]] = []

    for value in values:
        scenario = _scenario_with_value(base_scenario, args.vary, value)
        simulator = PulseMiningSimulator(scenario, ASERTDAA(tau_half=args.asert_half_life))
        theory = _theory_metrics(scenario, args.grid_size)
        label = (
            f"simulate {args.vary}={value:g} "
            f"(entry={scenario.entry_eq_hash:g}, exit={scenario.exit_eq_hash:g}, "
            f"reentry={scenario.resolved_reentry_eq_hash:g})"
        )
        simulation = _simulation_means_and_stds(
            simulator,
            show_progress=not args.no_progress,
            progress_label=label,
            num_processes=args.jobs,
        )
        rows.extend(_build_comparison_rows(args.vary, value, scenario, args.asert_half_life, theory, simulation))

    import pandas as pd

    df = pd.DataFrame.from_records(rows)
    print(df.to_string(index=False))

    if args.csv:
        output_dir = args.output_dir
        if not os.path.isabs(output_dir):
            output_dir = os.path.join(os.path.dirname(__file__), "results", output_dir)
        os.makedirs(output_dir, exist_ok=True)
        output_csv = os.path.join(output_dir, "theory_vs_simulator.csv")
        df.to_csv(output_csv, index=False)
        print(f"\nSaved comparison table to: {os.path.abspath(output_csv)}")


if __name__ == "__main__":
    main()
