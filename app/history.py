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
    sh: tuple = ()         # shot styles from play-by-play, see SH_FIELDS (empty if ESPN had no plays)


# Shot styles from ESPN play-by-play shot labels (ESPN has no pick-and-roll tag, so these are proxies):
#   rim  = layups/dunks/alley-oops not off a drive (cuts, rolls, lobs, transition)
#   drv  = driving or running layups/dunks          pu = self-created jumpers: pull-ups, step-backs,
#   floaters, fadeaways, turnarounds, hooks         cs = plain jump shots (mostly catch-and-shoot)
#   pb   = putbacks and tips
#   ast_rim / ast_3 = assists on rim makes / threes; roll = assisted rim makes received from a guard
#   (a roll-man proxy); ast_roll = assists given to a forward or center's rim make (a ball-handler proxy)
SH_FIELDS = ("rim_a", "rim_m", "rim_p", "drv_a", "drv_m", "drv_p", "pu_a", "pu_m", "pu_p", "pu3_a", "pu3_m",
             "cs_a", "cs_m", "cs_p", "cs3_a", "cs3_m", "pb_a", "pb_m", "pb_p", "ast_rim", "ast_3", "roll", "ast_roll",
             # actions (overlap the shot kinds above): isolation, post-up, cut, transition
             "iso_a", "iso_m", "iso_p", "post_a", "post_m", "post_p", "cut_a", "cut_m", "cut_p", "tr_a", "tr_m", "tr_p")
# Action proxies from ESPN labels:
#   iso  = step-backs, and fadeaway / turnaround jumpers from 15+ ft (one-on-one shot creation)
#   post = hooks, and turnaround / fadeaway shots inside 15 ft (back-to-the-basket moves)
#   cut  = shots ESPN labels "Cutting ..." (layups / dunks off a cut)
#   tr   = any shot within 7 seconds of a defensive rebound or steal (transition)
TRANSITION_SECONDS = 7.0
SH = {k: i for i, k in enumerate(SH_FIELDS)}
RIM_WORDS = ("Layup", "Dunk", "Alley Oop", "Finger Roll")
PU_WORDS = ("Pullup", "Step Back", "Float", "Fade", "Turnaround", "Hook")


def shot_kind(label: str) -> Optional[str]:
    if "Free Throw" in label:
        return None
    if "Putback" in label or "Tip" in label:
        return "pb"
    if any(w in label for w in RIM_WORDS):
        return "drv" if ("Driving" in label or "Running" in label) else "rim"
    if any(w in label for w in PU_WORDS):
        return "pu"
    if "Shot" in label or "Jump" in label:
        return "cs"
    return None


def _feet(text: str) -> Optional[int]:
    import re
    m = re.search(r"(\d+)-foot", text or "")
    return int(m.group(1)) if m else None


def _clock(pl: dict) -> Optional[float]:
    v = str((pl.get("clock") or {}).get("displayValue") or "")
    try:
        if ":" in v:
            mm, ss = v.split(":")
            return int(mm) * 60 + float(ss)
        return float(v)
    except ValueError:
        return None


def action_kind(label: str, text: str) -> Optional[str]:
    if "Cutting" in label:
        return "cut"
    ft = _feet(text)
    if "Hook" in label:
        return "post"
    if "Step Back" in label:
        return "iso"
    if "Turnaround" in label or "Fade" in label:
        if ft is not None and ft >= 15:
            return "iso"
        return "post"
    return None


def _shot_styles(d: dict, players: list) -> None:
    """Fill PlayerLine.sh from the summary's play-by-play."""
    plays = d.get("plays") or []
    if not plays:
        return
    by_id = {p.id: p for p in players}
    team_ids = {str(t["team"]["id"]): t["team"]["abbreviation"] for t in d.get("boxscore", {}).get("players", [])}
    acc = {pid: [0] * len(SH_FIELDS) for pid in by_id}
    poss_start = {}          # team -> (period, clock) when it last gained the ball live (def. rebound / steal)
    for pl in plays:
        ptype = (pl.get("type") or {}).get("text", "")
        pteam = team_ids.get(str((pl.get("team") or {}).get("id")))
        per = (pl.get("period") or {}).get("number")
        if ptype == "Defensive Rebound" and pteam:
            poss_start = {pteam: (per, _clock(pl))}
        elif "steal" in (pl.get("text") or "").lower() and pteam:
            other = next((t for t in team_ids.values() if t != pteam), None)   # turnover is listed under the loser
            if other:
                poss_start = {other: (per, _clock(pl))}
        if not pl.get("shootingPlay"):
            continue
        kind = shot_kind((pl.get("type") or {}).get("text", ""))
        if kind is None:
            continue
        team = team_ids.get(str((pl.get("team") or {}).get("id")))
        parts = [str((x.get("athlete") or {}).get("id")) for x in pl.get("participants", [])]
        shooter = next((a for a in parts if a in by_id and by_id[a].team == team), None)
        if shooter is None:
            continue
        made = bool(pl.get("scoringPlay"))
        val = int(pl.get("pointsAttempted") or pl.get("scoreValue") or 2)
        row = acc[shooter]
        row[SH[kind + "_a"]] += 1
        if made:
            row[SH[kind + "_m"]] += 1
            row[SH[kind + "_p"]] += int(pl.get("scoreValue") or val)
        if kind in ("pu", "cs") and val == 3:
            row[SH[kind + "3_a"]] += 1
            row[SH[kind + "3_m"]] += int(made)
        pts_scored = int(pl.get("scoreValue") or val) if made else 0
        acts = []
        ak = action_kind((pl.get("type") or {}).get("text", ""), pl.get("text", ""))
        if ak:
            acts.append(ak)
        st = poss_start.get(team)
        now = _clock(pl)
        if st and st[0] == per and st[1] is not None and now is not None and 0 <= st[1] - now <= TRANSITION_SECONDS:
            acts.append("tr")
        for ak in acts:
            row[SH[ak + "_a"]] += 1
            row[SH[ak + "_m"]] += int(made)
            row[SH[ak + "_p"]] += pts_scored
        if team in poss_start:
            poss_start.pop(team)            # one transition chance per live-ball change
        if made:
            passer = next((a for a in parts if a != shooter and a in by_id and by_id[a].team == team), None)
            if passer:
                prow = acc[passer]
                if kind in ("rim", "drv", "pb"):
                    prow[SH["ast_rim"]] += 1
                    if by_id[shooter].pos[:1] in ("F", "C"):
                        prow[SH["ast_roll"]] += 1
                    if by_id[passer].pos[:1] == "G":
                        row[SH["roll"]] += 1
                elif val == 3:
                    prow[SH["ast_3"]] += 1
    for pid, row in acc.items():
        by_id[pid].sh = tuple(row)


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
    n = len(SH_FIELDS)
    d["players"] = [PlayerLine(**{**p, "sh": (tuple(p.get("sh") or ()) + (0,) * n)[:n] if p.get("sh") else ()}) for p in d["players"]]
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
    key = f"hist-game3:{event_id}"     # 3: adds actions (iso / post / cut / transition)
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
    _shot_styles(d, g.players)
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
    # games already shipped in data/history_<season>.json.gz don't need fetching again: start from the bundle's
    # last day (re-checked in case a late game there wasn't final when the bundle was made)
    have = [g for g in _parsed.values() if start <= g.date < until]
    first = max((g.date for g in have), default=start)
    dates = [first + dt.timedelta(days=i) for i in range((until - first).days)]

    async def ids_for(day: dt.date) -> list[str]:
        try:
            sb = await get_json(f"{ESPN_SITE}/scoreboard", {"dates": day.strftime("%Y%m%d")},
                                ttl=LONG if day < dt.date.today() - dt.timedelta(days=1) else 600)
        except Exception:
            return []
        return [e["id"] for e in sb.get("events", [])
                if (e.get("season") or {}).get("type") == 2 and e["status"]["type"].get("completed")]

    ids = [i for lst in await asyncio.gather(*(ids_for(d) for d in dates)) for i in lst]
    fetched = {g.id: g for g in await asyncio.gather(*(_game(i) for i in ids)) if g}
    games = {g.id: g for g in have}
    games.update(fetched)
    return sorted(games.values(), key=lambda g: g.tip)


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
