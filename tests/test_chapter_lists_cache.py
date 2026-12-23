"""The chapter lists on disk (sites/fetch_memo.py persist=True) and the comparison of one search row
(aio_search_cli.py run_compare_mode)."""
from __future__ import annotations

import json
import threading
import time
import types
from pathlib import Path

import pytest
import requests

import aio_search_cli as cli
from sites.base import GroupInfo, SiteBusyError
from sites.fetch_memo import FetchMemo

ROOT = Path(__file__).resolve().parents[1]
ROWS = [{"chap": "1", "url": "u1", "_groups": [GroupInfo(name="Moth Scans", is_official=True)], "is_official": False},
        {"chap": "2.5", "url": "u2", "up_count": 3, "extra": {"n": [1, None, 2.5]}}]


class Handler:
    def __init__(self, name, rows=ROWS, error=None, wait=None):
        self.name = self.display_name = name
        self.rows, self.error, self.wait, self.lists, self.contexts = rows, error, wait, 0, 0

    def configure_session(self, *a, **kw):
        pass

    def fetch_comic_context(self, url, scraper, make_request):
        self.contexts += 1
        if self.wait:
            self.wait.wait(20)
        if self.error:
            raise self.error
        return types.SimpleNamespace(url=url)

    def get_chapters(self, ctx, scraper, language, make_request):
        self.lists += 1
        return [dict(r) for r in self.rows]


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr("works.store.cache_root", lambda: str(tmp_path))


def test_a_list_comes_back_as_it_was():
    h = Handler("a")
    first = FetchMemo(persist=True).get_chapters(h, "u", "en", None, None)
    again = FetchMemo(persist=True).get_chapters(h, "u", "en", None, None)
    assert first == again == ROWS and isinstance(again[0]["_groups"][0], GroupInfo) and h.lists == 1
    FetchMemo(persist=True).get_chapters(h, "u", "de", None, None)
    assert h.lists == 2, "another language is another list"


def test_only_who_asks_for_the_disk_gets_it():
    h = Handler("a")
    FetchMemo(persist=True).get_chapters(h, "u", "en", None, None)
    FetchMemo().get_chapters(h, "u", "en", None, None)
    assert h.lists == 2
    # A download's own list and an update check's: handler.get_chapters in aio-dl.py, no memo.
    assert "FetchMemo" not in (ROOT / "aio-dl.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("rows", [[], [{"chap": "1", "t": (1, 2)}], [{"chap": "1", 5: "x"}], [{"chap": "1", "o": object()}]])
def test_what_would_not_come_back_equal_is_not_kept(rows):
    h = Handler("a", rows)
    for _ in range(2):
        FetchMemo(persist=True).get_chapters(h, "u", "en", None, None)
    assert h.lists == 2


def compare(monkeypatch, tmp_path, capsys, *handlers, limit=5.0, language="en"):
    by = {h.name: h for h in handlers}
    monkeypatch.setattr(cli, "get_handler_by_name", by.get)
    monkeypatch.setattr(cli, "_COMPARE_LIMIT_S", limit)
    monkeypatch.setattr(cli, "_scraper_factory_for", lambda args: lambda h: None)
    path = tmp_path / "row.json"
    path.write_text(json.dumps({"kind": "comic", "title": "T", "language": language, "sources": [
        {"site": h.name, "url": f"https://{h.name}.test/s"} for h in handlers]}), encoding="utf-8")
    cli.run_compare_mode(types.SimpleNamespace(compare_chapters=str(path), language="en"), lambda *a, **k: None)
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])["compare"]


def test_comics_side_by_side_and_why_a_site_is_missing(monkeypatch, tmp_path, capsys):
    hang = threading.Event()
    began = time.monotonic()
    got = compare(monkeypatch, tmp_path, capsys, Handler("a"), Handler("b", ROWS[:1]), Handler("none", []), Handler("hangs", wait=hang),
                  Handler("busy", error=SiteBusyError("in use")), Handler("odd", error=KeyError("x")), Handler("late", error=requests.Timeout()), limit=2.0)
    took = time.monotonic() - began
    hang.set()
    assert took < 8
    assert {s["site"] for c in got["map"]["chapters"] for s in c["sources"]} == {"a", "b"} and got["map"]["total_chapters_aligned"] == 2
    assert {u["site"]: u["kind"] for u in got["unread"]} == {"none": "empty", "hangs": "slow", "busy": "busy", "odd": "changed", "late": "slow"}


def test_a_comparison_after_a_search_asks_no_site(monkeypatch, tmp_path, capsys):
    a, b = Handler("a"), Handler("b")
    first = compare(monkeypatch, tmp_path, capsys, a, b)
    asked = [(h.lists, h.contexts) for h in (a, b)]
    assert compare(monkeypatch, tmp_path, capsys, a, b) == first and [(h.lists, h.contexts) for h in (a, b)] == asked


def test_the_lists_are_in_the_language_of_the_search_and_a_download_keeps_its_own():
    lang = lambda **kw: cli._list_language(types.SimpleNamespace(**kw))  # noqa: E731
    assert lang(search="x", language="en", search_language="de") == "de"
    assert lang(search="x", auto_pick=True, language="en", search_language="de") == "en"
    assert lang(language="de", search_language="en") == "de"
    assert lang(search="x", language="fr", search_language=None) == "fr"
    assert lang(search="x", language="en", search_language="all") == "en"


def test_what_is_true_for_one_run_only_is_not_left_on_disk():
    short = Handler("a")
    short.chapter_floor_hint = 290.0
    FetchMemo(persist=True).get_chapters(short, "u", "en", None, None)
    whole = Handler("a")
    FetchMemo(persist=True).get_chapters(whole, "u", "en", None, None)
    assert whole.lists == 1
    assert cli._list_memo(types.SimpleNamespace(cookies="a=b"))._disk is None and cli._list_memo(types.SimpleNamespace())._disk is not None


def test_page_ratings_of_one_language_say_nothing_about_another(tmp_path, monkeypatch):
    from sites.search_orchestrator import ImageQualityCache
    paths = {x: ImageQualityCache(language=x)._snapshot_path for x in ("en", "all", "de", "pt-br")}
    assert paths["en"] == paths["all"] and len(set(paths.values())) == 3


def test_a_novel_list_without_numbers_is_named(monkeypatch):
    from novels import coverage as C
    rows = lambda *x: [[s, "", "", "open"] for s in x]  # noqa: E731
    lists = [C.Listed("a", "u", "A", rows=rows(*(f"Chapter {n}" for n in range(1, 9)))), C.Listed("b", "u", "B", rows=rows("Rain", "Snow")), C.Listed("c", "u", "C")]
    monkeypatch.setattr(C, "read", lambda *a: (lists, []))
    got = cli._compare_novels([{"site": "a"}], types.SimpleNamespace())
    assert len(got["scales"]) == 1 and [(u["site"], u["kind"]) for u in got["unread"]] == [("b", "unnumbered"), ("c", "empty")]
