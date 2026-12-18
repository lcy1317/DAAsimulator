---
name: daa-advisor
description: "Analyze proof-of-work mining economics with DAAsimulator. Use for ASERT or EMA difficulty changes, BCH network data, token prices, mining fees, hash rate sizing, pulse mining, recovery thresholds, net revenue per MH/s, and parameter heatmaps."
---

# DAA Mining Advisor

**Return the analysis in English, even when the request is in another language.** Use English for recommendations, tables, charts, legends, captions, and file descriptions. Preserve project names, tickers, units and original URLs.

Run from the DAAsimulator root containing `simulator/advisor/` and `requirements.txt`. On Windows, use `.\.venv\Scripts\python.exe` in place of `python` if the project environment exists. Otherwise use Python 3.12 with the packages in `requirements.txt`. Read public data, simulate and produce local reports. No mining account or rig access is needed.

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

For other projects verify the adjustment rule before using the custom ASERT or EMA mode. Identify unsupported rules and the adapter needed.

```bash
python -m simulator.advisor --project custom --name Example --daa asert --tau 60 --half-life 1800 --background 100 --current 110 --reward-usd 100 --capacity 80 --pool-pct 2 --unit-cost 36 --minutes 30 --steps 8 --out results/advisor/example
```

- For EMA, replace ASERT and its half-life with `--daa ema --ema-window 40`.
- `--current` is expected work in MH divided by target seconds. Alternatives are `--work-hashes` or `--difficulty` with the chain's `--hashes-per-diff` conversion. Raw difficulty is dimensionless.
- `--reward-usd` includes transaction fees. For coin-denominated inputs use `--subsidy` and `--tx-fee-coins` with either `--ticker BCH` or `--usd-per-coin`. Count each fee once.
- The model holds prices, rewards and background constant. Idle cost is zero. If prices, availability or activation costs are uncertain, compare scenarios and explain which assumptions change the decision.

## Interpret and report

1. Read `summary.json` and `report.html`. Lead with the best positive total net return among tested policies. Compare it with idle and continuous operation. A null `short` or `long` means stay idle for that horizon. Give data sources, times, assumptions, available capacity and recommended hash rate.
2. Tabulate the single window, repeated policy and best continuous alternative. Separate total USD for one window from USD per elapsed hour for long-run operation. Include gross and net USD per MH/s per elapsed hour, including idle time. Compare close results and describe the approximate 95% Monte Carlo errors. Check `asert_check` when available. Investigate material discrepancies before interpreting them.
3. For a single window, stop at marginal break-even or the deadline. For pulses, restart below `entry`, stop at or above `exit`, and maintain the previous state in between. Thresholds apply to implied hash rate, D/τ. Separate `first_switch` from steady-state active and idle durations. Flag censored first switches. Decisions follow block updates. The sample trace is illustrative.
4. Always include the **threshold heatmap**. Explain the axes, the selected capacity, and net USD per elapsed hour. Inspect `heatmap.csv` at that capacity. Compare the highest positive pulse return with a nearby pair within 1% when available, including starts per hour. Exclude blank cells with too few cycles. If continuous operation or idle wins, explain that the heatmap only compares pulses and no switching threshold is recommended.
5. Link the interactive `report.html`, `heatmap.png`, `strategy.png` and `schedule.png`. Supporting tables are `window.csv`, `by_load.csv`, `finalists.csv`, `heatmap.csv` and `schedule.csv`. Results are estimates for a finite grid. Avoid claims of guaranteed payouts or a global optimum.
