"""Asking databases about ONE series that is tied by id: the identity, the kept answers, the
request turns and the side-by-side asking that every reference shares. What an answer means is
the reader's business.

Readers: sites/chapter_reference.py (comics: one more peer under --collapse-splits) and
novels/reference.py (novels: display-only columns of "Compare chapters").
Depends on: http.py, rate.py, store.py, sources/mangabaka.py by_anilist,
sources/mangaupdates.py page. The title look-up (resolve.py) is handed in, because its name
keys live outside this package.

Identity is the whole risk: an answer about ANOTHER series looks like a good one. So a series
is never taken by its title alone.
  - An AniList id the caller has names the MangaBaka entry, and that entry names the others.
  - Without one, the title look-up must select exactly one work of the kind.
Kept in the store "chapter_reference": answers for the caller's age, ids for a month. When a
refetch fails the old answer serves. "Not there" is kept too, or every run would ask again.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import http
from .model import COMIC
from .rate import Bucket, Rate
from .store import CHAPTER_REFERENCE, Store

_IDS_AGE_S = 30 * 86400.0
_ANY_AGE_S = 10 * 365 * 86400.0
_TURN_WAIT_S = 30.0     # for one place in a source's queue
_ID_NAMES = ("anilist", "manga_updates", "my_anime_list")  # of works/model.py Work.ext


class NoMatch(Exception):
    """The series is not at this source, or not provably. Kept like an answer."""


def choose(text: Any, known: Sequence[str], what: str) -> Tuple[str, ...]:
    """A flag's comma list of `known` names, in their order, each once ("" and "none": nothing).
    Raises ValueError naming an unknown one (argparse shows it)."""
    wanted = {part.strip().lower() for part in str(text or "").split(",")} - {"", "none"}
    unknown = sorted(wanted - set(known))
    if unknown:
        raise ValueError(f"unknown {what} {', '.join(unknown)} (known: {', '.join(known)})")
    return tuple(s for s in known if s in wanted)


class Run:
    """The questions about one series: the shared store, rate limits, deadline and ids.

    `key`: a title's comparable form ("" for none). `names`: () -> a resolve.py Resolver, called
    only when the title has to be looked up."""

    def __init__(self, title: str, *, key: Callable[[str], str], names: Callable[[], Any], kind: str = COMIC,
                 anilist_id: Any = None, max_age_h: float, deadline_s: float,
                 store: Optional[Store] = None, rate: Optional[Rate] = None) -> None:
        self.title, self.kind, self._key, self._names = title, kind, key, names
        self.anilist = str(anilist_id) if anilist_id else ""
        self.max_age_s = max(0.0, float(max_age_h)) * 3600.0
        self.store, self.rate = store or Store(CHAPTER_REFERENCE), rate or Rate()
        self.until = time.monotonic() + deadline_s
        # False when the id look-up itself got no answer (ids): the ids at hand may then be
        # fewer than the series has, so "not there" from a source is not kept (gather).
        self.sure = True

    def turn(self, bucket: Bucket) -> None:
        if not self.rate.take(bucket, max(0.0, min(_TURN_WAIT_S, self.until - time.monotonic()))):
            raise http.Limited(0)

    def kept(self, key: str, max_age_s: float, fetch: Callable[[], Any]) -> Tuple[Any, str, str]:
        """(value or None, status, detail) of one question, from the disk when it is young
        enough. `fetch` returns the value, raises NoMatch, or raises anything else for
        "no answer now" (then an older stored value serves). "Not there" is kept apart and
        never longer than the user's age: a series may be added to a database any day."""
        hit = self.store.get(key, max_age_s)
        if isinstance(hit, dict) and hit.get("value") is not None:
            return hit["value"], "cached", ""
        miss = self.store.get(f"none|{key}", min(max_age_s, self.max_age_s))
        if isinstance(miss, str):
            return None, "no_match", miss
        try:
            value = fetch()
        except NoMatch as e:
            self.store.put(f"none|{key}", str(e))
            self.store.drop(key)  # or a later failure would serve it as "stale"
            return None, "no_match", str(e)
        except Exception as e:  # a fault in reading an answer too: a reference is an extra
            detail = str(e) if isinstance(e, http.Failed) else f"{type(e).__name__}: {e}"
            old = self.store.get(key, _ANY_AGE_S)
            if isinstance(old, dict) and old.get("value") is not None:
                return old["value"], "stale", detail
            return None, ("limited" if isinstance(e, http.Limited) else "failed"), detail
        self.store.put(key, {"value": value})
        self.store.drop(f"none|{key}")
        return value, "ok", ""

    def ask(self, bucket: Bucket, request: Callable[[], Any]) -> Any:
        """One request in its turn. A 429 parks the host for every process (rate.py)."""
        self.turn(bucket)
        try:
            return request()
        except http.Limited as e:
            if e.retry_after_s:
                self.rate.park(bucket.host, e.retry_after_s)
            raise

    # ── identity ──

    def ids(self) -> Tuple[Dict[str, str], str, str, str]:
        """({"mangabaka" and _ID_NAMES}: those known, or {}; the key the series' answers are
        stored under; and for {} the status and its detail). Never raises."""
        try:
            return self._ids()
        except Exception as e:  # never the caller's problem
            return {}, "", "failed", f"{type(e).__name__}: {e}"

    def _ids(self) -> Tuple[Dict[str, str], str, str, str]:
        # A comic and the novel it is drawn from often have one name: their answers stay apart.
        apart = "" if self.kind == COMIC else f"{self.kind}|"
        if self.anilist:
            where = f"{apart}al:{self.anilist}"
            found, status, _detail = self.kept(f"ids|{where}", _IDS_AGE_S, self._by_anilist)
            self.sure = status not in ("limited", "failed")
            # The AniList id alone can still tie an entry elsewhere.
            return {"anilist": self.anilist, **(found or {})}, where, "", ""
        key = self._key(self.title)
        if not key:
            return {}, "", "no_match", "no title to look up"
        where = f"{apart}title:{key}"
        found, status, detail = self.kept(f"ids|{where}", _IDS_AGE_S, self._by_title)
        return found or {}, where, status, detail

    def _by_anilist(self) -> Dict[str, str]:
        from .sources.mangabaka import MangaBaka
        source = MangaBaka()
        works = self.ask(source.related_bucket, lambda: source.by_anilist(self.anilist))
        if len(works) != 1:
            raise NoMatch(f"{len(works)} MangaBaka entries for AniList id {self.anilist}")
        return _ids_of(works[0])

    def _by_title(self) -> Dict[str, str]:
        found = self._names().ask(self.title, self.kind).result()
        if any(n.get("status") in ("limited", "failed", "late") for n in found.notes) and not found.works:
            raise http.Failed("the title look-up gave no answer")
        if len(found.works) != 1 or len(found.same_named) > 1:
            raise NoMatch(f"the title names {len(found.same_named)} {self.kind}s")
        work = found.works[0]
        # resolve.py follow() can answer with a work reached from one of the OTHER kind (a
        # novel's comic) that shares no name with the query: good for a search, not for this.
        if self._key(self.title) not in {self._key(n) for n in work.names}:
            raise NoMatch("the work the title leads to does not carry it")
        if work.source != "anilist":
            return _ids_of(work)
        self.anilist = work.id
        try:
            return {**_ids_of(work), **self._by_anilist()}
        except NoMatch:
            return _ids_of(work)

    # ── asking ──

    def releases(self, ids: Dict[str, str]) -> List[Any]:
        """Every MangaUpdates record of the series (sources/mangaupdates.py Release)."""
        from .sources import mangaupdates as mu
        series = mu.series_id(ids.get("manga_updates"))
        if series is None:
            raise NoMatch("no MangaUpdates id for this series")
        out: List[Any] = []
        for n in range(1, mu.MAX_PAGES + 1):
            rows, total = self.ask(mu.BUCKET, lambda n=n: mu.page(series, n))
            out += rows
            if len(out) >= total:
                return out
            if not rows:
                # After the last page the list is whole, short of `total` only by rows that
                # could not be read (http.parsed). An empty page before it is no end.
                if (n - 1) * mu.PER_PAGE >= total:
                    return out
                raise http.Failed(f"page {n} of {total} records is empty")
        # Half a list would read as "the reference lists no such chapter" for the rest.
        raise http.Failed(f"more than {mu.MAX_PAGES} pages of records")

    def gather(self, asked: Sequence[str], fetch: Callable[[str, Dict[str, str]], Any]) -> Tuple[Dict[str, Any], List[dict]]:
        """(source -> its value, one note per source in `asked`'s order). `fetch(source, ids)`
        returns a value that JSON can hold, or raises as in kept(); sources are asked beside
        each other. A note is {"source", "status", "detail"?}; status is "ok", "cached", "stale"
        (an old answer, the refetch failed), "no_match" (the series is not there, or could not
        be tied by id), "limited", "failed", "late". Never raises."""
        # On a thread of its own: a request is bounded by its own timeouts, not by `until`.
        looked: List[Any] = []
        first = threading.Thread(target=lambda: looked.append(self.ids()), name="reference-ids", daemon=True)
        first.start()
        first.join(max(0.0, self.until - time.monotonic()))
        if not looked:
            return {}, [{"source": s, "status": "late"} for s in asked]
        ids, where, status, why = looked[0]
        if not ids:
            status = status if status in ("limited", "failed") else "no_match"
            return {}, [{"source": s, "status": status, **({"detail": why} if why else {})} for s in asked]
        lock, done = threading.Lock(), {}

        def sure(source: str) -> Any:
            try:
                return fetch(source, ids)
            except NoMatch as e:
                if self.sure:
                    raise
                # MangaBaka gave no answer, so the other ids are unknown, not absent. Kept as
                # "not there" this would silence the source for the whole answer age.
                raise http.Failed(f"{e} (the id look-up gave no answer)")

        def one(source: str) -> None:
            try:
                got = self.kept(f"{source}|{where}", self.max_age_s, lambda: sure(source))
            except Exception as e:
                got = (None, "failed", f"{type(e).__name__}: {e}")
            with lock:
                done[source] = got

        threads = [threading.Thread(target=one, args=(s,), name=f"reference-{s}", daemon=True) for s in asked]
        for t in threads:
            t.start()
        for t in threads:
            t.join(max(0.0, self.until + 1.0 - time.monotonic()))
        with lock:
            finished = dict(done)
        values, notes = {}, []
        for source in asked:
            value, status, detail = finished.get(source, (None, "late", ""))
            if value is not None:
                values[source] = value
            notes.append({"source": source, "status": status, **({"detail": detail} if detail else {})})
        return values, notes


def _ids_of(work: Any) -> Dict[str, str]:
    """The ids of a MangaBaka or an AniList entry that a reference may compare."""
    own = {"mangabaka": work.id} if work.source != "anilist" else {"anilist": work.id}
    ext = work.ext or {}
    return {k: v for k, v in {**{k: ext.get(k) for k in _ID_NAMES}, **own}.items() if v}
