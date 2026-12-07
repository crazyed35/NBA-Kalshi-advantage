# Weekly tune-up · 2026-12-07 08:29 UTC

**5 setting(s) changed.** A change is kept only if it predicted the most recent games better than the current setting, and each setting can move only a small step per week.

- Season bundle: 336 finished games through 2026-12-06 (history_2027.json.gz)

## DraftKings vs model
- book.json: kept weight 0.9 (best on older games 0.9; recent-games Brier 0.13973 vs 0.13973 for 0.9)

## Teammate usage
- teammates.json: pts usage share 0.664 → **0.634** (recent Brier 0.15368 → 0.15367)
- teammates.json: ast usage share 0.676 → **0.66** (recent Brier 0.14255 → 0.14251)
- teammates.json: fg3m usage share 0.438 → **0.429** (recent Brier 0.14519 → 0.14519)

## Play styles
- playtypes.json: kept weight 1.0 (recent Brier 0.14679 vs 0.14679 for 1.0)

## Defense vs position
- dvp.json: kept team (1.0, 15.0) (recent Brier 0.14686 vs 0.14686 for (1.0, 15.0))

## Rest / travel / injuries (game lines)
- situational.json: margin effects updated (hca +1.74→+1.70, b2b_home -1.58→-1.51, b2b_away +0.95→+1.02, three_in_four_home -0.89→-0.78, three_in_four_away +0.31→+0.32, altitude +0.73→+0.66, road_trip_away +0.06→+0.04, injury +0.46→+0.45); recent RMSE 12.24 → 12.23
- situational.json: total effects updated (b2b_any -0.34→-0.26, altitude +1.77→+1.74, injury_sum +0.10→+0.12); recent RMSE 17.19 → 17.19

