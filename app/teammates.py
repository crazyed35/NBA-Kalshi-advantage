"""Teammate-absence ("usage redistribution") adjustment for player props.

When rotation teammates sit, their share of the team's points / rebounds / assists / threes has to go somewhere.
For a player we compute, per stat, the share that is missing tonight *relative to the games his projection was
built on* (if a teammate already missed most of those games, his absence is already baked in):

    delta = sum over teammates of  share_t * (fraction of the player's recent games t played  -  P(t plays tonight))

and scale the projection by  1 + beta * delta / (1 - delta), i.e. a fraction beta of proportional redistribution.
beta per stat is fitted by `python -m app.backtest_teammates --fit` (stored in teammates.json).
"""
from __future__ import annotations

import json
import os
from collections import defaultdict

from .history import HistGame

PATH = os.path.join(os.path.dirname(__file__), "teammates.json")
BASE_STATS = ("pts", "reb", "ast", "fg3m")
DEFAULT_BETA = {"pts": 0.5, "reb": 0.5, "ast": 0.5, "fg3m": 0.5}
RECENT_GAMES = 15
RETURNING_SHARE = 0.08   # a healthy player with this share of team points who missed recent games is "returning"


def load_beta() -> dict[str, float]:
    try:
        with open(PATH) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return DEFAULT_BETA


def team_shares(games: list[HistGame], team: str, last_n: int = 25) -> dict[str, dict[str, float]]:
    """Each player's average share of the team's per-game pts/reb/ast/fg3m over the team's last `last_n` games."""
    tg = [g for g in games if team in (g.home, g.away)][-last_n:]
    if not tg:
        return {}
    tot = defaultdict(float)
    per = defaultdict(lambda: defaultdict(float))
    for g in tg:
        for p in g.players:
            if p.team != team:
                continue
            for s in BASE_STATS:
                v = getattr(p, s)
                tot[s] += v
                per[p.id][s] += v
    return {pid: {s: (d[s] / tot[s] if tot[s] else 0.0) for s in BASE_STATS} for pid, d in per.items()}


def missing_delta(player_id: str, team: str, games: list[HistGame], tonight: dict[str, float],
                  shares: dict[str, dict[str, float]] | None = None) -> tuple[dict[str, float], list[dict]]:
    """Per-stat missing share for `player_id` tonight, plus a readable breakdown of who is missing."""
    shares = shares if shares is not None else team_shares(games, team)
    mine = [g for g in games if any(p.id == player_id and p.team == team and p.min > 0 for p in g.players)][-RECENT_GAMES:]
    if not mine:
        return {s: 0.0 for s in BASE_STATS}, []
    played = defaultdict(int)
    for g in mine:
        for p in g.players:
            if p.team == team and p.min > 0:
                played[p.id] += 1
    delta = {s: 0.0 for s in BASE_STATS}
    detail = []
    for pid, sh in shares.items():
        if pid == player_id:
            continue
        frac = played[pid] / len(mine)
        if pid in tonight:
            p_play = tonight[pid]
        elif sh["pts"] >= RETURNING_SHARE and frac < 0.7:
            p_play = 0.9          # healthy regular who has been missing: expect him back
        else:
            p_play = frac         # healthy: plays his usual share
        gap = frac - p_play
        if abs(gap) < 0.05:
            continue
        for s in BASE_STATS:
            delta[s] += sh[s] * gap
        if gap > 0.3 and sh["pts"] > 0.05:
            detail.append({"id": pid, "pts_share": round(sh["pts"], 3), "gap": round(gap, 2)})
    return delta, detail


def multiplier(delta: float, beta: float) -> float:
    d = max(-0.5, min(delta, 0.6))
    return 1.0 + beta * d / (1.0 - d) if d >= 0 else 1.0 + beta * d   # returning teammates take share back


def component_multipliers(delta: dict[str, float], beta: dict[str, float] | None = None) -> dict[str, float]:
    beta = beta or load_beta()
    return {s: multiplier(delta.get(s, 0.0), beta.get(s, 0.0)) for s in BASE_STATS}
