import asyncio
from typing import Any

import httpx

from . import cache
from .config import HTTP_CONCURRENCY

_sem = asyncio.Semaphore(HTTP_CONCURRENCY)
_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=25, headers={"Accept": "application/json"})
    return _client


async def get_json(url: str, params: dict | None = None, ttl: float = 60, store: bool = True) -> Any:
    key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
    hit = cache.get(key, ttl) if store else None
    if hit is not None:
        return hit
    async with _sem:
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
