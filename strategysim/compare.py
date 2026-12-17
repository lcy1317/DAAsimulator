from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple

import pandas as pd

from simulator import ASERTDAA, PulseMiningSimulator, PulseScenario
from .theory import AsertDiscreteApproxConfig, AsertPulseTheoryConfig, discrete_cycle_report


@dataclass(frozen=True)
class TheoryVsSimConfig:
    tau: float = 60.0
    tau_half: float = 1800.0
    h_net: float = 100.0
    h_csp: float = 100.0
    entry_eq_hash: float = 100.0
    exit_eq_hash: float = 150.0
    reentry_eq_hash: float = 100.0
    grid_size: int = 2500
    idle_grid_size: int = 2500
    u_upper: float | None = None
    u_lower: float | None = None
    reps: int = 10000
    blocks: int = 50000
    seed: int = 12345
    sim_output_dir: str = "strategysim_compare"
    jobs: int = 1


def _safe_rel_err(sim_value: float, theory_value: float) -> float:
    if abs(theory_value) <= 1e-12:
        return float("nan")
    return float((sim_value - theory_value) / theory_value)


def _run_threshold_cycle(cfg: TheoryVsSimConfig) -> pd.DataFrame:
    scenario = PulseScenario(
        tau=cfg.tau, h_net=cfg.h_net, h_csp=cfg.h_csp,
        entry_eq_hash=cfg.entry_eq_hash, exit_eq_hash=cfg.exit_eq_hash,
        reentry_eq_hash=cfg.reentry_eq_hash, repetitions=cfg.reps,
        blocks_per_run=cfg.blocks, base_seed=cfg.seed,
    )
    simulator = PulseMiningSimulator(scenario, ASERTDAA(tau_half=cfg.tau_half))
    _, records = simulator.run_many(num_processes=cfg.jobs, show_progress=False)
    frame = pd.DataFrame.from_records([record.as_dict() for record in records])
    output_dir = Path(__file__).resolve().parent / "results" / cfg.sim_output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    frame.to_csv(output_dir / "asert_threshold_cycle_per_run.csv", index=False)
    completed = frame[frame["completed_cycles"] > 0]
    if completed.empty:
        raise ValueError("No complete cycles. Increase --blocks or adjust thresholds.")
    return completed


def compare_theory_vs_daasim(cfg: TheoryVsSimConfig) -> Tuple[Dict[str, float], Dict[str, float], pd.DataFrame]:
    theory_cfg = AsertPulseTheoryConfig(
        tau=cfg.tau,
        tau_half=cfg.tau_half,
        h_net=cfg.h_net,
        h_csp=cfg.h_csp,
        entry_eq_hash=cfg.entry_eq_hash,
        exit_eq_hash=cfg.exit_eq_hash,
        reentry_eq_hash=cfg.reentry_eq_hash,
    )
    approx_cfg = AsertDiscreteApproxConfig(
        grid_size=cfg.grid_size,
        idle_grid_size=cfg.idle_grid_size,
        u_upper=cfg.u_upper,
        u_lower=cfg.u_lower,
    )

    cycle_report = discrete_cycle_report(theory_cfg, approx_cfg)
    theory = {
        "active_time_minutes": float(cycle_report["active_time_minutes"]),
        "active_blocks": float(cycle_report["active_blocks"]),
        "idle_time_minutes": float(cycle_report["idle_time_minutes"]),
        "idle_blocks": float(cycle_report["idle_blocks"]),
        "cycle_time_minutes": float(cycle_report["cycle_time_minutes"]),
        "cycle_blocks": float(cycle_report["cycle_blocks"]),
        "active_avg_interval_seconds": float(cycle_report["active_avg_interval_seconds"]),
        "idle_avg_interval_seconds": float(cycle_report["idle_avg_interval_seconds"]),
    }

    df = _run_threshold_cycle(cfg)
    sim = {
        "active_time_minutes": float(df["active_time"].mean() / 60.0),
        "active_blocks": float(df["active_blocks"].mean()),
        "idle_time_minutes": float(df["idle_time"].mean() / 60.0),
        "idle_blocks": float(df["idle_blocks"].mean()),
        "cycle_time_minutes": float(df["cycle_time"].mean() / 60.0),
        "cycle_blocks": float(df["cycle_blocks"].mean()),
        "active_avg_interval_seconds": float(df["active_time"].mean() / df["active_blocks"].mean()),
        "idle_avg_interval_seconds": float(df["idle_time"].mean() / df["idle_blocks"].mean()),
    }

    rows = []
    for metric in theory.keys():
        rows.append(
            {
                "metric": metric,
                "theory": theory[metric],
                "simulation": sim[metric],
                "relative_error": _safe_rel_err(sim[metric], theory[metric]),
            }
        )
    return theory, sim, pd.DataFrame.from_records(rows)
