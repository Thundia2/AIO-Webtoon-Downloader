"""Per-run fetch memoization for the search / multi-source pipeline.

Owns: FetchMemo — a thread-safe, in-process cache of (site, url) → scraper /
comic context / chapter list, shared across the up-to-four phases of one
search or multi-source operation that all need the SAME data:

    matched-page probe (sites/match_session.py: chapter lists, scrapers via
      search_orchestrator._run_match_phase)
        → winner chapter fetch (aio_search_cli._fetch_chapters_for_winner)

Before 2026-07-12 each phase re-fetched fetch_comic_context + get_chapters
from scratch — the winner fetch was the 2nd-3rd network round trip for
identical data, and for comix (browser-driven chapter scrape, 5-50s) each
repeat cost real wall-clock. One FetchMemo per operation (built in
aio_search_cli: run_search_mode / find_alternatives_for_direct_url /
build_alternatives_from_payload) makes phases 2..n in-memory hits.

On disk (persist=True, user decision 2026-12-22, which replaces "no persistence"
of 2026-07-12): chapter lists of the last 15 minutes, works/store.py CHAPTER_LISTS,
so that a comparison or a download right after a search does not read ten sites
again. Only searches, "Compare chapters" and the lists of a download's
ALTERNATIVES ask for it: the list of the series itself, in a download and in an
update check, is read by aio-dl.py with handler.get_chapters and never comes from
here. What is stored must come back equal (_encode) or is not stored: a list that
lost its GroupInfo would pick another release without an error. Contexts are never
stored: a download needs a live one, and the handlers whose page reader uses what
an earlier request left behind (zeroscans, kappabeast) get it from that request.

Deliberate non-goal (user decision, 2026-07-12):
  - NO negative caching. A failed fetch propagates its exception and stores
    NOTHING, so a later phase with a different retry policy (winner fetch's
    bounded-retry shim) gets a genuine fresh attempt instead of a poisoned
    blank. Empty chapter lists likewise aren't stored.

Concurrency model: phases are sequential (the probe phase ends before the
winner fetch) and the probe phase dedupes (site, url) pairs across workers,
so same-key racing is rare; when it happens both threads fetch and
setdefault keeps the first result — a harmless duplicate fetch, never a
corrupt entry. The lock only guards dict access; network calls run outside
it so a slow fetch can't serialize unrelated keys.

Mutation isolation: get_chapters returns a DEEP COPY on every access.
Downstream mutates chapter dicts freely (aio_search_cli strips `_locked`
placeholder entries for alt sources, alignment/downloads stash keys like
`_aux_assets` on them) and those mutations must never leak between phases
or between sources. Contexts are returned by reference — they're treated as
read-mostly by every consumer and sharing them (same object the probe used)
is exactly the reuse we want.

Separate module (not in search_orchestrator) because match_session needs it
too and the orchestrator imports match_session; a leaf module keeps the
dependency graph acyclic and the class unit-testable without dragging in the
orchestrator.

Cross-file (grep fetch_memo):
  - sites/match_session.py — MatchSession(fetch_memo=) reads chapter lists
    through it (saves comix's 5-50s browser chapter scrape on reuse).
  - sites/search_orchestrator.py — search_all(fetch_memo=) threads it into
    _run_match_phase (scrapers + the session).
  - aio_search_cli.py — builds one per operation (persist=True in each), passes it to search_all +
    _fetch_chapters_for_winner.
  - sites/series_link.py — read() leaves a pasted link's page and session here.
"""

from __future__ import annotations

import copy
import dataclasses
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from works.store import CHAPTER_LISTS, CHAPTER_LISTS_S, Store

from .base import GroupInfo

_GROUP = "__group_info__"


def _encode(value: Any) -> Any:
    """JSON for a chapter list; TypeError for what would not come back as it was."""
    if isinstance(value, GroupInfo):
        return {_GROUP: dataclasses.asdict(value)}
    if isinstance(value, dict):
        if _GROUP in value or not all(isinstance(k, str) for k in value):
            raise TypeError("keys")
        return {k: _encode(v) for k, v in value.items()}
    if type(value) is list:
        return [_encode(v) for v in value]
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise TypeError(type(value).__name__)


def _decode(value: Any) -> Any:
    if isinstance(value, dict):
        if _GROUP in value:
            return GroupInfo(**value[_GROUP])
        return {k: _decode(v) for k, v in value.items()}
    return [_decode(v) for v in value] if isinstance(value, list) else value


def _copy_chapters(chapters: List[Dict]) -> List[Dict]:
    """Deep-copy a chapter list; degrade to per-dict shallow copies if some
    handler ever stashes a non-deepcopyable object on a chapter dict (none
    does today — chapter dicts are JSON-ish). The degraded copy still
    isolates the LIST and each dict's top level, which covers every known
    mutation site (`_locked` strip, `_aux_assets` stash)."""
    try:
        return copy.deepcopy(chapters)
    except Exception:
        return [dict(c) if isinstance(c, dict) else c for c in chapters]


class FetchMemo:
    """Per-run (site, url[, language]) → scraper / context / chapters memo.

    See the module docstring for scope, non-goals, and the concurrency
    model. All getters take the fetch inputs so a miss can populate the
    entry itself; exceptions from the underlying handler calls PROPAGATE
    (no negative caching)."""

    def __init__(self, persist: bool = False) -> None:
        """persist: also take lists from the disk, and leave them there (module docstring)."""
        self._disk = Store(CHAPTER_LISTS) if persist else None
        self._lock = threading.Lock()
        # Keyed per (site, url), NOT per site: two same-site urls can be
        # probed concurrently and cloudscraper sessions carry per-series CF
        # cookies; sharing one session per site would also funnel unrelated
        # probes through one connection pool.
        self._scrapers: Dict[Tuple[str, str], Any] = {}
        self._contexts: Dict[Tuple[str, str], Any] = {}
        self._chapters: Dict[Tuple[str, str, str], List[Dict]] = {}
        # Counters for the stats_line() diagnostic: X_hits = served from the
        # memo, X_fetches = went to the network (or handler) this run.
        self._ctx_hits = 0
        self._ctx_fetches = 0
        self._chap_hits = 0
        self._chap_fetches = 0

    # ------------------------------------------------------------ scrapers
    def get_scraper(self, site: str, url: str, builder: Callable[[], Any]) -> Any:
        """Return the scraper registered for (site, url), building one via
        ``builder()`` on first use. Reusing the probe phase's scraper in the
        winner fetch keeps CF clearances / cookies warm. The builder
        runs OUTSIDE the lock; a same-key race wastes one build and keeps
        the first registered instance."""
        key = (site, url)
        with self._lock:
            existing = self._scrapers.get(key)
        if existing is not None:
            return existing
        built = builder()
        if built is None:
            return None
        with self._lock:
            return self._scrapers.setdefault(key, built)

    # ------------------------------------------------------------ contexts
    def get_context(self, handler, url: str, scraper, make_request) -> Any:
        """Return the memoized SiteComicContext for (handler.name, url),
        fetching via handler.fetch_comic_context on a miss. Returned BY
        REFERENCE (read-mostly by all consumers). Exceptions propagate;
        a None result is returned but not stored."""
        key = (handler.name, url)
        with self._lock:
            ctx = self._contexts.get(key)
            if ctx is not None:
                self._ctx_hits += 1
                return ctx
        ctx = handler.fetch_comic_context(url, scraper, make_request)
        with self._lock:
            self._ctx_fetches += 1
            if ctx is not None:
                return self._contexts.setdefault(key, ctx)
        return ctx

    def put_context(self, site: str, url: str, context: Any) -> None:
        """Pre-register an already-fetched context (a pasted link's: sites/series_link.py
        read it before the memo's phases run). No-op on None/empty inputs."""
        if not site or not url or context is None:
            return
        with self._lock:
            self._contexts.setdefault((site, url), context)

    def also_as(self, site: str, url: str, other: str) -> None:
        """What was read as `url` is the page `other` too: a pasted link takes the address that its
        site's own search gives (sites/search_orchestrator.py _with_seed)."""
        with self._lock:
            for kept in (self._contexts, self._scrapers):
                if (site, url) in kept:
                    kept.setdefault((site, other), kept[site, url])

    # ---------------------------------------------------------------- disk
    def _load(self, key: Tuple[str, str, str]) -> Optional[List[Dict]]:
        try:
            value = self._disk.get("|".join(("comic", *key)), CHAPTER_LISTS_S) if self._disk else None
            return _decode(value) if isinstance(value, list) and value else None
        except (TypeError, AttributeError):  # written by a version whose GroupInfo had other fields
            return None

    def _save(self, key: Tuple[str, str, str], chapters: List[Dict]) -> None:
        if self._disk:
            try:
                self._disk.put("|".join(("comic", *key)), _encode(chapters))
            except TypeError:
                pass  # it is asked for again

    # ------------------------------------------------------------ chapters
    def get_chapters(
        self, handler, url: str, language: str, scraper, make_request,
    ) -> List[Dict]:
        """Return a DEEP COPY of the memoized chapter list for
        (handler.name, url, language), fetching context + chapters on a
        miss. Language is part of the key because get_chapters filters by
        it; every caller passes the search's language. Non-empty results only are stored (no negative
        caching); exceptions propagate."""
        lang = language or "en"
        key = (handler.name, url, lang)
        with self._lock:
            cached = self._chapters.get(key)
            if cached is not None:
                self._chap_hits += 1
        if cached is not None:
            # Copy OUTSIDE the lock — deep-copying a 1000-chapter list under
            # the lock would serialize every other key behind it.
            return _copy_chapters(cached)
        kept = self._load(key)
        if kept is not None:
            with self._lock:
                self._chap_hits += 1
                self._chapters.setdefault(key, _copy_chapters(kept))
            return kept
        ctx = self.get_context(handler, url, scraper, make_request)
        chapters = handler.get_chapters(ctx, scraper, lang, make_request)
        if not isinstance(chapters, list):
            chapters = []
        with self._lock:
            self._chap_fetches += 1
            if chapters:
                # Store a private copy so the copy handed back below can be
                # mutated freely without corrupting the memo.
                self._chapters.setdefault(key, _copy_chapters(chapters))
        # A list cut short on purpose (sites/base.py chapter_floor_hint) is right for this process alone.
        if chapters and getattr(handler, "chapter_floor_hint", None) is None:
            self._save(key, chapters)
        return chapters

    def known_chapters(self, site: str, url: str, language: str) -> Optional[List[Dict]]:
        """The list if this run has it already, without asking for it; to be read only."""
        with self._lock:
            return self._chapters.get((site, url, language or "en"))

    # ----------------------------------------------------------- reporting
    def stats_line(self) -> str:
        """One-line reuse summary for on_status output, e.g.
        ``[*] fetch-memo: contexts 6 reused / 8 fetched · chapter lists 7
        reused / 8 fetched``. Reused counts ≈ network round trips saved."""
        with self._lock:
            return (
                f"[*] fetch-memo: contexts {self._ctx_hits} reused / "
                f"{self._ctx_fetches} fetched · chapter lists "
                f"{self._chap_hits} reused / {self._chap_fetches} fetched"
            )


__all__ = ["FetchMemo"]
