# Weekly tune-up · 2026-12-14 09:25 UTC

**4 setting(s) changed.** A change is kept only if it predicted the most recent games better than the current setting, and each setting can move only a small step per week.

- Season bundle: 370 finished games through 2026-12-13 (history_2027.json.gz)

## DraftKings vs model
- book.json: kept weight 0.9 (best on older games 0.9; recent-games Brier 0.14118 vs 0.14118 for 0.9)

## Teammate usage
- teammates.json: pts usage share 0.634 → **0.629** (recent Brier 0.14507 → 0.14507)
- teammates.json: reb usage share 0.653 → **0.634** (recent Brier 0.14196 → 0.14194)

## Play styles
- playtypes.json: kept weight 1.0 (recent Brier 0.14430 vs 0.14430 for 1.0)

## Defense vs position
- dvp.json: kept team (1.0, 15.0) (recent Brier 0.14449 vs 0.14449 for (1.0, 15.0))

## Rest / travel / injuries (game lines)
- situational.json: margin effects updated (hca +1.70→+1.67, b2b_home -1.51→-1.45, b2b_away +1.02→+1.05, three_in_four_home -0.78→-0.70, three_in_four_away +0.32→+0.34, altitude +0.66→+0.65, road_trip_away +0.04→+0.03); recent RMSE 14.03 → 14.03
- situational.json: total effects updated (b2b_any -0.26→-0.17, altitude +1.74→+1.72); recent RMSE 17.27 → 17.27

