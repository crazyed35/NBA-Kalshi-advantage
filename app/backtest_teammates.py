"""Fit and test the teammate-absence (usage redistribution) adjustment for props.

    python -m app.backtest_teammates          # report
    python -m app.backtest_teammates --fit    # save teammates.json

Fits beta per stat on 2025-26 box scores, evaluates on 2026-27 Kalshi-style ladder rungs. Who sat is taken from
the box score (a stand-in for the final injury report).
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import defaultdict
from types import SimpleNamespace

import numpy as np

from . import teammates as T
from .backtest import LADDER
from .history import season_games
from .model import GameContext, prob_at_least, project

STATS = T.BASE_STATS


def _rows(lines):
    return [SimpleNamespace(min=p.min, pts=p.pts, reb=p.reb, ast=p.ast, fg3m=p.fg3m) for p in lines]


async def collect(season: int, prior_lines: dict) -> tuple[list, dict]:
    games = await season_games(season=season)
    by_team = defaultdict(list)
    plog = defaultdict(list)            # pid -> PlayerLine list in date order (this season)
    out = []
    for g in games:
        for team in (g.home, g.away):
            tg = by_team[team]
            if len(tg) >= 8:
                shares = T.team_shares(tg, team)
                played_now = {p.id for p in g.players if p.team == team and p.min > 0}
                rotation = {pid for pid, sh in shares.items() if sh["pts"] > 0.02}
                tonight = {pid: (1.0 if pid in played_now else 0.0) for pid in rotation | played_now}
                for p in g.players:
                    if p.team != team or p.min <= 0 or len(plog[p.id]) < 6:
                        continue
                    cur = _rows(reversed(plog[p.id]))
                    prior = _rows(reversed(prior_lines.get(p.id, [])))
                    delta, _ = T.missing_delta(p.id, team, tg, tonight, shares)
                    for s in STATS:
                        pr = project(s, cur, prior, None)
                        if pr is None or pr.mean < 0.5:
                            continue
                        out.append((s, pr.mean, pr.dispersion, getattr(p, s), delta[s]))
            # update after evaluating (walk-forward)
        for team in (g.home, g.away):
            by_team[team].append(g)
        for p in g.players:
            if p.min > 0:
                plog[p.id].append(p)
    return out, plog


def fit_beta(rows) -> dict[str, float]:
    beta = {}
    for s in STATS:
        r = [x for x in rows if x[0] == s]
        mu = np.array([x[1] for x in r]); y = np.array([x[3] for x in r]); d = np.clip([x[4] for x in r], -0.5, 0.6)
        xx = np.where(d >= 0, d / (1 - d), d) * mu
        beta[s] = float(np.sum(xx * (y - mu)) / np.sum(xx * xx))
    return beta


def brier(rows, beta) -> dict[str, tuple[float, float, int]]:
    res = {}
    for s in STATS:
        b0, b1, n = 0.0, 0.0, 0
        for st, mu, disp, y, d in rows:
            if st != s:
                continue
            mu1 = mu * T.multiplier(d, beta[s])
            for k in LADDER[s]:
                p0 = prob_at_least(mu, disp, k)
                if not 0.03 <= p0 <= 0.97:
                    continue
                p1 = prob_at_least(mu1, disp, k)
                o = float(y >= k)
                b0 += (p0 - o) ** 2; b1 += (p1 - o) ** 2; n += 1
        res[s] = (b0 / n, b1 / n, n)
    return res


async def run(do_fit: bool) -> None:
    train, plog_prev = await collect(2026, {})
    test, _ = await collect(2027, plog_prev)
    beta = fit_beta(train)
    print(f"player-stat samples: train {len(train)}  test {len(test)}")
    big = [x for x in test if x[4] > 0.10]
    print(f"test samples with >10% of the stat missing: {len(big)}")
    print("\nbeta (share of proportional redistribution the player actually absorbs), fit on 2025-26:")
    for s in STATS:
        print(f"  {s:5} {beta[s]:.2f}")
    print("\nOut-of-sample Brier on 2026-27 ladder rungs:   without   with adj   (all)  |  games with >10% missing")
    allb, bigb = brier(test, beta), brier(big, beta)
    for s in STATS:
        a, b = allb[s], bigb[s]
        print(f"  {s:5} {a[0]:.4f}  {a[1]:.4f}  (n={a[2]})  |  {b[0]:.4f}  {b[1]:.4f}  (n={b[2]})")
    if do_fit:
        with open(T.PATH, "w") as fh:
            json.dump({s: round(v, 3) for s, v in beta.items()}, fh, indent=2)
        print(f"\nSaved {T.PATH}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", action="store_true")
    asyncio.run(run(ap.parse_args().fit))


if __name__ == "__main__":
    main()
