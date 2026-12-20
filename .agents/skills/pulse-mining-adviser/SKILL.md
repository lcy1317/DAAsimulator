---
name: pulse-mining-adviser
description: "Run DAAsimulator for pulse mining, effective hash rate, network capacity, Figure 8 or Figure 11 allocation curves, and matched continuous mining. Choose a network, DAA or custom parameters. Use for Quantus, Pearl, Bitcoin, Monero, Kryvon, Core Blockchain (XCB), BCH, ASERT, WTEMA, QPoW, Cryptore, epoch, LWMA, EMA or DigiShield simulations. Produce English mining reports with fees, prices, hash rate sizing, H_in and H_out choices, net cycle returns and heatmaps."
---

# Pulse Mining Adviser

**Use English throughout, even when the request is in another language.** Apply this to questions, progress updates, recommendations, tables, charts, legends, captions, exports and the final answer. Preserve project names, tickers, units and original URLs.

**Generate and link the standalone interactive `report.html` and `recommendations.csv` for every mining returns analysis, even when the user does not specify a format.** Run the advisor to produce both files. The chat summary should guide the reader through the report. Keep the interactive controls and charts usable offline.

Run from the DAAsimulator root containing `simulator/advisor/` and `requirements.txt`. On Windows, use `.\.venv\Scripts\python.exe` in place of `python` if the project environment exists. Otherwise use Python 3.12 with the packages in `requirements.txt`. Read public data, simulate and produce local reports. No mining account or rig access is needed.

## Identify the network or rule first

Read the request and any supplied snapshot before asking for inputs. Run `python -m simulator.advisor --list-networks` for the installed presets. Use the [network and rule tables](../../../README.md#network-rules-and-sources) for pinned sources, options and model limits.

1. If the user already specified a network, a DAA with parameters, a saved market or the hypothetical demo, use that choice. Ask only for unresolved details. When no choice is given, start with “Which network or difficulty rule should I simulate? You can give a network name, the DAA and block interval with its settings, or a saved market.json. I can also run the 60-second ASERT demo.”
2. Map Quantus Network, Pearl Network, Bitcoin (BTC), Monero (XMR), Kryvon, Core Blockchain (XCB) and Bitcoin Cash (BCH) to `--network quantus|pearl|bitcoin|monero|kryvon|xcb|bch`. Confirm ambiguous names, particularly Core DAO versus XCB and Bitcoin versus Bitcoin Cash. Use one key. A preset supplies the DAA and timing. For live BCH use `--project bch` separately. For a saved market use `--snapshot` alone with plan inputs.
3. For custom settings use `--project custom --name NAME --daa RULE --tau SECONDS`. Request the missing rule-specific setting. ASERT takes `--half-life` in seconds, WTEMA takes `--wtema-half-life` in seconds, and EMA, generic epoch, LWMA and DigiShield take `--ema-window`, `--epoch-window`, `--lwma-window` and `--digishield-averaging-window` in blocks. Bitcoin, Monero, QPoW and Cryptore have fixed rule constants. XCB allows `--xcb-parent-uncles` for the all-parents-with-uncles scenario. If only a parameter set is given, infer a rule only when unambiguous. A target and a half-life alone may fit multiple rules.
4. When requested settings differ from a preset, run a labeled custom scenario for intentional changes. Clarify conflicts that change the intended rule. Never silently substitute ASERT or EMA for an unsupported rule. For unsupported rules, identify the missing implementation and request the relevant specification.
5. After resolving the rule, gather missing inputs together. Ask for background MH/s, current implied MH/s or calibrated work, block value including fees, available MH/s, pool fee and active cost. Look up verifiable public inputs when requested. State which data are manual, retrieved or assumed. Use the hypothetical values below only for a demo or an explicitly labeled scenario.

For an offline Bitcoin **example** with synthetic economics, run

```bash
python -m simulator.advisor --network bitcoin --background 100 --current 100 --reward-usd 100 --capacity 80 --loads 40 80 --pool-pct 2 --unit-cost 3 --minutes 30 --out results/advisor/bitcoin-example
```

For a rule-only experiment with no pricing objective, use `python -m simulator.main --network monero --reps 4 --blocks 30000 -j 2 --csv` with the selected rule or preset. Report the parameters, seed, cycle completion rate and output location. Do not infer USD profit from normalized rewards.

## Set the inputs

- For the hypothetical case run `python -m simulator.advisor`. The ASERT demo assumes a 60 s target, 1,800 s half-life, 100 MH/s background, 100 MH/s current implied hash rate and USD 100 per block including transaction fees. The demo also assumes 100 MH/s available, a 2% pool fee, USD 36 per MH/s per active hour, zero start and idle costs, and a 60-minute window. Identify assumptions and replace any values the user supplies.
- For real projects, verify the chain, hardware compatibility, DAA version, block interval, current work target, miner subsidy, fee allocation and quote timestamp against the protocol, node source and data feeds. Exclude the proposed equipment from the background. Obtain capacity, pool fee and operating cost or run clearly labeled scenarios. Never silently apply demo rates to a real project.
- Use MH/s throughout. 1 GH/s = 1,000 MH/s and 1 TH/s = 1,000,000 MH/s. Divide rig power by rig hash rate for `--watts-per-mh`. Power times USD/kWh divided by 1,000 gives electricity cost per MH/s per active hour. Add `--rent` in the same units or use the all-in `--unit-cost`. Use `--start-cost` for USD per activation. A pool fee of 2% is `--pool-pct 2`.
- Give scenarios separate `--out results/advisor/<name>` folders to preserve previous reports.

## Choose the data source

For Bitcoin Cash use the [ASERT specification](https://documentation.cash/protocol/forks/2020-11-15-asert.html), [Blockchair stats](https://api.blockchair.com/bitcoin-cash/stats), [recent blocks](https://api.blockchair.com/bitcoin-cash/blocks?limit=24) and [Coinbase USD spot quote](https://docs.cdp.coinbase.com/coinbase-business/track-apis/prices). Hardware and costs in this example are illustrative.

```bash
python -m simulator.advisor --project bch --capacity 100000000 --watts-per-mh 0.00002 --electricity-kwh 0.06 --pool-pct 2 --out results/advisor/bch
```

The last block's nBits approximates current difficulty. The trailing 24-hour hash rate approximates background. The reward includes the latest subsidy and average transaction fees over 24 blocks at the observed USD price. Mention snapshot timing and the floating-point ASERT approximation. Flag stale or inconsistent feeds. For offline replay replace `--project bch` with `--snapshot <market.json>` and keep the hardware and cost inputs.

For a custom scenario, verify the adjustment rule and supply its timing explicitly.

```bash
python -m simulator.advisor --project custom --name Example --daa asert --tau 60 --half-life 1800 --background 100 --current 110 --reward-usd 100 --capacity 80 --pool-pct 2 --unit-cost 36 --minutes 30 --steps 8 --out results/advisor/example
```

- For EMA, replace ASERT and its half-life with `--daa ema --ema-window 40`.
- `--current` is expected work in MH divided by target seconds. Alternatives are `--work-hashes` or `--difficulty` with the chain's `--hashes-per-diff` conversion. Raw difficulty is dimensionless.
- `--reward-usd` includes transaction fees. For coin-denominated inputs use `--subsidy` and `--tx-fee-coins` with either `--ticker BCH` or `--usd-per-coin`. Count each fee once.
- The model holds prices, rewards and background constant. Idle cost is zero. If prices, availability or activation costs are uncertain, compare scenarios and explain which assumptions change the decision.

## Generate the threshold report

Use the same advisor command for every scenario. By default it samples a scaled grid of implied hash rates with Monte Carlo simulation under the selected DAA. Use implied MH/s for thresholds. QPoW and Cryptore can center on an implied rate different from the physical background. Bitcoin starts at a period boundary. Monero uses a steady prehistory. Kryvon uses a local post-activation anchor. Disclose these assumptions when relevant. For a specified ASERT range, append `--threshold-grid LOW HIGH STEP` in MH/s to integrate steady-state cycles on that grid. Choose 2 to 101 levels. If integration is outside its numerical range, rerun without the flag and disclose the grid change.

Use `--loads` for specific additional hash rates or `--steps` for evenly spaced rates. To reproduce the ten-load interactive example, run the following hypothetical USD 60/block scenario. Its 66.67 MH/s load is the continuous break-even addition for this example. It does not bound the peak of a pulse.

```bash
python -m simulator.advisor --capacity 1000 --loads 50 "66.66666666666666" 100 150 200 250 300 400 500 1000 --reward-usd 60 --unit-cost 21.6 --pool-pct 0 --threshold-grid 100 200 1 --out results/advisor/threshold-sweep
```

## Report effective hash rate and capacity

Include this comparison for every returns study. A request for a capacity curve, Figure 8, Figure 11, H_eff, a hash-rate ceiling or allocation between tasks calls for the capacity plot and its data. A network name alone never implies a specific market price, cost or available capacity.

1. Establish the installed CSP peak, the background excluding that equipment, the peak dispatch to test and the desired **average** hash-rate budget. Use `--effective-budget MH/S` for policy B. When omitted, disclose the reference budget of 20% of each tested peak. The budget constrains B only. For a binding budget, recommend only feasible choices. Compare B against continuous operation at or below the budget and staying idle. An average limit does not relax a physical peak constraint.
2. For a fixed peak use `--capacity H --loads H`. For a list of dispatch sizes use `--capacity MAX --loads H1 H2 ...`. Each load has its own capacity chart, reference table and threshold heatmap in the English HTML. The default PNG and PDF show the selected load. Use the full set of tested loads when reporting the maximum across the experiment. Identify the load that achieved it.
3. For a dense fixed-peak ASERT comparison use `--capacity H --capacity-step STEP` alone in place of `--loads`, `--steps` or `--threshold-grid`. It covers all pairs from the background to below background plus peak. Choose 2–800 levels. It integrates steady-state cycles with 4,002 nodes and independently replays the reference pairs. For other DAAs use their simulated threshold grids. Never present the ASERT solver as validation of a different rule.
4. Read `capacity.csv`, `capacity_choices.csv`, `heatmap.csv` and `summary.json`. Report installed and dispatched peak, maximum total network rate (background plus installed peak), active network total, and each policy’s **H_eff = peak × active-time fraction**. Total average network rate equals background plus H_eff. Keep H_in and H_out as implied restart and exit thresholds. They are independent of the physical peak constraint.
5. Compare CM break-even added and total rates with PM's largest tested strictly profitable H_eff and corresponding total. Explicitly call PM a sampled result. Quote replay net and 95% error for a marginal observation. Flag a replay interval reaching zero, missing profitable pairs, sparse sampling, and a CM crossing beyond installed capacity. Zero running cost gives no finite CM break-even. For non-ASERT networks describe CM as a matched-rate estimate calibrated to simulated continuous output.
6. Show an English A/B/PM table with peak, H_in, H_out, H_eff, duty, total average, net per hour, normalized net, net per effective MH/s per hour, net per cycle, matched CM income, gain and independent replay. A maximizes positive hourly pulse net. B maximizes it within the effective budget. Treat PM as a capacity observation. Avoid recommending an operating point solely for its proximity to break-even. If B is unavailable or coincides with A, say so. Use the unrounded data to report average hash saved, net retained and the change in net per effective MH/s. Distinguish the existing per-peak measures from these effective-rate measures.
7. Link `capacity.png`, `capacity.pdf`, `capacity.csv` and `capacity_choices.csv` alongside the interactive report and recommendations. Check A, B and PM against the full CSV. A dense view retains the selected policies while displaying fewer heatmap levels. Use the full data for all claims about optima.

For the Figure 11 reference experiment, the following inputs are hypothetical. They use a 60 s target, 1,800 s half-life, 100 MH/s background, USD 60 per block, zero pool fee and zero start charge. The cost is USD 21.60 per MH/s per active hour, equivalent to κ = 1.2 at a 100 MH/s peak. Preserve these economics only when requested.

```bash
python -m simulator.advisor --name "ASERT capacity study" --capacity 100 --capacity-step 0.25 --effective-budget 20 --background 100 --current 100 --tau 60 --half-life 1800 --reward-usd 60 --pool-pct 0 --unit-cost 21.6 --out results/advisor/capacity-100
```

For a 200 MH/s peak and a requested CM break-even addition of 166 MH/s, keep the reference economics except for `--capacity 200 --unit-cost 13.533834586466165 --out results/advisor/capacity-200`. The effective budget stays at 20 MH/s. For other ASERT targets solve `cost = reward × (1 − pool_pct/100) × 3600 / [τ × (background + break_even_added)]`. State the calibration and keep it distinct from observed operating costs.

## Verify and deliver

1. Read `market.json`, `summary.json` and `report.html`. Check the selected network, DAA, interval, parameter and units against the request. Lead with the best positive total net return among tested policies. Compare it with idle and continuous operation. A null `short` or `long` means stay idle for that horizon. Give data sources, times, assumptions, available capacity and recommended hash rate.
2. Tabulate the single window, repeated policy and best continuous alternative. Separate total USD for one window from USD per elapsed hour for long-run operation. Include gross and net USD per MH/s per elapsed hour, including idle time. Compare close results and describe the approximate 95% Monte Carlo errors. Check `asert_check` when available. Investigate material discrepancies before interpreting them.
3. For a single window, stop at marginal break-even or the deadline. For pulses, restart below `entry`, stop at or above `exit`, and maintain the previous state in between. Thresholds apply to implied hash rate, D/τ. Separate `first_switch` from steady-state active and idle durations. Flag censored first switches. Decisions follow block updates. The sample trace is illustrative.
4. Show the **H_in / H_out table** at the selected load. Read the distinct positive choices from `recommendations.csv`. Highest hourly net maximizes pulse net per elapsed hour. Balanced, Fewer starts and Long cycles minimize starts while retaining at least 99%, 95% and 90% of that load's best pulse net per hour. Explain that these floors are selectable preferences. Do not invent rows when several floors select the same pair. If continuous operation or idle wins, label pulse results as comparisons and recommend no switching thresholds.
5. For each choice include H_in (entry), H_out (exit), mean active and waiting minutes, full cycle duration, net USD per cycle, net per MH/s per cycle and per elapsed hour, total net per hour, starts per hour and return on running plus startup costs. Distinguish sampled solo loss frequency from proportional payouts after pool fees. Report unavailable estimates as such. Check independent replay values and uncertainty before interpreting small differences.
6. Verify that the report contains the load selector, selectable table, retention slider, H_in and H_out controls, and **threshold heatmap**. Cross-check a selected pair against `heatmap.csv`. Explain the metric selector and how to choose a lower switching frequency. Exclude blank or unresolved cells.
7. Lead with links to `report.html` and `recommendations.csv`. Include `heatmap.png`, `strategy.png` and `schedule.png`. Supporting tables are `window.csv`, `by_load.csv`, `finalists.csv`, `heatmap.csv` and `schedule.csv`. Results are estimates on a finite grid. Avoid claims of guaranteed payouts or a global optimum.
