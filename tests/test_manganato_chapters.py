"""manganato's chapter list and mirror order (sites/manganato.py).

The current site template carries no chapter in its HTML: a container names a JSON
address that is read 50 rows at a time. Shapes below are the live site's (2026-12-23).
"""
import pytest

from sites import cf_pass
from sites.manganato import ManganatoSiteHandler

PAGE = "https://www.mangabats.com/manga/solo"
BOX = """<h1>Solo</h1><div id="chapter-list-container" data-comic-slug="solo"
 data-api-url="https://www.mangabats.com/api/manga/__SLUG__/chapters"
 data-chapter-url-template="https://www.mangabats.com/manga/__MANGA__/__CHAPTER__"></div>"""


class Reply:
    status_code = 200

    def __init__(self, text="", data=None):
        self.text, self._data = text, data

    def json(self):
        if self._data is None:
            raise ValueError("not JSON")
        return self._data


def rows(first, last):
    return [{"chapter_name": f"Chapter {n}", "chapter_slug": f"chapter-{n}", "chapter_num": n,
             "updated_at": "2025-09-20T14:03:09.000000Z"} for n in range(first, last - 1, -1)]


def site(chapters, *, total=None, lie=None):
    """make_request for a series of `chapters`; `lie(offset)` may replace a list answer."""
    asked = []

    def ask(url, scraper=None, **_):
        asked.append(url)
        if "/api/" not in url:
            return Reply(BOX)
        at = int(url.rsplit("offset=", 1)[1])
        if lie and lie(at):
            return lie(at)
        return Reply(data={"success": True, "data": {"chapters": chapters[at:at + 50], "pagination": {
            "total": total or len(chapters), "limit": 50, "offset": at, "has_more": at + 50 < len(chapters)}}})
    return ask, asked


def chapters_of(ask):
    h = ManganatoSiteHandler()
    return h.get_chapters(h.fetch_comic_context(PAGE, None, ask), None, "en", ask)


def test_every_page_of_the_list_is_read():
    ask, asked = site(rows(120, 0))
    got = chapters_of(ask)
    assert [c["chap"] for c in got] == [str(n) for n in range(120, -1, -1)]
    assert got[0]["url"] == "https://www.mangabats.com/manga/solo/chapter-120"
    assert [u.rsplit("offset=")[1] for u in asked[1:]] == ["0", "50", "100"]


def test_a_half_chapter_keeps_its_number():
    ask, _ = site([{"chapter_name": "Chapter 164.5", "chapter_slug": "chapter-164-5", "chapter_num": 164.5}])
    assert [(c["chap"], c["url"][-13:]) for c in chapters_of(ask)] == [("164.5", "chapter-164-5")]


def test_a_short_list_is_an_error_not_a_shorter_series():
    ask, _ = site(rows(60, 1), total=70)
    with pytest.raises(RuntimeError, match="60 of 70"):
        chapters_of(ask)


def test_an_empty_page_ends_the_reading():
    empty = Reply(data={"data": {"chapters": [], "pagination": {"total": 120, "has_more": True}}})
    ask, _ = site(rows(120, 1), lie=lambda at: empty if at else None)
    with pytest.raises(RuntimeError, match="50 of 120"):
        chapters_of(ask)


def test_an_answer_that_is_not_the_list_is_an_error():
    ask, _ = site(rows(120, 1), lie=lambda at: Reply("<html>") if at else None)
    with pytest.raises(RuntimeError, match="did not answer as expected"):
        chapters_of(ask)


def test_older_pages_still_carry_their_rows_in_the_html():
    html = '<h1>Solo</h1><div class="chapter-list"><div class="row"><a href="/manga/solo/chapter-2">Chapter 2</a></div></div>'
    assert [c["chap"] for c in chapters_of(lambda url, scraper=None, **_: Reply(html))] == ["2"]


def test_the_mirror_with_a_saved_pass_is_searched_first(monkeypatch):
    monkeypatch.setattr(cf_pass, "stored", lambda host: object() if "mangabats" in host else None)
    asked = []

    def ask(url, scraper=None, **_):
        asked.append(url)
        raise RuntimeError("refused")
    ManganatoSiteHandler().search("solo", None, ask)
    assert "mangabats" in asked[0]
    assert len(asked) == len(ManganatoSiteHandler._SEARCH_DOMAINS)  # the others still follow
