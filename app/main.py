"""Web server: JSON API + static single-page front end.

    uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import traceback

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import alerts
from .pipeline import build_board

log = logging.getLogger("edge")
REFRESH_SECONDS = int(os.environ.get("REFRESH_SECONDS", 60))
STATIC = os.path.join(os.path.dirname(__file__), "..", "static")

app = FastAPI(title="NBA Kalshi Edge")
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)   # the board is ~2 MB of JSON; ~10x smaller
_state = {"board": None, "error": None, "building": False, "last_ok": 0.0}
_lock = asyncio.Lock()


async def _refresh() -> None:
    async with _lock:
        _state["building"] = True
        try:
            _state["board"] = await build_board()
            _state["error"] = None
            _state["last_ok"] = time.time()
            n = await alerts.notify(_state["board"])
            if n:
                log.info("sent %d alert(s)", n)
        except Exception as e:  # keep serving the last good board
            _state["error"] = f"{type(e).__name__}: {e}"
            log.error(traceback.format_exc())
        finally:
            _state["building"] = False


async def _loop() -> None:
    while True:
        await _refresh()
        await asyncio.sleep(REFRESH_SECONDS)


@app.on_event("startup")
async def _startup() -> None:
    asyncio.create_task(_loop())


@app.get("/api/board")
async def board():
    if _state["board"] is None:
        return JSONResponse({"status": "building", "error": _state["error"]}, status_code=202)
    return {"status": "ok", "stale_seconds": round(time.time() - _state["last_ok"]), "building": _state["building"],
            "error": _state["error"], **_state["board"]}


@app.post("/api/refresh")
async def refresh():
    if not _state["building"]:
        asyncio.create_task(_refresh())
    return {"status": "refreshing"}


@app.get("/healthz")
async def healthz():
    return {"ok": True, "board_ready": _state["board"] is not None, "alerts": alerts.enabled()}


@app.get("/api/alerts")
async def alerts_config():
    """What the sign-up panel needs: whether alerts are on, and the ntfy topic to subscribe to."""
    return {"enabled": alerts.enabled(), "topic": alerts.TOPIC or None, "server": alerts.SERVER,
            "min_ev": alerts.MIN_EV, "grades": sorted(alerts.GRADES)}


_last_test = {"t": 0.0}


@app.post("/api/test-alert")
async def test_alert():
    """Send one test notification to the configured ntfy topic (at most once a minute, since it goes to everyone)."""
    if not alerts.enabled():
        return JSONResponse({"ok": False, "error": "NTFY_TOPIC is not set"}, status_code=400)
    if time.time() - _last_test["t"] < 60:
        return JSONResponse({"ok": False, "error": "A test was just sent. Try again in a minute."}, status_code=429)
    _last_test["t"] = time.time()
    r = await alerts.client().post(alerts.SERVER, json={"topic": alerts.TOPIC, "title": "NBA Kalshi Edge test",
                                                        "message": "Alerts are working.", "tags": ["basketball"]})
    return {"ok": r.status_code < 300}


@app.get("/api/markets")
async def market_status(tickers: str = ""):
    """Current status / result / prices of Kalshi markets, for the bet tracker. `tickers` is comma-separated."""
    from .config import KALSHI_BASE
    from .http import get_json
    want = [t.strip() for t in tickers.split(",") if t.strip()][:200]
    out = {}
    for i in range(0, len(want), 50):
        chunk = want[i:i + 50]
        try:
            data = await get_json(f"{KALSHI_BASE}/markets", {"tickers": ",".join(chunk), "limit": 100}, ttl=60)
        except Exception as e:
            return JSONResponse({"error": f"Kalshi lookup failed: {e}"}, status_code=502)
        for m in data.get("markets", []):
            f = lambda k: float(m[k]) if m.get(k) not in (None, "") else None
            out[m["ticker"]] = {"status": m.get("status"), "result": m.get("result") or None,
                                "yes_bid": f("yes_bid_dollars"), "yes_ask": f("yes_ask_dollars"),
                                "no_bid": f("no_bid_dollars"), "no_ask": f("no_ask_dollars"),
                                "last": f("last_price_dollars"), "close_time": m.get("close_time"),
                                "title": m.get("title"), "final_value": m.get("expiration_value")}
    return {"markets": out}


@app.get("/")
async def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/sw.js")
async def service_worker():
    """Served from the root so it can cache the page itself (scope /)."""
    return FileResponse(os.path.join(STATIC, "sw.js"), media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
