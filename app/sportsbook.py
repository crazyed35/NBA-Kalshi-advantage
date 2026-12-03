"""DraftKings player-prop lines, from ESPN's public odds API (ESPN's odds provider 100 is DraftKings).

For each player and stat DraftKings posts:
  * an over/under ("Total Points 22.5", over price and under price), and
  * a milestone ladder ("Points Milestones": 10+, 15+, 20+ ... each a one-sided price), the same shape as
    Kalshi's "N+" markets.

Prices include the book's margin (vig). The over/under is de-vigged by normalising the two sides. Milestones
are one-sided, so their margin is removed with the power method (fair = implied ** k), with k set so that the
milestone at the over/under line matches the de-vigged over; this takes more margin off longshots. Rungs between milestones are interpolated in log-odds.
`fair_prob(...)` returns P(stat >= k) or None when DraftKings has nothing close.
"""
from __future__ import annotations

import asyncio
import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from scipy.special import betainc, gammainc

from .http import get_json

CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba"
DK = 100

OU_TYPES = {"Total Points": "pts", "Total Rebounds": "reb", "Total Assists": "ast", "Total 3-Point Field Goals": "fg3m",
            "Total Points, Rebounds, and Assists": "pra", "Total Points and Rebounds": "pr",
            "Total Points and Assists": "pa", "Total Assists and Rebounds": "ra"}
MILESTONE_TYPES = {"Points Milestones": "pts", "Rebounds Milestones": "reb", "Assists Milestones": "ast",
                   "3-Point Field Goals Milestones": "fg3m", "Points + Assists + Rebounds Milestones": "pra",
                   "Points + Rebounds Milestones": "pr", "Points + Assists Milestones": "pa",
                   "Assists + Rebounds Milestones": "ra", "Rebounds + Assists Milestones": "ra"}
DEFAULT_POWER = 1.10    # typical vig-removal power when a player has milestones but no over/under


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _sig(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _implied(american: str) -> Optional[float]:
    try:
        a = float(str(american).replace("+", ""))
    except (TypeError, ValueError):
        return None
    if a == 0:
        return None
    return 100 / (a + 100) if a > 0 else -a / (-a + 100)


@dataclass
class BookLine:
    stat: str
    line: Optional[float] = None          # over/under line, e.g. 22.5
    open_line: Optional[float] = None
    p_over: Optional[float] = None        # de-vigged P(over)
    over_price: Optional[str] = None
    under_price: Optional[str] = None
    milestones_raw: dict[int, float] = field(default_factory=dict)   # k -> implied P(>= k) incl. margin
    fair: dict[int, float] = field(default_factory=dict)             # k -> fair P(>= k)

    def finish(self, power: float) -> None:
        # "power" vig removal: fair = implied ** power, so longshots lose proportionally more margin than
        # favourites (books load more margin on longshots). The power is set so that the milestone at the
        # over/under line matches the de-vigged over.
        if self.p_over is not None and self.line is not None:
            c = math.ceil(self.line)
            q = self._interp(self.milestones_raw, c)
            if q is not None and 0.02 < q < 0.98 and 0.02 < self.p_over < 0.98:
                power = min(max(math.log(self.p_over) / math.log(q), 1.0), 1.6)
            self.fair[c] = self.p_over
        for k, q in self.milestones_raw.items():
            if k not in self.fair:
                self.fair[k] = q ** power
        # keep the ladder decreasing in k (rounding in the posted prices can break it by a hair)
        lo = 1.0
        for k in sorted(self.fair):
            lo = min(lo, self.fair[k])
            self.fair[k] = lo

    @staticmethod
    def _interp(pts: dict[int, float], k: int) -> Optional[float]:
        if k in pts:
            return pts[k]
        below = [x for x in pts if x < k]
        above = [x for x in pts if x > k]
        if not below or not above:
            return None
        a, b = max(below), min(above)
        if b - a > 6:
            return None
        t = (k - a) / (b - a)
        return _sig((1 - t) * _logit(pts[a]) + t * _logit(pts[b]))

    def fair_prob(self, k: int) -> Optional[float]:
        return self._interp(self.fair, k)


async def _pages(event_id: str, ttl: float) -> list[dict]:
    url = f"{CORE}/events/{event_id}/competitions/{event_id}/odds/{DK}/propBets"
    try:
        first = await get_json(url, {"limit": 1000}, ttl=ttl)
    except Exception:
        return []
    items = list(first.get("items", []))
    pages = int(first.get("pageCount") or 1)
    if pages > 1:
        rest = await asyncio.gather(*(get_json(url, {"limit": 1000, "page": p}, ttl=ttl) for p in range(2, pages + 1)),
                                    return_exceptions=True)
        for r in rest:
            if isinstance(r, dict):
                items.extend(r.get("items", []))
    return items


def parse(items: list[dict], use_open: bool = False) -> dict[str, dict[str, BookLine]]:
    """athlete id -> stat -> BookLine. `use_open` reads the opening over/under prices instead of the current
    ones (for finished games, whose "current" prices are in-game; milestones are skipped then)."""
    fld = "open" if use_open else "value"
    ou = defaultdict(list)
    out: dict[str, dict[str, BookLine]] = defaultdict(dict)
    for it in items:
        ref = (it.get("athlete") or {}).get("$ref", "")
        if "/athletes/" not in ref:
            continue
        aid = ref.split("/athletes/")[1].split("?")[0]
        name = (it.get("type") or {}).get("name", "")
        odds = it.get("odds") or {}
        if name in OU_TYPES:
            ou[(aid, OU_TYPES[name])].append(it)
        elif name in MILESTONE_TYPES and not use_open:
            st = MILESTONE_TYPES[name]
            try:
                k = int(float((it.get("current") or {}).get("target", {}).get("value")))
            except (TypeError, ValueError):
                continue
            q = _implied((odds.get("american") or {}).get("value"))
            if q is not None:
                out[aid].setdefault(st, BookLine(st)).milestones_raw[k] = q
    for (aid, st), its in ou.items():
        if len(its) != 2:
            continue
        bl = out[aid].setdefault(st, BookLine(st))
        a, b = its      # ESPN lists the over first; confirm against the milestone at the line when possible
        try:
            line = float(a["odds"]["total"][fld])
            open_line = float(a["odds"]["total"].get("open") or line)
        except (KeyError, TypeError, ValueError):
            continue
        pa, pb = _implied(a["odds"]["american"].get(fld)), _implied(b["odds"]["american"].get(fld))
        if pa is None or pb is None:
            continue
        m = bl.milestones_raw.get(math.ceil(line))
        if m is not None and abs(pb - m) < abs(pa - m) - 0.02:
            a, b, pa, pb = b, a, pb, pa
        bl.line, bl.open_line, bl.p_over = line, open_line, pa / (pa + pb)
        bl.over_price, bl.under_price = a["odds"]["american"].get(fld), b["odds"]["american"].get(fld)
    for stats in out.values():
        for bl in stats.values():
            bl.finish(DEFAULT_POWER)
    return dict(out)


async def event_props(event_id: str, finished: bool = False) -> dict[str, dict[str, BookLine]]:
    """Live: current prices. finished=True: opening prices (the only clean pregame numbers left after tip)."""
    return parse(await _pages(event_id, ttl=30 * 86400 if finished else 120), use_open=finished)


def sf(mean: float, disp: float, k: int) -> float:
    """P(X >= k) for the model's negative binomial (Poisson when disp ~ 1), via closed forms (fast)."""
    if k <= 0:
        return 1.0
    mean = max(mean, 1e-6)
    if disp <= 1.0001:
        return float(gammainc(k, mean))
    return float(betainc(k, mean / (disp - 1.0), 1.0 - 1.0 / disp))


def anchored_mean(mean: float, disp: float, line: float, p_over: float) -> float:
    """Rescale a projection's mean so its P(X > line) equals the book's de-vigged P(over), keeping its shape."""
    k = math.ceil(line)
    lo, hi = 0.05, 20.0
    for _ in range(40):
        mid = math.sqrt(lo * hi)
        if sf(mean * mid, disp, k) < p_over:
            lo = mid
        else:
            hi = mid
    return mean * math.sqrt(lo * hi)
