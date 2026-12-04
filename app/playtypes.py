"""Play styles from ESPN play-by-play: how each defense handles each kind of shot, how much each offense
runs pick-and-roll-type actions, and how each player gets his shots.

ESPN doesn't tag pick-and-roll (only NBA.com's tracking data does, and it isn't reachable from here or from
Render). So the styles are proxies built from ESPN's shot labels (see history.SH_FIELDS):

  * Defense vs shot type: points allowed per possession on rim finishes (cuts/rolls/lobs), drives, self-created
    jumpers (pull-ups, step-backs, floaters...), spot-up jumpers and putbacks, plus assisted rim makes and
    assisted threes allowed, each relative to league average and shrunk toward it by games played.
  * Pick-and-roll rate (offense): guards' pull-ups and drives plus guard-to-big assisted rim finishes, per
    possession, relative to league. High = a ball-screen-heavy team.
  * Defense vs pick-and-roll teams: points per 100 possessions allowed to the more pick-and-roll-heavy half of
    offenses, compared with what those offenses and this defense usually score/allow.

For a player's projection, the style matchup compares his shot diet with the defense's weak spots: a pull-up
heavy guard against a defense that leaks pull-ups gets a boost, a spot-up shooter against the same defense
doesn't. Whether this is applied (and how strongly) is decided by `python -m app.backtest_playtypes`.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from dataclasses import dataclass, field

from .history import SH, HistGame

KINDS = ("rim", "drv", "pu", "cs", "pb")
KIND_LABEL = {"rim": "rim finishes (cuts, rolls, lobs)", "drv": "drives", "pu": "pull-ups & self-created jumpers",
              "cs": "spot-up jumpers", "pb": "putbacks"}
# defensive keys: points by shot kind, made threes by kind, assisted makes by type
DEF_KEYS = tuple(k + "_p" for k in KINDS) + ("pu3_m", "cs3_m", "ast_rim", "ast_3", "ast_oth", "pts")
SHRINK_GAMES = 15.0
PLAYER_PRIOR = 30.0          # pseudo-attempts pulling a player's shot diet toward league average
PATH = os.path.join(os.path.dirname(__file__), "playtypes.json")
# Actions (how a possession ends in a shot), for the Matchups tab. Proxies from ESPN labels; see history.SH_FIELDS.
ACTIONS = [("pnr", "Pick-and-roll ball handler", "guards' pull-ups and drives"),
           ("iso", "Isolation", "step-backs and long fadeaway / turnaround jumpers"),
           ("post", "Post-ups", "hooks and short turnaround / fadeaway shots"),
           ("cut", "Cuts", "layups and dunks ESPN labels as cuts"),
           ("spot", "Spot-up & off-screen jumpers", "catch-and-shoot jump shots"),
           ("tr", "Transition", "shots within 7 seconds of a defensive rebound or steal"),
           ("pb", "Putbacks", "putbacks and tip-ins")]
ACTION_PRIOR = 40.0          # pseudo-shots pulling a defense's points-per-shot toward league average
# Split-half reliability on 2025-26 (correlation of first-half vs second-half team numbers; backtest_playtypes):
# (defense points per shot allowed, defense frequency allowed, offense frequency)
ACTION_RELIABILITY = {"pnr": (0.39, 0.38, 0.85), "iso": (0.31, 0.40, 0.84), "post": (-0.26, 0.54, 0.76),
                      "cut": (0.47, 0.55, 0.78), "spot": (-0.21, 0.71, 0.82), "tr": (0.41, 0.58, 0.61),
                      "pb": (0.03, 0.12, 0.61)}


def trust(r: float) -> str:
    return "steady" if r >= 0.6 else "some signal" if r >= 0.3 else "mostly noise"


def _team_rows(g: HistGame, team: str):
    return [p for p in g.players if p.team == team and p.min > 0]


def _poss(rows) -> float:
    return sum(p.fga - p.oreb + p.tov + 0.44 * p.fta for p in rows)


def _sum_sh(rows) -> list[float]:
    out = [0.0] * len(SH)
    for p in rows:
        for i, v in enumerate(p.sh):
            out[i] += v
    return out


def _vals(rows) -> dict[str, float]:
    s = _sum_sh(rows)
    d = {k + "_p": s[SH[k + "_p"]] for k in KINDS}
    d["pu3_m"], d["cs3_m"] = s[SH["pu3_m"]], s[SH["cs3_m"]]
    d["ast_rim"], d["ast_3"] = s[SH["ast_rim"]], s[SH["ast_3"]]
    d["ast_oth"] = max(sum(p.ast for p in rows) - d["ast_rim"] - d["ast_3"], 0.0)
    d["pts"] = sum(p.pts for p in rows)
    d["pnr"] = sum(p.sh[SH["pu_a"]] + p.sh[SH["drv_a"]] for p in rows if p.pos[:1] == "G") + s[SH["roll"]]
    g = [p for p in rows if p.pos[:1] == "G" and p.sh]
    d["pnr_A"] = sum(p.sh[SH["pu_a"]] + p.sh[SH["drv_a"]] for p in g)
    d["pnr_P"] = sum(p.sh[SH["pu_p"]] + p.sh[SH["drv_p"]] for p in g)
    for act, src in (("iso", "iso"), ("post", "post"), ("cut", "cut"), ("spot", "cs"), ("tr", "tr"), ("pb", "pb")):
        if src + "_a" in SH:
            d[act + "_A"], d[act + "_P"] = s[SH[src + "_a"]], s[SH[src + "_p"]]
    return d


@dataclass
class StyleTable:
    def_factor: dict[str, dict[str, float]]       # defense -> key -> allowed / league (per possession, shrunk)
    def_per_game: dict[str, dict[str, float]]     # defense -> key -> allowed per game (raw)
    pnr_index: dict[str, float]                   # offense -> pick-and-roll rate / league
    vs_pnr: dict[str, dict]                       # defense -> {"diff": pts/100 vs expectation, "games": n}
    league_share: dict[str, dict[str, float]]     # stat -> category -> league share
    games: dict[str, int] = field(default_factory=dict)
    actions_def: dict = field(default_factory=dict)   # defense -> action -> {freq, pps, pps_lg}
    actions_off: dict = field(default_factory=dict)   # offense -> action -> {freq}

    def factor(self, defense: str, key: str) -> float:
        return self.def_factor.get(defense, {}).get(key, 1.0)


class StyleAccumulator:
    def __init__(self):
        self.allowed = defaultdict(lambda: defaultdict(float))    # defense -> key/"poss"
        self.offense = defaultdict(lambda: defaultdict(float))    # offense -> key/"poss"
        self.league = defaultdict(float)
        self.games = defaultdict(int)
        self.log = []          # (offense, defense, poss, pts)

    def add(self, g: HistGame) -> None:
        rows = {t: _team_rows(g, t) for t in (g.home, g.away)}
        if not all(any(p.sh for p in r) for r in rows.values()):
            return
        poss = (_poss(rows[g.home]) + _poss(rows[g.away])) / 2
        if poss <= 0:
            return
        for off, dfn in ((g.home, g.away), (g.away, g.home)):
            v = _vals(rows[off])
            a, o = self.allowed[dfn], self.offense[off]
            a["poss"] += poss; o["poss"] += poss; self.league["poss"] += poss
            for k, x in v.items():
                a[k] += x; o[k] += x; self.league[k] += x
            self.log.append((off, dfn, poss, v["pts"]))
        self.games[g.home] += 1; self.games[g.away] += 1

    def snapshot(self, shrink: float = SHRINK_GAMES) -> StyleTable:
        lp = self.league["poss"] or 1.0
        lg = {k: self.league[k] / lp for k in DEF_KEYS + ("pnr",)}
        def_factor, per_game = {}, {}
        for t, a in self.allowed.items():
            n = self.games[t]
            w = n / (n + shrink)
            def_factor[t] = {k: 1.0 + w * ((a[k] / a["poss"]) / lg[k] - 1.0) if lg[k] else 1.0 for k in DEF_KEYS}
            per_game[t] = {k: a[k] / n for k in DEF_KEYS} | {"poss": a["poss"] / n}
        pnr = {t: (o["pnr"] / o["poss"]) / lg["pnr"] if lg["pnr"] else 1.0 for t, o in self.offense.items()}
        # defense vs the pick-and-roll-heavy half of offenses, relative to expectation
        ortg = {t: 100 * o["pts"] / o["poss"] for t, o in self.offense.items()}
        drtg = {t: 100 * a["pts"] / a["poss"] for t, a in self.allowed.items()}
        lrtg = 100 * lg["pts"]
        med = sorted(pnr.values())[len(pnr) // 2] if pnr else 1.0
        acc = defaultdict(lambda: {"hi": [0.0, 0.0, 0], "lo": [0.0, 0.0, 0]})
        for off, dfn, poss, pts in self.log:
            resid = 100 * pts / poss - (ortg[off] + drtg[dfn] - lrtg)
            b = acc[dfn]["hi" if pnr.get(off, 1.0) >= med else "lo"]
            b[0] += resid * poss; b[1] += poss; b[2] += 1
        vs_pnr = {}
        for t, d in acc.items():
            hi, lo = d["hi"], d["lo"]
            if hi[2] and lo[2]:
                raw = hi[0] / hi[1] - lo[0] / lo[1]
                n = min(hi[2], lo[2])
                vs_pnr[t] = {"diff": raw * n / (n + 10.0), "raw": raw, "games_hi": hi[2], "games_lo": lo[2]}
        L = self.league
        fg = sum(L[k + "_p"] for k in KINDS) or 1.0
        ast = (L["ast_rim"] + L["ast_3"] + L["ast_oth"]) or 1.0
        th = (L["pu3_m"] + L["cs3_m"]) or 1.0
        share = {"pts": {k + "_p": L[k + "_p"] / fg for k in KINDS},
                 "ast": {k: L[k] / ast for k in ("ast_rim", "ast_3", "ast_oth")},
                 "fg3m": {"pu3_m": L["pu3_m"] / th, "cs3_m": L["cs3_m"] / th}}
        act_def, act_off = {}, {}
        for act, _, _ in ACTIONS:
            la, lpts = self.league.get(act + "_A", 0.0), self.league.get(act + "_P", 0.0)
            lg_pps = lpts / la if la else 0.0
            for t, a in self.allowed.items():
                A, P = a.get(act + "_A", 0.0), a.get(act + "_P", 0.0)
                act_def.setdefault(t, {})[act] = {"freq": 100 * A / a["poss"], "pps": (P + lg_pps * ACTION_PRIOR) / (A + ACTION_PRIOR),
                                                  "pps_raw": P / A if A else None, "shots": A, "pps_lg": lg_pps,
                                                  "freq_lg": 100 * la / lp}
            for t, o in self.offense.items():
                act_off.setdefault(t, {})[act] = {"freq": 100 * o.get(act + "_A", 0.0) / o["poss"]}
        return StyleTable(def_factor, per_game, pnr, vs_pnr, share, dict(self.games), act_def, act_off)


def player_totals(lines) -> dict[str, float]:
    """Season totals of a player's shot styles and the box stats needed for his shot diet."""
    t = defaultdict(float)
    for p in lines:
        if not p.sh or p.min <= 0:
            continue
        for k, i in SH.items():
            t[k] += p.sh[i]
        t["ast"] += p.ast; t["pts"] += p.pts; t["ftm"] += p.ftm; t["games"] += 1
    return t


def diet(t: dict, table: StyleTable) -> dict[str, dict[str, float]]:
    """Player's shares by category for pts / ast / fg3m, shrunk toward league shares."""
    out = {}
    fga = sum(t.get(k + "_a", 0) for k in KINDS)
    fgp = sum(t.get(k + "_p", 0) for k in KINDS)
    w = fga / (fga + PLAYER_PRIOR)
    out["pts"] = {k: w * (t.get(k, 0) / fgp if fgp else 0) + (1 - w) * s for k, s in table.league_share["pts"].items()}
    ast_o = max(t.get("ast", 0) - t.get("ast_rim", 0) - t.get("ast_3", 0), 0)
    ast_t = t.get("ast_rim", 0) + t.get("ast_3", 0) + ast_o
    wa = ast_t / (ast_t + PLAYER_PRIOR)
    vals = {"ast_rim": t.get("ast_rim", 0), "ast_3": t.get("ast_3", 0), "ast_oth": ast_o}
    out["ast"] = {k: wa * (vals[k] / ast_t if ast_t else 0) + (1 - wa) * s for k, s in table.league_share["ast"].items()}
    t3 = t.get("pu3_a", 0) + t.get("cs3_a", 0)
    m3 = t.get("pu3_m", 0) + t.get("cs3_m", 0)
    w3 = t3 / (t3 + PLAYER_PRIOR)
    v3 = {"pu3_m": t.get("pu3_m", 0), "cs3_m": t.get("cs3_m", 0)}
    out["fg3m"] = {k: w3 * (v3[k] / m3 if m3 else 0) + (1 - w3) * s for k, s in table.league_share["fg3m"].items()}
    out["_ft_frac"] = {"x": t.get("ftm", 0) / t["pts"] if t.get("pts") else 0.15}
    return out


def style_adjust(table: StyleTable, defense: str, d: dict, stat: str) -> float:
    """How much better/worse this player's shot diet fits this defense than a league-average diet would.
    1.0 = no difference beyond the team-level opponent adjustment."""
    if stat not in ("pts", "ast", "fg3m") or defense not in table.def_factor:
        return 1.0
    mine = sum(s * table.factor(defense, k) for k, s in d[stat].items())
    avg = sum(s * table.factor(defense, k) for k, s in table.league_share[stat].items())
    adj = mine / avg if avg else 1.0
    if stat == "pts":           # free throws aren't split by shot type
        ft = d["_ft_frac"]["x"]
        adj = (1 - ft) * adj + ft
    return adj


def load_config() -> dict:
    try:
        with open(PATH) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"weight": 0.0, "shrink": SHRINK_GAMES}


def build(games: list[HistGame], shrink: float = SHRINK_GAMES) -> StyleTable:
    acc = StyleAccumulator()
    for g in games:
        acc.add(g)
    return acc.snapshot(shrink)


def _ranks(values: dict[str, float], high_first: bool = True) -> dict[str, int]:
    order = sorted(values, key=lambda t: -values[t] if high_first else values[t])
    return {t: i for i, t in enumerate(order, 1)}


def action_meta() -> list[dict]:
    return [{"key": k, "label": l, "how": h, "trust_pps": trust(ACTION_RELIABILITY[k][0]),
             "trust_off": trust(ACTION_RELIABILITY[k][2])} for k, l, h in ACTIONS]


def team_report(table: StyleTable) -> dict:
    """Per-team summary for the Matchups tab: shot types allowed (per game and rank), pick-and-roll rate,
    and defense vs pick-and-roll-heavy offenses. Rank 1 = allows the most / runs the most."""
    teams = sorted(table.def_factor)
    ranks = {k: _ranks({t: table.factor(t, k) for t in teams}) for k in DEF_KEYS}
    pnr_rank = _ranks({t: table.pnr_index.get(t, 1.0) for t in teams})
    vs_rank = _ranks({t: table.vs_pnr.get(t, {}).get("diff", 0.0) for t in teams})
    act_pps_rank = {a: _ranks({t: table.actions_def[t][a]["pps"] for t in teams if t in table.actions_def}) for a, _, _ in ACTIONS}
    act_freq_rank = {a: _ranks({t: table.actions_def[t][a]["freq"] for t in teams if t in table.actions_def}) for a, _, _ in ACTIONS}
    act_off_rank = {a: _ranks({t: table.actions_off.get(t, {}).get(a, {}).get("freq", 0.0) for t in teams}) for a, _, _ in ACTIONS}
    out = {}
    for t in teams:
        pg = table.def_per_game[t]
        out[t] = {
            "games": table.games.get(t, 0),
            "allowed": {k: {"per_game": round(pg[k], 1), "vs_avg": round(table.factor(t, k) - 1, 3), "rank": ranks[k][t]}
                        for k in DEF_KEYS},
            "pnr_rate": round(table.pnr_index.get(t, 1.0) - 1, 3), "pnr_rank": pnr_rank.get(t),
            "vs_pnr": ({"diff": round(table.vs_pnr[t]["diff"], 1), "rank": vs_rank[t],
                        "games": table.vs_pnr[t]["games_hi"]} if t in table.vs_pnr else None),
            "actions": {act: {"freq": round(table.actions_def[t][act]["freq"], 1),
                              "freq_rank": act_freq_rank[act].get(t),
                              "pps": round(table.actions_def[t][act]["pps"], 3),
                              "pps_vs": round(table.actions_def[t][act]["pps"] / table.actions_def[t][act]["pps_lg"] - 1, 3)
                                        if table.actions_def[t][act]["pps_lg"] else 0.0,
                              "pps_rank": act_pps_rank[act].get(t),
                              "off_freq": round(table.actions_off.get(t, {}).get(act, {}).get("freq", 0.0), 1),
                              "off_rank": act_off_rank[act].get(t),
                              "trust_pps": trust(ACTION_RELIABILITY[act][0]), "trust_freq": trust(ACTION_RELIABILITY[act][1])}
                        for act, _, _ in ACTIONS} if t in table.actions_def else {},
        }
    return out
