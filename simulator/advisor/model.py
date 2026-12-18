"""Block-level policy search. Hash rates are in MH/s, time in seconds, money in USD."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math

import numpy as np

from ..daa import ASERTDAA, EMADAA
from ..pulse import PulseScenario, threshold_strategy
from .market import Market


@dataclass(frozen=True)
class Plan:
    capacity: float
    cost: float                       # USD per (MH/s) per powered hour
    pool_pct: float
    start_cost: float = 0.0           # fixed USD per activation
    minutes: float = 60
    steps: int = 10
    seed: int = 42

    def __post_init__(self):
        if not all(math.isfinite(x) for x in (self.capacity, self.cost, self.pool_pct,
                                               self.start_cost, self.minutes)):
            raise ValueError("Non-finite economics input.")
        if self.capacity <= 0 or self.cost < 0 or self.start_cost < 0 or not 0 <= self.pool_pct < 100:
            raise ValueError("Check capacity, nonnegative costs and pool percentage in [0, 100).")
        if self.minutes <= 0 or not 1 <= self.steps <= 50 or self.seed < 0:
            raise ValueError("Specify positive minutes, 1-50 capacity steps and a nonnegative seed.")

    @property
    def keep(self):
        return 1 - self.pool_pct / 100


def adjustment(m: Market):
    return ASERTDAA(m.parameter) if m.daa == "asert" else EMADAA(m.parameter)


def break_even(m, p):
    """Immediate marginal threshold excluding one-off startup costs."""
    return m.reward * p.keep * 3600 / (m.tau * p.cost) if p.cost else None


def _uncertainty(samples):
    return 1.96 * samples.std(axis=0, ddof=1) / math.sqrt(len(samples))


def window(m, p, loads, paths=8192):
    """Start now, stop once at marginal break-even or the wall-clock deadline."""
    rng = np.random.default_rng(np.random.SeedSequence([p.seed, 0]))
    daa = adjustment(m)
    limit = p.minutes * 60
    stop = break_even(m, p)
    h = np.asarray(loads)
    q = np.full((paths, len(h)), float(m.current))
    elapsed = np.zeros_like(q)
    blocks = np.zeros_like(q)
    running = np.ones_like(q, bool) if stop is None else q < stop
    started = running.copy()
    # Conditional on a network block, the provider's expected share is h/(B+h).
    # Sample block times jointly across loads, never pay a block after the deadline.
    for _ in range(200000):
        if not running.any():
            break
        dt = rng.standard_exponential((paths, 1)) * m.tau * q / (m.background + h)
        found = running & (elapsed + dt <= limit)
        elapsed = np.where(running, np.minimum(elapsed + dt, limit), elapsed)
        blocks += found
        q = np.where(found, daa.next_difficulties(q * m.tau, dt, m.tau) / m.tau, q)
        running = found if stop is None else found & (q < stop)
    else:
        raise ValueError("Window exceeds the simulation budget. Reduce its duration or capacity.")
    gross = blocks * (m.reward * h / (m.background + h))
    costs = elapsed * h * p.cost / 3600 + started * p.start_cost
    net = gross * p.keep - costs
    ci = _uncertainty(net)
    rows = []
    for i, size in enumerate(h):
        g, n = gross[:, i].mean(), net[:, i].mean()
        rows.append(dict(mh=float(size), minutes=float(elapsed[:, i].mean() / 60),
                         gross=float(g), pool=float(g * (1 - p.keep)), costs=float(costs[:, i].mean()),
                         net=float(n), half95=float(ci[i]), gross_per_mh_h=float(g / size * 3600 / limit),
                         net_per_mh_h=float(n / size * 3600 / limit)))
    return rows


def grid(m, loads):
    """Use a noise-scale floor so small miners still have distinct thresholds."""
    response = m.parameter / m.tau if m.daa == "asert" else m.parameter
    noise = m.background / math.sqrt(2 * max(1, response))
    for h in loads:
        yield (h, 0., 0.)  # continuous mining
        levels = m.background + max(h, noise) * np.r_[-0.6, -0.3, np.arange(21) / 20]
        levels = levels[levels > 0]
        for i, low in enumerate(levels):
            for high in levels[i + 1:]:
                yield (h, low, high)


def check_asert(m, p, best):
    """Independently price the selected cycle with the repository's discrete solver."""
    if m.daa != "asert" or best is None or best["mode"] != "pulse":
        return None
    h = best["mh"]
    total = m.background + h
    if best["exit"] >= total or m.parameter / m.tau > 120:
        return {"status": "outside_grid"}

    from strategysim.theory import (
        AsertDiscreteApproxConfig, AsertPulseTheoryConfig, UnreachableExitError,
        discrete_profit_rate_report,
    )
    config = AsertPulseTheoryConfig(tau=m.tau, tau_half=m.parameter, h_net=m.background,
                                    h_csp=h, entry_eq_hash=best["entry"], exit_eq_hash=best["exit"],
                                    reentry_eq_hash=best["entry"])
    block = m.reward * p.keep * h / total
    kappa = p.cost * h * m.tau / (3600 * block)
    rates = []
    try:
        for bins in (480, 960):
            row = discrete_profit_rate_report(config, AsertDiscreteApproxConfig(bins, bins),
                                              normalized_cost=kappa, reward_per_block=block)
            rates.append((row["active_profit"] - p.start_cost) * 3600 / row["cycle_time_seconds"])
    except (UnreachableExitError, np.linalg.LinAlgError, ZeroDivisionError):
        return {"status": "unresolved"}
    return {"status": "checked", "net_h_480": rates[0], "net_h_960": rates[1],
            "on_min": row["active_time_minutes"], "wait_min": row["idle_time_minutes"],
            "in_interval": bool(abs(rates[1] - best["net_h"]) <= best["half95"])}


def example_path(m, p, best):
    """A cold start followed by actual block-boundary decisions, with no burn-in."""
    pulse = best is not None and best["mode"] == "pulse"
    size = best["mh"] if best else 0.
    if pulse:
        cfg = PulseScenario(h_net=m.background, h_csp=size, tau=m.tau,
                            entry_eq_hash=best["entry"], exit_eq_hash=best["exit"])
    rng = np.random.default_rng(np.random.SeedSequence([p.seed, 3]))
    daa = adjustment(m)
    q, elapsed = m.current, 0.
    active = q < cfg.entry_eq_hash if pulse else bool(best)
    trace = [dict(minute=0., eq_mh=q, added_mh=size if active else 0.)]
    switches = 0
    daa.reset(q * m.tau)
    for i in range(10000 if pulse else 60):
        dt = rng.exponential(m.tau * q / (m.background + size * active))
        elapsed += dt
        q = daa.next_difficulty(q * m.tau, dt, m.tau) / m.tau
        following = threshold_strategy(cfg, active, q, i + 1, elapsed) if pulse else active
        switches += int(following != active)
        active = following
        trace.append(dict(minute=elapsed / 60, eq_mh=q, added_mh=size if active else 0.))
        if switches >= 8:
            break
    return trace


def first_switch(m, p, best, paths=4096):
    """Do not report a conditional mean that would discard uncompleted paths."""
    if not best or best["mode"] != "pulse":
        return None
    rng = np.random.default_rng(np.random.SeedSequence([p.seed, 4]))
    active = m.current < best["entry"]
    network = m.background + (best["mh"] if active else 0.)
    daa = adjustment(m)
    q = np.full(paths, float(m.current))
    elapsed = np.zeros_like(q)
    pending = np.arange(paths)
    for _ in range(10000):
        dt = rng.standard_exponential(pending.size) * m.tau * q / network
        elapsed[pending] += dt
        q = daa.next_difficulties(q * m.tau, dt, m.tau) / m.tau
        keep = q < best["exit"] if active else q >= best["entry"]
        pending, q = pending[keep], q[keep]
        if pending.size == 0:
            break
    return dict(active=bool(active), paths=paths, censored=int(pending.size),
                mean_minutes=float(elapsed.mean() / 60) if not pending.size else None)


def evaluate(m, p, candidates, *, paths, warmup, blocks, stream):
    """Estimate long-run rates with elapsed time as denominator, including recovery.

    The block process runs through both phases without resetting difficulty.
    Independent paths are replications. Common random numbers pair policies.
    """
    h, low, high = np.array(candidates, dtype=float).T
    always = high == 0
    rng = np.random.default_rng(np.random.SeedSequence([p.seed, stream]))
    daa = adjustment(m)
    q = np.full((paths, len(h)), float(m.current))
    active = always | (q < low)
    total, powered, mined, starts, exits = (np.zeros_like(q) for _ in range(5))
    for step in range(warmup + blocks):
        dt = rng.standard_exponential((paths, 1)) * m.tau * q / (m.background + h * active)
        q = daa.next_difficulties(q * m.tau, dt, m.tau) / m.tau
        following = always | np.where(active, q < high, q < low)
        if step >= warmup:
            total += dt
            powered += dt * active
            mined += active
            starts += following & ~active
            exits += active & ~following
        active = following

    hours = total / 3600
    gross = mined * (m.reward * h / (m.background + h))
    cost = p.cost * h * powered / 3600 + p.start_cost * starts
    profit = gross * p.keep - cost
    elapsed = hours.sum(0)
    rates = profit.sum(0) / elapsed
    ci = _uncertainty((profit - rates * hours) / hours.mean(0))
    if not np.isfinite(rates).all() or not np.isfinite(ci).all():
        raise ValueError("Invalid simulated rate. Check difficulty, DAA and units.")
    rows = []
    for i, (size, lo, hi) in enumerate(candidates):
        # Exclude poorly sampled policies which could otherwise look like a free hold.
        cycles = int(np.minimum(starts[:, i], exits[:, i]).sum())
        if not always[i] and cycles < 3 * paths:
            continue
        g = gross[:, i].sum() / elapsed[i]
        n = rates[i]
        duty = powered[:, i].sum() / total[:, i].sum()
        count = starts[:, i].sum()
        if always[i] and m.daa == "asert":
            # The unclipped ASERT log-difficulty increment telescopes to zero in stationarity.
            g = m.reward * 3600 / m.tau * size / (m.background + size)
            n = g * p.keep - size * p.cost
            ci[i] = 0.
        rows.append(dict(mh=float(size), mode="always" if always[i] else "pulse",
                         entry=None if always[i] else float(lo), exit=None if always[i] else float(hi),
                         gross_h=float(g), pool_h=float(g * (1 - p.keep)),
                         running_h=float(size * p.cost * duty),
                         startup_h=float(count * p.start_cost / elapsed[i]),
                         net_h=float(n), gross_per_mh_h=float(g / size), net_per_mh_h=float(n / size),
                         half95=float(ci[i]), duty=float(duty), starts_h=float(count / elapsed[i]),
                         on_min=float(powered[:, i].sum() / count / 60) if count else None,
                         wait_min=float((total[:, i] - powered[:, i]).sum() / count / 60) if count else None,
                         cycles=cycles))
    return rows


def recommend(m: Market, p: Plan):
    loads = p.capacity * np.arange(1, p.steps + 1) / p.steps
    response = m.parameter / m.tau if m.daa == "asert" else m.parameter
    warmup = max(512, math.ceil(8 * response))
    steps = max(2000, math.ceil(14 * response))
    if steps > 100000 or p.minutes * 60 / m.tau > 50000:
        raise ValueError("The requested time scale exceeds this advisor's simulation budget.")
    single = window(m, p, loads)
    # Give every heatmap cell the same precision as the recommendation. Each load
    # reuses the same block shocks, so changing the batch size cannot change a cell.
    paths, blocks = 64, steps * 4
    best_by_load, finalists, heatmap = [], [], []
    fields = ("net_h", "half95", "net_per_mh_h", "on_min", "wait_min", "duty", "starts_h", "cycles")
    eligible = 0
    for h in loads:
        candidates = list(grid(m, [h]))
        group = evaluate(m, p, candidates, paths=paths, warmup=warmup, blocks=blocks, stream=2)
        eligible += len(group)
        baseline = group[0]  # grid always emits continuous mining first
        pulses = {(x["entry"], x["exit"]): x for x in group[1:]}
        for _, low, high in candidates[1:]:
            row = pulses.get((low, high), {})
            heatmap.append(dict(mh=float(h), entry=float(low), exit=float(high),
                                **{key: row.get(key) for key in fields}))
        finalists.append(baseline)
        finalists.extend(sorted(pulses.values(), key=lambda x: -x["net_h"])[:4])
        best = max(group, key=lambda x: x["net_h"])
        best_by_load.append({**best, "always_net_h": baseline["net_h"]})
    best = max(best_by_load, key=lambda x: x["net_h"])
    if best["net_h"] <= 0:
        best = None
    short = max(single, key=lambda x: x["net"])
    # Waiting is a real alternative and incurs no active or startup cost.
    return dict(market=asdict(m), plan=asdict(p), break_even=break_even(m, p),
                spot_gross_per_mh_h=m.reward * 3600 / (m.current * m.tau),
                short=short if short["net"] > 0 else None, window=single,
                long=best, by_load=best_by_load, asert_check=check_asert(m, p, best),
                first_switch=first_switch(m, p, best),
                continuous=max((x for x in finalists if x["mode"] == "always"),
                               key=lambda x: x["net_h"]),
                finalists=finalists, heatmap=heatmap,
                sampling=dict(window_paths=8192, warmup=warmup, grid_points=len(heatmap) + len(loads),
                              eligible=eligible, final_paths=paths, final_blocks=blocks,
                              final_points=len(finalists)))
