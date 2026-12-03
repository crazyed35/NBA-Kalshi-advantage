"""PBPStats team tables: pace and what each defense allows per possession, by stat.

The 'Opponent' table row for team O is what O's opponents produced against O. So for a player facing O,
O's opponent row tells us how generous O is with points, rebounds, assists, threes, steals (O's ball
security) and blocks, normalised per 100 possessions and compared with league average.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Optional

from .config import CURRENT_SEASON
from .http import get_json

URL = "https://api.pbpstats.com/get-totals/nba"
PBP_TO_ESPN = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
# our component stat -> PBPStats column
COLUMNS = {"pts": "Points", "reb": "Rebounds", "ast": "Assists", "fg3m": "FG3M"}


def _season_str(season: int = CURRENT_SEASON) -> str:
    return f"{season - 1}-{str(season)[-2:]}"


@dataclass
class TeamProfile:
    team: str
    games: int
    pace: float
    allowed_per100: dict[str, float]


@dataclass
class LeagueTable:
    teams: dict[str, TeamProfile]
    league_pace: float
    league_per100: dict[str, float]


async def league_table(as_of: Optional[dt.date] = None, season: int = CURRENT_SEASON) -> Optional[LeagueTable]:
    """Team profiles using games strictly before `as_of` (None = season to date)."""
    params = {"Season": _season_str(season), "SeasonType": "Regular Season", "Type": "Opponent"}
    if as_of:
        params["FromDate"] = f"{season - 1}-09-01"
        params["ToDate"] = (as_of - dt.timedelta(days=1)).isoformat()
    ttl = 7 * 86400 if as_of and as_of < dt.date.today() else 3 * 3600
    try:
        data = await get_json(URL, params, ttl=ttl)
    except Exception:
        return None
    rows = data.get("multi_row_table_data") or []
    teams: dict[str, TeamProfile] = {}
    tot_poss, tot = 0.0, {k: 0.0 for k in COLUMNS}
    paces = []
    for r in rows:
        poss = r.get("DefPoss") or r.get("OffPoss") or 0
        if not poss or not r.get("GamesPlayed"):
            continue
        abbr = PBP_TO_ESPN.get(r["TeamAbbreviation"], r["TeamAbbreviation"])
        allowed = {k: 100.0 * (r.get(col) or 0) / poss for k, col in COLUMNS.items()}
        teams[abbr] = TeamProfile(team=abbr, games=int(r["GamesPlayed"]), pace=float(r.get("Pace") or 0), allowed_per100=allowed)
        tot_poss += poss
        for k, col in COLUMNS.items():
            tot[k] += r.get(col) or 0
        paces.append(float(r.get("Pace") or 0))
    if not teams or not tot_poss:
        return None
    return LeagueTable(teams=teams, league_pace=sum(paces) / len(paces),
                       league_per100={k: 100.0 * v / tot_poss for k, v in tot.items()})
