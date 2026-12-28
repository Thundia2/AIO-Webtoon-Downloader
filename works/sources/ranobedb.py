"""RanobeDB (ranobedb.org): the volumes of light novels, with their English release dates. Not a
title source (sources/__init__.py _SOURCES): a series found by its title counts only when its
AniList or MyAnimeList id is the wanted one. Reader: novels/reference.py.

Measured 2026-12:
  - a search hit carries no foreign id, so telling whose it is takes a request per hit (series);
  - `sort_order` counts "sub" books (guide books) too, so it is no volume number; the title is;
  - an English date may lie in the future: the volume is announced, not out;
  - series translated from Japanese for the most part; web novels are not there at all.
Data under the ODbL (credit in the app). No key; 60 requests a minute.
"""

from __future__ import annotations

from typing import Any, List, NamedTuple, Optional, Tuple

from .. import http
from ..rate import Bucket

_API = "https://ranobedb.org/api/v0"
BUCKET = Bucket("ranobedb.org", "all", 1.1, 5)


class Book(NamedTuple):
    title: str
    main: bool     # False: a guide book, a collection beside the story
    english: int   # the first English release as 20171219; 0 when there is none


class Series(NamedTuple):
    id: str
    anilist: str   # "" when it names none
    mal: str
    books: Tuple[Book, ...]


def search(title: str, limit: int) -> List[str]:
    """The ids of the series a title finds, the likeliest first. One request."""
    d = http.ask("GET", f"{_API}/series", params={"q": title, "limit": limit})
    rows = d.get("series") if isinstance(d, dict) else None
    if not isinstance(rows, list):
        raise http.Failed("an answer without series")
    return http.parsed(lambda r: str(r["id"]), rows)[:limit]


def series(id: str) -> Series:
    """One request."""
    d = http.ask("GET", f"{_API}/series/{id}")
    s = d.get("series") if isinstance(d, dict) else None
    if not isinstance(s, dict) or not isinstance(s.get("books"), list):
        raise http.Failed("an answer without books")
    return Series(str(s.get("id") or id), str(s.get("anilist_id") or ""), str(s.get("mal_id") or ""),
                  tuple(b for b in http.parsed(_book, s["books"]) if b))


def _book(b: Any) -> Optional[Book]:
    if b.get("hidden"):
        return None
    return Book(str(b["title"]), b.get("book_type") == "main", int((b.get("c_release_dates") or {}).get("en") or 0))
