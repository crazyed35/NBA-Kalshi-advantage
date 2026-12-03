"""Season history from ESPN box scores: every finished regular-season game with final score, DraftKings
closing line, each player's line, and who sat out. Used to fit situational effects (rest, injuries, altitude)
and to compute player impact values.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import gzip
import json
import os
from dataclasses import asdict, dataclass, field
from typing import Optional

from . import cache
from .config import ESPN_SITE
from .http import get_json

LONG = 30 * 86400


@dataclass
class PlayerLine:
    id: str
    name: str
    team: str
    starter: bool
    min: float
    pts: int
    reb: int
    oreb: int
    dreb: int
    ast: int
    stl: int
    blk: int
    tov: int
    pf: int
    fgm: int
    fga: int
    fg3m: int
    fta: int
    ftm: int
    pm: int
    pos: str = ""          # ESPN position: G / F / C


@dataclass
class HistGame:
    id: str
    date: dt.date              # US calendar date of the game
    tip: str
    home: str
    away: str
    home_pts: int
    away_pts: int
    close_spread_home: Optional[float]
    close_total: Optional[float]
    players: list[PlayerLine] = field(default_factory=list)
    out: dict[str, list[str]] = field(default_factory=dict)   # team -> athlete ids listed Out pregame

    @property
    def margin(self) -> int:
        return self.home_pts - self.away_pts

    @property
    def total(self) -> int:
        return self.home_pts + self.away_pts


def us_date(iso: str) -> dt.date:
    return (dt.datetime.fromisoformat(iso.replace("Z", "+00:00")) - dt.timedelta(hours=6)).date()


def _ma(s: str) -> tuple[int, int]:
    try:
        a, b = s.split("-")
        return int(a), int(b)
    except ValueError:
        return 0, 0


def _i(s) -> int:
    try:
        return int(str(s).replace("+", ""))
    except ValueError:
        return 0


# Finished games never change, so each one is parsed once: kept in memory as compact objects, cached on disk as
# a small JSON record (not the ~300 KB raw ESPN summary), and complete past seasons ship in data/.
_parsed: dict[str, HistGame] = {}
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")


def _to_dict(g: HistGame) -> dict:
    d = asdict(g)
    d["date"] = g.date.isoformat()
    return d


def _from_dict(d: dict) -> HistGame:
    d = dict(d)
    d["date"] = dt.date.fromisoformat(d["date"])
    d["players"] = [PlayerLine(**p) for p in d["players"]]
    return HistGame(**d)


def _load_bundled(season: int) -> None:
    path = os.path.join(DATA_DIR, f"history_{season}.json.gz")
    if os.path.exists(path):
        with gzip.open(path, "rt") as fh:
            for d in json.load(fh):
                _parsed.setdefault(d["id"], _from_dict(d))


def save_bundled(season: int, games: list[HistGame]) -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, f"history_{season}.json.gz")
    with gzip.open(path, "wt") as fh:
        json.dump([_to_dict(g) for g in games], fh, separators=(",", ":"))
    return path


async def _game(event_id: str) -> Optional[HistGame]:
    if event_id in _parsed:
        return _parsed[event_id]
    key = f"hist-game:{event_id}"
    hit = cache.get(key, LONG)
    if hit is not None:
        g = _parsed[event_id] = _from_dict(hit)
        return g
    try:
        d = await get_json(f"{ESPN_SITE}/summary", {"event": event_id}, store=False)
    except Exception:
        return None
    g = _parse(event_id, d)
    if g is not None:
        _parsed[event_id] = g
        cache.put(key, _to_dict(g), size=10**9)
    return g


def _parse(event_id: str, d: dict) -> Optional[HistGame]:
    comp = d["header"]["competitions"][0]
    teams = {c["homeAway"]: c for c in comp["competitors"]}
    try:
        hp, ap = int(teams["home"]["score"]), int(teams["away"]["score"])
    except (KeyError, ValueError):
        return None
    pc = (d.get("pickcenter") or [{}])[0]
    g = HistGame(id=event_id, date=us_date(comp["date"]), tip=comp["date"],
                 home=teams["home"]["team"]["abbreviation"], away=teams["away"]["team"]["abbreviation"],
                 home_pts=hp, away_pts=ap, close_spread_home=pc.get("spread"), close_total=pc.get("overUnder"))
    for t in d.get("boxscore", {}).get("players", []):
        abbr = t["team"]["abbreviation"]
        st = t["statistics"][0]
        ix = {n: i for i, n in enumerate(st["names"])}
        for a in st["athletes"]:
            s = a.get("stats") or []
            if a.get("didNotPlay") or not s:
                continue
            try:
                mins = float(s[ix["MIN"]])
            except (ValueError, KeyError):
                continue
            fgm, fga = _ma(s[ix["FG"]]); tpm, _ = _ma(s[ix["3PT"]]); ftm, fta = _ma(s[ix["FT"]])
            g.players.append(PlayerLine(
                id=str(a["athlete"]["id"]), name=a["athlete"]["displayName"], team=abbr, starter=bool(a.get("starter")),
                min=mins, pts=_i(s[ix["PTS"]]), reb=_i(s[ix["REB"]]), oreb=_i(s[ix["OREB"]]), dreb=_i(s[ix["DREB"]]),
                ast=_i(s[ix["AST"]]), stl=_i(s[ix["STL"]]), blk=_i(s[ix["BLK"]]), tov=_i(s[ix["TO"]]), pf=_i(s[ix["PF"]]),
                fgm=fgm, fga=fga, fg3m=tpm, fta=fta, ftm=ftm, pm=_i(s[ix["+/-"]]),
                pos=(a["athlete"].get("position") or {}).get("abbreviation", "")))
    for inj in d.get("injuries", []):
        g.out[inj["team"]["abbreviation"]] = [str(x["athlete"]["id"]) for x in inj.get("injuries", [])
                                              if x.get("status") == "Out" and x.get("athlete")]
    return g


SEASON_WINDOWS = {2027: (dt.date(2026, 10, 15), None), 2026: (dt.date(2025, 10, 15), dt.date(2026, 4, 20))}


async def season_games(until: Optional[dt.date] = None, season: int = 2027) -> list[HistGame]:
    """All finished regular-season games of `season` up to (not including) `until` (default today / season end)."""
    start, end = SEASON_WINDOWS[season]
    _load_bundled(season)
    if end and end < dt.date.today() and until is None:
        bundled = [g for g in _parsed.values() if start <= g.date <= end]
        if len(bundled) > 1000:          # complete season shipped with the app: no network needed
            return sorted(bundled, key=lambda g: g.tip)
    until = min(d for d in (until, end, dt.date.today()) if d)
    dates = [start + dt.timedelta(days=i) for i in range((until - start).days)]

    async def ids_for(day: dt.date) -> list[str]:
        try:
            sb = await get_json(f"{ESPN_SITE}/scoreboard", {"dates": day.strftime("%Y%m%d")},
                                ttl=LONG if day < dt.date.today() - dt.timedelta(days=1) else 600)
        except Exception:
            return []
        return [e["id"] for e in sb.get("events", [])
                if (e.get("season") or {}).get("type") == 2 and e["status"]["type"].get("completed")]

    ids = [i for lst in await asyncio.gather(*(ids_for(d) for d in dates)) for i in lst]
    games = [g for g in await asyncio.gather(*(_game(i) for i in ids)) if g]
    return sorted(games, key=lambda g: g.tip)


# ----------------------------------------------------------------- situational features

def rest_days(games: list[HistGame], team: str, before: dt.date) -> Optional[int]:
    """Days of rest before `before` (0 = back-to-back). None if no earlier game this season."""
    prev = [g.date for g in games if g.date < before and team in (g.home, g.away)]
    return (before - max(prev)).days - 1 if prev else None


def games_in_window(games: list[HistGame], team: str, before: dt.date, days: int = 4) -> int:
    """Games played in the `days`-1 days before `before` (tonight not included); 2 means tonight is a 3-in-4."""
    lo = before - dt.timedelta(days=days - 1)
    return sum(1 for g in games if lo <= g.date < before and team in (g.home, g.away))


def road_streak(games: list[HistGame], team: str, before: dt.date) -> int:
    n = 0
    for g in sorted((g for g in games if g.date < before and team in (g.home, g.away)), key=lambda g: g.tip, reverse=True):
        if g.away != team:
            break
        n += 1
    return n


ALTITUDE_HOME = {"DEN", "UTAH"}
