"""One request to a title database: an answer, or why there is none.

These are APIs, not sites: no browser disguise, no retries, no Cloudflare help. The caller
says who it is (USER_AGENT; the version comes from the app through AIO_APP_VERSION) and
nothing about the user.
"""

from __future__ import annotations

import os
from typing import Any, Callable, List

TIMEOUT_S = 10.0
_PARK_S = 60.0  # after a 429 that names no time


class Failed(Exception):
    """No usable answer. Never stored as one."""


class Limited(Failed):
    def __init__(self, retry_after_s: float) -> None:
        super().__init__(f"told to wait {retry_after_s:.0f} s")
        self.retry_after_s = retry_after_s


def user_agent() -> str:
    version = os.environ.get("AIO_APP_VERSION") or "dev"
    return f"AIO-Webtoon-Downloader/{version} (+https://github.com/zzyil/AIO-Webtoon-Downloader)"


def send(method: str, url: str, **kw: Any) -> Any:
    """The one place a request leaves from (tests/conftest.py closes it)."""
    import requests

    return requests.request(method, url, **kw)


def ask(method: str, url: str, **kw: Any) -> Any:
    """The JSON of a 200."""
    import requests

    try:
        r = send(method, url, timeout=TIMEOUT_S, headers={"User-Agent": user_agent(), "Accept": "application/json"}, **kw)
    except requests.RequestException as e:
        raise Failed(type(e).__name__) from e
    if r.status_code == 429:
        try:
            wait = float(r.headers.get("Retry-After") or _PARK_S)
        except ValueError:  # the header may also be a date
            wait = _PARK_S
        raise Limited(wait)
    if r.status_code != 200:
        raise Failed(f"status {r.status_code}")
    try:
        return r.json()
    except ValueError as e:
        raise Failed("no JSON") from e


def parsed(work: Callable[[Any], Any], rows: Any) -> List[Any]:
    """work(row) for each row, without those it cannot read. All unreadable is no answer: the
    database changed its form, and "nothing found" would be stored for a day."""
    out, bad = [], None
    for row in rows:
        try:
            out.append(work(row))
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            bad = e
    if bad and not out:
        raise Failed(f"rows of an unknown form ({type(bad).__name__})")
    return out
