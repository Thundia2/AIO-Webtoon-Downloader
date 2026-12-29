"""A pasted link through a whole search (aio_search_cli.py run_search_mode): which searches it starts for
each kind and switch, that its entry is there whatever its own site does, and a link behind a check.
How a link is read: tests/test_series_link.py."""

import json
import threading
import time

import pytest

import aio_search_cli as cli
import sites
from novels import pauses
from novels.search import Hit
from novels.sources import Edition, Series, Source
from sites import cf_state, check_feed, series_link
from sites import search_orchestrator as so
from sites.base import NovelNotSupportedError, SearchHit, SiteComicContext
from tests.test_check_feed import PASSED, QUERY, REFUSED, Site, found_sites_json, records, search, sent, until, world  # noqa: F401 - fixtures

LINK = "https://shop.test/series/solo"


class Shop(Site):
    """A site whose page of the series can be read too. walled: that page is behind a check. page: its
    title, or what reading it raises. counts: chapters on its list."""

    def __init__(self, name="shop", page=QUERY, walled=False, counts=0, comic=None, **kw):
        super().__init__(name, **kw)
        self.page, self.walled, self.counts, self.comic, self.reads = page, walled, counts, comic or {}, 0

    def fetch_comic_context(self, url, scraper, make_request):
        self.reads += 1
        if self.walled and self.domains[0] not in PASSED:
            cf_state.note_check(url)
            raise RuntimeError("no page")
        if isinstance(self.page, Exception):
            raise self.page
        return SiteComicContext(comic={"title": self.page, "cover": "https://c/x.jpg", **self.comic}, title=self.page, identifier="x")

    def get_chapters(self, *a, **k):
        return [{"chap": str(n), "url": f"https://{self.domains[0]}/{n}"} for n in range(self.counts)]


class Books(Source):
    """A novel site. page: the title of its series page. finds: titles its own search gives."""
    keeps = frozenset()

    def __init__(self, site, *finds, page=None, wait=0.0, raises=None, form="web_novel"):
        self.site, self.finds, self.page, self.wait, self.raises, self.form, self.asked = site, finds, page, wait, raises, form, []

    def search(self, query, net):
        self.asked.append(query)
        time.sleep(self.wait)
        if self.raises:
            raise self.raises
        return [Hit(site=self.site, url=f"https://{self.site}.test/n/{t}", title=t) for t in self.finds]

    def series(self, url, net):
        return Series("i", self.page, url, form=self.form, editions=[Edition("a", "A", 9)])


@pytest.fixture
def go(world, search, monkeypatch):  # noqa: F811
    """go(link, *comic sites, novels=[...], pages=[...], **flags): the payload. pages: sites that are not
    searched, as one without a search. A novel site's handler has its name."""
    monkeypatch.setattr("novels.search._probe", lambda *a: None)

    def run(link, *comics, novels=(), pages=(), raw=False, **flags):
        handlers = []
        for s in novels:
            h = Shop(s.site, page=NovelNotSupportedError("a novel"))
            h.novel_source = lambda s=s: s
            handlers.append((h, s))
        known = [*comics, *pages, *(h for h, _s in handlers)]
        monkeypatch.setattr(series_link, "handler_of", lambda url: next((h for h in known if series_link._host(url) in h.domains), None))
        monkeypatch.setattr(sites, "get_handler_by_name", lambda name: next((h for h in known if h.name == name), None))
        monkeypatch.setattr(cli, "novel_sources", lambda: handlers)
        world.use(*comics)
        out = search(**{"search": link, **flags})
        return out if raw else json.loads(out)
    return run


def titles(data, key="novels"):
    return [(h["site"], h["title"]) for h in data[key]]


def the(data, site="shop"):
    (s,) = [s for c in data["candidates"] for s in c["sources"] if s["site"] == site]
    return s


# -- a comic's link ----------------------------------------------------------------------------

def test_a_comics_link_is_searched_as_its_series(go):
    shop, other = Shop(titles=()), Shop("other")
    data = go(LINK, shop, other)
    assert data["query"] == QUERY and data["link"] == {"url": LINK, "site": "shop", "label": "Shop", "kind": "comic", "title": QUERY}
    (row,) = data["candidates"]
    assert {s["site"]: s.get("pasted") for s in row["sources"]} == {"shop": True, "other": None}
    assert (shop.reads, shop.searches, other.searches) == (1, 1, 1) and the(data)["url"] == LINK


def test_a_link_to_a_site_that_cannot_be_searched(go):
    """No search of its own, so it is not among the sites that are asked."""
    data = go(LINK, Shop("other"), pages=[Shop()])
    assert found_sites_json(data["candidates"]) == {"shop", "other"} and "shop" not in data["tested_sites"]


def test_a_disabled_sites_link_is_there_and_the_site_is_not_searched(go):
    shop = Shop()
    data = go(LINK, shop, Shop("other"), disable_sites="shop")
    assert shop.searches == 0 and the(data)["pasted"] is True and found_sites_json(data["candidates"]) == {"shop", "other"}


def test_a_link_is_there_though_nothing_was_found_and_its_site_broke(go, monkeypatch):
    shop = Shop()
    monkeypatch.setattr(shop, "search", lambda *a, **k: 1 / 0)
    data = go(LINK, shop, Shop("other", titles=()))
    assert found_sites_json(data["candidates"]) == {"shop"}
    assert not any(e["site"] == "shop" for e in data.get("site_health", [])), "nobody chose it for a search"
    assert "shop" not in data["tested_sites"]


def test_the_sites_own_hit_for_the_page_becomes_one_with_it_and_gives_its_address(go):
    shop = Shop(titles=())
    shop.search = lambda *a, **k: [SearchHit(site="shop", title=QUERY, url=f"{LINK}/", actual_chapter_count=31, authors=["Bo"])]
    data = go(LINK, shop, Shop("other"))
    assert (the(data)["url"], the(data)["actual_chapter_count"], the(data)["pasted"]) == (f"{LINK}/", 31, True)


@pytest.mark.parametrize("counts, flagged", [(118, False), (3, True)])
def test_a_pasted_sites_own_list_is_counted_and_held_against_the_others(go, monkeypatch, counts, flagged):
    """Its page says no count; the rating reads the list, which shows a series of the same name but another."""
    shop, link = Shop(titles=(), counts=counts), f"{LINK}-{counts}"  # one each: lists are kept on disk

    def rate(scope, *, fetch_memo, language, **_k):
        fetch_memo.get_chapters(shop, link, language, None, None)
    monkeypatch.setattr(so, "_run_match_phase", rate)
    monkeypatch.setattr(cli, "ImageQualityCache", lambda **k: type("C", (), {"reload": lambda s: None, "flush": lambda s: None, "get": lambda s, *a: None})())
    data = go(link, Shop("zoo", chapter_count_hint=120), shop)  # equals stand by name: only the flag puts the shop last
    assert the(data)["actual_chapter_count"] == counts
    assert [s["site"] for s in data["candidates"][0]["sources"]][-1] == ("shop" if flagged else "zoo")


def test_a_link_comes_first_whatever_others_have(go):
    data = go(LINK, Shop(titles=(), page="Solo Leveling: Ragnarok"), Shop("other"), Shop("third"))
    assert data["query"] == "Solo Leveling: Ragnarok" and data["candidates"][0]["sources"][0]["site"] == "shop"


def test_not_this_series_holds_for_a_pasted_link(go, tmp_path):
    """Its entry was taken out under the address that the site's search gave."""
    path = tmp_path / "not.json"
    path.write_text(json.dumps([{"kind": "comic", "query": QUERY, "site": "shop", "url": LINK}]), encoding="utf-8")
    data = go(LINK, Shop(titles=()), Shop("other"), not_this_series=str(path))
    assert [s["site"] for c in data["candidates"] if not c.get("removed") for s in c["sources"]] == ["other"]


def test_a_site_below_the_floor_is_rated_for_its_link(monkeypatch):
    monkeypatch.setattr(sites, "get_handler_by_name", lambda name: Shop(name))
    entry = lambda **kw: so.SourceEntry(site="shop", url=LINK, title=QUERY, cover=None, title_match=1.0, seed_quality=0.1, composite_score=1.0, **kw)  # noqa: E731
    assert so._probe_eligible(entry(pasted=True), None, 0.5) and not so._probe_eligible(entry(), None, 0.5)


def test_auto_pick_downloads_a_series_found_by_link(go, monkeypatch):
    shop, handlers = Shop(), {"shop": None}
    handlers["shop"] = shop
    monkeypatch.setattr(series_link, "handler_of", lambda url: shop)
    monkeypatch.setattr(sites, "get_handler_by_name", handlers.get)
    monkeypatch.setattr(sites, "iter_search_capable_handlers", lambda: iter([shop]))
    args = type("Args", (), {"search": LINK, "auto_pick": True, "search_json": False})
    assert cli.run_search_mode(args, None) == LINK


# -- a novel's link, and the switch --------------------------------------------------------------

NOVEL = "https://lib.test/n/king"


@pytest.mark.parametrize("kind, link, comics, novels", [
    ("comics", LINK, {"shop", "other"}, None), ("novels", LINK, {"shop"}, ["store"]), ("both", LINK, {"shop", "other"}, ["store"]),
    ("comics", NOVEL, {"other"}, ["lib"]), ("novels", NOVEL, set(), ["lib", "store"]), ("both", NOVEL, {"other"}, ["lib", "store"])])
def test_the_switch_says_what_is_searched_and_the_link_is_always_shown(go, kind, link, comics, novels):
    lib, store, other = Books("lib", page=QUERY), Books("store", QUERY), Shop("other")
    data = go(link, Shop(titles=()), other, novels=[lib, store], search_kind=kind)
    assert found_sites_json(data["candidates"]) == comics and data["query"] == QUERY
    assert (sorted(h["site"] for h in data["novels"]) if "novels" in data else None) == novels
    assert other.searches == (kind != "novels") and store.asked == ([] if kind == "comics" else [QUERY])
    pasted = [h for h in data.get("novels", []) if h.get("pasted")] + [s for c in data["candidates"] for s in c["sources"] if s.get("pasted")]
    assert len(pasted) == 1 and data["link"]["kind"] == ("comic" if link == LINK else "novel")


def test_a_novels_link_is_searched_by_its_title_and_shows_its_version_first(go):
    store = Books("store", f"{QUERY} (WN)", f"{QUERY} (LN)")
    data = go(NOVEL, novels=[Books("lib", page=f"{QUERY} (LN)"), store], search_kind="novels")
    assert store.asked == [QUERY] and data["query"] == QUERY
    assert titles(data)[:2] in ([("lib", f"{QUERY} (LN)"), ("store", f"{QUERY} (LN)")],) and data["novels"][0]["pasted"] is True


@pytest.mark.parametrize("raises, kind", [(ValueError("odd"), "changed"), (None, None)])
def test_a_novels_link_is_there_whatever_its_sites_search_does(go, raises, kind):
    data = go(NOVEL, novels=[Books("lib", page=QUERY, raises=raises), Books("store", QUERY)], search_kind="novels")
    assert titles(data) == [("lib", QUERY), ("store", QUERY)]
    assert [(e["site"], e["kind"], e.get("pasted")) for e in data["novel_errors"]] == ([("lib", kind, True)] if kind else [])


def test_a_disabled_novel_sites_link(go):
    lib = Books("lib", QUERY, page=QUERY)
    data = go(NOVEL, novels=[lib, Books("store", QUERY)], search_kind="novels", disable_sites="lib,store")
    assert titles(data) == [("lib", QUERY)] and lib.asked == [] and data["novel_errors"] == []


def test_the_sites_own_hit_for_a_novels_page_is_not_shown_twice(go):
    lib = Books("lib", "king", page="king")
    data = go(NOVEL, novels=[lib], search_kind="novels")
    assert titles(data) == [("lib", "king")] and lib.asked == ["king"]


def test_auto_pick_goes_on_to_the_novels_download(go, monkeypatch):
    lib = Shop("lib", page=NovelNotSupportedError("a novel"))
    lib.novel_source = lambda: Books("lib", page=QUERY)
    monkeypatch.setattr(series_link, "handler_of", lambda url: lib)
    monkeypatch.setattr(cli, "search_all", lambda *a, **k: pytest.fail("comics were searched"))
    monkeypatch.setattr(cli, "_build_scraper", lambda args: None)
    args = type("Args", (), {"search": NOVEL, "auto_pick": True, "search_json": False})
    assert cli.run_search_mode(args, None) == NOVEL


# -- a link that cannot be read ---------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["comics", "novels", "both"])
@pytest.mark.parametrize("stream", [False, True])
def test_a_link_that_leads_nowhere_ends_the_search_with_the_reason(go, kind, stream):
    other, store = Shop("other"), Books("store", QUERY)
    out = go(LINK, Shop(page="Unknown"), other, novels=[store], search_kind=kind, search_stream=stream, raw=True)
    data = records(out)[-1]["results"] if stream else json.loads(out)
    assert (data["link"]["error"]["kind"], data["link"]["label"], data["query"], data["candidates"]) == ("no_series", "Shop", LINK, [])
    assert "pending" not in data and other.searches == 0 and store.asked == []


def test_auto_pick_cannot_go_on_without_the_series(go, monkeypatch):
    monkeypatch.setattr(series_link, "handler_of", lambda url: None)
    monkeypatch.setattr(cli, "_build_scraper", lambda args: None)
    args = type("Args", (), {"search": "https://nowhere.example/x", "auto_pick": True, "search_json": False})
    with pytest.raises(SystemExit, match="nowhere.example"):
        cli.run_search_mode(args, None)


# -- in the app: at once, and behind a check --------------------------------------------------------------

def test_the_title_is_shown_before_the_sites_have_answered(go):
    got = records(go(LINK, Shop(delay=0.3), novels=[Books("store", QUERY)], search_kind="both", search_stream=True, raw=True))
    first = got[0]
    assert first["more"] == "work" and first["results"]["pending"] == ["comics", "novels"] and first["results"]["link"]["title"] == QUERY
    assert "novels" not in first["results"] and "pending" not in got[-1].get("results", {}) and "more" not in got[-1]


def once(shown, do):
    """`do` as soon as the first record is on screen."""
    threading.Thread(target=lambda: (until(lambda: shown), do()), daemon=True).start()


def test_a_link_behind_a_check_is_read_once_it_is_passed(world, go, sent):  # noqa: F811
    world.gate.clear()
    once(sent, world.gate.set)
    shop = Shop(walled=True)
    got = records(go(LINK, shop, Shop("other"), search_stream=True, raw=True))
    first = got[0]["results"]
    assert (first["link"]["error"]["kind"], first["candidates"]) == ("check", []) and [w["site"] for w in got[0]["waiting"]] == ["shop"]
    last = [r["results"] for r in got if "results" in r][-1]
    assert found_sites_json(last["candidates"]) == {"shop", "other"} and "error" not in last["link"] and shop.reads == 2


def test_a_link_whose_check_nobody_passes_ends_with_the_check(world, go, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cli, "_PERSON_LIMIT_S", 2.0)
    monkeypatch.setattr(check_feed, "LOOK_EVERY_S", 0.02)
    monkeypatch.setattr(cli._cf_pass, "person_may_pass", lambda page: True)
    world.person.add("shop.test")
    other = Shop("other")
    got = records(go(LINK, Shop(walled=True), other, search_stream=True, raw=True))
    assert any(w["state"] == "person" for r in got for w in r["waiting"])
    last = [r["results"] for r in got if "results" in r][-1]
    assert (last["link"]["error"]["kind"], last["link"]["error"]["page"]) == ("check", LINK) and last["link"]["error"]["at"]
    assert got[-1]["waiting"] == [] and "more" not in got[-1] and other.searches == 0


def test_a_pass_that_the_links_site_refuses_is_reported(world, go, monkeypatch):  # noqa: F811
    shop = Shop(walled=True)
    monkeypatch.setattr(shop, "domains", ("shop.test",))
    real = shop.fetch_comic_context

    def always(url, scraper, request):
        PASSED.discard("shop.test")
        return real(url, scraper, request)
    shop.fetch_comic_context = always
    data = go(LINK, shop, Shop("other"))
    assert data["link"]["error"]["kind"] == "check" and REFUSED and set(REFUSED) == {"shop.test"}


def test_without_a_browser_a_link_behind_a_check_says_so(go, monkeypatch):
    monkeypatch.setattr(cli.check_feed, "for_search", lambda *a, **k: None)
    assert go(LINK, Shop(walled=True), search_kind="comics")["link"]["error"]["kind"] == "check"


# -- novel sites that do not answer --------------------------------------------------------------------------

def ask(go, *novels, **flags):
    return go(QUERY, Shop("other"), novels=novels, **{"search_kind": "both", "search_timeout": 1.0, **flags})


def test_a_novel_site_that_never_answers_is_left_out_after_two_searches(go):
    dead, live = Books("dead", wait=3.0), Books("live", QUERY)
    first = ask(go, dead, live)
    second = ask(go, dead, live)
    assert [(e["kind"], e.get("paused")) for d in (first, second) for e in d["novel_errors"]] == [("slow", None), ("slow", True)]
    third = ask(go, dead, live)
    assert [(e["site"], e["kind"]) for e in third["novel_errors"]] == [("dead", "paused")] and len(dead.asked) == 2
    assert third["novel_eligible_count"] == 1 and "novel:dead" not in third["tested_sites"]
    assert found_sites_json(third["candidates"]) == {"other"}, "comics are not left out for it"
    pauses.clear("dead")
    dead.wait = 0
    assert ask(go, dead, live)["novel_errors"] == []


def test_a_search_without_any_answer_counts_against_nobody(go):
    dead = Books("dead", wait=3.0)
    for _ in range(3):
        assert [e["kind"] for e in ask(go, dead)["novel_errors"]] == ["slow"]


def test_a_paused_site_is_asked_for_its_own_link(go):
    pauses.failed("lib"), pauses.failed("lib")
    lib = Books("lib", page=QUERY)
    data = go(NOVEL, novels=[lib, Books("store", QUERY)], search_kind="novels")
    assert lib.asked == [QUERY] and data["novel_errors"] == [] and titles(data)[0] == ("lib", QUERY)


def test_a_click_brings_a_paused_site_into_the_running_search(go, sent, monkeypatch):  # noqa: F811
    monkeypatch.setattr(check_feed, "LOOK_EVERY_S", 0.02)
    pauses.failed("dead"), pauses.failed("dead")
    dead = Books("dead", QUERY)
    once(sent, lambda: pauses.clear("dead"))
    got = records(go(QUERY, novels=[dead, Books("live", QUERY)], search_kind="novels", search_stream=True, raw=True))
    assert [(w["site"], w["state"]) for w in got[0]["waiting"]] == [("dead", "paused")]
    assert got[0]["results"]["novel_errors"][0]["kind"] == "paused"
    last = [r["results"] for r in got if "results" in r][-1]
    assert sorted(h["site"] for h in last["novels"]) == ["dead", "live"] and last["novel_errors"] == [] and got[-1]["waiting"] == []


def test_the_pauses_figures_are_the_comics():
    import inspect
    known = inspect.signature(so.ProbeFailureCache.__init__).parameters
    assert (known["threshold"].default, known["ttl_s"].default) == (pauses.AFTER, pauses.PAUSE_S)


# -- how many sites at once --------------------------------------------------------------------------------------

class Count:
    def __init__(self):
        self.now = self.most = 0
        self.lock = threading.Lock()

    def around(self, fn, seconds=0.05):
        def run(*a, **k):
            with self.lock:
                self.now += 1
                self.most = max(self.most, self.now)
            try:
                time.sleep(seconds)
                return fn(*a, **k)
            finally:
                with self.lock:
                    self.now -= 1
        return run


@pytest.mark.parametrize("most", [1, 3])
def test_never_more_comic_sites_at_once_than_allowed(go, most):
    count, shops = Count(), [Shop(f"s{n}") for n in range(8)]
    for s in shops:
        s.search = count.around(s.search)
    data = go(QUERY, *shops, search_max_sites=most)
    assert count.most == most and len(found_sites_json(data["candidates"])) == 8 and "site_health" not in data


@pytest.mark.parametrize("most", [1, 3])
def test_never_more_novel_sites_at_once_than_allowed(go, most):
    """A site's time starts with its turn: those that queued are not slow. One at a time they need more
    than a site's time together, and each far less: one that overran it would give its place away."""
    count, books = Count(), [Books(f"n{n}", QUERY) for n in range(8)]
    for s in books:
        s.search = count.around(s.search, 0.3)
    data = go(QUERY, novels=books, search_kind="novels", search_max_sites=most, search_timeout=2)
    assert count.most == most and len(data["novels"]) == 8 and data["novel_errors"] == []
