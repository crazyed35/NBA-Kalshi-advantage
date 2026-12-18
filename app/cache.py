"""Tiny TTL cache backed by JSON files so restarts don't re-hit the APIs.

Only small responses are also kept in memory (and at most MEM_ENTRIES of them), so the server fits in a
512 MB host. Large ones (box scores, game logs) are re-read from disk when needed.
"""
import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Optional

from .config import CACHE_DIR

os.makedirs(CACHE_DIR, exist_ok=True)
MEM_MAX_BYTES = 64_000
MEM_ENTRIES = 1500
_mem: "OrderedDict[str, tuple[float, Any]]" = OrderedDict()
_lock = threading.Lock()      # the board builds on a worker thread while the web server also reads the cache


def _path(key: str) -> str:
    return os.path.join(CACHE_DIR, hashlib.sha1(key.encode()).hexdigest() + ".json")


def _remember(key: str, ts: float, val: Any) -> None:
    with _lock:
        _mem[key] = (ts, val)
        _mem.move_to_end(key)
        while len(_mem) > MEM_ENTRIES:
            _mem.popitem(last=False)


def get(key: str, ttl: float) -> Optional[Any]:
    now = time.time()
    with _lock:
        hit = _mem.get(key)
        if hit and now - hit[0] < ttl:
            _mem.move_to_end(key)
            return hit[1]
    p = _path(key)
    try:
        st = os.stat(p)
        if now - st.st_mtime < ttl:
            with open(p) as fh:
                val = json.load(fh)
            if st.st_size <= MEM_MAX_BYTES:
                _remember(key, st.st_mtime, val)
            return val
    except (OSError, ValueError):
        pass
    return None


def put(key: str, val: Any, size: int = 0) -> None:
    if size <= MEM_MAX_BYTES:
        _remember(key, time.time(), val)
    path = _path(key)
    tmp = f"{path}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w") as fh:
            json.dump(val, fh)
        os.replace(tmp, path)          # atomic: a reader never sees a half-written file
    except OSError:
        pass
