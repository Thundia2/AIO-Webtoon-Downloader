"""ElfToon (elftoon.net): comics, with paid chapters listed as placeholders.

The site left MangaThemesia on elftoon.com for its own app on elftoon.net in 2026.
Old elftoon.com links answer 301 and end at the series' new address.

Sources, all public:
  - `/api/ai/series/{slug}`: metadata and the whole chapter list in one answer
    (`is_free` per chapter), and `/api/ai/search`. The site's llms.txt opens this API
    to direct callers, 60 requests a minute.
  - the chapter page: its embedded data has a `pages` array with each page's address.

A free chapter's pages are ordinary image files. A paid one's come back redacted (no
address), and the site can serve pages scrambled (`protectionConfig.isProtected`);
both are refused here, never worked around.

Tests: tests/test_elftoon_handler.py. Registered in sites/__init__.py _BASE_HANDLERS.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin, urlparse

from .base import (
    BaseSiteHandler, IncompleteChapterError, NovelNotSupportedError, SearchHit,
    SiteComicContext, locked_refusal,
)

_BASE_URL = "https://elftoon.net"
_API = f"{_BASE_URL}/api/ai"
_HOST = "elftoon.net"
_SERIES_PATH = re.compile(r"^/series/(comic|novel)/([^/]+)")
# The page data is JSON inside JavaScript strings: self.__next_f.push([1,"..."]).
_DATA_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')


def _epoch(value: Any) -> int:
    try:
        return int(dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _array_after(data: str, key: str) -> Optional[List[Dict]]:
    """The JSON array that follows `"key":` in the page data, or None."""
    at = data.find(f'"{key}":[')
    if at < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(data, at + len(key) + 3)[0]
    except ValueError:
        return None


class ElfToonSiteHandler(BaseSiteHandler):
    name = "elftoon"
    base_url = _BASE_URL
    domains = ("elftoon.net", "www.elftoon.net", "elftoon.com", "www.elftoon.com")

    def configure_session(self, scraper, args) -> None:
        # setdefault: the multi-source swap reuses a scraper across handlers.
        scraper.headers.setdefault("Referer", _BASE_URL + "/")

    def fetch_comic_context(self, url: str, scraper, make_request) -> SiteComicContext:
        found = _SERIES_PATH.match(urlparse(url).path)
        if not found:  # an elftoon.com link: the redirect ends at the new address
            final = str(getattr(make_request(url, scraper), "url", "") or "")
            found = _SERIES_PATH.match(urlparse(final).path)
        if not found:
            raise RuntimeError(f"Not an ElfToon series link: {url}")
        slug = found.group(2)
        data = make_request(f"{_API}/series/{slug}", scraper).json()
        title = (data.get("title") or "").strip()
        if not title:
            raise RuntimeError(f"ElfToon has no series called {slug!r}")
        if found.group(1) == "novel" or data.get("type") == "NOVEL":
            raise NovelNotSupportedError(title)
        comic: Dict[str, Any] = {
            "hid": slug,
            "title": title,
            "desc": data.get("description"),
            "cover": data.get("cover_image"),
            "authors": [data["author"]] if data.get("author") else [],
            "artists": [data["artist"]] if data.get("artist") else [],
            "genres": list(data.get("genres") or []),
            "alt_names": [n for n in [data.get("original_title"), *(data.get("alternative_titles") or [])] if n],
            "status": (data.get("status") or "").capitalize() or None,
            "_team": (data.get("team") or {}).get("name") or "Elf Toon",
            "_chapters": data.get("chapters") or [],
            "_count": data.get("chapter_count"),
        }
        return SiteComicContext(comic=comic, title=title, identifier=slug)

    def get_chapters(self, context: SiteComicContext, scraper, language: str, make_request) -> List[Dict]:
        listed, count = context.comic["_chapters"], context.comic["_count"]
        if isinstance(count, int) and len(listed) < count:
            # A short list would read as "nothing new" for the chapters it lacks.
            raise RuntimeError(f"ElfToon listed {len(listed)} of {count} chapters")
        out: List[Dict] = []
        for c in listed:
            label = f"{c['number']:g}"
            title = (c.get("title") or "").strip()
            row = {
                "hid": f"{context.identifier}/{label}",
                "chap": label,
                "title": title if title and title != label else f"Chapter {label}",
                "url": f"{_BASE_URL}/series/comic/{context.identifier}/chapter/{label}",
                "uploaded": _epoch(c.get("published_at")),
                "group_name": context.comic["_team"],
            }
            if c.get("is_free") is False:
                row["_locked"], row["_locked_kind"] = True, "paid"
            out.append(row)
        return out

    def get_chapter_images(self, chapter: Dict, scraper, make_request) -> List[str]:
        html = make_request(chapter["url"], scraper).text
        data = "".join(json.loads(chunk) for chunk in _DATA_CHUNK.findall(html))
        pages = _array_after(data, "pages")
        if not pages:
            raise IncompleteChapterError(0, 0, host=_HOST, reason="no_page_list")
        if any(p.get("isRedacted") for p in pages):
            # Listed as free, locked by the time it was opened.
            raise locked_refusal({"_locked_kind": "paid"}, _HOST)
        if '"isProtected":true' in data:
            raise IncompleteChapterError(0, len(pages), host=_HOST, reason="protected_pages")
        if not all(p.get("imageUrl") for p in pages):
            raise IncompleteChapterError(0, len(pages), host=_HOST, reason="no_page_list")
        return [urljoin(_BASE_URL, p["imageUrl"]) for p in sorted(pages, key=lambda p: p["pageNumber"])]

    def search(self, query: str, scraper, make_request, *, language: str = "en", limit: int = 20) -> List[SearchHit]:
        clean = (query or "").strip()
        if not clean:
            return []
        found = make_request(f"{_API}/search?q={quote(clean)}&type=comic", scraper).json().get("results") or []
        hits = []
        for n, it in enumerate(found[:limit]):
            if it.get("type") == "NOVEL" or not it.get("slug") or not it.get("title"):
                continue
            hits.append(SearchHit(
                site=self.name,
                title=it["title"].strip(),
                url=f"{_BASE_URL}/series/comic/{it['slug']}",
                cover=it.get("cover_image"),
                alt_titles=[t for t in [it.get("original_title"), *(it.get("alternative_titles") or [])] if t],
                language="en",
                # Counts paid chapters too, so it is a claim, not what can be fetched.
                chapter_count_hint=it.get("chapter_count"),
                raw_score=max(0.05, 1.0 - n / len(found)),
            ))
        return hits


__all__ = ["ElfToonSiteHandler"]
