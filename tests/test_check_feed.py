"""Sites behind a check, passed beside a search (sites/check_feed.py) and added to its
results: search_all's second searches and regrouping (sites/search_orchestrator.py),
the records a streaming search prints (aio_search_cli.py), novels asked again.

No browser and no network: cf_pass.obtain is replaced, a handler shows its check
until its host is passed.
"""

from __future__ import annotations

import json
import threading
import time
import types

import pytest

import aio_search_cli as cli
import sites
from sites import cf_pass, cf_state, check_feed
from sites import search_orchestrator as so
from sites.base import SearchHit

QUERY = "Solo Leveling"


class Site:
    """A search handler. `check`: every host shows one until passed."""

    OFFICIAL_PUBLISHER = False

    def __init__(self, name, titles=(QUERY,), check=False, own_browser=False, hosts=None, delay=0.0, **hit):
        self.name, self.display_name = name, name.title()
        self.domains = tuple(hosts or (f"{name}.test",))
        self.titles, self.check, self.hit, self.delay = titles, check, hit, delay
        self.OWN_BROWSER = own_browser
        self.searches = 0

    def search(self, query, scraper, make_request, language="en", limit=20):
        self.searches += 1
        time.sleep(self.delay)
        for host in self.domains:
            if self.check and host not in PASSED:
                cf_state.note_check(f"https://{host}/search/{query}")
                continue
            cf_state.note_passed(host)
            found = [SearchHit(site=self.name, title=t, url=f"https://{host}/{i}", **self.hit)
                     for i, t in enumerate(self.titles)]
            if found:
                return found
        return []


PASSED: set = set()
REFUSED: list = []  # hosts whose new pass was reported as refused


@pytest.fixture
def world(monkeypatch):
    """use(*handlers) registers them; obtain passes any page not in `person`,
    after `gate` opens."""
    PASSED.clear()
    REFUSED.clear()
    cf_state.reset()
    w = types.SimpleNamespace(person=set(), asked=[], gate=threading.Event())
    w.gate.set()

    def obtain(url, *, rejected=None, may_ask=False, quiet=False):
        assert quiet, "a search process has no quiet mode of its own"
        w.asked.append(url)
        w.gate.wait(10)
        host = cf_state._host(url)
        if host in w.person:
            return None
        PASSED.add(host)
        return cf_pass.Pass(host, [{"name": "cf_clearance", "value": "new"}], "UA", time.time(), "webview", fresh=True)

    monkeypatch.setattr(cf_pass, "obtain", obtain)
    monkeypatch.setattr(cf_pass, "note_refused", lambda p, why: REFUSED.append(p.host))
    monkeypatch.setattr(cf_pass, "needs_person", lambda url: cf_state._host(url) in w.person)
    monkeypatch.setattr(so, "_REACHABILITY_ENABLED", False)
    w.use = lambda *hs: monkeypatch.setattr(sites, "iter_search_capable_handlers", lambda: iter(hs))
    yield w
    w.gate.set()
    cf_state.reset()


def run(feed, diag=None, **kw):
    return so.search_all(QUERY, lambda h: None, None, check_feed=feed,
                         diagnostics=diag if diag is not None else {}, **kw)


def until(cond, seconds=30.0):
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def found_sites(candidates):
    return {s.site for c in candidates for s in c.sources}


def status_of(diag):
    return {e["site"]: e["status"] for e in diag["site_health"]}


# -- search_all --------------------------------------------------------------------------


def test_a_checked_site_joins_after_the_search(world):
    world.gate.clear()
    checked = Site("walled", check=True)
    world.use(Site("open"), checked)
    feed, diag = check_feed.CheckFeed(), {}
    assert found_sites(run(feed, diag)) == {"open"}, "the search waited for a pass"
    assert status_of(diag) == {"walled": "needs_check"}
    assert [r["state"] for r in feed.sites()] == ["passing"]
    assert world.asked == [f"https://walled.test/search/{QUERY}"], "the page that showed the check, not the home page"

    world.gate.set()
    until(lambda: feed.found("comic"))
    got = feed.regroup()
    assert found_sites(got) == {"open", "walled"} and len(got) == 1
    assert [r["state"] for r in feed.sites()] == ["comparing"]
    feed.finish("comic")
    assert feed.sites() == [] and status_of(diag) == {}
    assert set(diag["tested_sites"]) == {"open", "walled"}


def test_an_update_gives_what_a_search_in_time_would_have(world):
    """The checked site is the only one to list the English title; the others are
    below the title floor until it vouches for them, and one of its titles joins two
    groups. A merge into finished groups lost both."""
    others = [Site("caps", ["SOLO LEVELING"]), Site("romaji", ["Na Honjaman Level Up"], chapter_count_hint=200)]

    def make(check):
        return Site("walled", check=check, alt_titles=["Na Honjaman Level Up"], actual_chapter_count=5)

    world.use(*others, make(False))
    want = [c.to_json() for c in run(None)]
    assert found_sites_json(want) == {"caps", "romaji", "walled"}

    world.gate.clear()
    world.use(*others, make(True))
    feed = check_feed.CheckFeed()
    assert "walled" not in found_sites(run(feed))
    world.gate.set()
    until(lambda: feed.found("comic"))
    assert [c.to_json() for c in feed.regroup()] == want


def found_sites_json(candidates):
    return {s["site"] for c in candidates for s in c["sources"]}


def test_a_search_that_found_nothing_is_filled_later(world):
    world.gate.clear()
    world.use(Site("empty", titles=()), Site("walled", check=True))
    feed = check_feed.CheckFeed()
    assert run(feed) == []
    world.gate.set()
    until(lambda: feed.found("comic"))
    assert found_sites(feed.regroup()) == {"walled"}


def test_a_check_that_needs_a_person_stays_left_out(world):
    world.person.add("walled.test")
    site = Site("walled", check=True, hosts=("walled.test", "walled2.test"))
    world.use(Site("open"), site)
    feed, diag = check_feed.CheckFeed(), {}
    run(feed, diag)
    until(lambda: not feed.sites())
    assert status_of(diag) == {"walled": "needs_check"}
    assert len(world.asked) == 1, "its other addresses run the same check"
    assert site.searches == 1


def test_an_honest_no_after_the_pass_is_an_answer(world):
    """Its other address still shows a check; that must not put it back."""
    world.gate.clear()
    site = Site("walled", titles=(), check=True, hosts=("walled.test", "walled2.test"))
    world.use(Site("open"), site)
    feed, diag = check_feed.CheckFeed(), {}
    run(feed, diag)
    world.gate.set()
    until(lambda: not feed.sites())
    assert site.searches == 2 and status_of(diag) == {} and "walled" in diag["tested_sites"]


def test_a_site_with_its_own_browser_is_not_offered(world):
    world.use(Site("open"), Site("mangafire", check=True, own_browser=True))
    feed, diag = check_feed.CheckFeed(), {}
    run(feed, diag)
    assert feed.sites() == [] and world.asked == [] and status_of(diag) == {"mangafire": "needs_check"}


def test_the_real_browser_sites_say_so():
    for name in ("mangafire", "comix"):
        assert sites.get_handler_by_name(name).OWN_BROWSER is True
    assert sites.get_handler_by_name("boratscans").OWN_BROWSER is False


def test_without_a_feed_a_checked_site_is_only_reported(world):
    site = Site("walled", check=True)
    world.use(Site("open"), site)
    diag: dict = {}
    assert found_sites(run(None, diag)) == {"open"}
    assert site.searches == 1 and world.asked == [] and status_of(diag) == {"walled": "needs_check"}


def test_a_second_search_that_fails_adds_no_strike(world):
    class Breaks(Site):
        def search(self, *a, **k):
            if self.searches:
                raise RuntimeError("read timed out")
            return super().search(*a, **k)

    struck = []
    cache = types.SimpleNamespace(is_blocked=lambda h: False, record_success=lambda h: None,
                                  record_failure=struck.append)
    world.gate.clear()
    world.use(Site("open"), Breaks("walled", check=True))
    feed, diag = check_feed.CheckFeed(), {}
    run(feed, diag, probe_failure_cache=cache)
    world.gate.set()
    until(lambda: not feed.sites())
    assert struck == [] and status_of(diag) == {"walled": "slow"}


def test_auto_pick_takes_what_is_back_at_the_end(world, monkeypatch):
    """hold=False: no update will come, so the end of the search takes it unrated."""
    world.gate.clear()
    world.use(Site("open"), Site("walled", check=True))
    feed = check_feed.CheckFeed(hold=False)

    def phase(*a, **k):  # the pass comes in while pages are compared
        world.gate.set()
        until(lambda: feed.found("comic"))
    monkeypatch.setattr(so, "_run_match_phase", phase)
    monkeypatch.setattr(so, "_rate_candidate_from_cache", lambda *a, **k: None)
    assert found_sites(run(feed, img_quality_cache=object())) == {"open", "walled"}


def test_a_late_site_is_no_longer_called_down(world, monkeypatch):
    monkeypatch.setattr(so, "_FANOUT_DEADLINE_S", 0.2)
    world.gate.clear()
    slow = Site("slow", delay=0.8)
    world.use(Site("open"), slow, Site("walled", check=True))
    feed, diag = check_feed.CheckFeed(), {}
    assert found_sites(run(feed, diag)) == {"open"}
    assert status_of(diag)["slow"] == "down"
    time.sleep(0.9)
    world.gate.set()
    until(lambda: feed.found("comic"))
    assert found_sites(feed.regroup()) == {"open", "slow", "walled"}
    assert status_of(diag) == {}


def test_an_update_rates_only_the_browser_sites_that_joined(world, monkeypatch):
    world.gate.clear()
    world.use(Site("open"), Site("walled", check=True))
    calls = []

    def phase(scope, *, hit_by_url, own_browsers, **k):
        calls.append(({s.site for c in scope for s in c.sources}, set(hit_by_url), own_browsers))
    monkeypatch.setattr(so, "_run_match_phase", phase)
    cache = types.SimpleNamespace(reload=lambda: calls.append("reload"))
    feed = check_feed.CheckFeed()
    run(feed, img_quality_cache=cache, probe_candidate_limit=1)
    world.gate.set()
    until(lambda: feed.found("comic"))
    feed.regroup()
    assert calls == [({"open"}, {"https://open.test/0"}, None), "reload",
                     ({"open", "walled"}, {"https://open.test/0", "https://walled.test/0"}, {"walled"})]


def test_a_site_passed_while_pages_are_compared_waits_to_be_rated(world, monkeypatch):
    """A straggler ends in the same phase: taking late answers must not take the
    passed site along, since those are not rated."""
    monkeypatch.setattr(so, "_FANOUT_DEADLINE_S", 0.2)
    world.gate.clear()
    slow = Site("slow", delay=0.5)
    world.use(Site("open"), slow, Site("walled", check=True))
    feed = check_feed.CheckFeed()
    rated = []

    def phase(scope, **k):
        rated.append({s.site for c in scope for s in c.sources})
        if len(rated) == 1:
            world.gate.set()
            until(lambda: feed.found("comic"))
            time.sleep(0.6)
    monkeypatch.setattr(so, "_run_match_phase", phase)
    monkeypatch.setattr(so, "_rate_candidate_from_cache", lambda *a, **k: None)
    cache = types.SimpleNamespace(reload=lambda: None)
    assert found_sites(run(feed, img_quality_cache=cache)) == {"open", "slow"}
    assert feed.found("comic")
    assert found_sites(feed.regroup()) == {"open", "slow", "walled"} and "walled" in rated[-1]


@pytest.mark.parametrize("ends, want", [("error", ("down", "late_fanout")), ("slow", ("slow", "slow_fanout"))])
def test_a_late_site_keeps_the_verdict_it_earned(world, monkeypatch, ends, want):
    hold = threading.Event()  # it ends after the phase, however slow this machine is

    class Late(Site):
        def search(self, *a, **k):
            self.thread = threading.current_thread()
            assert hold.wait(60)
            if ends == "error":
                raise RuntimeError("timed out")
            return super().search(*a, **k)

    monkeypatch.setattr(so, "_FANOUT_DEADLINE_S", 2.0)  # for the others to answer
    if ends == "slow":
        monkeypatch.setattr(so, "SEARCH_SLOW_FANOUT_S", 0.5)
    world.gate.clear()
    late = Late("late")
    world.use(Site("open"), late, Site("walled", check=True))
    feed, diag = check_feed.CheckFeed(), {}
    run(feed, diag)
    hold.set()
    late.thread.join(30)
    world.gate.set()
    until(lambda: feed.found("comic"))
    feed.regroup()
    assert {e["site"]: (e["status"], e["reason"]) for e in diag["site_health"]} == {"late": want}


def test_a_pass_that_ends_while_the_notices_are_made_counts(world, monkeypatch):
    class Dead(Site):
        def search(self, *a, **k):
            raise RuntimeError("dead")

    world.gate.clear()
    world.use(Site("open"), Dead("dead"), Site("walled", titles=(), check=True))
    feed, diag = check_feed.CheckFeed(), {}

    def probe(*a, **k):
        world.gate.set()
        until(lambda: not feed.sites())
        return {}
    monkeypatch.setattr(so, "_REACHABILITY_ENABLED", True)
    monkeypatch.setattr(so, "_run_reachability_probe", probe)
    run(feed, diag)
    assert "walled" not in status_of(diag) and "walled" in diag["tested_sites"]


def test_reload_keeps_what_another_job_wrote_over(tmp_path, monkeypatch):
    monkeypatch.setattr(so.os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)

    def rec(at, **pairs):
        return {"schema_version": 9, "expires_at": time.time() + at, "verdict": {"status": "served"}, "pairs": pairs}
    mine, other = so.ImageQualityCache(), so.ImageQualityCache()
    mine._state = {"a:1": rec(90, x={"at": 5}), "b:1": rec(50, x={"at": 1}, y={"at": 1}), "old:1": rec(-1)}
    mine._save_snapshot()
    other._state = {"b:1": rec(80, x={"at": 7}), "c:1": rec(80)}
    other._save_snapshot()
    mine.reload()
    assert set(mine._state) == {"a:1", "b:1", "c:1"}
    assert mine._state["b:1"]["pairs"] == {"x": {"at": 7}, "y": {"at": 1}}
    assert mine._state["b:1"]["expires_at"] == other._state["b:1"]["expires_at"]


# -- the feed ----------------------------------------------------------------------------


def test_one_site_asked_for_comics_and_novels_is_one_row(world):
    world.gate.clear()
    feed = check_feed.CheckFeed()
    done = []
    assert feed.offer("comic", "a", "A", ["https://a.test/"], lambda p: done.append("comic") or True)
    assert feed.offer("novel", "a", "A", ["https://a.test/"], lambda p: done.append("novel") or False)
    assert not feed.offer("comic", "a", "A", ["https://a.test/"], lambda p: True), "once per kind"
    assert len(feed.sites()) == 1
    world.gate.set()
    until(lambda: feed.found("comic") and len(done) == 2)
    until(lambda: [r["state"] for r in feed.sites()] == ["found"])


def test_a_broken_site_does_not_stop_the_feed(world):
    said = []
    feed = check_feed.CheckFeed(said.append)

    def boom(page):
        raise ValueError("no")
    feed.offer("comic", "a", "A", ["https://a.test/"], boom)
    feed.offer("comic", "b", "B", ["https://b.test/"], lambda p: True)
    until(lambda: feed.found("comic") and len(feed.sites()) == 1)
    assert any("ValueError" in s for s in said)


def test_sites_that_come_in_together_make_one_update(world):
    feed = check_feed.CheckFeed()
    for name in "abc":
        feed.offer("comic", name, name, [f"https://{name}.test/"], lambda p: True)
    updates = []

    def on_change(found):
        if found:
            updates.append(sorted(feed.take("comic")))
            feed.finish("comic")
    check_feed.drain(feed, on_change, 10, gather_s=1.0)
    assert updates == [["a", "b", "c"]]


def test_a_long_update_loses_no_site(world):
    feed = check_feed.CheckFeed()
    feed.offer("comic", "a", "A", ["https://a.test/"], lambda p: True)
    taken = []

    def on_change(found):
        if found:
            names = feed.take("comic")
            taken.extend(names)
            if names == ["a"]:
                feed.offer("comic", "b", "B", ["https://b.test/"], lambda p: True)
                time.sleep(0.8)
            feed.finish("comic")
    check_feed.drain(feed, on_change, 0.5, gather_s=0.1)
    assert taken == ["a", "b"]


def test_a_site_found_just_before_the_limit_is_handed_over(world):
    slow = threading.Event()
    feed = check_feed.CheckFeed()
    feed.offer("comic", "a", "A", ["https://a.test/"], lambda p: True)
    feed.offer("comic", "b", "B", ["https://b.test/"], lambda p: slow.wait(5))
    until(lambda: feed.found("comic"))
    taken = []

    def on_change(found):
        if found:
            taken.extend(feed.take("comic"))
            feed.finish("comic")
    check_feed.drain(feed, on_change, 0.3, gather_s=3.0)
    slow.set()
    assert taken == ["a"]


def test_a_pass_the_app_cannot_use_is_not_earned_every_search(world, monkeypatch):
    p = types.SimpleNamespace(fresh=True)
    refused = []
    monkeypatch.setattr(cf_pass, "obtain", lambda page, **k: p)
    monkeypatch.setattr(cf_pass, "note_refused", lambda got, why: refused.append(got))
    feed = check_feed.CheckFeed()
    feed.offer("comic", "a", "A", ["https://a.test/"], lambda page: cf_state.note_check(page) or False)
    feed.offer("comic", "b", "B", ["https://b.test/"], lambda page: False)  # an honest "no results"
    until(lambda: not feed.sites())
    assert refused == [p]


def test_drain_ends_at_its_limit(world):
    world.gate.clear()
    feed = check_feed.CheckFeed()
    feed.offer("comic", "a", "A", ["https://a.test/"], lambda p: True)
    t0 = time.monotonic()
    check_feed.drain(feed, lambda found: None, 0.3)
    assert time.monotonic() - t0 < 2


def test_no_feed_where_no_browser_may_run(monkeypatch):
    assert check_feed.for_search() is None  # conftest: AIO_CF_PASS_NO_BROWSER
    monkeypatch.delenv(cf_pass.NO_BROWSER_ENV)
    assert check_feed.for_search() is not None  # Patchright is installed
    monkeypatch.setattr(cf_pass, "_embedder", lambda: True)
    monkeypatch.setattr(cf_pass, "_embedder_browser", lambda: None)
    assert check_feed.for_search() is None  # an embedder without a browser
    monkeypatch.setattr(cf_pass, "_embedder_browser", lambda: types.SimpleNamespace(supports_challenge_solving=True))
    assert check_feed.for_search() is not None  # Android: the app's WebView


# -- what a search prints ----------------------------------------------------------------


@pytest.fixture
def search(world, monkeypatch, capsys):
    """search(*flags): the stdout of a --search-json run, with a feed."""
    monkeypatch.setattr(cli.check_feed, "for_search", lambda s=None, hold=True, person=False: check_feed.CheckFeed(s, hold, person))
    monkeypatch.setattr(cli, "ImageQualityCache", lambda **_kw: None)
    monkeypatch.setattr(cli, "ProbeFailureCache", lambda **k: None)
    monkeypatch.setattr(cli, "_build_scraper", lambda args: None)

    def go(**flags):
        args = types.SimpleNamespace(**{"search": QUERY, "search_json": True, "search_stream": False,
                                        "search_kind": "comics", **flags})
        assert cli.run_search_mode(args, None) is None
        return capsys.readouterr().out
    return go


def records(out):
    lines = out.split("\n")
    assert lines.pop() == "" and all(x.startswith("\x1e") for x in lines), out
    return [json.loads(x[1:]) for x in lines]


def test_a_streaming_search_prints_its_results_again(world, search, monkeypatch):
    world.use(Site("open"), Site("walled", check=True), Site("closed", check=True))
    world.person.add("closed.test")
    real = cli.search_all
    world.gate.clear()

    def then_open(*a, **k):
        try:
            return real(*a, **k)
        finally:
            threading.Timer(0.3, world.gate.set).start()
    monkeypatch.setattr(cli, "search_all", then_open)
    got = records(search(search_stream=True))
    first, last = got[0], got[-1]
    assert found_sites_json(first["results"]["candidates"]) == {"open"}
    assert {w["site"] for w in first["waiting"]} == {"walled", "closed"}
    assert last["waiting"] == []
    results = [r["results"] for r in got if "results" in r]
    assert found_sites_json(results[-1]["candidates"]) == {"open", "walled"}
    assert {e["site"]: e["status"] for e in results[-1]["site_health"]} == {"closed": "needs_check"}
    assert len(results) == 2, "the results are sent only when they change"


def test_a_streaming_search_without_checks_prints_one_record(world, search):
    world.use(Site("open"))
    got = records(search(search_stream=True))
    assert len(got) == 1 and got[0]["waiting"] == []


def test_without_streaming_the_one_answer_is_complete(world, search):
    """Device Sync's Find sources keeps the answer, so it has to have everything."""
    world.use(Site("open"), Site("walled", check=True))
    assert found_sites_json(json.loads(search())["candidates"]) == {"open", "walled"}


def test_the_coverage_map_follows_the_winner(world, search, monkeypatch):
    fetched = []

    def lists(candidate, args, make_request, **k):
        fetched.append(sorted(s.site for s in candidate.sources))
        return [{"site": s.site, "url": s.url, "chapters": [] if s.site == "open2" else [{"chap": "1"}],
                 "context": object(), "handler": object(), "scraper": None, **({"locked": ["2"]} if s.site == "open" else {})} for s in candidate.sources]
    monkeypatch.setattr(cli, "_fetch_chapters_for_winner", lists)
    monkeypatch.setattr(cli, "_filter_and_rank_alt_sources", lambda sources, **k: list(sources))
    world.gate.clear()
    real = cli.search_all

    def then_open(*a, **k):
        try:
            return real(*a, **k)
        finally:
            threading.Timer(0.3, world.gate.set).start()
    monkeypatch.setattr(cli, "search_all", then_open)
    world.use(Site("open"), Site("open2"), Site("walled", check=True))
    got = records(search(search_stream=True, multi_source=True))
    assert fetched == [["open", "open2"], ["open", "walled"]], "a list that failed is not tried again"
    assert set(got[-1]["results"]["winner_chapter_map"]["merge_diagnostics"]) == {"open", "walled"}
    assert [r["results"]["winner_chapter_map"]["locked"] for r in got if "results" in r] == [{"open": ["2"]}] * 2


def test_a_novel_site_is_asked_again_and_the_others_are_not(world, search, monkeypatch):
    from novels.search import Hit
    from novels.sources import Check, Source

    class Novels(Source):
        keeps = frozenset()

        def __init__(self, site):
            self.site, self.asked = site, 0

        def search(self, query, net):
            self.asked += 1
            if self.site == "walled" and "walled.test" not in PASSED:
                cf_state.note_check("https://walled.test/s")
                raise Check("behind a check")
            return [Hit(site=self.site, url=f"https://{self.site}.test/n", title=QUERY)]

    a, b = Novels("open"), Novels("walled")
    monkeypatch.setattr("novels.search._probe", lambda *a: None)
    monkeypatch.setattr(cli, "novel_sources", lambda: [(Site("open"), a), (Site("walled"), b)])
    world.gate.clear()
    threading.Timer(0.5, world.gate.set).start()
    got = records(search(search_stream=True, search_kind="novels"))
    first, last = got[0]["results"], [r["results"] for r in got if "results" in r][-1]
    assert [h["site"] for h in first["novels"]] == ["open"] and first["novel_errors"][0]["kind"] == "check"
    assert {h["site"] for h in last["novels"]} == {"open", "walled"} and last["novel_errors"] == []
    assert (a.asked, b.asked) == (1, 2)
    assert all(h["why"].count("most chapters") <= 1 for h in last["novels"])


@pytest.fixture
def sent(monkeypatch):
    """The records that a streamed search has printed so far, [(waiting, results or None, more)]: a test
    waits for one with until(), not for a time in which it should have come."""
    out, real = [], cli._Records.send

    def send(self, waiting, results=None, more=""):
        real(self, waiting, results, more)
        out.append((waiting, results, more))
    monkeypatch.setattr(cli._Records, "send", send)
    return out


@pytest.fixture
def both(world, search, sent, monkeypatch):
    """both(*sources, comics=, **flags): the records of a streamed search for both kinds whose comic
    side runs `comics` first (novels_shown: until the novels are on screen); novels of an answered source
    are not read. comics_in: set when the comics are through."""
    monkeypatch.setattr("novels.search._probe", lambda *a: None)
    monkeypatch.setattr(check_feed, "LOOK_EVERY_S", 0.02)
    real = cli.search_all

    def go(*sources, comics, **flags):
        monkeypatch.setattr(cli, "novel_sources", lambda: [(Site(s.site), s) for s in sources])
        monkeypatch.setattr(cli, "search_all", lambda *a, **k: (comics(k["check_feed"]), real(*a, **k), go.comics_in.set())[1])
        return search(**{"search_stream": True, "search_kind": "both", **flags})
    go.novels_shown = lambda _feed: until(lambda: any(more == "work" for _w, _r, more in sent))
    go.comics_in = threading.Event()
    return go


def novel_source(site, *titles, check=False, bad=None):
    from novels.search import Hit
    from novels.sources import Check, Source

    class Novels(Source):
        keeps = frozenset()

        def search(self, query, net):
            if check and f"{site}.test" not in PASSED:
                cf_state.note_check(f"https://{site}.test/s")
                raise Check("behind a check")
            return [Hit(site=site, url=f"https://{site}.test/{t}", title=t, **(bad or {})) for t in titles]
    s = Novels()
    s.site = site
    return s


def test_the_novels_are_shown_while_the_comics_are_searched(world, both):
    world.use(Site("open"))
    got = records(both(novel_source("n", QUERY), comics=both.novels_shown))
    assert [r.get("more") for r in got] == ["work", None], "nothing is sent that says nothing new"
    first, last = (r["results"] for r in got)
    assert [h["site"] for h in first["novels"]] == ["n"] and first["pending"] == ["comics"] and first["candidates"] == []
    assert first["query"] == QUERY and "site_health" not in first and "tested_sites" not in first
    assert "pending" not in last and last["novels"] == first["novels"] and found_sites_json(last["candidates"]) == {"open"}


def test_that_no_novel_was_found_is_shown_early_too(world, both):
    world.use(Site("open"))
    first = records(both(novel_source("n"), comics=both.novels_shown))[0]
    assert first["more"] == "work" and first["results"]["novels"] == [] and first["results"]["novel_errors"] == []


def test_comics_that_are_in_first_wait_for_the_novels(world, both, monkeypatch):
    slow = novel_source("n", QUERY)
    ask = slow.search
    monkeypatch.setattr(slow, "search", lambda q, net: (both.comics_in.wait(30), time.sleep(0.3), ask(q, net))[2])
    world.use(Site("open"))
    (only,) = records(both(slow, comics=lambda _feed: None))
    assert "more" not in only and len(only["results"]["novels"]) == 1 and found_sites_json(only["results"]["candidates"]) == {"open"}


def test_only_a_streamed_search_for_both_is_shown_in_parts(world, both):
    world.use(Site("open"))
    whole = json.loads(both(novel_source("n", QUERY), comics=lambda _feed: time.sleep(0.3), search_stream=False))
    assert "pending" not in whole and len(whole["novels"]) == 1 and found_sites_json(whole["candidates"]) == {"open"}
    (only,) = records(both(novel_source("n", QUERY), comics=lambda _feed: None, search_kind="novels"))
    assert "more" not in only and "pending" not in only["results"]


def test_the_checks_of_novel_sites_go_on_beside_the_comics(world, both, sent):
    """The indicator moves while the comics are searched; what they bring joins after those."""
    world.use(Site("open"))
    world.gate.clear()

    def comics(feed):
        for state in ("passing", "found"):
            until(lambda: any(w["state"] == state for waiting, _r, more in sent if more == "work" for w in waiting))
            world.gate.set()
    got = records(both(novel_source("n", QUERY), novel_source("walled", QUERY, check=True), comics=comics))
    work = [r for r in got if r.get("more") == "work"]
    states = [w["state"] for r in work for w in r["waiting"]]
    assert "passing" in states and states[-1] == "found" and got.index(work[-1]) == len(work) - 1, "no work after the end"
    last = [r["results"] for r in got if "results" in r][-1]
    assert {h["site"] for h in last["novels"]} == {"n", "walled"} and got[-1]["waiting"] == [] and "more" not in got[-1]


def test_without_a_browser_the_parts_come_too(world, both, monkeypatch):
    monkeypatch.setattr(cli.check_feed, "for_search", lambda *a, **k: None)
    world.use(Site("open"))
    mark, whole = both(novel_source("n", QUERY), comics=both.novels_shown).split("\n", 1)
    assert json.loads(mark[1:])["more"] == "work" and found_sites_json(json.loads(whole)["candidates"]) == {"open"}


def test_the_indicator_goes_on_while_pages_are_compared(world, search, monkeypatch):
    world.use(Site("open"), Site("walled", check=True))
    world.gate.clear()
    monkeypatch.setattr(cli, "ImageQualityCache", lambda **_kw: types.SimpleNamespace(reload=lambda: None))
    phases = []

    def phase(*a, own_browsers, **k):
        phases.append(own_browsers)
        if own_browsers is None:
            threading.Timer(0.2, world.gate.set).start()
        else:
            time.sleep(1.3)
    monkeypatch.setattr(so, "_run_match_phase", phase)
    got = records(search(search_stream=True))
    assert phases == [None, {"walled"}]
    assert {"site": "walled", "label": "Walled", "state": "comparing"} in [w for r in got for w in r["waiting"]]
    assert found_sites_json([r for r in got if "results" in r][-1]["results"]["candidates"]) == {"open", "walled"}


def test_an_update_that_breaks_ends_the_search_loudly(world, search, monkeypatch):
    world.use(Site("open"), Site("walled", check=True))
    real = cli.search_all

    def breaks(*a, **k):
        try:
            return real(*a, **k)
        finally:
            def boom():
                raise ValueError("update")
            k["check_feed"].regroup = boom
    world.gate.clear()
    monkeypatch.setattr(cli, "search_all", lambda *a, **k: (breaks(*a, **k), world.gate.set())[0])
    with pytest.raises(ValueError, match="update"):
        search(search_stream=True)


def test_one_site_with_comics_and_novels_is_asked_for_both_again(world, search, monkeypatch):
    """The comic side passes the host while another novel site is still answering."""
    from novels.search import Hit
    from novels.sources import Check, Source

    class Novels(Source):
        keeps = frozenset()

        def __init__(self, site, delay=0.0):
            self.site, self.asked, self.delay = site, 0, delay

        def search(self, query, net):
            self.asked += 1
            time.sleep(self.delay)
            if self.site == "walled" and "walled.test" not in PASSED:
                cf_state.note_check("https://walled.test/n")
                raise Check("behind a check")
            return [Hit(site=self.site, url=f"https://{self.site}.test/n", title=QUERY)]

    novels = Novels("walled")
    walled = Site("walled", check=True)
    comics = walled.search

    def after_the_novels(*a, **k):  # else the pass can be there before they ask at all
        deadline = time.monotonic() + 10
        while not novels.asked and time.monotonic() < deadline:
            time.sleep(0.01)
        return comics(*a, **k)
    monkeypatch.setattr(walled, "search", after_the_novels)
    monkeypatch.setattr("novels.search._probe", lambda *a: None)
    monkeypatch.setattr(cli, "novel_sources", lambda: [(walled, novels), (Site("late"), Novels("late", 1.0))])
    world.use(Site("open"), walled)
    got = records(search(search_stream=True, search_kind="both"))
    last = [r["results"] for r in got if "results" in r][-1]
    assert {h["site"] for h in last["novels"]} == {"walled", "late"} and last["novel_errors"] == []
    assert found_sites_json(last["candidates"]) == {"open", "walled"} and novels.asked == 2


def test_a_block_behind_the_check_is_named_instead_of_it(world, search, monkeypatch):
    """The first results say "check"; the pass browser then meets the site's block page
    (kunmanga, 2026-12-23). The last results have to say that, for both kinds."""
    from novels.sources import Check, Source

    class Walled(Source):
        site = "walled"

        def search(self, query, net):
            cf_state.note_check("https://walled.test/n")
            raise Check("behind a check")

    def obtain(url, **_kw):
        world.gate.wait(10)
        cf_state.note(url, cf_state.REFUSED)
        return None

    real = cli.search_all
    world.gate.clear()

    def then_open(*a, **k):
        try:
            return real(*a, **k)
        finally:
            threading.Timer(0.3, world.gate.set).start()

    monkeypatch.setattr(cf_pass, "obtain", obtain)
    monkeypatch.setattr(cf_pass, "note_refused", lambda p, why: REFUSED.append(p.host))
    monkeypatch.setattr(cli, "search_all", then_open)
    monkeypatch.setattr("novels.search._probe", lambda *a: None)
    walled = Site("walled", check=True)
    monkeypatch.setattr(cli, "novel_sources", lambda: [(walled, Walled())])
    world.use(Site("open"), walled)
    # Without what is shown while the comics are searched: that knows nothing of their sites.
    results = [r["results"] for r in records(search(search_stream=True, search_kind="both")) if "results" in r and "more" not in r]

    def said(r):
        return [e["status"] for e in r["site_health"]], [e["kind"] for e in r["novel_errors"]]
    assert said(results[0]) == (["needs_check"], ["check"])
    assert said(results[-1]) == (["refused"], ["blocked"])


def test_a_block_behind_a_novel_sites_check_is_named_while_others_still_answer(monkeypatch):
    """The pass browser can be done before the last novel site has answered."""
    from novels.sources import Check, Source

    met = threading.Event()

    class Walled(Source):
        site = "walled"

        def search(self, query, net):
            cf_state.note_check("https://walled.test/n")
            raise Check("behind a check")

    class Slow(Source):
        site = "slow"

        def search(self, query, net):
            assert met.wait(5)
            time.sleep(0.2)
            return []

    def obtain(url, **_kw):
        cf_state.note(url, cf_state.REFUSED, by_browser=True)
        met.set()

    monkeypatch.setattr(cf_pass, "obtain", obtain)
    monkeypatch.setattr(cf_pass, "note_refused", lambda p, why: REFUSED.append(p.host))
    monkeypatch.setattr(cf_pass, "needs_person", lambda url: False)
    monkeypatch.setattr(cli, "novel_sources", lambda: [(Site("walled"), Walled()), (Site("slow"), Slow())])
    novels = cli._NovelSearch(QUERY, types.SimpleNamespace(disable_sites=""), lambda h: None, None, 6.0,
                              check_feed.CheckFeed(), None)
    novels.run()
    assert [(e["site"], e["kind"]) for e in novels.payload()["novel_errors"]] == [("walled", "blocked")]


def test_a_block_met_while_the_search_still_runs_is_in_its_results(world, monkeypatch):
    monkeypatch.setattr(cf_pass, "obtain", lambda url, **_kw: cf_state.note(url, cf_state.REFUSED))
    said: list = []
    world.use(Site("open", delay=0.6), Site("walled", check=True))
    feed, diag = check_feed.CheckFeed(said.append), {}
    run(feed, diag)
    assert status_of(diag) == {"walled": "refused"} and not feed.sites()
    assert not [s for s in said if "Error" in s], said


@pytest.mark.parametrize("kind,status", [("rate_limited", "rate_limited"), ("refused", "down")])
def test_a_site_still_waiting_out_a_rate_limit_is_not_down(world, monkeypatch, kind, status):
    """sites/hardening.py pauses longer than the search waits for a site."""
    done = threading.Event()

    class Waits(Site):
        def search(self, *a, **k):
            cf_state.note("https://slow.test/s", kind)
            done.wait(10)
            return []

    monkeypatch.setattr(so, "_FANOUT_DEADLINE_S", 0.3)
    world.use(Site("open"), Waits("slow"))
    diag: dict = {}
    try:
        run(None, diag)
        assert status_of(diag) == {"slow": status}
        assert ("slow" in diag["tested_sites"]) is (status == "down")
    finally:
        done.set()


def test_a_refusal_from_one_of_two_addresses_is_not_the_sites_answer(world):
    class Two(Site):
        def search(self, *a, **k):
            cf_state.note("https://a.test/s", cf_state.REFUSED)
            cf_state.note_passed("https://b.test/s")
            return []

    world.use(Site("open"), Two("two", hosts=("a.test", "b.test")))
    diag: dict = {}
    run(None, diag)
    assert status_of(diag) == {} and "two" in diag["tested_sites"]


def test_nor_is_it_in_the_second_search_with_a_pass_for_that_address(world):
    class Two(Site):
        def search(self, *a, **k):
            self.searches += 1
            if self.searches == 1:
                for host in self.domains:
                    cf_state.note_check(f"https://{host}/s")
                return []
            cf_state.note("https://a.test/s", cf_state.REFUSED)
            cf_state.note_passed("https://b.test/s")
            return []

    two = Two("two", hosts=("a.test", "b.test"))
    world.use(Site("open"), two)
    feed, diag = check_feed.CheckFeed(), {}
    run(feed, diag)
    until(lambda: two.searches == 2 and not feed.sites())
    assert status_of(diag) == {} and "two" in diag["tested_sites"]


# -- a person passes the check (the app's button, another process) ------------------------


@pytest.fixture
def desk(world, monkeypatch):
    """No hidden pass gets through anywhere; click(host) is a person who does."""
    d = types.SimpleNamespace(store={}, hopeless=set(), open=set())

    def obtain(url, *, rejected=None, may_ask=False, quiet=False):
        world.asked.append(url)
        host = cf_state._host(url)
        if host not in d.store:
            cf_state.note_check(url)
        return d.store.get(host)

    def click(host, accepted=True):
        if accepted:
            PASSED.add(host)
        d.store[host] = cf_pass.Pass(host, [{"name": "cf_clearance", "value": "by hand"}], "UA", time.time(), "window")
    d.click = click
    monkeypatch.setattr(cf_pass, "obtain", obtain)
    monkeypatch.setattr(cf_pass, "stored", lambda url: d.store.get(cf_state._host(url)))
    monkeypatch.setattr(cf_pass, "person_may_pass", lambda url: cf_state._host(url) not in d.hopeless)
    monkeypatch.setattr(cf_pass, "being_passed", lambda url: cf_state._host(url) in d.open)
    monkeypatch.setattr(check_feed, "LOOK_EVERY_S", 0.02)
    return d


def states(feed):
    return {r["site"]: r["state"] for r in feed.sites()}


def test_a_site_waits_for_a_person_and_joins_after_the_pass(world, desk):
    world.use(Site("open"), Site("walled", check=True))
    feed, diag = check_feed.CheckFeed(person=True), {}
    run(feed, diag)
    until(lambda: states(feed) == {"walled": "person"})
    assert not feed.look() and not feed.earning() and status_of(diag) == {"walled": "needs_check"}
    desk.click("walled.test")
    assert feed.look()
    until(lambda: feed.found("comic"))
    assert found_sites(feed.regroup()) == {"open", "walled"} and status_of(diag) == {} and REFUSED == []


def test_a_site_that_refuses_a_persons_pass_is_not_shown_again(world, desk):
    world.use(Site("open"), Site("walled", check=True))
    feed, diag = check_feed.CheckFeed(person=True), {}
    run(feed, diag)
    until(lambda: states(feed) == {"walled": "person"})
    desk.click("walled.test", accepted=False)
    feed.look()
    until(lambda: not feed.sites())
    assert REFUSED == ["walled.test"] and status_of(diag) == {"walled": "needs_check"}


def test_only_a_listening_search_keeps_a_site_for_a_person(world, desk):
    world.use(Site("open"), Site("walled", check=True), Site("own", check=True, own_browser=True))
    feed = check_feed.CheckFeed()
    run(feed)
    until(lambda: not feed.sites())


def test_a_site_with_its_own_browser_goes_straight_to_the_person(world, desk, monkeypatch):
    released = []
    monkeypatch.setattr(so, "release_own_browsers", lambda: released.append(1))
    world.use(Site("open"), Site("own", titles=(), check=True, own_browser=True))
    feed = check_feed.CheckFeed(person=True)
    run(feed)
    assert states(feed) == {"own": "person"} and world.asked == []
    desk.click("own.test")
    feed.look()
    until(lambda: not feed.sites())
    assert released == [1], "it brought nothing, so nobody else lets go of its profile"


def test_a_check_nobody_can_pass_is_not_waited_for(world, desk):
    desk.hopeless.add("walled.test")
    world.use(Site("open"), Site("walled", check=True), Site("later", check=True))
    feed = check_feed.CheckFeed(person=True)
    run(feed)
    until(lambda: states(feed) == {"later": "person"})
    desk.hopeless.add("later.test")  # the window found out that passing changes nothing
    assert feed.look() and not feed.sites()


def waiting_feed(*sites):
    feed = check_feed.CheckFeed(person=True)
    for site in sites:
        cf_state.note_check(f"https://{site}.test/")
        assert feed.offer("comic", site, site, [f"https://{site}.test/"], lambda page: True, quiet=False)
    return feed


def test_listening_ends_after_its_own_time_and_not_while_a_window_is_open(desk):
    feed = waiting_feed("a")
    desk.open.add("a.test")
    threading.Timer(0.4, desk.open.clear).start()
    t0 = time.monotonic()
    real, check_feed_wait = feed.wait, []
    feed.wait = lambda s: check_feed_wait.append(s) or real(min(s, 0.05))
    threading.Timer(5.2, lambda: None)
    check_feed.drain(feed, lambda found: None, 60, person_s=0.1)
    assert 0.4 < time.monotonic() - t0 < 8 and not feed.sites()


def test_a_pass_starts_both_times_again(desk):
    feed = waiting_feed("a", "b")
    taken = []

    def on_change(found):
        if found:
            taken.extend(feed.take("comic"))
            feed.finish("comic")
    threading.Timer(0.3, lambda: desk.click("a.test")).start()
    threading.Timer(0.7, lambda: desk.click("b.test")).start()
    check_feed.drain(feed, on_change, 0.05, gather_s=0.02, person_s=0.6)
    assert taken == ["a", "b"]


def test_hidden_work_that_hangs_does_not_end_the_listening(desk, monkeypatch):
    feed = waiting_feed("a")
    hang = threading.Event()
    feed.offer("comic", "stuck", "stuck", ["https://stuck.test/"], lambda page: hang.wait(5))
    desk.store["stuck.test"] = cf_pass.Pass("stuck.test", [], "UA", 0, "webview")
    seen = []
    check_feed.drain(feed, lambda found: seen.append(set(states(feed))), 0.1, person_s=0.5)
    hang.set()
    assert {"a", "stuck"} in seen and {"a"} in seen


def test_the_button_gets_a_page_only_where_passing_can_help(world, desk, search, monkeypatch):
    monkeypatch.setattr(cli, "_PERSON_LIMIT_S", 0.3)
    monkeypatch.setattr(cli, "get_handler_by_name", lambda n: next((s for s in sites_in_use if s.name == n), None))
    sites_in_use = [Site("open"), Site("walled", check=True), Site("closed", check=True)]
    desk.hopeless.add("closed.test")
    world.use(*sites_in_use)
    got = records(search(search_stream=True))
    health = {e["site"]: e.get("page") for e in [r["results"] for r in got if "results" in r][-1]["site_health"]}
    assert health == {"walled": f"https://walled.test/search/{QUERY}", "closed": None}
    assert {"site": "walled", "label": "Walled", "state": "person"} in [w for r in got for w in r["waiting"]]
    assert got[-1]["waiting"] == []


def test_a_novel_site_that_refuses_a_persons_pass_is_reported(world, desk, monkeypatch):
    from novels.sources import Check, Source

    class Walled(Source):
        site = "walled"

        def search(self, query, net):
            cf_state.note_check("https://walled.test/n")
            raise Check("behind a check")

    monkeypatch.setattr("novels.search._probe", lambda *a: None)
    monkeypatch.setattr(cli, "novel_sources", lambda: [(Site("walled"), Walled())])
    feed = check_feed.CheckFeed(person=True)
    novels = cli._NovelSearch(QUERY, types.SimpleNamespace(disable_sites=""), lambda h: None, None, 6.0, feed, None)
    novels.run()
    until(lambda: states(feed) == {"walled": "person"})
    assert novels.payload()["novel_errors"][0]["page"] == "https://walled.test/n"
    desk.click("walled.test")
    feed.look()
    until(lambda: feed.found("novel"))
    novels.update()
    assert REFUSED == ["walled.test"] and not feed.sites()


def test_a_pass_is_not_blamed_for_another_hosts_check(world, desk):
    """A site with two checked hosts: the first was passed, the second still shows its own."""
    feed = check_feed.CheckFeed(person=True)
    cf_state.note_check("https://two.test/n")
    cf_state.note_check("https://new.test/n")  # where moved.test leads
    for host in ("one.test", "two.test", "moved.test"):
        feed._sites[("novel", host)] = {"site": host, "label": host, "state": check_feed.COMPARING, "pages": [f"https://{host}/"],
                                        "pass": cf_pass.Pass(host, [], "", 0.0, "quiet", fresh=True, answered="new.test" if host == "moved.test" else "")}
    feed.finish("novel")
    for _ in range(2):  # reported once
        for host in ("one.test", "two.test", "moved.test", "never.test"):
            feed.refuse("novel", host)
    assert REFUSED == ["two.test", "moved.test"] and not feed.sites()


def test_a_pass_that_is_refused_after_the_search_gave_up_on_the_site_is_reported(world, desk, monkeypatch):
    from novels.sources import Check, Source

    slow = threading.Event()

    class Walled(Source):
        site, asked = "walled", 0

        def search(self, query, net):
            Walled.asked += 1
            if Walled.asked > 1:
                assert slow.wait(10)
            cf_state.note_check("https://walled.test/n")
            raise Check("behind a check")

    monkeypatch.setattr("novels.search._probe", lambda *a: None)
    monkeypatch.setattr(cli, "novel_sources", lambda: [(Site("walled"), Walled())])
    feed = check_feed.CheckFeed(person=True)
    novels = cli._NovelSearch(QUERY, types.SimpleNamespace(disable_sites=""), lambda h: None, None, 0.5, feed, None)
    novels.run()
    until(lambda: states(feed) == {"walled": "person"})
    desk.click("walled.test")
    feed.look()
    until(lambda: feed.found("novel"))
    novels.update()
    assert REFUSED == [] and novels.payload()["novel_errors"][0]["kind"] == "slow"
    feed.close()
    slow.set()
    until(lambda: REFUSED == ["walled.test"])


def test_auto_pick_searches_no_novels_beside_the_comics(world, monkeypatch):
    """It takes a comic, and the novel requests would go on into its download."""
    world.use(Site("open"))
    monkeypatch.setattr(cli, "_NovelSearch", lambda *a, **k: pytest.fail("novels were searched"))
    args = types.SimpleNamespace(search=QUERY, auto_pick=True, search_kind="both", disable_sites="")
    assert cli.run_search_mode(args, None) == "https://open.test/0"


def test_a_site_with_nothing_but_locked_chapters_stays_on_the_map(world, search, monkeypatch):
    monkeypatch.setattr(cli, "_fetch_chapters_for_winner", lambda candidate, *a, **k: [
        {"site": s.site, "url": s.url, "chapters": [] if s.site == "open2" else [{"chap": "1"}], "locked": ["9"] if s.site == "open2" else [],
         "context": object(), "handler": object(), "scraper": None} for s in candidate.sources])
    monkeypatch.setattr(cli, "_filter_and_rank_alt_sources", lambda sources, **k: list(sources))
    world.gate.clear()
    real = cli.search_all

    def then_open(*a, **k):
        try:
            return real(*a, **k)
        finally:
            threading.Timer(0.3, world.gate.set).start()
    monkeypatch.setattr(cli, "search_all", then_open)
    world.use(Site("open"), Site("open2"), Site("walled", check=True))
    maps = [r["results"]["winner_chapter_map"] for r in records(search(search_stream=True, multi_source=True)) if "results" in r]
    assert len(maps) == 2 and [m["locked"] for m in maps] == [{"open2": ["9"]}] * 2
