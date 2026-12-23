"""sites/elftoon.py on made-up answers in the shape elftoon.net sent on 2026-12-23."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from sites import get_handler_for_url
from sites.base import IncompleteChapterError, NovelNotSupportedError
from sites.elftoon import ElfToonSiteHandler

SERIES = "https://elftoon.net/series/comic/made-up"


def _chapter(n, free=True, title=None):
    return {"number": n, "title": title, "is_free": free, "published_at": "2026-12-22T00:00:00.000Z"}


def _detail(**extra):
    chapters = [_chapter(1), _chapter(1.5, title="Extra"), _chapter(2, free=False, title="2")]
    return {"slug": "made-up", "title": "Made Up", "original_title": None, "alternative_titles": ["Other"],
            "type": "MANHUA", "status": "ONGOING", "author": None, "artist": "Artist", "genres": ["Action"],
            "team": {"name": "Team"}, "chapter_count": len(chapters), "chapters": chapters, **extra}


def _asks(answers):
    """make_request over {url: answer}; an unknown URL fails the test."""
    def ask(url, scraper):
        body = answers[url]
        resp = MagicMock(url=url, text=body if isinstance(body, str) else "")
        resp.json.return_value = body
        if isinstance(body, tuple):
            resp.url = body[0]
        return resp
    return ask


def _page(pages, protected=False):
    data = '1:{"allPages":[1],"chapter":{"pages":%s},"protectionConfig":{"isProtected":%s}}' % (
        json.dumps(pages, separators=(",", ":")), json.dumps(protected))
    half = len(data) // 2          # the site cuts the data anywhere
    return "".join(f"<script>self.__next_f.push([1,{json.dumps(d)}])</script>" for d in (data[:half], data[half:]))


def _images(html):
    chapter = {"chap": "1", "url": f"{SERIES}/chapter/1"}
    return ElfToonSiteHandler().get_chapter_images(chapter, None, _asks({chapter["url"]: html}))


API = "https://elftoon.net/api/ai/series/made-up"


def _context(url=SERIES, **detail):
    return ElfToonSiteHandler().fetch_comic_context(url, None, _asks({API: _detail(**detail)}))


def test_both_addresses_have_this_handler():
    for url in (SERIES, "https://elftoon.com/manga/made-up/"):
        assert isinstance(get_handler_for_url(url), ElfToonSiteHandler)


def test_series_and_chapters():
    ctx = _context(f"{SERIES}/chapter/1")
    assert (ctx.title, ctx.identifier) == ("Made Up", "made-up")
    assert (ctx.comic["alt_names"], ctx.comic["artists"], ctx.comic["authors"]) == (["Other"], ["Artist"], [])
    rows = ElfToonSiteHandler().get_chapters(ctx, None, "en", None)
    assert [(r["chap"], r["title"], r.get("_locked_kind")) for r in rows] == [
        ("1", "Chapter 1", None), ("1.5", "Extra", None), ("2", "Chapter 2", "paid")]
    assert rows[1]["url"] == f"{SERIES}/chapter/1.5" and rows[0]["uploaded"] == 1797897600
    assert rows[0]["group_name"] == "Team"


def test_an_old_link_follows_the_redirect():
    old = "https://elftoon.com/manga/made-up/"
    ctx = ElfToonSiteHandler().fetch_comic_context(old, None, _asks({old: (SERIES,), API: _detail()}))
    assert ctx.identifier == "made-up"


def test_a_novel_is_named_as_one():
    with pytest.raises(NovelNotSupportedError):
        _context(type="NOVEL")


def test_a_short_list_is_an_error_not_fewer_chapters():
    with pytest.raises(RuntimeError, match="3 of 4"):
        ElfToonSiteHandler().get_chapters(_context(chapter_count=4), None, "en", None)


def test_pages_in_order_with_full_addresses():
    pages = [{"pageNumber": n, "isRedacted": False, "imageUrl": f"/uploads/p{n}.webp"} for n in (2, 1)]
    assert _images(_page(pages)) == [f"https://elftoon.net/uploads/p{n}.webp" for n in (1, 2)]


@pytest.mark.parametrize("html, reason", [
    (_page([{"pageNumber": 1, "isRedacted": True, "imageUrl": ""}]), "locked"),
    (_page([{"pageNumber": 1, "isRedacted": False, "imageUrl": "/a.webp"}], protected=True), "protected_pages"),
    (_page([{"pageNumber": 1, "isRedacted": False, "imageUrl": None}], protected=True), "protected_pages"),
    (_page([{"pageNumber": 1, "src": "/a.webp"}]), "no_page_list"),
    ("<html>changed</html>", "no_page_list")])
def test_pages_it_must_not_or_cannot_take(html, reason):
    with pytest.raises(IncompleteChapterError) as exc:
        _images(html)
    assert exc.value.reason == reason


def test_search():
    found = [{"slug": "made-up", "title": "Made Up", "type": "MANHUA", "alternative_titles": ["Other"],
              "original_title": "Orig", "cover_image": "c", "chapter_count": 75},
             {"slug": "prose", "title": "Made Up", "type": "NOVEL"}]
    ask = _asks({"https://elftoon.net/api/ai/search?q=made%20up&type=comic": {"results": found}})
    (hit,) = ElfToonSiteHandler().search("made up", None, ask)
    assert (hit.url, hit.alt_titles, hit.chapter_count_hint) == (SERIES, ["Orig", "Other"], 75)
    assert ElfToonSiteHandler().search(" ", None, ask) == []
