"""Web server: JSON API + static single-page front end.

    uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import threading
import time
import traceback

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import alerts
from .pipeline import build_board

log = logging.getLogger("edge")
REFRESH_SECONDS = int(os.environ.get("REFRESH_SECONDS", 60))
IDLE_REFRESH_SECONDS = int(os.environ.get("IDLE_REFRESH_SECONDS", 300))   # nobody has looked for 10 minutes
STATIC = os.path.join(os.path.dirname(__file__), "..", "static")

app = FastAPI(title="NBA Kalshi Edge")
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)   # the board is ~2 MB of JSON; ~10x smaller
_state = {"board": None, "error": None, "building": False, "last_ok": 0.0, "last_view": 0.0,
          "body": None, "gz": None, "etag": None}
_lock = asyncio.Lock()

# The board is built on its own thread with its own event loop. Building is CPU-heavy, and on a small host
# (Render's free plan gets a fraction of one CPU) doing it on the web server's loop froze every request,
# including Render's health checks, for many seconds at a time.
_worker = {"loop": None}


def _worker_loop() -> asyncio.AbstractEventLoop:
    if _worker["loop"] is None:
        loop = asyncio.new_event_loop()
        threading.Thread(target=loop.run_forever, name="board-builder", daemon=True).start()
        _worker["loop"] = loop
    return _worker["loop"]


def _encode(obj) -> str:
    """json.dumps in small pieces. One big dumps holds Python's lock for the whole ~2 MB board, freezing the
    web server's thread meanwhile; item by item, it gets a turn every few milliseconds."""
    if isinstance(obj, dict):
        return "{" + ",".join(json.dumps(str(k)) + ":" + _encode(v) for k, v in obj.items()) + "}"
    if isinstance(obj, list) and len(obj) > 20:
        return "[" + ",".join(json.dumps(x, separators=(",", ":")) for x in obj) + "]"
    return json.dumps(obj, separators=(",", ":"))


async def _build_and_encode():
    """Runs on the worker loop: build the board, then serialise + gzip it once for every viewer."""
    b = await build_board()
    body = _encode(b).encode()
    z = gzip.compress(body, compresslevel=6)     # zlib lets other threads run while it compresses
    return b, body, z


async def _refresh() -> None:
    async with _lock:
        _state["building"] = True
        try:
            fut = asyncio.run_coroutine_threadsafe(_build_and_encode(), _worker_loop())
            board_, body, gz = await asyncio.wrap_future(fut)
            _state.update(board=board_, body=body, gz=gz, etag=f'"{int(time.time() * 1000):x}"')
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
        # refresh every minute while someone is looking; every 5 minutes otherwise (saves the small CPU)
        idle = time.time() - _state["last_view"] > 600
        await asyncio.sleep(IDLE_REFRESH_SECONDS if idle else REFRESH_SECONDS)


@app.on_event("startup")
async def _startup() -> None:
    asyncio.create_task(_loop())


@app.get("/api/board")
async def board(request: Request):
    """The pre-encoded board. Live status (age, refreshing, last error) travels in X- headers so the big body
    is built once per refresh, and a browser that already has this version gets a 304 with no body."""
    _state["last_view"] = time.time()
    if _state["board"] is None:
        return JSONResponse({"status": "building", "error": _state["error"]}, status_code=202)
    hdr = {"X-Stale-Seconds": str(round(time.time() - _state["last_ok"])), "X-Building": "1" if _state["building"] else "0",
           "X-Error": (_state["error"] or "")[:200].encode("ascii", "replace").decode(), "ETag": _state["etag"],
           "Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
    if request.headers.get("if-none-match") == _state["etag"]:
        return Response(status_code=304, headers=hdr)
    if "gzip" in request.headers.get("accept-encoding", ""):
        return Response(_state["gz"], media_type="application/json", headers={**hdr, "Content-Encoding": "gzip"})
    return Response(_state["body"], media_type="application/json", headers=hdr)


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
    _state["last_view"] = time.time()
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/sw.js")
async def service_worker():
    """Served from the root so it can cache the page itself (scope /)."""
    return FileResponse(os.path.join(STATIC, "sw.js"), media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
