# NBA Kalshi Edge

A website that finds mispriced Kalshi NBA markets. Every bet it lists is a Kalshi contract; DraftKings lines,
RotoWire lineups and our own model are only used to work out the fair price.

- **Player props:** points, rebounds, assists, threes, PRA, Pts+Reb, Pts+Ast, Reb+Ast.
- **Game lines:** winner, spread and total.
- **Arbitrage:** ladder combinations that pay at least $1 for under $1.
- **Overs and unders:** buying YES on an "N+" market is the over, buying NO is the under. The Bet filter shows only
  one or the other.
- **Line gaps:** where Kalshi's ladder puts a player's 50/50 line vs DraftKings'. A higher Kalshi line means its
  overs are overvalued (unders cheap), and vice versa.

## Run it

```bash
pip install -r requirements.txt
uvicorn app.main:app --port 8000
# open http://localhost:8000. The first board takes about 30-45 s (it downloads the season's box scores, then caches them)
```

The server rebuilds the board every 60 s (`REFRESH_SECONDS`) and always serves the last good copy.
`GET /api/board` returns all of it as JSON.

Outbound hosts it needs: `api.elections.kalshi.com`, `site.api.espn.com`, `site.web.api.espn.com`,
`sports.core.api.espn.com` (DraftKings prop lines), `www.rotowire.com` (lineups), `api.pbpstats.com`, and
`ntfy.sh` if alerts are on.

## Bet tracker

Press **＋ Track this bet** in any prop or game view after placing the bet on Kalshi, and record your fill price
and contracts (the Kalshi fee is filled in). The **My bets** tab shows your record, profit/loss and ROI, what the
site's EV predicted vs what happened, and the current Kalshi price of open bets. Open bets settle automatically
from Kalshi's results (`/api/markets`). Bets are stored in your browser: use **Backup** / **Restore** (JSON) to
keep them safe or move devices, and **Export CSV** for a spreadsheet.

**Parlays.** Track each leg as its own bet, then tick 2 or more bets in My bets and press **Combine into a parlay**.
Enter what you staked and the total payout (it is pre-filled from the legs' Kalshi prices). The parlay settles from
its legs: any leg loses → lost, all legs win → won. It shows our chance when placed (legs multiplied together,
with a warning for same-game legs, which are linked) and the market's live chance while it's open. Tick
"I only bet these legs inside the parlay" so the legs' own prices don't count twice in your record and profit.

## Themes

The 🎨 Theme button switches between Auto / Light / Dark, a Winter theme (with optional falling snow), and the
colours of any of the 30 NBA teams. Accent colours are checked for readable contrast. Saved per browser. New visitors start on dark Winter with snow.

## Weekly tune-up (self-tuning)

A GitHub Action (`.github/workflows/weekly.yml`) runs `python -m app.weekly` every Monday at 07:00 UTC (2 AM
Eastern). It refreshes this season's game bundle, then re-tunes the settings the backtests chose (`book.json`,
`teammates.json`, `playtypes.json`, `dvp.json`, `situational.json`) on all but the most recent 20% of this
season's games, and scores old vs new on those recent games. A new value is kept only if it predicts them better,
and each can move only a small step per week. The tests must still pass, then it commits the changes plus
`data/weekly_report.md` (what changed and why) and Render redeploys. Run it any time from the Actions tab
("Run workflow"), or locally with `python -m app.weekly --dry-run`. Undo a week by reverting its commit.

## Fast loading

- This season's finished games ship in `data/history_2027.json.gz`, so a cold start only fetches games since the
  bundle (first board in ~10s instead of ~40s). Refresh it now and then with `python -m app.rebundle` and commit.
- The board JSON is gzip-compressed (~2.2 MB → ~0.3 MB).
- A service worker (`static/sw.js`) caches the page, and the browser keeps the last board, so a return visit opens
  in about a second even while the free Render server is waking up. The status line says "Saved copy from …"
  until fresh odds arrive.

## Our picks

For each upcoming game, the **Our picks** tab lists:

- **Solid picks** (grouped by stat: points, rebounds, assists, threes, PRA; up to 2 per stat per game): win at least 40% of the time (fair probability), EV above 0.5¢
  after fees, and pass three forward-looking checks: DraftKings prices it above Kalshi; tonight's projection
  clears the line by at least 0.25 standard deviations; and projected minutes are within 8% of the last-10
  average (so the role that produced past results is still there). Matchup, teammates out and line movement
  rank them further. Hit streaks never qualify a pick on their own: a streak 25+ points above tonight's fair
  probability is flagged "hot streak, expect it to cool off". Each pick lists its reasons.
- **Deep shots** (same stat groups, up to 2 per stat per game): long shots, 5–40% to hit, that are still priced below fair odds. Shows the chance
  and the payout multiple; most lose, so stake small.
- **🏆 Top 3 of the night:** our 3 favorite Solid picks and 3 favorite Deep shots across every game (one per
  player, ranked by EV plus the evidence behind it). They also carry a 🏆 wherever else they appear.
- **Best by stat:** for each night, the best 1–2 Solid picks and 1–2 Deep shots for Points, Rebounds, Assists,
  PRA and Threes across every game. When nothing qualifies it says there's nothing super favorable tonight; when
  Kalshi hasn't posted a game's props yet it says so.
- **Shot rating:** every pick and best-EV line is labelled with a basketball shot that NBA players make about as
  often as the bet hits: 🔨 uncontested dunk (88%+), 🎯 free throw (74%+), 🧈 wide-open layup (58%+), 🪶 open
  floater (44%+), 📐 wide-open corner three (36%+), 🏹 above-the-break three (28%+), 😬 contested step-back three
  (20%+), 🚀 logo three (10%+), 🙏 half-court heave (under 10%). A legend sits in the pick-record box. Solid picks sit on the left and Deep shots on the right, one row per stat
  (points, rebounds, assists, threes, PRA) so each stat starts on the same line on both sides, with Best EV
  lines underneath.
- **Our pick record** (top of the tab): hit rate, expected hit rate, and profit/ROI on $1 a pick after fees, for
  Solid picks and Deep shots separately (all time / 7 / 30 days), plus recent results and CSV export. Each pick is
  logged in your browser the first time it's shown, at that price, and graded automatically from Kalshi's final
  result. The free server's disk is wiped when it sleeps, so the record lives in the browser like My bets: it
  only counts picks shown while the site was open there.
- Both need grade A or B, the player expected to play, and an edge that doesn't hinge on a teammate's status.
  Games where nothing qualifies say so: passing is a pick too.
- **Best EV lines** (top 5): the highest-EV props and game lines in that game, whatever the signals say.

The trend signals are there to explain and rank, not because they beat the price: in backtests, DraftKings' line
already contains most of what recent form tells you.

## Game picks

The **Game picks** tab (after Game lines) does the same for spreads, totals and winners, with just two sections
per night: **Solid picks** (40%+ to hit, positive EV after fees, DraftKings' price behind it and our team-ratings
model independently agreeing with points of room) on the left and **Deep shots** (5–40%, positive EV, our model not
arguing against it) on the right. At most one pick per game per market type and five per side; games without a
DraftKings line yet are left out. Each pick says the bet in plain English (e.g. "BOS +5.5 (DET doesn't win by
6+)"), shows its shot rating and the reasons (DraftKings price, model projection, rest, injuries), and is logged
in its own **Game pick record**. Game lines are priced efficiently, so empty columns are normal.

## Matchups and play styles

The **Matchups** tab shows, for each team on the board:

- **Defense vs position:** what PGs, SGs, SFs, PFs and Cs have put up per game against them (e.g. assists
  allowed to centers), with the per-possession NBA rank.
- **Defense vs shot type:** points allowed per game on rim finishes (cuts, rolls, lobs), drives, pull-ups,
  spot-up jumpers and putbacks; pull-up vs catch-and-shoot threes; assists on rim finishes and threes.
- **How they defend each action:** pick-and-roll ball handler, isolation, post-ups, cuts, spot-up & off-screen
  jumpers, transition and putbacks: how often opponents run each against this defense (per 100 possessions), the
  points per shot allowed (with NBA rank), and how often tonight's opponent runs it. Estimated from ESPN shot
  labels, shot distance and the game clock (iso = step-backs and long fadeaways/turnarounds; post = hooks and short
  turnarounds; cuts = ESPN's "cutting" shots; transition = shots within 7 seconds of a defensive rebound or steal).
  Each points-per-shot number has a trust tag from a split-half test: offenses' action habits are steady
  (0.6–0.85), defensive efficiency has some signal for cuts, transition, pick-and-roll and isolation (0.3–0.5) and
  is mostly noise for post-ups, spot-ups and putbacks.

These come from ESPN play-by-play shot labels (`app/playtypes.py`). ESPN doesn't tag pick-and-roll and NBA.com's
tracking data (which does) can't be reached from here or from Render, so the pick-and-roll rate is a proxy:
guards' pull-ups and drives plus guard-to-big assisted rim finishes. What the tests say
(`python -m app.backtest_playtypes`, `python -m app.backtest_dvp`):

- Position splits still don't beat the team-wide opponent adjustment, so projections use team-level rates.
- Matching a player's shot diet against the defense's weak spots is applied (weight 1.0), but it barely moves
  accuracy (Brier 0.15030 either way). Each prop's drawer shows the shot diet and a note when it matters.
- Pick-and-roll rate is a stable team trait (first-half vs second-half correlation 0.84); shot types allowed are
  moderately stable (0.4–0.65); "defense vs pick-and-roll-heavy teams" is noise (≈ 0), shown for context only.

## Injuries

Every prop shows the player's designation when he's on a report (OUT, D = doubtful, Q = questionable,
DTD/GTD, P = probable) with our call on whether he plays. The **Injuries** tab lists each game's report with:

- **Our call:** starts from RotoWire's play % (or ESPN's status when RotoWire hasn't listed him) and shifts it
  by the player's history from box scores: how many games in a row he's missed, how often he's played in his
  last 20 team games, and how often he sits on back-to-backs. A durable player trends up; one who's been in
  and out trends down. Fit: `python -m app.availability --fit` (test Brier 0.068 vs 0.086 for a flat rate).
- **Impact if they play or sit:** always filled in. Big / Some / Little impact from the player's role this
  season (minutes, points, share of team points when they play), e.g. "Little impact either way: 14 min, 4.7 pts
  (4% of team points); teammates' minutes and usage barely change". Notes when the team has already gone 3+
  games without them (recent numbers already reflect the absence).
- **Boosts:** teammates whose prop projections rise when the player sits.

Props are graded down when the player is uncertain (grade C below 60% to play). If an edge only exists because
an uncertain teammate sits (or plays), the prop says "⚠ needs teammate out/in" and shows the EV both ways. Use
the props tab's **Injuries** filter to hide either kind.

ESPN doesn't keep old *pregame* injury reports, so the history model learns from who actually appeared, not
from how past "questionable" tags turned out.

## Phone alerts

The server can push a notification to your phone when a pregame Kalshi market reaches 4¢+ EV per contract:

1. Install the free **ntfy** app (iOS / Android) and subscribe to a hard-to-guess topic name, e.g.
   `kalshi-edge-7f3k29`. Anyone who knows the name can read it, so don't use something obvious.
2. Set `NTFY_TOPIC` to that name (on Render: the service's **Environment** tab).
3. Test it with the **🔔 Get alerts** button on the site → **Send a test alert**.

Anyone can sign up from that button: it shows the topic name, app links, a QR code and a test button (limited to
once a minute, since a test goes to every subscriber).

| Variable | Default | Purpose |
|---|---|---|
| `NTFY_TOPIC` | (off) | ntfy topic to publish to |
| `ALERT_MIN_EV` | 0.04 | Minimum EV in dollars per $1 contract |
| `ALERT_GRADES` | A,B | Grades to alert on (C = thin data or model-only) |
| `ALERT_MAX_PER_RUN` | 5 | Cap per board refresh |

Each market alerts once, and again only if its EV rises another 3¢. Alerts only go out while the server is
awake (on Render's free plan, keep it awake with an uptime pinger).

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
| DraftKings props | Over/under and N+ milestone prices via ESPN's odds API, vig removed (over/under: normalised; milestones: power method, which takes more margin off longshots). Fair value = 90% DraftKings + 10% model; rungs DraftKings doesn't post are read off the model's distribution rescaled to their line | `app/sportsbook.py` |
| Lineups | RotoWire expected/confirmed starters and play probability (0-100%), used in place of ESPN's status where listed | `app/lineups.py` |
| Game fair value | Sportsbook line: no-vig DraftKings moneyline for winners; spread and total with normal error (13.8 / 18.1 points wide) | `app/games.py` |
| Game model (fallback / alerts) | Team ratings from box scores + home court + rest + altitude + injuries (player impact) | `app/games.py`, `app/situational.py` |
| Pricing | Kalshi taker fee `ceil(0.07·P·(1−P))`, EV per contract, Kelly fraction | `app/edge.py` |

## Backtests (rerun any time)

```bash
python -m app.backtest              # props: walk-forward, Kalshi ladder rungs, calibration by stat
python -m app.backtest_teammates    # teammate-absence effect, fit 2025-26 / test 2026-27   (--fit saves teammates.json)
python -m app.backtest_book         # DraftKings prop lines vs model, picks the blend weight (--fit saves book.json)
python -m app.backtest_games        # game model, situational effects vs model and vs Vegas  (--fit saves situational.json)
python -m pytest tests
```

Results so far (2026-27 season, out of sample):

- **DraftKings vs model (props):** even DraftKings' *opening* lines are about 2.4% more accurate (Brier) than
  the model on every stat, and well calibrated. When they disagree, results land on DraftKings' side. Best blend:
  90% DraftKings. So most real prop edges are Kalshi lagging the sportsbook, not the model out-predicting it.
- **Props (model alone):** 6-7% lower Brier score (a standard accuracy score for probabilities) than each player's last-10 hit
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
- **Injury data lags.** Availability comes from RotoWire and ESPN's injury statuses, which can trail breaking news. Refresh
  close to tip-off.
- **Injury backtests use hindsight.** They use who actually played, a stand-in for the final injury report.
- **Big disagreements get downgraded.** Props where the model disagrees with Kalshi by more than 15 points drop
  one grade, because that usually means missing information.
- **Not financial advice.**
