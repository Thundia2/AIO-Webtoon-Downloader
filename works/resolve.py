"""From a typed name to the series it means.

    names = Resolver({COMIC: comic_key, NOVEL: novel_key})   # one per process
    ask = names.ask(query, NOVEL)                            # returns at once
    ... the sites are searched meanwhile ...
    found = ask.result()                                     # waits only if it must, never raises

Sources are asked in order until one selects something. Selecting: the works of the kind that
carry the typed name, a main name before another one, the most popular two. When only a work
of the OTHER kind carries it, its relations lead to the wanted one (`follow`): who types the
manga's name finds the novel. The rules and their figures: measured on recorded answers
2026-12; the two that look odd have their reason at `follow`.

One request per (source, question) at a time, whoever asks: a search for comics and novels
together would otherwise take two places in the queue for one answer. Only answers are
stored. A failure leaves a mark that background sweeps respect for 15 minutes and a person's
search ignores.
"""

from __future__ import annotations

import threading
import time
import unicodedata
from concurrent.futures import Future
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import http, sources as _sources
from .model import COMIC, NOVEL, Resolution, Work, from_json, to_json
from .rate import Bucket, Rate
from .store import Store

Key = Callable[[str], str]  # a name's comparable form; "" for a name that compares with nothing

WAIT_S = 3.0          # from ask() on; the p90 of a search was 1.3 s
WAIT_RELATED_S = 5.0  # the same, once a relation is followed
SWEEP_WAIT_S = 60.0   # a sweep may wait for its turn; a person's search never does
WAIT_SWEEP_S = 300.0  # from ask() on, for a sweep: two sources with a turn to wait for at each request
_SWEEP_LEAVES = 2     # places of a burst a sweep leaves to people
_SHARED_S = 10.0      # how long an answer or a failure serves the other half of the same search
_FAILED_AGE_S = 900.0  # the sheet names it (UI-source/src/components/sync/FindSourcesSheet.jsx, grep namesFailed)


def select(works: Sequence[Work], query: str, kind: str, key: Key) -> Tuple[Tuple[Work, ...], Tuple[Work, ...]]:
    """(the works meant, at most two; every work of the kind with this name)."""
    q = key(query)
    of_kind = sorted((w for w in works if q and w.kind == kind), key=lambda w: w.rank)
    main = [w for w in of_kind if q in map(key, w.main)]
    other = [w for w in of_kind if w not in main and q in map(key, w.other)]
    return tuple((main or other)[:2]), tuple(main + other)


def follow(work: Work, related: Sequence[Tuple[str, Work]], kind: str, key: Key) -> Tuple[Tuple[Work, ...], Tuple[Work, ...]]:
    """select()'s pair, reached from a work of the other kind.

    Shared names first, labels second: "source" and "adaptation" are often missing or swapped
    between a novel and its comic. "side_story" is dropped before anything else: all three
    errors of a check on 24 new cases came through it. A second work only when it shares a
    MAIN name (two versions of one story)."""
    def keys(names: Tuple[str, ...]) -> set:
        return set(map(key, names)) - {""}

    found: Dict[str, Tuple[Work, set]] = {}  # one work may be related in several ways
    for label, w in sorted(related, key=lambda r: r[1].rank):
        if w.kind == kind and label != "side_story":
            found.setdefault(w.id, (w, set()))[1].add(label)
    mine, main = keys(work.names), keys(work.main)
    first = next((w for w, _ in found.values() if mine & keys(w.names)), None) \
        or next((w for w, labels in found.values() if "source" in labels), None) \
        or next((w for w, labels in found.values() if "adaptation" in labels), None)
    if first is None:
        return (), ()
    named = (first, *(w for w, _ in found.values() if w is not first and main & keys(w.main)))
    return named[:2], named


class Ask:
    """One look-up under way."""

    def __init__(self, query: str, kind: str, sweep: bool) -> None:
        self.query, self.kind, self._sweep = query, kind, sweep
        self._start, self._cond = time.monotonic(), threading.Condition()
        self._answer: Optional[Resolution] = None
        self.following = False

    def result(self) -> Resolution:
        """The answer, or an empty one when it is not there in time. Stays the same for every
        later call: two parts of one search must not act on two answers."""
        with self._cond:
            while self._answer is None:
                wait = WAIT_SWEEP_S if self._sweep else WAIT_RELATED_S if self.following else WAIT_S
                left = self._start + wait - time.monotonic()
                if left <= 0:
                    self._answer = Resolution(self.query, self.kind, notes=[{"source": "", "status": "late"}])
                else:
                    self._cond.wait(left)
            return self._answer

    def _follow(self) -> None:
        with self._cond:
            self.following = True
            self._cond.notify_all()

    def _done(self, r: Resolution) -> None:
        with self._cond:
            if self._answer is None:
                self._answer = r
            self._cond.notify_all()


class Resolver:
    def __init__(self, keys: Dict[str, Key], sources: Optional[Sequence[Any]] = None, *, max_age_h: float = 24.0,
                 sweep: bool = False, store: Optional[Store] = None, rate: Optional[Rate] = None) -> None:
        """sweep: a background run over many titles. It waits for its turn at a database, and
        does not ask again within _FAILED_AGE_S about what failed."""
        self._keys, self._max_age_s, self._sweep = keys, max_age_h * 3600.0, sweep
        self._sources = _sources.configured() if sources is None else list(sources)
        self._store, self._rate = store or Store("names"), rate or Rate()
        self._lock = threading.Lock()
        self._asked: Dict[tuple, Tuple[Future, float]] = {}  # and until when it is shared

    def ask(self, query: str, kind: str) -> Ask:
        a = Ask(query, kind, self._sweep)
        if not self._sources or not query.strip():
            a._done(Resolution(query, kind))
        else:
            threading.Thread(target=self._run, args=(a,), name=f"names-{kind}", daemon=True).start()
        return a

    def _run(self, a: Ask) -> None:
        notes: List[dict] = []
        try:
            r = self._resolve(a, notes)
        except Exception as e:  # names are an extra: no fault here may end a search
            notes.append({"source": "", "status": "failed", "detail": f"{type(e).__name__}: {e}"})
            r = Resolution(a.query, a.kind, notes=notes)
        a._done(r)

    def _resolve(self, a: Ask, notes: List[dict]) -> Resolution:
        key, elsewhere = self._keys[a.kind], NOVEL if a.kind == COMIC else COMIC
        for src in self._sources:
            rows = self._once(src, "search", " ".join(unicodedata.normalize("NFC", a.query).split()), src.search_bucket, notes)
            works, via = [from_json(w) for w in rows or []], None
            picked, named = select(works, a.query, a.kind, key)
            if not picked:
                there, _ = select(works, a.query, elsewhere, self._keys[elsewhere])
                if there:
                    via = there[0]
                    a._follow()
                    edges = self._once(src, "related", via.id, src.related_bucket, notes, via)
                    picked, named = follow(via, [(label, from_json(w)) for label, w in edges or []], a.kind, key)
            if picked:
                return Resolution(a.query, a.kind, picked, named, via, notes)
        return Resolution(a.query, a.kind, notes=notes)

    def _once(self, src: Any, what: str, about: str, bucket: Bucket, notes: List[dict], work: Optional[Work] = None) -> Optional[list]:
        """The stored form of one answer, None without one. Threads asking the same share it."""
        question = (src.name, what, about)
        with self._lock:
            self._asked = {q: v for q, v in self._asked.items() if v[1] > time.monotonic()}
            mine = question not in self._asked
            f, _ = self._asked.setdefault(question, (Future(), float("inf")))
        if mine:
            try:
                f.set_result(self._fetch(src, what, about, bucket, work))
            except Exception as e:
                f.set_result((None, "failed", f"{type(e).__name__}: {e}"))
            with self._lock:
                self._asked[question] = (f, time.monotonic() + _SHARED_S)
        rows, status, detail = f.result()
        notes.append({"source": src.name, "status": status, **({"detail": detail} if detail else {})})
        return rows

    def _fetch(self, src: Any, what: str, about: str, bucket: Bucket, work: Optional[Work]) -> Tuple[Optional[list], str, str]:
        key = f"{src.name}|{what}|{about}"
        rows = self._store.get(key, self._max_age_s)
        if isinstance(rows, list):
            return rows, "cached", ""
        if self._sweep and self._store.get(f"failed|{key}", _FAILED_AGE_S):
            return None, "failed", "failed a moment ago, not asked again yet"
        if not self._rate.take(bucket, *((SWEEP_WAIT_S, _SWEEP_LEAVES) if self._sweep else ())):
            return None, "limited", ""
        try:
            rows = [to_json(w) for w in src.search(about)] if work is None else [[label, to_json(w)] for label, w in src.related(work)]
        except Exception as e:  # a fault in reading the answer too: the next sweep would meet it again
            if isinstance(e, http.Limited):
                self._rate.park(bucket.host, e.retry_after_s)
            self._store.put(f"failed|{key}", True)
            return None, "limited" if isinstance(e, http.Limited) else "failed", str(e) if isinstance(e, http.Failed) else repr(e)
        self._store.put(key, rows)
        self._store.drop(f"failed|{key}")
        return rows, "ok", ""
