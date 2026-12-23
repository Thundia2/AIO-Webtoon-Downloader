"""Which chapters of a novel each site has, side by side: the "Compare chapters" panel of a search row.

compare(lists) puts the lists on common scales and says what each has of them. A scale is a row of
chapters (or of volumes) that several sites share. Sites count differently: one starts at 0, one counts
its author's notes, one begins again at 1 in every book. So a list is placed by what its rows are
CALLED: names that two lists share say by how much their numbers differ, and that shift may change on
the way (`_Shift`). Without shared names, equal numbers are taken for equal chapters only between lists
that count the same way, and the strip says so (basis "numbers"). A chapter's place in its list never
counts (user decision 2026-12-23): one extra row would move all behind it. What cannot be placed gets a
scale of its own rather than a false gap.

Not sites/chapter_merger.py, which does this for comics: that one knows a single number per chapter,
the same on every site, and feeds downloads. Nothing is downloaded by what this module says.

read(): the lists themselves, from the sites or from the store (sites/fetch_memo.py says why 15 minutes).
Used by aio_search_cli.py (run_compare_mode) and novels/search.py (keep). Drawn by
UI-source/src/lib/chapterCoverage.js novelScales; the shape is at compare().
Measured on sync-temp/names-research/p0/wn_offsets (local; replay: tools/_test_novel_coverage_replay.py).
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from novels.sources import Net, Source, best_edition
from works.store import CHAPTER_LISTS, CHAPTER_LISTS_S, Store

RUN = 5            # rows in a row with one shift make it a shift; fewer are chance
RUN_IN_BOOK = 3    # where a list begins again in every book, a book can be short
WIDE = 9           # chapters in one row at most: "Chapter 42 - 108" is not 66 of them
SURE = 0.30        # share of the shorter list's named rows that match: below it the strip says "by some names"
COUNT_ALIKE = 0.5  # share of the shorter list's numbers that both have, for lists without shared names
COPY = 0.95        # rows with the same label in the same place, where the labels say more than a number
LISTED = 8         # names of extras that are sent along

Key = Tuple[float, float]  # (book, number); book 0 where the numbers run through


# -- a row's label ------------------------------------------------------------------------

class Row(NamedTuple):
    book: Optional[float]   # "Book 2 - Chapter 5" has 2
    number: Optional[float]
    last: Optional[float]   # "Chapter 684-687" has 687
    aside: bool             # says that it is a side story, a note, an epilogue
    name: str               # comparable; "" for a row that is only a number


_NUM = r"(\d+(?:\.\d+)?)"
_DASH = r"[-\u2010-\u2015~]"
_ASIDE = re.compile(r"\b(?:side ?stor(?:y|ies)|ss ?\d+|extra|special|bonus|what if|prologue|epilogue|interlude|intermission|afterword|postscript"
                    r"|author'?s? (?:notes?|words|thoughts)|announcement|notice|testimonial|illustrations?)\b", re.I)
_TITLE_FIRST = re.compile(r"^[^\d]{6,}?\s+(?=(?:chapters?|ch|book)\b\s*[.:]?\s*\d|c\d)", re.I)  # "Battle Through the Heavens Chapter 1", "Shadow Slave C12"
_BOOK = re.compile(rf"^(?:part\s*\d+\s+)?(?:book|vol(?:ume)?|part|season)\.?\s*{_NUM}(?![\d.]*\w)\s*(?:(?:{_DASH}|[:,.])\s*)?", re.I)
_BOOK_BEHIND = re.compile(rf"^((?:chapter|ch)\.?\s*{_NUM[1:-1]})\s*book\s*(\d+)\s*:", re.I)  # "Chapter 387Book 2: Name"
_COUNTED = re.compile(r"^\d+\s+(?=(?:book|vol|volume|chapter|ch)\b\.?\s*\d|side ?stor)", re.I)  # "1237 Book 2: Chapter 434": the row's own number first
_BOOK_NAME = re.compile(rf"^[^\d]*?\s*{_DASH}\s*(?=(?:chapter|ch)\b|\d)", re.I)       # "The Ring - Chapter 1"
_CHAPTER = re.compile(rf"^(?:chapters?|ch|episode|ep|c)\s*[.:]?\s*{_NUM}(?:{_DASH}(\d+)(?![\d.])|\s+{_DASH}\s+(\d+)$)?|^{_NUM}(?=\b|[A-Za-z])", re.I)
_END = re.compile(rf"^\s*{_DASH}?\s*\(?end\b\)?", re.I)
_AGAIN = re.compile(rf"^(?:chapter\b\s*)?(?:{_DASH}\s*)?(?:chapter\s*)?{_NUM}(?![\d.]*\d)\s*(?:{_DASH}|[:.])?\s*", re.I)  # "Chapter 1168 - 1168: Name"
_ROMAN = {r: str(n) for n, r in enumerate("i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(), 1)}


def _plain(s: Any) -> str:
    s = unicodedata.normalize("NFKC", str(s or ""))
    return " ".join("".join(c for c in s if unicodedata.category(c) != "Cf").split())


def _name(s: str) -> str:
    """Equal for one name in two spellings: "Glorious Return, II" and "Glorious return (2)"."""
    s = re.sub(r"\(?\bend\b\)?\s*$", "", re.sub("['\u2018\u2019]", "", s.casefold()))
    words = re.sub(r"\bep\b", "episode", re.sub(r"[\W_]+", " ", s)).split()
    if words and words[-1] in _ROMAN:
        words[-1] = _ROMAN[words[-1]]
    out = re.sub(r"\bpart (?=\d+\b)", "", " ".join(words))
    return "" if len(out) < 3 or not re.search(r"[^\W\d]", out) else out


@lru_cache(maxsize=50000)  # sites copy each other's lists
def parse(label: str) -> Row:
    s = _COUNTED.sub("", _plain(label))
    aside, book, number, last, whole_row = _ASIDE.search(s), None, None, None, s
    if not _BOOK.match(s):
        s = _TITLE_FIRST.sub("", s)
    m = _BOOK.match(s)
    if m:
        book, s = float(m[1]), s[m.end():]
        if not re.match(r"(?:chapter|ch)\b", s, re.I):
            s = _BOOK_NAME.sub("", s)
    m = _BOOK_BEHIND.match(s)
    if m:
        book, s = float(m[2]), f"{m[1]}: {s[m.end():].lstrip(' :')}"
    m = _CHAPTER.match(s)
    if m:
        said, to = m[1] or m[4], m[2] or m[3]
        number, s = float(said), s[m.end():]
        whole, _dot, behind = said.partition(".")
        if not to and len(whole) > 2 and len(behind) > 1:
            to = whole[:-len(behind)] + behind  # "Chapter 896.897", "888.89"
            to = to if int(whole) < int(to) <= int(whole) + WIDE else None
            number = float(whole) if to else number
        if to and number < float(to) <= number + WIDE:
            last = float(to)
        elif to and not whole.startswith(to):
            s = f"{to} {s}"  # "Chapter 5-1: Rain" is a part of 5
        s = _END.sub("", s).lstrip(" -\u2010\u2011\u2012\u2013\u2014\u2015~:.,)")
        again = _AGAIN.match(s)
        if again and float(again[1]) == number:
            s = s[again.end():]
        if aside and re.match(r"side|extra|special|bonus|what", aside[0], re.I) and re.match(r"\W*(?:chapter|ch|\d|$)", whole_row[aside.end():], re.I) \
                and not re.match(r"(?:chapter|ch|\d)", whole_row, re.I):
            number, last, s = None, None, whole_row  # "Side Story Chapter 36" is not chapter 36
    return Row(book, number, last, bool(aside), _name(s))


def _volume(name: str) -> List[Key]:
    """The places of a whole volume: "Part 5 Volume 6" is (5, 6), "Volume 1-3" three of them."""
    s = _plain(name)
    m = re.search(rf"\bvol(?:ume)?s?\b\.?\s*{_NUM}(?:\s*{_DASH}\s*(\d+)\b)?", s, re.I) or re.fullmatch(rf"\D*{_NUM}(?:\s*{_DASH}\s*(\d+))?", s)
    if not m:
        return []
    arc = re.search(r"\b(?:part|year|arc)\s*(\d+)\b", s[:m.start()], re.I)
    book, first, last = float(arc[1]) if arc else 0.0, float(m[1]), int(m[2] or 0)
    return [(book, first), *((book, float(n)) for n in range(int(first) + 1, last + 1) if last <= first + WIDE)]


# -- a list ----------------------------------------------------------------------------------

@dataclass
class Listed:
    """A site's list as read() brings it. rows: [label, volume, within, state], novels/sources Source.units."""
    site: str
    url: str
    label: str                  # the site's name for people
    title: str = ""
    lane: str = ""              # "ln" | "wn", where the search knows it
    ai: bool = False
    edition: str = ""           # the translation, where the site has several
    rows: List[list] = field(default_factory=list)


class _List:
    """The chapters of one Listed, as keys in its own way of counting."""

    def __init__(self, src: Listed) -> None:
        self.src = src
        rows = [r for r in src.rows if not r[1]]
        counted = 2 * sum(bool(_COUNTED.match(_plain(r[0]))) for r in rows) > len(rows)
        rows = [(parse(re.sub(r"^\d+\s+", "", _plain(r[0])) if counted else r[0]), r) for r in rows]
        carried: Optional[float] = None
        told: List[Tuple[Row, Optional[float], list]] = []
        for p, r in rows:
            v = next(iter(_volume(r[2])), None) if r[2] else None
            carried = v[1] + 1000 * v[0] if v else p.book if p.book is not None else carried
            told.append((p, carried, r))
        if carried is None:
            told = _begun_again(told)
        first = min((b for _p, b, _r in told if b is not None), default=1.0)
        books: Dict[float, set] = {}
        for p, b, _r in told:
            if p.number is not None and not p.aside:
                books.setdefault(p.number, set()).add(first - 1 if b is None else b)
        again = sum(len(b) > 1 for b in books.values())
        self.by_book = again > max(2, 0.02 * len(books))  # else the books are only headings above numbers that run through
        self.has: Dict[Key, str] = {}      # key -> state, in the order of the list
        self.names: Dict[Key, str] = {}
        # Rows without a number, and side stories that begin again at 1: (label, name, state).
        self.extras: List[Tuple[str, str, str]] = []
        self.twice = 0                     # rows whose number was there before
        ends: Dict[tuple, set] = {}
        for p, b, _r in told:
            ends.setdefault((b, p.number), set()).add(p.last)
        for p, b, r in told:
            if p.number is None:
                self.extras.append((_plain(r[0]), p.name, r[3]))
                continue
            if len(ends[b, p.number]) > 1:
                p = p._replace(last=None)  # "1-1", "1-2", "1-3" are parts of one chapter
            book = (first - 1 if b is None else b) if self.by_book else 0.0
            keys = [(book, p.number)] if p.last is None else [(book, float(n)) for n in range(int(p.number), int(p.last) + 1)]
            new = [k for k in keys if k not in self.has]
            for k in new:
                self.has[k] = r[3]
            for k in keys if not new else ():
                if r[3] != "locked":
                    self.has[k] = r[3]
            if new and p.name and p.last is None:
                self.names[new[0]] = p.name
            elif not new and p.aside:
                self.extras.append((_plain(r[0]), p.name, r[3]))
            elif not new:
                self.twice += 1
        many = Counter(self.names.values())
        self.at = {k: n for n, k in enumerate(self.has)}
        self.unique = {name: k for k, name in self.names.items() if many[name] == 1}


def _begun_again(told: List[tuple]) -> List[tuple]:
    """A list that goes back to chapter 1 again and again has books, whose names it does not say. Once is
    not enough: the second time can be another upload of the same."""
    book, before, out = 1.0, 0.0, []
    for p, _b, r in told:
        if p.number is not None and (not p.aside or "prologue" in p.name):
            book += p.number <= 1 < before
            before = p.number
        out.append((p, book, r))
    return out if book > 2 else told


# -- how two lists count ----------------------------------------------------------------------

def _climbing(pairs: List[Tuple[int, int]]) -> List[int]:
    """The places in `pairs` (sorted by the first) of the longest chain that climbs in the second too:
    a name that stands somewhere else in the other list is another chapter."""
    tails: List[int] = []
    ends: List[int] = []
    before: List[Optional[int]] = []
    for i, (_a, b) in enumerate(pairs):
        n = bisect_left(tails, b)
        before.append(ends[n - 1] if n else None)
        tails[n:n + 1], ends[n:n + 1] = [b], [i]
    out, i = [], ends[-1] if ends else None
    while i is not None:
        out.append(i)
        i = before[i]
    return out[::-1]


class _Part(NamedTuple):
    """From one key of the list to another its numbers are `by` lower than in the other list."""
    start: Key
    end: Key
    book: float  # in the other list
    by: float
    rows: int


class _Shift:
    """A list's keys in the counting of another one. parts: sorted, never empty."""

    def __init__(self, parts: List[_Part], only: Any = None) -> None:
        """only: the keys that may come out. Where one list has books and the other does not, a chapter
        behind the last shared name may belong to the next book."""
        self.parts, self._starts, self._only = parts, [p.start for p in parts], only

    def __call__(self, k: Key) -> Optional[Key]:
        there = self._there(k)
        return there if self._only is None or there in self._only else None

    def _there(self, k: Key) -> Optional[Key]:
        n = max(0, bisect_right(self._starts, k) - 1)
        p = self.parts[n]
        after = self.parts[n + 1] if n + 1 < len(self.parts) else None
        if k > p.end and after and after.start[0] == k[0]:
            # Between two parts: as before the change, until that would run into what follows it.
            if p.start[0] != k[0] or (p.book, k[1] + p.by) >= (after.book, after.start[1] + after.by):
                p = after
        elif k < p.start and p.start[0] != k[0]:
            return None
        return (p.book, k[1] + p.by) if p.start[0] == k[0] else None


def _firsts(x: _List) -> List[Key]:
    """The first chapter of each of its books."""
    return sorted({k[0]: k for k in sorted(x.has, reverse=True)}.values())


@dataclass
class _Match:
    shift: _Shift
    basis: str    # "names" | "some_names" | "numbers"
    share: float  # how much of the shorter list agrees


def _lasting(runs: List[_Part], need: int) -> List[_Part]:
    """The runs of at least `need` rows, those with one shift made one."""
    parts: List[_Part] = []
    for p in sorted(r for r in runs if r.rows >= need):
        last = parts[-1] if parts else None
        if last and last.start[0] == p.start[0] and (last.book, last.by) == (p.book, p.by):
            parts[-1] = last._replace(end=max(last.end, p.end), rows=last.rows + p.rows)
        elif not last or p.start > last.end:
            parts.append(p)
    return parts


def _match(a: _List, b: _List) -> Optional[_Match]:
    """How `a` counts beside `b`, or None when nothing says."""
    common = sorted((a.at[k], b.at[b.unique[name]], k, b.unique[name]) for name, k in a.unique.items() if name in b.unique)
    chain = [common[i] for i in _climbing([(x, y) for x, y, _k, _l in common])]
    runs: List[_Part] = []
    for _x, _y, k, l in chain:
        by, last = l[1] - k[1], runs[-1] if runs else None
        if last and last.start[0] == k[0] and (last.book, last.by) == (l[0], by) and k > last.end:
            runs[-1] = last._replace(end=k, rows=last.rows + 1)
        else:
            runs.append(_Part(k, k, l[0], by, 1))
    parts = _lasting(runs, RUN_IN_BOOK if a.by_book or b.by_book else RUN)
    if not parts and len(chain) >= max(RUN, COUNT_ALIKE * min(len(a.names), len(b.names))):
        parts = _lasting(runs, 1)  # one counts notes that the other has not, every few chapters: so many names are no chance
    if parts:
        rows = sum(p.rows for p in parts)
        if a.by_book and b.by_book and all(p.start[0] == p.book for p in parts):
            # They number their books alike: so are those that share no names.
            told = {p.start[0] for p in parts}
            parts = sorted([*parts, *(_Part(k, k, k[0], 0.0, 0) for k in _firsts(a) if k[0] not in told)])
        share = rows / max(1, min(len(a.names), len(b.names)))
        return _Match(_Shift(parts, None if a.by_book == b.by_book else b.has), "names" if share >= SURE else "some_names", share)
    if a.by_book != b.by_book or (a.src.lane and b.src.lane and a.src.lane != b.src.lane):
        return None  # a light novel's chapter 5 is not the web novel's
    if len(common) >= RUN and 2 * sum(k == l for _x, _y, k, l in common) < len(common):
        return None  # the names they share have other numbers
    both = len(a.has.keys() & b.has.keys()) / max(1, min(len(a.has), len(b.has)))
    if both < COUNT_ALIKE:
        return None
    return _Match(_Shift([_Part(k, k, k[0], 0.0, 0) for k in _firsts(a)]), "numbers", both)


# -- the scales --------------------------------------------------------------------------------

def _runs(places: List[int]) -> List[List[int]]:
    """[first, last] of each unbroken stretch."""
    out: List[List[int]] = []
    for n in sorted(set(places)):
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


def _says(k: Key) -> str:
    """"12", "12.5", and "2:5" for chapter 5 of book 2 (volume 5 of part 2)."""
    return f"{k[0]:g}:{k[1]:g}" if k[0] else f"{k[1]:g}"


def _strip(src: Listed, basis: str, has: Dict[Key, str], scale: Dict[Key, int], **more: Any) -> dict:
    return {
        "site": src.site, "url": src.url, "label": src.label, "title": src.title, "lane": src.lane, "ai": src.ai, "edition": src.edition,
        "basis": basis, "runs": _runs([scale[k] for k, state in has.items() if state != "locked"]),
        "locked": _runs([scale[k] for k, state in has.items() if state == "locked"]), **{k: v for k, v in more.items() if v}}


def _chapters(lists: List[_List]) -> List[dict]:
    """The scales. Each begins with the list that has the most chapters; then always the list that agrees
    best with one that is already there, since two lists may know each other only through a third."""
    left, scales = [x for x in lists if x.has], []
    # (list, one on the scale) -> the match and what it is worth: how sure, how many of the list's
    # chapters get a place (through a shorter list, those behind its end have none), how alike.
    matches: Dict[Tuple[int, int], Tuple[Optional[_Match], tuple]] = {}
    while left:
        main = max(left, key=lambda x: (len(x.has), len(x.names)))
        placed: List[Tuple[_List, Callable[[Key], Optional[Key]], str, Optional[_Match]]] = [(main, lambda k: k, "scale", None)]
        left.remove(main)
        while left:
            best = None
            for x in left:
                for on in placed:
                    pair = id(x), id(on[0])
                    if pair not in matches:
                        m = _match(x, on[0])
                        told = (m.shift(k) for k in x.has) if m else ()
                        kept = sum(k is not None and on[1](k) is not None for k in told)
                        matches[pair] = m, (("numbers", "some_names", "names").index(m.basis), kept / len(x.has), m.share) if m else ()
                    m, worth = matches[pair]
                    # By numbers only onto the scale's own list: a chain of guesses is no guess.
                    if m and (m.basis != "numbers" or on[0] is main) and (best is None or worth > best[3]):
                        best = m, x, on, worth
            if best is None:
                break
            m, x, on, _worth = best

            def through(k: Key, first: _Shift = m.shift, then: Callable[[Key], Optional[Key]] = on[1]) -> Optional[Key]:
                there = first(k)
                return None if there is None else then(there)
            weak = "numbers" if on[2] == "numbers" else "some_names" if "some_names" in (m.basis, on[2]) else m.basis
            placed.append((x, through, weak, m))
            left.remove(x)
        on_scale: List[tuple] = []
        found: Dict[str, set] = {}
        for x, to, _basis, _m in placed:
            for k, name in x.names.items():
                found.setdefault(name, set()).add(to(k))
        named = {name: next(iter(ks)) for name, ks in found.items() if len(ks) == 1 and None not in ks}
        for x, to, basis, m in placed:
            has: Dict[Key, str] = {}
            lost = 0
            for k, state in x.has.items():
                there = to(k)
                if there is None or there in has:
                    lost += 1
                else:
                    has[there] = state
            on_scale.append((x, basis, has, lost, to, _by_name(x, has, named)))
        scales.append((main, on_scale, named))
    for x in lists:
        if not x.has and scales:  # no row has a number: only names can say what they are
            main, on_scale, named = max(scales, key=lambda s: len(x.extras) - len(_by_name(x, {}, s[2])))
            has = {}
            rest = _by_name(x, has, named)
            if len(has) >= max(RUN_IN_BOOK, SURE * len(x.extras)):
                on_scale.append((x, "names", has, 0, lambda k: k, rest))
    out = []
    for main, on_scale, _named in scales:
        keys = sorted({k for _x, _b, has, *_ in on_scale for k in has})
        scale = {k: n for n, k in enumerate(keys)}
        strips = []
        for x, basis, has, lost, to, extras in on_scale:
            strips.append(_strip(x.src, basis, has, scale, extras=len(extras), extra_names=extras[:LISTED], twice=x.twice,
                                 unplaced=lost, counts=_counts(x, main, to)))
        out.append({"kind": "chapters", "by_book": main.by_book, "scale": [_says(k) for k in keys], "strips": strips})
    return out


def _by_name(x: _List, has: Dict[Key, str], named: Dict[str, Key]) -> List[str]:
    """Put those of its extras that another site has as a numbered chapter into `has`, by their names (a
    side story that one counts on and the other does not). -> the labels of the others."""
    many, rest = Counter(name for _label, name, _state in x.extras), []
    for label, name, state in x.extras:
        k = named.get(name) if name and many[name] == 1 else None
        if k is None or k in has:
            rest.append(label)
        else:
            has[k] = state
    return rest


def _counts(x: _List, main: _List, to: Callable[[Key], Optional[Key]]) -> Any:
    """How its numbers differ from the scale's: "by_book" when one of them begins again in every book, else
    [[from its chapter, how much higher its number is], ...]."""
    if x.by_book != main.by_book:
        return "by_book" if x.by_book else "through"
    out: List[list] = []
    for k in sorted(x.has):
        there = to(k)
        if there is not None and there[0] == k[0] and (not out or out[-1][1] != k[1] - there[1]):
            out.append([_says(k), k[1] - there[1]])
    return out if any(d for _k, d in out) else None


def _volumes(lists: List[Listed]) -> List[dict]:
    """The scale of the volumes: whole ones, and those that a list of chapters names ("in_chapters")."""
    found = []
    for src in lists:
        whole = [r for r in src.rows if r[1]]
        rows = [(r[1], r[3]) for r in whole] or [(r[2], r[3]) for r in src.rows if r[2]]
        has: Dict[Key, str] = {}
        extras = []
        for name, state in rows:
            keys = _volume(name)
            if not keys:
                extras.append(_plain(name))
            for k in keys:
                if has.get(k) != "open":
                    has[k] = state
        if has or extras:
            found.append((src, "" if whole else "in_chapters", has, list(dict.fromkeys(extras))))
    if not any(not basis for _s, basis, _h, _e in found):
        return []  # no site has a volume to download
    arcs = {k[0] for _s, _b, has, _e in found for k in has}
    keys = sorted({k for _s, _b, has, _e in found for k in has})
    scale = {k: n for n, k in enumerate(keys)}
    return [{"kind": "volumes", "by_book": len(arcs) > 1, "scale": [_says(k) for k in keys],
             "strips": [_strip(s, basis or "scale", has, scale, extras=len(extras), extra_names=extras[:LISTED]) for s, basis, has, extras in found]}]


def _copies(lists: List[Listed]) -> Dict[int, str]:
    """place in `lists` -> the name of an earlier one that it has the rows of. Labels that are only
    numbers are alike without that."""
    out: Dict[int, str] = {}
    labels = [[_plain(r[0]) for r in x.rows] for x in lists]
    telling = [sum(bool(parse(s).name) for s in rows) >= 0.5 * max(1, len(rows)) for rows in labels]
    for n, rows in enumerate(labels):
        for m in range(n):
            if m not in out and telling[n] and telling[m] and min(len(rows), len(labels[m])) >= COPY * max(len(rows), len(labels[m])):
                if sum(a == b for a, b in zip(rows, labels[m])) >= COPY * max(len(rows), len(labels[m])):
                    out[n] = lists[m].label
                    break
    return out


def compare(lists: List[Listed]) -> List[dict]:
    """The scales, volumes first: [{"kind": "volumes" | "chapters", "by_book": its labels are "2:5",
    "scale": [label, ...], "strips": [strip, ...]}]. A strip is what one list has of the scale: "runs" and
    "locked" are [first, last] places on it; "basis" how it was placed ("scale": the scale is its own;
    "names" | "some_names" | "numbers" | "in_chapters"). Only where there is something to say: "extras" and
    "extra_names" (rows without a number), "twice" (numbers it lists again), "unplaced", "counts"
    (_counts), "copy_of". A list can be on a scale of volumes and on one of chapters."""
    copies = {(lists[n].site, lists[n].url): of for n, of in _copies(lists).items()}
    order = {id(x): n for n, x in enumerate(lists)}
    places = {(x.site, x.url): order[id(x)] for x in reversed(lists)}
    out = _volumes(lists) + _chapters([_List(x) for x in lists])
    for scale in out:
        scale["strips"].sort(key=lambda s: places[s["site"], s["url"]])
        for s in scale["strips"]:
            if (s["site"], s["url"]) in copies:
                s["copy_of"] = copies[s["site"], s["url"]]
    return out


# -- the lists -----------------------------------------------------------------------------------

def _key(site: str, url: str) -> str:
    return f"novel|{site}|{url}"


def keep(site: str, url: str, edition: Any, several: bool, units: List[dict]) -> None:
    """A list that was read anyway (novels/search.py _probe), for a comparison soon after."""
    if units:
        Store(CHAPTER_LISTS).put(_key(site, url), {"edition": edition.name if several else "", "ai": edition.ai, "rows": [
            [r["label"], r["volume"], r.get("within") or "", r["state"]] for r in units]})


def read(entries: List[dict], sources: Dict[str, Tuple[Source, Callable[[], Net]]], seconds: float,
         failed: Callable[[str, Exception], dict]) -> Tuple[List[Listed], List[dict]]:
    """The lists of `entries` ({site, url, label, title, lane}, a row of the search) in their order, and
    failed(site, error) for each that is not there after `seconds`. A site is asked for one thing at a
    time, sites beside each other. The translation is the one that a download takes by itself."""
    store, got, errors = Store(CHAPTER_LISTS), {}, {}

    def listed(e: dict, d: dict) -> Listed:
        return Listed(e["site"], e["url"], e.get("label") or e["site"], e.get("title") or "", e.get("lane") or "", bool(d["ai"]), d["edition"], d["rows"])

    def ask(site: str, mine: List[Tuple[int, dict]]) -> None:
        from sites.cf_pass import no_quiet_pass  # loads every handler, which aio_core must not
        with no_quiet_pass():  # the search has passed what can be passed
            read_all(site, mine)

    def read_all(site: str, mine: List[Tuple[int, dict]]) -> None:
        source, net = sources[site][0], None
        for n, e in mine:
            if time.monotonic() >= end:
                return
            try:
                net = net or sources[site][1]()
                s = source.series(e["url"], net)
                source.vet(s, None, net)
                best = best_edition(s.editions)
                units = source.units(s, best.id, net) if best else []
                if best:
                    keep(site, e["url"], best, len(s.editions) > 1, units)
                got[n] = listed(e, {"edition": best.name if best and len(s.editions) > 1 else "", "ai": bool(best and best.ai), "rows": [
                    [r["label"], r["volume"], r.get("within") or "", r["state"]] for r in units]})
            except Exception as x:  # a changed answer raises whatever it likes
                errors[n] = x
    waiting: Dict[str, List[Tuple[int, dict]]] = {}
    for n, e in enumerate(entries):
        d = store.get(_key(e["site"], e["url"]), CHAPTER_LISTS_S)
        if d is not None:
            got[n] = listed(e, d)
        elif e["site"] in sources:
            waiting.setdefault(e["site"], []).append((n, e))
        else:
            errors[n] = LookupError("this version cannot read the site")
    end = time.monotonic() + seconds
    threads = [threading.Thread(target=ask, args=x, daemon=True) for x in waiting.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    there = dict(got)  # a late thread may still add to it
    return ([there[n] for n in sorted(there)],
            [failed(e["site"], errors.get(n) or TimeoutError(f"no answer in {seconds:.0f} seconds")) for n, e in enumerate(entries) if n not in there])
