# Weekly tune-up · 2026-12-28 08:17 UTC

**1 setting(s) changed.** A change is kept only if it predicted the most recent games better than the current setting, and each setting can move only a small step per week.

- Season bundle: 478 finished games through 2026-12-27 (history_2027.json.gz)

## DraftKings vs model
- book.json: kept weight 0.8 (best on older games 0.8; recent-games Brier 0.13758 vs 0.13758 for 0.8)

## Teammate usage
- teammates.json: ast usage share 0.66 → **0.646** (recent Brier 0.14091 → 0.14090)

## Play styles
- playtypes.json: kept weight 1.0 (recent Brier 0.14651 vs 0.14652 for 0.5)

## Defense vs position
- dvp.json: kept team (1.0, 15.0) (recent Brier 0.14644 vs 0.14644 for (1.0, 15.0))

## Rest / travel / injuries (game lines)
- situational.json: kept margin effects (recent RMSE 15.27 vs 15.28)
- situational.json: kept total effects (recent RMSE 16.98 vs 16.98)

