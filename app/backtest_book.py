"""How much should the fair price lean on DraftKings' prop lines vs. the model? Walk-forward on this season.

For every finished 2026-27 game, take DraftKings' opening over/under (ESPN odds API; after tip-off the
"current" prices are in-game and milestone ladders are gone) and the model's projection from earlier games only.
"DK" rescales the model's distribution so it matches DraftKings at their line, then reads every Kalshi ladder
rung off it. Opening lines are less sharp than the pregame lines the live site uses.

    python -m app.backtest_book          # report
    python -m app.backtest_book --fit    # save the chosen weight to book.json

The weight is picked on the first half of the season's dates and scored on the second half. The model here
has no game context (no Vegas total, pace, matchup or teammate absences), so the live model is somewhat
better than this version.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import defaultdict
from types import SimpleNamespace

import numpy as np

from . import calibration, sportsbook
from .backtest import LADDER
from .history import season_games
from .model import project

STATS = ["pts", "reb", "ast", "fg3m", "pra", "pr", "pa", "ra"]
WEIGHTS = [0.0, 0.25, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
PATH = os.path.join(os.path.dirname(__file__), "book.json")


def _rows(lines):
    return [SimpleNamespace(min=p.min, pts=p.pts, reb=p.reb, ast=p.ast, fg3m=p.fg3m) for p in lines]


async def collect():
    prior_games = await season_games(season=2026)
    games = await season_games(season=2027)
    prior = defaultdict(list)
    for g in prior_games:
        for p in g.players:
            if p.min > 0:
                prior[p.id].append(p)
    sem = asyncio.Semaphore(6)

    async def book(g):
        async with sem:
            return await sportsbook.event_props(g.id, finished=True)

    books = await asyncio.gather(*(book(g) for g in games))
    print(f"games {len(games)}, with DraftKings props {sum(1 for b in books if b)}")
    plog = defaultdict(list)
    rows = []   # date, stat, model p, book p, hit
    for g, bk in zip(games, books):
        for p in g.players:
            if p.min <= 0 or len(plog[p.id]) < 5 or p.id not in bk:
                continue
            cur, pr = _rows(reversed(plog[p.id])), _rows(reversed(prior.get(p.id, [])))
            for s in STATS:
                bl = bk[p.id].get(s)
                if not bl:
                    continue
                proj = project(s, cur, pr, None)
                if proj is None:
                    continue
                actual = getattr(p, s) if s in ("pts", "reb", "ast", "fg3m") else (
                    {"pra": p.pts + p.reb + p.ast, "pr": p.pts + p.reb, "pa": p.pts + p.ast, "ra": p.reb + p.ast}[s])
                if bl.p_over is None:
                    continue
                am = sportsbook.anchored_mean(proj.mean, proj.dispersion, bl.line, bl.p_over)
                for k in LADDER[s]:
                    m = proj.prob_at_least(k, calibrated=False)
                    b = sportsbook.sf(am, proj.dispersion, k)
                    if not 0.03 <= b <= 0.97:
                        continue
                    rows.append((g.date.toordinal(), s, m, b, int(actual >= k)))
        for p in g.players:
            if p.min > 0:
                plog[p.id].append(p)
    return rows


def _brier(p, y):
    return float(np.mean((p - y) ** 2))


async def run(do_fit: bool) -> None:
    rows = await collect()
    if not rows:
        print("no rows")
        return
    d = np.array([r[0] for r in rows]); st = np.array([r[1] for r in rows])
    m = np.array([r[2] for r in rows]); b = np.array([r[3] for r in rows]); y = np.array([r[4] for r in rows], float)
    cut = np.median(d)
    tr, te = d < cut, d >= cut
    print(f"rungs: {len(rows)} (train {tr.sum()}, test {te.sum()})")
    scores = {w: _brier(w * b[tr] + (1 - w) * m[tr], y[tr]) for w in WEIGHTS}
    best = min(scores, key=scores.get)
    print("train Brier by DraftKings weight:", {w: round(s, 5) for w, s in scores.items()})
    print(f"chosen weight: {best}")
    print(f"\nTest (second half), Brier, lower is better\n  {'stat':5} {'n':>6} {'model':>8} {'DK':>8} {'blend':>8}")
    for s in STATS + [None]:
        k = te & ((st == s) if s else True)
        if k.sum() < 50:
            continue
        print(f"  {s or 'all':5} {k.sum():6d} {_brier(m[k], y[k]):8.5f} {_brier(b[k], y[k]):8.5f} "
              f"{_brier(best * b[k] + (1 - best) * m[k], y[k]):8.5f}")
    # when model and DK disagree, who is right?
    gap = m - b
    print("\nTest rungs where model and DK disagree (model - DK): observed hit rate vs each")
    for lo, hi in [(-1, -0.1), (-0.1, -0.05), (0.05, 0.1), (0.1, 1)]:
        k = te & (gap >= lo) & (gap < hi)
        if k.sum() >= 30:
            print(f"  gap {lo:+.2f}..{hi:+.2f}: n={k.sum():5d}  model {m[k].mean():.3f}  DK {b[k].mean():.3f}  actual {y[k].mean():.3f}")
    print("\nDK calibration on test (predicted bucket -> observed):")
    for lo in np.arange(0, 1, 0.1):
        k = te & (b >= lo) & (b < lo + 0.1)
        if k.sum() >= 50:
            print(f"  {lo:.1f}-{lo + 0.1:.1f}: {b[k].mean():.3f} -> {y[k].mean():.3f}  (n={k.sum()})")
    # recalibrate the blend (fair prices ran a little high at low probabilities, which favours YES)
    fair = best * b + (1 - best) * m
    a_, b_ = calibration.fit(fair[tr], y[tr])
    cal = 1 / (1 + np.exp(-(a_ + b_ * np.log(np.clip(fair, 1e-4, 1 - 1e-4) / (1 - np.clip(fair, 1e-4, 1 - 1e-4))))))
    print(f"\nRecalibration fit on train: a={a_:+.3f} b={b_:.3f}")
    print(f"  test Brier blend {_brier(fair[te], y[te]):.5f} -> recalibrated {_brier(cal[te], y[te]):.5f}")
    print("  test calibration (predicted -> observed), blend | recalibrated:")
    for lo in np.arange(0, 1, 0.1):
        k1 = te & (fair >= lo) & (fair < lo + 0.1)
        k2 = te & (cal >= lo) & (cal < lo + 0.1)
        if k1.sum() >= 50 and k2.sum() >= 50:
            print(f"    {lo:.1f}-{lo + 0.1:.1f}: {fair[k1].mean():.3f}->{y[k1].mean():.3f}  |  {cal[k2].mean():.3f}->{y[k2].mean():.3f}")
    if do_fit:
        full = {w: _brier(w * b + (1 - w) * m, y) for w in WEIGHTS}
        w = min(full, key=full.get)
        fa, fb = calibration.fit(w * b + (1 - w) * m, y)
        with open(PATH, "w") as fh:
            json.dump({"weight": w, "cal_a": round(fa, 4), "cal_b": round(fb, 4), "rungs": len(rows)}, fh, indent=2)
        print(f"\nSaved weight {w}, calibration a={fa:+.3f} b={fb:.3f} (fit on the full season) to {PATH}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", action="store_true")
    asyncio.run(run(ap.parse_args().fit))


if __name__ == "__main__":
    main()
