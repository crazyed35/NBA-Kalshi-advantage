"""Tunable settings. Override any of these with environment variables of the same name."""
import os


def _f(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


KALSHI_BASE = os.environ.get("KALSHI_BASE", "https://api.elections.kalshi.com/trade-api/v2")
ESPN_SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ESPN_WEB = "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba"

# ESPN labels seasons by the year they end in (2026-27 -> 2027).
CURRENT_SEASON = int(os.environ.get("CURRENT_SEASON", 2027))

# Kalshi taker fee: ceil(rate * P * (1-P)) per contract, rounded up to the cent.
KALSHI_TAKER_FEE_RATE = _f("KALSHI_TAKER_FEE_RATE", 0.07)

# Model knobs
RATE_HALF_LIFE_GAMES = _f("RATE_HALF_LIFE_GAMES", 12)     # recency decay for per-minute rates
MINUTES_HALF_LIFE_GAMES = _f("MINUTES_HALF_LIFE_GAMES", 5)  # recency decay for minutes
PRIOR_SEASON_WEIGHT = _f("PRIOR_SEASON_WEIGHT", 0.35)      # how much a last-season game counts vs a current one
ENV_SHRINK = _f("ENV_SHRINK", 0.6)                          # how much of the Vegas environment signal to trust
DISPERSION_SCALE = _f("DISPERSION_SCALE", 1.15)                # global variance inflation (tuned by backtest)

MATCHUP_WEIGHT = _f("MATCHUP_WEIGHT", 1.0)                    # share of opponent-allowed deviation to apply
MATCHUP_PRIOR_GAMES = _f("MATCHUP_PRIOR_GAMES", 8)          # shrink opponent profile toward league avg early in season

# Concurrency / caching
HTTP_CONCURRENCY = int(os.environ.get("HTTP_CONCURRENCY", 8))
CACHE_DIR = os.environ.get("CACHE_DIR", os.path.join(os.path.dirname(__file__), "..", ".cache"))
