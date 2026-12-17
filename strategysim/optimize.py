from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, Tuple

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .theory import (
    AsertDiscreteApproxConfig,
    AsertPulseTheoryConfig,
    discrete_profit_rate_report,
    eq_hash_to_u,
    normalized_cost_coefficient,
)


@dataclass(frozen=True)
class ThresholdSearchConfig:
    tau: float = 60.0
    tau_half: float = 1800.0
    h_net: float = 100.0
    h_csp: float = 100.0
    reentry_eq_hash: float | None = None
    reward_per_block: float = 1.0
    cost_per_hash_per_sec: float = 0.0
    normalized_cost: float | None = None
    entry_min_eq_hash: float = 100.1
    entry_max_eq_hash: float = 199.0
    exit_min_eq_hash: float = 101.0
    exit_max_eq_hash: float = 199.9
    eq_hash_step: float = 1.0
    entry_step: float | None = None
    exit_step: float | None = None
    grid_size: int = 500
    idle_grid_size: int = 500
    u_upper: float | None = None
    u_lower: float | None = None
    output_dir: str = "threshold_search"


def _strategysim_root() -> str:
    return os.path.abspath(os.path.dirname(__file__))


def _resolve_output_dir(output_dir: str) -> str:
    if os.path.isabs(output_dir):
        return output_dir
    return os.path.join(_strategysim_root(), "results", output_dir)


def _resolved_normalized_cost(cfg: ThresholdSearchConfig) -> float:
    if cfg.normalized_cost is not None:
        if cfg.normalized_cost < 0:
            raise ValueError("normalized_cost must be non-negative.")
        return float(cfg.normalized_cost)
    return normalized_cost_coefficient(
        tau=cfg.tau,
        h_csp=cfg.h_csp,
        reward_per_block=cfg.reward_per_block,
        cost_per_hash_per_sec=cfg.cost_per_hash_per_sec,
    )


def _make_axis(lower: float, upper: float, step: float) -> np.ndarray:
    if step <= 0:
        raise ValueError("grid step must be positive.")
    n = int(np.floor((upper - lower) / step)) + 1
    values = lower + step * np.arange(n, dtype=float)
    if values.size == 0 or values[-1] < upper - 1e-12:
        values = np.append(values, upper)
    return np.asarray(values, dtype=float)


def _candidate_grids(cfg: ThresholdSearchConfig) -> Tuple[np.ndarray, np.ndarray]:
    h_active = cfg.h_net + cfg.h_csp
    if not (cfg.h_net < cfg.entry_min_eq_hash < h_active):
        raise ValueError("entry_min_eq_hash must lie in (h_net, h_net + h_csp).")
    if not (cfg.h_net < cfg.entry_max_eq_hash < h_active):
        raise ValueError("entry_max_eq_hash must lie in (h_net, h_net + h_csp).")
    if not (cfg.h_net < cfg.exit_min_eq_hash < h_active):
        raise ValueError("exit_min_eq_hash must lie in (h_net, h_net + h_csp).")
    if not (cfg.h_net < cfg.exit_max_eq_hash < h_active):
        raise ValueError("exit_max_eq_hash must lie in (h_net, h_net + h_csp).")
    if cfg.entry_min_eq_hash >= cfg.entry_max_eq_hash:
        raise ValueError("entry_min_eq_hash must be smaller than entry_max_eq_hash.")
    if cfg.exit_min_eq_hash >= cfg.exit_max_eq_hash:
        raise ValueError("exit_min_eq_hash must be smaller than exit_max_eq_hash.")
    entry_step = cfg.entry_step if cfg.entry_step is not None else cfg.eq_hash_step
    exit_step = cfg.exit_step if cfg.exit_step is not None else cfg.eq_hash_step
    entries = _make_axis(cfg.entry_min_eq_hash, cfg.entry_max_eq_hash, float(entry_step))
    exits = _make_axis(cfg.exit_min_eq_hash, cfg.exit_max_eq_hash, float(exit_step))
    return entries, exits


def threshold_profit_grid(cfg: ThresholdSearchConfig) -> Tuple[pd.DataFrame, Dict[str, float], str, str]:
    entries, exits = _candidate_grids(cfg)
    cost_norm = _resolved_normalized_cost(cfg)
    approx = AsertDiscreteApproxConfig(
        grid_size=cfg.grid_size,
        idle_grid_size=cfg.idle_grid_size,
        u_upper=cfg.u_upper,
        u_lower=cfg.u_lower,
    )

    rows = []
    for entry_eq_hash in entries:
        for exit_eq_hash in exits:
            if exit_eq_hash <= entry_eq_hash:
                continue
            reentry_eq_hash = float(entry_eq_hash) if cfg.reentry_eq_hash is None else float(min(cfg.reentry_eq_hash, entry_eq_hash))
            theory_cfg = AsertPulseTheoryConfig(
                tau=cfg.tau,
                tau_half=cfg.tau_half,
                h_net=cfg.h_net,
                h_csp=cfg.h_csp,
                entry_eq_hash=float(entry_eq_hash),
                exit_eq_hash=float(exit_eq_hash),
                reentry_eq_hash=reentry_eq_hash,
            )
            report = discrete_profit_rate_report(
                theory_cfg,
                approx,
                normalized_cost=cost_norm,
                reward_per_block=cfg.reward_per_block,
            )
            rows.append(
                {
                    "entry_eq_hash": float(entry_eq_hash),
                    "exit_eq_hash": float(exit_eq_hash),
                    "u_in": eq_hash_to_u(float(entry_eq_hash), cfg.h_net),
                    "u_out": eq_hash_to_u(float(exit_eq_hash), cfg.h_net),
                    **report,
                }
            )

    if not rows:
        raise ValueError("No feasible threshold pairs were generated.")

    df = pd.DataFrame.from_records(rows).sort_values("profit_rate_per_hour", ascending=False).reset_index(drop=True)
    best = dict(df.iloc[0].to_dict())

    out_dir = _resolve_output_dir(cfg.output_dir)
    os.makedirs(out_dir, exist_ok=True)
    csv_path = os.path.join(out_dir, "threshold_profit_grid.csv")
    png_path = os.path.join(out_dir, "threshold_profit_heatmap.png")
    df.to_csv(csv_path, index=False)

    entry_vals = np.sort(df["entry_eq_hash"].unique())
    exit_vals = np.sort(df["exit_eq_hash"].unique())
    z = np.full((exit_vals.size, entry_vals.size), np.nan, dtype=float)
    entry_index = {float(v): i for i, v in enumerate(entry_vals)}
    exit_index = {float(v): i for i, v in enumerate(exit_vals)}
    for row in df.itertuples(index=False):
        z[exit_index[float(row.exit_eq_hash)], entry_index[float(row.entry_eq_hash)]] = float(row.profit_rate_per_hour)

    fig, ax = plt.subplots(figsize=(8, 6))
    mesh = ax.pcolormesh(entry_vals, exit_vals, z, shading="nearest", cmap="viridis")
    fig.colorbar(mesh, ax=ax, label="Profit rate per hour")
    ax.plot([entry_vals.min(), entry_vals.max()], [entry_vals.min(), entry_vals.max()], linestyle="--", color="white", linewidth=1.0)
    ax.scatter([best["entry_eq_hash"]], [best["exit_eq_hash"]], color="red", marker="*", s=180, label="best")
    ax.set_xlabel("Entry equivalent hash")
    ax.set_ylabel("Exit equivalent hash")
    ax.set_title(f"ASERT threshold profit surface (c={cost_norm:.4f})")
    ax.legend(loc="upper left")
    fig.tight_layout()
    fig.savefig(png_path, dpi=180)
    plt.close(fig)

    best["normalized_cost"] = float(cost_norm)
    best["reentry_eq_hash"] = float(best["entry_eq_hash"]) if cfg.reentry_eq_hash is None else float(cfg.reentry_eq_hash)
    return df, best, csv_path, png_path
