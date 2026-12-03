"""Walk-forward calibration check for the projection model.

For every player on the sampled rosters, and every current-season game after their first few, project that
game using ONLY earlier games (this season + last season), then score P(stat >= line) against what happened.
Lines are Kalshi's actual ladder rungs (e.g. 10+/15+/20+ points), so this measures calibration on the
markets that actually trade, tails included.

    python -m app.backtest            # all 30 teams
    python -m app.backtest --teams 8  # quicker sample
"""
from __future__ import annotations

import argparse
import asyncio
import math
from collections import defaultdict

import numpy as np

import datetime as dt

from . import espn, pbpstats
from .config import CURRENT_SEASON, ESPN_SITE
from .http import get_json
from . import calibration
from .model import GameContext, matchup_context, project, stat_value

STATS_TO_TEST = ["pts", "reb", "ast", "fg3m", "pra", "pr", "pa", "ra"]
# Kalshi ladder rungs (from settled markets): points-type every 5, rebounds/assists every 2, threes every 1
LADDER = {"pts": range(5, 61, 5), "pra": range(10, 76, 5), "pr": range(10, 66, 5), "pa": range(10, 66, 5),
          "reb": range(2, 25, 2), "ast": range(2, 21, 2), "ra": range(2, 31, 2), "fg3m": range(1, 11)}


async def run(n_teams: int, use_matchup: bool = True, do_fit: bool = False, min_prior_games: int = 5) -> None:
    teams = (await get_json(f"{ESPN_SITE}/teams", ttl=86400))["sports"][0]["leagues"][0]["teams"]
    teams = [t["team"] for t in teams][:n_teams]
    rosters = await asyncio.gather(*(espn.roster(t["id"], t["abbreviation"]) for t in teams))
    players = [p for r in rosters for p in r]
    cur = await asyncio.gather(*(espn.gamelog(p.id, CURRENT_SEASON) for p in players))
    prior = await asyncio.gather(*(espn.gamelog(p.id, CURRENT_SEASON - 1) for p in players))

    def us_date(iso: str) -> dt.date:
        return (dt.datetime.fromisoformat(iso.replace("Z", "+00:00")) - dt.timedelta(hours=6)).date()

    tables = {}
    if use_matchup:
        dates = sorted({us_date(r.date) for c in cur for r in c if r.min > 0})
        got = await asyncio.gather(*(pbpstats.league_table(d) for d in dates))
        tables = dict(zip(dates, got))

    preds: dict[str, list[tuple[float, int]]] = defaultdict(list)
    dated: dict[str, list[tuple[dt.date, float, int]]] = defaultdict(list)
    naive: dict[str, list[tuple[float, int]]] = defaultdict(list)
    for player, c, pr in zip(players, cur, prior):
        played = [r for r in c if r.min > 0]
        # walk forward: game i is predicted from games i+1.. (list is newest first)
        for i in range(len(played) - min_prior_games):
            history = played[i + 1:]
            actual_row = played[i]
            if actual_row.min <= 0:
                continue
            ctx = None
            if use_matchup:
                pf, mu = matchup_context(player.team, actual_row.opp, tables.get(us_date(actual_row.date)))
                ctx = GameContext(team=player.team, opp=actual_row.opp, home=actual_row.home, pace_factor=pf, matchup=mu)
            for stat in STATS_TO_TEST:
                proj = project(stat, history, pr, ctx)
                if proj is None or proj.mean < 0.6:
                    continue
                actual = stat_value(actual_row, stat)
                # score every ladder rung Kalshi would plausibly list for this player (raw p in 3%..97%)
                for k in LADDER[stat]:
                    p = proj.prob_at_least(k, calibrated=False)
                    if not 0.03 <= p <= 0.97:
                        continue
                    preds[stat].append((p, int(actual >= k)))
                    dated[stat].append((us_date(actual_row.date), p, int(actual >= k)))
                    hist_vals = [stat_value(r, stat) for r in history[:10]]
                    naive[stat].append((sum(v >= k for v in hist_vals) / len(hist_vals), int(actual >= k)))

    print(f"\nWalk-forward backtest, {len(players)} players on {n_teams} teams, season {CURRENT_SEASON}, "
          f"matchup={'on' if use_matchup else 'off'}\n")
    print(f"{'stat':6} {'n':>6} {'brier':>7} {'naive':>7} {'logloss':>8} {'skill':>6}")
    allp = []
    for stat in STATS_TO_TEST:
        arr = np.array(preds[stat])
        if len(arr) == 0:
            continue
        nv = np.array(naive[stat])
        p, y = np.clip(arr[:, 0], 1e-4, 1 - 1e-4), arr[:, 1]
        brier = float(np.mean((p - y) ** 2))
        nbrier = float(np.mean((nv[:, 0] - nv[:, 1]) ** 2))
        ll = float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
        print(f"{stat:6} {len(arr):6d} {brier:7.4f} {nbrier:7.4f} {ll:8.4f} {1 - brier / nbrier:6.1%}")
        allp.append(arr)
    allp = np.concatenate(allp)
    print("\nCalibration (all stats): predicted bucket -> observed hit rate")
    bins = np.linspace(0, 1, 11)
    for lo, hi in zip(bins[:-1], bins[1:]):
        m = (allp[:, 0] >= lo) & (allp[:, 0] < hi)
        if m.sum() >= 30:
            print(f"  {lo:.1f}-{hi:.1f}: predicted {allp[m, 0].mean():.3f}  observed {allp[m, 1].mean():.3f}  (n={m.sum()})")
    print("\nPer-stat calibration by region (predicted / observed):")
    for stat in STATS_TO_TEST:
        arr = np.array(preds[stat])
        if len(arr) == 0:
            continue
        cells = []
        for lo, hi in [(0, 0.4), (0.4, 0.6), (0.6, 1.0)]:
            m = (arr[:, 0] >= lo) & (arr[:, 0] < hi)
            cells.append(f"{lo:.1f}-{hi:.1f}: {arr[m,0].mean():.3f}/{arr[m,1].mean():.3f} (n={m.sum()})" if m.sum() >= 30 else f"{lo:.1f}-{hi:.1f}: -")
        print(f"  {stat:5} " + "   ".join(cells))
    # --- recalibration: fit on the first half of the season, evaluate on the second half
    print("\nRecalibration, fit on games before the median date, tested on games after (numbers above are the raw model):")
    print(f"  {'stat':5} {'test n':>7} {'brier raw':>10} {'brier cal':>10}   a       b")
    full = {}
    for stat in STATS_TO_TEST:
        rows = dated[stat]
        if len(rows) < 200:
            continue
        ds = np.array([r[0].toordinal() for r in rows]); P = np.array([r[1] for r in rows]); Y = np.array([r[2] for r in rows])
        cut = np.median(ds)
        tr, te = ds < cut, ds >= cut
        a, b = calibration.fit(P[tr], Y[tr])
        pc = np.array([calibration.apply(stat, x, {stat: (a, b)}) for x in P[te]])
        print(f"  {stat:5} {te.sum():7d} {np.mean((P[te]-Y[te])**2):10.4f} {np.mean((pc-Y[te])**2):10.4f}   {a:+.3f}  {b:.3f}")
        full[stat] = calibration.fit(P, Y)
    if do_fit:
        calibration.save(full)
        print(f"  saved full-season parameters to {calibration.PATH}")
    print("\n'naive' = last-10-games hit rate at the same line; 'skill' = Brier improvement over naive.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--teams", type=int, default=30)
    ap.add_argument("--no-matchup", action="store_true", help="disable PBPStats pace/opponent adjustments")
    ap.add_argument("--fit", action="store_true", help="save recalibration parameters for the live model")
    args = ap.parse_args()
    asyncio.run(run(args.teams, use_matchup=not args.no_matchup, do_fit=args.fit))


if __name__ == "__main__":
    main()
