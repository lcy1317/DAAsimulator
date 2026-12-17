# DAAsimulator

A block-level simulator for pulse mining with pluggable difficulty adjustment algorithms (DAAs) and mining policies. It includes a discrete ASERT solver and a threshold search tool for comparing numerical predictions with Monte Carlo simulations.

## Getting started

Run the following commands from the repository root in a Python 3.12 environment.

```bash
python -m pip install -r requirements.txt
python -m unittest tests.test_simulator -v
python -m simulator.main --daa asert --reps 20 --blocks 5000 --seed 12345 -j 4 --csv
```

The last command writes per-run metrics and a block trace under `simulator/results/simulator_results/`. Use `--trace-all-reps` to record every run or `--trace-limit 0` to disable tracing. The [metric definitions](simulator/README.md) describe the units and fields.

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
