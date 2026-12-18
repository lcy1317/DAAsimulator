"""Standalone local report and machine-readable tables."""
from __future__ import annotations

import base64
import csv
from html import escape
import json
from pathlib import Path

from .charts import fmt, heatmap_chart, heatmap_layers, label, plt, schedule_chart, strategy_chart
from .market import Market
from .model import Plan, example_path


def _decision(result):
    x, r = result["market"]["current"], result["long"]
    if not r:
        return "Stay idle", "No tested long-run policy has positive expected net income."
    if r["mode"] == "always":
        return "Run continuously", ("No restart or exit threshold is needed. A single startup cost "
                                    "has a negligible effect on the long-run average.")
    action = "Start mining" if x < r["entry"] else "Stop mining" if x >= r["exit"] else "Keep the previous state"
    return action, (f"After each block, check the implied hash rate D/τ. Restart below "
                    f"<b>{fmt(r['entry'])} MH/s</b> and exit at or above <b>{fmt(r['exit'])} MH/s</b>. "
                    f"Keep the previous state between these thresholds. At steady state, average active time "
                    f"is {fmt(r['on_min'])} min and mean wait is {fmt(r['wait_min'])} min "
                    f"({fmt(r['starts_h'])} starts per hour).")


def _window(result):
    r, p = result["short"], result["plan"]
    if r:
        stop = (f" Stop early if D/τ reaches {fmt(result['break_even'])} MH/s."
                if result["break_even"] else "")
        return (f"Start at {label(r)} for up to {fmt(p['minutes'])} min.{stop} "
                f"Allow one start in this window. Average active time is {fmt(r['minutes'])} min.")
    if result["spot_gross_per_mh_h"] * (1 - p["pool_pct"] / 100) <= p["cost"]:
        return "Stay idle for this window. Current revenue after pool fees cannot cover the running cost."
    return ("Stay idle for this window. The current margin is positive, but none of the tested "
            "loads covers both startup and operating costs over the window.")


def _timing(first):
    if not first:
        return ""
    if first["mean_minutes"] is None:
        return "Some paths reached the block limit before switching, so the first-switch mean is unavailable."
    what = "Time to the first exit" if first["active"] else "Time to the first restart from idle"
    return (f"{what} averages <b>{fmt(first['mean_minutes'])} minutes</b> from the current difficulty "
            f"over {first['paths']:,} independent paths. The chart shows a single path. "
            "Use block updates to switch, since actual times vary.")


def _source(result):
    m = result["market"]
    src = m["source"]
    params = (f"ASERT half-life {fmt(m['parameter'])} s" if m["daa"] == "asert"
              else f"EMA window {fmt(m['parameter'])} blocks")
    details = [f"Target interval {fmt(m['tau'])} s, {params}. Background {fmt(m['background'])} MH/s. "
               f"Current implied hash rate {fmt(m['current'])} MH/s."]
    if "height" in src:
        details.append(f"Block {int(src['height']):,}, difficulty {fmt(src['difficulty'])}. "
                       f"The latest block target approximates current difficulty. The trailing 24-hour "
                       f"network rate approximates background. Fees are averaged over {int(src['fee_blocks'])} blocks.")
        details.append("Latest block time " + escape(str(src.get("block_time_utc", "unknown"))) +
                       ". The floating-point ASERT approximation omits fixed-point rounding on the network.")
    elif "difficulty" in src:
        details.append(f"Raw difficulty {fmt(src['difficulty'], 6)}, {fmt(src['hashes_per_diff'])} hashes per unit.")
    if "subsidy_coins" in src:
        details.append(f"Subsidy {fmt(src['subsidy_coins'], 8)} coins and fees "
                       f"{fmt(src['tx_fee_coins'], 8)} coins per block at USD {fmt(src['usd_per_coin'], 6)} per coin.")
    details.append(f"Block value including transaction fees is USD {fmt(m['reward'], 6)} before pool fees.")
    costs = result.get("cost_inputs")
    if costs:
        details.append(f"Electricity USD {fmt(costs['energy_per_mh_h'], 6)} and "
                       f"rent USD {fmt(costs['rent_per_mh_h'], 6)} per MH/s per active hour.")
    if "quote_fetched_utc" in src:
        details.append("USD quote retrieved at " + escape(str(src["quote_fetched_utc"])) + ".")
    for k in ("stats_url", "blocks_url", "price_url", "protocol_url"):
        if k in src:
            url = escape(str(src[k]))
            details.append(f'<a href="{url}">{url}</a>' if url.startswith("https://") else url)
    return "<br>".join(details)


def _checks(r):
    check, long = r["asert_check"], r["long"]
    extra = ""
    if check and check["status"] == "checked":
        status = "inside" if check["in_interval"] else "outside"
        extra = (f"The independent ASERT solver estimates {fmt(check['net_h_480'])} USD/h at 480 bins "
                 f"and {fmt(check['net_h_960'])} USD/h at 960 bins. The latter falls {status} the "
                 f"approximate 95% Monte Carlo interval.")
    elif check:
        extra = "The discrete solver could not cross-check this configuration. Only simulation estimates are shown."
    if long:
        close = [fmt(x["mh"]) for x in r["by_load"] if x["net_h"] >= .99 * long["net_h"]]
        if len(close) > 1:
            extra += f" Loads within 1% of the highest long-run net income include {', '.join(close)} MH/s."
    return extra


def _card(title, row, key):
    if not row:
        return f"<article><small>{title}</small><h2>Stay idle</h2>Zero net income</article>"
    unit = "USD/h" if key == "net_h" else "USD"
    return (f"<article><small>{title}</small><h2>{label(row)}</h2>"
            f"<b>{fmt(row[key])} ± {fmt(row['half95'])} {unit}</b> net</article>")


def _rows(r):
    short, long = r["short"], r["long"]
    rows = []
    for kind, table in (("long", r["by_load"]), ("short", r["window"])):
        for x in table:
            if kind == "long":
                category = "Pulse" if x["mode"] == "pulse" else "Always on"
                money = [x["gross_h"], x["pool_h"], x["running_h"] + x["startup_h"], x["net_h"]]
                time, rule = fmt(x["duty"] * 100, 1) + "%", (
                    f"{fmt(x['entry'])} / {fmt(x['exit'])}" if x["entry"] else "—")
                selected = long
            else:
                category = "Single" if x["minutes"] else "Idle"
                money = [x[k] for k in ("gross", "pool", "costs", "net")]
                time, rule, selected = fmt(x["minutes"]) + " min", "—", short
            best = "best" if selected and selected["mh"] == x["mh"] else ""
            cells = [fmt(x["mh"]), category, *map(fmt, money), fmt(x["gross_per_mh_h"], 4),
                     fmt(x["net_per_mh_h"], 4), time, rule]
            rows.append(f'<tr class="{best}" data-kind="{kind}">' +
                        "".join(f"<td>{v}</td>" for v in cells) + "</tr>")
    return "".join(rows)


def _image(path):
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _html(r, out, layers, default):
    m, p, sample = r["market"], r["plan"], r["sampling"]
    action, policy = _decision(r)
    name = escape(m["name"])
    mode = {"demo": "Hypothetical example", "bch": "Network snapshot",
            "snapshot": "Saved snapshot", "custom": "Custom inputs"}[r["mode"]]
    baseline = r["continuous"]
    cards = (_card(f"Single window · {fmt(p['minutes'])} min", r["short"], "net") +
             _card("Long run · including idle time", r["long"], "net_h") +
             _card("Continuous mining or idle", baseline if baseline["net_h"] > 0 else None, "net_h"))
    now_gross = r["spot_gross_per_mh_h"]
    now_net = now_gross * (1 - p["pool_pct"] / 100) - p["cost"]
    # Heatmap data contains only numeric outputs, colors and fixed labels.
    data = json.dumps(dict(layers=layers, default=default), allow_nan=False, separators=(",", ":"))
    interactive = Path(__file__).with_name("heatmap.html").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{name} · Mining returns</title>
<style>
*{{box-sizing:border-box}}body{{background:#f3f6f6;color:#163749;font:15px/1.65 'Segoe UI',Arial,sans-serif;margin:0}}
main{{max-width:1180px;margin:auto;padding:28px 20px 64px}}header{{border-bottom:2px solid #0b7a67;padding:10px 0}}
h1,h2,h3{{margin:4px 0 8px;line-height:1.4}}h1{{font-size:29px}}h2{{font-size:26px}}small,p{{color:#4b6773}}
small{{font-size:14px}}b{{color:#06715e}}section,article{{background:white;border:1px solid #dbe6e7;padding:20px;border-radius:12px}}
section{{margin-top:16px}}.summary{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-top:18px}}
article{{font-variant-numeric:tabular-nums}}img{{width:100%;display:block}}.scroll{{overflow:auto}}
table{{width:100%;font-size:14px;white-space:nowrap;border-collapse:collapse;text-align:right;font-variant-numeric:tabular-nums}}
th,td{{padding:10px 7px;border-bottom:1px solid #e2ebeb}}th{{background:#f0f5f6}}.best{{background:#d8f4e9;font-weight:600}}
tbody tr:hover{{outline:1px solid #338a82}}button{{border:0;padding:8px 20px;border-radius:6px;cursor:pointer;color:#174f53;margin:6px 6px 8px 0}}
button[aria-pressed=true]{{background:#087c69;color:white}}p{{margin:9px 0;overflow-wrap:anywhere}}
body.long [data-kind="short"],body.short [data-kind="long"]{{display:none}}
@media(max-width:680px){{.summary{{grid-template-columns:1fr}}section,article{{padding:12px}}main{{padding:15px 10px}}}}

a{{color:#265d8d}}h3{{font-size:20px}}button,select{{font:inherit}}h2{{margin-top:8px}}
</style><body class="long"><main><header><small>{mode} &nbsp; / &nbsp; {m['daa'].upper()} &nbsp; / &nbsp; Capacity {fmt(p['capacity'])} MH/s</small>
<h1>{name} · Mining returns</h1>Ranked by total expected net income. At the current difficulty, each MH/s earns
{fmt(now_gross,5)} USD/h gross and {fmt(now_net,5)} USD/h after pool fees and running costs.</header>
<div class="summary">{cards}</div><section><h3>{action} under the long-run policy</h3>{policy}
<p><b>Single window</b> · {_window(r)}</p>
<p>{_checks(r)}</p></section>
<section id="thresholds"><script type="application/json" id="grid-data">{data}</script>
<img id="map-image" src="{_image(out/'heatmap.png')}" alt="Restart and exit threshold heatmap with top pulse settings">
{interactive}</section>
<section><img src="{_image(out/'strategy.png')}" alt="Net income by added hash rate for each horizon"></section>
<section><img src="{_image(out/'schedule.png')}" alt="Sample path of implied and added hash rate">
<p>{_timing(r["first_switch"])}</p></section>
<section><h3>Compare hash rates</h3><div id="tabs">
<button aria-pressed="true" onclick="pick('long',this)">Long run</button>
<button aria-pressed="false" onclick="pick('short',this)">Single window</button></div>
<p data-kind="long">Totals are in USD per elapsed hour. Active time includes all mining periods as a share of total time.</p>
<p data-kind="short">Totals are in USD for the whole window. Active time is the mean duration across paths.</p>
<div class="scroll"><table><thead><tr><th>MH/s</th><th>Policy</th><th>Gross</th><th>Pool fee</th><th>Run + start</th><th>Net</th>
<th>Gross per unit</th><th>Net per unit</th><th>Active</th><th>Restart / exit</th></tr></thead><tbody>{_rows(r)}</tbody></table></div>
<p>Per-unit rates are USD per MH/s per elapsed hour, including idle time. Thresholds are in MH/s.
Green highlights the highest positive net income for this horizon. Staying idle earns zero.</p></section>
<section><h3>Inputs and method</h3><p>{_source(r)}</p>
<p>Running cost {fmt(p['cost'],6)} USD per MH/s per active hour, pool fee {fmt(p['pool_pct'])}%,
startup cost {fmt(p['start_cost'])} USD per activation. Idle costs are zero. Depreciation, taxes and opportunity costs are excluded.</p>
<p>Seed {p['seed']}. The single window uses {sample['window_paths']:,} paths. Each of {sample['grid_points']:,}
long-run policies uses {sample['final_paths']} independent paths of {sample['final_blocks']:,} blocks after
{sample['warmup']:,} warm-up blocks. The same random draws are shared across policies.
{sample['eligible']:,} policies qualified, including continuous mining. Pulses require at least
{3*sample['final_paths']} completed cycles across paths. Continuous ASERT mining uses its steady-state expectation.</p>
<p>Rewards reflect expected block shares. The ± values indicate approximate 95% Monte Carlo errors for fixed policies,
without adjustment for selection. Price, background and block reward stay fixed.
The model excludes solo payout variance, pool settlement differences and price risk.</p></section></main>
<script>function pick(mode,button){{document.body.className=mode;document.querySelectorAll('#tabs button').forEach(b=>b.setAttribute('aria-pressed',b===button));}}</script></body></html>"""


def write_report(out: Path, result):
    out.mkdir(parents=True, exist_ok=True)
    for stem, data in (("market", result["market"]), ("summary", result)):
        (out / f"{stem}.json").write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2),
                                          encoding="utf-8")
    trace = example_path(Market(**result["market"]), Plan(**result["plan"]), result["long"])
    for key in ("window", "by_load", "finalists", "heatmap", "schedule"):
        rows = trace if key == "schedule" else result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    layers, default = heatmap_layers(result)
    with plt.rc_context():
        strategy_chart(out / "strategy.png", result)
        schedule_chart(out / "schedule.png", result, trace)
        heatmap_chart(out / "heatmap.png", result, layers[default])
    (out / "report.html").write_text(_html(result, out, layers, default), encoding="utf-8")
