"""Defense vs. Position (DvP), computed from ESPN box scores.

For each defense and opponent position: points / rebounds / assists / threes allowed per opponent-possession
played at that position, relative to the league rate for that position, shrunk toward 1.0 by games played.
Measuring per possession (not per game) removes pace, so a fast team doesn't look like a soft defense.

Positions: ESPN only labels G / F / C. The 5-position version splits guards into PG/SG by assist rate and
forwards into SF/PF by rebound rate (relative to the median at their ESPN position), which is roughly how DvP
sites assign roles.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .history import HistGame

STATS = ("pts", "reb", "ast", "fg3m")
SHRINK_GAMES = 15.0


def assign_positions(games: list[HistGame], five: bool = True) -> dict[str, str]:
    """player id -> position label from season box scores (latest ESPN position; role split if `five`)."""
    pos, mins, ast, reb = {}, defaultdict(float), defaultdict(float), defaultdict(float)
    for g in games:
        for p in g.players:
            if p.min <= 0:
                continue
            if p.pos:
                pos[p.id] = p.pos
            mins[p.id] += p.min; ast[p.id] += p.ast; reb[p.id] += p.reb
    if not five:
        return pos
    out = dict(pos)
    for base, metric, hi, lo in (("G", ast, "PG", "SG"), ("F", reb, "PF", "SF")):
        ids = [i for i, ps in pos.items() if ps == base and mins[i] >= 60]
        rates = sorted(metric[i] / mins[i] for i in ids)
        med = rates[len(rates) // 2] if rates else 0
        for i, ps in pos.items():
            if ps == base:
                r = metric[i] / mins[i] if mins[i] else 0
                out[i] = hi if r >= med else lo
    return out


@dataclass
class DvP:
    factors: dict[str, dict[str, dict[str, float]]]   # defense -> position -> stat -> multiplier
    games: dict[str, int]

    def factor(self, defense: str, position: str, stat: str) -> float:
        return self.factors.get(defense, {}).get(position, {}).get(stat, 1.0)


class DvPAccumulator:
    """Incremental DvP so walk-forward backtests don't recompute from scratch every day."""

    def __init__(self, positions: dict[str, str]):
        self.positions = positions
        self.allowed = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))  # def -> pos -> stat/"poss"
        self.league = defaultdict(lambda: defaultdict(float))
        self.games = defaultdict(int)

    def add(self, g: HistGame) -> None:
        tot = {}
        for t in (g.home, g.away):
            ps = [p for p in g.players if p.team == t]
            tot[t] = (sum(p.fga - p.oreb + p.tov + 0.44 * p.fta for p in ps), sum(p.min for p in ps))
        poss = (tot[g.home][0] + tot[g.away][0]) / 2
        game_min = max(48.0, (tot[g.home][1] + tot[g.away][1]) / 10)
        if poss <= 0:
            return
        poss_per_min = poss / game_min
        for p in g.players:
            if p.min <= 0:
                continue
            defense = g.away if p.team == g.home else g.home
            pos = self.positions.get(p.id)
            if not pos:
                continue
            exp = p.min * poss_per_min          # possessions this player was on the floor (approx.)
            a, l = self.allowed[defense][pos], self.league[pos]
            a["poss"] += exp; l["poss"] += exp
            for s in STATS:
                v = getattr(p, s)
                a[s] += v; l[s] += v
        self.games[g.home] += 1; self.games[g.away] += 1

    def snapshot(self, shrink: float = SHRINK_GAMES) -> DvP:
        lg = {pos: {s: d[s] / d["poss"] for s in STATS} for pos, d in self.league.items() if d["poss"] > 0}
        out = {}
        for defense, by_pos in self.allowed.items():
            n = self.games[defense]
            w = n / (n + shrink)
            out[defense] = {}
            for pos, d in by_pos.items():
                if d["poss"] <= 0 or pos not in lg:
                    continue
                out[defense][pos] = {s: 1.0 + w * ((d[s] / d["poss"]) / lg[pos][s] - 1.0) if lg[pos][s] else 1.0
                                     for s in STATS}
        return DvP(out, dict(self.games))


def build(games: list[HistGame], five: bool = True, positions: dict[str, str] | None = None) -> DvP:
    acc = DvPAccumulator(positions or assign_positions(games, five))
    for g in games:
        acc.add(g)
    return acc.snapshot()


# ----------------------------------------------------------------- live use
import json as _json
import os as _os

CONFIG_PATH = _os.path.join(_os.path.dirname(__file__), "dvp.json")


def load_config() -> dict:
    """Which opponent adjustment won the backtest (see backtest_dvp). Default: 5-position DvP at half weight."""
    try:
        with open(CONFIG_PATH) as fh:
            return _json.load(fh)
    except (OSError, ValueError):
        return {"variant": "dvp5", "weight": 0.5, "shrink": SHRINK_GAMES}


@dataclass
class LiveDvP:
    table: DvP
    positions: dict[str, str]
    ranks: dict          # (defense, position, stat) -> rank, 1 = allows the most
    config: dict
    acc: "DvPAccumulator | None" = None

    def per_game(self, defense: str) -> dict:
        """position -> stat -> {per_game (raw, what that position put up per game vs this defense), rank, vs_avg}."""
        if self.acc is None:
            return {}
        n = self.acc.games.get(defense, 0) or 1
        out = {}
        for pos, d in self.acc.allowed.get(defense, {}).items():
            out[pos] = {s: {"per_game": round(d[s] / n, 1), "rank": self.ranks.get((defense, pos, s)),
                            "vs_avg": round(self.table.factor(defense, pos, s) - 1, 3)} for s in STATS}
        return out

    def position_of(self, pid: str, espn_pos: str = "") -> str:
        p = self.positions.get(pid)
        if p:
            return p
        return {"G": "SG", "F": "SF", "C": "C"}.get(espn_pos[:1], "") if self.config["variant"] == "dvp5" else espn_pos[:1]

    def matchup(self, defense: str, pos: str) -> dict[str, float]:
        w = self.config["weight"]
        return {s: 1.0 + w * (self.table.factor(defense, pos, s) - 1.0) for s in STATS}

    def describe(self, defense: str, pos: str) -> dict:
        return {s: {"factor": round(self.table.factor(defense, pos, s), 3), "rank": self.ranks.get((defense, pos, s))}
                for s in STATS}


def build_live(cur_games: list[HistGame], prior_games: list[HistGame]) -> LiveDvP:
    cfg = load_config()
    five = cfg.get("variant") != "dvp3"
    positions = assign_positions(list(prior_games) + list(cur_games), five)
    acc = DvPAccumulator(positions)
    for g in cur_games:
        acc.add(g)
    table = acc.snapshot(cfg.get("shrink", SHRINK_GAMES))
    ranks = {}
    pos_set = {p for d in table.factors.values() for p in d}
    for pos in pos_set:
        for s in STATS:
            order = sorted((t for t in table.factors if pos in table.factors[t]), key=lambda t: -table.factors[t][pos][s])
            for i, t in enumerate(order, 1):
                ranks[(t, pos, s)] = i
    return LiveDvP(table, positions, ranks, cfg, acc)
