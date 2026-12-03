"""Game-level model and Kalshi game markets: winner (moneyline), spread ladder, total ladder.

Team strength = offensive / defensive rating (points per 100 possessions) and pace from ESPN box scores, with the
current season shrunk toward last season (itself regressed toward league average) so early-season samples
don't dominate. For a matchup:

    possessions  = pace_home * pace_away / league_pace
    home points  = poss/100 * ORtg_home * DRtg_away / league_rtg + HCA/2
    away points  = poss/100 * ORtg_away * DRtg_home / league_rtg - HCA/2

Margin and total are modelled as normal with standard deviations fitted by `python -m app.backtest_games`.
The fair price blends this model with the sportsbook line (via ESPN), because closing lines are very hard to
beat on their own: the most dependable edge is Kalshi drifting away from the sportsbook consensus.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass
from typing import Optional

from scipy.stats import norm

from .config import KALSHI_BASE, _f
from .http import get_json
from .kalshi import parse_event, to_espn

MARGIN_SD = _f("GAME_MARGIN_SD", 13.8)       # sd of actual margin around the closing line (backtest_games)
TOTAL_SD = _f("GAME_TOTAL_SD", 18.1)
MODEL_ONLY_MARGIN_SD = _f("GAME_MODEL_MARGIN_SD", 15.5)  # wider when no line is posted: the model is less sharp
MODEL_ONLY_TOTAL_SD = _f("GAME_MODEL_TOTAL_SD", 20.0)
VEGAS_WEIGHT = _f("GAME_VEGAS_WEIGHT", 1.0)  # backtest: every blend with the model was worse than the line alone
PRIOR_GAMES = _f("GAME_PRIOR_GAMES", 10)     # pseudo-games of last-season prior
PRIOR_REGRESS = _f("GAME_PRIOR_REGRESS", 0.3)  # how far last season is pulled toward league average

@dataclass
class TeamRating:
    team: str
    games: int
    ortg: float
    drtg: float
    pace: float


@dataclass
class Ratings:
    teams: dict[str, TeamRating]
    league_rtg: float
    league_pace: float


def _raw_ratings(games) -> dict[str, TeamRating]:
    """Offense/defense per 100 possessions and pace (per 48) from box-score totals.
    Possessions ~ FGA - OREB + TOV + 0.44*FTA, averaged over both teams in each game."""
    acc = {}
    for g in games:
        tot = {}
        for t in (g.home, g.away):
            ps = [p for p in g.players if p.team == t]
            tot[t] = (sum(p.fga - p.oreb + p.tov + 0.44 * p.fta for p in ps), sum(p.min for p in ps))
        poss = (tot[g.home][0] + tot[g.away][0]) / 2
        game_min = max(48.0, (tot[g.home][1] + tot[g.away][1]) / 10)
        if poss <= 0:
            continue
        for t, pts, opp in ((g.home, g.home_pts, g.away_pts), (g.away, g.away_pts, g.home_pts)):
            a = acc.setdefault(t, [0, 0.0, 0.0, 0.0, 0.0])
            a[0] += 1; a[1] += pts; a[2] += opp; a[3] += poss; a[4] += poss * 48 / game_min
    return {t: TeamRating(t, a[0], 100 * a[1] / a[3], 100 * a[2] / a[3], a[4] / a[0]) for t, a in acc.items()}


def ratings_from_history(games, prior_games=()) -> Optional[Ratings]:
    """Current-season ratings shrunk toward last season (regressed toward league average)."""
    cur, prior = _raw_ratings(games), _raw_ratings(prior_games)
    if not cur and not prior:
        return None
    pool = list(cur.values()) or list(prior.values())
    lg_rtg = sum(t.ortg for t in pool) / len(pool)
    lg_pace = sum(t.pace for t in pool) / len(pool)
    pr_rtg = sum(t.ortg for t in prior.values()) / len(prior) if prior else lg_rtg
    pr_pace = sum(t.pace for t in prior.values()) / len(prior) if prior else lg_pace
    teams = {}
    for abbr in set(cur) | set(prior):
        c, p = cur.get(abbr), prior.get(abbr)
        if p:
            po = lg_rtg + (1 - PRIOR_REGRESS) * (p.ortg - pr_rtg)
            pd = lg_rtg + (1 - PRIOR_REGRESS) * (p.drtg - pr_rtg)
            pp = lg_pace + (1 - PRIOR_REGRESS) * (p.pace - pr_pace)
        else:
            po, pd, pp = lg_rtg, lg_rtg, lg_pace
        g, k = (c.games if c else 0), PRIOR_GAMES
        mix = lambda cv, pv: (g * cv + k * pv) / (g + k)
        teams[abbr] = TeamRating(abbr, g, mix(c.ortg, po), mix(c.drtg, pd), mix(c.pace, pp)) if c else TeamRating(abbr, 0, po, pd, pp)
    return Ratings(teams, lg_rtg, lg_pace)


@dataclass
class GameProjection:
    home: str
    away: str
    model_margin: float          # home minus away: ratings + home court + rest/injury/altitude
    model_total: float
    vegas_margin: Optional[float]
    vegas_total: Optional[float]
    margin: float                # fair value used for pricing
    total: float
    source: str                  # "vegas" or "model"
    situational_margin: float = 0.0
    situational_total: float = 0.0

    @property
    def margin_sd(self) -> float:
        return MARGIN_SD if self.source == "vegas" else MODEL_ONLY_MARGIN_SD

    @property
    def total_sd(self) -> float:
        return TOTAL_SD if self.vegas_total is not None and VEGAS_WEIGHT > 0 else MODEL_ONLY_TOTAL_SD

    def p_home_win(self) -> float:
        return float(norm.sf(0, loc=self.margin, scale=self.margin_sd))

    def p_team_by_over(self, team: str, k: float) -> float:
        m = self.margin if team == self.home else -self.margin
        return float(norm.sf(k, loc=m, scale=self.margin_sd))

    def p_total_over(self, k: float) -> float:
        return float(norm.sf(k, loc=self.total, scale=self.total_sd))


def project_game(r: Ratings, home: str, away: str, spread_home: Optional[float] = None,
                 total: Optional[float] = None, hca: float = 0.0, sit=None, coefs: Optional[dict] = None) -> Optional[GameProjection]:
    """Model margin/total from ratings; `sit` (situational.Situation) adds home court, rest, altitude and injuries.
    With no `sit`, `hca` is added directly (used by the backtest to get the bare ratings model)."""
    h, a = r.teams.get(home), r.teams.get(away)
    if not h or not a:
        return None
    poss = h.pace * a.pace / r.league_pace
    hp = poss / 100 * h.ortg * a.drtg / r.league_rtg
    ap = poss / 100 * a.ortg * h.drtg / r.league_rtg
    dm, dtot = hca, 0.0
    if sit is not None:
        from . import situational
        c = coefs or situational.load_coefs()
        dm, dtot = situational.apply(sit, c)
        dtot += c["total"].get("intercept", 0.0)
    mm, mt = hp - ap + dm, hp + ap + dtot
    vm = -spread_home if spread_home is not None else None
    w = VEGAS_WEIGHT
    margin = mm if vm is None else w * vm + (1 - w) * mm
    tot = mt if total is None else w * total + (1 - w) * mt
    return GameProjection(home, away, mm, mt, vm, total, margin, tot, "vegas" if vm is not None and w > 0 else "model", dm, dtot)


# ----------------------------------------------------------------- Kalshi game markets
GAME_SERIES = {"KXNBAGAME": "winner", "KXNBASPREAD": "spread", "KXNBATOTAL": "total"}
_SUFFIX = re.compile(r"^([A-Z]+?)(\d*)$")


@dataclass
class GameMarket:
    ticker: str
    kind: str                 # winner / spread / total
    title: str
    team: Optional[str]       # ESPN abbr for winner/spread
    line: Optional[float]     # spread: "wins by over line"; total: "over line"
    game_date: str
    away: str
    home: str
    yes_bid: Optional[float]
    yes_ask: Optional[float]
    no_ask: Optional[float]
    yes_ask_size: float
    yes_bid_size: float
    volume: float


def _price(m, k):
    try:
        v = float(m.get(k))
        return v if 0 < v < 1 else None
    except (TypeError, ValueError):
        return None


async def fetch_game_markets() -> list[GameMarket]:
    import asyncio
    out: list[GameMarket] = []

    async def one(series: str):
        data = await get_json(f"{KALSHI_BASE}/markets", {"series_ticker": series, "status": "open", "limit": 1000}, ttl=45)
        for m in data.get("markets", []):
            ev = parse_event(m["event_ticker"])
            if not ev:
                continue
            kind = GAME_SERIES[series]
            suffix = m["ticker"].rsplit("-", 1)[-1]
            team, line = None, None
            if kind in ("winner", "spread"):
                mm = _SUFFIX.match(suffix)
                team = to_espn(mm.group(1)) if mm else None
                if not team:
                    continue
            if kind in ("spread", "total"):
                try:
                    line = float(m["floor_strike"])
                except (TypeError, ValueError, KeyError):
                    continue
            no_ask = _price(m, "no_ask_dollars")
            yb = _price(m, "yes_bid_dollars")
            out.append(GameMarket(
                ticker=m["ticker"], kind=kind, title=m.get("title", ""), team=team, line=line,
                game_date=ev[0].isoformat(), away=ev[1], home=ev[2], yes_bid=yb, yes_ask=_price(m, "yes_ask_dollars"),
                no_ask=no_ask if no_ask is not None else (1 - yb if yb is not None else None),
                yes_ask_size=float(m.get("yes_ask_size_fp") or 0), yes_bid_size=float(m.get("yes_bid_size_fp") or 0),
                volume=float(m.get("volume_fp") or 0),
            ))

    await asyncio.gather(*(one(s) for s in GAME_SERIES), return_exceptions=True)
    return out


def model_prob(gp: GameProjection, m: GameMarket) -> float:
    if m.kind == "winner":
        p = gp.p_home_win()
        return p if m.team == gp.home else 1 - p
    if m.kind == "spread":
        return gp.p_team_by_over(m.team, m.line)
    return gp.p_total_over(m.line)
