"""Placeholder rows by kind (sites/base.py LOCKED_KINDS): what each site emits, that no
request is ever made for one, and who sees them (search yes, Komikku's API no).

The downloader's side is in tests/test_placeholder_download_path.py and
tests/test_multisource_rescue.py; MangaDex's rows in tests/test_mangadex_handler.py;
ElfToon's in tests/test_elftoon_handler.py. All rows here are made up.
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import aio_search_cli as cli
from sites.base import (
    LOCKED_KINDS, BaseSiteHandler, IncompleteChapterError, SiteComicContext, listed_now, locked_kind,
    readable_chapters,
)
from sites.chapter_merger import group_chapters_for_download
from sites.linewebtoon import LineWebtoonSiteHandler
from sites.omegascans import OmegaScansSiteHandler
from sites.tapas import TapasSiteHandler


def _kinds(rows):
    return {r["chap"]: r.get("_locked_kind") if r.get("_locked") else None for r in rows}


def _json(payload):
    resp = MagicMock(status_code=200)
    resp.json.return_value = payload
    return resp


def _ctx(**comic):
    return SiteComicContext(comic=comic, title="T", identifier="t")


def test_omegascans_keeps_paid_chapters_as_placeholders():
    scraper = MagicMock()
    scraper.get.return_value = _json({"meta": {"last_page": 1}, "data": [
        {"id": 3, "chapter_name": "Chapter 3", "chapter_slug": "chapter-3", "price": 50},
        {"id": 2, "chapter_name": "Chapter 2", "chapter_slug": "chapter-2", "price": 0},
        {"id": 1, "chapter_name": "Chapter 1", "chapter_slug": "chapter-1", "price": None}]})
    rows = OmegaScansSiteHandler().get_chapters(_ctx(series_id=1, series_slug="s", build_id="b"), scraper, "en", None)
    assert _kinds(rows) == {"3": "paid", "2": None, "1": None}


def test_tapas_tells_paid_from_scheduled_and_still_drops_novels():
    eps = [{"id": 11, "scene": 1, "title": "One", "free": True},
           {"id": 12, "scene": 2, "title": "Two"},
           {"id": 13, "scene": 3, "title": "Three", "scheduled": True, "free": True},
           {"id": 14, "scene": 4, "title": "Four", "scheduled": True, "book": True}]
    page = _json({"data": {"episodes": eps, "pagination": {"has_next": False}}})
    rows = TapasSiteHandler().get_chapters(_ctx(_series_id=1), None, "en", lambda *a: page)
    assert _kinds(rows) == {"1": None, "2": "paid", "3": "scheduled"}
    assert [r["chap"] for r in listed_now(rows)] == ["1", "2"]


def test_linewebtoon_keeps_unpublished_episodes_as_scheduled():
    eps = [{"episodeNo": 1, "exposureDateMillis": 1700000000000, "viewerLink": "/en/x/viewer?episode_no=1"},
           {"episodeNo": 2, "exposureDateMillis": 0, "viewerLink": "/en/x/viewer?episode_no=2"},
           {"episodeNo": 3, "exposureDateMillis": 0},
           {"episodeNo": 4, "exposureDateMillis": 1700000000000}]
    rows = LineWebtoonSiteHandler().get_chapters(
        _ctx(_title_no=9, _is_canvas=True), None, "en", lambda *a: _json({"result": {"episodeList": eps}}))
    assert _kinds(rows) == {"1": None, "2": "scheduled", "3": "scheduled"}
    assert [r["chap"] for r in listed_now(rows)] == ["1"]


@pytest.mark.parametrize("kind", [*LOCKED_KINDS, None, "something new"])
def test_no_handler_is_asked_for_a_locked_chapter(kind):
    class Site(BaseSiteHandler):
        name = "site"

        def get_chapter_images(self, *a):
            raise AssertionError("asked")

    row = {"chap": "1", "url": "https://site.test/1", "_locked": True, "_locked_kind": kind}
    with pytest.raises(IncompleteChapterError) as exc:
        Site().get_item_images(row, None, None)
    want = LOCKED_KINDS[kind if kind in LOCKED_KINDS else "paid"]
    assert (exc.value.reason, exc.value.host) == (want.reason, "site.test")


def test_the_old_flag_means_publisher_hosted():
    assert locked_kind({"_undownloadable": True}) == "external"


def test_a_search_reports_only_numbers_without_a_readable_version():
    rows = [{"chap": "1"}, {"chap": "2", "_locked": True}, {"chap": "2"},
            {"chap": "4", "_locked": True, "_locked_kind": "scheduled"},
            {"chap": "3", "_locked": True, "_locked_kind": "removed"}, {"chap": None, "_locked": True}]
    assert cli._locked_numbers(rows) == [{"chapter_num": 3.0, "kind": "removed"},
                                         {"chapter_num": 4.0, "kind": "scheduled"}]
    assert cli._locked_numbers(readable_chapters(rows)) == []


def test_a_search_numbers_locked_parts_as_the_map_does():
    def shut(chap):
        return {"chap": chap, "_locked": True, "_locked_kind": "removed"}
    rows = [{"chap": "4"}, shut("5.1"), shut("5.2"), shut("6"), {"chap": "6.1"}, {"chap": "6.2"}]
    assert [x["chapter_num"] for x in cli._locked_numbers(rows, True)] == [5.0]
    assert [x["chapter_num"] for x in cli._locked_numbers(rows)] == [5.1, 5.2, 6.0]


@pytest.mark.parametrize("rows, want", [
    ("4 5* 5.1 5.2 6", {"4": "4", "5": "5.1 5.2", "6": "6"}),     # the parts are the only copy
    ("4 5 5.1 5.2 6", {"4": "4", "5": "5", "6": "6"}),
    ("5* 5.1 5.2*", {"5": "5*"}),                                 # no whole copy: stays locked
    ("5* 5.5", {"5": "5*", "5.5": "5.5"})])
def test_merging_splits_never_hides_a_readable_copy(rows, want):
    rows = [{"chap": r.strip("*"), "_locked": r.endswith("*")} for r in rows.split()]
    got = group_chapters_for_download(rows, collapse_splits=True)
    assert {g.label: " ".join(p["chap"] + "*" * p["_locked"] for p in g.parts) for g in got} == want


def test_komikku_is_listed_only_what_it_can_open():
    api = pytest.importorskip("api")
    handler = MagicMock()
    handler.get_chapters.return_value = [{"chap": "1"}, *(
        {"chap": str(n), "_locked": True, "_locked_kind": k} for n, k in enumerate(LOCKED_KINDS, 2))]
    assert api._list_items(handler, None, None, "en", "chapter") == [{"chap": "1"}]


def test_the_app_has_words_for_every_kind():
    js = (Path(__file__).parents[1] / "UI-source/src/lib/chapterCoverage.js").read_text(encoding="utf-8")
    block = re.search(r"const LOCKED_LABELS = \{(.*?)\};", js, re.S).group(1)
    assert set(re.findall(r"^  (\w+):", block, re.M)) == set(LOCKED_KINDS)
