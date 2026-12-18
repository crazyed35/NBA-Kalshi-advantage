import asyncio
from typing import Any

import httpx

from . import cache
from .config import HTTP_CONCURRENCY

# One client and concurrency limiter per event loop: the board is built on a worker thread's own loop (so the
# web server stays responsive), while the bet tracker's /api/markets runs on the server's loop.
_per_loop: dict = {}


def _for_loop():
    loop = asyncio.get_running_loop()
    st = _per_loop.get(loop)
    if st is None:
        st = _per_loop[loop] = (httpx.AsyncClient(timeout=25, headers={"Accept": "application/json"}),
                                asyncio.Semaphore(HTTP_CONCURRENCY))
    return st


def client() -> httpx.AsyncClient:
    return _for_loop()[0]


async def get_json(url: str, params: dict | None = None, ttl: float = 60, store: bool = True) -> Any:
    key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
    hit = cache.get(key, ttl) if store else None
    if hit is not None:
        return hit
    async with _for_loop()[1]:
        for attempt in range(3):
            try:
                r = await client().get(url, params=params)
                if r.status_code == 429 or r.status_code >= 500:
                    raise httpx.HTTPStatusError("retryable", request=r.request, response=r)
                r.raise_for_status()
                data = r.json()
                if store:
                    cache.put(key, data, size=len(r.content))
                return data
            except (httpx.HTTPError, ValueError):
                if attempt == 2:
                    raise
                await asyncio.sleep(1.5 * (attempt + 1))
