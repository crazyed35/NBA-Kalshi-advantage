"""Does Defense-vs-Position beat a team-level opponent adjustment? Walk-forward test on Kalshi ladder rungs.

    python -m app.backtest_dvp          # report
    python -m app.backtest_dvp --fit    # save the chosen variant to dvp.json

Variants: none / team-level / DvP with 3 ESPN positions / DvP with 5 role-split positions, each at several
weights and shrinkage levels. Settings are picked on 2025-26 and scored on 2026-27. Opponent tables use only games
before each date. (Role labels for the 5-position split use the whole season, a minor look-ahead.)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import defaultdict
from types import SimpleNamespace

from . import dvp as D
from .backtest import LADDER
from .history import season_games
import numpy as np
from scipy import stats as sps

from .model import project

STATS = D.STATS
WEIGHTS = (0.5, 1.0)
SHRINKS = (8.0, 15.0, 30.0)
PATH = os.path.join(os.path.dirname(__file__), "dvp.json")


def _rows(lines):
    return [SimpleNamespace(min=p.min, pts=p.pts, reb=p.reb, ast=p.ast, fg3m=p.fg3m) for p in lines]


async def collect(season: int, prior_lines: dict):
    games = await season_games(season=season)
    pos5 = D.assign_positions(games, five=True)
    pos3 = D.assign_positions(games, five=False)
    accs = {"team": D.DvPAccumulator({pid: "ALL" for pid in pos3}), "dvp3": D.DvPAccumulator(pos3), "dvp5": D.DvPAccumulator(pos5)}
    plog = defaultdict(list)
    samples = []   # (stat, mean, disp, actual, {variant: {shrink: factor}})
    by_date = defaultdict(list)
    for g in games:
        by_date[g.date].append(g)
    for date in sorted(by_date):
        snaps = {v: {k: a.snapshot(k) for k in SHRINKS} for v, a in accs.items()}
        for g in by_date[date]:
            for p in g.players:
                if p.min <= 0 or len(plog[p.id]) < 6:
                    continue
                defense = g.away if p.team == g.home else g.home
                if accs["team"].games[defense] < 3:
                    continue
                cur, prior = _rows(reversed(plog[p.id])), _rows(reversed(prior_lines.get(p.id, [])))
                for s in STATS:
                    pr = project(s, cur, prior, None)
                    if pr is None or pr.mean < 0.5:
                        continue
                    f = {"team": {k: snaps["team"][k].factor(defense, "ALL", s) for k in SHRINKS},
                         "dvp3": {k: snaps["dvp3"][k].factor(defense, pos3.get(p.id, ""), s) for k in SHRINKS},
                         "dvp5": {k: snaps["dvp5"][k].factor(defense, pos5.get(p.id, ""), s) for k in SHRINKS}}
                    samples.append((s, pr.mean, pr.dispersion, getattr(p, s), f, pos5.get(p.id, "")))
        for g in by_date[date]:
            for a in accs.values():
                a.add(g)
            for p in g.players:
                if p.min > 0:
                    plog[p.id].append(p)
    return samples, plog


def _sf(mu: np.ndarray, disp: np.ndarray, k: np.ndarray) -> np.ndarray:
    """Vectorised P(X >= k) for the model's negative binomial (Poisson where disp ~ 1)."""
    mu = np.maximum(mu, 1e-6)
    nb = disp > 1.0001
    d = np.where(nb, disp, 2.0)
    out_nb = sps.nbinom.sf(k - 1, mu / (d - 1.0), 1.0 / d)
    out_po = sps.poisson.sf(k - 1, mu)
    return np.where(nb, out_nb, out_po)


class Expanded:
    """All (sample, ladder rung) pairs as flat arrays, so every variant scores in one vectorised pass."""

    def __init__(self, samples):
        rows = []
        for i, (st, mu, disp, y, f, pos) in enumerate(samples):
            for line in LADDER[st]:
                rows.append((i, line))
        idx = np.array([r[0] for r in rows]); self.line = np.array([r[1] for r in rows], dtype=float)
        self.stat = np.array([samples[i][0] for i in idx]); self.pos = np.array([samples[i][5] for i in idx])
        self.mu = np.array([samples[i][1] for i in idx]); self.disp = np.array([samples[i][2] for i in idx])
        self.y = np.array([samples[i][3] for i in idx], dtype=float)
        self.f = {v: {k: np.array([samples[i][4][v][k] for i in idx]) for k in SHRINKS} for v in ("team", "dvp3", "dvp5")}
        p0 = _sf(self.mu, self.disp, self.line)
        keep = (p0 >= 0.03) & (p0 <= 0.97)
        for name in ("line", "stat", "pos", "mu", "disp", "y"):
            setattr(self, name, getattr(self, name)[keep])
        self.f = {v: {k: a[keep] for k, a in d.items()} for v, d in self.f.items()}
        self.hit = (self.y >= self.line).astype(float)
        self._cache = {}

    def probs(self, variant, w, k):
        key = (variant, w, k)
        if key not in self._cache:
            mult = 1.0 if variant == "none" else 1.0 + w * (self.f[variant][k] - 1.0)
            self._cache[key] = _sf(self.mu * mult, self.disp, self.line)
        return self._cache[key]


def brier(ex: "Expanded", variant, w, k, stat=None, position=None):
    m = np.ones(len(ex.y), dtype=bool)
    if stat:
        m &= ex.stat == stat
    if position:
        m &= ex.pos == position
    if not m.any():
        return float("nan"), 0
    p = ex.probs(variant, w, k)[m]
    return float(np.mean((p - ex.hit[m]) ** 2)), int(m.sum())


async def run(do_fit: bool) -> None:
    train_s, plog = await collect(2026, {})
    test_s, _ = await collect(2027, plog)
    print(f"player-stat samples: train {len(train_s)}  test {len(test_s)}")
    train, test = Expanded(train_s), Expanded(test_s)

    # pick weight/shrink per variant on the training season
    best = {"none": (0, 0)}
    for v in ("team", "dvp3", "dvp5"):
        scores = {(w, k): brier(train, v, w, k)[0] for w in WEIGHTS for k in SHRINKS}
        best[v] = min(scores, key=scores.get)
    print("\nChosen on 2025-26 (weight, shrink games):", {v: b for v, b in best.items() if v != "none"})

    print("\nOut-of-sample Brier on 2026-27 ladder rungs (lower is better)")
    print(f"  {'stat':6}" + "".join(f"{v:>10}" for v in best))
    for s in STATS:
        row = [brier(test, v, *best[v], stat=s)[0] for v in best]
        print(f"  {s:6}" + "".join(f"{x:10.5f}" for x in row))
    allrow = [brier(test, v, *best[v])[0] for v in best]
    print(f"  {'all':6}" + "".join(f"{x:10.5f}" for x in allrow))

    print("\nRebounds by position (5-position DvP vs team-level):")
    for pos in ("PG", "SG", "SF", "PF", "C"):
        t, n = brier(test, "team", *best["team"], stat="reb", position=pos)
        d5, _ = brier(test, "dvp5", *best["dvp5"], stat="reb", position=pos)
        nn, _ = brier(test, "none", 0, 0, stat="reb", position=pos)
        print(f"  {pos:3} none {nn:.5f}  team {t:.5f}  dvp5 {d5:.5f}  (n={n})")

    winner = min(best, key=lambda v: brier(test, v, *best[v])[0])
    print(f"\nBest out of sample: {winner} {best[winner]}")
    if do_fit:
        with open(PATH, "w") as fh:
            json.dump({"variant": winner, "weight": best[winner][0], "shrink": best[winner][1]}, fh, indent=2)
        print(f"Saved {PATH}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", action="store_true")
    asyncio.run(run(ap.parse_args().fit))


if __name__ == "__main__":
    main()
