"""Answers kept on disk, one file per key: <cache>/<namespace>/<hash>.json.

One file per key because several processes write at the same time (a search, a download that
looks for other sources, Device Sync), and none may undo another's entry. A file that cannot
be read, holds another key or is too old counts as not there; losing one costs a request.
Namespaces: "names" (resolve.py), "chapter_lists" (sites/fetch_memo.py for comics, novels/coverage.py),
"chapter_reference" (reference.py, for comics and novels).
Pruned by age when the app core starts (aio_core/downloads.py _adopt).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Callable, Optional

import atomic_io

_VERSION = 1  # part of every key: a change of what is stored makes the old files unreadable
CHAPTER_LISTS = "chapter_lists"
CHAPTER_LISTS_S = 900.0  # how old a list may be (user decision 2026-12-22)
CHAPTER_REFERENCE = "chapter_reference"
# chapter_reference: its reader's age is a setting (a week by default) and an old answer serves
# when a refetch fails, so files leave only once nobody has refreshed them for two months.
PRUNE_AFTER_S = {"names": 30 * 86400, CHAPTER_LISTS: 3600, CHAPTER_REFERENCE: 60 * 86400}


def cache_root() -> str:
    """~/.aio-dl/cache, or a folder under XDG_CACHE_HOME where that is set: Android's HOME may be
    "/", so its host always sets it (aio_core/hosts/engine_child.py). The caches older than this
    package (search covers, img_quality.json, novel_blogs.json) stay in ~/.aio-dl/cache either way."""
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return os.path.join(xdg, "AIO-Webtoon-Downloader")
    return os.path.join(os.path.expanduser("~"), ".aio-dl", "cache")


def write(path: str, value: Any) -> None:
    """Replace a small file whole, or raise OSError soon. Not atomic_io.write_json: that one
    waits 4 s for a file another program holds open, then writes into it, which is right for a
    library and wrong here, where a search waits and a lost write costs one request."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = atomic_io.temp_path_for(path)
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(value, f)
        for pause in (0.02, 0.08, None):
            try:
                os.replace(temp, path)
                return
            except PermissionError:
                if pause is None:
                    raise
                time.sleep(pause)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


class Store:
    def __init__(self, namespace: str, root: Optional[str] = None, now: Callable[[], float] = time.time) -> None:
        self._dir, self._now = os.path.join(root or cache_root(), namespace), now

    def _path(self, key: str) -> str:
        return os.path.join(self._dir, hashlib.sha1(f"{_VERSION}|{key}".encode("utf-8")).hexdigest() + ".json")

    def get(self, key: str, max_age_s: float) -> Any:
        """The stored value, or None. A clock set back does not make an entry last for years."""
        try:
            with open(self._path(key), "r", encoding="utf-8") as f:
                d = json.load(f)
            return d["value"] if d["key"] == key and abs(self._now() - d["at"]) < max_age_s else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def put(self, key: str, value: Any) -> None:
        """Best effort: a full disk costs the next search a request, not this one its answer."""
        try:
            write(self._path(key), {"key": key, "at": self._now(), "value": value})
        except (OSError, ValueError):  # ValueError: half a character in the key
            pass

    def drop(self, key: str) -> None:
        try:
            os.unlink(self._path(key))
        except OSError:
            pass


def prune(root: Optional[str] = None, now: Optional[float] = None) -> None:
    for namespace, age in PRUNE_AFTER_S.items():
        folder = os.path.join(root or cache_root(), namespace)
        atomic_io.sweep_stale_temps(folder)
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            try:
                if e.name.endswith(".json") and (now or time.time()) - e.stat().st_mtime > age:
                    os.unlink(e.path)
            except OSError:
                pass
