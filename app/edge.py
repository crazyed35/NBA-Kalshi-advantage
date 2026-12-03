"""Turn model probabilities + Kalshi order books into tradeable edges."""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from typing import Optional

from .config import KALSHI_TAKER_FEE_RATE


def taker_fee(price: float, contracts: int = 1) -> float:
    """Kalshi taker fee in dollars: ceil to the cent of rate * C * P * (1-P)."""
    raw = KALSHI_TAKER_FEE_RATE * contracts * price * (1 - price)
    return math.ceil(raw * 100 - 1e-9) / 100


@dataclass
class SideEval:
    side: str            # "YES" or "NO"
    price: float         # ask you pay
    fee: float
    prob: float          # model probability this side wins
    edge: float          # prob - price (before fees)
    ev: float            # expected profit per $1 contract after fees
    roi: float           # ev / cost
    kelly: float         # full-Kelly fraction of bankroll (fee-adjusted)
    size: float          # contracts available at that price


def eval_side(side: str, prob: float, ask: Optional[float], size: float) -> Optional[SideEval]:
    if ask is None or not (0 < ask < 1):
        return None
    fee = taker_fee(ask)
    cost = ask + fee
    ev = prob - cost
    kelly = max(0.0, (prob - cost) / (1 - cost)) if cost < 1 else 0.0
    return SideEval(side=side, price=ask, fee=fee, prob=prob, edge=prob - ask, ev=ev, roi=ev / cost,
                    kelly=kelly, size=size)


def best_side(p_yes: float, yes_ask, no_ask, yes_ask_size: float, no_ask_size: float) -> list[SideEval]:
    out = []
    for s in (eval_side("YES", p_yes, yes_ask, yes_ask_size), eval_side("NO", 1 - p_yes, no_ask, no_ask_size)):
        if s:
            out.append(s)
    return out


def find_ladder_arbs(ladder: list[dict]) -> list[dict]:
    """Given one player's markets for one stat (dicts with threshold, yes_ask, no_ask, ticker),
    find pairs k1 < k2 where buying YES(k1) + NO(k2) costs less than $1 after fees.
    Payout is >= $1 in every outcome (and $2 if the result lands in [k1, k2)), so that's a lock."""
    arbs = []
    rungs = sorted(ladder, key=lambda r: r["threshold"])
    for i, lo in enumerate(rungs):
        for hi in rungs[i + 1:]:
            ya, na = lo.get("yes_ask"), hi.get("no_ask")
            if ya is None or na is None:
                continue
            cost = ya + na + taker_fee(ya) + taker_fee(na)
            if cost < 1.0:
                arbs.append({
                    "buy_yes": lo["ticker"], "yes_threshold": lo["threshold"], "yes_ask": ya,
                    "buy_no": hi["ticker"], "no_threshold": hi["threshold"], "no_ask": na,
                    "cost": round(cost, 4), "locked_profit": round(1 - cost, 4),
                    "bonus_if_between": 1.0,
                })
    # also flag non-monotone pricing (higher line priced richer than a lower line) even if not arbable
    return arbs


def monotonic_violations(ladder: list[dict]) -> list[dict]:
    rungs = sorted([r for r in ladder if r.get("yes_bid") is not None], key=lambda r: r["threshold"])
    out = []
    for i, lo in enumerate(rungs):
        for hi in rungs[i + 1:]:
            if lo.get("yes_ask") is not None and hi["yes_bid"] > lo["yes_ask"]:
                out.append({"low": lo["ticker"], "high": hi["ticker"],
                            "low_yes_ask": lo["yes_ask"], "high_yes_bid": hi["yes_bid"]})
    return out
