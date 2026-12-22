"""What the known Blogspot blogs have beside blogspot_index.py: the live part of the search.

Read by novels/sources/blogspot.py search, only when the search has it switched on (settings.blogSearch,
--no-blog-search; on by default, user decision 2026-12-20). The index answers in any case, without a
request, so nothing here may raise or take longer than it is given.

    found(get, post, fits, seconds)    [(page, title)] of novels that are new to the app and that `fits` likes

Two steps. 1. Every blog of BLOGS is asked for its list of novels, at most once a DAY (cache file
PATH). 2. A title that fits is opened and counted as a novel when it links to chapters: such a list has
"Poll" and "Privacy Policy" too, and pages that only tell of a novel. One that could not be opened in
time is shown all the same: its link says by itself what is wrong with it.

A blog that gave no answer keeps its old list, and is left in peace for an HOUR.
"""
from __future__ import annotations

import json
import os
import queue
import re
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

from novels.sources import blogger_list as rule
from novels.sources.blogspot_index import BLOGS, HIDDEN, NOVELS

HOUR = 3600.0
DAY = 24 * HOUR
WORKERS = 4     # blogs at a time
OPENED = 8      # pages opened for one search
TOLD = 8        # novels shown for one search
PATH = os.path.join(os.path.expanduser("~"), ".aio-dl", "cache", "novel_blogs.json")
_VERSION = 1

Get = Callable[[str], str]       # the text of an address; raises when there is none
Post = Callable[[str], str]      # blogspot.py _post
_lock = threading.Lock()
_now = time.time                 # the tests' clocks
_tick = time.monotonic


def found(get: Get, post: Post, fits: Callable[[str], bool], seconds: float) -> List[Tuple[str, str]]:
    end, cache = _tick() + seconds, _load()
    blogs, lists = cache["blogs"], cache["lists"]

    def ask(address: str) -> None:
        old = blogs.get(address) or {}
        try:
            _store("blogs", address, {"until": _now() + DAY, "pages": _listed(get(address), address, post)}, cache)
        except Exception:  # no answer, or one that a changed blog gives
            _store("blogs", address, {"until": _now() + HOUR, "pages": old.get("pages", [])}, cache)
    # Half of the time at most: what is found has to be opened, too.
    _each(ask, [a for a in BLOGS if _stale(blogs.get(a))], end - seconds / 2)

    known = {post(f"https://{n.page}") for n in NOVELS} | HIDDEN
    titles: Dict[str, str] = {}  # two lists can have one page
    for address in BLOGS:
        for page, title in (blogs.get(address) or {}).get("pages", ()):
            if page not in known and fits(title):
                titles.setdefault(page, title)

    def look(page: str) -> None:
        try:
            _store("lists", page, {"until": _now() + DAY, "chapters": _chapters(get, post, page)}, cache)
        except Exception:
            pass  # not known, so it is shown
    _each(look, [page for page in titles if _stale(lists.get(page))][:OPENED], end)
    return [(page, title) for page, title in titles.items() if (lists.get(page) or {}).get("chapters", True)][:TOLD]


def _stale(entry: Optional[dict]) -> bool:
    return not entry or not _now() < entry["until"] <= _now() + DAY  # a clock that was set back must not keep it for ever


def _each(work: Callable[[str], None], items: Iterable[str], end: float) -> None:
    """Does `work` for all items, and waits until `end` at most. Late ones still fill the cache, as
    long as the program runs: daemon threads, which do not hold it up."""
    todo: "queue.Queue[str]" = queue.Queue()
    for x in items:
        todo.put(x)

    def run() -> None:
        while True:
            try:
                x = todo.get_nowait()
            except queue.Empty:
                return
            work(x)
    threads = [threading.Thread(target=run, daemon=True) for _ in range(min(WORKERS, todo.qsize()))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, end - _tick()))


# -- what the blogs say ------------------------------------------------------------------

def _listed(text: str, address: str, post: Post) -> List[List[str]]:
    """[[page, title]] of what may be a novel. BLOGS says which of the three shapes an address has."""
    blog, rows = urlsplit(address).netloc, []
    if "/feeds/" in address:
        entries = json.loads(text)["feed"].get("entry", [])
        rows = [(post(f"https://{blog}{path}"), p.title or "") for path, p, *_rest in map(rule._entry, entries)]
    else:
        soup, body, _many, _data = rule.page(lambda _url: text, address)
        if body is None:
            raise ValueError("no text on the page")
        front = urlsplit(address).path in ("", "/")  # its menu has the novels, and stands outside the post
        rows = [(post(rule.address(a, address)), rule.said(a)) for a in (soup if front else body).find_all("a", href=True)]
        rows = [r for r in rows if not front or "/p/" in r[0]]
    out: Dict[str, str] = {}
    for page, title in rows:
        if page and page != post(address) and title and not (
                rule.NAV.match(title) or rule.CHAPTER.search(title) or rule.SPECIAL.search(title) or rule.volume(title)):
            out.setdefault(page, title)
    return [list(x) for x in out.items()]


def _chapters(get: Get, post: Post, page: str) -> bool:
    """Does the page link to chapters? Not whether the list can be read: that takes many requests."""
    body = rule.page(lambda url: get(url), f"https://{page}")[1]
    links = {p: rule.said(a) for a in (body.find_all("a", href=True) if body else ())
             if (p := post(rule.address(a, f"https://{page}"))) and p != page}
    return any(not rule.NAV.match(t) and (rule.place(t) or rule.SPECIAL.search(t) or rule.volume(t) or _SLUG.search(p.rsplit("/", 1)[-1]))
               for p, t in links.items())


# "here" opens ".../the-lamp-ch-12.html"
_SLUG = re.compile(r"(?:^|[-_])(?:chapters?|chap|ch|episode|ep|volume|vol)[-_]?\d+(?=[-_.]|$)")


# -- the cache ---------------------------------------------------------------------------

def _load() -> Dict[str, Any]:
    try:
        with open(PATH, encoding="utf-8") as f:
            data = json.load(f)
        if data["version"] == _VERSION and all(
                isinstance(x["until"], (int, float)) for k in ("blogs", "lists") for x in data[k].values()):
            return data
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {"version": _VERSION, "blogs": {}, "lists": {}}


def _store(kind: str, key: str, value: dict, cache: Dict[str, Any]) -> None:
    """Into this search's copy, and into the file as it is now: another search may have written to it."""
    with _lock:
        cache[kind][key] = value
        data = _load()
        data[kind][key] = value
        data["lists"] = {k: x for k, x in data["lists"].items() if not _stale(x)}
        data["blogs"] = {k: x for k, x in data["blogs"].items() if k in BLOGS}
        folder = os.path.dirname(PATH)
        try:
            os.makedirs(folder, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, PATH)
        except OSError:
            pass  # asked again next time
