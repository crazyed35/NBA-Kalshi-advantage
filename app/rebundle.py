"""Refresh the bundled current-season history so cold starts don't re-download every game from ESPN.

    python -m app.rebundle            # writes data/history_2027.json.gz; commit it and Render redeploys
"""
from __future__ import annotations

import asyncio
import time

from . import history as H

SEASON = 2027


async def main() -> None:
    t = time.time()
    games = await H.season_games(season=SEASON)
    print(f"{len(games)} finished games through {games[-1].date if games else '-'} in {time.time() - t:.0f}s")
    print(H.save_bundled(SEASON, games))


if __name__ == "__main__":
    asyncio.run(main())
