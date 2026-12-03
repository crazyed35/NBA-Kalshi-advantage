"""Shared live context: season history, player values, tonight's availability from the injury report."""
from __future__ import annotations

import datetime as dt

from . import espn, history, situational


async def load_history():
    cur = await history.season_games(season=2027)
    prior = await history.season_games(season=2026)
    return cur, prior


def availability(rosters: dict[str, list[espn.RosterPlayer]], cur_games: list[history.HistGame]) -> dict[str, dict[str, float]]:
    """team -> {athlete id: P(plays tonight)} for players whose availability differs from normal: those on the
    injury report, and those who appeared for the team this season but are no longer on its roster (traded,
    waived). Healthy roster players are omitted and assumed to play their usual share (see RETURNING rule in
    teammates / situational for regulars coming back)."""
    out = {}
    for team, players in rosters.items():
        d = {p.id: situational.AVAILABILITY.get(p.injury, 0.5) for p in players if p.injury}
        on_roster = {p.id for p in players}
        for g in cur_games:
            for p in g.players:
                if p.team == team and p.id not in on_roster:
                    d[p.id] = 0.0
        out[team] = d
    return out
