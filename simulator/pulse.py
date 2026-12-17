from __future__ import annotations

import math
import sys
import concurrent.futures
import os
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

from .daa import DAA


@dataclass(frozen=True)
class SummaryStats:
    n: int
    mean: float
    std: float
    ci95_low: float
    ci95_high: float

    def as_dict(self, prefix: str = "") -> Dict[str, float]:
        prefix = f"{prefix}_" if prefix else ""
        return {
            f"{prefix}n": float(self.n),
            f"{prefix}mean": float(self.mean),
            f"{prefix}std": float(self.std),
            f"{prefix}ci95_low": float(self.ci95_low),
            f"{prefix}ci95_high": float(self.ci95_high),
        }


def summarize_samples(xs: Sequence[float]) -> SummaryStats:
    arr = np.asarray(xs, dtype=float)
    n = int(arr.size)
    if n == 0:
        return SummaryStats(0, float("nan"), float("nan"), float("nan"), float("nan"))
    if n == 1:
        x = float(arr[0])
        return SummaryStats(1, x, 0.0, x, x)
    mean = float(arr.mean())
    std = float(arr.std(ddof=1))
    half = 1.96 * std / math.sqrt(n)
    return SummaryStats(n, mean, std, mean - half, mean + half)


def derived_seeds(base_seed: int, n: int) -> List[int]:
    ss = np.random.SeedSequence(int(base_seed))
    return [int(child.generate_state(1, dtype=np.uint32)[0]) for child in ss.spawn(int(n))]


def eq_hash_to_u(eq_hash: float, h_net: float) -> float:
    if eq_hash <= 0 or h_net <= 0:
        raise ValueError("eq_hash and h_net must be positive.")
    return float(h_net / eq_hash)


@dataclass(frozen=True)
class PulseScenario:
    h_net: float = 100.0
    h_csp: float = 100.0
    tau: float = 60.0
    entry_eq_hash: float = 100.0
    exit_eq_hash: float = 150.0
    reentry_eq_hash: Optional[float] = None
    cost_multiplier: float = 1.0
    repetitions: int = 1000
    blocks_per_run: int = 50000
    base_seed: int = 12345

    @property
    def resolved_reentry_eq_hash(self) -> float:
        if self.reentry_eq_hash is None:
            return float(self.entry_eq_hash)
        return float(self.reentry_eq_hash)

    @property
    def h_active(self) -> float:
        return float(self.h_net + self.h_csp)

    @property
    def csp_share(self) -> float:
        return float(self.h_csp / self.h_active)

    @property
    def network_revenue_rate(self) -> float:
        return 1.0

    @property
    def block_reward(self) -> float:
        return float(self.tau)

    @property
    def unit_hash_revenue_rate(self) -> float:
        return float(1.0 / self.h_active)

    @property
    def normal_csp_reward_per_block(self) -> float:
        return float(self.block_reward * self.csp_share)

    @property
    def normal_csp_baseline_revenue_rate(self) -> float:
        return float(self.csp_share)

    @property
    def cost_per_hash_per_sec(self) -> float:
        return float(self.cost_multiplier * self.unit_hash_revenue_rate)

    @property
    def cost_rate_when_active(self) -> float:
        return float(self.cost_multiplier * self.normal_csp_baseline_revenue_rate)

    @property
    def always_on_net_profit_rate(self) -> float:
        return float((1.0 - self.cost_multiplier) * self.normal_csp_baseline_revenue_rate)

    @property
    def max_blocks_per_cycle(self) -> int:
        return int(self.blocks_per_run)


def validate_scenario(cfg: PulseScenario) -> None:
    if cfg.h_net <= 0:
        raise ValueError("h_net must be positive.")
    if cfg.h_csp <= 0:
        raise ValueError("h_csp must be positive.")
    if cfg.tau <= 0:
        raise ValueError("tau must be positive.")
    if cfg.entry_eq_hash <= 0:
        raise ValueError("entry_eq_hash must be positive.")
    if cfg.entry_eq_hash >= cfg.h_active:
        raise ValueError("entry_eq_hash must be smaller than h_net + h_csp.")
    if cfg.exit_eq_hash <= cfg.entry_eq_hash:
        raise ValueError("exit_eq_hash must be larger than entry_eq_hash.")
    if cfg.exit_eq_hash >= cfg.h_active:
        raise ValueError("exit_eq_hash must be smaller than h_net + h_csp.")
    if cfg.resolved_reentry_eq_hash <= 0:
        raise ValueError("reentry_eq_hash must be positive.")
    if cfg.resolved_reentry_eq_hash > cfg.exit_eq_hash:
        raise ValueError("reentry_eq_hash must not exceed exit_eq_hash.")
    if cfg.cost_multiplier < 0:
        raise ValueError("cost_multiplier must be non-negative.")
    if cfg.repetitions <= 0:
        raise ValueError("repetitions must be positive.")
    if cfg.blocks_per_run <= 0:
        raise ValueError("blocks_per_run must be positive.")


@dataclass
class TracePoint:
    height: int
    phase: str
    active: bool
    start_time: float
    end_time: float
    interval: float
    network_hash: float
    difficulty_before: float
    difficulty_after: float
    eq_hash_before: float
    eq_hash_after: float
    u_before: float
    u_after: float
    gross_rate_multiple: float
    baseline_rate_multiple: float
    cost_rate_multiple: float
    net_rate_multiple: float
    expected_reward_rate: float
    baseline_reward_rate: float
    cost_rate: float
    expected_net_rate: float
    csp_reward: float
    csp_cost: float
    cumulative_reward: float
    cumulative_cost: float
    cumulative_profit: float

    def as_dict(self) -> Dict[str, float]:
        return {
            "height": float(self.height),
            "phase_active": 1.0 if self.phase == "active" else 0.0,
            "active": float(self.active),
            "start_time": float(self.start_time),
            "end_time": float(self.end_time),
            "interval": float(self.interval),
            "network_hash": float(self.network_hash),
            "difficulty_before": float(self.difficulty_before),
            "difficulty_after": float(self.difficulty_after),
            "eq_hash_before": float(self.eq_hash_before),
            "eq_hash_after": float(self.eq_hash_after),
            "u_before": float(self.u_before),
            "u_after": float(self.u_after),
            "gross_rate_multiple": float(self.gross_rate_multiple),
            "baseline_rate_multiple": float(self.baseline_rate_multiple),
            "cost_rate_multiple": float(self.cost_rate_multiple),
            "net_rate_multiple": float(self.net_rate_multiple),
            "expected_reward_rate": float(self.expected_reward_rate),
            "baseline_reward_rate": float(self.baseline_reward_rate),
            "cost_rate": float(self.cost_rate),
            "expected_net_rate": float(self.expected_net_rate),
            "csp_reward": float(self.csp_reward),
            "csp_cost": float(self.csp_cost),
            "cumulative_reward": float(self.cumulative_reward),
            "cumulative_cost": float(self.cumulative_cost),
            "cumulative_profit": float(self.cumulative_profit),
        }


@dataclass
class CycleResult:
    seed: int
    completed_cycles: int
    simulated_blocks: int
    simulated_time: float
    total_active_blocks: int
    total_active_time: float
    total_active_reward: float
    total_active_cost: float
    total_idle_blocks: int
    total_idle_time: float
    exit_difficulty_sum: float
    reentry_difficulty_sum: float
    scenario: PulseScenario
    trace: List[TracePoint] = field(default_factory=list)

    @property
    def cycle_complete(self) -> bool:
        return bool(self.completed_cycles > 0)

    @property
    def active_blocks(self) -> float:
        if self.completed_cycles <= 0:
            return float("nan")
        return float(self.total_active_blocks / self.completed_cycles)

    @property
    def active_time(self) -> float:
        if self.completed_cycles <= 0:
            return float("nan")
        return float(self.total_active_time / self.completed_cycles)

    @property
    def active_reward(self) -> float:
        if self.completed_cycles <= 0:
            return float("nan")
        return float(self.total_active_reward / self.completed_cycles)

    @property
    def active_cost(self) -> float:
        if self.completed_cycles <= 0:
            return float("nan")
        return float(self.total_active_cost / self.completed_cycles)

    @property
    def idle_blocks(self) -> float:
        if self.completed_cycles <= 0:
            return float("nan")
        return float(self.total_idle_blocks / self.completed_cycles)

    @property
    def idle_time(self) -> float:
        if self.completed_cycles <= 0:
            return float("nan")
        return float(self.total_idle_time / self.completed_cycles)

    @property
    def cycle_blocks(self) -> int:
        if self.completed_cycles <= 0:
            return float("nan")
        return float(self.active_blocks + self.idle_blocks)

    @property
    def cycle_time(self) -> float:
        if self.completed_cycles <= 0:
            return float("nan")
        return self.active_time + self.idle_time

    @property
    def active_profit(self) -> float:
        return self.active_reward - self.active_cost

    @property
    def active_gross_revenue_rate(self) -> float:
        if self.active_time <= 0:
            return 0.0
        return float(self.active_reward / self.active_time)

    @property
    def active_net_revenue_rate(self) -> float:
        if self.active_time <= 0:
            return 0.0
        return float(self.active_profit / self.active_time)

    @property
    def active_gross_revenue_rate_per_hour(self) -> float:
        return float(3600.0 * self.active_gross_revenue_rate)

    @property
    def active_net_revenue_rate_per_hour(self) -> float:
        return float(3600.0 * self.active_net_revenue_rate)

    @property
    def profit_rate(self) -> float:
        if self.cycle_time <= 0:
            return 0.0
        return float(self.active_profit / self.cycle_time)

    @property
    def profit_rate_per_hour(self) -> float:
        return float(3600.0 * self.profit_rate)

    @property
    def excess_profit_rate(self) -> float:
        return float(self.profit_rate - self.scenario.always_on_net_profit_rate)

    @property
    def excess_profit_rate_per_hour(self) -> float:
        return float(3600.0 * self.excess_profit_rate)

    @property
    def gross_revenue_multiple(self) -> float:
        if self.active_time <= 0 or self.scenario.normal_csp_baseline_revenue_rate <= 0:
            return 0.0
        return float(self.active_reward / (self.scenario.normal_csp_baseline_revenue_rate * self.active_time))

    @property
    def net_revenue_multiple(self) -> float:
        if self.active_time <= 0 or self.scenario.normal_csp_baseline_revenue_rate <= 0:
            return 0.0
        return float(self.active_profit / (self.scenario.normal_csp_baseline_revenue_rate * self.active_time))

    @property
    def cycle_gross_revenue_multiple(self) -> float:
        if self.cycle_time <= 0 or self.scenario.normal_csp_baseline_revenue_rate <= 0:
            return 0.0
        return float(self.active_reward / (self.scenario.normal_csp_baseline_revenue_rate * self.cycle_time))

    @property
    def cycle_net_revenue_multiple(self) -> float:
        if self.cycle_time <= 0 or self.scenario.normal_csp_baseline_revenue_rate <= 0:
            return 0.0
        return float(self.active_profit / (self.scenario.normal_csp_baseline_revenue_rate * self.cycle_time))

    @property
    def excess_cycle_net_multiple(self) -> float:
        return float(self.cycle_net_revenue_multiple - (1.0 - self.scenario.cost_multiplier))

    @property
    def duty_cycle(self) -> float:
        if self.cycle_time <= 0:
            return 0.0
        return float(self.active_time / self.cycle_time)

    @property
    def profit_multiple(self) -> float:
        if self.active_cost <= 0:
            return 0.0
        return float(self.active_profit / self.active_cost)

    @property
    def exit_difficulty(self) -> float:
        if self.completed_cycles <= 0:
            return float("nan")
        return float(self.exit_difficulty_sum / self.completed_cycles)

    @property
    def reentry_difficulty(self) -> float:
        if self.completed_cycles <= 0:
            return float("nan")
        return float(self.reentry_difficulty_sum / self.completed_cycles)

    @property
    def exit_eq_hash(self) -> float:
        if math.isnan(self.exit_difficulty):
            return float("nan")
        return float(self.exit_difficulty / self.scenario.tau)

    @property
    def reentry_eq_hash(self) -> float:
        if math.isnan(self.reentry_difficulty):
            return float("nan")
        return float(self.reentry_difficulty / self.scenario.tau)

    def as_dict(self) -> Dict[str, float]:
        return {
            "seed": float(self.seed),
            "completed_cycles": float(self.completed_cycles),
            "simulated_blocks": float(self.simulated_blocks),
            "simulated_time": float(self.simulated_time),
            "total_active_blocks": float(self.total_active_blocks),
            "total_active_time": float(self.total_active_time),
            "total_active_reward": float(self.total_active_reward),
            "total_active_cost": float(self.total_active_cost),
            "total_idle_blocks": float(self.total_idle_blocks),
            "total_idle_time": float(self.total_idle_time),
            "active_blocks": float(self.active_blocks),
            "active_time": float(self.active_time),
            "active_reward": float(self.active_reward),
            "active_cost": float(self.active_cost),
            "active_profit": float(self.active_profit),
            "active_gross_revenue_rate": float(self.active_gross_revenue_rate),
            "active_net_revenue_rate": float(self.active_net_revenue_rate),
            "active_gross_revenue_rate_per_hour": float(self.active_gross_revenue_rate_per_hour),
            "active_net_revenue_rate_per_hour": float(self.active_net_revenue_rate_per_hour),
            "idle_blocks": float(self.idle_blocks),
            "idle_time": float(self.idle_time),
            "cycle_blocks": float(self.cycle_blocks),
            "cycle_time": float(self.cycle_time),
            "duty_cycle": float(self.duty_cycle),
            "exit_eq_hash": float(self.exit_eq_hash),
            "reentry_eq_hash": float(self.reentry_eq_hash),
            "gross_revenue_multiple": float(self.gross_revenue_multiple),
            "net_revenue_multiple": float(self.net_revenue_multiple),
            "cycle_gross_revenue_multiple": float(self.cycle_gross_revenue_multiple),
            "cycle_net_revenue_multiple": float(self.cycle_net_revenue_multiple),
            "excess_cycle_net_multiple": float(self.excess_cycle_net_multiple),
            "profit_rate_per_hour": float(self.profit_rate_per_hour),
            "excess_profit_rate_per_hour": float(self.excess_profit_rate_per_hour),
            "profit_multiple": float(self.profit_multiple),
            "cycle_complete": float(self.cycle_complete),
        }


@dataclass
class MonteCarloSummary:
    completion_rate: float
    metrics: Dict[str, SummaryStats]


def _summarize_completed(records: Sequence[CycleResult]) -> Dict[str, SummaryStats]:
    metric_names = [
        "completed_cycles",
        "simulated_blocks",
        "simulated_time",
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
        "profit_multiple",
        "exit_eq_hash",
        "reentry_eq_hash",
    ]
    stats: Dict[str, SummaryStats] = {}
    for name in metric_names:
        values = [float(getattr(record, name)) for record in records]
        stats[name] = summarize_samples(values)
    return stats


def _worker(args):
    simulator, index, seed, trace_limit, trace_all_repetitions = args
    effective_trace_limit = trace_limit if (trace_all_repetitions or index == 0) else 0
    return index, simulator.run_one(seed, trace_limit=effective_trace_limit)


def _emit_progress(
    completed: int,
    total: int,
    *,
    label: str,
    stream,
    is_terminal: bool,
) -> None:
    width = 24
    ratio = 1.0 if total <= 0 else min(max(completed / total, 0.0), 1.0)
    filled = int(round(width * ratio))
    bar = "#" * filled + "-" * (width - filled)
    message = f"{label}: [{bar}] {100.0 * ratio:5.1f}% ({completed}/{total})"
    if is_terminal:
        print(f"\r{message}", end="", file=stream, flush=True)
        if completed >= total:
            print(file=stream, flush=True)
    else:
        print(message, file=stream, flush=True)


# Decide whether the *next* block is active after observing the current block.
# Arguments are scenario, current state, new equivalent hash, block count and time.
MiningStrategy = Callable[[PulseScenario, bool, float, int, float], bool]


def threshold_strategy(
    scenario: PulseScenario, active: bool, eq_hash: float, blocks: int, elapsed: float
) -> bool:
    """Leave at or above the exit threshold and return strictly below re-entry."""
    return eq_hash < (scenario.exit_eq_hash if active else scenario.resolved_reentry_eq_hash)


class PulseMiningSimulator:
    def __init__(
        self, scenario: PulseScenario, daa: DAA, strategy: MiningStrategy = threshold_strategy
    ):
        validate_scenario(scenario)
        self.scenario = scenario
        self.daa = daa
        self.strategy = strategy

    def run_one(self, seed: int, *, trace_limit: int = 0) -> CycleResult:
        cfg = self.scenario
        rng = np.random.default_rng(int(seed))
        difficulty = float(cfg.entry_eq_hash * cfg.tau)
        self.daa.reset(difficulty)

        active = True
        h_active = cfg.h_active
        share = cfg.csp_share
        block_reward = cfg.block_reward
        active_cost_rate = cfg.cost_rate_when_active
        elapsed = 0.0
        completed_cycles = 0
        current_active_blocks = 0
        current_active_time = 0.0
        current_active_reward = 0.0
        current_active_cost = 0.0
        current_idle_blocks = 0
        current_idle_time = 0.0
        current_exit_difficulty = float("nan")
        total_active_blocks = 0
        total_active_time = 0.0
        total_active_reward = 0.0
        total_active_cost = 0.0
        total_idle_blocks = 0
        total_idle_time = 0.0
        exit_difficulty_sum = 0.0
        reentry_difficulty_sum = 0.0
        trace: List[TracePoint] = []

        for height in range(int(cfg.blocks_per_run)):
            network_hash = h_active if active else cfg.h_net
            start_time = float(elapsed)
            interval = float(rng.exponential(scale=difficulty / network_hash))
            elapsed += interval

            csp_reward = 0.0
            csp_cost = 0.0
            if active:
                if float(rng.random()) < share:
                    csp_reward = block_reward
                csp_cost = active_cost_rate * interval
                current_active_blocks += 1
                current_active_time += interval
                current_active_reward += csp_reward
                current_active_cost += csp_cost
            else:
                current_idle_blocks += 1
                current_idle_time += interval

            next_difficulty = float(self.daa.next_difficulty(difficulty, interval, cfg.tau))
            eq_hash_after = float(next_difficulty / cfg.tau)
            if trace_limit > 0 and height < trace_limit:
                phase = "active" if active else "idle"
                eq_hash_before = float(difficulty / cfg.tau)
                u_before = eq_hash_to_u(eq_hash_before, cfg.h_net)
                u_after = eq_hash_to_u(eq_hash_after, cfg.h_net)
                gross_rate_multiple = network_hash / eq_hash_before if active else 0.0
                baseline_rate_multiple = 1.0
                cost_rate_multiple = cfg.cost_multiplier if active else 0.0
                net_rate_multiple = gross_rate_multiple - cost_rate_multiple
                baseline_reward_rate = cfg.normal_csp_baseline_revenue_rate
                expected_reward_rate = baseline_reward_rate * gross_rate_multiple
                cost_rate = active_cost_rate if active else 0.0
                expected_net_rate = expected_reward_rate - cost_rate
                cumulative_reward = current_active_reward
                cumulative_cost = current_active_cost
                cumulative_profit = current_active_reward - current_active_cost
                trace.append(
                    TracePoint(
                        height=int(height),
                        phase=phase,
                        active=bool(active),
                        start_time=start_time,
                        end_time=float(elapsed),
                        interval=float(interval),
                        network_hash=network_hash,
                        difficulty_before=float(difficulty),
                        difficulty_after=float(next_difficulty),
                        eq_hash_before=eq_hash_before,
                        eq_hash_after=eq_hash_after,
                        u_before=u_before,
                        u_after=u_after,
                        gross_rate_multiple=gross_rate_multiple,
                        baseline_rate_multiple=baseline_rate_multiple,
                        cost_rate_multiple=cost_rate_multiple,
                        net_rate_multiple=net_rate_multiple,
                        expected_reward_rate=expected_reward_rate,
                        baseline_reward_rate=baseline_reward_rate,
                        cost_rate=cost_rate,
                        expected_net_rate=expected_net_rate,
                        csp_reward=float(csp_reward),
                        csp_cost=float(csp_cost),
                        cumulative_reward=cumulative_reward,
                        cumulative_cost=cumulative_cost,
                        cumulative_profit=cumulative_profit,
                    )
                )

            difficulty = next_difficulty
            next_active = self.strategy(cfg, active, eq_hash_after, height + 1, elapsed)
            if active and not next_active:
                current_exit_difficulty = float(next_difficulty)
            elif not active and next_active:
                completed_cycles += 1
                total_active_blocks += current_active_blocks
                total_active_time += current_active_time
                total_active_reward += current_active_reward
                total_active_cost += current_active_cost
                total_idle_blocks += current_idle_blocks
                total_idle_time += current_idle_time
                exit_difficulty_sum += current_exit_difficulty
                reentry_difficulty_sum += float(next_difficulty)

                current_active_blocks = 0
                current_active_time = 0.0
                current_active_reward = 0.0
                current_active_cost = 0.0
                current_idle_blocks = 0
                current_idle_time = 0.0
                current_exit_difficulty = float("nan")
            active = next_active

        return CycleResult(
            seed=int(seed),
            completed_cycles=completed_cycles,
            simulated_blocks=int(cfg.blocks_per_run),
            simulated_time=float(elapsed),
            total_active_blocks=total_active_blocks,
            total_active_time=total_active_time,
            total_active_reward=total_active_reward,
            total_active_cost=total_active_cost,
            total_idle_blocks=total_idle_blocks,
            total_idle_time=total_idle_time,
            exit_difficulty_sum=exit_difficulty_sum,
            reentry_difficulty_sum=reentry_difficulty_sum,
            scenario=cfg,
            trace=trace,
        )

    def run_many(
        self,
        *,
        trace_limit: int = 0,
        trace_all_repetitions: bool = False,
        show_progress: bool = True,
        progress_label: str = "simulation",
        progress_stream=None,
        num_processes: int = None,
    ) -> tuple[MonteCarloSummary, List[CycleResult]]:
        seeds = derived_seeds(self.scenario.base_seed, self.scenario.repetitions)
        records: List[CycleResult] = []
        stream = sys.stdout if progress_stream is None else progress_stream
        is_terminal = bool(getattr(stream, "isatty", lambda: False)())
        step = max(1, len(seeds) // 50)

        if num_processes is None:
            num_processes = max(1, os.cpu_count() or 1)

        if show_progress:
            _emit_progress(0, len(seeds), label=progress_label, stream=stream, is_terminal=is_terminal)

        if num_processes == 1:
            # 串行模式，保持原有行为
            for index, seed in enumerate(seeds):
                effective_trace_limit = trace_limit if (trace_all_repetitions or index == 0) else 0
                records.append(self.run_one(seed, trace_limit=effective_trace_limit))
                completed = index + 1
                if show_progress and (completed == len(seeds) or completed % step == 0):
                    _emit_progress(completed, len(seeds), label=progress_label, stream=stream, is_terminal=is_terminal)
        else:
            # 并行模式
            records = [None] * len(seeds)
            completed_count = 0

            with concurrent.futures.ProcessPoolExecutor(max_workers=num_processes) as executor:
                futures = [
                    executor.submit(_worker, (self, i, seed, trace_limit, trace_all_repetitions))
                    for i, seed in enumerate(seeds)
                ]

                for future in concurrent.futures.as_completed(futures):
                    index, result = future.result()
                    records[index] = result
                    completed_count += 1
                    if show_progress and (completed_count == len(seeds) or completed_count % step == 0):
                        _emit_progress(completed_count, len(seeds), label=progress_label, stream=stream, is_terminal=is_terminal)

        completed = [record for record in records if record.cycle_complete]
        summary = MonteCarloSummary(
            completion_rate=float(len(completed) / self.scenario.repetitions),
            metrics=_summarize_completed(completed),
        )
        return summary, records

    def scenario_report(self) -> Dict[str, float]:
        cfg = self.scenario
        return {
            "tau": float(cfg.tau),
            "h_net": float(cfg.h_net),
            "h_csp": float(cfg.h_csp),
            "h_active": float(cfg.h_active),
            "network_revenue_rate": float(cfg.network_revenue_rate),
            "block_reward": float(cfg.block_reward),
            "unit_hash_revenue_rate": float(cfg.unit_hash_revenue_rate),
            "entry_eq_hash": float(cfg.entry_eq_hash),
            "exit_eq_hash": float(cfg.exit_eq_hash),
            "reentry_eq_hash": float(cfg.resolved_reentry_eq_hash),
            "entry_u": eq_hash_to_u(cfg.entry_eq_hash, cfg.h_net),
            "exit_u": eq_hash_to_u(cfg.exit_eq_hash, cfg.h_net),
            "reentry_u": eq_hash_to_u(cfg.resolved_reentry_eq_hash, cfg.h_net),
            "normal_csp_reward_per_block": float(cfg.normal_csp_reward_per_block),
            "normal_csp_baseline_revenue_rate": float(cfg.normal_csp_baseline_revenue_rate),
            "normal_csp_baseline_revenue_multiple": 1.0,
            "cost_multiplier": float(cfg.cost_multiplier),
            "repetitions": float(cfg.repetitions),
            "blocks_per_run": float(cfg.blocks_per_run),
            "cost_rate_multiple": float(cfg.cost_multiplier),
            "cost_rate_when_active": float(cfg.cost_rate_when_active),
            "cost_per_hash_per_sec": float(cfg.cost_per_hash_per_sec),
            "always_on_net_profit_rate": float(cfg.always_on_net_profit_rate),
            "always_on_net_profit_multiple": float(1.0 - cfg.cost_multiplier),
            "entry_revenue_multiple": float(cfg.h_active / cfg.entry_eq_hash),
            "exit_revenue_multiple": float(cfg.h_active / cfg.exit_eq_hash),
        }


def trace_records_as_dicts(records: Sequence[CycleResult]) -> List[Dict[str, float]]:
    rows: List[Dict[str, float]] = []
    for rep_index, record in enumerate(records):
        for point in record.trace:
            row = point.as_dict()
            row["rep_index"] = float(rep_index)
            row["seed"] = float(record.seed)
            row["completed_cycles"] = float(record.completed_cycles)
            row["cycle_complete"] = float(record.cycle_complete)
            rows.append(row)
    return rows
