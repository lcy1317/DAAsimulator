from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

import numpy as np


@dataclass(frozen=True)
class AsertPulseTheoryConfig:
    tau: float = 60.0
    tau_half: float = 1800.0
    h_net: float = 100.0
    h_csp: float = 100.0
    entry_eq_hash: float = 100.0
    exit_eq_hash: float = 180.0
    reentry_eq_hash: float = 100.0

    @property
    def h_active(self) -> float:
        return float(self.h_net + self.h_csp)


@dataclass(frozen=True)
class AsertDiscreteApproxConfig:
    grid_size: int = 2000
    idle_grid_size: int = 2000
    u_upper: Optional[float] = None
    u_lower: Optional[float] = None


def _require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive.")


def validate_config(cfg: AsertPulseTheoryConfig) -> None:
    _require_positive("tau", cfg.tau)
    _require_positive("tau_half", cfg.tau_half)
    _require_positive("h_net", cfg.h_net)
    _require_positive("h_csp", cfg.h_csp)
    _require_positive("entry_eq_hash", cfg.entry_eq_hash)
    _require_positive("exit_eq_hash", cfg.exit_eq_hash)
    _require_positive("reentry_eq_hash", cfg.reentry_eq_hash)
    if cfg.entry_eq_hash >= cfg.h_active:
        raise ValueError("entry_eq_hash must be smaller than h_net + h_csp.")
    if cfg.exit_eq_hash <= cfg.entry_eq_hash:
        raise ValueError("exit_eq_hash must be larger than entry_eq_hash.")
    if cfg.exit_eq_hash >= cfg.h_active:
        raise ValueError("exit_eq_hash must be smaller than h_net + h_csp.")
    if cfg.reentry_eq_hash >= cfg.exit_eq_hash:
        raise ValueError("reentry_eq_hash must be smaller than exit_eq_hash.")


def validate_discrete_config(cfg: AsertDiscreteApproxConfig) -> None:
    if cfg.grid_size < 100:
        raise ValueError("grid_size must be at least 100.")
    if cfg.idle_grid_size < 100:
        raise ValueError("idle_grid_size must be at least 100.")
    if cfg.u_upper is not None and cfg.u_upper <= 0:
        raise ValueError("u_upper must be positive.")
    if cfg.u_lower is not None and cfg.u_lower <= 0:
        raise ValueError("u_lower must be positive.")


def normalized_cost_coefficient(
    tau: float,
    h_csp: float,
    reward_per_block: float,
    cost_per_hash_per_sec: float,
) -> float:
    _require_positive("tau", tau)
    _require_positive("h_csp", h_csp)
    _require_positive("reward_per_block", reward_per_block)
    if cost_per_hash_per_sec < 0:
        raise ValueError("cost_per_hash_per_sec must be non-negative.")
    return float(cost_per_hash_per_sec * h_csp * tau / reward_per_block)


def eq_hash_to_u(eq_hash: float, h_base: float) -> float:
    _require_positive("eq_hash", eq_hash)
    _require_positive("h_base", h_base)
    return float(h_base / eq_hash)


def u_to_eq_hash(u: float, h_base: float) -> float:
    _require_positive("u", u)
    _require_positive("h_base", h_base)
    return float(h_base / u)


def asert_transition_cdf(z: float, u: float, m: float, tau: float, tau_half: float) -> float:
    _require_positive("u", u)
    _require_positive("m", m)
    _require_positive("tau", tau)
    _require_positive("tau_half", tau_half)
    a = math.pow(2.0, -tau / tau_half)
    if z <= a * u:
        return 0.0
    beta = m * u * tau_half / (tau * math.log(2.0))
    return float(1.0 - math.pow((a * u) / z, beta))


def _edge_cdf(
    cfg: AsertPulseTheoryConfig, nodes: np.ndarray, edges: np.ndarray, m: float
) -> np.ndarray:
    """Evaluate asert_transition_cdf once per grid edge, sharing adjacent endpoints."""
    a = math.pow(2.0, -cfg.tau / cfg.tau_half)
    beta = m * nodes[:, None] * cfg.tau_half / (cfg.tau * math.log(2.0))
    ratio = (a * nodes[:, None]) / edges
    # CDF = 0 below support. Clipping before exponentiation also avoids overflow.
    np.minimum(ratio, 1.0, out=ratio)
    np.float_power(ratio, beta, out=ratio)
    return 1.0 - ratio


def _intervals(cdf: np.ndarray) -> np.ndarray:
    return np.maximum(0.0, np.diff(cdf, axis=1))


def _row_sums(matrix: np.ndarray) -> np.ndarray:
    # Preserve the original left-to-right additions when assigning tail mass.
    return np.cumsum(matrix, axis=1)[:, -1]


def _resolve_u_upper(cfg: AsertPulseTheoryConfig, approx: AsertDiscreteApproxConfig) -> float:
    if approx.u_upper is not None:
        return float(approx.u_upper)
    u_entry = eq_hash_to_u(cfg.entry_eq_hash, cfg.h_net)
    u_reentry = eq_hash_to_u(cfg.reentry_eq_hash, cfg.h_net)
    u_start = max(u_entry, u_reentry)
    return float(max(1.5 * u_start, u_start + 0.75))


def _resolve_u_lower(cfg: AsertPulseTheoryConfig, approx: AsertDiscreteApproxConfig) -> float:
    if approx.u_lower is not None:
        return float(approx.u_lower)
    u_out = eq_hash_to_u(cfg.exit_eq_hash, cfg.h_net)
    a = math.pow(2.0, -cfg.tau / cfg.tau_half)
    return float(max(0.2 * u_out, math.pow(a, 40.0) * u_out))


class UnreachableExitError(ValueError):
    """The active midpoint grid is too coarse to cross the exit boundary."""


def _active_transition_matrix(
    cfg: AsertPulseTheoryConfig,
    approx: AsertDiscreteApproxConfig,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float]:
    validate_config(cfg)
    validate_discrete_config(approx)

    g = cfg.h_active / cfg.h_net
    u_out = eq_hash_to_u(cfg.exit_eq_hash, cfg.h_net)
    u_upper = _resolve_u_upper(cfg, approx)
    if u_upper <= u_out:
        raise ValueError("u_upper must be larger than the active exit threshold.")

    edges = np.linspace(u_out, u_upper, int(approx.grid_size) + 1, dtype=float)
    nodes = 0.5 * (edges[:-1] + edges[1:])
    cdf = _edge_cdf(cfg, nodes, edges, g)
    if not np.any(cdf[:, 0] > 0):
        raise UnreachableExitError(
            f"No active grid node can exit at H_out={cfg.exit_eq_hash:g}. "
            f"Increase grid_size above {approx.grid_size}."
        )
    p = _intervals(cdf)
    p[:, -1] += np.maximum(0.0, 1.0 - cdf[:, 0] - _row_sums(p))

    return nodes, edges, p, g, u_out


def _point_mass_on_grid(edges: np.ndarray, value: float) -> np.ndarray:
    dist = np.zeros(edges.size - 1, dtype=float)
    idx = int(np.searchsorted(edges, float(value), side="right") - 1)
    idx = max(0, min(idx, dist.size - 1))
    dist[idx] = 1.0
    return dist


def discrete_active_phase_report(
    cfg: AsertPulseTheoryConfig,
    approx: AsertDiscreteApproxConfig = AsertDiscreteApproxConfig(),
) -> Dict[str, float]:
    cycle = _steady_cycle_components(cfg, approx, normalized_cost=0.0)
    expected_blocks = float(cycle["active_blocks"])
    expected_time = float(cycle["active_time_seconds"])

    return {
        "active_time_seconds": expected_time,
        "active_time_minutes": expected_time / 60.0,
        "active_blocks": expected_blocks,
        "active_avg_interval_seconds": expected_time / expected_blocks,
        "exit_threshold_u": float(cycle["exit_threshold_u"]),
        "entry_u": eq_hash_to_u(cfg.entry_eq_hash, cfg.h_net),
        "reentry_u": float(cycle["reentry_u"]),
        "active_start_u_mean": float(cycle["active_start_u_mean"]),
        "u_upper": float(cycle["u_upper"]),
        "grid_size": float(cycle["active_grid_size"]),
    }


def discrete_active_profit_report(
    cfg: AsertPulseTheoryConfig,
    approx: AsertDiscreteApproxConfig = AsertDiscreteApproxConfig(),
    *,
    normalized_cost: float = 0.0,
    reward_per_block: float = 1.0,
) -> Dict[str, float]:
    if normalized_cost < 0:
        raise ValueError("normalized_cost must be non-negative.")
    _require_positive("reward_per_block", reward_per_block)

    cycle = _steady_cycle_components(cfg, approx, normalized_cost=normalized_cost)
    expected_profit_normalized = float(cycle["active_profit_normalized"])
    return {
        "active_profit_normalized": expected_profit_normalized,
        "active_profit": reward_per_block * expected_profit_normalized,
        "normalized_cost": float(normalized_cost),
        "reward_per_block": float(reward_per_block),
    }


def _build_idle_edges(cfg: AsertPulseTheoryConfig, approx: AsertDiscreteApproxConfig) -> np.ndarray:
    u_reentry = eq_hash_to_u(cfg.reentry_eq_hash, cfg.h_net)
    u_out = eq_hash_to_u(cfg.exit_eq_hash, cfg.h_net)
    u_lower = _resolve_u_lower(cfg, approx)
    if not (0.0 < u_lower < u_out < u_reentry):
        raise ValueError("Require 0 < u_lower < u_out < u_reentry for idle discretization.")

    n_total = int(approx.idle_grid_size)
    n_low = max(1, int(round(n_total * (u_out - u_lower) / (u_reentry - u_lower))))
    n_high = max(1, n_total - n_low)

    low = np.linspace(u_lower, u_out, n_low + 1, dtype=float)
    high = np.linspace(u_out, u_reentry, n_high + 1, dtype=float)[1:]
    return np.concatenate([low, high])


def _idle_waiting_matrix(
    cfg: AsertPulseTheoryConfig,
    approx: AsertDiscreteApproxConfig,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float, int]:
    validate_config(cfg)
    validate_discrete_config(approx)

    u_reentry = eq_hash_to_u(cfg.reentry_eq_hash, cfg.h_net)
    u_out = eq_hash_to_u(cfg.exit_eq_hash, cfg.h_net)
    edges = _build_idle_edges(cfg, approx)
    nodes = 0.5 * (edges[:-1] + edges[1:])
    n_exit_bins = int(np.searchsorted(edges, u_out, side="right") - 1)
    if n_exit_bins <= 0:
        raise ValueError("Idle discretization must contain exit bins.")

    cdf = _edge_cdf(cfg, nodes, edges, 1.0)
    q = _intervals(cdf)
    row_sum = _row_sums(q) + cdf[:, 0]
    q[:, 0] += cdf[:, 0]
    q_recover = np.maximum(0.0, 1.0 - cdf[:, -1])
    q[:, -1] += np.maximum(0.0, 1.0 - q_recover - row_sum)

    return nodes, edges, q, u_reentry, u_out, n_exit_bins


def _active_to_idle_matrix(
    cfg: AsertPulseTheoryConfig,
    nodes_a: np.ndarray,
    edges_b: np.ndarray,
    g: float,
    n_exit_bins: int,
) -> np.ndarray:
    p_ao = np.zeros((nodes_a.size, edges_b.size - 1), dtype=float)
    cdf = _edge_cdf(cfg, nodes_a, edges_b[:n_exit_bins + 1], g)
    p_ao[:, :n_exit_bins] = _intervals(cdf)
    p_ao[:, 0] += cdf[:, 0]
    return p_ao


def _idle_to_active_matrix(
    cfg: AsertPulseTheoryConfig,
    nodes_b: np.ndarray,
    edges_a: np.ndarray,
    u_reentry: float,
) -> np.ndarray:
    # Bins entirely below re-entry have two identical endpoints and zero mass.
    cdf = _edge_cdf(cfg, nodes_b, np.maximum(edges_a, u_reentry), 1.0)
    q_ba = _intervals(cdf)
    high_tail = np.maximum(0.0, 1.0 - cdf[:, -1])
    row_sum = _row_sums(q_ba) + high_tail
    q_ba[:, -1] += high_tail
    recover_prob = np.maximum(0.0, 1.0 - cdf[:, 0])
    adjust = (row_sum > 0.0) & (np.abs(row_sum - recover_prob) > 1e-10)
    q_ba[adjust] *= (recover_prob[adjust] / row_sum[adjust])[:, None]
    return q_ba


def _stationary_distribution(kernel: np.ndarray, initial: np.ndarray) -> np.ndarray:
    dist = np.asarray(initial, dtype=float)
    total = float(dist.sum())
    if total <= 0.0:
        dist = np.full(kernel.shape[0], 1.0 / kernel.shape[0], dtype=float)
    else:
        dist = dist / total

    for _ in range(10000):
        next_dist = dist @ kernel
        next_total = float(next_dist.sum())
        if next_total <= 0.0:
            break
        next_dist = next_dist / next_total
        if float(np.max(np.abs(next_dist - dist))) < 1e-13:
            return next_dist
        dist = next_dist
    return dist


def _steady_cycle_components(
    cfg: AsertPulseTheoryConfig,
    approx: AsertDiscreteApproxConfig,
    *,
    normalized_cost: float,
) -> Dict[str, float]:
    validate_config(cfg)
    validate_discrete_config(approx)

    nodes_a, edges_a, p_aa, g, u_out = _active_transition_matrix(cfg, approx)
    nodes_b, edges_b, q_bb, u_reentry, _, n_exit_bins = _idle_waiting_matrix(cfg, approx)

    identity_a = np.eye(nodes_a.size, dtype=float)
    identity_b = np.eye(nodes_b.size, dtype=float)
    p_ao = _active_to_idle_matrix(cfg, nodes_a, edges_b, g, n_exit_bins)
    q_ba = _idle_to_active_matrix(cfg, nodes_b, edges_a, u_reentry)

    active_to_idle = np.linalg.solve(identity_a - p_aa, p_ao)
    idle_to_active = np.linalg.solve(identity_b - q_bb, q_ba)
    cycle_kernel = active_to_idle @ idle_to_active

    threshold_start = _point_mass_on_grid(edges_a, u_reentry)
    active_start = _stationary_distribution(cycle_kernel, threshold_start)

    active_block_vec = np.linalg.solve(identity_a - p_aa, np.ones(nodes_a.size, dtype=float))
    active_time_step = np.asarray([cfg.tau / (g * float(u)) for u in nodes_a], dtype=float)
    active_time_vec = np.linalg.solve(identity_a - p_aa, active_time_step)
    reward_step = np.asarray([1.0 - normalized_cost / (g * float(u)) for u in nodes_a], dtype=float)
    active_profit_vec = np.linalg.solve(identity_a - p_aa, reward_step)

    exit_distribution = active_start @ active_to_idle
    idle_block_vec = np.linalg.solve(identity_b - q_bb, np.ones(nodes_b.size, dtype=float))
    idle_time_step = np.asarray([cfg.tau / float(u) for u in nodes_b], dtype=float)
    idle_time_vec = np.linalg.solve(identity_b - q_bb, idle_time_step)

    active_blocks = float(active_start @ active_block_vec)
    active_time_seconds = float(active_start @ active_time_vec)
    active_profit_normalized = float(active_start @ active_profit_vec)
    idle_blocks = float(exit_distribution @ idle_block_vec)
    idle_time_seconds = float(exit_distribution @ idle_time_vec)

    return {
        "active_time_seconds": active_time_seconds,
        "active_time_minutes": active_time_seconds / 60.0,
        "active_blocks": active_blocks,
        "idle_time_seconds": idle_time_seconds,
        "idle_time_minutes": idle_time_seconds / 60.0,
        "idle_blocks": idle_blocks,
        "cycle_time_seconds": active_time_seconds + idle_time_seconds,
        "cycle_time_minutes": (active_time_seconds + idle_time_seconds) / 60.0,
        "cycle_blocks": active_blocks + idle_blocks,
        "active_avg_interval_seconds": active_time_seconds / active_blocks,
        "idle_avg_interval_seconds": idle_time_seconds / idle_blocks,
        "active_profit_normalized": active_profit_normalized,
        "exit_threshold_u": float(u_out),
        "entry_u": eq_hash_to_u(cfg.entry_eq_hash, cfg.h_net),
        "reentry_u": float(u_reentry),
        "active_start_u_mean": float(active_start @ nodes_a),
        "u_lower": float(edges_b[0]),
        "u_upper": float(edges_a[-1]),
        "active_grid_size": float(nodes_a.size),
        "idle_grid_size": float(nodes_b.size),
    }


def discrete_cycle_report(
    cfg: AsertPulseTheoryConfig,
    approx: AsertDiscreteApproxConfig = AsertDiscreteApproxConfig(),
) -> Dict[str, float]:
    cycle = _steady_cycle_components(cfg, approx, normalized_cost=0.0)
    return {
        key: value
        for key, value in cycle.items()
        if key
        in {
            "active_time_seconds",
            "active_time_minutes",
            "active_blocks",
            "idle_time_seconds",
            "idle_time_minutes",
            "idle_blocks",
            "cycle_time_seconds",
            "cycle_time_minutes",
            "cycle_blocks",
            "active_avg_interval_seconds",
            "idle_avg_interval_seconds",
            "u_lower",
            "u_upper",
            "active_grid_size",
            "idle_grid_size",
        }
    }


def discrete_profit_rate_report(
    cfg: AsertPulseTheoryConfig,
    approx: AsertDiscreteApproxConfig = AsertDiscreteApproxConfig(),
    *,
    normalized_cost: float = 0.0,
    reward_per_block: float = 1.0,
) -> Dict[str, float]:
    cycle = _steady_cycle_components(cfg, approx, normalized_cost=normalized_cost)
    cycle_time_seconds = float(cycle["cycle_time_seconds"])
    profit_per_cycle_normalized = float(cycle["active_profit_normalized"])
    profit_per_cycle = reward_per_block * profit_per_cycle_normalized
    return {
        **{
            key: value
            for key, value in cycle.items()
            if key != "active_profit_normalized"
        },
        "active_profit_normalized": profit_per_cycle_normalized,
        "active_profit": profit_per_cycle,
        "normalized_cost": float(normalized_cost),
        "reward_per_block": float(reward_per_block),
        "profit_rate_per_second": profit_per_cycle / cycle_time_seconds,
        "profit_rate_per_hour": 3600.0 * profit_per_cycle / cycle_time_seconds,
        "profit_rate_normalized_per_second": profit_per_cycle_normalized / cycle_time_seconds,
        "profit_rate_normalized_per_hour": 3600.0 * profit_per_cycle_normalized / cycle_time_seconds,
    }
