"""Effective hash-rate accounting and comparisons at a fixed peak load."""
from __future__ import annotations

import math

CAPACITY_FIELDS = ("effective_mh", "total_effective_mh", "net_per_effective_mh_h",
                   "usd_per_million_hashes", "normalized_net", "cm_matched_net_h", "gain_h")
ROLES = {"A": "Highest pulse net", "B": "Best within budget",
         "PM": "Highest profitable effective rate"}


def cm_net(rate, background, revenue_h, cost):
    """Continuous mining at a specified added rate, with no recurring start charge."""
    return rate * (revenue_h / (background + rate) - cost)


def analyze_load(m, p, baseline, pulses, budget):
    """Annotate qualifying policies in place and return one summary plus reference pairs."""
    peak = baseline["mh"]
    limit = .2 * peak if budget is None else budget
    # Steady ASERT block revenue is known. For the other rules calibrate
    # the same-share curve to the observed continuous block rate at this load.
    nominal_h = m.reward * 3600 / m.tau
    revenue_h = (nominal_h * p.keep if m.daa == "asert" else
                 baseline["gross_h"] * (m.background + peak) / peak * p.keep)
    cm = None if p.cost == 0 else max(0., revenue_h / p.cost - m.background)
    for row in (baseline, *pulses):
        effective = row["mh"] * row["duty"]
        net = row["net_h"]
        reference = cm_net(effective, m.background, revenue_h, p.cost)
        row.update(effective_mh=effective, total_effective_mh=m.background + effective,
                   net_per_effective_mh_h=net / effective,
                   usd_per_million_hashes=net / (effective * 3600),
                   normalized_net=net / nominal_h, cm_matched_net_h=reference,
                   gain_h=net - reference)

    positive = [r for r in pulses if r["net_h"] > 0]
    def highest(rows):
        return max(rows, key=lambda r: (r["net_h"], -r["effective_mh"]), default=None)

    a = highest(positive)
    b = highest(r for r in positive if r["effective_mh"] <= limit)
    pm = max(positive, key=lambda r: (r["effective_mh"], r["net_h"]), default=None)
    choices = [dict(row, role=role, purpose=ROLES[role])
               for role, row in (("A", a), ("B", b), ("PM", pm)) if row is not None]
    summary = dict(
        mh=peak, background_mh=m.background, installed_mh=p.capacity,
        network_peak_mh=m.background + peak, network_limit_mh=m.background + p.capacity,
        effective_budget_mh=limit, budget_is_default=budget is None,
        qualified_pairs=len(pulses), profitable_pairs=len(positive),
        cm_basis="ASERT expectation" if m.daa == "asert" else "Simulated continuous block rate",
        cm_revenue_h=revenue_h, cm_break_even_mh=cm,
        cm_break_even_total_mh=m.background + cm if cm is not None and cm > 0 else None,
        cm_within_peak_mh=peak if cm is None else min(peak, cm),
        pm_max_effective_mh=pm["effective_mh"] if pm else None,
        pm_max_total_mh=pm["total_effective_mh"] if pm else None,
        kappa=p.cost * (m.background + peak) / (nominal_h * p.keep),
        saved_mh=a["effective_mh"] - b["effective_mh"] if b else None,
        saved_pct=100 * (1 - b["effective_mh"] / a["effective_mh"]) if b else None,
        retained_pct=100 * b["net_h"] / a["net_h"] if b else None,
        efficiency_change_pct=100 * (b["net_per_effective_mh_h"] /
                                     a["net_per_effective_mh_h"] - 1) if b else None)
    return summary, choices


def validate_budget(budget):
    if budget is not None and (not math.isfinite(budget) or budget <= 0):
        raise ValueError("--effective-budget must be a finite positive average MH/s.")
