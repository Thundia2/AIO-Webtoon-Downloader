"""MangaDex (mangadex.org) as a chapter-number reference: which English chapter numbers one of
its entries lists. Two requests: the entries a title finds, with the ids each carries at other
databases, and the numbers of one entry. Not the MangaDex site handler (sites/mangadex.py),
which downloads; this is a leaf and reads numbers only. Reader: sites/chapter_reference.py.

Measured 2026-12 on 143 series: the first hit of a title is often ANOTHER series (6 of 28), so
an entry is taken by id, never by position; 8 series had two entries with one AniList id.
`includeUnavailable` counts chapters MangaDex lists but no longer serves: a number exists
whether or not it can be read there. Limit: 5 requests a second for everything; the bucket
keeps well under it.
"""

from __future__ import annotations

from typing import Any, List, NamedTuple

from .. import http
from ..rate import Bucket

_API = "https://api.mangadex.org"
BUCKET = Bucket("api.mangadex.org", "reference", 0.4, 3)


class Entry(NamedTuple):
    id: str
    anilist: str        # links.al, "" when the entry has none
    manga_updates: str  # links.mu: the numeric id on old entries, the base-36 form on new ones


def entries(title: str) -> List[Entry]:
    d = http.ask("GET", f"{_API}/manga", params={"title": title, "limit": 10})
    rows = d.get("data") if isinstance(d, dict) else None
    if not isinstance(rows, list):
        raise http.Failed("an answer without data")
    return http.parsed(_entry, rows)


def _entry(row: Any) -> Entry:
    links = (row["attributes"].get("links") or {})
    return Entry(str(row["id"]), str(links.get("al") or ""), str(links.get("mu") or ""))


def numbers(entry_id: str) -> List[str]:
    """The chapter numbers of an entry's English chapters as MangaDex writes them ("12", "12.5",
    "12.10"), in no order. A chapter without a number is left out."""
    d = http.ask("GET", f"{_API}/manga/{entry_id}/aggregate", params={"translatedLanguage[]": "en", "includeUnavailable": "1"})
    volumes = d.get("volumes") if isinstance(d, dict) else None
    if volumes is None or d.get("result") == "error":
        raise http.Failed("an answer without volumes")
    out: List[str] = []
    for volume in _values(volumes):
        for chapter in _values((volume or {}).get("chapters") or {}):
            number = (chapter or {}).get("chapter")
            if isinstance(number, str) and number and number != "none":
                out.append(number)
    return out


def _values(d: Any) -> list:
    """An empty JSON object comes as a list."""
    return list(d.values()) if isinstance(d, dict) else list(d or [])
