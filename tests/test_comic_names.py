"""Comic search with a title look-up: sites/search_join.py (which hits share a row), what
search_orchestrator.search_all does with it, and the ways from the setting to a search and to a
download's other sources. Every series here is made up. The rules on recorded answers:
tools/_test_join_replay_comics.py (local)."""
from __future__ import annotations

import importlib
import json
import shutil
import threading
import time
import types

import pytest

import aio_search_cli as cli
import sites
from sites import search_join as J
from sites import search_orchestrator as O
from sites.base import SearchHit
from tests.test_novel_ui_twin import MODULE, js
from works.model import COMIC, Resolution, Work

LAMP = Work("db", "1", COMIC, ("The Lamp Eater", "램프", "Raempeu"), ("Eater of Lamps", "Lichtfresser"), ("Aoi Tanaka",), 2010, rank=10)
SEQUEL = Work("db", "2", COMIC, ("The Lamp Eater: Ashes",), rank=90)
AGAIN = Work("db", "3", COMIC, ("The Lamp Eater",), (), ("Bo Berg",), 2020, rank=20)


def hit(site, title, *alts, **kw):
    return SearchHit(site=site, title=title, url=f"https://{site}.test/{title}", alt_titles=list(alts), **kw)


def found(*works, query="The Lamp Eater", same=None):
    return Resolution(query, COMIC, works, tuple(same or works))


class Names:
    def __init__(self, *works, wait=0.0, **kw):
        self.res, self.wait = found(*works, **kw), wait

    def result(self):
        time.sleep(self.wait)
        return self.res


class Site:
    """`by`: query -> its hits, or what it raises."""
    display_name = OFFICIAL_PUBLISHER = OWN_BROWSER = None
    SEARCH_COST_HINT = "normal"

    def __init__(self, name, by=None, delay=0.0, own_browser=False):
        self.name, self.domains, self.by, self.delay, self.OWN_BROWSER = name, (f"{name}.test",), by or {}, delay, own_browser
        self.asked = []

    def search(self, query, scraper, make_request, language="en", limit=20):
        self.asked.append((query, time.monotonic()))
        time.sleep(self.delay)
        got = self.by.get(query, [])
        if isinstance(got, Exception):
            raise got
        return got

    @property
    def queries(self):
        return [q for q, _t in self.asked]


@pytest.fixture
def run(monkeypatch):
    """run(query, *sites, **search_all's): the candidates. "curated*" are the listed sites."""
    monkeypatch.setattr(O, "_load_quality_seed", lambda: {f"curated{n}": 0.8 for n in range(9)})

    def go(query, *handlers, **kw):
        monkeypatch.setattr(sites, "iter_search_capable_handlers", lambda: list(handlers))
        return O.search_all(query, lambda h: None, None, **kw)
    return go


def shape(candidates):
    return [(c.work, sorted(s.site for s in c.sources)) for c in candidates]


@pytest.fixture(autouse=True)
def own_answers(monkeypatch, tmp_path):
    """The database's answers are stored by id and query; those of here are made up differently in other files."""
    from works import store
    monkeypatch.setattr(store, "cache_root", lambda: str(tmp_path / "names"))


# -- rows -----------------------------------------------------------------------------------

@pytest.mark.parametrize("title, key", [
    ("The Lamp-Eater (Official)", "thelampeater"), ("The Lamp Eater (Light Novels)", "thelampeater#novel"), ("Lamp (Guide Book)", "lamp#guide"),
    ("Lamp (Art Book) (Anthology)", "lamp#anthology+art"), ("Lamp Novel", "lampnovel"), ("(Novel)", ""), ("", ""), (None, "")])
def test_a_title_s_key(title, key):
    assert J.comic_key(title) == key


def rows(*hits, works=(LAMP, SEQUEL), query="The Lamp Eater", **kw):
    scored = [(O._best_title_match(query, h), h) for h in hits]
    return J.rows(J.join_of(found(*works, query=query, **kw)), scored, 0.55)


def test_one_row_for_each_series_whatever_a_site_calls_it():
    hits = [hit("a", "The Lamp Eater"), hit("b", "램프"), hit("c", "Lichtfresser"), hit("d", "Raempeu (Official)"),
            hit("a", "The Lamp Eater: Ashes"), hit("e", "The Lamp Eater (Novel)"), hit("f", "Something Else")]
    for order in (hits, hits[::-1]):
        got = rows(*order)
        assert [(r.key[:2], [h.site for _m, h in r.members]) for r in got] == [
            (("series", 0), ["a", "b", "c", "d"]), (("series", 1), ["a"]), (("title", "thelampeater#novel"), ["e"])]
        assert got[0].by_name == {hits[1].url, hits[2].url, hits[3].url}
        assert [m for m, _h in got[0].members] == [1.0, 0.0, 0.0, 0.0], "a name alone never comes before what was typed"


def test_the_order_of_the_rows():
    ahead = hit("a", "Lamp Eaters Club")          # the query fits it, but it is of no series
    twin = [hit("b", "Lichtfresser", year=1950)]
    got = rows(ahead, hit("c", "램프"), *twin, works=(LAMP, Work("db", "9", COMIC, ("Lichtfresser",), rank=11)), query="Lamp Eater Club")
    assert [r.key[0] for r in got] == ["series", "series", "title"], "what the database knows comes before a near title"
    got = rows(hit("a", "The Lamp Eater"), hit("b", "The Lamp Eater", year=2020), works=(LAMP, AGAIN))
    assert [(r.key[0], r.unclear) for r in got] == [("series", False), ("unclear", True)]


def test_authors_and_years_tell_two_series_of_one_name_apart():
    got = rows(hit("a", "The Lamp Eater", authors=["Tanaka Aoi"]), hit("b", "The Lamp Eater", year=2020), works=(LAMP, AGAIN))
    assert {r.work: [h.site for _m, h in r.members] for r in got} == {0: ["a"], 1: ["b"]}


def test_the_plain_edition_stands_for_a_site():
    (r,) = rows(hit("a", "램프 (Official Colored)"), hit("a", "램프"))
    assert [h.title for _m, h in r.members] == ["램프"]
    (r,) = rows(hit("a", "램프 (Official Colored)"))
    assert len(r.members) == 1


def test_a_sequel_that_lists_the_name_does_not_come_before_the_series():
    for query in ("The Lamp Eater", "Raempeu"):
        sequels = [hit(s, "The Lamp Eater: Ashes", "The Lamp Eater", "Raempeu") for s in "abc"]
        got = rows(*sequels, hit("d", "The Lamp Eater"), works=(LAMP,), query=query)
        assert got[0].work == 0 and [h.site for _m, h in got[0].members] == ["d"]


def test_of_several_entries_of_a_site_the_one_with_the_name_then_the_first():
    parody = SearchHit(site="a", title="Soup Parody", url="https://a.test/1", alt_titles=["The Lamp Eater"])
    both = [SearchHit(site="a", title="The Lamp Eater", url=f"https://a.test/{n}") for n in (9, 5)]
    assert [h.url for _m, h in rows(parody, *both)[0].members] == ["https://a.test/9"]


def test_a_novel_is_no_source_of_the_comic_whatever_its_other_names():
    got = rows(hit("a", "The Lamp Eater"), hit("b", "The Lamp Eater (Novel)", "램프"), hit("c", "Other Words (Novel)", "램프"))
    assert [[h.site for _m, h in r.members] for r in got] == [["a"], ["b"]]


def test_a_name_that_a_shown_result_lists_still_shows_others():
    """As without a look-up, where the database does not know that spelling."""
    got = rows(hit("a", "The Lamp Eater", "Moon Soup"), hit("b", "Moon Soup"))
    assert [[h.site for _m, h in r.members] for r in got] == [["a"], ["b"]]


# Bo's series, the smaller row of two with one name: what is known of the page a search started from.
@pytest.mark.parametrize("known, work, together", [({"year": 2020}, 1, ["b", "p"]), ({}, None, ["p"])])
@pytest.mark.parametrize("found_by_its_site", [False, True])
def test_the_row_of_the_page_it_started_from_is_first(known, work, together, found_by_its_site):
    home = SearchHit(site="p", title="The Lamp Eater", url="https://www.p.test/title/7/the-lamp-eater?x=1", **known)
    theirs = [SearchHit(site="p", title="Lamp Eater, The", url="https://p.test/title/7"), hit("p", "The Lamp Eater", year=2010)] if found_by_its_site else []
    scored = [(1.0, h) for h in (hit("a", "The Lamp Eater", year=2010), hit("c", "The Lamp Eater", year=2010), hit("b", "The Lamp Eater", year=2020), *theirs)]
    got = J.rows(J.join_of(found(LAMP, AGAIN)), scored, 0.55, home)
    assert (got[0].work, sorted(h.site for _m, h in got[0].members)) == (work, together)
    assert next(h for _m, h in got[0].members if h.site == "p").url == home.url, "its rating is stored by its link"


def test_what_the_page_calls_itself_is_its_row_too():
    home = hit("p", "The Lamp Eater", "Moon Soup", "The Lamp Eater: Ashes")
    others = [hit("a", "Moon Soup"), hit("b", "The Lamp Eater: Ashes"), hit("c", "Moon Soup (Novel)")]
    got = J.rows(J.join_of(found(LAMP)), [(O._best_title_match("The Lamp Eater", h), h) for h in others], 0.55, home)
    assert sorted(h.site for _m, h in got[0].members) == ["a", "p"]
    got = J.rows(J.join_of(found(LAMP, AGAIN)), [(0.1, others[0])], 0.55, home)
    assert got[0].unclear and [h.site for _m, h in got[0].members] == ["p"]


def test_of_two_series_that_differ_in_the_query_the_one_that_was_meant():
    links = [SearchHit(site="p", title="The Lamp Eater", url=f"https://p.test/canvas/lamp/list?title_no={n}") for n in (1, 2)]
    got = J.rows(J.join_of(found(LAMP)), [(1.0, h) for h in links], 0.55, links[1])
    assert [h.url[-1] for _m, h in got[0].members] == ["2"]


@pytest.mark.parametrize("a, b, same", [
    ("https://m.test/title/7", "https://www.m.test/title/7/name?tab=art", True), ("https://m.test/title/7", "https://m.test/title/70", False),
    ("https://m.test/manga", "https://m.test/manga/x", False), ("https://m.test/x/", "http://m.test/X", True), ("https://m.test/a/b", "https://n.test/a/b", False),
    ("https://m.test/a?title_no=1", "https://m.test/a?title_no=2", False), ("https://m.test/a?title_no=1", "https://m.test/a?title_no=1&page=2", True),
    ("", "", False), (None, "x", False), ("https://[bad", "https://m.test/a", False)])
def test_one_page_under_two_links(a, b, same):
    assert O.same_page(a, b) is same


# -- the search -----------------------------------------------------------------------------

def test_a_native_name_finds_what_every_site_calls_otherwise(run):
    """Without the look-up not one of them reaches the title floor."""
    handlers = [Site("curated1", {"램프": [hit("curated1", "The Lamp Eater")]}), Site("other", {"램프": [hit("other", "Raempeu")]})]
    assert run("램프", *handlers) == []
    (c,) = run("램프", *handlers, names=Names(LAMP, query="램프"))
    assert (c.work, sorted(s.site for s in c.sources)) == ("db:1", ["curated1", "other"])
    assert all(s.by_name for s in c.sources) and c.to_json()["work"] == "db:1"
    assert {s["admitted"] for s in c.to_json()["sources"]} == {"database"}


def test_curated_sites_without_the_series_are_asked_again(run):
    has = Site("curated1", {"The Lamp Eater": [hit("curated1", "The Lamp Eater", "Eater of Lamps")]})
    named = Site("curated2", {"The Lamp Eater": [hit("curated2", "Lichtfresser")]})  # there under another name
    sequel = Site("curated3", {"The Lamp Eater": [hit("curated3", "The Lamp Eater: Ashes", "The Lamp Eater")], "Raempeu": [hit("curated3", "Raempeu")]})
    empty, tail = Site("curated4"), Site("tail")
    broken = Site("curated5", {"Raempeu": RuntimeError("no")})
    browser = Site("curated6", own_browser=True)
    cache = O.ProbeFailureCache()
    failed = []
    cache.record_failure = failed.append
    got = run("The Lamp Eater", has, named, sequel, empty, tail, broken, browser, names=Names(LAMP), probe_failure_cache=cache)
    assert has.queries == named.queries == tail.queries == ["The Lamp Eater"]
    assert sequel.queries == ["The Lamp Eater", "Raempeu"]
    # ASCII names only; the one that a site's answer carries before the others of its kind.
    assert empty.queries == ["The Lamp Eater", "Raempeu", "Eater of Lamps"]
    assert broken.queries == browser.queries == ["The Lamp Eater", "Raempeu"] and failed == []
    assert shape(got)[0] == ("db:1", ["curated1", "curated2", "curated3"])


def test_a_site_s_first_answer_never_waits_for_another_s_second(run, monkeypatch):
    monkeypatch.setattr(O, "_FANOUT_MAX", 2)
    handlers = [Site(f"curated{n}", delay=0.02) for n in range(6)]
    run("The Lamp Eater", *handlers, names=Names(LAMP), parallelism=1)
    assert max(s.asked[0][1] for s in handlers) <= min(t for s in handlers for _q, t in s.asked[1:])
    assert all(len(s.asked) == 3 for s in handlers), "none is forgotten"


def test_nothing_begins_that_would_end_after_the_fan_out(run, monkeypatch):
    monkeypatch.setattr(O, "_FANOUT_DEADLINE_S", 0.3)
    slow = Site("curated1", delay=0.2)
    run("The Lamp Eater", slow, names=Names(LAMP))
    assert slow.queries == ["The Lamp Eater"]


def test_what_another_name_finds_too_late_still_joins(run, monkeypatch):
    # The name has to be begun before this, so not less: on a busy machine a thread starts late.
    monkeypatch.setattr(O, "_FANOUT_DEADLINE_S", 3.0)
    answered = threading.Event()
    quick = Site("curated1", {"The Lamp Eater": [hit("curated1", "The Lamp Eater")]})
    late = Site("curated2", {"Raempeu": [hit("curated2", "Raempeu")]})
    real = late.search
    over = threading.Event()  # the fan-out has ended without it

    def search(q, *a, **k):
        if q != "Raempeu":
            return real(q, *a, **k)
        assert over.wait(30)
        answered.set()
        return real(q, *a, **k)

    def match_phase(*a, **k):
        over.set()
        assert answered.wait(30)
        time.sleep(0.6)  # until its thread has put the answer down
    late.search = search
    monkeypatch.setattr(O, "_run_match_phase", match_phase)
    (c,) = run("The Lamp Eater", quick, late, names=Names(LAMP), img_quality_cache=types.SimpleNamespace(get_record=lambda *a: None))
    assert sorted(s.site for s in c.sources) == ["curated1", "curated2"]


@pytest.mark.parametrize("names", [Names(), Names(wait=0.2)])
@pytest.mark.parametrize("link", [False, True])
def test_without_an_answer_the_search_is_as_without_a_look_up(run, names, link):
    def sites_():
        return [Site("curated1", {"The Lamp Eater": [hit("curated1", "The Lamp Eater", "Moon Soup"), hit("curated1", "Lamp Eaters")]}),
                Site("b", {"The Lamp Eater": [hit("b", "Moon Soup")], "Moon Soup": [hit("b", "Moon Soup!")]}), Site("c", {"Moon Soup": [hit("c", "Moon Soup")]})]
    kw = {"title_variants": ["Moon Soup"]} if link else {}
    plain, asked = sites_(), sites_()
    a, b = run("The Lamp Eater", *plain, **kw), run("The Lamp Eater", *asked, names=names, **kw)
    assert [c.to_json() for c in a] == [c.to_json() for c in b] and a
    assert [s.queries for s in plain] == [s.queries for s in asked]
    assert not any(k in json.dumps([c.to_json() for c in b]) for k in ("admitted", '"work"', "unclear", "removed"))


def test_a_pasted_link_adds_the_page_s_names_where_the_database_has_few(run):
    few = Work("db", "1", COMIC, ("The Lamp Eater", "Raempeu"))
    s = Site("curated1")
    run("The Lamp Eater", s, names=Names(few), title_variants=["Moon Soup", "Raempeu!"])
    assert s.queries == ["The Lamp Eater", "Raempeu", "Moon Soup"]
    s = Site("curated1")
    run("The Lamp Eater", s, names=Names(LAMP), title_variants=["Moon Soup"])
    assert s.queries == ["The Lamp Eater", "Raempeu", "Eater of Lamps"]


@pytest.mark.parametrize("names", [None, Names(LAMP)])
def test_what_was_taken_out_stays_out_and_in_sight(run, names):
    good, bad = hit("curated1", "The Lamp Eater"), hit("curated2", "Raempeu", "The Lamp Eater")
    s = Site("curated2", {"The Lamp Eater": [bad]})
    out = {"": {(bad.site, bad.url)}}
    got = run("The Lamp Eater", Site("curated1", {"The Lamp Eater": [good]}), s, names=names, removed=lambda work: out.get(work, set()))
    assert [(sorted(x.site for x in c.sources), c.removed) for c in got] == [(["curated1"], False), (["curated2"], True)]
    assert got[1].to_json()["removed"] is True and cli._shown(got) == got[:1]
    assert len(s.queries) == (3 if names else 1), "the site may have the right one under another name"


def test_the_series_of_a_download_is_the_row_that_is_rated(run, monkeypatch):
    rated = []
    monkeypatch.setattr(O, "_run_match_phase", lambda scope, **k: rated.extend(sorted(s.site for s in c.sources) for c in scope))
    handlers = [Site(f"curated{n}", {"The Lamp Eater": [hit(f"curated{n}", "The Lamp Eater", year=y)]}) for n, y in ((1, 2010), (2, 2010), (3, 2020))]
    home = SearchHit(site="p", title="The Lamp Eater", url="https://p.test/x", year=2020)
    kw = dict(img_quality_cache=types.SimpleNamespace(get_record=lambda *a: None), probe_candidate_limit=1)
    got = run("The Lamp Eater", *handlers, names=Names(LAMP, AGAIN), home=home, **kw)
    assert got[0].work == "db:3" and rated == [["curated3", "p"]]
    assert run("The Lamp Eater", *handlers, names=Names(LAMP, AGAIN), seed_hits=[home])[0].work == "db:3", "a pasted link is one too"
    plain = run("The Lamp Eater", *handlers)
    assert [c.to_json() for c in plain] == [c.to_json() for c in run("The Lamp Eater", *handlers, names=Names(), home=home)]


@pytest.mark.parametrize("works, same, more, sure", [
    ((LAMP,), None, [], True),
    ((LAMP,), (LAMP, AGAIN), [], False),                         # a second series has the name
    ((LAMP, AGAIN), None, [], False),
    ((LAMP,), None, ["The Lamp Eater: Ashes"], True),            # a sequel is no rival
    ((SEQUEL,), None, [], False),                                # nothing found is of that series
])
def test_when_the_first_row_is_beyond_doubt(run, works, same, more, sure):
    sites = [Site(f"curated{n}", {"The Lamp Eater": [hit(f"curated{n}", "The Lamp Eater"), *(hit(f"curated{n}", t) for t in more)]}) for n in (1, 2)]
    got = run("The Lamp Eater", *sites, names=Names(*works, same=same))
    assert [c.to_json().get("only_match", False) for c in got] == [sure] + [False] * (len(got) - 1)
    assert not any("only_match" in c.to_json() for c in run("The Lamp Eater", *sites))


def test_a_row_of_the_same_title_is_a_doubt():
    join = J.join_of(found(LAMP, query="Lichtfresser"))
    series, other = J.Row(("series", 0), [(0.0, hit("a", "The Lamp Eater"))]), J.Row(("title", "x"), [(1.0, hit("b", "Lichtfresser"))])
    assert J.only_match(join, [series]) and not J.only_match(join, [series, other]) and not J.only_match(join, [other, series])
    assert not J.only_match(join, [])
    novel = Work("db", "9", "novel", ("Lichtfresser",))
    led = Resolution("Lichtfresser", COMIC, (LAMP,), (LAMP,), novel)
    assert not J.only_match(J.join_of(led), [series]), "the name is a novel's; which comic is meant was only inferred"


# -- where a download comes from --------------------------------------------------------------

def src(site, by_name=False):
    return O.SourceEntry(site=site, url=f"https://{site}.test/x", title="", cover=None, title_match=0.0 if by_name else 1.0, seed_quality=0.8, by_name=by_name)


@pytest.mark.parametrize("anchor, sources, primary", [
    ("a", [src("a"), src("b", True)], "a"), ("b", [src("a"), src("c"), src("b", True)], "c"), ("b", [src("b", True), src("d", True)], "b"),
    ("b", [src("e"), src("b", True)], "b")])  # e has no chapters
def test_a_name_of_the_database_alone_never_decides_the_primary(anchor, sources, primary):
    diags = {s: {"unique_main_chapters": n} for s, n in {"a": 5, "b": 90, "c": 7, "d": 3, "e": 0}.items()}
    assert cli._primary_of(anchor, diags, sources) == primary


def test_the_mark_reaches_the_switch_of_the_primary_and_a_resume():
    aio = importlib.import_module("aio-dl")
    handler = types.SimpleNamespace(name="primary")
    result = cli.build_alternatives_from_records([], [src("b", True), src("a")], handler, [], types.SimpleNamespace())
    payload = aio._build_multi_source_cache_payload(result, "T", 1.0)
    assert [a.get("admitted") for a in payload["alternatives"]] == ["database", None]
    for readable, site in ((["b", "a"], "a"), (["b"], "b")):
        target, _rest = aio._pick_primary_switch({**result, "readable_sites": readable}, "primary")
        assert target["site"] == site


@pytest.fixture
def discover(monkeypatch, tmp_path):
    """discover(candidates, works, url): the sites whose lists a direct download fetches as alternatives."""
    def go(candidates, works, url="https://p.test/x/", **flags):
        f = tmp_path / "db.json"
        f.write_text(json.dumps({"search": {"The Lamp Eater": [{"id": w.id, "kind": w.kind, "main": list(w.main)} for w in works]}}), encoding="utf-8")
        monkeypatch.setenv("AIO_NAMES_SOURCES", f"fixture:{f}")
        seen, fetched = {}, []
        monkeypatch.setattr(cli, "search_all", lambda *a, **k: seen.update(k) or candidates)
        monkeypatch.setattr(cli, "ImageQualityCache", lambda **k: None)
        monkeypatch.setattr(cli, "ProbeFailureCache", lambda **k: None)
        monkeypatch.setattr(cli, "_fetch_chapters_for_winner", lambda c, *a, **k: fetched.extend(s.site for s in c.sources) or [])
        args = types.SimpleNamespace(**{"names_lookup": True, "names_max_age_hours": 0.0, "not_this_series": None, **flags})
        cli.find_alternatives_for_direct_url(url, types.SimpleNamespace(name="p"), types.SimpleNamespace(title="The Lamp Eater", comic={}), [], args, None)
        return fetched, seen
    return go


def test_a_download_hands_over_what_it_knows_and_takes_the_first_row(discover):
    def row(*sources, **kw):
        return O.SeriesCandidate("T", None, list(sources), **kw)
    fetched, seen = discover([row(src("p"), src("b", True)), row(src("a"))], [LAMP])
    assert fetched == ["b"] and (seen["home"].site, seen["home"].url, seen["home"].title) == ("p", "https://p.test/x/", "The Lamp Eater")
    assert discover([row(src("p"), unclear=True), row(src("a"))], [LAMP])[0] == [], "of either of two series: from none"
    assert discover([row(src("c"), removed=True), row(src("a"))], [LAMP])[0] == ["a"]
    assert discover([row(src("a"))], [LAMP], names_lookup=False)[1]["names"] is None


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("url", ["https://p.test/title/7", "https://p.test/title/7/the-lamp-eater"])
def test_what_was_taken_out_has_no_sources_of_the_series_it_is_not(discover, tmp_path, on, url):
    f = tmp_path / "out.json"
    f.write_text(json.dumps([{"kind": "comic", "site": "p", "url": "https://p.test/title/7", "query": "The Lamp Eater", "work": "fixture:1"}]), encoding="utf-8")
    rest = [O.SeriesCandidate("T", None, [src("a")])]
    assert discover(rest, [LAMP], url=url, not_this_series=str(f), names_lookup=on)[0] == []
    assert discover(rest, [LAMP], url="https://p.test/title/8", not_this_series=str(f), names_lookup=on)[0] == ["a"]


@pytest.mark.parametrize("entry, left", [
    ({"site": "b", "work": "db:1"}, ["a"]), ({"site": "b", "work": "db:2"}, ["b", "a"]), ({"site": "b", "query": "The Lamp-Eater"}, ["a"]), ({"site": "p", "work": "db:1"}, [])])
def test_a_resumed_download_leaves_out_what_was_taken_out_meanwhile(monkeypatch, tmp_path, entry, left):
    aio = importlib.import_module("aio-dl")
    handler = types.SimpleNamespace(name="p")
    found_before = cli.build_alternatives_from_records([], [src("b"), src("a")], handler, [], types.SimpleNamespace(), work="db:1")
    payload = aio._build_multi_source_cache_payload(found_before, "The Lamp Eater", 1.0)
    f = tmp_path / "out.json"
    f.write_text(json.dumps([{"kind": "comic", "url": f"https://{entry['site']}.test/x", "query": "other", **entry}]), encoding="utf-8")
    monkeypatch.setattr(cli, "_fetch_chapters_for_winner", lambda *a, **k: [])
    got = cli.build_alternatives_from_payload(payload, handler, None, [], types.SimpleNamespace(not_this_series=str(f), comic_url="https://p.test/x"), None)
    assert [s["site"] for s in got["resolved_sources"]] == left and (got.get("work") == "db:1" or not left)


def test_a_resumed_run_is_told_of_the_list():
    from aio_core.argv import build_resume_argv
    kw = dict(url="u", tmp_dir="", kind="chapter", fmt="cbz", epub_layout=None, settings={})
    assert build_resume_argv(**kw, not_this_series="f")[-4:] == ["--not-this-series", "f", "--verbose", "u"]
    assert "--not-this-series" not in build_resume_argv(**kw)


def test_the_primary_s_authors_and_year_go_with_it():
    ctx = types.SimpleNamespace(comic={"alt_names": ["L"], "authors": ["Aoi Tanaka", {"name": "x"}], "year": 2010})
    h = cli._primary_hit("u", types.SimpleNamespace(name="p"), "T", ctx)
    assert (h.authors, h.year, h.alt_titles) == (["Aoi Tanaka"], 2010, ["L"])
    for comic in (None, {"authors": 3, "year": "2010"}, {"authors": None, "year": True}):
        h = cli._primary_hit("u", None, "T", types.SimpleNamespace(comic=comic))
        assert (h.authors, h.year) == ([], None)
    assert cli._primary_hit("u", None, "T", types.SimpleNamespace(comic={"authors": "Bo"})).authors == ["Bo"]


def test_a_single_source_download_prefers_what_the_query_found(monkeypatch, capsys):
    monkeypatch.setattr(cli, "ImageQualityCache", lambda **k: None)
    monkeypatch.setattr(cli, "ProbeFailureCache", lambda **k: None)
    few, empty = src("few"), src("empty")
    few.dmca_likely, empty.actual_chapter_count = True, 0
    for sources, url in (([src("b", True), few], few.url), ([src("b", True), empty], "https://b.test/x")):
        monkeypatch.setattr(cli, "search_all", lambda *a, **k: [O.SeriesCandidate("T", None, sources)])
        got = cli.run_search_mode(types.SimpleNamespace(search="x", search_json=False, auto_pick=True, search_kind="comics"), None)
        assert url in str(got)


def test_a_put_back_source_is_no_longer_in_the_file_a_resumed_run_reads():
    from aio_core.search import write_not_this_series
    assert write_not_this_series({}) == {}
    path = write_not_this_series({"notThisSeries": [{"kind": "comic"}]})["notThisSeries"]
    assert write_not_this_series({"notThisSeries": []}) == {}
    with open(path, encoding="utf-8") as f:
        assert json.load(f) == []


def test_the_look_up_of_both_kinds_is_one(monkeypatch, tmp_path, capsys):
    f = tmp_path / "db.json"
    f.write_text(json.dumps({"search": {"x": [{"id": "c", "kind": "comic", "main": ["X"], "url": "https://db/c"}]}}), encoding="utf-8")
    monkeypatch.setenv("AIO_NAMES_SOURCES", f"fixture:{f}")
    monkeypatch.setattr(cli, "search_all", lambda *a, names, **k: names.result() and [])
    monkeypatch.setattr(cli, "novel_sources", lambda: [])
    monkeypatch.setattr(cli, "ImageQualityCache", lambda **k: None)
    monkeypatch.setattr(cli, "ProbeFailureCache", lambda **k: None)
    made = []
    from works import resolve
    real = resolve.Resolver.__init__
    monkeypatch.setattr(resolve.Resolver, "__init__", lambda self, *a, **k: made.append(1) or real(self, *a, **k))
    cli.run_search_mode(types.SimpleNamespace(search="x", search_json=True, search_kind="both", names_lookup=True, names_max_age_hours=24.0, blog_search=False), None)
    out = json.loads(capsys.readouterr().out)
    assert made == [1] and "names" not in out
    assert out["comic_names"] == {"works": [{"id": "fixture:c", "title": "X", "year": None, "url": "https://db/c"}], "via": None, "sources": ["fixture"]}


@pytest.mark.parametrize("status, said", [("failed", {"comic_names_failed": True}), ("late", {"comic_names_failed": True}), ("ok", {}), ("cached", {})])
def test_the_app_is_told_when_a_database_could_not_be_asked(status, said):
    assert cli._names_payload(Resolution("x", COMIC, notes=[{"source": "db", "status": status}]), "comic_names") == said


@pytest.mark.parametrize("sweep, waited", [(True, True), (False, False)])
def test_a_sweep_has_its_answer_before_the_sites_are_asked(monkeypatch, sweep, waited):
    asked = []
    ask = types.SimpleNamespace(result=lambda: asked.append(1) or found())
    monkeypatch.setattr(cli, "_names_of", lambda args, link=False: types.SimpleNamespace(ask=lambda q, kind: ask))
    monkeypatch.setattr(cli, "search_all", lambda *a, **k: seen.append(bool(asked)) or [])
    monkeypatch.setattr(cli, "ImageQualityCache", lambda **k: None)
    monkeypatch.setattr(cli, "ProbeFailureCache", lambda **k: None)
    seen = []
    cli.run_search_mode(types.SimpleNamespace(search="x", search_json=True, names_lookup=True, names_sweep=sweep), None)
    assert seen == [waited]


def test_a_download_gets_the_setting_only_where_it_looks_for_other_sources(tmp_path, monkeypatch):
    from aio_core import argv, recipe
    stored = {"namesLookup": True, "namesMaxAgeHours": 6, "defaults": {}}
    assert not {"namesLookup", "namesMaxAgeHours"} & set(recipe.global_args({}))
    args = recipe.global_args(stored)
    assert "--names-lookup" not in argv.build_cli_args(args)
    out = argv.build_cli_args({**args, "multiSource": True, "notThisSeries": "f.json"})
    assert out[out.index("--names-lookup"):] == ["--names-lookup", "--names-max-age-hours", "6", "--not-this-series", "f.json"]


def test_device_sync_asks_as_a_sweep_and_at_most_once_a_day(tmp_path, monkeypatch):
    from aio_core import search as S
    assert "--names-lookup" not in S.build_search_args("x", S.sync_options({}))
    for hours, kept in ((0, "24"), (6, "24"), (72, "72")):
        out = S.build_search_args("x", S.sync_options({"namesLookup": True, "namesMaxAgeHours": hours}))
        assert out[out.index("--names-lookup"):][:4] == ["--names-lookup", "--names-max-age-hours", kept, "--names-sweep"]
    assert "--names-sweep" not in S.build_search_args("x", S.tab_options({"namesLookup": True}, {}))
    from works import resolve
    made = []
    monkeypatch.setattr(resolve.Resolver, "__init__", lambda self, *a, **k: made.append((k["sweep"], k["max_age_h"])))
    cli._names_of(types.SimpleNamespace(names_lookup=True, names_max_age_hours=24.0, names_sweep=True))
    cli._names_of(types.SimpleNamespace(names_lookup=True, names_max_age_hours=0))
    assert made == [(True, 24.0), (False, 0)]


# -- the sites and the screen -------------------------------------------------------------------

class Page:
    def __init__(self, body):
        self.text, self.url, self.status_code = body if isinstance(body, str) else "", "https://x.test/", 200
        self._json = body

    def json(self):
        return self._json


def test_what_the_sites_say_beside_the_title():
    from sites.atsumaru import AtsumaruSiteHandler
    from sites.mangakatana import MangaKatanaSiteHandler
    from sites.mangapill import MangaPillSiteHandler
    pill = """<div><a href="/manga/1/lamp"><figure><img data-src="/1.jpg"></figure></a><div>
      <a href="/manga/1/lamp"><div>Lamp 1984</div></a><div><div>manga</div><div>1998</div><div>finished</div></div></div></div>"""
    (h,) = MangaPillSiteHandler().search("lamp", None, lambda *a, **k: Page(pill))
    assert (h.title, h.year) == ("Lamp 1984", 1998)
    kat = """<div id="book_list">%s</div>""" % "".join(f"""<div class="item"><div class="text"><h3 class="title"><a href="https://mangakatana.com/manga/lamp.{n}">Lamp {n}</a></h3>
      <div class="summary">A long story about lamps.</div></div></div>""" for n in (1, 2))
    assert [h.alt_titles for h in MangaKatanaSiteHandler().search("lamp", None, lambda *a, **k: Page(kat))] == [[], []]
    doc = {"id": "x", "title": "Lamp", "authors": ["Aoi Tanaka", None]}
    (h,) = AtsumaruSiteHandler().search("lamp", None, lambda *a, **k: Page({"hits": [{"document": doc}]}))
    assert h.authors == ["Aoi Tanaka"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_download_from_the_search_tab_carries_the_mark():
    a, b, c = ({"site": s, "url": s, "title": s} for s in "abc")
    got = js("(await import(new URL('prefetchedAlts.js', a[0]))).buildPrefetchedAlts(a[1], a[1][0], 'T', null, 'db:1')",
             MODULE, [a, {**b, "admitted": "database"}, c])
    assert [x.get("admitted") for x in got["alternatives"]] == ["database", None] and got["work"] == "db:1"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_source_leaves_its_row_on_the_screen_at_once():
    a, b = ({"site": s, "url": s, "title": s.upper()} for s in "ab")
    row, gone = {"canonical_title": "Lamp", "work": "db:1", "sources": [a, b]}, {"canonical_title": "C", "removed": True, "sources": [a]}
    entry = {"kind": "comic", "site": "b", "url": "b", "query": "elsewhere", "work": "db:1"}
    got = js("T.comicRows(a[0], (s) => T.isTakenOut(a[1], 'comic', s, 'lamp'))", [row, gone], [entry])
    assert [([s["site"] for s in r["sources"]], bool(r.get("removed"))) for r in got] == [(["a"], False), (["a"], True), (["b"], True)]
    assert js("T.comicRows(undefined, () => true)") == []
    assert js("['Lamp: Eater!', 'LAMP EATER', 'lamp', '', '?'].map((q) => T.isTakenOut([{kind: 'comic', site: 'b', url: 'b', query: 'lamp eater'}], 'comic', a[0], q))", b) == [True, True, False, False, False]
