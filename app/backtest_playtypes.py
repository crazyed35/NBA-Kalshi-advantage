"""Does the play-style matchup (player's shot diet vs the defense's weak spots) improve on the team-level
opponent adjustment? Walk-forward test on Kalshi ladder rungs, same setup as backtest_dvp.

    python -m app.backtest_playtypes          # report
    python -m app.backtest_playtypes --fit    # save the chosen weight to playtypes.json

The weight is picked on 2025-26 and scored on 2026-27; tables and shot diets use only games before each date.
Also reports how stable "defense vs pick-and-roll-heavy offenses" is (first half of a season vs second half).
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import defaultdict

import numpy as np

from . import dvp as D
from . import playtypes as PT
from .backtest_dvp import _rows, _sf
from .backtest import LADDER
from .history import season_games
from .model import project

STATS = ("pts", "ast", "fg3m")
WEIGHTS = (0.0, 0.5, 1.0, 1.5, 2.0)
TEAM_SHRINK = 15.0


async def collect(season: int, prior_lines: dict):
    games = await season_games(season=season)
    team = D.DvPAccumulator({p.id: "ALL" for g in games for p in g.players})
    style = PT.StyleAccumulator()
    plog = defaultdict(list)
    samples = []    # (stat, mean, disp, actual, team_factor, style_adj)
    by_date = defaultdict(list)
    for g in games:
        by_date[g.date].append(g)
    for date in sorted(by_date):
        tsnap, ssnap = team.snapshot(TEAM_SHRINK), style.snapshot()
        for g in by_date[date]:
            for p in g.players:
                if p.min <= 0 or len(plog[p.id]) < 6:
                    continue
                defense = g.away if p.team == g.home else g.home
                if team.games[defense] < 3 or defense not in ssnap.def_factor:
                    continue
                cur, prior = _rows(reversed(plog[p.id])), _rows(reversed(prior_lines.get(p.id, [])))
                diet = PT.diet(PT.player_totals(list(plog[p.id]) + list(prior_lines.get(p.id, []))), ssnap)
                for s in STATS:
                    pr = project(s, cur, prior, None)
                    if pr is None or pr.mean < 0.5:
                        continue
                    samples.append((s, pr.mean, pr.dispersion, getattr(p, s), tsnap.factor(defense, "ALL", s),
                                    PT.style_adjust(ssnap, defense, diet, s)))
        for g in by_date[date]:
            team.add(g); style.add(g)
            for p in g.players:
                if p.min > 0:
                    plog[p.id].append(p)
    return samples, plog, games


class Expanded:
    def __init__(self, samples):
        rows = [(i, line) for i, s in enumerate(samples) for line in LADDER[s[0]]]
        idx = np.array([r[0] for r in rows]); line = np.array([r[1] for r in rows], dtype=float)
        col = lambda j: np.array([samples[i][j] for i in idx])
        stat, mu, disp, y, tf, sa = col(0), col(1).astype(float), col(2).astype(float), col(3).astype(float), col(4).astype(float), col(5).astype(float)
        p0 = _sf(mu * tf, disp, line)
        keep = (p0 >= 0.03) & (p0 <= 0.97)
        self.stat, self.mu, self.disp, self.line, self.tf, self.sa = stat[keep], mu[keep], disp[keep], line[keep], tf[keep], sa[keep]
        self.hit = (y[keep] >= self.line).astype(float)

    def brier(self, w, stat=None):
        m = np.ones(len(self.hit), bool) if stat is None else self.stat == stat
        p = _sf(self.mu[m] * self.tf[m] * self.sa[m] ** w, self.disp[m], self.line[m])
        return float(np.mean((p - self.hit[m]) ** 2)), int(m.sum())


def split_half_stability(games):
    """Correlation between first-half and second-half 'defense vs pick-and-roll teams' numbers."""
    games = sorted(games, key=lambda g: g.tip)
    h = len(games) // 2
    a, b = PT.build(games[:h], shrink=0), PT.build(games[h:], shrink=0)
    teams = [t for t in a.vs_pnr if t in b.vs_pnr]
    x = [a.vs_pnr[t]["raw"] for t in teams]; y = [b.vs_pnr[t]["raw"] for t in teams]
    out = {"vs_pnr": float(np.corrcoef(x, y)[0, 1])}
    out["pnr_rate"] = float(np.corrcoef([a.pnr_index[t] for t in teams], [b.pnr_index[t] for t in teams])[0, 1])
    for act, _, _ in PT.ACTIONS:
        out[f"{act} pts/shot allowed"] = float(np.corrcoef([a.actions_def[t][act]["pps"] for t in teams], [b.actions_def[t][act]["pps"] for t in teams])[0, 1])
        out[f"{act} freq allowed"] = float(np.corrcoef([a.actions_def[t][act]["freq"] for t in teams], [b.actions_def[t][act]["freq"] for t in teams])[0, 1])
        out[f"{act} freq (offense)"] = float(np.corrcoef([a.actions_off[t][act]["freq"] for t in teams], [b.actions_off[t][act]["freq"] for t in teams])[0, 1])
    for k in ("rim_p", "drv_p", "pu_p", "cs_p", "pb_p", "ast_rim", "ast_3"):
        out["allowed " + k] = float(np.corrcoef([a.factor(t, k) for t in teams], [b.factor(t, k) for t in teams])[0, 1])
    return out


async def run(do_fit: bool) -> None:
    tr_s, plog, g26 = await collect(2026, {})
    te_s, _, g27 = await collect(2027, plog)
    tr, te = Expanded(tr_s), Expanded(te_s)
    print(f"ladder rungs: train {len(tr.hit)}  test {len(te.hit)}")
    scores = {w: tr.brier(w)[0] for w in WEIGHTS}
    best = min(scores, key=scores.get)
    print("train Brier by weight:", {w: round(v, 5) for w, v in scores.items()}, "-> chosen", best)
    print("\nOut-of-sample Brier on 2026-27 (lower is better)")
    print(f"  {'stat':6}{'team only':>12}{'+ style':>12}   n")
    for s in STATS + (None,):
        b0, n = te.brier(0.0, s); b1, _ = te.brier(best, s)
        print(f"  {s or 'all':6}{b0:12.5f}{b1:12.5f}   {n}")
    print("\nSplit-half stability on 2025-26 (correlation of first-half vs second-half team numbers; 1 = stable, 0 = noise)")
    for k, v in split_half_stability(g26).items():
        print(f"  {k:22} {v:+.2f}")
    if do_fit:
        gain = te.brier(0.0)[0] - te.brier(best)[0]
        w = best if gain > 0 else 0.0
        with open(PT.PATH, "w") as fh:
            json.dump({"weight": w, "shrink": PT.SHRINK_GAMES, "test_brier_gain": round(gain, 6)}, fh, indent=2)
        print(f"saved {PT.PATH} (weight {w})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", action="store_true")
    asyncio.run(run(ap.parse_args().fit))


if __name__ == "__main__":
    main()
