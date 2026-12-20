"""Comparable pulse alternatives and independent cycle payout checks."""
from __future__ import annotations

import numpy as np

from .capacity import CAPACITY_FIELDS
from .steps import advance, stride

CHOICES = (("Highest hourly net", 100), ("Balanced", 99),
           ("Fewer starts", 95), ("Long cycles", 90))
CYCLE_FIELDS = ("cycle_min", "gross_cycle", "pool_cycle", "running_cycle", "startup_cycle",
                "net_cycle", "net_cycle_per_mh", "roi_pct")
CHOICE_FIELDS = ("choice", "floor_pct", "retained_pct", "status", "mh", "entry", "exit",
                 "on_min", "wait_min", "starts_h", *CYCLE_FIELDS, "gross_per_mh_h",
                 "net_per_mh_h", "net_h", "half95", "loss_cycles", "solo_loss_pct",
                 "share_loss_pct", "replay_net_h", "replay_half95", *CAPACITY_FIELDS)


def cycle_metrics(row):
    """Convert the stationary reward and start rates to expectations per cycle."""
    starts = row["starts_h"]
    costs = (row["running_h"] + row["startup_h"]) / starts
    net = row["net_h"] / starts
    return dict(cycle_min=60 / starts, gross_cycle=row["gross_h"] / starts,
                pool_cycle=row["pool_h"] / starts, running_cycle=row["running_h"] / starts,
                startup_cycle=row["startup_h"] / starts, net_cycle=net,
                net_cycle_per_mh=net / row["mh"], roi_pct=100 * net / costs if costs else None)


def alternatives(pulses, continuous):
    """Rank within one fixed load. Retain the strictest floor for duplicate picks."""
    rows = [r for r in pulses if r["net_h"] is not None and r["net_h"] > 0]
    if not rows:
        return []
    best = max(r["net_h"] for r in rows)
    picks, seen = [], set()
    for label, floor in CHOICES:
        eligible = (r for r in rows if r["net_h"] >= best * (floor / 100))
        pick = min(eligible, key=lambda r: (r["starts_h"], -r["net_h"], r["entry"], r["exit"]))
        key = pick["entry"], pick["exit"]
        if key in seen:
            continue
        seen.add(key)
        picks.append(dict(pick, choice=label, floor_pct=floor,
                          retained_pct=100 * (pick["net_h"] / best),
                          status="candidate" if pick["net_h"] > continuous else "comparison"))
    return picks


def check_cycles(m, p, daa, picks, *, warmup, blocks, paths=64):
    """Replay picks with new random draws, carrying difficulty over every switch.

    Track complete cycles only for loss frequencies. The hourly cross-check
    uses all measured time, avoiding bias from dropping long unfinished tails.
    """
    if not picks:
        return
    rng, solo = [np.random.default_rng(s) for s in np.random.SeedSequence([p.seed, 5]).spawn(2)]
    h, low, high = np.array([(x["mh"], x["entry"], x["exit"]) for x in picks]).T
    share = h / (m.background + h)
    q = np.full((paths, len(h)), m.current, dtype=float)
    active = q < low
    seen = np.zeros_like(active)
    elapsed, profit, on, count = (np.zeros_like(q) for _ in range(4))
    cycles, solo_loss, share_loss = (np.zeros(len(h), dtype=np.int64) for _ in range(3))
    batch = stride(daa, warmup, blocks)
    for k in range(0, warmup + blocks, batch):
        dt, q = advance(daa, rng, q, m.background + h * active, m.tau, batch)
        following = np.where(active, q < high, q < low)
        if k >= warmup:
            start = following & ~active
            elapsed += dt
            profit += active * (batch * m.reward * p.keep * share - dt * h * p.cost / 3600) - start * p.start_cost
            on += active * dt
            count += batch * active
            # Only two consecutive post-warmup starts delimit a full cycle.
            i, j = np.nonzero(start & seen)
            if len(j):
                n = count[i, j].astype(np.int64)
                cost = p.start_cost + on[i, j] * h[j] * p.cost / 3600
                # A solo miner gets full block wins without the pool charge.
                wins = solo.binomial(n, share[j])
                cycles += np.bincount(j, minlength=len(h))
                solo_loss += np.bincount(j[m.reward * wins < cost], minlength=len(h))
                share_loss += np.bincount(j[m.reward * p.keep * share[j] * n < cost], minlength=len(h))
            on[start] = 0.
            count[start] = 0.
            seen |= start
        active = following

    hours = elapsed / 3600
    rate = profit.sum(0) / hours.sum(0)
    error = 1.96 * (profit - rate * hours).std(0, ddof=1) / (np.sqrt(paths) * hours.mean(0))
    for i, row in enumerate(picks):
        enough = cycles[i] >= 3 * paths
        row.update(loss_cycles=int(cycles[i]),
                   solo_loss_pct=float(100 * solo_loss[i] / cycles[i]) if enough else None,
                   share_loss_pct=float(100 * share_loss[i] / cycles[i]) if enough else None,
                   replay_net_h=float(rate[i]), replay_half95=float(error[i]))
