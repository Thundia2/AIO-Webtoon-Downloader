"""Finding novels on every site that has them, for --search --search-kind novels|both. The novel
behind a pasted link (link_hit, read by sites/series_link.py) is an input of that: Search(pasted=).

Apart from the comic search (sites/search_orchestrator.py) on purpose. That one merges
hits by title and rates sources by their pictures: a novel and its comic share the
title, and a light novel and its web novel share it too, though their text differs. So
here a row is made of equal titles in the same version only (_row_key; spaces and a leading
article do not count): an alternative title is no reason, fan works carry the original's. A row
never means "the same text"; it is how the choice is shown. A novel site that fails does
not count against the same site's comics.

With a look-up (`names`, works/resolve.py Ask) that found the series, the sites that do not show
it are asked again under its other names, a row is one series of the database (works/join.py),
light novel and web novel together and labelled (`lane`), and results that came into the row by
another name are compared with it by their text. When the look-up finds nothing, is late or is
switched off, nothing here differs from a search without one.

A site whose answer is not what its reader expects is left out alone, under its own name: Hit refuses
to be made of it (__post_init__), so nothing below ever meets one.

A search goes on after its first result: sites get past their browser check later. So Search
holds everything the sites have said, and each round() shows what one search would have shown
had all of that been there at once: nothing is patched into rows, and nothing asked twice.

Each step has a time of its own (Net.left), so that a slow one cannot use up the next one's: no
request begins after it, and none may wait longer than what is left of it.

The steps of a round: ask the sites, under one deadline, and again; _arrange (fit, cap per
site, rows, the order inside a row); _probe (read a few chapters of the best rows and see
whether their words are all there, and whether they are the same story), in a budget of its own;
_suggest (the one to take of each row, by both).

Read by aio_search_cli.py (_NovelSearch) and sites/series_link.py. Result rows: components/novels/NovelResults.jsx
and lib/novel.js (novelRows, probeNote, textNote, hitNotes: story, fit, suggested, why, lacks, probe, pasted, _EXTRA) via
aio_core/search.py, as `novels` (flat, in display order) and `novel_errors` beside the
comics' `candidates`.
"""
from __future__ import annotations

import re
import sys
import threading
import time
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from typing import Any, Callable, Collection, Dict, FrozenSet, List, Optional, Set, Tuple

from novels import sametext
from novels.coverage import keep
from novels.sources import LIGHT, UNKNOWN, VOLUMES, BadBody, Check, Empty, Gone, Locked, Net, Page, Source, best_edition, status_word
from novels.sources.registry import BY_NAME, label
from novels.titles import joined, name_key, split_title, volume_of
from works.join import Item, Join, Place

PER_SITE = 12     # hits of one site at most; of them LOOSE of fit 0
LOOSE = 3
TRUSTED = 2       # a site's first hits stay in sight whatever their titles say: it may know a name it does not send
# What a text without italics and scene breaks costs in the order of a row, as a share of the
# row's most open chapters: it wins only over a formatted one that has less than 90% of them.
PLAIN = 0.10
# A suggested result has less than this share of a sampled chapter missing. Twin: UI-source/src/lib/novel.js
# PROBE_WARN, from where on its card warns.
PROBE_WARN = 0.02
INSTEAD = 0.90    # and one suggested in its place has at least this share of its open chapters
PROBE_STORIES = 2
PROBE_PER_SITE = 3   # entries, of up to 5 requests each
PROBE_SECONDS = 12.0
SLACK = 5         # words: sites differ in what a word is
NAMES = 3         # other names that a site is asked for in the whole search; one with its whole list at hand is asked for all
NAMES_SECONDS = 12.0  # for that in one round, after the last first answer
NAMES_WAIT = 3.0  # that a site waits for the others' first answers: they say which names the sites know
COMPARE_SECONDS = 2.0  # for comparing texts, after PROBE_SECONDS: about 0.3 s a pair
_AGAIN = 1000     # the place on its site of a result that came by another name: behind all others

_now = time.monotonic  # the tests' clock


@dataclass
class Hit:
    """The last block is this module's to fill, never a source's. Raises TypeError for a novel without a
    readable title, address or count: raised inside the site's own request, it is that site's error
    ("changed") instead of an end to every site's rows."""
    site: str
    url: str
    title: str
    form: str = UNKNOWN            # LIGHT: `count` is volumes, unless `rows` says otherwise
    count: Optional[int] = None    # chapters of the largest translation
    locked: int = 0                # of `count`, as far as the site says so
    ai: bool = False               # a machine translation, as far as the site says so
    alt_titles: List[str] = field(default_factory=list)
    authors: List[str] = field(default_factory=list)
    cover: Optional[str] = None
    year: Optional[int] = None
    status: Optional[str] = None   # any spelling goes in, status_word's comes out
    description: str = ""
    keeps: Optional[List[str]] = None  # only where it is not what Source.keeps says of the whole site
    rows: str = ""                 # WITHIN: `count` is chapters, of a light novel too (novels/sources Series.rows)

    label: str = ""                # the site's name for people
    # Set by search().
    story: Optional[int] = None    # hits of one number are one row; they follow each other, best first
    # How well the title fits the query: 5 equal, 4 begins with it, 3 contains it or has it as
    # another name, 2 all its words or a typo, 1 only the site's word for it, 0 a loose match.
    fit: Optional[int] = None
    why: List[str] = field(default_factory=list)    # what speaks for it: "most chapters"
    lacks: List[str] = field(default_factory=list)  # and against it: "no pictures"
    suggested: bool = False        # the one to take of its row
    # None: not looked at. {"sampled": chapters read, "missing": the share of its words that
    # the worst of them lacks or None, "checkable": the site says how many there should be}
    probe: Optional[dict] = None
    # Only of a search with a look-up that found the series; sent only when set (_EXTRA).
    fan: bool = False              # the site calls it a fan's work. A source's to fill
    lane: str = ""                 # "ln" | "wn", where the site or the title says it
    work: str = ""                 # the series of the database: "mangabaka:86193"
    unclear: bool = False          # two series have this name, and nothing says which it is
    textcheck: Optional[dict] = None  # {"verdict": sametext's, or "unchecked", "with": the site it was compared with}
    removed: bool = False          # the user took it out of its row ("Not this series"), with or without a look-up
    pasted: bool = False           # the novel of the link that the user pasted into the search

    def __post_init__(self) -> None:
        for name, kind in (("url", str), ("title", str), ("count", (int, float, type(None))), ("locked", (int, float, type(None)))):
            if not isinstance(getattr(self, name), kind):
                raise TypeError(f"a novel's {name} is {getattr(self, name)!r:.80}")
        self.count = None if self.count is None else int(self.count)
        self.locked = int(self.locked or 0)
        # What only describes it is no reason to do without it.
        self.alt_titles, self.authors = ([x for x in v if isinstance(x, str)] if isinstance(v, (list, tuple)) else []
                                         for v in (self.alt_titles, self.authors))
        self.year = self.year if isinstance(self.year, int) else None
        self.cover = self.cover if isinstance(self.cover, str) else None
        self.description = self.description if isinstance(self.description, str) else ""
        self.status = status_word(self.status)


def error(site: str, e: Exception) -> dict:
    """A site that gave no answer: {"site", "label", "kind", "message"}. The kinds differ
    in what a person can do (SearchTab.jsx NOVEL_ERRORS): "slow" try again, "rate_limited"
    try again later, "check" pass the Cloudflare check, "blocked" nothing, "changed" wait
    for a new version.
    A pasted link has more of them (sites/series_link.py), aio_search_cli.py _NovelSearch adds "crashed"."""
    status = getattr(e, "status", None)
    if status is None:
        status = getattr(getattr(e, "response", None), "status_code", None)
    kind = ("check" if isinstance(e, Check) else "changed" if status is None else "blocked" if status in (401, 403, 451) else
            "rate_limited" if status == 429 else "slow" if status in (0, 408) or status >= 500 else "changed")
    return {"site": site, "label": label(site), "kind": kind, "message": f"{type(e).__name__}: {e}"}


_EXTRA = ("fan", "lane", "work", "unclear", "textcheck", "removed", "pasted")


def _sent(h: Hit) -> dict:
    d = {k: v for k, v in asdict(h).items() if v or k not in _EXTRA}
    return {**d, "label": label(h.site)}


class _Turn:
    """One round, as its threads see it. A thread that outlasts its round keeps this one, whose time is
    over: it begins nothing more, and what it still brings is in the next round's view."""

    def __init__(self, asking: List["_Asked"], seconds: float) -> None:
        """seconds: until each of `asking` has had its time for the query."""
        self.asking = asking       # the sites that are asked for the query in this round
        self.end = time.monotonic() + seconds + NAMES_SECONDS  # of the other names; round() sets it once they have answered

    def for_names(self) -> float:
        return self.end - time.monotonic()


class _Slot:
    """A place among the sites that are asked at the same time. free() may come twice: from the site's
    thread, and from the round when that one's time is over."""

    def __init__(self, places: Any) -> None:
        self._places, self._lock = places, threading.Lock()

    def free(self) -> None:
        with self._lock:
            places, self._places = self._places, None
        if places:
            places.release()


class _Slots:
    """How many sites are asked at once in a search. Every request of its steps is in one of the slots,
    but not the waiting between two steps. None: as many as there are."""

    def __init__(self, most: Optional[int]) -> None:
        self.most = most
        self._places = threading.Semaphore(most) if most else None
        self._cond = threading.Condition()
        self._held: Dict[int, _Slot] = {}  # id(_Asked) -> its slot for the query

    def take(self, left: Optional[Callable[[], float]] = None) -> _Slot:
        """Waits for one, `left()` seconds at most: then the slot is of no place, and the caller's own look
        at the time ends it."""
        got = self._places is not None and self._places.acquire(timeout=None if left is None else max(0.0, left()))
        return _Slot(self._places if got else None)

    def begun(self, a: "_Asked", slot: _Slot) -> None:
        with self._cond:
            self._held[id(a)] = slot
            self._cond.notify_all()

    def changed(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def wait_for(self, asking: List["_Asked"], seconds: float) -> None:
        """Until each has answered or had its `seconds`. One that goes on after them gives its place to the next."""
        with self._cond:
            while True:
                now, going = time.monotonic(), []
                for a in asking:
                    if a.first.is_set():
                        continue
                    if a.began is None or now < a.began + seconds:
                        going.append(a)
                    elif id(a) in self._held:
                        self._held.pop(id(a)).free()
                if not going:
                    return
                self._cond.wait(min([a.began + seconds - now for a in going if a.began is not None], default=None))

    def rounds(self, sites: int, most: int = 3) -> int:
        """How many turns it takes until each of `sites` had one: 1 without a limit, `most` at most."""
        return max(1, min(most, -(-sites // self.most))) if self.most else 1


class _Asked:
    """One site for the whole search: what it said, and what it may still be asked. One thread at a
    time asks it, one request at a time. `source` stays the same object: one with its whole list at
    hand (Source.whole_list) holds it."""

    def __init__(self, source: Source, net: Net) -> None:
        self.source, self.net = source, net
        self.answer: Any = None          # to the query: its hits, or what it raised
        self.more: List[Hit] = []        # by other names; replaced, never changed
        self.tried: Set[str] = set()     # the names it answered (name_key)
        self.check: Optional[Check] = None  # stands before it, at the query or at a name
        self.heard = False               # it has answered something since it got its Net
        self.began: Optional[float] = None  # when it was asked for the query
        self.took = 0.0                  # for the query
        self.first = threading.Event()   # `answer` is there
        self.busy = threading.Lock()     # held during a request: _probe must not meet a late one
        self.thread: Optional[threading.Thread] = None
        self.paused = False              # not asked until round() names it: it did not answer the last searches
        self.by_link = False             # never asked for a title: its one entry is the pasted link's
        # What _probe read of its novels: url -> (Series, rows that can be read), None for whole volumes;
        # (url, place in that list) -> Page, None for a chapter that has no text to give.
        self.lists: Dict[str, Optional[tuple]] = {}
        self.pages: Dict[Tuple[str, int], Optional[Page]] = {}

    def reopen(self, net: Net) -> None:
        """It got past its check: `net` has the pass. It goes on where the check stopped it."""
        self.net, self.check, self.heard = net, None, False
        if not self.hits():
            self.answer, self.began, self.first = None, None, threading.Event()

    def hits(self) -> bool:
        return isinstance(self.answer, list)

    def call(self, ask: Callable[[Net], list], on_check: Optional[Callable[[Source], None]], left: Callable[[], float]) -> list:
        try:
            with self.busy:
                _limit(self.net, left)
                got = ask(self.net)
        except Check as e:
            self.check = e
            if on_check:  # before `first`: the round may end with it, and the caller has to know by then
                on_check(self.source)
            raise
        self.heard = True
        return got


def _limit(net: Any, left: Callable[[], float]) -> None:
    """Only while _Asked.busy is held: the site's one Net serves every step."""
    if isinstance(net, Net):  # tests pass anything
        net.left = left


def _item(h: Hit) -> Item:
    return Item(h.site, h.url, h.title, tuple(h.alt_titles), tuple(h.authors), h.year, h.fan)


class Search:
    """One search. names: a look-up of the query as a novel that was begun just now (works/resolve.py
    Ask). removed(work): the (site, url) that the user took out of this series, "" for the query's.
    on_check: called at once, on that site's thread, for a site that shows a browser check, at the
    query or at another name; pass it on to round() with a new Net once it is past it.
    on_status: gets a line of progress at each step, on the thread of round().
    pasted: the novel of a pasted link, `query` being its title without its version, which is `mark`
    ("ln", ...). It is in every round's view, whatever its site answers to the title; that
    answer's entry of the same novel is put into it. link_only: the user has switched its site off, so
    that `sources` has it for this entry alone.
    paused: sites that are not asked until round() is given a Net for them.
    max_sites: how many are asked at the same time. A site's time begins with its turn."""

    def __init__(self, query: str, sources: List[Tuple[Source, Net]], timeout: float, names: Any = None,
                 removed: Any = None, on_check: Optional[Callable[[Source], None]] = None,
                 on_status: Optional[Callable[[str], None]] = None, pasted: Optional[Hit] = None, mark: str = "",
                 link_only: bool = False, paused: Collection[str] = (), max_sites: Optional[int] = None) -> None:
        self.query, self.timeout, self.pasted, self.mark = query, timeout, pasted, mark
        self._status = on_status or (lambda _line: None)
        self._names, self._removed, self._on_check = names, removed, on_check
        self._asked = [_Asked(source, net) for source, net in sources]
        self._slots = _Slots(max_sites)
        for a in self._asked:
            a.paused = a.source.site in paused
        for a in self._asked if link_only and pasted else ():
            if a.source.site == pasted.site:
                a.by_link, a.answer = True, []
                a.first.set()
        self._shown: Set[str] = set()                   # the sites whose answers the last good round showed
        self._failed = False                            # the last round raised
        self._said: Set[Tuple[str, str]] = set()        # on stderr
        self._verdicts: Dict[tuple, str] = {}           # _probe's comparisons

    def round(self, passed: Optional[Dict[str, Net]] = None) -> List[dict]:
        """The hits in display order, after `timeout`, NAMES_SECONDS and PROBE_SECONDS at the latest,
        however many sites hang. Never raises for a site. The first round asks every site; a later one
        asks those that `passed` their check (site -> its new Net), each from where the check stopped it,
        and takes in what came too late. Not to be called while another runs. After an exception the last
        round's result still stands, and late() offers what the sites had answered to another one."""
        self._failed = True
        begin = [a for a in self._asked if not a.by_link and (not a.paused if passed is None else a.source.site in passed)]
        for a in begin if passed else ():
            if a.thread:
                a.thread.join(5.0)  # it met the check, so it makes no more requests
            a.paused = False
            a.reopen(passed[a.source.site])
        asking = [a for a in begin if a.answer is None]
        turn = _Turn(asking, self.timeout * self._slots.rounds(len(asking), len(asking)))
        if turn.asking:
            self._status(f"asking {_n(len(turn.asking), 'site')} for '{self.query}'" + (" again, past their check" if passed else ""))
        had = sum(len(a.more) for a in begin)
        for a in begin:
            a.thread = threading.Thread(target=self._ask, args=(a, turn), daemon=True)
            a.thread.start()
        self._slots.wait_for(turn.asking, self.timeout)
        self._say_answers(turn.asking)
        turn.end = time.monotonic() + NAMES_SECONDS * self._slots.rounds(sum(not a.source.whole_list for a in begin))
        join = self._joined()
        if join and begin:
            self._status("asking the sites that lack the series for its other names")
        for a in begin if join else ():
            if a.first.is_set():
                a.thread.join(max(0.0, turn.for_names()))
        if join and begin:
            self._status(f"other names brought {_n(max(0, sum(len(a.more) for a in begin) - had), 'more result')}")
        view = [a for a in self._asked if a.hits()]
        before, self._shown = self._shown, {a.source.site for a in view}
        for e in self.errors():
            if (e["site"], e["kind"]) not in self._said:
                self._said.add((e["site"], e["kind"]))
                print(f"[!] {e['site']}: novels could not be searched{' under every name' if e.get('answered') else ''}: {e['message']}", file=sys.stderr)
        # Copies: _arrange writes into the hits, and the next round starts from what the sites said.
        try:
            found = {a.source.site: (a.source, deepcopy(a.answer)) for a in view}
            more = {a.source.site: deepcopy(a.more) for a in view} if join else {}
            if self.pasted:
                self._put_link(found, more)
            hits = _arrange(self.query, list(found.values()), join, more or None, self._taken_out(join), self.mark)
            if any(_worth_reading(h) for h in hits):
                self._status("reading sample chapters of the best results")
            try:
                _probe(hits, self._asked, PROBE_SECONDS, join, self._verdicts, self._slots)
            except Exception as e:  # the rows are good without it
                print(f"[!] Sample chapters could not be checked: {type(e).__name__}: {e}", file=sys.stderr)
            _suggest(hits)
        except Exception:
            self._shown = before
            raise
        read = [h for h in hits if h.probe and h.probe["sampled"]]
        if read:
            self._status(f"read {_n(sum(h.probe['sampled'] for h in read), 'sample chapter')} of {_n(len(read), 'result')}")
        for h in hits if not join else ():
            h.fan = False
        sent = [_sent(h) for h in hits]
        self._failed = False
        return sent

    def _put_link(self, found: Dict[str, Tuple[Source, List[Hit]]], more: Dict[str, List[Hit]]) -> None:
        """The pasted novel, first of its site's hits and one with those for the same novel: they say
        what its page did not. Counts and address stay the page's own."""
        site, link = self.pasted.site, deepcopy(self.pasted)
        link.pasted = True
        source = next(a.source for a in self._asked if a.source.site == site)
        _source, hits = found.get(site, (source, []))
        twins = [h for h in (*hits, *more.get(site, ())) if source.same(link.url, h.url)]
        for h in twins:
            link.alt_titles = list(dict.fromkeys(n for n in (*link.alt_titles, h.title, *h.alt_titles) if n and n != link.title))
            link.authors, link.cover = link.authors or h.authors, link.cover or h.cover
            link.year, link.fan = link.year or h.year, link.fan or h.fan
            link.keeps = h.keeps if link.keeps is None else link.keeps
            link.description, link.status = link.description or h.description, link.status or h.status
        found[site] = source, [link, *(h for h in hits if all(h is not t for t in twins))]
        if site in more:
            more[site] = [h for h in more[site] if all(h is not t for t in twins)]

    def _say_answers(self, asking: List[_Asked]) -> None:
        got = [a for a in asking if a.first.is_set() and a.hits()]
        if asking:
            slow = sorted(got, key=lambda a: -a.took)[:3]
            self._status(f"{len(got)} of {_n(len(asking), 'site')} answered" + (
                f"; slowest: {', '.join(f'{label(a.source.site)} {a.took:.1f}s' for a in slow)}" if slow else ""))

    def errors(self) -> List[dict]:
        """What is missing in the last round's hits, as it stands now: a check that came after the
        deadline is one to pass, not a slow site. `answered`: its hits are shown, a check stopped it
        at another name. `pasted`: its entry is there from the link, but it did not answer to the title. After a round that raised, a site that answered is not in here though its hits
        are missing: that is not the site's doing, and the caller says it. Nor is one that said, late,
        that it has nothing: no other round would come for that."""
        out = []
        for a in self._asked:
            if a.by_link:
                continue
            if a.paused:
                out.append({**error(a.source.site, TimeoutError()), "kind": "paused", "message": "not asked: it did not answer the last searches"})
                continue
            site, shown = a.source.site, a.source.site in self._shown
            if a.check:
                out.append({**error(site, a.check), **({"answered": True} if shown else {})})
            elif shown or (a.hits() and (self._failed or not a.answer)):
                continue
            elif isinstance(a.answer, Exception) and not isinstance(a.answer, TimeoutError):
                out.append(error(site, a.answer))
            else:
                out.append({**error(site, TimeoutError()), "kind": "slow", "message": f"no answer in {self.timeout:.0f} seconds"})
        for e in out:
            if self.pasted and e["site"] == self.pasted.site:
                e["pasted"] = True
        return out

    def answers(self) -> Dict[str, Tuple[str, Optional[float]]]:
        """{site: ("" when it answered the query, else the kind of errors(); seconds it took, None while it
        has not ended)}, of the sites that were asked, without the pasted link's."""
        out = {}
        for a in self._asked:
            if a.began is not None and not (self.pasted and a.source.site == self.pasted.site):
                kind = "" if a.hits() else error(a.source.site, a.answer)["kind"] if isinstance(a.answer, Exception) and not isinstance(
                    a.answer, TimeoutError) else "slow"
                out[a.source.site] = kind, a.took if a.first.is_set() else None
        return out

    def late(self) -> bool:
        """A site answered with hits after the last round had ended: round({}) shows them."""
        return any(a.hits() and a.answer and a.source.site not in self._shown for a in self._asked)

    def refused(self, site: str) -> bool:
        """It showed its check again before it answered anything: its new pass is worth nothing."""
        return any(a.check is not None and not a.heard for a in self._asked if a.source.site == site)

    def _joined(self) -> Optional[Join]:
        found = self._names.result() if self._names else None  # the same for every call
        return Join(found, name_key) if found and found.selected else None

    def _taken_out(self, join: Optional[Join]) -> set:
        works = ["", *(w.ref for w in join.found.works)] if join else [""]
        out = {x for work in works for x in self._removed(work)} if self._removed else set()
        if out and self.pasted:  # stored by the address that the site's search gives
            source = next(a.source for a in self._asked if a.source.site == self.pasted.site)
            if any(site == source.site and source.same(url, self.pasted.url) for site, url in out):
                out.add((source.site, self.pasted.url))
        return out

    def _ask(self, a: _Asked, turn: _Turn) -> None:
        """One site's thread: the query, then other names."""
        if a.answer is None:
            slot = self._slots.take()
            a.began = began = time.monotonic()
            self._slots.begun(a, slot)
            try:
                a.answer = a.call(lambda net: a.source.search(self.query, net), self._on_check, lambda: began + self.timeout - time.monotonic())
            except Exception as e:  # a changed answer raises whatever it likes
                a.answer = e
            a.took = time.monotonic() - began
            slot.free()
            a.first.set()
            self._slots.changed()
            if a.took >= self.timeout:
                return
        if self._names and a.hits():
            join = self._joined()
            if join:
                self._ask_again(a, turn, join, self._taken_out(join))

    def _ask_again(self, a: _Asked, turn: _Turn, join: Join, out: set) -> None:
        """For names of the series until one finds it. A name is not begun when the site, as slow as it
        was, would not answer in time. `out`: the (site, url) that the user took out of the series.
        Which names come first depends on who has answered by then (NAMES_WAIT), the only thing in
        a search that does."""
        def has_it(hits: List[Hit]) -> bool:  # by the rule that builds the rows: a sequel or a fan's work is not it
            return any(p.named for p in join.place([_item(h) for h in hits if (h.site, h.url) not in out]))
        pasted = [self.pasted] if self.pasted else []
        if has_it(a.answer + a.more + [h for h in pasted if h.site == a.source.site]):
            return
        seen, whole = {h.url for h in a.answer + a.more}, a.source.whole_list
        if not whole:
            wait = time.monotonic() + NAMES_WAIT
            for o in turn.asking:
                o.first.wait(max(0.0, wait - time.monotonic()))
        first = [_item(h) for h in (*pasted, *(h for o in self._asked if o.hits() for h in o.answer))]
        names = [n for n in join.ask_for(first) if name_key(n) not in a.tried]
        for name in names if whole else names[:NAMES - len(a.tried)]:
            slot = None if whole else self._slots.take(turn.for_names)
            try:
                if turn.for_names() < (0.0 if whole else a.took):
                    return
                got = a.call(lambda net: a.source.again(name, net), self._on_check, turn.for_names)
            except Exception:  # its first answer stands. After a check it goes on with this name (reopen)
                return
            finally:
                if slot:
                    slot.free()
            a.tried.add(name_key(name))
            found = [h for h in got if h.url not in seen]
            seen |= {h.url for h in found}
            a.more = a.more + found
            if not whole and has_it(found):
                return


def search(query: str, sources: List[Tuple[Source, Net]], timeout: float, names: Any = None,
           removed: Any = None) -> Tuple[List[dict], List[dict]]:
    """A search of one round: (hits in display order, errors of the sites without an answer)."""
    s = Search(query, sources, timeout, names, removed)
    return s.round(), s.errors()


# -- the order ---------------------------------------------------------------------------

def _n(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _whole(x: Any) -> bool:
    """A hit or a series whose list is of whole volumes. Twin: UI-source/src/lib/novel.js rowsOf."""
    return x.rows == VOLUMES or (not x.rows and x.form == LIGHT)


def _version(h: Hit) -> Tuple[str, str]:
    """split_title, where a list of volumes is the light novel though its title does not say so."""
    words, mark = split_title(h.title)
    return words, mark or ("ln" if h.form == LIGHT else "")


def _row_key(h: Hit) -> Tuple[str, str]:
    """Equal for the hits of one row in a search without a look-up. One without any title is alone."""
    words, mark = _version(h)
    return joined(words) or h.url, mark


def _fit(query: str, h: Hit, mark: str = "") -> int:
    """Hit.fit by the titles alone. Spaces count as little as in _row_key: a row's hits fit alike.
    mark: the version that a pasted link's title names (`query` is without it)."""
    volume = volume_of(query)  # "Overlord, Vol. 4": what the sites have is Overlord
    (q, wanted), (title, own) = split_title(volume.story if volume else query), _version(h)
    wanted = mark or wanted

    def of(words: str) -> int:
        bare, want = (re.sub(r"^(?:the|an?) (?=.)", "", x) for x in (words, q))
        if joined(bare) == joined(want):
            return 5
        if _begins(bare, want):
            return 4
        parts = bare.split()
        if any(_begins(" ".join(parts[n:]), want) for n in range(1, len(parts))) or (
                not want.isascii() and want in bare):  # no spaces between words in Japanese
            return 3
        if set(want.split()) <= set(bare.split()) or (len(want) >= 6 and SequenceMatcher(None, want, bare).ratio() >= 0.9):
            return 2
        return 0
    best = of(title)
    if best == 5 and (own != wanted if wanted else own == "fan"):
        best = 4
    return max([best, *(min(3, of(split_title(n)[0])) for n in h.alt_titles)])


def _begins(words: str, want: str) -> bool:
    """Some first words of `words` are `want`, however either is spaced. Whole words: "over" does not
    begin "overlord"."""
    parts, key = words.split(), joined(want)
    return bool(key) and any(joined(" ".join(parts[:n])) == key for n in range(1, len(parts) + 1))


def _open(h: Hit) -> int:
    return max(0, (h.count or 0) - h.locked)


def _arrange(query: str, found: List[Tuple[Source, List[Hit]]], join: Optional[Join] = None,
             again: Optional[Dict[str, List[Hit]]] = None, removed: Collection[Tuple[str, str]] = (), mark: str = "") -> List[Hit]:
    """The hits worth showing, in display order and with everything about their place filled
    in. Rows: by fit, those with nothing but machine translations after others of the same
    fit; then by how many sites have them, then by their place on the site. Whole volumes
    and chapters count the same (user decision 2026-12-19).
    With a look-up (`join`; `again`: site -> what it found by other names) a hit of the series fits
    like an equal title (5) but stands behind those that the query itself found, in its row and
    among the rows; what stands apart comes after them.
    A pasted link's entry always fits and always shows, and its row is the first (unless the user
    took it out); inside its row it stands where its text puts it (user decision 2026-12-28).
    mark: as in _fit."""
    shown: List[Tuple[int, Hit]] = []  # (place on its site, hit)
    keeps, more = {source.site: source.keeps for source, _hits in found}, again or {}
    every = [h for source, hits in found for h in (*hits, *more.get(source.site, ()))]
    for h in every:
        h.removed = (h.site, h.url) in removed
    places: Dict[int, Place] = {}
    if join:
        mine = [h for h in every if not h.removed]
        places = {id(h): p for h, p in zip(mine, join.place([_item(h) for h in mine]))}
    typed: Dict[int, int] = {}  # how well the query itself fits
    for source, hits in found:
        placed = [*enumerate(hits), *enumerate(more.get(source.site, ()), _AGAIN)]
        for at, h in placed:
            typed[id(h)] = 5 if h.pasted else _fit(query, h, mark)
            if join and h.fan and not h.pasted:
                typed[id(h)] = min(4, typed[id(h)])
            h.fit = 5 if h.pasted or id(h) in places and places[id(h)].named else max(typed[id(h)], 1 if at < TRUSTED else 0)
        best = sorted((x for x in placed if x[1].fit or x[0] < _AGAIN), key=lambda x: (x[0] >= TRUSTED, -x[1].fit, x[1].ai, x[0]))[:PER_SITE]
        loose = [x for x in best if not x[1].fit]
        shown += [x for x in best if x[1].fit or x in loose[:LOOSE] or x[1].removed]
        # What the user took out always shows, or it could never be put back: without its series
        # it can fit nothing.
        shown += [x for x in placed if (x[1].removed or x[1].pasted) and x not in best]
    rows: Dict[tuple, List[Tuple[int, Hit]]] = {}
    row_of = _series_rows([h for _at, h in shown], places, join) if join else {}
    for at, h in shown:
        rows.setdefault(("removed", h.site, h.url) if h.removed else row_of.get(id(h)) or _row_key(h), []).append((at, h))

    def order(r: List[Tuple[int, Hit]]) -> tuple:
        hits = [h for _at, h in r]
        of_series = (not any(typed[id(h)] == 5 for h in hits), not any(typed[id(h)] for h in hits)) if join else ()
        return (not any(h.pasted and not h.removed for h in hits), -max(h.fit for h in hits), hits[0].removed, hits[0].unclear, *of_series, all(h.ai for h in hits),
                -len({h.site for h in hits}), min(at for at, _h in r), *((min((h.site, h.url) for h in hits),) if join else ()))

    def behind(h: Hit) -> tuple:
        wanted = mark or split_title(query)[1]
        return (wanted in ("ln", "wn") and h.lane != wanted, not typed[id(h)]) if join else ()

    def last(h: Hit) -> tuple:
        return (h.site, h.url) if join else ()  # without a look-up a tie stays as it came
    out: List[Hit] = []
    for n, row in enumerate(sorted(rows.values(), key=order), 1):
        for h in _best_first(sorted((h for _at, h in row), key=last), keeps, behind):
            h.story = n
            out.append(h)
    return out


def _series_rows(hits: List[Hit], places: Dict[int, Place], join: Join) -> Dict[int, tuple]:
    """id(hit) -> the key of its row (Join.rows), but for what the user took out; fills in what the
    look-up says of each."""
    mine = [h for h in hits if not h.removed]
    for h in hits:
        h.lane = m if (m := _version(h)[1]) in ("ln", "wn") else ""
    for h in mine:
        h.unclear = places[id(h)].unclear
    out = {id(h): key for h, key in zip(mine, join.rows([_item(h) for h in mine], [places[id(h)] for h in mine]))}
    for h in mine:
        if out[id(h)][0] == "series":
            h.work = join.found.works[out[id(h)][1]].ref
    return out


def _best_first(row: List[Hit], keeps: Dict[str, FrozenSet[str]], behind: Any = lambda h: ()) -> List[Hit]:
    """Machine translations below everything else, then as `behind` says, then the most open chapters, less PLAIN.
    Volumes are compared with volumes only, chapters with chapters. A site that the
    registry puts `under` others follows the last of them that has something open."""
    def keeps_of(h: Hit) -> FrozenSet[str]:
        return keeps[h.site] if h.keeps is None else frozenset(h.keeps)
    score: Dict[int, float] = {}
    for h in row:
        whole, kept = _whole(h), keeps_of(h)
        counts = [_open(x) for x in row if not x.ai and x.count is not None and _whole(x) == whole]
        most = max(counts, default=0)
        score[id(h)] = _open(h) / (most or 1) - (0 if "italics" in kept else PLAIN)
        if not h.ai and _open(h) == most > min(counts, default=most):
            h.why.append("most volumes" if whole else "most chapters")
        has = [x for x in ("italics", "pictures") if x in kept]
        if has:
            h.why.append("keeps " + " and ".join(has))
        if len(has) < 2:
            h.lacks.append("no " + " or ".join(x for x in ("italics", "pictures") if x not in has))
        if h.locked:
            h.lacks.append(f"{h.locked} locked")
    row = sorted(row, key=lambda h: (h.ai, behind(h), -score[id(h)], -len(keeps_of(h))))
    under = {name: site.under for name, site in BY_NAME.items()}
    for h in [h for h in row if under.get(h.site)]:
        above = [n for n, x in enumerate(row) if x.ai == h.ai and (_open(x) or x.count is None) and (
            x.site in under[h.site] or ("*" in under[h.site] and "*" not in under.get(x.site, ())))]
        if above and above[-1] > row.index(h):
            row.insert(above[-1], row.pop(row.index(h)))
    return row


def _suggest(hits: List[Hit]) -> None:
    """Marks the one to take of each row: the first that can be read. When _probe found that its text
    has gaps or is another story, the next one whose text is not known to, if that is no worse a choice
    otherwise: the same version and kind of list, no machine translation in place of a human one, and
    INSTEAD of the chapters. Else the first keeps the mark, and its card says what is wrong. The order
    stays: it is by what the sites say of themselves."""
    def bad(h: Hit) -> bool:
        return bool(h.probe and (h.probe["missing"] or 0) >= PROBE_WARN) or bool(h.textcheck and h.textcheck["verdict"] == sametext.DIFFERENT)

    def instead(h: Hit, first: Hit) -> bool:
        return not bad(h) and h.count is not None and _open(h) >= max(1, INSTEAD * _open(first)) and (
            _whole(h), h.lane, h.ai) == (_whole(first), first.lane, first.ai)
    rows: Dict[Optional[int], List[Hit]] = {}
    for h in hits:
        rows.setdefault(h.story, []).append(h)
    for row in rows.values():
        at = next((n for n, h in enumerate(row) if _open(h) or h.count is None), None)
        if at is None:
            continue
        first = row[at]
        if bad(first) and first.count is not None:  # a list of unknown length cannot be compared
            first = next((h for h in row[at + 1:] if instead(h, first)), first)
        first.suggested = True


# -- are the texts whole, and of one story ---------------------------------------------------

def _worth_reading(h: Hit) -> bool:
    return h.fit == 5 and not h.ai and not _whole(h) and not h.removed


def _to_compare(hits: List[Hit], rows: List[int], join: Optional[Join]) -> List[Tuple[Hit, Hit]]:
    """(hit, the one it is held against) for the hits of a series' row whose own title is not that
    of the row's first readable one: it was another name that brought them in."""
    out = []
    for n in rows if join else ():
        row = [h for h in hits if h.story == n and h.work and not h.ai and not _whole(h)]
        per_site: Dict[str, int] = {}
        for h in row[1:]:
            if name_key(h.title) != name_key(row[0].title):
                per_site[h.site] = per_site.get(h.site, 0) + 1
                h.textcheck = {"verdict": "unchecked", "with": row[0].site}
                if per_site[h.site] <= PROBE_PER_SITE:
                    out.append((h, row[0]))
    return out


def _places(a: _Asked, url: str, start: bool) -> List[int]:
    """Which chapters of its list are read: the first, middle and last, or (`start`) those that a
    comparison needs. [] while the list is not there."""
    units = (a.lists.get(url) or (None, []))[1]
    if start:
        return sametext.first_units([r["label"] for r in units])
    return sorted({0, len(units) // 2, len(units) - 1}) if units else []


def _texts(a: _Asked, url: str) -> List[Tuple[int, str]]:
    pages = dict(a.pages)  # a late thread may still add to it
    return [(n, "\n".join(b[2] for b in pages[u, n].blocks if b[0] == "p")) for u, n in sorted(pages) if u == url and pages[u, n]]


def _probe(hits: List[Hit], asked: List[_Asked], seconds: float, join: Optional[Join] = None,
           verdicts: Optional[Dict[tuple, str]] = None, slots: Optional[_Slots] = None) -> None:
    """Fills Hit.probe of the first rows whose title is the one asked for, from the first,
    middle and last open chapter of each entry: words received against words stated. Then
    Hit.textcheck, from the first chapters. Sites are read at once, each one request at a
    time; what is not there after `seconds` is left out. Whole volumes are not read, they are
    many requests each.
    What was read stays in _Asked and what was compared in `verdicts`: a later round asks only
    for what is not there, and says the same of the same entry."""
    full = [h for h in hits if _worth_reading(h)]
    rows = list(dict.fromkeys(h.story for h in full))[:PROBE_STORIES]
    pairs = _to_compare(hits, rows, join)
    slots = slots or _Slots(None)
    end, threads = _now() + seconds, []
    of, sampled = {a.source.site: a for a in asked}, []
    verdicts = {} if verdicts is None else verdicts

    def read(a: _Asked, steps: List[Tuple[str, bool]]) -> None:
        source, net = a.source, a.net

        def in_time() -> None:
            if _now() >= end:
                raise TimeoutError
        slot = slots.take(lambda: end - _now())
        if not a.busy.acquire(timeout=max(0.0, end - _now())):
            slot.free()
            return
        _limit(net, lambda: end - _now())
        try:
            for url, start in steps:
                if url not in a.lists:
                    in_time()
                    s = source.series(url, net)
                    source.vet(s, None, net)
                    e = best_edition(s.editions)  # what a download takes by itself
                    if _whole(s) or e is None or e.ai:
                        a.lists[url] = None
                    else:
                        in_time()
                        rows = source.units(s, e.id, net)
                        keep(source.site, url, e, len(s.editions) > 1, rows)
                        a.lists[url] = s, [r for r in rows if r["state"] == "open" and not r["volume"]]
                for n in _places(a, url, start):
                    if (url, n) in a.pages:
                        continue
                    in_time()
                    s, units = a.lists[url]
                    try:
                        got = source.text(s, units[n], net)
                    except (BadBody, Gone, Locked, Empty):  # says something about this chapter only
                        got = None
                    a.pages[url, n] = got if got is None or isinstance(got, Page) else Page(got)
        except Exception:  # the site does not answer as it should: no further request, and its cards say nothing
            return
        finally:
            a.busy.release()
            slot.free()
    for a in asked:
        site = a.source.site
        mine = [h for h in full if h.site == site and h.story in rows]
        if "count" not in a.source.keeps:
            for h in mine:
                h.probe = {"sampled": 0, "missing": None, "checkable": False}
            mine = []
        mine = mine[:PROBE_PER_SITE]
        sampled += mine
        steps = [(h.url, False) for h in mine] + [(url, True) for url in dict.fromkeys(h.url for pair in pairs for h in pair if h.site == site)]
        if any(url not in a.lists or any((url, n) not in a.pages for n in _places(a, url, start)) for url, start in steps):
            threads.append(threading.Thread(target=read, args=(a, steps), daemon=True))
    end += seconds * (slots.rounds(len(threads)) - 1)
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, end - _now()))
    for h in sampled:
        a = of[h.site]
        if a.lists.get(h.url, ()) is not None:  # not whole volumes, as it turned out
            h.probe = _measured([p for n in _places(a, h.url, False) if (p := a.pages.get((h.url, n)))])
    for h, first in pairs:
        texts = [_texts(of[x.site], x.url) for x in (h, first)]
        key = (h.site, h.url, first.site, first.url, *(tuple(n for n, _t in x) for x in texts))
        if key not in verdicts:
            if _now() >= end + COMPARE_SECONDS:
                continue  # stays "unchecked"
            verdicts[key] = sametext.compare(*([t for _n, t in x] for x in texts)) or "unchecked"
        h.textcheck["verdict"] = verdicts[key]


def _measured(pages: List[Page]) -> dict:
    lacking = [(p.stated - p.received, p.stated) for p in pages if p.stated]
    missing = max((n / of if n > SLACK else 0.0 for n, of in lacking), default=None)
    return {"sampled": len(lacking) or len(pages), "missing": None if missing is None else round(missing, 3),
            "checkable": bool(lacking) or not pages}


# -- a pasted link -------------------------------------------------------------------------

def card(h: Hit) -> dict:
    """The pasted novel alone, beside a search for comics."""
    return {**_sent(h), "pasted": True}


def link_hit(url: str, source: Source, net: Net) -> Hit:
    """The novel behind a link, for Search(pasted=). Raises what the source raises."""
    s = source.series(url, net)
    source.vet(s, None, net)
    best = best_edition(s.editions)
    return Hit(
        site=source.site, url=s.url, title=s.title, form=s.form, rows=s.rows, count=best.count if best else None, locked=best.locked if best else 0,
        ai=bool(best and best.ai), authors=s.authors, cover=s.cover, status=s.status, description=s.description[:600])
