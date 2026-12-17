from __future__ import annotations

import argparse
import math
import os
import sys
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional


def _configure_single_thread() -> None:
    for name in (
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
    ):
        os.environ[name] = "1"


_configure_single_thread()

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategysim.theory import (  # noqa: E402
    AsertDiscreteApproxConfig,
    AsertPulseTheoryConfig,
    discrete_profit_rate_report,
)

from simulator.pulse import PulseScenario, validate_scenario  # noqa: E402


def _float_range(start: float, stop: float, step: float) -> Iterable[float]:
    if step <= 0:
        raise ValueError("range step must be positive.")
    n = int(math.floor((stop - start) / step + 1e-12))
    for i in range(n + 1):
        value = start + i * step
        if value <= stop + 1e-9:
            yield float(round(value, 12))


def _resolve_reentry(entry_eq_hash: float, args: argparse.Namespace) -> float:
    if args.reentry_eq_hash is not None:
        return float(args.reentry_eq_hash)
    if args.reentry_mode == "entry":
        return float(entry_eq_hash)
    raise ValueError("reentry_eq_hash must be set when --reentry-mode fixed is used.")


def _make_scenario(entry: float, exit_: float, reentry: float, args: argparse.Namespace) -> Optional[PulseScenario]:
    try:
        scenario = PulseScenario(
            h_net=args.h_net,
            h_csp=args.h_csp,
            tau=args.tau,
            entry_eq_hash=entry,
            exit_eq_hash=exit_,
            reentry_eq_hash=reentry,
            cost_multiplier=args.cost_multiplier,
            repetitions=1,
            blocks_per_run=1,
            base_seed=args.seed,
        )
        validate_scenario(scenario)
        return scenario
    except ValueError:
        return None


def _theory_metrics(scenario: PulseScenario, args: argparse.Namespace) -> Dict[str, float]:
    cfg = AsertPulseTheoryConfig(
        tau=scenario.tau,
        tau_half=args.asert_half_life,
        h_net=scenario.h_net,
        h_csp=scenario.h_csp,
        entry_eq_hash=scenario.entry_eq_hash,
        exit_eq_hash=scenario.exit_eq_hash,
        reentry_eq_hash=scenario.resolved_reentry_eq_hash,
    )
    approx = AsertDiscreteApproxConfig(
        grid_size=args.grid_size,
        idle_grid_size=args.grid_size,
    )
    profit = discrete_profit_rate_report(
        cfg,
        approx,
        normalized_cost=scenario.cost_multiplier,
        reward_per_block=scenario.normal_csp_reward_per_block,
    )
    active_reward = float(scenario.normal_csp_reward_per_block * profit["active_blocks"])
    active_profit = float(profit["active_profit"])
    cycle_net_multiple = float(
        active_profit / (scenario.normal_csp_baseline_revenue_rate * profit["cycle_time_seconds"])
    )
    profit_rate_per_hour = float(profit["profit_rate_per_hour"])
    return {
        "active_time": float(profit["active_time_seconds"]),
        "active_blocks": float(profit["active_blocks"]),
        "active_reward": active_reward,
        "active_profit": active_profit,
        "idle_time": float(profit["idle_time_seconds"]),
        "idle_blocks": float(profit["idle_blocks"]),
        "cycle_time": float(profit["cycle_time_seconds"]),
        "cycle_blocks": float(profit["cycle_blocks"]),
        "cycle_net_revenue_multiple": cycle_net_multiple,
        "excess_cycle_net_multiple": float(cycle_net_multiple - (1.0 - scenario.cost_multiplier)),
        "profit_rate_per_hour": profit_rate_per_hour,
        "excess_profit_rate_per_hour": float(profit_rate_per_hour - 3600.0 * scenario.always_on_net_profit_rate),
    }


def _build_scenarios(args: argparse.Namespace) -> tuple[List[PulseScenario], int]:
    scenarios: List[PulseScenario] = []
    skipped = 0
    for entry in _float_range(args.entry_min, args.entry_max, args.entry_step):
        for exit_ in _float_range(args.exit_min, args.exit_max, args.exit_step):
            reentry = _resolve_reentry(entry, args)
            scenario = _make_scenario(entry, exit_, reentry, args)
            if scenario is None:
                skipped += 1
                continue
            scenarios.append(scenario)
    return scenarios, skipped


def _run_once(scenarios: List[PulseScenario], args: argparse.Namespace) -> List[Dict[str, float]]:
    rows: List[Dict[str, float]] = []
    for scenario in scenarios:
        metrics = _theory_metrics(scenario, args)
        rows.append(
            {
                "entry_eq_hash": float(scenario.entry_eq_hash),
                "exit_eq_hash": float(scenario.exit_eq_hash),
                "reentry_eq_hash": float(scenario.resolved_reentry_eq_hash),
                **metrics,
            }
        )
    return rows


def _best_row(rows: List[Dict[str, float]], objective: str, ascending: bool) -> Optional[Dict[str, float]]:
    valid = [row for row in rows if not math.isnan(float(row.get(objective, float("nan"))))]
    if not valid:
        return None
    return sorted(valid, key=lambda row: float(row[objective]), reverse=not ascending)[0]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="benchmark_theory",
        description="Benchmark single-thread ASERT theory threshold-grid calculations.",
    )
    parser.add_argument("--tau", type=float, default=120.0)
    parser.add_argument("--asert-half-life", type=float, default=1800.0)
    parser.add_argument("--h-net", type=float, default=100.0)
    parser.add_argument("--h-csp", type=float, default=100.0)
    parser.add_argument("--cost-multiplier", type=float, default=1.0)
    parser.add_argument("--entry-min", type=float, required=True)
    parser.add_argument("--entry-max", type=float, required=True)
    parser.add_argument("--entry-step", type=float, required=True)
    parser.add_argument("--exit-min", type=float, required=True)
    parser.add_argument("--exit-max", type=float, required=True)
    parser.add_argument("--exit-step", type=float, required=True)
    parser.add_argument("--reentry-mode", choices=["entry", "fixed"], default="entry")
    parser.add_argument("--reentry-eq-hash", type=float, default=None)
    parser.add_argument("--grid-size", type=int, default=2500)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--warmup", type=int, default=0)
    parser.add_argument("--objective", type=str, default="excess_cycle_net_multiple")
    parser.add_argument("--ascending", action="store_true")
    parser.add_argument("--seed", type=int, default=12345)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    scenarios, skipped = _build_scenarios(args)
    if not scenarios:
        raise SystemExit("No valid threshold pairs found.")

    for _ in range(max(0, int(args.warmup))):
        _run_once(scenarios, args)

    repeats = max(1, int(args.repeat))
    durations: List[float] = []
    last_rows: List[Dict[str, float]] = []
    for _ in range(repeats):
        start = time.perf_counter()
        last_rows = _run_once(scenarios, args)
        durations.append(time.perf_counter() - start)

    total_points = len(scenarios) * repeats
    total_seconds = float(sum(durations))
    best = _best_row(last_rows, args.objective, args.ascending)

    print("=== Theory Benchmark ===")
    print(f"thread_env: OMP={os.environ.get('OMP_NUM_THREADS')} MKL={os.environ.get('MKL_NUM_THREADS')} OPENBLAS={os.environ.get('OPENBLAS_NUM_THREADS')}")
    print(f"valid_pairs: {len(scenarios)}")
    print(f"skipped_pairs: {skipped}")
    print(f"repeat: {repeats}")
    print(f"grid_size: {args.grid_size}")
    print(f"total_seconds: {total_seconds:.6f}")
    print(f"mean_run_seconds: {total_seconds / repeats:.6f}")
    print(f"seconds_per_pair: {total_seconds / total_points:.6f}")
    print(f"pairs_per_second: {total_points / total_seconds:.6f}")
    if best is not None:
        print("\n=== Best Row ===")
        print(f"objective: {args.objective}")
        print(f"entry_eq_hash: {best['entry_eq_hash']}")
        print(f"exit_eq_hash: {best['exit_eq_hash']}")
        print(f"reentry_eq_hash: {best['reentry_eq_hash']}")
        print(f"{args.objective}: {best[args.objective]}")
        print(f"profit_rate_per_hour: {best['profit_rate_per_hour']}")


if __name__ == "__main__":
    main()
