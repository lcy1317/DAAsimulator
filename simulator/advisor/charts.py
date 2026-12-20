"""English charts for a single offline advisor report."""
from __future__ import annotations

import matplotlib
matplotlib.use("Agg")
import numpy as np
from matplotlib import colors, pyplot as plt
from matplotlib.ticker import MaxNLocator

INK, TEAL, BLUE, MUTED = "#102f42", "#087c69", "#285db4", "#597181"


def fmt(n, digits=2):
    if n is None:
        return "—"
    if digits == 2 and 0 < abs(n) < 1:
        return f"{n:.4g}"
    if n and (abs(n) < 10**-digits or abs(n) >= 1e7):
        return f"{n:.5g}"
    return f"{n:,.{digits}f}".rstrip("0").rstrip(".") if digits else f"{n:,.0f}"


def label(row):
    return f"{fmt(row['mh'])} MH/s" if row else "Stay idle"


def strategy_chart(out, result):
    m, p = result["market"], result["plan"]
    short, long = result["short"], result["long"]
    plt.rcParams.update({"font.family": "DejaVu Sans", "axes.unicode_minus": False,
                         "font.size": 11, "text.color": INK, "axes.labelcolor": MUTED,
                         "xtick.color": MUTED, "ytick.color": MUTED, "text.parse_math": False})
    fig = plt.figure(figsize=(13, 7.5), facecolor="white")
    fig.text(.066, .924, "Expected net income by added hash rate", size=22, weight="bold")
    info = (f"{m['daa'].upper()}     Background {fmt(m['background'])} MH/s     "
            f"Implied {fmt(m['current'])} MH/s     Block ${fmt(m['reward'], 4)}     "
            f"Pool {fmt(p['pool_pct'])}%     Cost ${fmt(p['cost'])} / (MH/s · h)     "
            f"Start ${fmt(p['start_cost'])}")
    fig.text(.067, .872, info, color=MUTED, size=10)
    x = [0.] + [r["mh"] for r in result["window"]]
    for i, (rows, chosen, key, color, name, unit) in enumerate([
        (result["window"], short, "net", BLUE,
         f"One window · {fmt(p['minutes'])} min", "USD"),
        (result["by_load"], long, "net_h", TEAL,
         "Long run · includes idle time", "USD/h")]):
        left = .073 + i * .502
        fig.text(left, .782, name, size=14, weight="bold")
        best = label(chosen)
        gain = fmt(chosen[key]) if chosen else "0"
        fig.text(left, .718, f"{best}    /    {gain} {unit}", size=17, color=color, weight="bold")
        ax = fig.add_axes([left, .345, .382, .303])
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#e1e9ec", linewidth=.85)
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=6, labelsize=10)
        ax.axhline(0, linewidth=1, color="#9eacb5")
        ax.set_xlim(-.03 * p["capacity"], 1.04 * p["capacity"])
        ax.xaxis.set_major_locator(MaxNLocator(6))
        ax.yaxis.set_major_locator(MaxNLocator(5))
        ax.set_xlabel("Added hash rate (MH/s)", labelpad=8)
        y = [0.] + [r[key] for r in rows]
        if i:
            ax.plot(x, [0.] + [r["always_net_h"] for r in rows], "--",
                    linewidth=1.9, color="#bf6d36", label="Always on")
        ax.plot(x, y, "-o", color=color, linewidth=2.6, markersize=4.6,
                label="Best tested policy")
        if any(r["half95"] is not None for r in rows):
            ax.errorbar(x[1:], y[1:], [r["half95"] or 0. for r in rows],
                        fmt="none", ecolor=color, capsize=2)
        ax.scatter(chosen["mh"] if chosen else 0, chosen[key] if chosen else 0,
                   s=140, edgecolors="white", color=color, linewidths=1.8, zorder=6)
        if i:
            ax.legend(loc="best", frameon=False, fontsize=9)
    if long and long["mode"] == "pulse":
        on, off = fmt(long["on_min"]), fmt(long["wait_min"])
        title = (f"Restart below {fmt(long['entry'])} MH/s      /      "
                 f"Stop at or above {fmt(long['exit'])} MH/s")
        fig.text(.07, .190, title, size=13, weight="bold")
        band = fig.add_axes([.07, .128, .86, .034])
        band.axvspan(0, long["duty"], color=TEAL, linewidth=0)
        band.axvspan(long["duty"], 1, color="#cfdee6", linewidth=0)
        band.set_xlim(0, 1)
        band.axis("off")
        note = (f"Mean active time {on} min       Mean wait {off} min       "
                f"Active {fmt(100 * long['duty'], 1)}% of the time")
        fig.text(.07, .081, note, size=11, color=MUTED)
    else:
        msg = "Stay idle over the long run" if not long else "Run continuously without switching"
        fig.text(.07, .15, msg, size=14, color=TEAL, weight="bold")
    fig.text(.93, .028, "Fixed price and background hash rate", size=9, color=MUTED, ha="right")
    fig.savefig(out, dpi=155)
    plt.close(fig)


def schedule_chart(out, result, trace):
    """Illustrate one path, separate from the estimated mean returns."""
    row = result["long"]
    pulse = row is not None and row["mode"] == "pulse"
    t = [x["minute"] for x in trace]
    q = [x["eq_mh"] for x in trace]
    h = [x["added_mh"] for x in trace]
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(13, 5.1), sharex=True,
                                      gridspec_kw={"height_ratios": [3, 1]})
    fig.subplots_adjust(left=.095, right=.84, top=.78, bottom=.17, hspace=.16)
    if pulse:
        title = "When to switch hash rate on and off"
        note = "One simulated path from the current difficulty. Reassess after each block."
    else:
        title = "Continuous mining" if row else "Stay idle"
        note = "One simulated path over the next 60 blocks"
    fig.text(.065, .898, title, size=20, weight="bold")
    fig.text(.066, .835, note, size=11, color=MUTED)
    top.step(t, q, where="post", color=BLUE, linewidth=1.7)
    if pulse:
        top.axhspan(row["entry"], row["exit"], color="#eef1f4")
        for y, color, tag in [(row["entry"], TEAL, "Restart"),
                              (row["exit"], "#bd522e", "Stop")]:
            top.axhline(y, color=color, linewidth=1.15, linestyle="--")
            top.annotate(f"{tag} {fmt(y)}", xy=(1., y), xycoords=("axes fraction", "data"),
                         xytext=(8, -6 if color == TEAL else 6), textcoords="offset points",
                         color=color, va="center", weight="bold")
    top.set_ylabel("Implied rate (MH/s)")
    bottom.fill_between(t, h, step="post", color=TEAL, alpha=.93)
    scale = row["mh"] if row else result["plan"]["capacity"]
    bottom.set_yticks([0, scale])
    bottom.set_ylim(-.03 * scale, scale * 1.2)
    bottom.set_ylabel("Added (MH/s)")
    bottom.set_xlabel("Elapsed minutes")
    bottom.set_xlim(0, t[-1])
    for ax in (top, bottom):
        ax.spines[:].set_visible(False)
        ax.grid(axis="x", linewidth=.8, color="#d9e4e8")
        ax.set_axisbelow(True)
        ax.tick_params(length=0, pad=7)
    fig.savefig(out, dpi=145)
    plt.close(fig)

# Use exactly the same cell colors in the PNG and the offline interactive report.
MISSING = "#dae1e6"
LOSS = ["#9d352a", "#e48558", "#fbf4e5"]
GAIN = ["#fbf4e5", "#8bd4c3", "#20978c", "#073f52"]


def heatmap_layers(result):
    """Keep the grid categorical. The two lowest thresholds can be far apart."""
    layers = []
    for policy in result["by_load"]:
        rows = [r for r in result["heatmap"] if r["mh"] == policy["mh"]]
        ranked = sorted((r for r in rows if r["net_h"] is not None), key=lambda r: -r["net_h"])
        best = ranked[0] if ranked else None
        lo = min(0., ranked[-1]["net_h"]) if ranked else 0.
        hi = max(0., best["net_h"]) if best else 0.
        # Match the break-even color to zero, even on a one-sided grid.
        if lo < 0 < hi:
            norm = colors.TwoSlopeNorm(0., vmin=lo, vmax=hi)
            stops = [(0., LOSS[0]), (.25, LOSS[1]), (.5, LOSS[2]),
                     (2/3, GAIN[1]), (5/6, GAIN[2]), (1., GAIN[3])]
        else:
            stops = LOSS if lo < 0 else GAIN
            norm = colors.Normalize(lo, hi if hi > lo else 1.)
        palette = colors.LinearSegmentedColormap.from_list("net", stops)
        # Keep the interactive SVG compact for 400/800-level studies. Preserve
        # every recommended pair, all three references and the highest-net rows.
        capacity = next((c for c in result.get("capacity", []) if c["mh"] == policy["mh"]), None)
        references = [r for r in result.get("capacity_choices", []) if r["mh"] == policy["mh"]]
        picks = [r for r in result.get("recommendations", []) if r["mh"] == policy["mh"]]
        levels = sorted({v for r in rows for v in (r["entry"], r["exit"])})
        total_levels = len(levels)
        if total_levels > 101:
            keep = {levels[i] for i in np.linspace(0, total_levels-1, 80, dtype=int)}
            keep.update(v for r in picks + references + ranked[:3] for v in (r["entry"], r["exit"]))
            levels = sorted(keep)
            rows = [r for r in rows if r["entry"] in keep and r["exit"] in keep]
        cells = []
        for r in rows:
            net = r["net_h"]
            mark = ""
            if net is not None and best["net_h"] > 0 and net >= .99 * best["net_h"]:
                mark = "★" if r is best else "●"
            fill = colors.to_hex(palette(norm(net))) if net is not None else MISSING
            cells.append(dict(**r, fill=fill, mark=mark))
        # Model and CSV values remain in MH/s.
        scale, unit = next((s, u) for s, u in [(1e12, "EH/s"), (1e9, "PH/s"), (1e6, "TH/s"),
                                               (1e3, "GH/s"), (1., "MH/s")]
                           if levels[-1] >= s or s == 1)
        for digits in range(5, 18):
            ticks = [f"{v / scale:.{digits}g}" for v in levels]
            if len(set(ticks)) == len(levels):
                break
        layers.append(dict(mh=policy["mh"], levels=levels, labels=ticks, unit=unit,
                           total_levels=total_levels, capacity=capacity, references=references,
                           cells=cells, top=ranked[:3], picks=picks,
                           always=policy["always_net_h"], lo=lo, hi=hi,
                           gradient=[colors.to_hex(palette(i / 12)) for i in range(13)]))
    target = (result["long"] or result["by_load"][-1])["mh"]
    return layers, next(i for i, layer in enumerate(layers) if layer["mh"] == target)


def heatmap_chart(out, result, layer):
    """Static version for sharing or use without JavaScript."""
    levels, ranked = layer["levels"], layer["top"]
    labels, unit = layer["labels"], layer["unit"]
    n = len(levels) - 1
    index = {v: i for i, v in enumerate(levels)}
    fig = plt.figure(figsize=(13, 8.4), facecolor="white")
    fig.text(.063, .914, "Restart and exit thresholds", size=22, weight="bold")
    p, m = result["plan"], result["market"]
    fig.text(.064, .863, f"{m['daa'].upper()}    /    {fmt(layer['mh'])} MH/s added    /    "
             f"Pool fee {fmt(p['pool_pct'])}%    /    Active cost ${fmt(p['cost'])} per MH/s per hour"
             f"    /    ${fmt(p['start_cost'])} per start", size=11, color=MUTED)
    ax = fig.add_axes([.083, .15, .44, .68])
    tiles = np.ones((n, n, 3))
    for cell in layer["cells"]:
        x, y = index[cell["entry"]], index[cell["exit"]] - 1
        tiles[y, x] = colors.to_rgb(cell["fill"])
        if cell["mark"]:
            star = cell["mark"] == "★"
            ax.scatter(x, y, marker="*" if star else "o", s=150 if star else min(27, (115/n)**2),
                       c="#ffcb55" if star else "white", edgecolors="white",
                       linewidths=.7 if star else .2, zorder=4 if star else 3)
    ax.imshow(tiles, origin="lower", interpolation="nearest")
    skip = max(1, int(np.ceil(n / 22)))
    ax.set_xticks(range(0, n, skip), labels[:-1:skip], rotation=60, ha="right")
    ax.set_yticks(range(0, n, skip), labels[1::skip])
    if n <= 30:
        ax.set_xticks(np.arange(-.5, n), minor=True)
        ax.set_yticks(np.arange(-.5, n), minor=True)
        ax.grid(which="minor", color="white", linewidth=.85)
    ax.spines[:].set_visible(False)
    ax.tick_params(which="both", length=0, pad=5, labelsize=8.5)
    ax.set_xlabel(f"Restart below ({unit})", labelpad=8)
    ax.set_ylabel(f"Exit at or above ({unit})", labelpad=10)
    left, width = .572, .363
    def note(y, s, **style):
        fig.text(left, y, s, **style)

    note(.79, "Net income per elapsed hour", size=15, weight="bold")
    lo, hi = layer["lo"], layer["hi"]
    if lo < hi:
        bar = fig.add_axes([left, .734, width, .026])
        cmap = colors.LinearSegmentedColormap.from_list("legend", layer["gradient"])
        bar.imshow(np.linspace(0, 1, 256)[None, :], aspect="auto", cmap=cmap)
        bar.axis("off")
        note(.705, f"{fmt(lo)} USD/h", color=MUTED, size=10)
        if lo < 0 < hi:
            fig.text(left + width/2, .705, "0", color=MUTED, ha="center", size=10)
        fig.text(left + width, .705, f"{fmt(hi)} USD/h", color=MUTED, ha="right", size=10)
    else:
        note(.718, "All rates are zero." if ranked else "No eligible threshold pairs.", color=MUTED)

    note(.636, f"Top pulse settings ({unit})", weight="bold", size=13)
    offsets = [0., .09, .18, .291]
    for offset, heading in zip(offsets, ["H_in", "H_out", "Net USD/h", "Starts/h"]):
        fig.text(left + offset, .594, heading, size=10, color=MUTED)
    for i, r in enumerate(ranked):
        for offset, key in zip(offsets, ["entry", "exit", "net_h", "starts_h"]):
            value = labels[index[r[key]]] if key in ("entry", "exit") else fmt(r[key])
            fig.text(left + offset, .549 - i * .043, value, size=10.5,
                     weight="bold" if not i else "normal", color=TEAL if not i and r["net_h"] > 0 else INK)
    note(.391, f"Always on {fmt(layer['always'])} USD/h     ·     Idle 0 USD/h", size=10, color=MUTED)
    policy = result["long"]
    if not policy:
        summary = "Stay idle"
    elif policy["mode"] == "always":
        summary = "Run continuously"
    else:
        summary = f"Restart < {labels[index[policy['entry']]]}    /    Exit ≥ {labels[index[policy['exit']]]} {unit}"
    note(.312, "Highest net income across all strategies", size=11, color=MUTED)
    note(.267, summary, size=13 if len(summary) > 36 else 15, weight="bold", color=TEAL)
    note(.195, "★   Best positive pulse     ●   Others within 1%", size=10, weight="bold")
    note(.155, "Gray cells lack estimates. White cells are invalid.", size=9.5, color=MUTED)
    note(.123, "Both axes show implied hash rate (D/τ) at block updates.", size=9.5, color=MUTED)
    note(.091, (f"Showing {len(levels)} of {layer['total_levels']} levels. See heatmap.csv for all pairs."
                if len(levels) < layer['total_levels'] else
                "Small differences can reflect Monte Carlo error."), size=9.5, color=MUTED)
    fig.savefig(out, dpi=155)
    plt.close(fig)


def capacity_chart(out, result, layer, *, pdf=None):
    """Plot every qualifying policy at this peak, including negative net rates."""
    from .capacity import cm_net

    info = layer["capacity"]
    refs = {r["role"]: r for r in layer["references"]}
    points = [r for r in result["heatmap"]
              if r["mh"] == info["mh"] and r["effective_mh"] is not None]
    m, p = result["market"], result["plan"]
    nominal = m["reward"] * 3600 / m["tau"]
    cm = info["cm_break_even_mh"]
    peak = info["mh"]
    blue, green, orange = "#123e69", "#087b6b", "#db561d"
    fig = plt.figure(figsize=(13, 6.35), facecolor="white")
    ax = fig.add_axes([.084, .158, .56, .74])
    ax.set_axisbelow(True)
    ax.grid(color="#d6e1e6", linestyle=(0, (4, 4)), linewidth=.85)
    ax.axhline(0, color="#627781", lw=.9)
    x = [r["effective_mh"] for r in points]
    y = [r["normalized_net"] for r in points]
    xmax = max(max(x, default=peak), cm if cm and cm <= peak else 0.) * 1.035
    line = np.linspace(0., min(peak, xmax), 450)
    continuous = cm_net(line, m["background"], info["cm_revenue_h"], p["cost"]) / nominal
    ax.scatter(x, y, color="#86afd1", linewidths=0, s=1.4 if len(x) > 10000 else
               5 if len(x) > 1000 else 19, alpha=.88, rasterized=True, zorder=2)
    ax.plot([], [], "o", color="#86afd1", ms=6, label="Pulse mining")
    ax.plot(line, continuous, "--", color=orange, lw=1.9, dashes=(5, 4), label="Continuous mining")
    ax.set_xlim(0., xmax)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=8))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=7))
    ax.set_xlabel("Average effective hash rate  (MH/s)", fontsize=13, labelpad=9)
    ax.set_ylabel("Normalized net profit rate", fontsize=13, labelpad=8)
    ax.tick_params(labelsize=10)
    for spine in ax.spines.values():
        spine.set_color("#a9bbc3")
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.012), ncol=2, borderaxespad=0,
              frameon=False, fontsize=11, handlelength=2.6)
    low = min(0., min(y, default=0.), float(continuous.min()))
    high = max(0., max(y, default=0.), float(continuous.max()))
    extent = high - low or 1.
    ax.set_ylim(low - .13 * extent, high + .19 * extent)
    if not points:
        ax.text(.5, .87, "No pulse pair qualified", transform=ax.transAxes,
                ha="center", color=MUTED, bbox=dict(fc="white", ec="none"))
    if cm and cm <= peak:
        ax.plot(cm, 0, "o", mec=orange, mfc="white", mew=1.7, ms=7, zorder=5)
        ax.annotate("CM", (cm, 0), xytext=(-12 if cm > .16*xmax else 12, -23),
                    textcoords="offset points", color=orange, weight="bold", fontsize=10,
                    ha="right" if cm > .16*xmax else "left",
                    arrowprops=dict(arrowstyle="-", color=orange, lw=1.1))
    same_pair = "B" in refs and refs["A"]["effective_mh"] == refs["B"]["effective_mh"] and (
        refs["A"]["entry"], refs["A"]["exit"]) == (refs["B"]["entry"], refs["B"]["exit"])
    for role, color, symbol in [("A", blue, "o"), ("B", green, "s")]:
        if role not in refs or (same_pair and role == "B"):
            continue
        row = refs[role]
        h, net, base = row["effective_mh"], row["normalized_net"], row["cm_matched_net_h"] / nominal
        ax.plot([0, h], [0, net], color=color, lw=1.45, zorder=3)
        ax.plot([h, h], [base, net], color=color, lw=2., zorder=4)
        ax.plot(h, base, "o", mfc="white", mec=orange, ms=5, mew=1.2, zorder=4)
        ax.plot(h, net, symbol, mfc=color, mec="white", ms=9, mew=1.2, zorder=6)
        dx = 13 if role == "A" and h < .94*xmax else -13
        ax.annotate("A / B" if same_pair else role, (h, net), xytext=(dx, 18),
                    textcoords="offset points", color=color, weight="bold", ha="center",
                    arrowprops=dict(arrowstyle="-", color=color, lw=1.05))
    if "PM" in refs:
        row = refs["PM"]
        xy = row["effective_mh"], row["normalized_net"]
        ax.plot(*xy, "o", mfc="none", mec=INK, mew=1.65, ms=10, zorder=5)
        ax.annotate("PM", xy, xytext=(4 if xy[0] > .9*xmax else 28, 28), ha="center",
                    textcoords="offset points", color=INK, fontsize=10, weight="bold",
                    arrowprops=dict(arrowstyle="-", color=INK, lw=1.05))

    left = .688
    def note(y, label, color=INK, size=11, weight="normal"):
        fig.text(left, y, label, color=color, size=size, weight=weight)

    note(.918, f"{fmt(peak)} MH/s peak", size=17, weight="bold")
    note(.864, f"Background {fmt(m['background'])}   ·   Active total {fmt(info['network_peak_mh'])} MH/s", MUTED, 10)
    for role, top, color in [("A", .777, blue), ("B", .605, green)]:
        row = refs.get(role)
        caption = "Highest pulse net" if role == "A" else f"Budget ≤ {fmt(info['effective_budget_mh'])} MH/s"
        note(top, f"{role}   {caption}", color, 12, "bold")
        if row:
            note(top-.049, f"H_in {fmt(row['entry'],4)}   ·   H_out {fmt(row['exit'],4)}", color, 10.5)
            note(top-.095, f"{fmt(row['effective_mh'])} effective MH/s   ·   {fmt(row['net_h'])} USD/h", INK, 10.5)
        else:
            note(top-.049, "No qualifying profitable pair", MUTED, 10)
    if "B" in refs and not same_pair:
        gain = info["efficiency_change_pct"]
        note(.411, f"A → B    {gain:+.1f}% net per effective MH/s", green if gain >= 0 else INK, 11.5, "bold")
        note(.365, f"{info['saved_pct']:.1f}% less hash rate   ·   {info['retained_pct']:.1f}% net retained", MUTED, 10)
    elif same_pair:
        note(.408, "A also meets the budget for B.", MUTED, 10)
    bound = ("No finite limit" if cm is None else
             f"{fmt(cm)} MH/s" if cm else "No positive range")
    note(.264, f"CM break-even    {bound}", orange, 11.5, "bold")
    pm = info["pm_max_effective_mh"]
    note(.202, "PM maximum    " + (f"{fmt(pm)} MH/s" if pm else "No profitable pair"), blue, 11.5, "bold")
    note(.147, f"{len(points):,} qualifying pairs   ·   {info['profitable_pairs']:,} profitable", MUTED, 10)
    note(.098, "PM is the highest profitable rate tested.", MUTED, 10)
    fig.text(.084, .035, "Origin lines show net per effective hash rate. Vertical gaps compare equal average rates.",
             fontsize=9.8, color=MUTED)
    fig.savefig(out, format="png", dpi=145)
    if pdf is not None:
        fig.savefig(pdf, format="pdf", dpi=200)
    plt.close(fig)
