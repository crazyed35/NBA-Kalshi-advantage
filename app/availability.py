"""Will he play tonight? Durability model from box-score history + tonight's injury report.

ESPN's box scores don't keep historical *pregame* injury reports (their injury lists are overwritten after the
game), so the history part learns from what box scores do show reliably: for rotation players, how often they
appear in their team's next game given
  * whether they missed the previous game, and how long the current missed streak is,
  * how often they've been available over their last 20 team games,
  * whether tonight is a back-to-back, and how often they've sat on back-to-backs.
(Last season's games played is shown as a fact but not modelled: there's no earlier season to fit it on.)

Tonight's call starts from the injury report (RotoWire's play % when listed, else ESPN's status) and shifts it
by how this player's history compares with a typical rotation player (half weight: the report already reflects
much of the same information).

    python -m app.availability          # fit on 2025-26, test on 2026-27
    python -m app.availability --fit    # also save coefficients to availability.json
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import math
import os
from collections import defaultdict
from typing import Optional

import numpy as np

from .history import HistGame, season_games

PATH = os.path.join(os.path.dirname(__file__), "availability.json")
FEATURES = ["missed_prev", "log_streak", "avail20", "b2b", "b2b_x_sitrate"]
LATE_SEASON = (3, 15)      # skip mid-March on: end-of-season rest and tanking aren't injury questions
STATUS_PRIOR = {"Probable": 0.93, "Day-To-Day": 0.6, "GTD": 0.55, "Questionable": 0.5, "Doubtful": 0.15,
                "Out": 0.0, "Suspension": 0.0}
HISTORY_WEIGHT = 0.5
ROTATION_MIN = 15.0


def _team_schedules(games: list[HistGame]) -> dict[str, list[HistGame]]:
    sched = defaultdict(list)
    for g in sorted(games, key=lambda g: g.tip):
        sched[g.home].append(g)
        sched[g.away].append(g)
    return sched


def prior_gp_rates(prior_games: list[HistGame]) -> dict[str, float]:
    gp = defaultdict(int)
    for g in prior_games:
        for p in g.players:
            if p.min > 0:
                gp[p.id] += 1
    return {pid: min(n / 82.0, 1.0) for pid, n in gp.items()}


class PlayerHistory:
    """A player's appearances in one team's schedule, for features at any point in the season."""

    def __init__(self, team_games: list[HistGame], pid: str, team: str):
        self.games = team_games
        self.flags = []          # per team game: (played, minutes, is_b2b)
        prev_date = None
        for g in team_games:
            mins = next((p.min for p in g.players if p.id == pid and p.team == team), 0.0)
            b2b = prev_date is not None and (g.date - prev_date).days == 1
            self.flags.append((mins > 0, mins, b2b))
            prev_date = g.date

    def features(self, i: int, tonight_b2b: Optional[bool] = None, prior_gp: float = 0.75) -> Optional[dict]:
        """Features for team game index i (may equal len(games) for tonight), using games before i only."""
        before = self.flags[:i]
        apps = [f for f in before if f[0]]
        if len(apps) < 5:
            return None
        recent_min = np.mean([f[1] for f in apps[-10:]])
        if recent_min < ROTATION_MIN:
            return None
        first = next(k for k, f in enumerate(before) if f[0])
        window = before[max(first, i - 20):]
        streak = 0
        for f in reversed(before):
            if f[0]:
                break
            streak += 1
        b2b = self.flags[i][2] if i < len(self.flags) else bool(tonight_b2b)
        b2bs = [f for f in before[first:] if f[2]]
        sitrate = (sum(1 for f in b2bs if not f[0]) + 0.5) / (len(b2bs) + 4)     # shrunk toward ~12%
        return {"missed_prev": float(streak > 0), "log_streak": math.log1p(streak),
                "avail20": sum(f[0] for f in window) / len(window), "b2b": float(b2b),
                "b2b_x_sitrate": float(b2b) * sitrate, "prior_gp": prior_gp,
                "_streak": streak, "_window": len(window), "_apps20": sum(f[0] for f in window),
                "_b2b_n": len(b2bs), "_b2b_sat": sum(1 for f in b2bs if not f[0])}


def samples(games: list[HistGame], prior_gp: dict[str, float]):
    X, y = [], []
    sched = _team_schedules(games)
    for team, tg in sched.items():
        pids = {p.id for g in tg for p in g.players if p.team == team and p.min > 0}
        for pid in pids:
            ph = PlayerHistory(tg, pid, team)
            last = max(k for k, f in enumerate(ph.flags) if f[0])
            for i in range(len(tg)):
                if i > last:              # gone for good (traded, season over): not an availability question
                    break
                if (tg[i].date.month, tg[i].date.day) >= LATE_SEASON and tg[i].date.month < 10:
                    break
                f = ph.features(i, prior_gp=prior_gp.get(pid, 0.75))
                if f is None or f["_streak"] > 15:
                    continue
                X.append([f[k] for k in FEATURES]); y.append(float(ph.flags[i][0]))
    return np.array(X), np.array(y)


def fit_logistic(X: np.ndarray, y: np.ndarray, l2: float = 1e-3, iters: int = 50) -> np.ndarray:
    Xb = np.hstack([np.ones((len(X), 1)), X])
    w = np.zeros(Xb.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-Xb @ w))
        g = Xb.T @ (p - y) + l2 * w
        H = (Xb * (p * (1 - p))[:, None]).T @ Xb + l2 * np.eye(len(w))
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return w


def _predict(w, X):
    return 1 / (1 + np.exp(-(np.hstack([np.ones((len(X), 1)), X]) @ w)))


_coefs: Optional[dict] = None


def load() -> Optional[dict]:
    global _coefs
    if _coefs is None:
        try:
            with open(PATH) as fh:
                _coefs = json.load(fh)
        except (OSError, ValueError):
            _coefs = {}
    return _coefs or None


def history_prob(f: dict) -> Optional[float]:
    c = load()
    if not c:
        return None
    z = c["intercept"] + sum(c["w"][k] * f[k] for k in FEATURES)
    return 1 / (1 + math.exp(-z))


def _logit(p: float) -> float:
    p = min(max(p, 0.02), 0.98)
    return math.log(p / (1 - p))


def predict(pid: str, team: str, cur_games: list[HistGame], prior_gp: dict[str, float], today: dt.date,
            espn_status: Optional[str], rotowire_pct: Optional[int]) -> dict:
    """Tonight's play probability with the reasons behind it."""
    tg = [g for g in sorted(cur_games, key=lambda g: g.tip) if team in (g.home, g.away) and g.date < today]
    ph = PlayerHistory(tg, pid, team)
    last_date = tg[-1].date if tg else None
    b2b = last_date is not None and (today - last_date).days == 1
    f = ph.features(len(tg), tonight_b2b=b2b, prior_gp=prior_gp.get(pid, 0.75)) if tg else None
    reasons = []
    if rotowire_pct is not None:
        prior, basis = rotowire_pct / 100, f"RotoWire {rotowire_pct}%"
    elif espn_status in STATUS_PRIOR:
        prior, basis = STATUS_PRIOR[espn_status], f"ESPN {espn_status}"
    else:
        prior, basis = 0.95, "not on the report"
    reasons.append(basis)
    hp = history_prob(f) if f else None
    if f:
        s = f["_streak"]
        reasons.append(f"missed last {s} game{'s' if s != 1 else ''}" if s else "played last game")
        reasons.append(f"played {f['_apps20']} of last {f['_window']} team games")
        if b2b:
            reasons.append(f"back-to-back tonight; sat {f['_b2b_sat']} of {f['_b2b_n']} this season")
        if f["prior_gp"] < 0.6:
            reasons.append(f"played {round(f['prior_gp'] * 82)} games last season")
    c = load()
    ruled_out = espn_status in ("Out", "Suspension") or rotowire_pct == 0
    if ruled_out:
        p = 0.0
    elif hp is not None and c:
        p = 1 / (1 + math.exp(-(_logit(prior) + HISTORY_WEIGHT * (_logit(hp) - _logit(c["typical"])))))
    else:
        p = prior
    call = "ruled out" if ruled_out else "likely plays" if p >= 0.7 else "toss-up" if p >= 0.35 else "likely sits"
    return {"p_play": round(p, 3), "prior": round(prior, 3), "history_p": None if hp is None else round(hp, 3),
            "call": call, "reasons": reasons, "status": espn_status, "rotowire_pct": rotowire_pct}


async def run(do_fit: bool) -> None:
    prior26 = await season_games(season=2026)
    cur27 = await season_games(season=2027)
    Xtr, ytr = samples(prior26, {})
    Xte, yte = samples(cur27, prior_gp_rates(prior26))
    w = fit_logistic(Xtr, ytr)
    p = _predict(w, Xte)
    base = np.full(len(yte), ytr.mean())
    # simple comparison: missed-last-game rates only
    mp = np.where(Xte[:, 0] > 0, ytr[Xtr[:, 0] > 0].mean(), ytr[Xtr[:, 0] == 0].mean())
    br = lambda q: float(np.mean((q - yte) ** 2))
    print(f"rotation-player games: train {len(ytr)}, test {len(yte)}; play rate {ytr.mean():.3f} / {yte.mean():.3f}")
    print("coefficients:", {k: round(v, 3) for k, v in zip(["intercept"] + FEATURES, w)})
    print(f"test Brier  constant {br(base):.5f}   missed-last-game only {br(mp):.5f}   model {br(p):.5f}")
    for name, m in [("played last game", Xte[:, 0] == 0), ("missed last game", Xte[:, 0] > 0),
                    ("missed 1", np.isclose(Xte[:, 1], math.log1p(1))), ("missed 2-4", (Xte[:, 1] > math.log1p(1.5)) & (Xte[:, 1] < math.log1p(4.5))),
                    ("missed 5+", Xte[:, 1] > math.log1p(4.5)), ("back-to-back", Xte[:, 3] > 0)]:
        if m.sum() >= 30:
            print(f"  {name:18} n={m.sum():5d}  predicted {p[m].mean():.3f}  actual {yte[m].mean():.3f}")
    print("calibration (test):")
    for lo in (0, 0.2, 0.4, 0.6, 0.8, 0.9, 0.95):
        hi = {0: 0.2, 0.2: 0.4, 0.4: 0.6, 0.6: 0.8, 0.8: 0.9, 0.9: 0.95, 0.95: 1.01}[lo]
        m = (p >= lo) & (p < hi)
        if m.sum() >= 30:
            print(f"  {lo:.2f}-{min(hi, 1):.2f}: predicted {p[m].mean():.3f}  actual {yte[m].mean():.3f}  (n={m.sum()})")
    if do_fit:
        X = np.vstack([Xtr, Xte]); y = np.concatenate([ytr, yte])
        wf = fit_logistic(X, y)
        typical = float(np.median(_predict(wf, X)))
        with open(PATH, "w") as fh:
            json.dump({"intercept": round(float(wf[0]), 4), "w": {k: round(float(v), 4) for k, v in zip(FEATURES, wf[1:])},
                       "typical": round(typical, 4), "samples": int(len(y))}, fh, indent=2)
        print(f"saved {PATH}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", action="store_true")
    asyncio.run(run(ap.parse_args().fit))


if __name__ == "__main__":
    main()
