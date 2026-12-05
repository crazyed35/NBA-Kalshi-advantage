"""Weekly self-tuning job (run by .github/workflows/weekly.yml, Mondays 2 AM Eastern).

    python -m app.weekly              # refresh the season bundle, re-tune settings, write data/weekly_report.md
    python -m app.weekly --dry-run    # same, but don't change any settings file

1. Refreshes data/history_2027.json.gz (this season's finished games) so cold starts stay fast.
2. Re-tunes the settings the backtests chose (book.json, teammates.json, playtypes.json, dvp.json,
   situational.json) on everything except the most recent games, then scores the current and the new setting on
   those held-out recent games. A new value is kept only if it predicts them better, and it can only move a small
   step per week, so one odd week can't swing the model. Anything else is left exactly as it was.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import traceback

import numpy as np

from . import history as H

APP = os.path.dirname(__file__)
REPORT = os.path.join(APP, "..", "data", "weekly_report.md")
HOLDOUT = 0.2            # the most recent 20% of this season's samples are held out for scoring
SEASON = 2027


def _read(name: str) -> dict:
    with open(os.path.join(APP, name)) as fh:
        return json.load(fh)


def _write(name: str, data: dict, dry: bool) -> None:
    if not dry:
        with open(os.path.join(APP, name), "w") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")


def _split(seq):
    cut = int(len(seq) * (1 - HOLDOUT))
    return seq[:cut], seq[cut:]


def _step(cur: float, cand: float, max_step: float) -> float:
    return cur + float(np.clip(cand - cur, -max_step, max_step))


def _grid_step(grid, cur, cand):
    """Move at most one notch along `grid` from cur toward cand."""
    g = sorted(grid)
    i = min(range(len(g)), key=lambda j: abs(g[j] - cur))
    t = g.index(cand)
    return g[i + (t > i) - (t < i)]


# ------------------------------------------------------------------ tuners: each returns report lines

async def tune_book(dry: bool) -> list[str]:
    from .backtest_book import WEIGHTS, collect, _brier
    rows = await collect()
    if len(rows) < 2000:
        return [f"book.json: skipped (only {len(rows)} ladder rungs)"]
    d = np.array([r[0] for r in rows]); m = np.array([r[2] for r in rows]); b = np.array([r[3] for r in rows])
    y = np.array([r[4] for r in rows], float)
    cut = np.quantile(d, 1 - HOLDOUT)
    tr, te = d < cut, d >= cut
    cfg = _read("book.json"); cur = float(cfg["weight"])
    cand = min(WEIGHTS, key=lambda w: _brier(w * b[tr] + (1 - w) * m[tr], y[tr]))
    new = _grid_step(WEIGHTS, cur, cand)
    s_cur = _brier(cur * b[te] + (1 - cur) * m[te], y[te]); s_new = _brier(new * b[te] + (1 - new) * m[te], y[te])
    if new != cur and s_new < s_cur:
        _write("book.json", {**cfg, "weight": new, "updated": dt.date.today().isoformat()}, dry)
        return [f"book.json: DraftKings weight {cur} → **{new}** (recent-games Brier {s_cur:.5f} → {s_new:.5f})"]
    return [f"book.json: kept weight {cur} (best on older games {cand}; recent-games Brier {s_cur:.5f} vs {s_new:.5f} for {new})"]


async def tune_teammates(dry: bool) -> list[str]:
    from .backtest_teammates import STATS, collect, fit_beta, brier
    prev, plog = await collect(2026, {})
    cur_rows, _ = await collect(SEASON, plog)
    train_cur, hold = _split(cur_rows)
    if len(hold) < 1000:
        return [f"teammates.json: skipped (only {len(hold)} recent samples)"]
    cur = _read("teammates.json")
    cand = fit_beta(prev + train_cur)
    new = {s: round(_step(cur[s], cand[s], 0.1), 3) for s in STATS}
    sc_cur, sc_new = brier(hold, cur), brier(hold, new)
    out, keep = [], dict(cur)
    for s in STATS:
        if abs(new[s] - cur[s]) >= 0.005 and sc_new[s][1] < sc_cur[s][1]:
            keep[s] = new[s]
            out.append(f"teammates.json: {s} usage share {cur[s]} → **{new[s]}** (recent Brier {sc_cur[s][1]:.5f} → {sc_new[s][1]:.5f})")
    if keep != cur:
        _write("teammates.json", keep, dry)
    return out or [f"teammates.json: kept {cur}"]


async def tune_playtypes(dry: bool) -> list[str]:
    from .backtest_playtypes import WEIGHTS, Expanded, collect
    tr_s, plog, _ = await collect(2026, {})
    te_s, _, _ = await collect(SEASON, plog)
    a, b = _split(te_s)
    if len(b) < 1000:
        return [f"playtypes.json: skipped (only {len(b)} recent samples)"]
    train, hold = Expanded(tr_s + a), Expanded(b)
    cfg = _read("playtypes.json"); cur = float(cfg["weight"])
    grid = sorted(set(WEIGHTS) | {0.0})
    cand = min(grid, key=lambda w: train.brier(w)[0])
    new = _grid_step(grid, cur, cand)
    s_cur, s_new = hold.brier(cur)[0], hold.brier(new)[0]
    if new != cur and s_new < s_cur:
        _write("playtypes.json", {**cfg, "weight": new, "test_brier_gain": round(hold.brier(0.0)[0] - s_new, 6)}, dry)
        return [f"playtypes.json: play-style weight {cur} → **{new}** (recent Brier {s_cur:.5f} → {s_new:.5f})"]
    return [f"playtypes.json: kept weight {cur} (recent Brier {s_cur:.5f} vs {s_new:.5f} for {new})"]


async def tune_dvp(dry: bool) -> list[str]:
    from .backtest_dvp import SHRINKS, WEIGHTS, Expanded, brier, collect
    tr_s, plog = await collect(2026, {})
    te_s, _ = await collect(SEASON, plog)
    a, b = _split(te_s)
    if len(b) < 1000:
        return [f"dvp.json: skipped (only {len(b)} recent samples)"]
    train, hold = Expanded(tr_s + a), Expanded(b)
    cfg = _read("dvp.json"); v = cfg["variant"]
    if v == "none":
        return ["dvp.json: kept (opponent adjustment off)"]
    cur = (float(cfg["weight"]), float(cfg["shrink"]))
    cand = min(((w, k) for w in WEIGHTS for k in SHRINKS), key=lambda x: brier(train, v, *x)[0])
    new = (_grid_step(WEIGHTS, cur[0], cand[0]) if cur[0] in WEIGHTS else cand[0],
           _grid_step(SHRINKS, cur[1], cand[1]) if cur[1] in SHRINKS else cand[1])
    s_cur, s_new = brier(hold, v, *cur)[0], brier(hold, v, *new)[0]
    if new != cur and s_new < s_cur:
        _write("dvp.json", {**cfg, "weight": new[0], "shrink": new[1]}, dry)
        return [f"dvp.json: {v} weight/shrink {cur} → **{new}** (recent Brier {s_cur:.5f} → {s_new:.5f})"]
    return [f"dvp.json: kept {v} {cur} (recent Brier {s_cur:.5f} vs {s_new:.5f} for {new})"]


async def tune_situational(dry: bool) -> list[str]:
    from .backtest_games import M_FEATS, T_FEATS, bayes_fit, build_rows
    from . import situational as S
    prior_games = await H.season_games(season=2026)
    train = await build_rows(2026, [])
    train = [r for r in train if r["date"] >= dt.date(2025, 11, 5)]
    cur_rows = await build_rows(SEASON, prior_games)
    a, hold = _split(cur_rows)
    if len(hold) < 40:
        return [f"situational.json: skipped (only {len(hold)} recent games)"]
    rows = train + a
    cfg = _read("situational.json")
    out = []
    for kind, feats in (("margin", M_FEATS), ("total", T_FEATS)):
        X = np.array([[r["fm" if kind == "margin" else "ft"][f] for f in feats] for r in rows])
        y = np.array([r[kind] - r["model_" + kind] for r in rows])
        if kind == "total":
            y = y - y.mean()
        cand, _, _ = bayes_fit(X, y, feats, S.DEFAULT_COEFS[kind])
        cur = {f: cfg[kind].get(f, 0.0) for f in feats}
        new = {f: round(cur[f] + 0.5 * float(np.clip(cand[f] - cur[f], -1.0, 1.0)), 3) for f in feats}   # half-way, ≤0.5 pt

        def rmse(c):
            key = "fm" if kind == "margin" else "ft"
            res = [r[kind] - r["model_" + kind] - sum(c[f] * r[key][f] for f in feats) for r in hold]
            res = np.array(res)
            return float(np.sqrt(np.mean((res - (res.mean() if kind == "total" else 0)) ** 2)))
        e_cur, e_new = rmse(cur), rmse(new)
        if e_new < e_cur and any(abs(new[f] - cur[f]) >= 0.01 for f in feats):
            cfg[kind].update(new)
            moved = ", ".join(f"{f} {cur[f]:+.2f}→{new[f]:+.2f}" for f in feats if abs(new[f] - cur[f]) >= 0.01)
            out.append(f"situational.json: {kind} effects updated ({moved}); recent RMSE {e_cur:.2f} → {e_new:.2f}")
        else:
            out.append(f"situational.json: kept {kind} effects (recent RMSE {e_cur:.2f} vs {e_new:.2f})")
    if any("updated" in line for line in out):
        _write("situational.json", cfg, dry)
    return out


TUNERS = [("DraftKings vs model", tune_book), ("Teammate usage", tune_teammates), ("Play styles", tune_playtypes),
          ("Defense vs position", tune_dvp), ("Rest / travel / injuries (game lines)", tune_situational)]


async def main(dry: bool) -> int:
    started = dt.datetime.now(dt.timezone.utc)
    lines = [f"# Weekly tune-up · {started:%Y-%m-%d %H:%M} UTC", ""]
    games = await H.season_games(season=SEASON)
    path = H.save_bundled(SEASON, games)
    lines += [f"- Season bundle: {len(games)} finished games through {games[-1].date if games else '–'} ({os.path.basename(path)})", ""]
    changed = 0
    for title, fn in TUNERS:
        try:
            res = await fn(dry)
        except Exception as e:      # one tuner failing leaves its file untouched and doesn't stop the others
            res = [f"{fn.__name__}: error, left unchanged ({type(e).__name__}: {e})"]
            traceback.print_exc()
        changed += sum("**" in r or "updated" in r for r in res)
        lines.append(f"## {title}")
        lines += [f"- {r}" for r in res] + [""]
    lines.insert(2, f"**{changed} setting(s) changed{' (dry run: nothing written)' if dry else ''}.** "
                    "A change is kept only if it predicted the most recent games better than the current setting, "
                    "and each setting can move only a small step per week.\n")
    text = "\n".join(lines)
    with open(REPORT, "w") as fh:
        fh.write(text + "\n")
    print(text)
    return changed


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    asyncio.run(main(ap.parse_args().dry_run))
