"""MangaBaka (mangabaka.org): comics and novels of all countries, no key.

Terms read 2026-12: CC BY-NC-SA, credit in the app, no bulk copying through the API, answers may
be cached. Limits per address: 30 searches a minute, 180 other requests, 5 at once; one search
per 1.2 s was refused, one per 2.2 s never.
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

from .. import http
from ..model import COMIC, NOVEL, Work
from ..rate import Bucket

_API = "https://api.mangabaka.org/v1/series"
_BY_ID = "https://api.mangabaka.org/v1/source"
_KINDS = {"novel": NOVEL, "manga": COMIC, "manhwa": COMIC, "manhua": COMIC, "oel": COMIC}


class MangaBaka:
    name = "mangabaka"
    search_bucket = Bucket("api.mangabaka.org", "search", 2.2, 5)
    related_bucket = Bucket("api.mangabaka.org", "other", 0.4, 5)

    def search(self, query: str) -> List[Work]:
        # Without a kind filter: one answer serves comics and novels, and holds the comic a
        # novel's look-up may have to follow. limit=10 is what the selection was measured on.
        rows = _rows(http.ask("GET", f"{_API}/search", params={"q": query, "limit": 10}))
        return [w for w in http.parsed(_work, rows) if w]

    def related(self, work: Work) -> List[Tuple[str, Work]]:
        rows = _rows(http.ask("GET", f"{_API}/{work.id}/relationships", params={"limit": 50}))
        found = http.parsed(lambda r: (str(r.get("relation_type") or ""), _work(r.get("series"))), rows)
        return [(label, w) for label, w in found if w]

    def by_anilist(self, anilist_id: Any) -> List[Work]:
        """The active entries that carry this AniList id: one for 141 of 141 series measured
        2026-12. Counts against related_bucket (it is not a search). Reader:
        works/reference.py, for the entry's MangaUpdates id."""
        d = http.ask("GET", f"{_BY_ID}/anilist/{int(anilist_id)}")
        rows = (d.get("data") or {}).get("series") if isinstance(d, dict) and isinstance(d.get("data"), dict) else None
        if not isinstance(rows, list):
            raise http.Failed("an answer without series")
        return [w for w in http.parsed(_work, rows) if w]


def _rows(d: Any) -> list:
    rows = d.get("data") if isinstance(d, dict) else None
    if not isinstance(rows, list):
        raise http.Failed("an answer without data")
    return rows


def _work(e: Any) -> Optional[Work]:
    """None for an entry merged into another one or withdrawn."""
    if not isinstance(e, dict) or e.get("id") is None or e.get("state") != "active" or e.get("merged_with"):
        return None
    rows = [x for group in (e.get("secondary_titles") or {}).values() for x in group or []] + list(e.get("titles") or [])
    main = _unique([e.get("title"), e.get("native_title"), e.get("romanized_title")])
    return Work(
        source="mangabaka", id=str(e["id"]), kind=_KINDS.get(e.get("type"), ""), main=main,
        other=_unique([x.get("title") for x in rows if isinstance(x, dict)], main),
        authors=_unique((e.get("authors") or []) + (e.get("artists") or [])),
        year=e.get("year") if isinstance(e.get("year"), int) else None,
        rank=float(((e.get("popularity") or {}).get("global") or {}).get("current") or 1e9),
        url=e.get("canonical_url") or f"https://mangabaka.org/{e['id']}",
        ext={k: str(v["id"]) for k, v in (e.get("source") or {}).items() if isinstance(v, dict) and v.get("id")})


def _unique(names: list, but: Tuple[str, ...] = ()) -> Tuple[str, ...]:
    return tuple(n for n in dict.fromkeys(n for n in names if isinstance(n, str) and n.strip()) if n not in but)
