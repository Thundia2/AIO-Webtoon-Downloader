"""AniList (anilist.co): the second opinion for a name MangaBaka does not know, and the one
transport to its API: sites/external_metadata.py (the metadata enrichment) sends through `post`
too, with its own retries and waits.

Its robots.txt bans Claude's agents, so Claude sessions run without it (AIO_NAMES_SOURCES);
the look-up queries below were written from the published schema.
Limit: 90 requests a minute, 30 at times; the bucket keeps to the lower one.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from .. import http
from ..model import COMIC, NOVEL, Work
from ..rate import Bucket

URL = "https://graphql.anilist.co"
_FIELDS = """id idMal type format siteUrl popularity synonyms title { romaji english native }
 startDate { year } staff(perPage: 6) { edges { role node { name { full } } } }"""
_SEARCH = f"query($s: String!) {{ Page(perPage: 10) {{ media(search: $s, type: MANGA) {{ {_FIELDS} }} }} }}"
_RELATED = f"query($id: Int!) {{ Media(id: $id) {{ relations {{ edges {{ relationType(version: 2) node {{ {_FIELDS} }} }} }} }} }}"


def post(query: str, variables: Dict[str, Any], **kw: Any) -> Any:
    """The enrichment's request: the response as it is, whatever its status."""
    return http.send("POST", URL, json={"query": query, "variables": variables}, **kw)


class AniList:
    name = "anilist"
    search_bucket = related_bucket = Bucket("graphql.anilist.co", "all", 2.1, 5)

    def search(self, query: str) -> List[Work]:
        media = (_data(_SEARCH, {"s": query}).get("Page") or {}).get("media")
        return http.parsed(_work, [m for m in media or [] if m])

    def related(self, work: Work) -> List[Tuple[str, Work]]:
        edges = ((_data(_RELATED, {"id": int(work.id)}).get("Media") or {}).get("relations") or {}).get("edges")
        return http.parsed(lambda e: (str(e.get("relationType") or "").lower(), _work(e["node"])),
                           [e for e in edges or [] if e and (e.get("node") or {}).get("type") == "MANGA"])  # it may be an anime


def _data(query: str, variables: Dict[str, Any]) -> Dict[str, Any]:
    d = http.ask("POST", URL, json={"query": query, "variables": variables})
    if not isinstance(d, dict) or d.get("errors") or not isinstance(d.get("data"), dict):
        raise http.Failed("an answer without data")
    return d["data"]


def _work(m: Dict[str, Any]) -> Work:
    t = m.get("title") or {}
    main = tuple(dict.fromkeys(n for n in (t.get("english"), t.get("native"), t.get("romaji")) if n))
    staff = [e for e in ((m.get("staff") or {}).get("edges") or []) if e and (e.get("role") or "").startswith(("Story", "Art", "Original"))]
    return Work(
        source="anilist", id=str(m["id"]), kind=NOVEL if m.get("format") == "NOVEL" else COMIC, main=main,
        other=tuple(n for n in dict.fromkeys(m.get("synonyms") or []) if n and n not in main),
        authors=tuple(dict.fromkeys(n for n in (((e.get("node") or {}).get("name") or {}).get("full") for e in staff) if n)),
        year=(m.get("startDate") or {}).get("year"),
        rank=1e9 / max(m.get("popularity") or 0, 1),  # a count of followers; Work.rank is lower for more
        url=m.get("siteUrl") or "", ext={"my_anime_list": str(m["idMal"])} if m.get("idMal") else {})
