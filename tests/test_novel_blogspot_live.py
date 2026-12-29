"""novels/sources/blogspot_live.py: what a search asks the known blogs for, how often, and what it
makes of the answers. All pages are made up; the switch's way from the settings to the source is at the end."""
import json
import threading
import types

import pytest

from aio_core import search as core_search
from novels.sources import Net, SourceError
from novels.sources import blogspot as B
from novels.sources import blogspot_index as I
from novels.sources import blogspot_live as L

BELL, MOOR = "https://bell.blogspot.com", "https://moor.blogspot.com"
FEED, LIST = BELL + I._FEED, MOOR + "/p/projects.html"


def feed(*rows):
    return json.dumps({"feed": {"entry": [
        {"title": {"$t": t}, "published": {"$t": "2024-01-01T00:00:00Z"}, "link": [{"rel": "alternate", "href": BELL + p}]} for p, t in rows]}})


def page(*links, outside=""):
    body = "".join(f'<p><a href="{h}">{t}</a></p>' for h, t in links)
    return f'<html><body>{outside}<div class="post-body">{body}</div></body></html>'


LAMP = page(("/2024/01/lamp-1.html", "Chapter 1"))
POLL = page(("/2024/01/vote.html", "Vote here"), ("/2024/01/news.html", "News"), ("/2024/02/more.html", "More"), ("/2024/01/lamp-2.html", "Next chapter"))


class Web:
    """`pages`: {address: text, or what is raised}. `asked`: every address that was asked for."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def __call__(self, url):
        self.asked.append(url)
        answer = self.pages.get(url, SourceError("no such page"))
        if isinstance(answer, Exception):
            raise answer
        return answer() if callable(answer) else answer


@pytest.fixture
def clock(monkeypatch, tmp_path):
    at = types.SimpleNamespace(now=1e9)
    monkeypatch.setattr(L, "_now", lambda: at.now)
    monkeypatch.setattr(L, "PATH", str(tmp_path / "cache" / "blogs.json"))
    monkeypatch.setattr(L, "BLOGS", (FEED, LIST))
    monkeypatch.setattr(L, "NOVELS", (I.Novel("The Known Lamp", "bell.blogspot.com/p/known-lamp.html"),))
    monkeypatch.setattr(L, "HIDDEN", frozenset({"bell.blogspot.com/p/hidden-lamp.html"}))
    return at


@pytest.fixture
def web():
    return Web({
        FEED: feed(("/p/new-lamp.html", "The New Lamp"), ("/p/known-lamp.html", "The Known Lamp"), ("/p/hidden-lamp.html", "A Hidden Lamp"),
                   ("/p/lamp-poll.html", "Lamp Poll"), ("/p/lamp-3.html", "Lamp Chapter 3"), ("/p/rain.html", "Rain")),
        LIST: page(("/2023/05/old-lamp.html", "An Old Lamp [Web Novel]"), (BELL + "/p/new-lamp.html", "New Lamp, again")),
        f"{BELL}/p/new-lamp.html": LAMP, f"{BELL}/p/lamp-poll.html": POLL, f"{MOOR}/2023/05/old-lamp.html": LAMP})


def lamp(title):
    return "lamp" in title.lower()


NEW, OLD = ("bell.blogspot.com/p/new-lamp.html", "The New Lamp"), ("moor.blogspot.com/2023/05/old-lamp.html", "An Old Lamp [Web Novel]")


def test_new_novels_are_found_and_the_rest_of_the_lists_is_not(clock, web):
    assert L.found(web, B._post, lamp, 5) == [NEW, OLD]
    assert sorted(web.asked) == sorted([FEED, LIST, f"{BELL}/p/new-lamp.html", f"{BELL}/p/lamp-poll.html", f"{MOOR}/2023/05/old-lamp.html"])


@pytest.mark.parametrize("href, words", [("lamp-1.html", "7"), ("lamp-1.html", "Prologue"), ("lamp-1.html", "Volume 2"), ("lamp-ch-12.html", "here")])
def test_one_chapter_makes_a_novel(clock, web, href, words):
    web.pages[f"{BELL}/p/lamp-poll.html"] = page((f"/2024/01/{href}", words))
    assert ("bell.blogspot.com/p/lamp-poll.html", "Lamp Poll") in L.found(web, B._post, lamp, 5)


def test_a_blog_is_asked_once_a_day(clock, web):
    first = L.found(web, B._post, lamp, 5)
    web.asked.clear()
    clock.now += L.DAY - 1
    assert L.found(web, B._post, lamp, 5) == first and web.asked == []
    assert L.found(web, B._post, lambda t: "Rain" in t, 5) and web.asked == [f"{BELL}/p/rain.html"]
    web.asked.clear()
    clock.now += 2
    L.found(web, B._post, lamp, 5)
    assert FEED in web.asked and LIST in web.asked


def test_a_clock_that_was_set_back_does_not_keep_a_list_for_ever(clock, web):
    L.found(web, B._post, lamp, 5)
    web.asked.clear()
    clock.now -= 10 * L.DAY
    L.found(web, B._post, lamp, 5)
    assert FEED in web.asked


@pytest.mark.parametrize("answer", [SourceError("down"), "not json", "{}", '{"feed": {"entry": [{}]}}'])
def test_a_blog_without_an_answer_keeps_its_old_list_and_an_hour_of_peace(clock, web, answer):
    L.found(web, B._post, lamp, 5)
    clock.now += L.DAY + 1
    web.pages[FEED] = answer
    assert L.found(web, B._post, lamp, 5) == [NEW, OLD]
    web.asked.clear()
    clock.now += L.HOUR - 1
    L.found(web, B._post, lamp, 5)
    assert FEED not in web.asked
    clock.now += 2
    L.found(web, B._post, lamp, 5)
    assert FEED in web.asked


def test_blogs_that_hang_cost_no_more_than_the_time_given(clock, web):
    hang, real, before = threading.Event(), web.pages[FEED], set(threading.enumerate())
    web.pages[FEED] = lambda: hang.wait(20) and real
    web.pages[f"{MOOR}/2023/05/old-lamp.html"] = lambda: hang.wait(20) and LAMP
    start = L._tick()
    assert L.found(web, B._post, lamp, 0.6) == [OLD, (NEW[0], "New Lamp, again")]  # OLD could not be opened in time, and is shown
    assert L._tick() - start < 3
    hang.set()
    for t in set(threading.enumerate()) - before:  # they still write their lists: not into the next test's
        t.join(5)


def test_a_write_that_fails_leaves_nothing_behind(clock, monkeypatch, tmp_path):
    def refuse(*_a):
        raise PermissionError("another program reads it")
    monkeypatch.setattr("os.replace", refuse)
    L._store("blogs", FEED, {"until": clock.now + 5, "pages": []}, L._load())
    assert list((tmp_path / "cache").iterdir()) == []


def test_a_broken_cache_is_no_cache(clock, web):
    L._store("blogs", FEED, {"until": clock.now + 5, "pages": []}, L._load())
    for text in ("", "[]", '{"version": 0}', '{"version": 1, "blogs": {"x": 1}, "lists": {}}'):
        with open(L.PATH, "w", encoding="utf-8") as f:
            f.write(text)
        assert L.found(web, B._post, lamp, 5) == [NEW, OLD]


def test_the_menu_of_a_front_page_stands_outside_its_post(clock, web, monkeypatch):
    home = "https://www.sousetsuka.com/"
    monkeypatch.setattr(L, "BLOGS", (home,))
    web.pages[home] = page(("/2024/02/lamp-news.html", "Lamp news"), outside='<ul><li><a href="/p/lamp.html">Lamp</a></li></ul>')
    web.pages["https://www.sousetsuka.com/p/lamp.html"] = LAMP
    assert L.found(web, B._post, lamp, 5) == [("www.sousetsuka.com/p/lamp.html", "Lamp")]


def test_the_lists_and_the_hidden_pages():
    for address in I.BLOGS:
        assert B.canonical(address).split("?")[0] == address.split("?")[0] and B.site_of(address).name == "blogspot"
    assert all(B._post(f"https://{p}") == p for p in I.HIDDEN)
    assert not I.HIDDEN & {n.page for n in I.NOVELS}


# -- the switch -------------------------------------------------------------------------------

def test_the_source_asks_only_when_the_search_lets_it(clock, web):
    src, net = B.Blogspot(), Net(lambda u: types.SimpleNamespace(status_code=200, headers={}, text=web(u)))
    assert src.search("lamp", net) == [] and web.asked == []
    src.live = 5
    assert [(h.title, h.form) for h in src.search("lamp", net)] == [("The New Lamp", "unknown"), ("An Old Lamp", "web_novel")]
    assert src.search("", net) == []


def test_the_end_of_a_search_s_step_is_no_failure_of_a_blog(clock, web):
    """Its threads may outlast the step; what a blog says then is good for the next search."""
    seen = []

    def request(url, left=None):
        seen.append(left)
        return types.SimpleNamespace(status_code=200, headers={}, text=web(url))
    src, net = B.Blogspot(), Net(request, timed=True)
    src.live, net.left = 5, lambda: -1.0
    src.search("lamp", net)
    assert len(seen) > 2 and set(seen) == {None}
    assert {b["until"] for b in L._load()["blogs"].values()} == {clock.now + L.DAY}
    net.page(FEED)
    assert seen[-1]() == -1.0, "everything else heeds it"


@pytest.mark.parametrize("argv, timeout, live", [((), 20, 8), ((), 5, 3), (("--no-blog-search",), 20, 0)])
def test_the_flag_reaches_the_source(monkeypatch, argv, timeout, live):
    import aio_search_cli

    src = B.Blogspot()
    monkeypatch.setattr(aio_search_cli, "novel_sources", lambda: [(types.SimpleNamespace(name="blogspot"), src)])
    monkeypatch.setattr("novels.search.Search.round", lambda self, passed=None: [])
    args = types.SimpleNamespace(disable_sites=None, **({"blog_search": False} if argv else {}))
    aio_search_cli._NovelSearch("x", args, lambda h: None, None, timeout, None, None).run()
    assert src.live == live


def test_the_setting_is_on_until_it_is_switched_off():
    def argv(stored, kind):
        return core_search.build_search_args("q", core_search.tab_options(stored, {"searchKind": kind}))
    assert "--no-blog-search" in argv({"blogSearch": False}, "novels") and "--no-blog-search" in argv({"blogSearch": False}, "both")
    for stored, kind in (({}, "novels"), ({"blogSearch": True}, "both"), ({"blogSearch": None}, "novels"), ({"blogSearch": False}, "comics")):
        assert "--no-blog-search" not in argv(stored, kind)
