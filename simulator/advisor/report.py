"""Standalone local report and machine-readable tables."""
from __future__ import annotations

import base64
import csv
from io import BytesIO
from html import escape
import json
from pathlib import Path

from ..networks import describe
from .charts import capacity_chart, fmt, heatmap_chart, heatmap_layers, label, plt, schedule_chart, strategy_chart
from .cycles import CHOICE_FIELDS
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
    params = describe(m["daa"], m["parameter"], src.get("xcb_parent_uncles", False))
    interval = "Reference interval" if m["daa"] == "cryptore" else "Target interval"
    details = [f"{interval} {fmt(m['tau'])} s, {params}. Background {fmt(m['background'])} MH/s. "
               f"Current implied hash rate {fmt(m['current'])} MH/s."]
    if "network" in src:
        details.append("Offline DAA preset " + escape(src["network"]) +
                       ". Background, work and rewards come from scenario inputs.")
    notes = {
        "bitcoin": "Simulation starts a new retarget period. Compact target rounding and the proof-of-work limit are omitted.",
        "monero": "The model uses increasing timestamps and initializes prior blocks at the current work and target spacing.",
        "cryptore": "The reference interval is nominal. The model uses a fixed parent uncle status and applies the timing update after each block.",
        "qpow": "The model applies the QPoW update after each simulated block.",
        "asert": "The simulation uses a local anchor and floating-point ASERT after each block.",
        "wtema": "The model uses a continuous reciprocal target without compact rounding or a proof-of-work limit.",
    }
    if m["daa"] in notes:
        details.append(notes[m["daa"]])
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
                 f"and {fmt(check['net_h_960'])} USD/h at 960 bins.")
        if check["in_interval"] is not None:
            extra += f" The latter falls {status} the approximate 95% Monte Carlo interval."
    elif check:
        extra = "The independent discrete solver could not cross-check this configuration."
    if long:
        close = [fmt(x["mh"]) for x in r["by_load"] if x["net_h"] >= .99 * long["net_h"]]
        if len(close) > 1:
            extra += f" Loads within 1% of the highest long-run net income include {', '.join(close)} MH/s."
    return extra


def _card(title, row, key):
    if not row:
        return f"<article><small>{title}</small><h2>Stay idle</h2>Zero net income</article>"
    unit = "USD/h" if key == "net_h" else "USD"
    error = f" ± {fmt(row['half95'])}" if row["half95"] else ""
    return (f"<article><small>{title}</small><h2>{label(row)}</h2>"
            f"<b>{fmt(row[key])}{error} {unit}</b> net</article>")


def _method(sample, daa):
    if sample.get("capacity_step") is not None:
        return (f"The fixed-peak ASERT sweep uses {sample['integration_nodes']:,} quadrature nodes and "
                f"{fmt(sample['capacity_step'], 5)} MH/s spacing. Thresholds start at the background "
                "and exclude the full active rate. Each pair retains the difficulty overshoot across phases.")
    if sample["threshold_grid"] is not None:
        low, high, step = sample["threshold_grid"]
        return (f"ASERT steady-state integration uses implied thresholds from {fmt(low)} to "
                f"{fmt(high)} MH/s in steps of {fmt(step)}. The model carries difficulty across "
                "phase changes. A finer integration grid checks shortlisted pairs before the final ranking. "
                "Exits at or above the active network rate and unresolved cycles are excluded.")
    return (f"The policy search uses {sample['final_paths']} paths of {sample['final_blocks']:,} blocks "
            f"after {sample['warmup']:,} warm-up blocks. Shocks are paired across policies. "
            f"Pulses require at least {3*sample['final_paths']} complete cycles. "
            + ("Continuous ASERT mining uses its steady-state expectation." if daa == "asert" else
               "Continuous mining is simulated under the same rule."))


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


def _capacity_overview(layers):
    if len(layers) <= 1:
        return ""
    rows = []
    for layer in layers:
        c = layer["capacity"]
        refs = {r["role"]: r["effective_mh"] for r in layer["references"]}
        values = [c["mh"], c["network_peak_mh"], refs.get("A"), refs.get("B"),
                  c["cm_break_even_mh"], c["cm_break_even_total_mh"],
                  c["pm_max_effective_mh"], c["pm_max_total_mh"]]
        cells = [fmt(v, 3) for v in values]
        if c["cm_break_even_mh"] is None:
            cells[4:6] = ["Unbounded", "Unbounded"]
        rows.append("<tr>" + "".join(f"<td>{v}</td>" for v in cells) + "</tr>")
    widest = max((c for c in (layer["capacity"] for layer in layers)
                  if c["pm_max_effective_mh"] is not None),
                 default=None, key=lambda c: c["pm_max_effective_mh"])
    message = (f"Across all peaks, the highest profitable pulse rate tested was "
               f"<b>{fmt(widest['pm_max_effective_mh'])} effective MH/s</b> at "
               f"{fmt(widest['mh'])} MH/s peak, or {fmt(widest['pm_max_total_mh'])} MH/s total."
               if widest else "No peak had a qualifying profitable pulse.")
    return f"""<p>{message}</p><details><summary>Compare capacity across {len(layers)} peaks (MH/s)</summary>
<div class="scroll"><table><thead><tr><th>Peak</th><th>Active total</th><th>A effective</th>
<th>B effective</th><th>CM break-even</th><th>CM total</th><th>PM effective max.</th>
<th>PM total avg.</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<small>Entries refer to tested pairs. A dash indicates an unavailable estimate.</small></details>"""


def _capacity_panels(result, out, layers, default):
    """Render a self-contained comparison for every selectable peak."""
    panels = []
    for i, layer in enumerate(layers):
        c, refs = layer["capacity"], layer["references"]
        image = BytesIO()
        capacity_chart(image, result, layer, pdf=out / "capacity.pdf" if i == default else None)
        if i == default:
            (out / "capacity.png").write_bytes(image.getvalue())
        chart = base64.b64encode(image.getvalue()).decode("ascii")
        cm = c["cm_break_even_mh"]
        if cm is None:
            limit = "Zero running cost gives no finite continuous break-even rate."
        elif cm == 0:
            limit = "Continuous mining has no positive range at this cost."
        else:
            limit = (f"Continuous break-even is <b>{fmt(cm)} MH/s</b> added, "
                     f"{fmt(c['cm_break_even_total_mh'])} MH/s total.")
            if cm > c["mh"]:
                limit += " This exceeds the selected peak."
        note = []
        if c["budget_is_default"]:
            note.append("B uses the default budget of 20% of the selected peak.")
        if not refs:
            note.append("No tested pulse qualified with positive net income at this peak.")
        elif c["saved_mh"] is None:
            note.append("No profitable pair met the effective-rate budget for B.")
        elif c["saved_mh"] == 0:
            note.append("A already meets the budget for B.")
        else:
            note.append(f"Moving from A to B frees {fmt(c['saved_mh'], 3)} MH/s on average "
                        f"and retains {fmt(c['retained_pct'], 1)}% of A’s net income.")
        pm = next((r for r in refs if r["role"] == "PM"), None)
        if pm:
            note.append(f"The highest profitable pulse rate tested is {fmt(c['pm_max_effective_mh'])} "
                        f"MH/s added, {fmt(c['pm_max_total_mh'])} MH/s total. Finer thresholds may change it.")
            low = pm["replay_net_h"] - pm["replay_half95"]
            if low <= 0:
                note.append("<strong>The independent replay does not establish positive net income at PM.</strong>")
        if result["market"]["daa"] != "asert":
            note.append("The continuous curve estimates returns at the simulated continuous block rate "
                        "for this peak. Block timing can change at other loads.")
        table = []
        for row in refs:
            role = row["role"]
            values = [fmt(row["entry"], 5), fmt(row["exit"], 5), fmt(100 * row["duty"]) + "%",
                      fmt(row["effective_mh"], 4), fmt(row["total_effective_mh"], 4),
                      fmt(row["normalized_net"], 6), fmt(row["net_h"], 4),
                      fmt(row["net_per_effective_mh_h"], 5), fmt(row["cm_matched_net_h"], 4),
                      fmt(row["gain_h"], 4), fmt(row["net_cycle"], 4),
                      fmt(row["replay_net_h"], 3) + " ± " + fmt(row["replay_half95"], 3)]
            table.append(f'<tr><td><button data-role="{role}">{role} · {row["purpose"]}</button></td>'
                         + "".join(f"<td>{v}</td>" for v in values) + "</tr>")
        hidden = "hidden" if i != default else ""
        panels.append(f"""<div class="capacity-panel" {hidden}>
<p>Installed capacity <b>{fmt(c['installed_mh'])} MH/s</b> · Background {fmt(c['background_mh'])} MH/s ·
Maximum network total <b>{fmt(c['network_limit_mh'])} MH/s</b> · Budget for B {fmt(c['effective_budget_mh'])} MH/s</p>
<img src="data:image/png;base64,{chart}" alt="Pulse and continuous net profit at equal effective hash rates for {fmt(c['mh'])} MH/s peak">
<p>{limit} {' '.join(note)}</p>
<div class="scroll"><table class="cap-table" aria-label="Effective capacity reference policies" {'' if table else 'hidden'}>
<thead><tr><th>Reference policy</th><th>H<sub>in</sub></th><th>H<sub>out</sub></th><th>Duty</th>
<th>Effective<br>MH/s</th><th>Total avg.<br>MH/s</th><th>Normalized<br>net</th><th>Net<br>USD/h</th>
<th>Net / effective<br>MH/s per hour</th><th>Equal-rate CM<br>USD/h</th><th>Gain<br>USD/h</th>
<th>Net / cycle<br>USD</th><th>Replay<br>USD/h ± 95% error</th></tr></thead>
<tbody>{''.join(table)}</tbody></table></div></div>""")
    return "".join(panels)


def _html(r, out, layers, default):
    m, p, sample = r["market"], r["plan"], r["sampling"]
    action, policy = _decision(r)
    name = escape(m["name"])
    mode = {"demo": "Hypothetical example", "bch": "Network snapshot",
            "network": "Network preset with scenario inputs",
            "snapshot": "Saved snapshot", "custom": "Custom inputs"}[r["mode"]]
    baseline = r["continuous"]
    cards = (_card(f"Single window · {fmt(p['minutes'])} min", r["short"], "net") +
             _card("Long run · highest hourly net including waits", r["long"], "net_h") +
             _card("Continuous mining or idle", baseline if baseline["net_h"] > 0 else None, "net_h"))
    now_gross = r["spot_gross_per_mh_h"]
    now_net = now_gross * (1 - p["pool_pct"] / 100) - p["cost"]
    # Heatmap data contains only numeric outputs, colors and fixed labels.
    data = json.dumps(dict(layers=layers, default=default, mode=(r["long"] or {}).get("mode", "idle"),
                           fields=CHOICE_FIELDS), allow_nan=False, separators=(",", ":"))
    panels = _capacity_panels(r, out, layers, default)
    interactive = Path(__file__).with_name("heatmap.html").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{name} · Mining returns</title>
<style>
*{{box-sizing:border-box}}body{{background:#f3f6f6;color:#163749;font:15px/1.65 'Segoe UI',Arial,sans-serif;margin:0}}
main{{max-width:1330px;margin:auto;padding:28px 20px 64px}}header{{border-bottom:2px solid #0b7a67;padding:10px 0}}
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

.cap-table td:first-child,.cap-table th:first-child{{position:sticky;left:0;background:white;text-align:left}}
.cap-table button{{margin:0;padding:5px 9px;background:#e9f3f5;font-size:14px;font-weight:600}}
.cap-table button:hover{{background:#d2e9eb}}.capacity-panel strong{{color:#98452d}}
a{{color:#265d8d}}h3{{font-size:20px}}button,select{{font:inherit}}h2{{margin-top:8px}}
</style><body class="long"><main><header><small>{mode} &nbsp; / &nbsp; {m['daa'].upper()} &nbsp; / &nbsp; Capacity {fmt(p['capacity'])} MH/s</small>
<h1>{name} · Mining returns</h1>Ranked by total expected net income. At the current difficulty, each MH/s earns
{fmt(now_gross,5)} USD/h gross and {fmt(now_net,5)} USD/h after pool fees and running costs.</header>
<div class="summary">{cards}</div><section><h3>{action} under the highest-net long-run policy</h3>{policy}
<p><b>Single window</b> · {_window(r)}</p>
<p>{_checks(r)}</p></section>
<section id="thresholds"><script type="application/json" id="grid-data">{data}</script>
<div class="maphead"><h2>Effective hash rate and capacity</h2>
<label id="cap-control" hidden>Peak dispatch <select id="cap-load"></select></label></div>
<p>Average effective rate equals the selected peak times the active share of elapsed time.
Total average hash rate includes the background. All thresholds are implied MH/s.</p>
{_capacity_overview(layers)}
{panels}
<p class="note">Select a reference policy to inspect its thresholds below. A and B compare positive pulse policies.
PM marks a capacity observation. Compare income with continuous mining (CM) and staying idle before deciding.
Normalized net divides hourly net by the nominal gross network reward per hour.</p>
</section><section>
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
<p>Seed {p['seed']}. The single window uses {sample['window_paths']:,} paths. {_method(sample, m['daa'])}
{sample['eligible']:,} of {sample['grid_points']:,} policy and load combinations qualified, including continuous mining.</p>
<p>Each listed pulse choice is replayed on {sample['final_paths']} independent paths of
{sample['final_blocks']:,} blocks after {sample['warmup']:,} warm-up blocks. Loss frequencies use only complete
start-to-start cycles. Solo payouts sample full block wins without pool charges. Proportional payouts apply
the configured fee. Rankings use expected block shares. The ± values are approximate 95% Monte Carlo errors
for individual estimates, without adjustment for selection. Price, background and block reward stay fixed.</p></section></main>
<script>function pick(mode,button){{document.body.className=mode;document.querySelectorAll('#tabs button').forEach(b=>b.setAttribute('aria-pressed',b===button));}}</script></body></html>"""


def write_report(out: Path, result):
    out.mkdir(parents=True, exist_ok=True)
    for stem, data in (("market", result["market"]), ("summary", result)):
        with (out / f"{stem}.json").open("w", encoding="utf-8") as stream:
            compact = stem == "summary" and len(result["heatmap"]) > 10000
            json.dump(data, stream, ensure_ascii=False, allow_nan=False,
                      indent=None if compact else 2, separators=(",", ":") if compact else None)
    trace = example_path(Market(**result["market"]), Plan(**result["plan"]), result["long"])
    for key in ("window", "by_load", "finalists", "heatmap", "recommendations",
                "capacity", "capacity_choices", "schedule"):
        rows = trace if key == "schedule" else result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8-sig") as f:
            fields = CHOICE_FIELDS if key == "recommendations" else dict.fromkeys(k for r in rows for k in r)
            if key == "capacity_choices":
                leading = ("role", "purpose", "mh", "entry", "exit", "effective_mh", "total_effective_mh", "net_h")
                fields = dict.fromkeys([*leading, *fields])
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
    layers, default = heatmap_layers(result)
    with plt.rc_context():
        strategy_chart(out / "strategy.png", result)
        schedule_chart(out / "schedule.png", result, trace)
        heatmap_chart(out / "heatmap.png", result, layers[default])
    (out / "report.html").write_text(_html(result, out, layers, default), encoding="utf-8")
