"""Stationary pulse estimates for a caller-specified ASERT threshold lattice.

With y = log(D / (tau * background)) / a, a = log(2) * tau / half_life,
the next state is y + 1 - d * E, where E is unit exponential and d is the
mean interval measured in target intervals. Keep the actual overshoot across
both phase boundaries. Reuse each recovery operator for all miner loads.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import math
import warnings

import numpy as np
from scipy.linalg import LinAlgWarning, solve
from threadpoolctl import threadpool_limits

from .cycles import alternatives


def _axis(levels, background, a, refine):
    cuts = np.log(levels / background) / a
    # The finer pass spends its resolution near the candidate thresholds.
    extent = max(30., math.ceil((6.6 if refine else 8.) / math.sqrt(a)))
    edges = np.r_[min(-extent, cuts[0] - 10), cuts, max(extent, cuts[-1] + 10)]
    widths = np.ceil(np.diff(edges) * (9 if refine else 4))
    if not np.isfinite(widths).all() or widths.sum() > (1250 if refine else 700) or a > 0.5:
        raise ValueError("ASERT grid exceeds the quadrature range. Omit --threshold-grid for simulation.")
    counts = widths.astype(int)
    cells = np.concatenate([np.linspace(l, r, n, endpoint=False)
                            for l, r, n in zip(edges, edges[1:], counts)] + [edges[-1:]])
    nodes = (np.polynomial.legendre.leggauss(3)[0] + 1.) / 2.
    y = (cells[:-1, None] + np.diff(cells)[:, None] * nodes).ravel()
    return cells, y, nodes, dict(zip(levels, 3 * np.cumsum(counts[:-1])))


def _kernel(cells, y, nodes, d):
    # Integrate the quadratic interpolant on each destination cell, stopping
    # exactly at the end of the support. Moments use local cell coordinates.
    top = y[:, None] + 1.
    width = np.clip(top - cells[:-1], 0., np.diff(cells))
    frac = width / np.diff(cells)
    weight = np.exp(np.minimum(cells[1:] - top, 0.) / d[:, None])
    z = width / d[:, None]
    m0 = -np.expm1(-z)
    den = np.maximum(z, 1.e-4)
    m1 = np.where(z < 1.e-4, z * (.5 - z / 6 + z*z / 24), 1 - m0 / den)
    m2 = np.where(z < 1.e-4, z * (1/3 - z / 12 + z*z / 60), 1 - 2*m1 / den)
    kernel = np.empty((len(y), len(y)))
    for j in range(3):
        u, v, w = np.roll(nodes, -j)
        kernel[:, j::3] = weight * (frac**2*m2 - (v+w)*frac*m1 + v*w*m0) / ((u-v)*(u-w))
    kernel[:, 0] += np.exp((cells[0] - y - 1) / d)
    kernel[:, -1] += -np.expm1(np.minimum(cells[-1] - y - 1, 0.) / d)
    return kernel


def _passage(kernel, dt, start, end):
    inside = slice(start, end)
    if start:
        outside = slice(0, start)
    else:
        # An active block can move upward by at most one log-state unit.
        positions = np.flatnonzero(kernel[end-1, end:] != 0.)
        if not len(positions):
            return None
        outside = slice(end, end + positions[-1] + 1)
    rhs = np.column_stack((kernel[inside, outside], np.ones(end-start), dt[inside]))
    with warnings.catch_warnings():
        warnings.simplefilter("error", LinAlgWarning)
        try:
            ans = solve(np.eye(end-start) - kernel[inside, inside], rhs,
                        overwrite_a=True, overwrite_b=True, assume_a="gen", check_finite=False)
        except (np.linalg.LinAlgError, LinAlgWarning):
            return None
    if not np.allclose(ans[:, :-2].sum(axis=1), 1., rtol=0., atol=1.e-7):
        return None
    return ans


def _cycle(active, recovery, low, high):
    # At successive exits, the chain evolves through recovery and then
    # another active phase. Only the narrow exit overshoot needs a fixed point.
    span = active.shape[1] - 2
    idle = recovery[high-low:high-low+span]
    cycle = idle[:, :low] @ active[:low]
    system = cycle[:, :span].T - np.eye(span)
    system[-1] = 1.
    rhs = np.zeros(span)
    rhs[-1] = 1.
    try:
        stationary = np.linalg.solve(system, rhs)
    except np.linalg.LinAlgError:
        return None
    count, on = stationary @ cycle[:, span:]
    idle_count, off = stationary @ idle[:, low:]
    if not (min(on, off, count, idle_count) > 0 and
            math.isclose(on+off, count+idle_count, rel_tol=1.e-7)):
        return None
    return float(count), float(on), float(off)


def _price(m, p, size, entry=None, exit_=None, cycle=(1., 1., 0.)):
    blocks, on, off = cycle
    hours = (on + off) * m.tau / 3600
    starts = 1 / hours if entry is not None else 0.
    gross = m.reward * blocks * size / (m.background + size) / hours
    duty = on / (on + off)
    running = size * p.cost * duty
    startup = p.start_cost * starts
    net = gross * p.keep - running - startup
    return dict(mh=size, mode="pulse" if entry is not None else "always", entry=entry, exit=exit_,
                gross_h=gross, pool_h=gross*(1-p.keep), running_h=running, startup_h=startup,
                net_h=net, gross_per_mh_h=gross/size, net_per_mh_h=net/size,
                half95=None, duty=duty, starts_h=starts,
                on_min=on*m.tau/60 if starts else None,
                wait_min=off*m.tau/60 if starts else None, cycles=None)


def _scan(m, p, levels, pairs, results, *, refine):
    a = math.log(2.) * m.tau / m.parameter
    cells, y, nodes, index = _axis(np.asarray(levels), m.background, a, refine)
    q = np.exp(a*y)
    idle = _kernel(cells, y, nodes, q)
    by_exit = {}
    for lo, hi in pairs:
        by_exit.setdefault(hi, []).append(lo)
    recovery = {lo: _passage(idle, q, index[lo], len(y)) for lo in {lo for lo, _ in pairs}}
    for size, rows in results.items():
        dt = q * m.background / (m.background + size)
        kernel = _kernel(cells, y, nodes, dt)
        for hi, entries in by_exit.items():
            if hi >= m.background + size:
                continue
            active = _passage(kernel, dt, 0, index[hi])
            for lo in entries:
                cycle = None
                if active is not None and recovery[lo] is not None:
                    cycle = _cycle(active, recovery[lo], index[lo], index[hi])
                if cycle is not None:
                    rows[lo, hi] = _price(m, p, size, lo, hi, cycle)
                else:
                    rows.pop((lo, hi), None)


def stationary_grid(m, p, loads, low, high, step):
    if m.daa != "asert":
        raise ValueError("--threshold-grid uses ASERT. Omit it to simulate other DAAs.")
    if not all(math.isfinite(v) for v in (low, high, step)) or not 0 < low < high or step <= 0:
        raise ValueError("Supply positive ASERT thresholds LOW HIGH STEP with LOW < HIGH.")
    points = (high-low)/step
    if not 1 <= points <= 100.0000001:
        raise ValueError("Choose a step giving 2 to 101 threshold levels.")
    levels = (low + step*np.arange(1 + math.floor(points + 1.e-9))).tolist()
    if any(lo >= hi for lo, hi in zip(levels, levels[1:])):
        raise ValueError("Increase the threshold step to obtain distinct levels.")
    pairs = [(lo, hi) for i, hi in enumerate(levels) for lo in levels[:i]]
    results = {float(h): {} for h in loads}
    baseline = {h: _price(m, p, h) for h in results}
    with threadpool_limits(limits=1, user_api="blas"):
        _scan(m, p, levels, pairs, results, refine=False)
        # Re-rank after refinement. Near ties can put a new pair above a floor.
        refined = set()
        for _ in range(4):
            chosen = {(r["entry"], r["exit"]) for h, rows in results.items()
                      for r in alternatives(rows.values(), baseline[h]["net_h"])}
            pending = chosen - refined
            if not pending:
                break
            _scan(m, p, levels, sorted(pending), results, refine=True)
            refined.update(pending)
        else:
            raise ValueError("Threshold ranking did not stabilize. Increase the grid step.")
    for h, rows in results.items():
        yield [baseline[h], *rows.values()], pairs


def capacity_levels(background, peak, step):
    """All thresholds from the background up to (but excluding) full active hash."""
    if not math.isfinite(step) or step <= 0 or not 1 < peak / step <= 800.0000001:
        raise ValueError("--capacity-step must give 2 to 800 levels over the selected peak.")
    levels = background + step * np.arange(math.ceil(peak / step))
    levels = levels[levels < background + peak]
    if len(levels) < 2 or len(levels) > 800 or np.any(np.diff(levels) <= 0):
        raise ValueError("Choose a step giving 2 to 800 distinct implied hash rates.")
    return levels


def _capacity_axis(levels, background, a):
    """The dense capacity study uses 1,334 cells with three Gauss nodes per cell."""
    cuts = np.log(levels / background) / a
    extent = math.ceil(6.6 / math.sqrt(a))
    upper = max(extent, math.ceil(cuts[-1]) + 14)
    if a > .5 or extent + upper > 150 or not np.isfinite(cuts).all():
        raise ValueError("This ASERT range exceeds the dense solver. Omit --capacity-step.")
    edges = np.r_[-extent, cuts, upper]
    widths = np.diff(edges)
    counts = np.ones(len(widths), dtype=int)
    for _ in range(1334 - len(counts)):
        counts[np.argmax(widths / counts)] += 1
    cells = np.concatenate([np.linspace(l, r, n, endpoint=False)
                            for l, r, n in zip(edges, edges[1:], counts)] + [edges[-1:]])
    nodes = (np.polynomial.legendre.leggauss(3)[0] + 1) / 2
    y = (cells[:-1, None] + np.diff(cells)[:, None] * nodes).ravel()
    return cells, y, nodes, 3 * np.cumsum(counts[:-1])


def capacity_grid(m, p, levels):
    """A fixed-peak ASERT sweep. Hold only a few large recovery operators at a time."""
    if m.daa != "asert":
        raise ValueError("--capacity-step requires ASERT.")
    peak = float(p.capacity)
    a = math.log(2.) * m.tau / m.parameter
    cells, y, nodes, index = _capacity_axis(levels, m.background, a)
    q = np.exp(a * y)
    dt = q * m.background / (m.background + peak)
    levels = levels.tolist()
    with threadpool_limits(limits=1, user_api="blas"), ThreadPoolExecutor(max_workers=6) as pool:
        active = _kernel(cells, y, nodes, dt)
        idle = _kernel(cells, y, nodes, q)

        def activation(j):
            return _passage(active, dt, 0, index[j])

        passes = [None, *pool.map(activation, range(1, len(levels)))]

        def recovery(i):
            rest = _passage(idle, q, index[i], len(y))
            rows = []
            if rest is not None:
                for j in range(i + 1, len(levels)):
                    if passes[j] is None:
                        continue
                    cycle = _cycle(passes[j], rest, index[i], index[j])
                    if cycle is not None:
                        rows.append(_price(m, p, peak, levels[i], levels[j], cycle))
            return rows

        group = [_price(m, p, peak)]
        for part in pool.map(recovery, range(len(levels) - 1)):
            group.extend(part)
    pairs = [(lo, hi) for i, lo in enumerate(levels) for hi in levels[i + 1:]]
    yield group, pairs
