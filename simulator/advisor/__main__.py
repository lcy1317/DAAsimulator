"""Run from the repository root with python -m simulator.advisor."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from ..networks import RULES, add_rule_arguments, rule_from_args
from .market import Market, bch_market, spot
from .model import Plan, recommend
from .report import write_report


def parser():
    p = argparse.ArgumentParser(description="Compare dispatch sizes and mining thresholds in USD.",
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", choices=("demo", "bch", "custom"), default="demo")
    p.add_argument("--snapshot", type=Path, help="Use a previously saved market.json instead of a feed")
    p.add_argument("--name", help="Project label for custom inputs")
    add_rule_arguments(p)
    p.add_argument("--background", type=float, help="Background excluding your equipment, MH/s")
    current = p.add_mutually_exclusive_group()
    current.add_argument("--current", type=float, help="Current DAA-equivalent MH/s")
    current.add_argument("--work-hashes", type=float, help="Expected hash attempts for one block")
    current.add_argument("--difficulty", type=float, help="Raw chain difficulty, supply --hashes-per-diff")
    p.add_argument("--hashes-per-diff", type=float)
    p.add_argument("--reward-usd", type=float, help="Total USD/block, including fees before pool charges")
    p.add_argument("--subsidy", type=float, help="Miner subsidy in coins per block")
    p.add_argument("--tx-fee-coins", type=float, help="Mean fees credited to miners, coins/block")
    price = p.add_mutually_exclusive_group()
    price.add_argument("--ticker", help="Look up a Coinbase USD spot quote")
    price.add_argument("--usd-per-coin", type=float, help="Manual USD quote")
    p.add_argument("--capacity", type=float, help="Maximum additional MH/s")
    p.add_argument("--pool-pct", type=float, help="Pool fee in percent, e.g. 2")
    p.add_argument("--unit-cost", type=float, help="Total running USD per MH/s per hour")
    p.add_argument("--watts-per-mh", type=float, help="Active watts per MH/s")
    p.add_argument("--electricity-kwh", type=float, help="Electricity USD/kWh")
    p.add_argument("--rent", type=float, help="Active rental USD per MH/s per hour")
    p.add_argument("--start-cost", type=float, default=0., help="Fixed USD per activation")
    p.add_argument("--minutes", type=float, default=60.)
    sizes = p.add_mutually_exclusive_group()
    sizes.add_argument("--steps", type=int, default=10, help="Number of evenly spaced capacity options")
    sizes.add_argument("--loads", type=float, nargs="+", metavar="MH/S",
                       help="Test only these added hash rates, up to --capacity")
    sizes.add_argument("--capacity-step", type=float, metavar="MH/S",
                       help="Fixed-peak ASERT sweep from background to active total, exclusive. Up to 800 levels.")
    p.add_argument("--effective-budget", type=float, metavar="MH/S",
                   help="Average hash-rate budget for policy B (default 20%% of each tested peak)")
    p.add_argument("--threshold-grid", type=float, nargs=3, metavar=("LOW", "HIGH", "STEP"),
                   help="ASERT only. Search an explicit range of implied MH/s using stationary cycles.")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", type=Path, help="Output folder, default results/advisor/<project>")
    return p


def present(*values):
    return any(x is not None for x in values)


def pick(value, default):
    return default if value is None else value


def plan_from_args(a):
    demo = a.project == "demo" and not a.snapshot and not a.network
    if not demo and (a.capacity is None or a.pool_pct is None):
        raise ValueError("Specify --capacity and --pool-pct for non-demo runs.")
    components = present(a.watts_per_mh, a.electricity_kwh, a.rent)
    if a.unit_cost is not None and components:
        raise ValueError("Use --unit-cost or itemized energy/rent inputs, not both.")
    if (a.watts_per_mh is None) != (a.electricity_kwh is None):
        raise ValueError("Specify --watts-per-mh and --electricity-kwh together.")
    if not components and a.unit_cost is None and not demo:
        raise ValueError("Specify running cost explicitly. Use --unit-cost 0 only if intended.")
    costs = {}
    if components:
        if any(v is not None and (not math.isfinite(v) or v < 0)
               for v in (a.watts_per_mh, a.electricity_kwh, a.rent)):
            raise ValueError("Energy and rental inputs must be finite and nonnegative.")
        energy = (a.watts_per_mh or 0) * (a.electricity_kwh or 0) / 1000
        cost = energy + (a.rent or 0)
        costs = dict(watts_per_mh=a.watts_per_mh, electricity_kwh=a.electricity_kwh,
                     energy_per_mh_h=energy, rent_per_mh_h=a.rent or 0)
    else:
        cost = pick(a.unit_cost, 36.)
    return Plan(pick(a.capacity, max(a.loads) if a.loads else 100.), cost, pick(a.pool_pct, 2.),
                a.start_cost, a.minutes, len(a.loads) if a.loads else (1 if a.capacity_step is not None else a.steps), a.seed), costs


def market_from_args(a):
    coin_inputs = present(a.subsidy, a.tx_fee_coins, a.usd_per_coin, a.ticker)
    if a.snapshot or a.project == "bch":
        settings = [getattr(a, option) for option, _, _ in RULES.values() if option]
        if (present(a.name, a.network, a.daa, a.tau, a.background, a.current, a.work_hashes,
                    a.difficulty, a.hashes_per_diff, a.reward_usd, *settings)
                or a.xcb_parent_uncles or coin_inputs):
            raise ValueError("Do not mix a saved or live market with manual network or reward fields.")
        if a.snapshot:
            if a.project != "demo":
                raise ValueError("Specify --snapshot without --project.")
            return Market(**json.loads(a.snapshot.read_text(encoding="utf-8-sig")))
        return bch_market()

    rule = rule_from_args(a)
    demo = a.project == "demo" and not a.network
    if not demo and a.background is None:
        raise ValueError("Supply --background in MH/s excluding the proposed capacity.")
    if a.project == "custom" and not a.network and (not a.name or not a.daa or a.tau is None):
        raise ValueError("Custom networks need --name, --daa, --tau and --background.")
    if not a.network and (not demo or rule.daa == "ema"):
        option = RULES[rule.daa][0]
        if option and getattr(a, option) is None:
            raise ValueError(f"Supply --{option.replace('_', '-')} for {rule.daa}.")
    tau, bg = rule.tau, pick(a.background, 100.)
    source = {"mode": "demo" if demo else "manual"}
    if a.network:
        source.update(network=a.network, protocol_url=rule.protocol_url)
    if rule.daa == "cryptore":
        source.update(xcb_parent_uncles=a.xcb_parent_uncles)
    if a.difficulty is not None:
        if not a.hashes_per_diff or a.hashes_per_diff <= 0:
            raise ValueError("Specify the project's --hashes-per-diff conversion.")
        source.update(difficulty=a.difficulty, hashes_per_diff=a.hashes_per_diff)
        source["work_hashes"] = a.difficulty * a.hashes_per_diff
    elif a.hashes_per_diff is not None:
        raise ValueError("--hashes-per-diff requires --difficulty.")
    elif a.work_hashes is not None:
        source["work_hashes"] = a.work_hashes
    if "work_hashes" in source:
        current = source["work_hashes"] / (tau * 1e6)
    elif a.current is not None or demo:
        current = pick(a.current, bg)
    else:
        raise ValueError("Specify --current, --work-hashes or a calibrated difficulty.")
    if coin_inputs:
        if a.reward_usd is not None or a.subsidy is None or a.tx_fee_coins is None:
            raise ValueError("Supply subsidy, tx fees and a quote together, or one all-in --reward-usd.")
        if a.ticker:
            price, quote = spot(a.ticker)
            source.update(quote)
        else:
            price = a.usd_per_coin
        if price is None or price <= 0 or a.subsidy < 0 or a.tx_fee_coins < 0:
            raise ValueError("Supply nonnegative coin amounts and a positive USD price.")
        source.update(usd_per_coin=price, subsidy_coins=a.subsidy, tx_fee_coins=a.tx_fee_coins)
        reward = (a.subsidy + a.tx_fee_coins) * price
    elif demo or a.reward_usd is not None:
        reward = pick(a.reward_usd, 100.)
    else:
        raise ValueError("A custom chain needs reward inputs.")
    name = a.name or (rule.title if a.network else f"{rule.daa.upper()} demo")
    return Market(name, bg, current, tau, reward, rule.daa, rule.parameter, source)


def main():
    cli = parser()
    a = cli.parse_args()
    try:
        plan, costs = plan_from_args(a)
        m = market_from_args(a)
        result = recommend(m, plan, a.threshold_grid, loads=a.loads,
                           effective_budget=a.effective_budget, capacity_step=a.capacity_step)
        result["cost_inputs"] = costs
        result["mode"] = "snapshot" if a.snapshot else "network" if a.network else a.project
        folder = f"network-{a.network}" if a.network else result["mode"]
        out = a.out or Path("results") / "advisor" / folder
        write_report(out, result)
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError) as error:
        cli.error(f"Could not complete analysis. {error}")
    for key, field in (("short", "net"), ("long", "net_h")):
        row = result[key]
        unit = "USD/h" if key == "long" else "USD"
        if not row:
            print(key, "idle, 0", unit)
            continue
        print(key, f"{row['mh']:.7g} MH/s, {field}={row[field]:.8g} {unit}",
              f"entry={row['entry']:.8g}, exit={row['exit']:.8g}" if row.get("entry") else "")
    peak = (result["long"] or result["by_load"][-1])["mh"]
    selected = next(c for c in result["capacity"] if c["mh"] == peak)
    cm, pm = selected["cm_break_even_mh"], selected["pm_max_effective_mh"]
    print(f"Peak {peak:g} MH/s, installed {plan.capacity:g} MH/s, "
          f"network maximum {selected['network_limit_mh']:g} MH/s")
    print("CM break-even", "no finite limit" if cm is None else
          f"{cm:.6g} MH/s added" if cm else "no positive range")
    print("Highest profitable pulse tested", f"{pm:.6g} effective MH/s" if pm else "none")
    for row in result["capacity_choices"]:
        if row["mh"] == peak and row["role"] in ("A", "B"):
            print(f"{row['role']}  H_in={row['entry']:.8g}  H_out={row['exit']:.8g}  "
                  f"H_eff={row['effective_mh']:.7g} MH/s  net={row['net_h']:.7g} USD/h")
    print(out.resolve() / "report.html")


if __name__ == "__main__":
    main()
