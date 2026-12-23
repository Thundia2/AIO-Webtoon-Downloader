"""The databases' request limits, shared by every process of the app.

The limits count per address, and several processes ask at once: a search, a download that
looks for other sources, Device Sync, the command line. So the state is one file
(<cache>/names_rate.json), changed only under an OS lock. The lock is held to reserve a place
in the queue, never during a request.

file_lock.py's lock lets a second thread of the SAME process in, so a thread lock goes around it.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

import file_lock

from . import store

_MAX_PARK_S = 3600.0
_LOCK_WAIT_S = 2.0
_MAX_QUEUE_S = 120.0  # further ahead than anyone waits (resolve.py SWEEP_WAIT_S)
_THREADS = threading.Lock()


@dataclass(frozen=True)
class Bucket:
    host: str
    name: str
    interval_s: float  # one request per this long, on average
    burst: int         # that many may go at once after a quiet time


class Rate:
    def __init__(self, path: Optional[str] = None, now: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._path = path or os.path.join(store.cache_root(), "names_rate.json")
        self._now, self._sleep = now, sleep
        self._seen: Dict[str, float] = {}  # what this process wrote, should the file not be writable

    def take(self, bucket: Bucket, max_wait_s: float = 0.0, leave: int = 0) -> bool:
        """True when one request may be sent now, after sleeping up to max_wait_s for its turn.
        leave: so many of the burst stay free for others (a sweep would take every place as it
        comes free, and a person's search, which does not wait, would find none)."""
        key, full = f"{bucket.host}/{bucket.name}", bucket.burst * bucket.interval_s
        usable = full - bucket.interval_s * (1 + min(leave, bucket.burst - 1))

        def reserve(state: Dict[str, float], now: float) -> Optional[float]:
            # When the bucket will be full again, those already queued included.
            nxt = max(state.get(key, 0.0), now)
            if nxt > now + full + _MAX_QUEUE_S:
                nxt = now  # the clock was set back. Full, not empty: a refusal stores nothing, so an
                #            empty one would refuse until the clock is where it was
            wait = max(self._parked(state, bucket.host, now), nxt - usable - now, 0.0)
            if wait > max_wait_s:
                return None
            state[key] = max(nxt, now + wait) + bucket.interval_s
            return wait

        wait = self._change(reserve)
        if wait is None:
            return False
        if wait > 0:
            self._sleep(wait)
            # Somebody may have been told to stop while this one slept.
            return self._change(lambda state, now: self._parked(state, bucket.host, now)) == 0.0
        return True

    def park(self, host: str, seconds: float) -> None:
        """The host said to stay away. A shorter park never replaces a longer one."""
        def write(state: Dict[str, float], now: float) -> None:
            left = self._parked(state, host, now)
            state[f"{host}/park"] = now + min(max(seconds, left, 1.0), _MAX_PARK_S)
        with _THREADS:  # first here: with the lock not to be had, this process's next change stores it
            write(self._seen, self._now())
        self._change(write)

    @staticmethod
    def _parked(state: Dict[str, float], host: str, now: float) -> float:
        left = state.get(f"{host}/park", 0.0) - now
        return left if 0 < left <= _MAX_PARK_S + 1 else 0.0  # longer: the clock was set back

    def _change(self, fn: Callable[[Dict[str, float], float], Any]) -> Any:
        """fn(state, now) on the file's state, then the file. None when the lock is not to be had:
        whoever holds it is about to send."""
        with _THREADS:
            lock = file_lock.get(self._path)
            if not lock.acquire(_LOCK_WAIT_S):
                return None
            try:
                now, state, stored = self._now(), dict(self._seen), self._read()
                for k, v in stored.items():
                    state[k] = max(v, state.get(k, 0.0))
                out = fn(state, now)
                self._seen = dict(state)
                if state != stored:
                    try:
                        store.write(self._path, state)
                    except OSError:
                        pass
                return out
            finally:
                lock.release()

    def _read(self) -> Dict[str, float]:
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                return {str(k): float(v) for k, v in json.load(f).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}
