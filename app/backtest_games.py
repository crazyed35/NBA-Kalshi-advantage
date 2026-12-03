"""Walk-forward backtest + fitting for the game model (winner / spread / total) and situational effects.

    python -m app.backtest_games          # report
    python -m app.backtest_games --fit    # also save situational.json and print suggested GAME_* settings

For every finished regular-season game in 2025-26 and 2026-27 it projects the game using only information
available before tip (team ratings as of the day before, rest computed from the schedule, player impact values
from earlier box scores). Availability uses who actually played, a stand-in for the final pregame injury report.
Situational coefficients are fitted on 2025-26 and evaluated on 2026-27 so the score is out of sample.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import defaultdict

import numpy as np
from scipy.stats import norm

from . import games as G
from . import situational as S
from .history import season_games

M_FEATS = list(S.DEFAULT_COEFS["margin"].keys())
T_FEATS = list(S.DEFAULT_COEFS["total"].keys())
PRIOR_SD = {"hca": 2.0, "injury": 0.5, "injury_sum": 0.5}   # all others 1.0 point


async def build_rows(season: int, prior_games) -> list[dict]:
    games = await season_games(season=season)
    rows, values_cache, rat_cache = [], {}, {}
    for g in games:
        before = [x for x in games if x.date < g.date]
        if g.date not in values_cache:
            values_cache[g.date] = S.player_values(before, prior_games)
            rat_cache[g.date] = G.ratings_from_history(before, prior_games)
        values = values_cache[g.date]
        r = rat_cache[g.date]
        gp = G.project_game(r, g.home, g.away, hca=0.0) if r else None
        if not gp:
            continue
        played = {t: {p.id for p in g.players if p.team == t and p.min > 0} for t in (g.home, g.away)}
        tonight = {}
        for t in (g.home, g.away):
            _, share = S.team_availability_share(before, t)
            tonight[t] = {pid: (1.0 if pid in played[t] else 0.0) for pid in share}
        sit = S.situation(g.home, g.away, g.date, before, values, tonight)
        rows.append({"season": season, "date": g.date, "home": g.home, "away": g.away,
                     "margin": g.margin, "total": g.total, "model_margin": gp.model_margin, "model_total": gp.model_total,
                     "vegas_margin": -g.close_spread_home if g.close_spread_home is not None else None,
                     "vegas_total": g.close_total, "fm": sit.features_margin(), "ft": sit.features_total()})
    return rows


def bayes_fit(X: np.ndarray, y: np.ndarray, names: list[str], prior: dict) -> tuple[dict, dict, float]:
    """Linear regression with independent normal priors (ridge toward the conservative defaults)."""
    b0 = np.array([prior[n] for n in names])
    tau = np.array([PRIOR_SD.get(n, 1.0) for n in names])
    ols = np.linalg.lstsq(X, y, rcond=None)[0]
    sigma = float(np.std(y - X @ ols))
    A = X.T @ X / sigma**2 + np.diag(1 / tau**2)
    post = np.linalg.solve(A, X.T @ y / sigma**2 + b0 / tau**2)
    se = np.sqrt(np.diag(np.linalg.inv(X.T @ X))) * sigma
    return dict(zip(names, post)), {n: (o, s) for n, o, s in zip(names, ols, se)}, sigma


def score(rows, margin_pred, total_pred, msd, tsd) -> dict:
    y_m = np.array([r["margin"] for r in rows]); y_t = np.array([r["total"] for r in rows])
    pm, pt = np.array(margin_pred), np.array(total_pred)
    pw = norm.sf(0, loc=pm, scale=msd)
    win = (y_m > 0).astype(float)
    return {"margin_rmse": float(np.sqrt(np.mean((y_m - pm) ** 2))), "total_rmse": float(np.sqrt(np.mean((y_t - pt) ** 2))),
            "win_brier": float(np.mean((pw - win) ** 2)),
            "win_logloss": float(-np.mean(win * np.log(np.clip(pw, 1e-4, 1)) + (1 - win) * np.log(np.clip(1 - pw, 1e-4, 1))))}


async def run(do_fit: bool) -> None:
    prior_season_games = await season_games(season=2026)
    train = await build_rows(2026, [])
    train = [r for r in train if r["date"] >= train[0]["date"].__class__(2025, 11, 5)]  # skip first 2 weeks: no prior season loaded
    test = await build_rows(2027, prior_season_games)
    print(f"games: 2025-26 train={len(train)}  2026-27 test={len(test)}")

    def XY(rows, feats, key, target):
        X = np.array([[r[key][f] for f in feats] for r in rows])
        y = np.array([r[target] - r["model_" + target] for r in rows])
        return X, y

    # ---- fit situational effects on the training season, against the model's residuals
    Xm, ym = XY(train, M_FEATS, "fm", "margin")
    Xt, yt = XY(train, T_FEATS, "ft", "total")
    yt_c = yt - yt.mean()   # total residual includes league-wide scoring drift; centre it, keep it as intercept
    cm, olsm, sm = bayes_fit(Xm, ym, M_FEATS, S.DEFAULT_COEFS["margin"])
    ct, olst, st = bayes_fit(Xt, yt_c, T_FEATS, S.DEFAULT_COEFS["total"])
    print("\nSituational effects (fit on 2025-26 vs model residuals): OLS +- se  ->  used (shrunk)")
    for n in M_FEATS:
        print(f"  margin {n:20} {olsm[n][0]:+6.2f} +- {olsm[n][1]:4.2f}  ->  {cm[n]:+.2f}")
    for n in T_FEATS:
        print(f"  total  {n:20} {olst[n][0]:+6.2f} +- {olst[n][1]:4.2f}  ->  {ct[n]:+.2f}")

    # does Vegas already price these? regress Vegas residuals on the same features
    vr = [r for r in train if r["vegas_margin"] is not None]
    Xv = np.array([[r["fm"][f] for f in M_FEATS] for r in vr]); yv = np.array([r["margin"] - r["vegas_margin"] for r in vr])
    olsv = np.linalg.lstsq(Xv, yv, rcond=None)[0]
    sev = np.sqrt(np.diag(np.linalg.inv(Xv.T @ Xv))) * np.std(yv - Xv @ olsv)
    print("\nSame features vs VEGAS residuals (non-zero = Vegas misprices it):")
    for n, b, s in zip(M_FEATS, olsv, sev):
        print(f"  {n:20} {b:+6.2f} +- {s:4.2f}")

    # ---- evaluate on the test season
    coefs = {"margin": cm, "total": ct}
    total_bias = float(np.mean([r["total"] - r["model_total"] for r in train]))
    base_m = [r["model_margin"] + 2.0 for r in test]
    base_t = [r["model_total"] + total_bias for r in test]
    sit_m = [r["model_margin"] + sum(cm[f] * r["fm"][f] for f in M_FEATS) for r in test]
    sit_t = [r["model_total"] + total_bias + sum(ct[f] * r["ft"][f] for f in T_FEATS) for r in test]
    tv = [i for i, r in enumerate(test) if r["vegas_margin"] is not None and r["vegas_total"] is not None]
    sub = [test[i] for i in tv]
    vm = [r["vegas_margin"] for r in sub]; vt = [r["vegas_total"] for r in sub]
    msd = float(np.std([r["margin"] - m for r, m in zip(sub, vm)]))
    tsd = float(np.std([r["total"] - t for r, t in zip(sub, vt)]))
    print(f"\nEvaluation on 2026-27 ({len(sub)} games with closing lines); margin sd={msd:.1f}, total sd={tsd:.1f}")
    print(f"  {'predictor':34} {'margin RMSE':>11} {'total RMSE':>10} {'win Brier':>9} {'win logloss':>11}")
    def line(name, m, t):
        sc = score(sub, m, t, msd, tsd)
        print(f"  {name:34} {sc['margin_rmse']:11.2f} {sc['total_rmse']:10.2f} {sc['win_brier']:9.4f} {sc['win_logloss']:11.4f}")
        return sc
    line("ratings model (HCA only)", [base_m[i] for i in tv], [base_t[i] for i in tv])
    line("ratings + rest/injury/altitude", [sit_m[i] for i in tv], [sit_t[i] for i in tv])
    line("Vegas closing line", vm, vt)
    best = None
    for w in (0.6, 0.7, 0.8, 0.9):
        m = [w * a + (1 - w) * sit_m[i] for a, i in zip(vm, tv)]
        t = [w * a + (1 - w) * sit_t[i] for a, i in zip(vt, tv)]
        sc = line(f"blend {w:.0%} Vegas + {1 - w:.0%} model", m, t)
        if best is None or sc["win_logloss"] + sc["margin_rmse"] / 100 < best[1]:
            best = (w, sc["win_logloss"] + sc["margin_rmse"] / 100)

    # calibration of win probability for the situational model
    pw = norm.sf(0, loc=np.array([sit_m[i] for i in tv]), scale=msd); win = np.array([r["margin"] > 0 for r in sub])
    print("\nWin-probability calibration (ratings + situational):")
    for lo, hi in [(0, .3), (.3, .45), (.45, .55), (.55, .7), (.7, 1)]:
        k = (pw >= lo) & (pw < hi)
        if k.sum() >= 15:
            print(f"  {lo:.2f}-{hi:.2f}: predicted {pw[k].mean():.3f} observed {win[k].mean():.3f} (n={k.sum()})")

    if do_fit:
        coefs["total"]["intercept"] = total_bias
        with open(S.PATH, "w") as fh:
            json.dump({k: {f: round(v, 3) for f, v in d.items()} for k, d in coefs.items()}, fh, indent=2)
        print(f"\nSaved {S.PATH}.  Suggested: GAME_MARGIN_SD={msd:.1f} GAME_TOTAL_SD={tsd:.1f} GAME_VEGAS_WEIGHT={best[0]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", action="store_true")
    asyncio.run(run(ap.parse_args().fit))


if __name__ == "__main__":
    main()
