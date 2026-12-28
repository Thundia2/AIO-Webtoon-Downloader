"""MangaUpdates (mangaupdates.com): the release records of one series, as a chapter-number
reference. Not a title source (sources/__init__.py _SOURCES): it is asked by id only.

A record is one scanlation release: a "chapter" text ("143", "58.5", "20-22", "7a") and a
"volume" text or none. Readers, both through works/reference.py Run.releases:
sites/chapter_reference.py (comics: numbers) and novels/reference.py (novels: parts, volume).

Measured 2026-12 on 140 series:
  - the series is named by its numeric id in `search` with search_type "series". A TITLE sent
    there, or an id the site does not know, answers the SITE-WIDE feed (10,000 hits). A row
    names its series only by `record.title`, and a series' rows all carry one title, so a
    page with two titles is refused (page);
  - `perpage` over 100 silently becomes 40;
  - other databases (MangaBaka, Atsumaru) hold the id in base 36 (series_id);
  - half the series list no decimal at all; novels are numbered per volume or are one range;
  - novels: "LN 7" is a volume text, "5 (c.170)" the fifth chapter of its volume with its number
    in the whole story behind it, "1 + 3 + 11.5" three chapters.
No key. One request a second was never refused; the bucket keeps under it.
"""

from __future__ import annotations

import re
from typing import Any, FrozenSet, List, NamedTuple, Optional, Tuple

from .. import http
from ..rate import Bucket

_API = "https://api.mangaupdates.com/v1/releases/search"
BUCKET = Bucket("api.mangaupdates.com", "releases", 1.2, 2)
PER_PAGE = 100
MAX_PAGES = 30   # the longest series measured took 24
_MAX_RANGE = 3000  # "1-99999" is a typing error, not that many chapters


class Release(NamedTuple):
    chapter: str  # "" when the record has none (a volume release)
    volume: str


def series_id(slug: Any) -> Optional[int]:
    """The numeric id of the base-36 form other databases store, None for anything else."""
    try:
        return int(str(slug), 36) if slug and str(slug).isalnum() else None
    except ValueError:
        return None


def page(series: int, n: int) -> Tuple[List[Release], int]:
    """(the records of page n, counted from 1; how many records the series has). One request."""
    d = http.ask("POST", _API, json={"search": str(series), "search_type": "series", "perpage": PER_PAGE, "page": n})
    rows = d.get("results") if isinstance(d, dict) else None
    if not isinstance(rows, list):
        raise http.Failed("an answer without results")
    total = d.get("total_hits")
    records = http.parsed(_record, rows)
    if len({title for title, _ in records}) > 1:
        raise http.Failed("records of several series")  # the site-wide feed: see the header
    return [release for _, release in records], total if isinstance(total, int) else len(rows)


def _record(row: Any) -> Tuple[str, Release]:
    rec = row["record"]
    return str(rec.get("title") or ""), Release(str(rec.get("chapter") or "").strip(), str(rec.get("volume") or "").strip())


_N = r"\d+(?:\.\d+)?"
_TAIL = re.compile(r"\s*(?:\((?:end)\)\s*$|\+.*$)", re.I)   # "143 (end)", "12 + Extra"
_VERSION = re.compile(rf"({_N})\s*v\d+", re.I)              # "35v2" is chapter 35 again
_RANGE = re.compile(rf"({_N})\s*-\s*({_N})")
_LIST = re.compile(rf"{_N}(?:\s*[,&]\s*{_N})+")


def numbers(chapter: str) -> FrozenSet[float]:
    """The chapter numbers one record's text names. "20-22" is 20, 21, 22; "34-40.5" is 34 to 40
    and 40.5; "7-7.5" is 7 and 7.5 (measured: a chapter and its extra, 29 of 33 such records).
    "93.1-93.5" is every tenth between: pieces of one chapter, which the reader must see as a
    run (sites/chapter_merger.py: a peer's own run confirms nothing), not as two stray decimals.
    Nothing for a letter part ("7a": the same cut as a site's 7.1, so no second
    opinion; user decision), for a name ("Omake") and for a range no series has."""
    t = _TAIL.sub("", (chapter or "").strip()).strip()
    t = _VERSION.sub(r"\1", t)
    if re.fullmatch(_N, t):
        return frozenset({float(t)})
    m = _RANGE.fullmatch(t)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        if b < a or b - a > _MAX_RANGE:
            return frozenset()
        if int(a) == int(b) and a != int(a):
            lo, hi = round((a - int(a)) * 10, 6), round((b - int(b)) * 10, 6)
            if lo != int(lo) or hi != int(hi):
                return frozenset()  # "7.01-7.05": what lies between is not known
            return frozenset(round(int(a) + k / 10, 1) for k in range(int(lo), int(hi) + 1))
        first = int(a) if a == int(a) else int(a) + 1
        return frozenset({a, b, *map(float, range(first, int(b) + 1))})
    if _LIST.fullmatch(t):
        return frozenset(map(float, re.findall(_N, t)))
    return frozenset()


# ── novels ──

class Part(NamedTuple):
    number: float
    part: int  # 0: the whole chapter; "7a" is part 1 of chapter 7, "7b" part 2


_PIECE = rf"({_N})([a-z]?)"
_NOVEL_RANGE = re.compile(rf"{_PIECE}\s*-\s*{_PIECE}", re.I)
_NOVEL_VERSION = re.compile(rf"({_N}[a-z]?)\s*v\d+", re.I)


def _part(number: str, letter: str) -> Part:
    return Part(float(number), ord(letter.lower()) - ord("a") + 1 if letter else 0)


def parts(chapter: str) -> FrozenSet[Part]:
    """What one record of a NOVEL names; numbers() is the reading for comics. A letter part is
    said (user decision: it is shown at a site's 7.1 or "7 part 1"), where numbers() ignores it.
    What stands in brackets is dropped, and words between "+" are ("1 + Prologue" is 1)."""
    t = _NOVEL_VERSION.sub(r"\1", re.sub(r"\([^)]*\)", " ", chapter or ""))
    out: set = set()
    for piece in re.split(r"[+,&]", t):
        piece = piece.strip()
        one, span = re.fullmatch(_PIECE, piece, re.I), _NOVEL_RANGE.fullmatch(piece)
        if one:
            out.add(_part(*one.groups()))
        elif span:
            a, b = _part(*span.group(1, 2)), _part(*span.group(3, 4))
            if a.number == b.number:
                out |= {Part(a.number, n) for n in range(a.part, b.part + 1)}
            elif 0 < b.number - a.number <= _MAX_RANGE:
                out |= {a, b, *(Part(float(n), 0) for n in range(int(a.number) + 1, int(b.number) + 1) if n < b.number)}
    return frozenset(out)


def volume(text: str) -> Optional[float]:
    """"7", "LN 7", "Vol. 7" -> 7.0. None for no volume, for several ("6-7") and for words."""
    m = re.fullmatch(rf"(?:ln|wn|v(?:ol(?:ume)?)?)?\.?\s*({_N})", (text or "").strip(), re.I)
    return float(m.group(1)) if m else None
