"""Finding novels on every site that has them, for --search --search-kind novels|both,
and what a pasted link to a novel leads to.

Apart from the comic search (sites/search_orchestrator.py) on purpose. That one merges
hits by title and rates sources by their pictures: a novel and its comic share the
title, and a light novel and its web novel share it too, though their text differs. So
here a row is made of equal titles in the same version only (novels/titles.py
fold_title): an alternative title is no reason, fan works carry the original's. A row
never means "the same text"; it is how the choice is shown. A novel site that fails does
not count against the same site's comics.

With a look-up (`names`, works/resolve.py Ask) that found the series, the sites that do not show
it are asked again under its other names, a row is one series of the database (works/join.py),
light novel and web novel together and labelled (`lane`), and results that came into the row by
another name are compared with it by their text. When the look-up finds nothing, is late or is
switched off, nothing here differs from a search without one.

The steps of search(): ask all sites, under one deadline, and again; _arrange (fit, cap per
site, rows, the order inside a row); _probe (read a few chapters of the best rows and see
whether their words are all there, and whether they are the same story), in a budget of its own.

Read by aio_search_cli.py (_search_novels, _novel_link). Result rows: components/novels/NovelResults.jsx
and lib/novel.js (novelRows, probeNote, textNote, hitNotes: story, fit, suggested, why, lacks, probe, _EXTRA) via
aio_core/search.py, as `novels` (flat, in display order) and `novel_errors` beside the
comics' `candidates`.
"""
from __future__ import annotations

import re
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from typing import Any, Collection, Dict, FrozenSet, List, Optional, Tuple

from novels import sametext
from novels.sources import LIGHT, UNKNOWN, VOLUMES, BadBody, Check, Empty, Gone, Locked, Net, Page, Source, best_edition, status_word
from novels.sources.registry import BY_NAME, label
from novels.titles import name_key, split_title, volume_of
from works.join import Item, Join, Place

PER_SITE = 12     # hits of one site at most; of them LOOSE of fit 0
LOOSE = 3
TRUSTED = 2       # a site's first hits stay in sight whatever their titles say: it may know a name it does not send
# What a text without italics and scene breaks costs in the order of a row, as a share of the
# row's most open chapters: it wins only over a formatted one that has less than 90% of them.
PLAIN = 0.10
PROBE_STORIES = 2
PROBE_PER_SITE = 3   # entries, of up to 5 requests each
PROBE_SECONDS = 12.0
SLACK = 5         # words: sites differ in what a word is
NAMES = 3         # other names that a site is asked for; one with its whole list at hand is asked for all
NAMES_SECONDS = 12.0  # for that, after the last first answer
NAMES_WAIT = 3.0  # that a site waits for the others' first answers: they say which names the sites know
COMPARE_SECONDS = 2.0  # for comparing texts, after PROBE_SECONDS: about 0.3 s a pair
_AGAIN = 1000     # the place on its site of a result that came by another name: behind all others

_now = time.monotonic  # the tests' clock


@dataclass
class Hit:
    """The last block is this module's to fill, never a source's."""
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
    # Set by search(), not for a pasted link.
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

    def __post_init__(self) -> None:
        self.status = status_word(self.status)


def error(site: str, e: Exception) -> dict:
    """A site that gave no answer: {"site", "label", "kind", "message"}. The kinds differ
    in what a person can do (SearchTab.jsx NOVEL_ERRORS): "slow" try again, "check" pass
    the Cloudflare check, "blocked" nothing, "changed" wait for a new version.
    aio_search_cli.py _novel_link adds "unsupported": a site this version knows but cannot
    read yet."""
    status = getattr(e, "status", None)
    if status is None:
        status = getattr(getattr(e, "response", None), "status_code", None)
    kind = ("check" if isinstance(e, Check) else "changed" if status is None else "blocked" if status in (401, 403, 451) else
            "slow" if status in (0, 408, 429) or status >= 500 else "changed")
    return {"site": site, "label": label(site), "kind": kind, "message": f"{type(e).__name__}: {e}"}


_EXTRA = ("fan", "lane", "work", "unclear", "textcheck", "removed")


def _sent(h: Hit) -> dict:
    d = {k: v for k, v in asdict(h).items() if v or k not in _EXTRA}
    return {**d, "label": label(h.site)}


class _Asked:
    """One site. Its thread asks it for the query and then for other names, one request at a time."""

    def __init__(self, source: Source, net: Net) -> None:
        self.source, self.net = source, net
        self.answer: Any = None          # its hits, or what it raised
        self.more: List[Hit] = []        # by other names; replaced, never changed
        self.first = threading.Event()   # `answer` is there
        self.busy = threading.Lock()     # held during a request: _probe must not meet a late one
        self.thread: Optional[threading.Thread] = None

    def ask(self, query: str) -> float:
        began = time.monotonic()
        try:
            with self.busy:
                self.answer = self.source.search(query, self.net)
        except Exception as e:  # a changed answer raises whatever it likes
            self.answer = e
        self.first.set()
        return time.monotonic() - began

    def ask_again(self, join: Join, others: List["_Asked"], took: float, until: Dict[str, float], out: set) -> None:
        """For names of the series until one finds it. `until["end"]` is there once all sites have
        answered; a name is not begun when the site, as slow as it was, would not answer in time.
        `out`: the (site, url) that the user took out of the series.
        Which names come first depends on who has answered by then (NAMES_WAIT), the only thing in
        a search that does."""
        def has_it(hits: List[Hit]) -> bool:  # by the rule that builds the rows: a sequel or a fan's work is not it
            return any(p.named for p in join.place([_item(h) for h in hits if (h.site, h.url) not in out]))
        if has_it(self.answer):
            return
        seen, whole = {h.url for h in self.answer}, self.source.whole_list
        if not whole:
            wait = time.monotonic() + NAMES_WAIT
            for o in others:
                o.first.wait(max(0.0, wait - time.monotonic()))
        first = [_item(h) for o in others if o.first.is_set() and isinstance(o.answer, list) for h in o.answer]
        for name in join.ask_for(first)[:None if whole else NAMES]:
            if time.monotonic() + (0.0 if whole else took) > until.get("end", float("inf")):
                return
            try:
                with self.busy:
                    found = [h for h in self.source.again(name, self.net) if h.url not in seen]
            except Exception:  # its first answer stands
                return
            seen |= {h.url for h in found}
            self.more = self.more + found
            if not whole and has_it(found):
                return


def _item(h: Hit) -> Item:
    return Item(h.site, h.url, h.title, tuple(h.alt_titles), tuple(h.authors), h.year, h.fan)


def search(query: str, sources: List[Tuple[Source, Net]], timeout: float, names: Any = None,
           removed: Any = None) -> Tuple[List[dict], List[dict]]:
    """(hits in display order, errors of the sites without an answer), after `timeout`, NAMES_SECONDS
    and PROBE_SECONDS at the latest, however many sites hang. Never raises for a site.
    names: a look-up of the query as a novel that was begun just now (works/resolve.py Ask).
    removed(work): the (site, url) that the user took out of this series, "" for the query's."""
    asked = [_Asked(source, net) for source, net in sources]
    until: Dict[str, float] = {}

    def joined() -> Optional[Join]:
        found = names.result() if names else None
        return Join(found, name_key) if found and found.selected else None

    def taken_out(join: Optional[Join]) -> set:
        works = ["", *(_id(w) for w in join.found.works)] if join else [""]
        return {x for work in works for x in removed(work)} if removed else set()

    def run(a: _Asked) -> None:
        took = a.ask(query)
        if names and isinstance(a.answer, list) and took < timeout:
            join = joined()
            if join:
                a.ask_again(join, asked, took, until, taken_out(join))
    for a in asked:
        a.thread = threading.Thread(target=run, args=(a,), daemon=True)
        a.thread.start()
    end = time.monotonic() + timeout
    for a in asked:
        a.first.wait(max(0.0, end - time.monotonic()))
    got = {a.source.site: a.answer for a in asked if a.first.is_set()}
    until["end"] = time.monotonic() + NAMES_SECONDS
    join = joined()
    if join:
        for a in asked:
            if a.source.site in got:
                a.thread.join(max(0.0, until["end"] - time.monotonic()))
    found: List[Tuple[Source, List[Hit]]] = []
    errors: List[dict] = []
    for a in asked:
        source = a.source
        answer = got.get(source.site, TimeoutError())
        if isinstance(answer, TimeoutError):
            errors.append({**error(source.site, answer), "kind": "slow", "message": f"no answer in {timeout:.0f} seconds"})
        elif isinstance(answer, Exception):
            errors.append(error(source.site, answer))
        else:
            found.append((source, answer))
    for e in errors:
        print(f"[!] {e['site']}: novels could not be searched: {e['message']}", file=sys.stderr)
    hits = _arrange(query, found, join, {a.source.site: a.more for a in asked} if join else None, taken_out(join))
    _probe(hits, asked, PROBE_SECONDS, join)
    for h in hits if not join else ():
        h.fan = False
    return [_sent(h) for h in hits], errors


def _id(work: Any) -> str:
    return f"{work.source}:{work.id}"


# -- the order ---------------------------------------------------------------------------

def _whole(x: Any) -> bool:
    """A hit or a series whose list is of whole volumes. Twin: UI-source/src/lib/novel.js rowsOf."""
    return x.rows == VOLUMES or (not x.rows and x.form == LIGHT)


def _version(h: Hit) -> Tuple[str, str]:
    """split_title, where a list of volumes is the light novel though its title does not say so."""
    words, mark = split_title(h.title)
    return words, mark or ("ln" if h.form == LIGHT else "")


def _fit(query: str, h: Hit) -> int:
    volume = volume_of(query)  # "Overlord, Vol. 4": what the sites have is Overlord
    (q, wanted), (title, mark) = split_title(volume.story if volume else query), _version(h)

    def of(words: str) -> int:
        bare, want = (re.sub(r"^(?:the|an?) (?=.)", "", x) for x in (words, q))
        if bare == want:
            return 5
        if bare.startswith(want + " "):
            return 4
        if f" {want} " in f" {bare} " or (not want.isascii() and want in bare):  # no spaces between words in Japanese
            return 3
        if set(want.split()) <= set(bare.split()) or (len(want) >= 6 and SequenceMatcher(None, want, bare).ratio() >= 0.9):
            return 2
        return 0
    best = of(title)
    if best == 5 and (mark != wanted if wanted else mark == "fan"):
        best = 4
    return max([best, *(min(3, of(split_title(n)[0])) for n in h.alt_titles)])


def _open(h: Hit) -> int:
    return max(0, (h.count or 0) - h.locked)


def _arrange(query: str, found: List[Tuple[Source, List[Hit]]], join: Optional[Join] = None,
             again: Optional[Dict[str, List[Hit]]] = None, removed: Collection[Tuple[str, str]] = ()) -> List[Hit]:
    """The hits worth showing, in display order and with everything about their place filled
    in. Rows: by fit, those with nothing but machine translations after others of the same
    fit; then by how many sites have them, then by their place on the site. Whole volumes
    and chapters count the same (user decision 2026-12-19).
    With a look-up (`join`; `again`: site -> what it found by other names) a hit of the series fits
    like an equal title (5) but stands behind those that the query itself found, in its row and
    among the rows; what stands apart comes after them."""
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
            typed[id(h)] = _fit(query, h)
            if join and h.fan:
                typed[id(h)] = min(4, typed[id(h)])
            h.fit = 5 if id(h) in places and places[id(h)].named else max(typed[id(h)], 1 if at < TRUSTED else 0)
        best = sorted((x for x in placed if x[1].fit or x[0] < _AGAIN), key=lambda x: (x[0] >= TRUSTED, -x[1].fit, x[1].ai, x[0]))[:PER_SITE]
        loose = [x for x in best if not x[1].fit]
        shown += [x for x in best if x[1].fit or x in loose[:LOOSE]]
    rows: Dict[tuple, List[Tuple[int, Hit]]] = {}
    row_of = _series_rows([h for _at, h in shown], places, join) if join else {}
    for at, h in shown:
        rows.setdefault(("removed", h.site, h.url) if h.removed else row_of.get(id(h)) or _version(h), []).append((at, h))

    def order(r: List[Tuple[int, Hit]]) -> tuple:
        hits = [h for _at, h in r]
        of_series = (not any(typed[id(h)] == 5 for h in hits), not any(typed[id(h)] for h in hits)) if join else ()
        return (-max(h.fit for h in hits), hits[0].removed, hits[0].unclear, *of_series, all(h.ai for h in hits),
                -len({h.site for h in hits}), min(at for at, _h in r), *((min((h.site, h.url) for h in hits),) if join else ()))

    def behind(h: Hit) -> tuple:
        wanted = split_title(query)[1]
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
    """id(hit) -> the key of its row; fills in what the look-up says of each. What belongs to no
    series is in a row by its own title, and in the series' row when a hit of the one series has
    that title too."""
    titled: Dict[str, set] = {}
    for h in hits:
        h.lane = m if (m := _version(h)[1]) in ("ln", "wn") else ""
        p = places.get(id(h), Place())
        h.unclear = p.unclear
        if p.work is not None:
            titled.setdefault(name_key(h.title), set()).add(p.work)
    out: Dict[int, tuple] = {}
    for h in hits:
        p, own = places.get(id(h), Place()), name_key(h.title)
        work = p.work
        if work is None and not (p.unclear or h.fan or h.removed) and len(titled.get(own, ())) == 1:
            (work,) = titled[own]
        if work is not None:
            h.work, out[id(h)] = _id(join.found.works[work]), ("series", work)
        elif p.unclear:
            out[id(h)] = ("unclear", h.site, h.url)
        else:
            out[id(h)] = ("title", own or h.url, h.fan or own.endswith("(fan)"))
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
    first = next((h for h in row if _open(h) or h.count is None), None)
    if first:
        first.suggested = True
    return row


# -- are the texts whole, and of one story ---------------------------------------------------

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


def _probe(hits: List[Hit], asked: List[_Asked], seconds: float, join: Optional[Join] = None) -> None:
    """Fills Hit.probe of the first rows whose title is the one asked for, from the first,
    middle and last open chapter of each entry: words received against words stated. Then
    Hit.textcheck, from the first chapters. Sites are read at once, each one request at a
    time; what is not there after `seconds` is left out. Whole volumes are not read, they are
    many requests each."""
    full = [h for h in hits if h.fit == 5 and not h.ai and not _whole(h) and not h.removed]
    rows = list(dict.fromkeys(h.story for h in full))[:PROBE_STORIES]
    pairs = _to_compare(hits, rows, join)
    end, threads = _now() + seconds, []
    pages: Dict[int, List[Page]] = {}  # id(hit) -> what was read of it so far; taken out when it turns out to be volumes
    starts: Dict[int, Dict[int, str]] = {id(h): {} for pair in pairs for h in pair}  # id(hit) -> place in the list -> text

    def read(a: _Asked, probed: List[Hit], compared: List[Hit]) -> None:
        source, net, lists = a.source, a.net, {}

        def units_of(h: Hit) -> Optional[tuple]:
            if _now() >= end:
                raise TimeoutError
            if id(h) not in lists:
                s = source.series(h.url, net)
                source.vet(s, None, net)
                e = best_edition(s.editions)  # what a download takes by itself
                if _whole(s) or e is None or e.ai:
                    lists[id(h)] = None
                else:
                    if _now() >= end:
                        raise TimeoutError
                    lists[id(h)] = s, [r for r in source.units(s, e.id, net) if r["state"] == "open" and not r["volume"]]
            return lists[id(h)]

        def page(h: Hit, s: Any, units: List[dict], n: int) -> Optional[Page]:
            if _now() >= end:
                raise TimeoutError
            try:
                got = source.text(s, units[n], net)
            except (BadBody, Gone, Locked, Empty):
                return None  # says something about this chapter only
            got = got if isinstance(got, Page) else Page(got)
            if id(h) in starts:
                starts[id(h)][n] = "\n".join(b[2] for b in got.blocks if b[0] == "p")
            return got
        if not a.busy.acquire(timeout=max(0.0, end - _now())):
            return
        try:
            for h in probed:
                found = units_of(h)
                if found is None:
                    del pages[id(h)]
                    continue
                s, units = found
                for n in sorted({0, len(units) // 2, len(units) - 1}) if units else ():
                    got = page(h, s, units, n)
                    if got:
                        pages[id(h)].append(got)
            for h in compared:
                s, units = units_of(h) or (None, [])
                for n in sametext.first_units([r["label"] for r in units]):
                    if n not in starts[id(h)]:
                        page(h, s, units, n)
        except Exception:  # the site does not answer as it should: no further request, and its cards say nothing
            return
        finally:
            a.busy.release()
    for a in asked:
        site = a.source.site
        mine = [h for h in full if h.site == site and h.story in rows]
        compared = list({id(h): h for pair in pairs for h in pair if h.site == site}.values())
        if "count" not in a.source.keeps:
            for h in mine:
                h.probe = {"sampled": 0, "missing": None, "checkable": False}
            mine = []
        mine = mine[:PROBE_PER_SITE]
        pages.update((id(h), []) for h in mine)
        if mine or compared:
            threads.append(threading.Thread(target=read, args=(a, mine, compared), daemon=True))
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, end - _now()))
    for h in full:
        got = pages.get(id(h))  # a late thread may still take it out
        if got is not None:
            h.probe = _measured(list(got))
    for h, first in pairs:
        if _now() >= end + COMPARE_SECONDS:
            break  # the others stay "unchecked"
        texts = [[t for _n, t in sorted(dict(starts[id(x)]).items())] for x in (h, first)]
        h.textcheck["verdict"] = sametext.compare(*texts) or "unchecked"


def _measured(pages: List[Page]) -> dict:
    lacking = [(p.stated - p.received, p.stated) for p in pages if p.stated]
    missing = max((n / of if n > SLACK else 0.0 for n, of in lacking), default=None)
    return {"sampled": len(lacking) or len(pages), "missing": None if missing is None else round(missing, 3),
            "checkable": bool(lacking) or not pages}


# -- a pasted link -------------------------------------------------------------------------

def of_link(url: str, source: Source, net: Net) -> dict:
    """The novel behind a link, as a hit. Raises what the source raises."""
    s = source.series(url, net)
    source.vet(s, None, net)
    best = best_edition(s.editions)
    return _sent(Hit(
        site=source.site, url=s.url, title=s.title, form=s.form, rows=s.rows, count=best.count if best else None, locked=best.locked if best else 0,
        ai=bool(best and best.ai), authors=s.authors, cover=s.cover, status=s.status, description=s.description[:600]))
