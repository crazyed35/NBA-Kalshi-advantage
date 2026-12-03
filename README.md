# NBA Kalshi Edge

A website that compares Kalshi's NBA markets with model probabilities and shows where the price looks wrong
after Kalshi's taker fee.

- **Player props:** points, rebounds, assists, threes, PRA, Pts+Reb, Pts+Ast, Reb+Ast.
- **Game lines:** winner, spread and total.
- **Arbitrage:** ladder combinations that pay at least $1 for under $1.

## Run it

```bash
pip install -r requirements.txt
uvicorn app.main:app --port 8000
# open http://localhost:8000. The first board takes about 30-45 s (it downloads the season's box scores, then caches them)
```

The server rebuilds the board every 60 s (`REFRESH_SECONDS`) and always serves the last good copy.
`GET /api/board` returns all of it as JSON.

Outbound hosts it needs: `api.elections.kalshi.com`, `site.api.espn.com`, `site.web.api.espn.com`,
`api.pbpstats.com`.

## Host it free on Render

`render.yaml` sets up a free Render web service:

1. On render.com, choose **New → Blueprint** and pick this repo.
2. Click **Apply**.

It uses about 180 MB of the free plan's 512 MB. The free plan sleeps after 15 minutes without visitors. The
first visit after that takes about a minute: Render wakes the service, then the board rebuilds. Last season's box
scores ship in `data/history_2026.json.gz`; this season's are downloaded at startup (about 15 s).

To refresh the bundled season file after a season ends: `python -c "import asyncio;from app import history as H;
H.save_bundled(2027, asyncio.run(H.season_games(season=2027)))"`, then add 2027 to `SEASON_WINDOWS` with its end date.

## How the numbers are made

| Piece | Method | Where |
|---|---|---|
| Player rates | Per-minute rates from game logs, weighted toward recent games and by minutes, with last season mixed in at a discount | `app/model.py` |
| Minutes | Weighted toward recent games; trimmed for blowout risk when the spread is 7+ points | `app/model.py` |
| Game environment | Points: Vegas implied team total. Other stats: PBPStats pace × what the opponent allows per 100 possessions | `app/model.py`, `app/pbpstats.py` |
| Defense vs. position | Computed from box scores (per possession, by role-split position); shown for reference. Backtest: did not beat team-level, so not applied (`python -m app.backtest_dvp`) | `app/dvp.py` |
| Teammates out | Missing teammates' share of points/rebounds/assists/threes is redistributed; players absorb about 65% of a proportional share (about 45% for threes) | `app/teammates.py` |
| Distribution | Negative binomial, with variance taken from the player's own game-to-game spread | `app/model.py` |
| Game fair value | Sportsbook line: no-vig DraftKings moneyline for winners; spread and total with normal error (13.8 / 18.1 points wide) | `app/games.py` |
| Game model (fallback / alerts) | Team ratings from box scores + home court + rest + altitude + injuries (player impact) | `app/games.py`, `app/situational.py` |
| Pricing | Kalshi taker fee `ceil(0.07·P·(1−P))`, EV per contract, Kelly fraction | `app/edge.py` |

## Backtests (rerun any time)

```bash
python -m app.backtest              # props: walk-forward, Kalshi ladder rungs, calibration by stat
python -m app.backtest_teammates    # teammate-absence effect, fit 2025-26 / test 2026-27   (--fit saves teammates.json)
python -m app.backtest_games        # game model, situational effects vs model and vs Vegas  (--fit saves situational.json)
python -m pytest tests
```

Results so far (2026-27 season, out of sample):

- **Props:** 6-7% lower Brier score (a standard accuracy score for probabilities) than each player's last-10 hit
  rate, on every stat. Calibrated within about 1.5 points from 5% to 95%.
- **Teammates out:** when more than 10% of a team's production sat out, error dropped 4-5% on points, rebounds
  and assists.
- **Game lines:** the closing line beats the box-score model and every blend of the two, so game-market edges come
  from Kalshi drifting away from the sportsbook price (usually 0-2¢).
- **Back-to-backs:** small effects that Vegas already prices. Player props get no back-to-back penalty (the data
  doesn't support one).

## Settings

Environment variables (see `app/config.py`, `app/games.py`):

| Variable | Default | Purpose |
|---|---|---|
| `DISPERSION_SCALE` | 1.15 | Widens every prop distribution (tuned by backtest) |
| `MATCHUP_WEIGHT` | 1.0 | How much of the opponent effect to apply |
| `GAME_VEGAS_WEIGHT` | 1.0 | Weight on the sportsbook line in game fair value |
| `KALSHI_TAKER_FEE_RATE` | 0.07 | Kalshi taker fee rate |
| `REFRESH_SECONDS` | 60 | How often the server rebuilds the board |

## Caveats

- **Pregame only.** Started games are hidden by default.
- **Injury data lags.** Availability comes from ESPN's injury statuses, which can trail breaking news. Refresh
  close to tip-off.
- **Injury backtests use hindsight.** They use who actually played, a stand-in for the final injury report.
- **Big disagreements get downgraded.** Props where the model disagrees with Kalshi by more than 15 points drop
  one grade, because that usually means missing information.
- **Not financial advice.**
