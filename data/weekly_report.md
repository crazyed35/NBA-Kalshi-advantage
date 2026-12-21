# Weekly tune-up · 2026-12-21 08:13 UTC

**2 setting(s) changed.** A change is kept only if it predicted the most recent games better than the current setting, and each setting can move only a small step per week.

- Season bundle: 425 finished games through 2026-12-20 (history_2027.json.gz)

## DraftKings vs model
- book.json: DraftKings weight 0.9 → **0.8** (recent-games Brier 0.13840 → 0.13839)

## Teammate usage
- teammates.json: reb usage share 0.634 → **0.627** (recent Brier 0.14408 → 0.14408)

## Play styles
- playtypes.json: kept weight 1.0 (recent Brier 0.14740 vs 0.14740 for 1.0)

## Defense vs position
- dvp.json: kept team (1.0, 15.0) (recent Brier 0.14663 vs 0.14663 for (1.0, 15.0))

## Rest / travel / injuries (game lines)
- situational.json: kept margin effects (recent RMSE 14.01 vs 14.01)
- situational.json: kept total effects (recent RMSE 16.76 vs 16.77)

