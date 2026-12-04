"""Shared live context: season history, player values, tonight's availability from the injury report."""
from __future__ import annotations

import datetime as dt

from . import availability as AV, espn, history, lineups as LU, situational


async def load_history():
    cur = await history.season_games(season=2027)
    prior = await history.season_games(season=2026)
    return cur, prior


def availability(rosters: dict[str, list[espn.RosterPlayer]], cur_games: list[history.HistGame],
                 lineups: dict | None = None, prior_games: list[history.HistGame] | None = None,
                 game_dates: dict[str, dt.date] | None = None) -> tuple[dict[str, dict[str, float]], dict[str, list[dict]]]:
    """Returns (availability, report).

    availability: team -> {athlete id: P(plays tonight)} for players whose availability differs from normal:
    those on the injury report (our call: the report's probability shifted by the player's durability history,
    see availability.py), and those who appeared for the team this season but are no longer on its roster
    (traded, waived). Healthy roster players are omitted and assumed to play their usual share.

    report: team -> list of injury-report entries with the call and the reasons behind it."""
    prior_gp = AV.prior_gp_rates(prior_games or [])
    out, report = {}, {}
    for team, players in rosters.items():
        d, rep = {}, []
        today = (game_dates or {}).get(team, dt.date.today())
        for p in players:
            lp = LU.lookup(lineups or {}, team, p.name)
            rw = lp.play_pct if lp and (p.injury or lp.play_pct < 100) else None
            if not p.injury and rw is None:
                continue
            call = AV.predict(p.id, team, cur_games, prior_gp, today, p.injury, rw)
            call.update({"id": p.id, "name": p.name, "team": team, "position": p.position,
                         "rotowire_status": lp.status if lp else None, "starter": lp.starter if lp else None})
            d[p.id] = call["p_play"]
            rep.append(call)
        on_roster = {p.id for p in players}
        for g in cur_games:
            for p in g.players:
                if p.team == team and p.id not in on_roster:
                    d[p.id] = 0.0
        out[team] = d
        report[team] = sorted(rep, key=lambda r: r["p_play"])
    return out, report
