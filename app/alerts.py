"""Phone alerts for big edges, through ntfy (free push notifications: https://ntfy.sh, no account needed).

Set NTFY_TOPIC to a hard-to-guess name and subscribe to the same topic in the ntfy app. After each board
build, any pregame market whose EV is at least ALERT_MIN_EV (dollars per $1 contract, default 0.04 = 4c) and
that hasn't been sent yet is pushed, at most ALERT_MAX_PER_RUN per build. A market is sent again only if its EV
climbs another 3c above what was last sent.

    NTFY_TOPIC=my-secret-topic-123   (required; alerts are off without it)
    ALERT_MIN_EV=0.04
    ALERT_GRADES=A,B                 (which grades to send; C = thin data or model-only, off by default)
    NTFY_SERVER=https://ntfy.sh
"""
from __future__ import annotations

import logging
import os

from .http import client

log = logging.getLogger("edge.alerts")

TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
MIN_EV = float(os.environ.get("ALERT_MIN_EV", 0.04))
GRADES = {g.strip().upper() for g in os.environ.get("ALERT_GRADES", "A,B").split(",") if g.strip()}
MAX_PER_RUN = int(os.environ.get("ALERT_MAX_PER_RUN", 5))
SITE_URL = os.environ.get("RENDER_EXTERNAL_URL", "")
REALERT_STEP = 0.03

_sent: dict[str, float] = {}     # market key -> EV last sent


def enabled() -> bool:
    return bool(TOPIC)


def _candidates(board: dict) -> list[dict]:
    out = []
    for o in board.get("opportunities", []):
        if o.get("live"):
            continue
        out.append({"key": f"{o['ticker']}|{o['side']}", "ev": o["ev"], "grade": o.get("grade", "C"),
                    "title": f"{o['player']} {o['threshold']}+ {o['stat_label']}: {'UNDER (NO)' if o['side'] == 'NO' else 'OVER (YES)'} at {o['price'] * 100:.0f}c",
                    "body": f"{o['game']} · fair {o.get('fair_prob', o['model_prob']) * 100:.0f}% YES ("
                            + (f"DraftKings {o['book_prob'] * 100:.0f}%, " if o.get("book_prob") is not None else "no DraftKings line, ")
                            + f"model {o['model_prob'] * 100:.0f}%) · grade {o.get('grade', '?')}",
                    "url": o.get("kalshi_url")})
    for o in board.get("game_opportunities", []):
        if o.get("live"):
            continue
        out.append({"key": f"{o['ticker']}|{o['side']}", "ev": o["ev"], "grade": o.get("grade", "C"),
                    "title": f"{o['title']}: {o['side']} at {o['price'] * 100:.0f}c",
                    "body": f"{o.get('game', '')} · fair {o.get('fair_prob', 0) * 100:.0f}% · grade {o.get('grade', '?')}",
                    "url": o.get("kalshi_url") or "https://kalshi.com/sports/basketball"})
    return out


def pending(board: dict) -> list[dict]:
    """Markets that qualify and haven't been sent (or have improved by REALERT_STEP since)."""
    new = []
    for c in _candidates(board):
        if c["ev"] < MIN_EV or c["grade"] not in GRADES:
            continue
        last = _sent.get(c["key"])
        if last is None or c["ev"] >= last + REALERT_STEP:
            new.append(c)
    return sorted(new, key=lambda c: -c["ev"])


async def notify(board: dict) -> int:
    if not enabled():
        return 0
    sent = 0
    for c in pending(board)[:MAX_PER_RUN]:
        msg = {"topic": TOPIC, "title": f"+{c['ev'] * 100:.0f}c EV - {c['title']}", "message": c["body"],
               "tags": ["basketball"], "priority": 4 if c["ev"] >= 2 * MIN_EV else 3}
        actions = []
        if c.get("url"):
            msg["click"] = c["url"]
            actions.append({"action": "view", "label": "Kalshi", "url": c["url"]})
        if SITE_URL:
            actions.append({"action": "view", "label": "Board", "url": SITE_URL})
        if actions:
            msg["actions"] = actions
        try:
            r = await client().post(SERVER, json=msg)
            r.raise_for_status()
            _sent[c["key"]] = c["ev"]
            sent += 1
        except Exception as e:  # never let alerts break the board
            log.warning("ntfy alert failed: %s", e)
            break
    return sent
