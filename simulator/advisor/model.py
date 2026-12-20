"""Block-level policy search. Hash rates are in MH/s, time in seconds, money in USD."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math

import numpy as np

from ..networks import Rule
from ..pulse import PulseScenario, threshold_strategy
from .capacity import CAPACITY_FIELDS, analyze_load, validate_budget
from .cycles import CYCLE_FIELDS, alternatives, check_cycles, cycle_metrics
from .market import Market
from .steps import advance, stride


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
    return Rule(m.daa, m.tau, m.parameter).build(
        xcb_parent_uncles=m.source.get("xcb_parent_uncles", False))


def response_blocks(m):
    """Scale for the simulation budget and threshold spacing, not a consensus constant."""
    return m.parameter / m.tau if m.daa in ("asert", "wtema") else m.parameter


def break_even(m, p):
    """Immediate marginal threshold excluding one-off startup costs."""
    return m.reward * p.keep * 3600 / (m.tau * p.cost) if p.cost else None


def _uncertainty(samples):
    return 1.96 * samples.std(axis=0, ddof=1) / math.sqrt(len(samples))


def window(m, p, loads, paths=8192):
    """Start now, stop once at marginal break-even or the wall-clock deadline."""
    # Rolling histories use memory per path and load. Reuse the same shocks
    # for successive batches of loads rather than storing every history at once.
    if m.daa in ("monero", "lwma", "digishield") and len(loads) > 1:
        return [window(m, p, [h], paths)[0] for h in loads]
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
    response = response_blocks(m)
    scale = adjustment(m).threshold_scale(m.tau)
    noise = m.background / math.sqrt(2 * max(1, response))
    divisions = 20 if m.daa in ("asert", "ema", "bitcoin", "epoch") else 8
    for h in loads:
        yield (h, 0., 0.)  # continuous mining
        offsets = np.r_[-0.6, -0.3, np.arange(divisions + 1) / divisions]
        levels = scale * (m.background + max(h, noise) * offsets)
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
            "in_interval": (bool(abs(rates[1] - best["net_h"]) <= best["half95"])
                            if best["half95"] is not None else None)}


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
    # Keep path identities fixed even as some paths finish. Stateful DAAs
    # need the corresponding timestamp and work history at every update.
    pending = np.ones(paths, dtype=bool)
    for _ in range(10000):
        dt = rng.standard_exponential(paths) * m.tau * q / network
        elapsed[pending] += dt[pending]
        q = daa.next_difficulties(q * m.tau, dt, m.tau) / m.tau
        pending &= q < best["exit"] if active else q >= best["entry"]
        if not pending.any():
            break
    return dict(active=bool(active), paths=paths, censored=int(pending.sum()),
                mean_minutes=float(elapsed.mean() / 60) if not pending.any() else None)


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
    total, powered, mined, starts = (np.zeros_like(q) for _ in range(4))
    batch = stride(daa, warmup, blocks)
    for step in range(0, warmup + blocks, batch):
        dt, q = advance(daa, rng, q, m.background + h * active, m.tau, batch)
        following = always | np.where(active, q < high, q < low)
        if step >= warmup:
            total += dt
            powered += dt * active
            mined += batch * active
            starts += following & ~active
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
        cycles = int(np.maximum(starts[:, i] - 1, 0).sum())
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


def _simulated_groups(m, p, loads, paths, warmup, blocks):
    # Small grids for slow controllers can share one vectorized time loop.
    # Limit history-bearing batches to keep memory bounded.
    batch = 6 if m.daa in ("qpow", "cryptore", "wtema", "monero", "lwma", "digishield") else 1
    for i in range(0, len(loads), batch):
        subset = loads[i:i + batch]
        candidates = list(grid(m, subset))
        rows = evaluate(m, p, candidates, paths=paths, warmup=warmup, blocks=blocks, stream=2)
        for h in subset:
            yield ([row for row in rows if row["mh"] == h],
                   [(lo, hi) for size, lo, hi in candidates if size == h and hi > 0])


def recommend(m: Market, p: Plan, threshold_grid=None, *, loads=None, effective_budget=None,
              capacity_step=None):
    validate_budget(effective_budget)
    if capacity_step is not None:
        if m.daa != "asert" or loads is not None or threshold_grid is not None:
            raise ValueError("--capacity-step requires ASERT at one fixed --capacity without --loads or --threshold-grid.")
        from .asert_grid import capacity_grid, capacity_levels
        levels = capacity_levels(m.background, p.capacity, capacity_step)
        loads = [p.capacity]
    if loads is None:
        loads = p.capacity * np.arange(1, p.steps + 1) / p.steps
    else:
        loads = np.sort(np.asarray(loads, dtype=float))
        if (not 1 <= len(loads) <= 50 or not np.isfinite(loads).all() or loads[0] <= 0
                or loads[-1] > p.capacity or np.any(np.diff(loads) <= 0)):
            raise ValueError("Use 1 to 50 distinct positive loads no greater than capacity.")
    response = response_blocks(m)
    warmup = max(512, math.ceil(8 * response))
    steps = max(2000, math.ceil(14 * response))
    if steps > 100000 or p.minutes * 60 / m.tau > 50000:
        raise ValueError("The requested time scale exceeds this advisor's simulation budget.")
    if threshold_grid is not None and m.daa != "asert":
        raise ValueError("--threshold-grid requires ASERT. Omit it to simulate this DAA.")
    single = window(m, p, loads)
    paths, blocks = 64, steps * 4
    if m.daa in ("bitcoin", "epoch"):
        warmup = math.ceil(warmup / m.parameter) * int(m.parameter)
        blocks = max(64, math.ceil(blocks / m.parameter)) * int(m.parameter)
    elif m.daa not in ("asert", "ema"):
        paths, blocks = 24, max(8000, math.ceil(24 * response))
    best_by_load, finalists, heatmap, picks = [], [], [], []
    capacity, references = [], []
    fields = ("net_h", "half95", "gross_per_mh_h", "net_per_mh_h", "on_min", "wait_min",
              "duty", "starts_h", "cycles", *CYCLE_FIELDS, *CAPACITY_FIELDS)
    if capacity_step is not None:
        groups = capacity_grid(m, p, levels)
    elif threshold_grid is not None:
        from .asert_grid import stationary_grid
        groups = iter(stationary_grid(m, p, loads, *threshold_grid))
    else:
        groups = _simulated_groups(m, p, loads, paths, warmup, blocks)
    eligible = 0
    for h in loads:
        group, pairs = next(groups)
        eligible += len(group)
        baseline = group[0]
        pulses = {(x["entry"], x["exit"]): x for x in group[1:]}
        for row in pulses.values():
            row.update(cycle_metrics(row))
        summary, choices = analyze_load(m, p, baseline, pulses.values(), effective_budget)
        capacity.append(summary)
        references.extend(choices)
        picks.extend(alternatives(pulses.values(), baseline["net_h"]))
        for low, high in pairs:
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
    elif best["mode"] == "always":
        for pick in picks:
            pick["status"] = "comparison"
    # Validate the A/B recommendations and the capacity boundary on independent
    # paths. Reuse replay outcomes when two roles select the same threshold pair.
    def key(row):
        return row["mh"], row["entry"], row["exit"]
    replay = {key(row): row for row in picks}
    for row in references:
        replay.setdefault(key(row), row)
    check_cycles(m, p, adjustment(m), list(replay.values()), warmup=warmup, blocks=blocks, paths=paths)
    for row in references:
        match = replay[key(row)]
        row.update({k: match[k] for k in ("loss_cycles", "solo_loss_pct", "share_loss_pct",
                                         "replay_net_h", "replay_half95")})
    short = max(single, key=lambda x: x["net"])
    # Waiting is a real alternative and incurs no active or startup cost.
    return dict(market=asdict(m), plan=asdict(p), break_even=break_even(m, p),
                spot_gross_per_mh_h=m.reward * 3600 / (m.current * m.tau),
                short=short if short["net"] > 0 else None, window=single,
                long=best, by_load=best_by_load, asert_check=check_asert(m, p, best),
                first_switch=first_switch(m, p, best),
                continuous=max((x for x in finalists if x["mode"] == "always"),
                               key=lambda x: x["net_h"]),
                finalists=finalists, heatmap=heatmap, recommendations=picks,
                capacity=capacity, capacity_choices=references,
                sampling=dict(window_paths=8192, warmup=warmup, grid_points=len(heatmap) + len(loads),
                              loads=loads.tolist(), capacity_step=capacity_step,
                              integration_nodes=4002 if capacity_step is not None else None,
                              threshold_grid=list(threshold_grid) if threshold_grid is not None else None,
                              eligible=eligible, final_paths=paths, final_blocks=blocks,
                              final_points=len(finalists)))
