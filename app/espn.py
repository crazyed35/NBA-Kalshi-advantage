"""ESPN public endpoints: scoreboard + Vegas lines, rosters + injury status, player game logs, team stats."""
import datetime as dt
from dataclasses import dataclass, field
from typing import Optional

from .config import CURRENT_SEASON, ESPN_SITE, ESPN_WEB
from .http import get_json


@dataclass
class Game:
    id: str
    date: str
    status: str            # STATUS_SCHEDULED / STATUS_IN_PROGRESS / STATUS_FINAL ...
    status_detail: str
    home: str
    away: str
    home_id: str
    away_id: str
    spread_home: Optional[float]   # negative = home favored
    total: Optional[float]
    ml_home: Optional[float] = None    # American odds
    ml_away: Optional[float] = None

    def p_home_ml(self) -> Optional[float]:
        """No-vig home win probability from the moneylines."""
        if self.ml_home is None or self.ml_away is None:
            return None
        imp = lambda o: 100 / (o + 100) if o > 0 else -o / (-o + 100)
        h, a = imp(self.ml_home), imp(self.ml_away)
        return h / (h + a)


def _parse_spread(details: str, home: str, away: str) -> Optional[float]:
    # ESPN "details" looks like "MIA -10.5" or "EVEN"
    if not details:
        return None
    if details.upper().startswith("EVEN") or details.upper() == "PK":
        return 0.0
    try:
        team, num = details.rsplit(" ", 1)
        v = float(num)
    except ValueError:
        return None
    if team == home:
        return v
    if team == away:
        return -v
    return None


def _ml(odds: dict, side: str) -> Optional[float]:
    try:
        v = odds["moneyline"][side]["close"]["odds"]
        return float(str(v).replace("+", "")) if str(v).upper() != "EVEN" else 100.0
    except (KeyError, TypeError, ValueError):
        return None


async def scoreboard(date: dt.date) -> list[Game]:
    data = await get_json(f"{ESPN_SITE}/scoreboard", {"dates": date.strftime("%Y%m%d")}, ttl=120)
    games = []
    for e in data.get("events", []):
        c = e["competitions"][0]
        teams = {t["homeAway"]: t for t in c["competitors"]}
        home, away = teams["home"]["team"], teams["away"]["team"]
        odds = (c.get("odds") or [{}])[0]
        games.append(Game(
            id=e["id"], date=e["date"], status=e["status"]["type"]["name"],
            status_detail=e["status"]["type"].get("shortDetail", ""),
            home=home["abbreviation"], away=away["abbreviation"], home_id=home["id"], away_id=away["id"],
            spread_home=_parse_spread(odds.get("details", ""), home["abbreviation"], away["abbreviation"]),
            total=odds.get("overUnder"), ml_home=_ml(odds, "home"), ml_away=_ml(odds, "away"),
        ))
    return games


@dataclass
class RosterPlayer:
    id: str
    name: str
    position: str
    team: str
    injury: Optional[str] = None


async def roster(team_id: str, team_abbr: str) -> list[RosterPlayer]:
    data = await get_json(f"{ESPN_SITE}/teams/{team_id}/roster", ttl=900)
    out = []
    for a in data.get("athletes", []):
        inj = a.get("injuries") or []
        out.append(RosterPlayer(
            id=str(a["id"]), name=a["displayName"], position=(a.get("position") or {}).get("abbreviation", ""),
            team=team_abbr, injury=inj[0].get("status") if inj else None,
        ))
    return out


@dataclass
class GameLogRow:
    event_id: str
    date: str
    season: int
    opp: str
    home: bool
    result: str
    min: float
    pts: int
    reb: int
    ast: int
    stl: int
    blk: int
    tov: int
    fg3m: int
    fg3a: int
    fgm: int
    fga: int
    ftm: int
    fta: int


def _made_att(s: str) -> tuple[int, int]:
    try:
        a, b = s.split("-")
        return int(a), int(b)
    except ValueError:
        return 0, 0


def _parse_gamelog(data: dict, season: int) -> list[GameLogRow]:
    names = data.get("names") or []
    idx = {n: i for i, n in enumerate(names)}
    events = data.get("events") or {}
    rows: dict[str, GameLogRow] = {}
    for st in data.get("seasonTypes", []):
        dn = st.get("displayName", "")
        if "Regular Season" not in dn or "Play In" in dn:
            continue
        for cat in st.get("categories", []):
            for ev in cat.get("events", []):
                s = ev["stats"]
                meta = events.get(ev["eventId"], {})
                try:
                    mins = float(s[idx["minutes"]])
                except (ValueError, KeyError):
                    continue
                fgm, fga = _made_att(s[idx["fieldGoalsMade-fieldGoalsAttempted"]])
                tpm, tpa = _made_att(s[idx["threePointFieldGoalsMade-threePointFieldGoalsAttempted"]])
                ftm, fta = _made_att(s[idx["freeThrowsMade-freeThrowsAttempted"]])
                rows[ev["eventId"]] = GameLogRow(
                    event_id=ev["eventId"], date=meta.get("gameDate", ""), season=season,
                    opp=(meta.get("opponent") or {}).get("abbreviation", ""), home=meta.get("atVs") == "vs",
                    result=meta.get("gameResult", ""), min=mins,
                    pts=int(s[idx["points"]]), reb=int(s[idx["totalRebounds"]]), ast=int(s[idx["assists"]]),
                    stl=int(s[idx["steals"]]), blk=int(s[idx["blocks"]]), tov=int(s[idx["turnovers"]]),
                    fg3m=tpm, fg3a=tpa, fgm=fgm, fga=fga, ftm=ftm, fta=fta,
                )
    return sorted(rows.values(), key=lambda r: r.date, reverse=True)  # newest first


async def gamelog(athlete_id: str, season: int = CURRENT_SEASON) -> list[GameLogRow]:
    ttl = 1800 if season == CURRENT_SEASON else 7 * 86400
    params = {} if season == CURRENT_SEASON else {"season": season}
    try:
        data = await get_json(f"{ESPN_WEB}/athletes/{athlete_id}/gamelog", params, ttl=ttl)
    except Exception:
        return []
    return _parse_gamelog(data, season)


async def team_ppg(team_id: str) -> Optional[float]:
    try:
        data = await get_json(f"{ESPN_SITE}/teams/{team_id}/statistics", ttl=6 * 3600)
    except Exception:
        return None
    for cat in data.get("results", {}).get("stats", {}).get("categories", []):
        for s in cat.get("stats", []):
            if s.get("name") == "avgPoints":
                return float(s["value"])
    return None
