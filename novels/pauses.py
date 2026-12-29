"""Which novel sites a search leaves out for a while, because they did not answer in the last searches.

The rule and the figures are the comics' (sites/search_orchestrator.py ProbeFailureCache), kept apart: a
site's novels never speak against its comics, and the app has to end a pause while a search is running
(its "Ask it now", aio_core/search.py), which that module could not do: it loads every site. A pause that
ends here is seen by the search at its next look (aio_search_cli.py _NovelSearch, sites/check_feed.py).

One small file for all sites, read anew for every question. Two processes that write in the same moment
can lose one of the two changes, which costs one more or one less slow search.
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Dict, List

from works import store

AFTER = 2           # failures, each within PAUSE_S of the one before
PAUSE_S = 3600.0    # user decision 2026-12-28, as for comics

_lock = threading.Lock()


def _path() -> str:
    return os.path.join(store.cache_root(), "novel_pauses.json")


def _read() -> Dict[str, List[float]]:
    """{site: [failures, when they are forgotten]}, without what is over."""
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            data, now = json.load(f), time.time()
        return {site: [int(n), float(until)] for site, (n, until) in data.items() if now < until <= now + PAUSE_S}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _write(data: Dict[str, List[float]]) -> None:
    try:
        store.write(_path(), data)
    except OSError:
        pass  # the site is asked, or left out, once more


def paused(site: str) -> bool:
    return _read().get(site, [0])[0] >= AFTER


def failed(site: str) -> None:
    with _lock:
        data = _read()
        data[site] = [data.get(site, [0])[0] + 1, time.time() + PAUSE_S]
        _write(data)


def clear(site: str) -> None:
    """It answered, or the user wants it asked."""
    with _lock:
        data = _read()
        if data.pop(site, None):
            _write(data)
