"""Tiny TTL cache backed by JSON files so restarts don't re-hit the APIs."""
import hashlib
import json
import os
import time
from typing import Any, Optional

from .config import CACHE_DIR

os.makedirs(CACHE_DIR, exist_ok=True)
_mem: dict[str, tuple[float, Any]] = {}


def _path(key: str) -> str:
    return os.path.join(CACHE_DIR, hashlib.sha1(key.encode()).hexdigest() + ".json")


def get(key: str, ttl: float) -> Optional[Any]:
    now = time.time()
    hit = _mem.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    p = _path(key)
    try:
        if now - os.path.getmtime(p) < ttl:
            with open(p) as fh:
                val = json.load(fh)
            _mem[key] = (os.path.getmtime(p), val)
            return val
    except (OSError, ValueError):
        pass
    return None


def put(key: str, val: Any) -> None:
    _mem[key] = (time.time(), val)
    try:
        with open(_path(key), "w") as fh:
            json.dump(val, fh)
    except OSError:
        pass
