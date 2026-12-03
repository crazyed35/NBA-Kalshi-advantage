"""Situational adjustments: rest / back-to-backs, altitude, travel, and injuries (player impact).

Coefficients come from `python -m app.backtest_games --fit`, which regresses walk-forward model residuals on
these features over this season and last, and saves them to situational.json. Each coefficient is shrunk toward
a conservative prior so a noisy sample can't produce a wild adjustment.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from collections import defaultdict
from dataclasses import dataclass
from typing import Optional

from .history import ALTITUDE_HOME, HistGame, games_in_window, rest_days, road_streak

PATH = os.path.join(os.path.dirname(__file__), "situational.json")
REPLACEMENT_GS_PER_MIN = 0.28     # roughly a 12th-man's Game Score per minute
SHRINK_MINUTES = 150.0            # minutes of replacement-level play mixed into every player's rate
MIN_MPG = 10.0

# Probability a player suits up, by ESPN injury status
AVAILABILITY = {None: 1.0, "Active": 1.0, "Probable": 0.9, "Day-To-Day": 0.65, "Questionable": 0.5,
                "Doubtful": 0.15, "Out": 0.0, "Suspension": 0.0}

DEFAULT_COEFS = {
    "margin": {"hca": 2.0, "b2b_home": -1.5, "b2b_away": 1.5, "three_in_four_home": -0.5, "three_in_four_away": 0.5,
               "altitude": 1.0, "road_trip_away": 0.2, "injury": 1.0},
    "total": {"b2b_any": -1.0, "altitude": 1.0, "injury_sum": 0.6},
}


def load_coefs() -> dict:
    try:
        with open(PATH) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return DEFAULT_COEFS


def game_score(p) -> float:
    return (p.pts + 0.4 * p.fgm - 0.7 * p.fga - 0.4 * (p.fta - p.ftm) + 0.7 * p.oreb + 0.3 * p.dreb + p.stl
            + 0.7 * p.ast + 0.7 * p.blk - 0.4 * p.pf - p.tov)


@dataclass
class PlayerValue:
    id: str
    name: str
    team: str               # most recent team
    gs_per_min: float
    mpg: float
    impact: float           # points per game above replacement (before the fitted injury coefficient)


def player_values(games: list[HistGame], prior_games: list[HistGame] = (), prior_weight: float = 0.5) -> dict[str, PlayerValue]:
    gs, mins, apps, name, team = defaultdict(float), defaultdict(float), defaultdict(float), {}, {}
    for w, pool in ((prior_weight, prior_games), (1.0, games)):
        for g in pool:
            for p in g.players:
                if p.min <= 0:
                    continue
                gs[p.id] += w * game_score(p)
                mins[p.id] += w * p.min
                apps[p.id] += w
                name[p.id] = p.name
                if pool is games:
                    team[p.id] = p.team
                else:
                    team.setdefault(p.id, p.team)
    out = {}
    for pid in mins:
        rate = (gs[pid] + SHRINK_MINUTES * REPLACEMENT_GS_PER_MIN) / (mins[pid] + SHRINK_MINUTES)
        mpg = mins[pid] / apps[pid]
        out[pid] = PlayerValue(pid, name[pid], team[pid], rate, mpg,
                               max(0.0, (rate - REPLACEMENT_GS_PER_MIN) * mpg) if mpg >= MIN_MPG else 0.0)
    return out


def team_availability_share(games: list[HistGame], team: str) -> tuple[int, dict[str, float]]:
    """How often each player appeared in `team`'s games so far (the sample the team's ratings come from)."""
    tg = [g for g in games if team in (g.home, g.away)]
    cnt = defaultdict(int)
    for g in tg:
        for p in g.players:
            if p.team == team and p.min > 0:
                cnt[p.id] += 1
    return len(tg), {pid: c / len(tg) for pid, c in cnt.items()} if tg else {}


def injury_adjustment(team: str, tonight: dict[str, float], games: list[HistGame], values: dict[str, PlayerValue]) -> tuple[float, list[dict]]:
    """Sum of impact * (P(plays tonight) - share of rating-sample games played), over the team's rotation.

    `tonight` maps player id -> probability of playing (players not listed are assumed available if they are on
    the team's recent rotation)."""
    n, share = team_availability_share(games, team)
    if n == 0:
        return 0.0, []
    adj, detail = 0.0, []
    for pid, sh in share.items():
        v = values.get(pid)
        if not v or v.impact <= 0 or v.team != team:
            continue
        if pid in tonight:
            p_play = tonight[pid]
        elif v.impact >= 2.0 and sh < 0.7:
            p_play = 0.9          # healthy regular returning from absence
        else:
            p_play = sh           # healthy: no change from the rating sample
        delta = v.impact * (p_play - sh)
        if abs(delta) >= 0.25:
            detail.append({"player": v.name, "impact": round(v.impact, 2), "p_play": p_play,
                           "season_share": round(sh, 2), "effect": round(delta, 2)})
        adj += delta
    return adj, sorted(detail, key=lambda d: d["effect"])


@dataclass
class Situation:
    rest_home: Optional[int]
    rest_away: Optional[int]
    b2b_home: int
    b2b_away: int
    three_in_four_home: int
    three_in_four_away: int
    altitude: int
    road_trip_away: int
    injury_home: float
    injury_away: float
    injury_detail: dict

    def features_margin(self) -> dict[str, float]:
        return {"hca": 1.0, "b2b_home": self.b2b_home, "b2b_away": self.b2b_away,
                "three_in_four_home": self.three_in_four_home, "three_in_four_away": self.three_in_four_away,
                "altitude": self.altitude, "road_trip_away": min(self.road_trip_away, 5),
                "injury": self.injury_home - self.injury_away}

    def features_total(self) -> dict[str, float]:
        return {"b2b_any": self.b2b_home + self.b2b_away, "altitude": self.altitude,
                "injury_sum": self.injury_home + self.injury_away}

    def labels(self) -> list[str]:
        out = []
        if self.b2b_home: out.append("home on back-to-back")
        if self.b2b_away: out.append("away on back-to-back")
        if self.three_in_four_home: out.append("home 3-in-4")
        if self.three_in_four_away: out.append("away 3-in-4")
        if self.altitude: out.append("altitude")
        if self.road_trip_away >= 3: out.append(f"away game {self.road_trip_away + 1} of road trip")
        return out


def situation(home: str, away: str, date: dt.date, games: list[HistGame], values: dict[str, PlayerValue],
              tonight: dict[str, dict[str, float]]) -> Situation:
    rh, ra = rest_days(games, home, date), rest_days(games, away, date)
    ih, dh = injury_adjustment(home, tonight.get(home, {}), games, values)
    ia, da = injury_adjustment(away, tonight.get(away, {}), games, values)
    return Situation(
        rest_home=rh, rest_away=ra, b2b_home=int(rh == 0), b2b_away=int(ra == 0),
        three_in_four_home=int(games_in_window(games, home, date) >= 2),
        three_in_four_away=int(games_in_window(games, away, date) >= 2),
        altitude=int(home in ALTITUDE_HOME), road_trip_away=road_streak(games, away, date),
        injury_home=ih, injury_away=ia, injury_detail={home: dh, away: da},
    )


def apply(sit: Situation, coefs: Optional[dict] = None) -> tuple[float, float]:
    """(margin adjustment for home, total adjustment) in points."""
    c = coefs or load_coefs()
    dm = sum(c["margin"].get(k, 0.0) * v for k, v in sit.features_margin().items())
    dt_ = sum(c["total"].get(k, 0.0) * v for k, v in sit.features_total().items())
    return dm, dt_
