"""Offline difficulty presets. A preset never supplies market or hardware data."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import math

from .daa import DAA, SUPPORTED_DAA_NAMES, make_daa


# The primary parameter is also stored in the advisor's portable market.json.
# A None option denotes a protocol constant rather than a tunable window.
RULES = {
    # name: (CLI destination, default, description)
    "asert": ("asert_half_life", 1800., "ASERT, half-life {} s"),
    "epoch": ("epoch_window", 2016, "Generic epoch, {} intervals, 0.25-4x"),
    "lwma": ("lwma_window", 70, "LWMA v2, {} blocks"),
    "ema": ("ema_window", 10., "EMA, {} blocks"),
    "digishield": ("digishield_averaging_window", 17, "DigiShield-style, {} blocks"),
    "wtema": ("wtema_half_life", 604800., "WTEMA, time constant {} s"),
    "bitcoin": (None, 2016, "Bitcoin, {} blocks, 2015 intervals, 0.25-4x"),
    "monero": (None, 720, "Monero, {} timestamps, lag 15, cut 60 per tail"),
    "qpow": (None, 2048, "QPoW, divisor {}, bucket 10/12 of target, floor 500 ms"),
    "cryptore": (None, 2048, "Cryptore, divisor {}, 5 s buckets"),
}


def describe(daa, parameter, parent_uncles=False):
    label = RULES[daa][2].format(f"{parameter:g}")
    if daa == "cryptore":
        label += ", parent uncles " + ("present" if parent_uncles else "absent")
    return label


@dataclass(frozen=True)
class Rule:
    daa: str
    tau: float
    parameter: float

    def __post_init__(self):
        if self.daa not in RULES:
            raise ValueError(f"Unknown adjustment rule {self.daa!r}.")
        option, default, _ = RULES[self.daa]
        if not all(math.isfinite(x) and x > 0 for x in (self.tau, self.parameter)):
            raise ValueError("The block interval and DAA parameter must be finite and positive.")
        if option is None and self.parameter != default:
            raise ValueError(f"{self.daa} requires its fixed parameter {default}.")
        if isinstance(default, int) and self.parameter != int(self.parameter):
            raise ValueError("Window length must be a whole number of blocks.")
        if self.daa == "ema" and self.parameter <= 1:
            raise ValueError("EMA window must exceed one block.")
        if self.daa == "wtema" and self.parameter <= self.tau:
            raise ValueError("WTEMA time constant must exceed the target interval.")

    def build(self, **options) -> DAA:
        option, default, _ = RULES[self.daa]
        if option:
            options[option] = type(default)(self.parameter)
        return make_daa(self.daa, **options)


@dataclass(frozen=True)
class Network(Rule):
    title: str
    protocol_url: str


NETWORKS = {
    "quantus": Network("qpow", 12, 2048, "Quantus Network",
        "https://github.com/Quantus-Network/chain/blob/2415b81dff11033dbdaeef1a37e7a572cb58282c/pallets/qpow/src/lib.rs#L228-L284"),
    "pearl": Network("wtema", 194, 604800, "Pearl Network",
        "https://github.com/pearl-research-labs/pearl/blob/18ef9a0f796bba988ff2ce7220854aa8ae09af6f/node/blockchain/difficulty.go#L84-L148"),
    "bitcoin": Network("bitcoin", 600, 2016, "Bitcoin (BTC)",
        "https://github.com/bitcoin/bitcoin/blob/fa1cd87f2223bfa5617cb7c583c826ddf34a3a87/src/pow.cpp#L15-L85"),
    "monero": Network("monero", 120, 720, "Monero (XMR)",
        "https://github.com/monero-project/monero/blob/ac5ef17c0a7e0a857e8ee3a575487d5108469190/src/cryptonote_basic/difficulty.cpp#L206-L239"),
    "kryvon": Network("asert", 60, 1800, "Kryvon (post-activation)",
        "https://github.com/kryvon-labs/kryvon/blob/694296aae4836ff95bf93f7dc667165104faef7f/spec/src/consensus/asert.rs#L72-L100"),
    "xcb": Network("cryptore", 7, 2048, "Core Blockchain (XCB)",
        "https://github.com/core-coin/go-core/blob/a091fe2d31ea1d3926db64da7621f26ed01c92a9/consensus/cryptore/consensus.go#L306-L346"),
    "bch": Network("asert", 600, 172800, "Bitcoin Cash (BCH)",
        "https://documentation.cash/protocol/forks/2020-11-15-asert.html"),
}
ALIASES = {"btc": "bitcoin", "xmr": "monero", "core": "xcb", "core-xcb": "xcb",
           "bitcoin-cash": "bch", "pearl-network": "pearl", "quantus-network": "quantus"}


def network_key(name: str) -> str:
    key = name.strip().lower().replace("_", "-").replace(" ", "-")
    key = ALIASES.get(key, key)
    if key not in NETWORKS:
        raise ValueError(f"Unknown network {name!r}. Choose from {', '.join(NETWORKS)}.")
    return key


def get_network(name: str) -> Network:
    return NETWORKS[network_key(name)]


def list_networks() -> str:
    lines = ["Offline DAA presets (seconds per block, * nominal reference)"]
    for key, n in NETWORKS.items():
        tau = f"{n.tau:g}" + ("*" if key == "xcb" else "")
        lines.append(f"{key:8} {tau:>5} s  {n.title}  {describe(n.daa, n.parameter)}")
    return "\n".join(lines)


def add_rule_arguments(parser: argparse.ArgumentParser):
    group = parser.add_argument_group("Difficulty adjustment")
    group.add_argument("--list-networks", action="version", version=list_networks())
    group.add_argument("--network", type=network_key, choices=tuple(NETWORKS),
                       help="Offline mainnet model. Aliases include btc, xmr and core.")
    group.add_argument("--daa", choices=SUPPORTED_DAA_NAMES, help="Custom rule (default asert)")
    group.add_argument("--tau", type=float, help="Custom target/reference interval in seconds (default 60)")
    for option, default, _ in RULES.values():
        if option is None:
            continue
        flags = ["--" + option.replace("_", "-")]
        if option == "asert_half_life":
            flags.append("--half-life")
        units = "seconds" if option.endswith("half_life") else "blocks"
        group.add_argument(*flags, type=type(default), help=f"{units} (default {default:g})")
    group.add_argument("--xcb-parent-uncles", action="store_true",
                       help="Cryptore only. Assume every parent includes uncles.")


def rule_from_args(args) -> Rule:
    """Keep custom settings separate from pinned network parameters."""
    if args.network:
        if args.daa is not None or args.tau is not None:
            raise ValueError("Use --network alone or specify a custom --daa and --tau.")
        rule = get_network(args.network)
    else:
        name = "lwma" if args.daa == "lwma-v2" else args.daa or "asert"
        option, default, _ = RULES[name]
        value = getattr(args, option) if option else None
        rule = Rule(name, 60. if args.tau is None else args.tau, default if value is None else value)
    for name, (option, _, _) in RULES.items():
        if option and getattr(args, option) is not None and (args.network or rule.daa != name):
            raise ValueError(f"--{option.replace('_', '-')} requires custom --daa {name}.")
    if args.xcb_parent_uncles and rule.daa != "cryptore":
        raise ValueError("--xcb-parent-uncles requires XCB or Cryptore.")
    return rule
