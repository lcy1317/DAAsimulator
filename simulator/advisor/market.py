"""Read-only data adapters. Only network and price data go over HTTPS."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
import re
from urllib.request import Request, urlopen

from ..networks import Rule, get_network

STATS = "https://api.blockchair.com/bitcoin-cash/stats"
BLOCKS = "https://api.blockchair.com/bitcoin-cash/blocks?limit=24"
PRICE = "https://api.coinbase.com/v2/prices/{}-USD/spot"


@dataclass(frozen=True)
class Market:
    name: str
    background: float       # MH/s excluding the proposed addition
    current: float          # implied MH/s = expected work in MH / target seconds
    tau: float
    reward: float           # USD/block including transaction fees, before pool fee
    daa: str
    parameter: float        # primary DAA setting, see networks.RULES
    source: dict = field(default_factory=dict)

    def __post_init__(self):
        Rule(self.daa, self.tau, self.parameter)
        if not all(math.isfinite(x) and x > 0 for x in
                   (self.background, self.current, self.tau, self.reward, self.parameter)):
            raise ValueError("Network inputs and block value must be finite and positive.")
        if not self.name.strip() or not isinstance(self.source, dict):
            raise ValueError("Supply a project name and source metadata.")
        if "network" in self.source:
            preset = get_network(self.source["network"])
            if (self.daa, self.tau, self.parameter) != (preset.daa, preset.tau, preset.parameter):
                raise ValueError("Snapshot DAA settings differ from the selected network.")
        if "xcb_parent_uncles" in self.source:
            if self.daa != "cryptore" or not isinstance(self.source["xcb_parent_uncles"], bool):
                raise ValueError("Invalid Cryptore parent uncle setting.")


def read_json(url):
    req = Request(url, headers={"User-Agent": "DAAsimulator/1.0", "Accept": "application/json"})
    with urlopen(req, timeout=12) as response:
        if response.geturl().split(":")[0] != "https":
            raise ValueError("Refusing an insecure redirect")
        return json.loads(response.read(2_000_000))


def now():
    return datetime.now(timezone.utc)


def spot(ticker, fetch=read_json):
    ticker = ticker.upper()
    if not re.fullmatch("[A-Z0-9]{2,12}", ticker):
        raise ValueError("Invalid asset ticker.")
    url = PRICE.format(ticker)
    quote = fetch(url)["data"]
    price = float(quote["amount"])
    if quote["base"] != ticker or quote["currency"] != "USD" or not math.isfinite(price) or price <= 0:
        raise ValueError("Quote pair or price is invalid.")
    return price, {"ticker": ticker, "usd_per_coin": price, "price_url": url,
                   "quote_fetched_utc": now().isoformat()}


def work_from_bits(bits: int) -> float:
    """Expected hashes at the unsigned target encoded by a Bitcoin-style nBits."""
    size, mantissa = bits >> 24, bits & 0x007fffff
    if bits & 0x00800000 or not 1 <= size <= 33:
        raise ValueError("Invalid compact target.")
    target = (mantissa << (8 * (size - 3)) if size >= 3
              else mantissa >> (8 * (3 - size)))
    if not 0 < target < 2**256:
        raise ValueError("Invalid target.")
    return 2**256 / (target + 1)


def bch_market(fetch=read_json, clock=now):
    """Use the last observed block's target as a proxy, not a next-block template."""
    stats = fetch(STATS)["data"]
    rows = sorted(fetch(BLOCKS)["data"], key=lambda r: int(r["id"]), reverse=True)
    if len(rows) != 24 or any(int(r["id"]) != int(rows[0]["id"]) - i for i, r in enumerate(rows)):
        raise ValueError("Expected 24 consecutive BCH blocks.")
    last = rows[0]
    height = int(last["id"])
    if abs(height - int(stats["best_block_height"])) > 1:
        raise ValueError("Block and hashrate feeds disagree on the tip. Retry later.")
    timestamp = datetime.fromisoformat(last["time"]).replace(tzinfo=timezone.utc)
    observed = clock()
    if not -900 <= (observed - timestamp).total_seconds() <= 10800:
        raise ValueError("Block feed is stale or dated in the future. Check UTC time and feeds.")
    fees = [int(row["fee_total"]) for row in rows]
    if min(fees) < 0 or any(int(r["generation"]) + fee != int(r["reward"])
                            for r, fee in zip(rows, fees)):
        raise ValueError("Block rewards do not reconcile with subsidy and fees.")
    difficulty = float(last["difficulty"])
    work = work_from_bits(int(last["bits"]))
    if not math.isclose(difficulty, work / work_from_bits(0x1D00FFFF), rel_tol=1e-4):
        raise ValueError("Difficulty does not match the compact target.")
    price, quote = spot("BCH", fetch)
    subsidy = int(last["generation"]) / 1e8
    fee = sum(fees) / len(fees) / 1e8
    return Market("Bitcoin Cash (BCH)", float(stats["hashrate_24h"]) / 1e6,
                  work / 1e6 / 600, 600, (subsidy + fee) * price, "asert", 172800,
                  {**quote, "stats_url": STATS, "blocks_url": BLOCKS,
                   "protocol_url": "https://documentation.cash/protocol/forks/2020-11-15-asert.html",
                   "observed_utc": observed.isoformat(), "block_time_utc": timestamp.isoformat(),
                   "height": height, "difficulty": difficulty, "bits": int(last["bits"]),
                   "work_hashes": work, "fee_blocks": len(fees), "subsidy_coins": subsidy,
                   "tx_fee_coins": fee, "background_window_hours": 24})
