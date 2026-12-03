"""Kalshi public market data for NBA player props."""
import datetime as dt
import re
from dataclasses import dataclass, asdict
from typing import Optional

from .config import KALSHI_BASE
from .http import get_json

# series ticker -> (stat key, label). Stat keys are defined in model.STATS.
PROP_SERIES = {
    "KXNBAPTS": ("pts", "Points"),
    "KXNBAREB": ("reb", "Rebounds"),
    "KXNBAAST": ("ast", "Assists"),
    "KXNBA3PT": ("fg3m", "Threes"),
    "KXNBAPRA": ("pra", "Pts+Reb+Ast"),
    "KXNBAPR": ("pr", "Pts+Reb"),
    "KXNBAPA": ("pa", "Pts+Ast"),
    "KXNBARA": ("ra", "Reb+Ast"),
}

# Kalshi team codes -> ESPN abbreviations (only the ones that differ need listing).
KALSHI_TO_ESPN = {
    "GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH",
    "PHO": "PHX", "BRK": "BKN", "CHO": "CHA",
}
ESPN_ABBRS = {"ATL", "BOS", "BKN", "CHA", "CHI", "CLE", "DAL", "DEN", "DET", "GS", "HOU", "IND", "LAC",
              "LAL", "MEM", "MIA", "MIL", "MIN", "NO", "NY", "OKC", "ORL", "PHI", "PHX", "POR", "SAC",
              "SA", "TOR", "UTAH", "WSH"}

_EVENT_RE = re.compile(r"^[A-Z0-9]+-(\d{2})([A-Z]{3})(\d{2})([A-Z]+)$")
_MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def to_espn(code: str) -> Optional[str]:
    c = KALSHI_TO_ESPN.get(code, code)
    return c if c in ESPN_ABBRS else None


def parse_event(event_ticker: str) -> Optional[tuple[dt.date, str, str]]:
    """'KXNBAPTS-26DEC02MINLAC' -> (2026-12-02, 'MIN', 'LAC') as (date, away, home)."""
    m = _EVENT_RE.match(event_ticker)
    if not m:
        return None
    yy, mon, dd, teams = m.groups()
    date = dt.date(2000 + int(yy), _MONTHS[mon], int(dd))
    for i in range(2, len(teams) - 1):
        a, h = to_espn(teams[:i]), to_espn(teams[i:])
        if a and h:
            return date, a, h
    return None


def _f(x) -> Optional[float]:
    try:
        v = float(x)
        return v
    except (TypeError, ValueError):
        return None


@dataclass
class PropMarket:
    ticker: str
    event_ticker: str
    series: str
    stat: str
    stat_label: str
    player: str
    team_code: str          # Kalshi team prefix inside the market ticker, if found
    threshold: int          # "N+" -> N
    yes_bid: Optional[float]
    yes_ask: Optional[float]
    no_bid: Optional[float]
    no_ask: Optional[float]
    yes_bid_size: float
    yes_ask_size: float
    volume: float
    open_interest: float
    last_price: Optional[float]
    close_time: str
    status: str
    game_date: Optional[str]
    away: Optional[str]
    home: Optional[str]

    def dict(self):
        return asdict(self)


def _parse_market(m: dict, series: str) -> Optional[PropMarket]:
    stat, label = PROP_SERIES[series]
    title = m.get("title") or ""
    if ":" not in title:
        return None
    player = title.split(":")[0].strip()
    strike = _f(m.get("floor_strike"))
    if strike is None or m.get("strike_type") != "greater":
        return None
    threshold = int(round(strike + 0.5))
    ev = parse_event(m["event_ticker"])
    # market ticker: KXNBAPTS-26DEC02MINLAC-MINTSHANNON4-30 -> team prefix is a known code
    team_code = ""
    parts = m["ticker"].split("-")
    if len(parts) >= 4 and ev:
        seg = parts[2]
        for code in sorted({k for k in list(KALSHI_TO_ESPN) + list(ESPN_ABBRS)}, key=len, reverse=True):
            if seg.startswith(code):
                team_code = to_espn(code) or ""
                break

    def price(k):
        v = _f(m.get(k))
        return v if v is not None and 0 < v < 1 else None

    return PropMarket(
        ticker=m["ticker"], event_ticker=m["event_ticker"], series=series, stat=stat, stat_label=label,
        player=player, team_code=team_code, threshold=threshold,
        yes_bid=price("yes_bid_dollars"), yes_ask=price("yes_ask_dollars"),
        no_bid=price("no_bid_dollars"), no_ask=price("no_ask_dollars"),
        yes_bid_size=_f(m.get("yes_bid_size_fp")) or 0.0, yes_ask_size=_f(m.get("yes_ask_size_fp")) or 0.0,
        volume=_f(m.get("volume_fp")) or 0.0, open_interest=_f(m.get("open_interest_fp")) or 0.0,
        last_price=price("last_price_dollars"), close_time=m.get("close_time", ""), status=m.get("status", ""),
        game_date=ev[0].isoformat() if ev else None, away=ev[1] if ev else None, home=ev[2] if ev else None,
    )


async def fetch_series(series: str) -> list[PropMarket]:
    out, cursor = [], None
    while True:
        params = {"series_ticker": series, "status": "open", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        data = await get_json(f"{KALSHI_BASE}/markets", params=params, ttl=45)
        for m in data.get("markets", []):
            pm = _parse_market(m, series)
            if pm:
                out.append(pm)
        cursor = data.get("cursor")
        if not cursor:
            return out


async def fetch_all_props() -> list[PropMarket]:
    import asyncio
    results = await asyncio.gather(*(fetch_series(s) for s in PROP_SERIES), return_exceptions=True)
    markets: list[PropMarket] = []
    for r in results:
        if isinstance(r, list):
            markets.extend(r)
    return markets
