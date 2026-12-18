# DAAsimulator

A block-level simulator for pulse mining with pluggable difficulty adjustment algorithms (DAAs) and mining policies. It includes a discrete ASERT solver and a threshold search tool for comparing numerical predictions with Monte Carlo simulations.

## Getting started

Run the following commands from the repository root in a Python 3.12 environment.

```bash
python -m pip install -r requirements.txt
python -m unittest tests.test_simulator tests.test_advisor -v
python -m simulator.main --daa asert --reps 20 --blocks 5000 --seed 12345 -j 4 --csv
```

The last command writes per-run metrics and a block trace under `simulator/results/simulator_results/`. Use `--trace-all-reps` to record every run or `--trace-limit 0` to disable tracing. The [metric definitions](simulator/README.md) describe the units and fields.

## Estimate dispatch sizes and revenue

The repository includes the [daa-advisor skill](.agents/skills/daa-advisor/SKILL.md) and a command-line advisor. Run a hypothetical example or change the available hash rate and costs.

```bash
python -m simulator.advisor
python -m simulator.advisor --capacity 80 --unit-cost 35 --pool-pct 1.5 --start-cost 5 --minutes 30 --steps 8 --out results/advisor/trial
```

Open `results/advisor/demo/report.html` for the example. The report compares one start with a fixed deadline, repeated threshold policies, continuous mining and staying idle. Prices and network background are held constant. The objective is total expected net income, with per-MH/s rates reported per elapsed hour including time spent waiting. An estimate is conditional on the assumptions, search grid and share-based rewards.

The skill and report use English. In the offline heatmap, choose the added hash rate and click a cell to inspect a restart and exit pair. The axes show implied hash rate at a block update. Cell color shows net USD per elapsed hour, with a separate scale for each load. A star marks the best positive pulse at that load. Dots identify pairs within 1% of it. Always compare with continuous mining and staying idle. Gray cells lack enough completed cycles for an estimate.

`heatmap.png` shows the recommended load, or the maximum tested load if idle wins. `heatmap.csv` contains every valid threshold pair at every load, with blank metrics for excluded pairs. All cells use the same path and block counts. Thresholds in CSV and JSON are in MH/s even when the plot scales the axis labels.

The report also embeds `strategy.png` (net income by capacity) and `schedule.png` (one example path from the current difficulty). For a pulse, `summary.json` separates the estimated time to the first switch from steady-state mean active and idle times. The other tables are `window.csv`, `by_load.csv`, `finalists.csv` and `schedule.csv`. Use a separate `--out` directory for each scenario you want to keep.

The demo assumes 100 MH/s of background hash rate, 100 MH/s of current implied hash rate, 60 seconds per block, an ASERT half-life of 1,800 seconds and USD 100 per block including transaction fees. The additional defaults are 100 MH/s available, USD 36 per MH/s per powered hour, a 2% pool fee, no startup or idle cost and a 60-minute window.

Use `--project bch` for a read-only Bitcoin Cash snapshot, `--project custom` for calibrated ASERT or EMA inputs or `--snapshot path/to/market.json` to replay saved network and price data. Provide capacity, pool percentage and costs for these modes. See `python -m simulator.advisor --help` for input options. The skill explains conversions, [Blockchair](https://blockchair.com/api/docs) network data and [Coinbase](https://docs.cdp.coinbase.com/coinbase-business/track-apis/prices) prices.

## Plug in a DAA or mining policy

Built-in DAA names are `asert`, `epoch`, `lwma` (also `lwma-v2`), `ema` and `digishield`. For another rule, subclass [DAA](simulator/daa.py), implement `name`, `reset(initial_difficulty)` and `next_difficulty(difficulty, block_interval, tau)`, and pass an instance to `PulseMiningSimulator`. The simulator resets it for every repetition.

A run begins active at difficulty `entry_eq_hash * tau`. After each block the policy receives the scenario, current activity, updated equivalent hash rate `D / tau`, completed block count and elapsed seconds. Return `True` to mine the next block. The default policy leaves at or above the exit threshold and returns strictly below the re-entry threshold. This example alternates two active blocks with one idle block.

```python
from simulator import PulseMiningSimulator, PulseScenario, make_daa

def periodic(scenario, active, eq_hash, blocks, elapsed):
    return blocks % 3 != 2

sim = PulseMiningSimulator(PulseScenario(blocks_per_run=300),
                           make_daa("ema", ema_window=30), strategy=periodic)
run = sim.run_one(seed=42, trace_limit=9)
print(run.completed_cycles, run.cycle_net_revenue_multiple)
```

Use a stateless, module-level function for multiprocessing. A cycle is counted at re-entry. An unfinished tail appears in the trace and elapsed time but is excluded from cycle statistics. A policy that never re-enters has no completed-cycle estimates.

## Compare simulation and theory

The [discrete solver](strategysim/README.md) models ASERT with the default threshold policy. The network reward rate is normalized to one, so each block pays `tau` reward units. The cost multiplier scales the provider's continuous-mining gross revenue rate.

```bash
python -m simulator.compare --values 120,150,180 --grid-size 600 --cost-multiplier 1.2 --reps 20 --blocks 5000 -j 4 --csv
python -m simulator.search --engine theory --entry-min 100 --entry-max 130 --entry-step 5 --exit-min 110 --exit-max 160 --exit-step 5 --grid-size 320 --cost-multiplier 1.2 --csv
```

Run any command with `--help` to see its parameters.
