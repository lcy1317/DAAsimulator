from __future__ import annotations

import argparse
import concurrent.futures
import csv
import math
import os
import time
from typing import Dict, Iterable, List, Optional

import pandas as pd

from strategysim.theory import (
    AsertDiscreteApproxConfig,
    AsertPulseTheoryConfig,
    discrete_profit_rate_report,
)

from .daa import ASERTDAA
from .pulse import PulseMiningSimulator, PulseScenario


METRIC_NAMES = [
    "active_time",
    "active_blocks",
    "active_reward",
    "active_cost",
    "active_profit",
    "active_gross_revenue_rate",
    "active_net_revenue_rate",
    "active_gross_revenue_rate_per_hour",
    "active_net_revenue_rate_per_hour",
    "idle_time",
    "idle_blocks",
    "cycle_time",
    "cycle_blocks",
    "gross_revenue_multiple",
    "net_revenue_multiple",
    "cycle_gross_revenue_multiple",
    "cycle_net_revenue_multiple",
    "excess_cycle_net_multiple",
    "profit_rate_per_hour",
    "excess_profit_rate_per_hour",
]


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


def _base_row(scenario: PulseScenario, args: argparse.Namespace, engine: str) -> Dict[str, float | str]:
    return {
        "engine": engine,
        "tau": float(scenario.tau),
        "asert_half_life": float(args.asert_half_life),
        "h_net": float(scenario.h_net),
        "h_csp": float(scenario.h_csp),
        "h_active": float(scenario.h_active),
        "entry_eq_hash": float(scenario.entry_eq_hash),
        "exit_eq_hash": float(scenario.exit_eq_hash),
        "reentry_eq_hash": float(scenario.resolved_reentry_eq_hash),
        "cost_multiplier": float(scenario.cost_multiplier),
        "reps": float(scenario.repetitions),
        "blocks": float(scenario.blocks_per_run),
    }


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
    active_cost = float(active_reward - active_profit)
    active_gross_revenue_rate = float(active_reward / profit["active_time_seconds"])
    active_net_revenue_rate = float(active_profit / profit["active_time_seconds"])
    active_gross_multiple = float(
        active_reward / (scenario.normal_csp_baseline_revenue_rate * profit["active_time_seconds"])
    )
    active_net_multiple = float(
        active_profit / (scenario.normal_csp_baseline_revenue_rate * profit["active_time_seconds"])
    )
    cycle_gross_multiple = float(
        active_reward / (scenario.normal_csp_baseline_revenue_rate * profit["cycle_time_seconds"])
    )
    cycle_net_multiple = float(
        active_profit / (scenario.normal_csp_baseline_revenue_rate * profit["cycle_time_seconds"])
    )
    profit_rate_per_hour = float(profit["profit_rate_per_hour"])
    return {
        "active_time": float(profit["active_time_seconds"]),
        "active_blocks": float(profit["active_blocks"]),
        "active_reward": active_reward,
        "active_cost": active_cost,
        "active_profit": active_profit,
        "active_gross_revenue_rate": active_gross_revenue_rate,
        "active_net_revenue_rate": active_net_revenue_rate,
        "active_gross_revenue_rate_per_hour": float(3600.0 * active_gross_revenue_rate),
        "active_net_revenue_rate_per_hour": float(3600.0 * active_net_revenue_rate),
        "idle_time": float(profit["idle_time_seconds"]),
        "idle_blocks": float(profit["idle_blocks"]),
        "cycle_time": float(profit["cycle_time_seconds"]),
        "cycle_blocks": float(profit["cycle_blocks"]),
        "gross_revenue_multiple": active_gross_multiple,
        "net_revenue_multiple": active_net_multiple,
        "cycle_gross_revenue_multiple": cycle_gross_multiple,
        "cycle_net_revenue_multiple": cycle_net_multiple,
        "excess_cycle_net_multiple": float(cycle_net_multiple - (1.0 - scenario.cost_multiplier)),
        "profit_rate_per_hour": profit_rate_per_hour,
        "excess_profit_rate_per_hour": float(profit_rate_per_hour - 3600.0 * scenario.always_on_net_profit_rate),
    }


def _simulation_metrics(scenario: PulseScenario, args: argparse.Namespace) -> Dict[str, float]:
    simulator = PulseMiningSimulator(scenario, ASERTDAA(tau_half=args.asert_half_life))
    summary, _ = simulator.run_many(
        trace_limit=0,
        show_progress=False,
        num_processes=args.jobs,
    )
    metrics: Dict[str, float] = {"cycle_completion_rate": float(summary.completion_rate)}
    for metric in METRIC_NAMES:
        stats = summary.metrics.get(metric)
        metrics[metric] = float(stats.mean) if stats is not None else float("nan")
        if args.include_uncertainty and stats is not None:
            metrics[f"{metric}_std"] = float(stats.std)
            metrics[f"{metric}_ci95_low"] = float(stats.ci95_low)
            metrics[f"{metric}_ci95_high"] = float(stats.ci95_high)
    return metrics


def _make_scenario(entry: float, exit_: float, reentry: float, args: argparse.Namespace) -> Optional[PulseScenario]:
    try:
        if exit_ - entry < args.min_hash_gap:
            return None
        if exit_ - reentry < args.min_hash_gap:
            return None
        scenario = PulseScenario(
            h_net=args.h_net,
            h_csp=args.h_csp,
            tau=args.tau,
            entry_eq_hash=entry,
            exit_eq_hash=exit_,
            reentry_eq_hash=reentry,
            cost_multiplier=args.cost_multiplier,
            repetitions=args.reps,
            blocks_per_run=args.blocks,
            base_seed=args.seed,
        )
        PulseMiningSimulator(scenario, ASERTDAA(tau_half=args.asert_half_life))
        return scenario
    except ValueError:
        return None


def _engines(raw: str) -> List[str]:
    if raw == "both":
        return ["theory", "simulation"]
    return [raw]


def _metric_value(row: Dict[str, float | str], objective: str, descending: bool) -> float:
    value = row.get(objective, float("nan"))
    try:
        value = float(value)
    except (TypeError, ValueError):
        return float("-inf") if descending else float("inf")
    if math.isnan(value):
        return float("-inf") if descending else float("inf")
    return value


def _sort_rows(rows: List[Dict[str, float | str]], objective: str, descending: bool) -> List[Dict[str, float | str]]:
    def key(row: Dict[str, float | str]) -> float:
        return _metric_value(row, objective, descending)

    return sorted(rows, key=key, reverse=descending)


def _is_better(
    candidate: Dict[str, float | str],
    current: Optional[Dict[str, float | str]],
    objective: str,
    descending: bool,
) -> bool:
    if current is None:
        return True
    cand = _metric_value(candidate, objective, descending)
    curr = _metric_value(current, objective, descending)
    return cand > curr if descending else cand < curr


def _passes_output_filters(row: Dict[str, float | str], args: argparse.Namespace) -> bool:
    if args.min_active_blocks <= 0:
        return True
    try:
        active_blocks = float(row.get("active_blocks", float("nan")))
    except (TypeError, ValueError):
        return False
    return math.isfinite(active_blocks) and active_blocks >= float(args.min_active_blocks)


def _evaluate_task(task: tuple[PulseScenario, str, argparse.Namespace]) -> Dict[str, float | str]:
    scenario, engine, args = task
    row = _base_row(scenario, args, engine)
    if engine == "theory":
        row.update(_theory_metrics(scenario, args))
    else:
        row.update(_simulation_metrics(scenario, args))
    return row


def _format_seconds(seconds: float) -> str:
    if not math.isfinite(seconds) or seconds < 0:
        return "--:--"
    seconds = int(round(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _emit_progress(
    completed: int,
    total: int,
    *,
    start_time: float,
    objective: str,
    best: Optional[Dict[str, float | str]],
    final: bool = False,
) -> None:
    ratio = 1.0 if total <= 0 else completed / total
    width = 28
    filled = int(round(width * min(max(ratio, 0.0), 1.0)))
    bar = "#" * filled + "-" * (width - filled)
    elapsed = time.perf_counter() - start_time
    eta = 0.0 if completed >= total or completed <= 0 else elapsed * (total - completed) / completed
    best_text = ""
    if best is not None:
        best_text = (
            f" best {objective}={float(best[objective]):.6g}"
            f" @ entry={float(best['entry_eq_hash']):g}"
            f", exit={float(best['exit_eq_hash']):g}"
            f", reentry={float(best['reentry_eq_hash']):g}"
        )
    message = (
        f"\rsearch [{bar}] {100.0 * ratio:5.1f}% "
        f"({completed}/{total}) elapsed={_format_seconds(elapsed)} eta={_format_seconds(eta)}"
        f"{best_text}"
    )
    print(message, end="\n" if final else "", flush=True)


def _effective_exit_max(args: argparse.Namespace) -> float:
    exit_max = float(args.exit_max)
    if not args.auto_cap_exit or args.cost_multiplier <= 0:
        return exit_max
    h_active = float(args.h_net + args.h_csp)
    cap = h_active / float(args.cost_multiplier)
    return float(min(exit_max, cap))


def _effective_entry_max(args: argparse.Namespace, effective_exit_max: float) -> float:
    entry_max = float(args.entry_max)
    if args.auto_cap_exit:
        entry_max = min(entry_max, effective_exit_max - float(args.min_hash_gap))
    return float(entry_max)


def _print_best_summaries(
    rows: List[Dict[str, float | str]],
    objectives: List[str],
    *,
    descending: bool,
) -> None:
    if not rows or not objectives:
        return
    print("\n=== Best By Metric ===")
    for objective in objectives:
        if objective not in rows[0]:
            print(f"{objective}: unavailable")
            continue
        best = _sort_rows(rows, objective, descending=descending)[0]
        print(
            f"{objective}: value={float(best[objective]):.9g}, "
            f"entry={float(best['entry_eq_hash']):g}, "
            f"exit={float(best['exit_eq_hash']):g}, "
            f"reentry={float(best['reentry_eq_hash']):g}, "
            f"cycle_gross={float(best.get('cycle_gross_revenue_multiple', float('nan'))):.9g}, "
            f"cycle_net={float(best.get('cycle_net_revenue_multiple', float('nan'))):.9g}, "
            f"active_gross_rate={float(best.get('active_gross_revenue_rate', float('nan'))):.9g}, "
            f"active_net_rate={float(best.get('active_net_revenue_rate', float('nan'))):.9g}"
        )


def _parse_summary_objectives(raw: str) -> List[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="simulator.search",
        description="Search pulse-mining entry/exit thresholds using theory, simulation, or both.",
    )
    parser.add_argument("--engine", choices=["theory", "simulation", "both"], default="theory")
    parser.add_argument("--tau", type=float, default=60.0)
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
    parser.add_argument(
        "--auto-cap-exit",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Cap exit-max at h_active / cost_multiplier so active exit is not below the cost line.",
    )
    parser.add_argument("--reentry-mode", choices=["entry", "fixed"], default="entry")
    parser.add_argument("--reentry-eq-hash", type=float, default=None)
    parser.add_argument("--min-hash-gap", type=float, default=10.0, help="Minimum exit-entry and exit-reentry hash gap.")
    parser.add_argument("--reps", type=int, default=1000)
    parser.add_argument("--blocks", type=int, default=50000)
    parser.add_argument("--seed", type=int, default=12345)
    parser.add_argument("--grid-size", type=int, default=2500)
    parser.add_argument("-j", "--jobs", type=int, default=1, help="Simulation worker processes used inside each threshold pair.")
    parser.add_argument("--pair-jobs", type=int, default=1, help="Thread workers for evaluating threshold pairs in parallel.")
    parser.add_argument(
        "--min-active-blocks",
        type=float,
        default=0.0,
        help="Drop evaluated rows whose active_blocks is below this threshold.",
    )
    parser.add_argument("--objective", type=str, default="excess_cycle_net_multiple")
    parser.add_argument(
        "--summary-objectives",
        type=str,
        default="cycle_gross_revenue_multiple,cycle_net_revenue_multiple,active_gross_revenue_rate,active_net_revenue_rate",
        help="Comma separated metrics for final best-parameter summaries.",
    )
    parser.add_argument("--ascending", action="store_true")
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--include-uncertainty", action="store_true")
    parser.add_argument("--no-progress", action="store_true")
    parser.add_argument("--csv", action="store_true")
    parser.add_argument("--output-dir", type=str, default="search_results")
    parser.add_argument("--output-file", type=str, default="threshold_search.csv")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    engines = _engines(args.engine)
    rows: List[Dict[str, float | str]] = []
    tasks: List[tuple[PulseScenario, str, argparse.Namespace]] = []
    skipped = 0
    effective_exit_max = _effective_exit_max(args)
    if effective_exit_max < args.exit_max and not args.no_progress:
        print(
            f"auto-cap exit_max: {args.exit_max:g} -> {effective_exit_max:g} "
            f"(h_active/cost_multiplier={(args.h_net + args.h_csp) / args.cost_multiplier:g})",
            flush=True,
        )
    effective_entry_max = _effective_entry_max(args, effective_exit_max)
    if effective_entry_max < args.entry_max and not args.no_progress:
        print(
            f"auto-cap entry_max: {args.entry_max:g} -> {effective_entry_max:g} "
            f"(exit_max - min_hash_gap={effective_exit_max - args.min_hash_gap:g})",
            flush=True,
        )
    entries = list(_float_range(args.entry_min, effective_entry_max, args.entry_step))
    exits = list(_float_range(args.exit_min, effective_exit_max, args.exit_step))
    total = len(entries) * len(exits)
    done = 0

    for entry in entries:
        for exit_ in exits:
            done += 1
            reentry = _resolve_reentry(entry, args)
            scenario = _make_scenario(entry, exit_, reentry, args)
            if scenario is None:
                skipped += 1
                continue
            for engine in engines:
                tasks.append((scenario, engine, args))

    progress_step = max(1, len(tasks) // 200)
    start_time = time.perf_counter()
    best_row: Optional[Dict[str, float | str]] = None
    filtered_active_blocks = 0
    descending = not args.ascending
    if args.pair_jobs <= 1:
        for index, task in enumerate(tasks, start=1):
            row = _evaluate_task(task)
            if _passes_output_filters(row, args):
                rows.append(row)
                if _is_better(row, best_row, args.objective, descending):
                    best_row = row
            else:
                filtered_active_blocks += 1
            if not args.no_progress and (index == len(tasks) or index % progress_step == 0):
                _emit_progress(
                    index,
                    len(tasks),
                    start_time=start_time,
                    objective=args.objective,
                    best=best_row,
                    final=index == len(tasks),
                )
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=int(args.pair_jobs)) as executor:
            futures = [executor.submit(_evaluate_task, task) for task in tasks]
            for index, future in enumerate(concurrent.futures.as_completed(futures), start=1):
                row = future.result()
                if _passes_output_filters(row, args):
                    rows.append(row)
                    if _is_better(row, best_row, args.objective, descending):
                        best_row = row
                else:
                    filtered_active_blocks += 1
                if not args.no_progress and (index == len(tasks) or index % progress_step == 0):
                    _emit_progress(
                        index,
                        len(tasks),
                        start_time=start_time,
                        objective=args.objective,
                        best=best_row,
                        final=index == len(tasks),
                    )

    sorted_rows = _sort_rows(rows, args.objective, descending=descending)
    top_rows = sorted_rows[: max(0, int(args.top))]

    df_top = pd.DataFrame.from_records(top_rows)
    if not df_top.empty:
        print(df_top.to_string(index=False))
    else:
        print("No valid threshold pairs found.")
    print(f"\nvalid_rows: {len(rows)}")
    print(f"skipped_pairs: {skipped}")
    if args.min_active_blocks > 0:
        print(f"filtered_by_min_active_blocks: {filtered_active_blocks}")
    _print_best_summaries(
        sorted_rows,
        _parse_summary_objectives(args.summary_objectives),
        descending=True,
    )

    if args.csv:
        output_dir = args.output_dir
        if not os.path.isabs(output_dir):
            output_dir = os.path.join(os.path.dirname(__file__), "results", output_dir)
        os.makedirs(output_dir, exist_ok=True)
        output_csv = os.path.join(output_dir, args.output_file)
        fieldnames = list(dict.fromkeys(key for row in sorted_rows for key in row.keys()))
        with open(output_csv, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(sorted_rows)
        print(f"Saved search table to: {os.path.abspath(output_csv)}")


if __name__ == "__main__":
    main()
