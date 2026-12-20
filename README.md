# DAAsimulator

A block-level simulator for pulse mining with pluggable difficulty adjustment algorithms (DAAs) and mining policies. It includes a discrete ASERT solver and a threshold search tool for comparing numerical predictions with Monte Carlo simulations.

## Getting started

Run the following commands from the repository root in a Python 3.12 environment.

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m simulator.main --daa asert --reps 20 --blocks 5000 --seed 12345 -j 4 --csv
```

The last command writes per-run metrics and a block trace under `simulator/results/simulator_results/`. Use `--trace-all-reps` to record every run or `--trace-limit 0` to disable tracing. The [metric definitions](simulator/README.md) describe the units and fields.

## Select a network or an adjustment rule

Use `--network` to select a published set of DAA parameters in either command. Run `--list-networks` to see the choices. Both commands work offline with manual inputs. The examples below use **synthetic hash rates, rewards and costs**. They do not estimate current mining returns.

```bash
python -m simulator.main --list-networks
python -m simulator.main --network bitcoin --reps 4 --blocks 40320 --seed 12345 -j 2 --csv
python -m simulator.main --network monero --h-net 100 --h-csp 100 --entry-eq-hash 110 --exit-eq-hash 150 --reps 4 --blocks 30000 -j 2
python -m simulator.main --network quantus --reps 4 --blocks 50000 -j 2 --csv
python -m simulator.main --network pearl --reps 4 --blocks 100000 -j 2
python -m simulator.main --network kryvon --reps 4 --blocks 5000 -j 2
python -m simulator.main --network xcb --reps 4 --blocks 50000 -j 2
python -m simulator.advisor --network bitcoin --background 100 --current 100 --reward-usd 100 --capacity 80 --loads 40 80 --pool-pct 2 --unit-cost 3 --minutes 30 --out results/advisor/bitcoin-example
```

Swap the network key in either command. Aliases include `btc`, `xmr` and `core` (XCB). The simulator puts preset CSVs in `simulator/results/<network>/`. The advisor writes `report.html`, `recommendations.csv`, the heatmap and a reusable `market.json` to `results/advisor/network-<network>/` unless `--out` is given. To repeat a saved run, replace `--network` and the market fields with `--snapshot path/to/market.json` and keep the plan, loads and seed.

### Network rules and sources

The links pin the node code and parameter sets used for these [presets](simulator/networks.py). They describe specific protocol versions. Check the active network version before applying results to a real deployment.

| Network key | Model (`--daa`) | Interval τ | Adjustment and parameters | Reference |
|---|---|---:|---|---|
| `quantus` | `qpow` | 12 s | Quantus QPoW per block, minimum elapsed 500 ms, 10 s buckets, divisor 2,048, minimum work 131,072 | [QPoW](https://github.com/Quantus-Network/chain/blob/2415b81dff11033dbdaeef1a37e7a572cb58282c/pallets/qpow/src/lib.rs#L228-L284), [runtime](https://github.com/Quantus-Network/chain/blob/2415b81dff11033dbdaeef1a37e7a572cb58282c/runtime/src/lib.rs#L95) |
| `pearl` | `wtema` | 194 s | Pearl WTEMA per block. Multiply the old target by `1 + (dt − 194) / 604800`. Time constant 168 h, no generic EMA interval cap | [WTEMA](https://github.com/pearl-research-labs/pearl/blob/18ef9a0f796bba988ff2ce7220854aa8ae09af6f/node/blockchain/difficulty.go#L84-L148), [parameters](https://github.com/pearl-research-labs/pearl/blob/18ef9a0f796bba988ff2ce7220854aa8ae09af6f/node/chaincfg/params.go#L368-L376) |
| `bitcoin` | `bitcoin` | 600 s | Bitcoin mainnet retarget every 2,016 blocks. Compare 2,015 elapsed intervals with 1,209,600 s and clamp the timespan ratio to [0.25, 4] | [Bitcoin Core](https://github.com/bitcoin/bitcoin/blob/fa1cd87f2223bfa5617cb7c583c826ddf34a3a87/src/pow.cpp#L15-L85), [mainnet](https://github.com/bitcoin/bitcoin/blob/fa1cd87f2223bfa5617cb7c583c826ddf34a3a87/src/kernel/chainparams.cpp#L126-L131) |
| `monero` | `monero` | 120 s | Monero v2 timing. From 735 timestamps discard the latest 15, trim 60 from each end of the remaining 720, use cumulative work over 599 intervals and round up | [rule](https://github.com/monero-project/monero/blob/ac5ef17c0a7e0a857e8ee3a575487d5108469190/src/cryptonote_basic/difficulty.cpp#L206-L239), [constants](https://github.com/monero-project/monero/blob/ac5ef17c0a7e0a857e8ee3a575487d5108469190/src/cryptonote_config.h#L77-L82), [history](https://github.com/monero-project/monero/blob/ac5ef17c0a7e0a857e8ee3a575487d5108469190/src/cryptonote_core/blockchain.cpp#L903-L948) |
| `kryvon` | `asert` | 60 s | Kryvon ASERT from height 10,626, half-life 1,800 s. Simulate the post-activation regime from a local anchor | [ASERT](https://github.com/kryvon-labs/kryvon/blob/694296aae4836ff95bf93f7dc667165104faef7f/spec/src/consensus/asert.rs#L72-L100), [spacing](https://github.com/kryvon-labs/kryvon/blob/694296aae4836ff95bf93f7dc667165104faef7f/spec/src/consensus/constants.rs#L22-L23), [activation](https://github.com/kryvon-labs/kryvon/blob/694296aae4836ff95bf93f7dc667165104faef7f/resource/specs/mainnet.toml#L29-L33) |
| `xcb` | `cryptore` | 7 s nominal | Core Blockchain Cryptore uses 5 s buckets, divisor 2,048, minimum 8,192. Default parent has no uncles. `--xcb-parent-uncles` models a parent with uncles at every step | [executable rule](https://github.com/core-coin/go-core/blob/a091fe2d31ea1d3926db64da7621f26ed01c92a9/consensus/cryptore/consensus.go#L300-L346), [parameters](https://github.com/core-coin/go-core/blob/a091fe2d31ea1d3926db64da7621f26ed01c92a9/params/protocol_params.go#L102-L105), [nominal timing](https://tellmemoreaboutcore.com/archive/2026-05-06-four-years-no-reset-button/) |
| `bch` | `asert` | 600 s | Bitcoin Cash ASERT with a 172,800 s half-life. `--network bch` uses manual inputs. `--project bch` requests the live advisor feed | [BCH specification](https://documentation.cash/protocol/forks/2020-11-15-asert.html) |

### What the simulator reproduces

- **Work and timing.** With rates in MH/s, `D` is expected work in MH per block. `D / τ` is the implied MH/s used for H_in and H_out. Each step samples an exponential block interval and updates work after the block. The simulator assumes increasing continuous timestamps, a mature network and a fixed background. It does not validate headers, query historical difficulty, reproduce genesis or replay forks. Kryvon and XCB use the candidate timestamp on chain. The simulation applies the observed interval to the following block.
- **Arithmetic.** Bitcoin and Pearl use reciprocal targets in floating point. Compact target rounding and absolute proof-of-work limits are omitted to support scaled scenarios. ASERT uses a floating-point recurrence with a local anchor and per-step factor bounds [10⁻⁶, 10⁶]. Monero uses a steady history at the initial work and target spacing. QPoW, Cryptore and Monero model one raw work unit as one hash. Use calibrated work for real inputs.
- **History.** Bitcoin starts at the beginning of a period. The long-run advisor can sample whole periods because the switching state cannot change between retargets. The first interval earns revenue and consumes time even though it is excluded from the measured span. Monero carries the rolling history across phase switches. All state resets between repetitions.
- **Thresholds.** For presets, initial entry and exit default to the implied rates at the background and the background plus half the added capacity. For QPoW and Cryptore, the raw adjustment adds `floor(D_raw / 2048) × max(a − floor(dt / b), −99)`. Here `b` is the bucket duration and `a` is 1, or 2 for an XCB parent with uncles. Under exponential arrivals the approximate ratio of implied to physical rate is `b / (τ × ln(1 + 1/a))`, ignoring clipping and floors. The simulator uses this ratio only to place default thresholds and the advisor search grid. At 100 MH/s background, Quantus starts near 120.22 implied MH/s. Explicit thresholds are always in implied MH/s.
- **Interpretation.** Inspect `cycle_completion_rate` before using cycle means. Increase `--blocks` or inspect the thresholds if no cycle finishes. The simulator normalizes revenue at the target interval. The advisor prices actual simulated time and reports uncertainty. Neither a preset nor a ticker supplies the network hash rate, block reward or operating costs.

### Custom settings and original algorithms

For experiments use `--daa` with `--tau` and the relevant settings. Omit `--network` when changing a rule. With no flags the simulator still uses ASERT at 60 s and 1,800 s half-life. Custom `--daa` alone keeps the 60 s reference interval. The original general models have the following defaults.

| Model | Main options and defaults | Scope |
|---|---|---|
| `asert` | `--asert-half-life 1800` (alias `--half-life`), seconds | Recursive ASERT. Choose a preset for chain timing |
| `epoch` | `--epoch-window 2016`, ratio [0.25, 4] | Counts **all** 2,016 intervals. Bitcoin uses a separate rule |
| `lwma` / `lwma-v2` | `--lwma-window 70`, harmonic work, adjustment 0.998, ±7τ solve-time bounds, τ/20 minimum weighted time | Generic linear weighting |
| `ema` | `--ema-window 10` blocks, observed time clipped to [0, 10τ] | Generic reciprocal EMA |
| `digishield` | `--digishield-averaging-window 17`, damping 4, timespan limits −16% and +32% | Smoothed average targets with simulated intervals |

```bash
python -m simulator.main --daa wtema --tau 194 --wtema-half-life 604800 --reps 2 --blocks 50000 -j 1
python -m simulator.advisor --project custom --name Example --daa ema --tau 60 --ema-window 40 --background 100 --current 110 --reward-usd 100 --capacity 80 --pool-pct 2 --unit-cost 36 --steps 2
```

The Python API exposes the same settings.

```python
from simulator import PulseMiningSimulator, PulseScenario, get_network

network = get_network("xmr")
scenario = PulseScenario(tau=network.tau, repetitions=4, blocks_per_run=30000)
sim = PulseMiningSimulator(scenario, network.build())
summary, rows = sim.run_many(num_processes=1)
```

## Compare effective capacity and policy choices

Invoke the repository skill as `$pulse-mining-adviser`. It first resolves a network, custom DAA or saved snapshot, then collects missing economic inputs. It uses English throughout. Every returns report includes the following capacity analysis.

- **Physical capacity.** `--capacity` is the installed CSP maximum in MH/s. The maximum network total is the background plus installed capacity. When testing a smaller peak, the active total is the background plus that dispatch.
- **Effective rate.** Each dot is one qualified H_in / H_out pair. Its average added rate is `H_eff = peak × active time / (active time + recovery time)`. Add the background for the average network total. The chart plots hourly net divided by the nominal gross hourly network reward. The slopes from the origin measure normalized net per effective MH/s. Vertical segments show the difference from continuous mining at the same average rate.
- **Policy A** maximizes positive hourly net among the tested pulses at each peak. **Policy B** maximizes it subject to `--effective-budget` in average MH/s. The default reference budget is 20% of each tested peak. The budget affects B only. A can also satisfy the budget, and a profitable B may be unavailable. The overall comparison still allows continuous operation and staying idle.
- **CM** marks the positive continuous break-even addition. At a fixed network reward rate after pool fees, `CM(h) = h × (revenue_per_hour / (background + h) − unit_cost)`. ASERT uses its steady-state expectation. Other DAAs use the simulated continuous block rate at the selected peak, an estimate when that rate changes with load. The report flags a crossing beyond the selected peak. Zero operating cost gives no finite break-even.
- **PM** marks the largest effective rate with strictly positive net on the tested grid. This point describes sampled capacity. Its return can be too close to zero to confirm in the independent replay. Use A and B for the profit and resource trade-off. Check uncertainty and the continuous alternative before choosing a policy.

### Reproduce the Figure 11 comparison

Both ASERT scenarios use a 100 MH/s background, a 20 MH/s effective budget, a 60 s target, a 1,800 s half-life and a synthetic USD 60 gross block reward. The 100 MH/s peak uses κ = 1.2. The 200 MH/s example recalibrates cost to a continuous break-even **addition** of 166 MH/s (266 MH/s total), giving κ ≈ 1.12782. These are separate cost scenarios.

```bash
python -m simulator.advisor --name "ASERT capacity study" --capacity 100 --capacity-step 0.25 --effective-budget 20 --background 100 --current 100 --tau 60 --half-life 1800 --reward-usd 60 --pool-pct 0 --unit-cost 21.6 --out results/advisor/capacity-100
python -m simulator.advisor --name "ASERT capacity study" --capacity 200 --capacity-step 0.25 --effective-budget 20 --background 100 --current 100 --tau 60 --half-life 1800 --reward-usd 60 --pool-pct 0 --unit-cost 13.533834586466165 --out results/advisor/capacity-200
```

| Peak MH/s | Policy | H_in | H_out | Effective MH/s | Total average MH/s | Normalized net | Net USD/h |
|---:|---|---:|---:|---:|---:|---:|---:|
| 100 | A | 128.25 | 128.50 | 29.02 | 129.02 | 0.060120 | 216.43 |
| 100 | B | 117.00 | 117.50 | 19.95 | 119.95 | 0.055775 | 200.79 |
| 200 | A | 164.50 | 164.75 | 62.51 | 162.51 | 0.160148 | 576.53 |
| 200 | B | 115.50 | 116.75 | 19.99 | 119.99 | 0.101551 | 365.58 |

The fixed-peak ASERT option `--capacity-step` integrates 4,002 quadrature nodes for 2–800 threshold levels. The range starts at the background and excludes the full active total. At 0.25 MH/s spacing the examples evaluate 79,800 and 319,600 pairs. Allow several minutes and enough memory and disk space for the dense sweep. For a quick comparison use `--loads 100 --threshold-grid 100 199 1` in place of `--capacity-step 0.25` for the first example. For other DAAs, omit both grid flags to simulate the configured rule.

Open `report.html` to switch peak loads and select A, B or PM in the threshold heatmap. `capacity.png` and `capacity.pdf` show the default load. `capacity.csv` summarizes every load and `capacity_choices.csv` includes the selected pairs and replay uncertainty. `heatmap.csv` includes every threshold pair, effective and total average rates, normalized and dollar returns, matched CM income and the gap. For more than 101 levels the interactive heatmap and slider use a smaller subset including all reference policies. The capacity scatter and the ranking use all qualifying pairs.

## Estimate dispatch sizes and revenue

The repository includes the [Pulse Mining Adviser skill](.agents/skills/pulse-mining-adviser/SKILL.md) and a command-line advisor. Run a hypothetical example or change the available hash rate and costs.

```bash
python -m simulator.advisor
python -m simulator.advisor --capacity 80 --unit-cost 35 --pool-pct 1.5 --start-cost 5 --minutes 30 --steps 8 --out results/advisor/trial
python -m simulator.advisor --capacity 300 --steps 3 --reward-usd 60 --unit-cost 21.6 --pool-pct 0 --threshold-grid 100 200 1 --out results/advisor/threshold-demo
```

Open `results/advisor/demo/report.html` for the example. The report compares one start with a fixed deadline, repeated threshold policies, continuous mining and staying idle. Prices and network background are held constant. The objective is total expected net income, with per-MH/s rates reported per elapsed hour including time spent waiting. An estimate is conditional on the assumptions, search grid and share-based rewards.

The skill generates an English, self-contained `report.html` and a `recommendations.csv` for every run. Choose an added hash rate, then select a policy, adjust the hourly net retention slider or click a heatmap cell. Start below H_in and exit at or above H_out, measured as the implied network hash rate D/τ after a block update. Keep the previous state between thresholds.

At each load the table lists the highest positive hourly pulse net and the fewest starts retaining at least 99%, 95% or 90% of that net. Identical pairs appear once. The CSV covers all loads. The download button exports the selected load. Compare each choice with continuous mining and staying idle. If no pulse is profitable, the report omits the choices for that load.

One cycle runs from start to next start. Net income deducts pool, running and startup charges. Per-unit returns divide by peak MH/s unless labeled effective. Hourly rates include the wait for recovery. Return on cost divides net income by running plus startup costs. An independent simulation estimates per-cycle loss frequencies for solo mining without pool fees and proportional payouts after the pool fee.

The heatmap can show net income per hour or cycle, per-unit rates, return on cost, effective hash rate and the gain over matched CM. A star marks the best positive hourly pulse net and dots identify pairs within 1% of it. `heatmap.png` shows the recommended load, or the maximum tested load if idle wins. `heatmap.csv` contains all tested pairs with blank metrics for excluded cells. Thresholds in CSV and JSON are in MH/s even when plot labels use a larger unit.

The default search simulates a threshold grid for the selected DAA. The last command above uses a separate hypothetical USD 60/block scenario with 100, 200 and 300 MH/s added. Use `--loads` in place of `--steps` to compare specific sizes, as in the ten-load example in the skill. For ASERT, `--threshold-grid LOW HIGH STEP` selects 2 to 101 levels in MH/s and computes stationary returns by numerical integration. It carries the difficulty at each crossing into the next phase, refines the shortlisted pairs and excludes unresolved pairs and exits at or above the active network rate. Omit the flag for the simulated grid.

The report also embeds `strategy.png` (net income by capacity) and `schedule.png` (one example path from the current difficulty). For a pulse, `summary.json` separates the estimated time to the first switch from steady-state mean active and idle times. The other tables are `window.csv`, `by_load.csv`, `finalists.csv` and `schedule.csv`. Use a separate `--out` directory for each scenario you want to keep.

The demo assumes 100 MH/s of background hash rate, 100 MH/s of current implied hash rate, 60 seconds per block, an ASERT half-life of 1,800 seconds and USD 100 per block including transaction fees. The additional defaults are 100 MH/s available, USD 36 per MH/s per powered hour, a 2% pool fee, no startup or idle cost and a 60-minute window.

Use `--project bch` for a read-only Bitcoin Cash snapshot, `--network` for a preset with manual market inputs, `--project custom` for calibrated rule parameters or `--snapshot path/to/market.json` to replay saved network and price data. Provide capacity, pool percentage and costs for these modes. See `python -m simulator.advisor --help` for input options. The skill explains conversions, [Blockchair](https://blockchair.com/api/docs) network data and [Coinbase](https://docs.cdp.coinbase.com/coinbase-business/track-apis/prices) prices.

## Plug in a DAA or mining policy

See the [network table](#network-rules-and-sources) and [custom settings](#custom-settings-and-original-algorithms) for the built-in choices. For another rule, subclass [DAA](simulator/daa.py), implement `name`, `reset(initial_difficulty)` and `next_difficulty(difficulty, block_interval, tau)`, and pass an instance to `PulseMiningSimulator`. The simulator resets it for every repetition.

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

## License

DAAsimulator is distributed under the [MIT License](LICENSE).
