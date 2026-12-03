"""Tonight's expected / confirmed starting lineups and play probabilities, from RotoWire's public NBA lineups page.

RotoWire updates this through the day (faster than ESPN's injury statuses) and gives each listed player a
chance of playing (0 / 25 / 50 / 75 / 100%). We use it two ways:
  * availability: for players RotoWire lists, its play probability replaces the ESPN status mapping;
  * notes: "confirmed starter", "not in the expected lineup", and status changes RotoWire has but ESPN doesn't.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Optional

from .http import client
from . import cache
from .names import norm

URL = "https://www.rotowire.com/basketball/nba-lineups.php"
# RotoWire team codes that differ from ESPN's
TO_ESPN = {"WAS": "WSH", "UTA": "UTAH", "NOP": "NO", "NYK": "NY", "GSW": "GS", "SAS": "SA", "PHO": "PHX"}


@dataclass
class LineupPlayer:
    name: str
    team: str            # ESPN code
    pos: str
    play_pct: int        # RotoWire's chance of playing, 0-100
    starter: bool        # in the listed starting five
    status: str          # "", "Out", "Ques", "Prob", "Doubt", "GTD", ...
    confirmed: bool      # the team's lineup is confirmed, not just expected


_LINEUP = re.compile(r'class="lineup is-nba".*?(?=class="lineup is-nba"|\Z)', re.S)
_ABBR = re.compile(r'lineup__abbr">(\w+)<')
_LIST = re.compile(r'<ul class="lineup__list is-(visit|home)">(.*?)</ul>', re.S)
_STATUS = re.compile(r'lineup__status is-(\w+)')
_PLAYER = re.compile(r'<li class="lineup__player is-pct-play-(\d+)[^"]*"[^>]*>\s*<div class="lineup__pos"[^>]*>(\w*)</div>\s*'
                     r'<a title="([^"]+)"[^>]*>.*?</a>(.*?)</li>', re.S)
_INJ = re.compile(r'lineup__inj">([^<]+)<')


def parse(page: str) -> dict[str, dict[str, LineupPlayer]]:
    """ESPN team code -> normalised player name -> LineupPlayer."""
    out: dict[str, dict[str, LineupPlayer]] = {}
    for block in _LINEUP.findall(page):
        abbrs = _ABBR.findall(block)
        if len(abbrs) < 2:
            continue
        teams = {"visit": TO_ESPN.get(abbrs[0], abbrs[0]), "home": TO_ESPN.get(abbrs[1], abbrs[1])}
        for side, body in _LIST.findall(block):
            team = teams[side]
            st = _STATUS.search(body)
            confirmed = bool(st and st.group(1) == "confirmed")
            may_not = body.find("MAY NOT PLAY")
            d = out.setdefault(team, {})
            for m in _PLAYER.finditer(body):
                pct, pos, name, rest = int(m.group(1)), m.group(2), html.unescape(m.group(3)), m.group(4)
                inj = _INJ.search(rest)
                d[norm(name)] = LineupPlayer(name=name, team=team, pos=pos, play_pct=pct,
                                             starter=may_not < 0 or m.start() < may_not,
                                             status=inj.group(1).strip() if inj else "", confirmed=confirmed)
    return out


async def fetch() -> dict[str, dict[str, LineupPlayer]]:
    key = "rotowire-lineups"
    hit = cache.get(key, 300)
    if hit is not None:
        page = hit
    else:
        try:
            r = await client().get(URL, headers={"Accept": "text/html"})
            r.raise_for_status()
            page = r.text
        except Exception:
            return {}
        cache.put(key, page, size=len(page))
    return parse(page)


def lookup(lineups: dict, team: str, name: str) -> Optional[LineupPlayer]:
    return (lineups.get(team) or {}).get(norm(name))
