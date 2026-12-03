"""Player stat projection model.

For each player and stat we build a full probability distribution for tonight, not just a point estimate:

  1. Per-minute production rate: an exponentially recency-weighted, minutes-weighted average over this
     season's games, with last season's games included at a discount (a Bayesian-style prior that keeps
     small early-season samples from swinging wildly).
  2. Projected minutes: recency-weighted minutes, trimmed for blowout risk when the Vegas spread is large.
  3. Game environment: the Vegas total and spread give an implied team total. Relative to the team's
     season scoring average, that captures pace and opponent defense in one market-based number. Each
     stat gets its own elasticity to it (points react more than rebounds, for example).
  4. Distribution: counting stats are overdispersed relative to Poisson, so we use a negative binomial whose
     variance/mean ratio is estimated from the player's own game-to-game variation, shrunk toward a
     stat-specific league default.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy import stats as sps

from .config import (CURRENT_SEASON, DISPERSION_SCALE, ENV_SHRINK, MINUTES_HALF_LIFE_GAMES, PRIOR_SEASON_WEIGHT,
                     RATE_HALF_LIFE_GAMES)
from .espn import GameLogRow

# stat key -> (components, elasticity to scoring environment, default variance/mean ratio)
STATS: dict[str, tuple[tuple[str, ...], float, float]] = {
    "pts": (("pts",), 1.0, 2.3),
    "reb": (("reb",), 0.5, 1.25),
    "ast": (("ast",), 0.8, 1.25),
    "fg3m": (("fg3m",), 0.7, 1.15),
    "pra": (("pts", "reb", "ast"), 0.85, 2.6),
    "pr": (("pts", "reb"), 0.85, 2.5),
    "pa": (("pts", "ast"), 0.95, 2.5),
    "ra": (("reb", "ast"), 0.6, 1.5),
}
DISPERSION_PRIOR_GAMES = 15.0
# roughly a starter's per-game average, used to scale the default dispersion
_TYPICAL_MEAN = {"pts": 18, "reb": 7, "ast": 5, "fg3m": 2.5, "pra": 30, "pr": 25, "pa": 23, "ra": 12}
MIN_GAMES = 4


def stat_value(row: GameLogRow, stat: str) -> float:
    return float(sum(getattr(row, c) for c in STATS[stat][0]))


@dataclass
class GameContext:
    team: str
    opp: str
    home: bool
    spread: Optional[float] = None     # from this player's team's perspective, negative = favored
    total: Optional[float] = None
    team_ppg: Optional[float] = None
    opp_ppg: Optional[float] = None
    pace_factor: float = 1.0                                       # expected game pace / team's usual pace
    matchup: dict[str, float] = field(default_factory=dict)        # component -> opponent-allowed multiplier
    usage: dict[str, float] = field(default_factory=dict)          # component -> teammate-absence multiplier

    @property
    def implied_team_total(self) -> Optional[float]:
        if self.total is None or self.spread is None:
            return None
        return (self.total - self.spread) / 2.0

    def env_multiplier(self) -> float:
        """Ratio of tonight's implied team scoring to what the team normally produces (and allows)."""
        itt = self.implied_team_total
        if itt is None or not self.team_ppg:
            return 1.0
        baseline = self.team_ppg
        raw = itt / baseline
        raw = min(max(raw, 0.85), 1.15)
        return 1.0 + ENV_SHRINK * (raw - 1.0)


@dataclass
class Projection:
    stat: str
    mean: float
    minutes: float
    rate_per_min: float
    dispersion: float
    env_mult: float          # combined pace x matchup x Vegas multiplier applied to the baseline
    games_used: int
    minutes_cv: float
    recent: list[float] = field(default_factory=list)  # last 10 values, newest first
    season_values: list[float] = field(default_factory=list)

    def prob_at_least(self, k: int, calibrated: bool = True) -> float:
        raw = prob_at_least(self.mean, self.dispersion, k)
        if not calibrated:
            return raw
        from .calibration import apply
        return apply(self.stat, raw)

    def hit_rate(self, k: int, n: Optional[int] = None) -> Optional[float]:
        vals = self.season_values if n is None else self.season_values[:n]
        if not vals:
            return None
        return sum(v >= k for v in vals) / len(vals)

    def quantile(self, q: float) -> int:
        return int(_dist(self.mean, self.dispersion).ppf(q))


def _dist(mean: float, disp: float):
    mean = max(mean, 1e-6)
    if disp <= 1.0001:
        return sps.poisson(mean)
    # NB parameterisation: var = mean * disp  ->  p = 1/disp, n = mean / (disp - 1)
    p = 1.0 / disp
    n = mean / (disp - 1.0)
    return sps.nbinom(n, p)


def prob_at_least(mean: float, disp: float, k: int) -> float:
    if k <= 0:
        return 1.0
    return float(_dist(mean, disp).sf(k - 1))


def _decay_weights(n: int, half_life: float) -> np.ndarray:
    return 0.5 ** (np.arange(n) / half_life)


def project_minutes(cur: list[GameLogRow], prior: list[GameLogRow]) -> tuple[float, float]:
    """Recency-weighted minutes. Returns (projected minutes, coefficient of variation)."""
    rows = [r for r in cur if r.min > 0]
    if len(rows) < 3:
        rows = rows + [r for r in prior if r.min > 0][: max(0, 8 - len(rows))]
    if not rows:
        return 0.0, 1.0
    m = np.array([r.min for r in rows[:20]])
    w = _decay_weights(len(m), MINUTES_HALF_LIFE_GAMES)
    mean = float(np.sum(w * m) / np.sum(w))
    cv = float(np.std(m[:10]) / max(np.mean(m[:10]), 1.0))
    return mean, cv


def blowout_adjust(minutes: float, spread: Optional[float]) -> float:
    """Starters lose minutes in lopsided games. ~0.7% per point of spread beyond 7, for 28+ mpg players."""
    if spread is None or minutes < 28:
        return minutes
    excess = max(0.0, abs(spread) - 7.0)
    return minutes * (1.0 - min(0.08, 0.007 * excess))


def project(stat: str, cur: list[GameLogRow], prior: list[GameLogRow], ctx: Optional[GameContext]) -> Optional[Projection]:
    comps, elasticity, default_disp = STATS[stat]
    cur_played = [r for r in cur if r.min > 0]
    prior_played = [r for r in prior if r.min > 0]
    if len(cur_played) + len(prior_played) < MIN_GAMES:
        return None

    # --- per-minute rate for each component, recency + minutes weighted, prior season discounted
    rows = cur_played + prior_played
    mins = np.array([r.min for r in rows])
    w = _decay_weights(len(rows), RATE_HALF_LIFE_GAMES)
    w[len(cur_played):] *= PRIOR_SEASON_WEIGHT
    comp_rates = {c: float(np.sum(w * np.array([getattr(r, c) for r in rows])) / np.sum(w * mins)) for c in comps}
    rate = sum(comp_rates.values())

    # --- minutes
    minutes, mcv = project_minutes(cur_played, prior_played)
    spread = ctx.spread if ctx else None
    minutes = blowout_adjust(minutes, spread)

    # --- environment, per component:
    #   points: Vegas implied team total when a line exists (it already prices pace + defense);
    #   everything else (and points with no line): PBPStats pace x opponent-allowed rate for that stat.
    base = rate * minutes
    mean = 0.0
    for c, r in comp_rates.items():
        if ctx is None:
            f = 1.0
        elif c == "pts" and ctx.implied_team_total is not None and ctx.team_ppg:
            f = ctx.env_multiplier()
        else:
            f = ctx.pace_factor * ctx.matchup.get(c, 1.0)
        if ctx is not None:
            f *= ctx.usage.get(c, 1.0)
        mean += r * minutes * f
    env_stat = mean / base if base > 0 else 1.0

    # --- dispersion: empirical var/mean of per-game values, normalised to tonight's minutes
    # Raw game-to-game values already contain minutes variation, so no separate minutes term is needed.
    # The ratio var/mean is rescaled to tonight's mean assuming variance grows ~linearly with the mean.
    sample = cur_played[:25] if len(cur_played) >= 8 else (cur_played + prior_played)[:25]
    raw = np.array([stat_value(r, stat) for r in sample])
    if len(raw) >= 4 and raw.mean() > 0:
        emp = float(raw.var(ddof=1) / raw.mean())
        emp = min(max(emp, 0.8), 6.0)
        n = len(raw)
        # the league default ratio is for a typical starter; scale it toward 1 for low-volume players
        prior_disp = 1.0 + (default_disp - 1.0) * min(1.0, mean / _TYPICAL_MEAN.get(stat, mean or 1.0))
        disp = (n * emp + DISPERSION_PRIOR_GAMES * prior_disp) / (n + DISPERSION_PRIOR_GAMES)
    else:
        disp = default_disp
    disp = max(disp * DISPERSION_SCALE, 1.0)

    season_vals = [stat_value(r, stat) for r in cur_played]
    return Projection(
        stat=stat, mean=mean, minutes=minutes, rate_per_min=rate, dispersion=disp, env_mult=env_stat,
        games_used=len(cur_played), minutes_cv=mcv, recent=season_vals[:10], season_values=season_vals,
    )


def matchup_context(team: str, opp: str, table) -> tuple[float, dict[str, float]]:
    """Pace factor and per-stat opponent multipliers from a pbpstats.LeagueTable (or (1, {}) if unavailable)."""
    from .config import MATCHUP_PRIOR_GAMES, MATCHUP_WEIGHT
    if table is None or team not in table.teams or opp not in table.teams:
        return 1.0, {}
    t, o = table.teams[team], table.teams[opp]
    # the player's own rates already reflect his team's usual pace
    exp_pace = t.pace * o.pace / table.league_pace
    pace_factor = exp_pace / t.pace if t.pace else 1.0
    shrink = o.games / (o.games + MATCHUP_PRIOR_GAMES)
    matchup = {}
    for c, lg in table.league_per100.items():
        if lg > 0:
            ratio = o.allowed_per100[c] / lg
            matchup[c] = 1.0 + MATCHUP_WEIGHT * shrink * (ratio - 1.0)
    # pace is already part of 'allowed per 100' normalisation, so it is applied separately and only once
    return pace_factor, matchup
