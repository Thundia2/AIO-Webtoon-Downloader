"""A novel search over several rounds (novels/search.py Search): sites get past their browser
check, or answer late, after the first result was shown. The view has to be the one that a single
search would have shown with all of it there, and nothing is asked twice.
With the feed and the command line: aio_search_cli.py _NovelSearch at the end, tests/test_check_feed.py."""
from __future__ import annotations

import itertools
import json
import threading
import time
import types

import pytest

import aio_search_cli as cli
from novels import search as S
from novels.sources import Check, Net, SourceError
from sites import cf_pass, cf_state, check_feed
from tests.test_novel_names import KING, OTHER, STORY, Asked, Names, found, prose
from tests.test_novel_search import hit
from works import resolve
from works.model import NOVEL, Resolution, Work

MANY = Work("db", "1", NOVEL, ("The Moth King",), tuple(f"Name {n}" for n in range(9)))


class Walled(Asked):
    """`walls`: at which of its requests (0 the query, then the names) a check stands, unless the Net
    is a pass. `queries`: how often it was asked for the query."""

    def __init__(self, site, *hits, walls=(), **kw):
        super().__init__(site, *hits, **kw)
        self.walls, self.queries, self.requests, self.now, self.nets = set(walls), 0, 0, 0, []

    def _request(self, net):
        self.now += 1
        self.nets.append(net)
        assert self.now == 1, "one request at a time"
        try:
            n, self.requests = self.requests, self.requests + 1
            if n in self.walls and net != "pass":
                raise Check("behind a check")
        finally:
            self.now -= 1

    def search(self, query, net):
        self.queries += 1
        self._request(net)
        return super().search(query, net)

    def again(self, name, net):
        self._request(net)
        return super().again(name, net)


def begin(*sites, res=None, timeout=5, **kw):
    names = Names(res) if res else None
    return S.Search("moth king", [(s, "plain") for s in sites], timeout, names, **kw)


def shown(hits):
    return [(h["site"], h["title"], h["story"], h["suggested"], tuple(h["why"]), h.get("work")) for h in hits]


@pytest.fixture(autouse=True)
def no_reading(monkeypatch, request):
    if "read" not in request.node.name:
        monkeypatch.setattr(S, "PROBE_STORIES", 0)


def world(walls=(0,)):
    return [Walled("a", hit("a", "Moth King", 9), hit("a", "Moth King: Lamps", 3), walls=walls),
            Walled("b", walls=walls, by={"蛾の王": [hit("b", "蛾の王", 300)]}),
            Walled("c", hit("c", "Lamp Lord", 90, alt_titles=["Ga no Ou"]), walls=walls),
            Walled("d", hit("d", "Lamp Lord", 80), walls=walls, by={"蛾の王": [hit("d", "King of Moths", 8)]})]


@pytest.mark.parametrize("res", [found(KING), None, Resolution("moth king", NOVEL)])
def test_in_whatever_order_sites_pass_the_end_is_that_of_one_search(res):
    whole = shown(begin(*world(walls=()), res=res).round())
    for order in itertools.permutations("abcd"):
        sites = world()
        s = begin(*sites, res=res)
        assert s.round() == [] and [e["kind"] for e in s.errors()] == ["check"] * 4
        for site in order:
            hits = s.round({site: "pass"})
        assert shown(hits) == whole and s.errors() == []
        assert [x.queries for x in sites] == [2] * 4, "the walled one and the one that counted"
        assert all(len(x.names) == len(set(x.names)) for x in sites)


def test_what_another_name_found_stays_and_is_not_asked_for_again():
    a, b = Walled("a", hit("a", "Moth King", 9), walls=[0]), Walled("b", by={"Ga no Ou": [hit("b", "Ga no Ou", 300)]})
    s = begin(a, b, res=found(KING))
    assert [h["title"] for h in s.round()] == ["Ga no Ou"]
    hits = s.round({"a": "pass"})
    assert [(h["title"], h["story"]) for h in hits] == [("Moth King", 1), ("Ga no Ou", 1)]
    assert all(h["why"].count("most chapters") <= 1 for h in hits)
    assert b.names == ["蛾の王", "Ga no Ou"] and b.queries == 1


def test_a_check_at_another_name_goes_on_there():
    told = []
    a = Walled("a", hit("a", "Moth Kingdom", 9), walls=[2], by={"King of Moths": [hit("a", "King of Moths", 9)]})
    s = begin(a, res=found(KING), on_check=lambda source: told.append(source.site))
    assert [h["title"] for h in s.round()] == ["Moth Kingdom"], "its first answer stands"
    assert [(e["kind"], e["answered"]) for e in s.errors()] == [("check", True)] and told == ["a"]
    assert [h["title"] for h in s.round({"a": "pass"})] == ["King of Moths", "Moth Kingdom"]
    assert s.errors() == [] and a.queries == 1 and a.names == ["蛾の王", "Ga no Ou", "King of Moths"]
    assert a.nets == ["plain"] * 3 + ["pass"] * 2, "the pass is in the new session"


@pytest.mark.parametrize("walls, refused", [([0, 1], True), ([0, 2], False)])
def test_a_pass_is_refused_only_if_nothing_was_answered_with_it(walls, refused):
    a = Walled("a", walls=walls)
    s = begin(a, res=found(KING))
    s.round()
    s.round({"a": "worthless"})
    assert s.refused("a") is refused and [bool(e.get("answered")) for e in s.errors()] == [not refused]


def test_a_site_gets_no_more_names_than_in_one_round():
    a, b = Walled("a", walls=[2]), Walled("b", walls=[0])
    s = begin(a, b, res=found(MANY))
    s.round()
    for _n in range(3):
        s.round({"a": "pass", "b": "pass"})
    assert (len(a.names), len(b.names)) == (S.NAMES, S.NAMES)


def test_only_the_sites_that_passed_are_asked_in_a_later_round(monkeypatch):
    """Not those whose names time ran out for: whether they are would hang on who answers first."""
    a, b = Walled("a"), Walled("b", hit("b", "Moth King", 1), walls=[0])
    s = begin(a, b, res=found(MANY))
    # Over before the round begins: with -1 the time ends only once its main thread wakes from the
    # last first answer, and `a` can be quicker.
    monkeypatch.setattr(S, "NAMES_SECONDS", -1000.0)
    s.round()
    assert a.names == []
    monkeypatch.setattr(S, "NAMES_SECONDS", 12.0)
    s.round({"b": "pass"})
    assert a.names == [] and a.requests == 1


def test_a_failure_at_a_name_ends_the_names_and_keeps_the_answer():
    a = Walled("a", hit("a", "Moth Kingdom", 9), by={"蛾の王": SourceError("busy")})
    s = begin(a, Walled("b", walls=[0]), res=found(KING))
    s.round()
    assert [h["title"] for h in s.round({"b": "pass"})] == ["Moth Kingdom"] and a.names == ["蛾の王"] and s.errors() == []


def test_a_whole_list_at_hand_answers_in_a_later_round():
    a = Walled("a", walls=[0], whole=True, by={"King of Moths": [hit("a", "King of Moths", 9)]})
    s = begin(a, res=found(KING))
    s.round()
    assert [h["title"] for h in s.round({"a": "pass"})] == ["King of Moths"] and len(a.names) == 3


@pytest.mark.parametrize("res", [found(KING), None])
def test_a_late_answer_is_in_the_next_round(res):
    go, done = threading.Event(), threading.Event()

    class Late(Walled):
        def search(self, query, net):
            assert go.wait(10)
            threading.Timer(0.2, done.set).start()
            return super().search(query, net)
    a, b = Late("a", hit("a", "Moth King", 9)), Walled("b", hit("b", "Moth King", 3), walls=[0])
    s = begin(a, b, res=res, timeout=0.3)
    assert s.round() == [] and [e["kind"] for e in s.errors()] == ["slow", "check"]
    go.set()
    assert done.wait(10)
    assert [e["kind"] for e in s.errors()] == ["slow", "check"], "not said to be there before it is shown"
    assert [h["site"] for h in s.round({"b": "pass"})] == ["a", "b"] and s.errors() == [] and a.queries == 1


def test_a_check_after_the_deadline_is_one_to_pass():
    go, told = threading.Event(), threading.Event()

    class Late(Walled):
        def search(self, query, net):
            assert go.wait(10)
            return super().search(query, net)
    s = begin(Late("a", walls=[0]), timeout=0.1, on_check=lambda source: told.set())
    s.round()
    assert [e["kind"] for e in s.errors()] == ["slow"]
    go.set()
    assert told.wait(10) and [(e["kind"], "answered" in e) for e in s.errors()] == [("check", False)]


def test_a_site_that_hangs_is_waited_for_once():
    hold = threading.Event()

    class Stuck(Walled):
        def search(self, query, net):
            self.queries += 1
            hold.wait(20)
            return []
    a, b = Stuck("a"), Walled("b", walls=[0], by={"蛾の王": [hit("b", "蛾の王", 9)]})
    s = begin(a, b, res=found(KING), timeout=4.0)
    try:
        s.round()
        began = time.monotonic()
        assert [h["title"] for h in s.round({"b": "pass"})] == ["蛾の王"]
        assert time.monotonic() - began < S.NAMES_WAIT - 0.5 and a.queries == 1, "neither for the query nor for which names it knows"
    finally:
        hold.set()


def test_what_was_read_is_not_read_again():
    a = Walled("a", hit("a", "Moth King", 3), books={"Moth King": [prose(STORY)] * 3})
    b = Walled("b", hit("b", "Ga no Ou", 2), books={"Ga no Ou": [prose(STORY)] * 2})
    c = Walled("c", hit("c", "King of Moths", 1), books={"King of Moths": [prose(OTHER)]}, walls=[0])
    d = Walled("d", hit("d", "蛾の王", 1), books={"蛾の王": [SourceError("busy")]})
    s = begin(a, b, c, d, res=found(KING))
    first = {h["site"]: (h["probe"], h.get("textcheck")) for h in s.round()}
    asked = list(a.asked), list(b.asked)
    second = {h["site"]: (h["probe"], h.get("textcheck")) for h in s.round({"c": "pass"})}
    assert (a.asked, b.asked) == asked and {k: second[k] for k in "ab"} == {k: first[k] for k in "ab"}
    assert first["b"][1] == {"verdict": "same", "with": "a"} and second["c"][1] == {"verdict": "different", "with": "a"}
    assert d.asked == ["series 蛾の王", "units", "text 1", "text 1"], "only what gave no answer is asked again"


def test_what_was_read_is_shown_while_the_site_hangs(monkeypatch):
    """Its thread of the first round still holds it: nothing to ask, so nothing to wait for."""
    monkeypatch.setattr(S, "PROBE_SECONDS", 20.0)
    a, b = Walled("a", hit("a", "Moth King", 1), books={"Moth King": [prose(STORY)]}), Walled("b", walls=[0])
    s = begin(a, b)
    first = s.round()
    s._asked[0].busy.acquire()
    began = time.monotonic()
    assert s.round({"b": "pass"}) == first and first[0]["probe"]["sampled"] == 1 and time.monotonic() - began < 10


# -- when it breaks, and in time ------------------------------------------------------------------

def _cli(monkeypatch, *sites, timeout=5):
    monkeypatch.setattr(cli, "novel_sources", lambda: [(types.SimpleNamespace(name=s.site), s) for s in sites])
    return cli._NovelSearch("moth king", types.SimpleNamespace(disable_sites=None, blog_search=False), lambda h: None, None, timeout, None, None)


@pytest.mark.parametrize("bad", [{"title": None}, {"url": 5}, {"count": "12"}, {"locked": [1]}])
def test_an_answer_that_cannot_be_read_costs_only_its_site(bad, res=found(KING)):
    """Also with a look-up, for which every site's answer is compared with the others'."""
    class Changed(Walled):
        def search(self, query, net):
            return [hit("c", "Moth King", 3), S.Hit(**{"site": "c", "url": "u", "title": "Moth King", **bad})]

        def again(self, name, net):
            raise AssertionError("it has said nothing")
    for names in (None, res):
        s = begin(Walled("a", hit("a", "Moth King", 9)), Changed("c"), Walled("b", by={"Ga no Ou": [hit("b", "Ga no Ou", 1)]}), res=names)
        assert {h["site"] for h in s.round()} == ({"a", "b"} if names else {"a"})
        (e,) = s.errors()
        assert (e["site"], e["kind"]) == ("c", "changed") and next(iter(bad)) in e["message"]


def test_a_name_whose_answer_cannot_be_read_keeps_the_first_answer():
    class Changed(Walled):
        def again(self, name, net):
            return [S.Hit(site="b", url="u", title=None)]
    s = begin(Walled("a", hit("a", "Moth King", 9)), Changed("b", hit("b", "Lamp Lord", 5)), res=found(KING))
    assert {h["site"] for h in s.round()} == {"a", "b"} and s.errors() == []


def test_what_only_describes_a_novel_may_be_missing():
    h = S.Hit("a", "u", "T", count=12.0, locked=None, alt_titles=None, authors=["A", None], cover={}, year="2020", description=None)
    assert (h.count, h.locked, h.alt_titles, h.authors, h.cover, h.year, h.description) == (12, 0, [], ["A"], None, None, "")


def test_a_search_that_broke_says_so_and_is_tried_once_more(monkeypatch, capsys):
    real, broken = S._arrange, [True]

    def arrange(*a, **k):
        if broken[0]:
            raise KeyError("x")
        return real(*a, **k)
    monkeypatch.setattr(S, "_arrange", arrange)
    n = _cli(monkeypatch, Walled("a", hit("a", "Moth King", 9)), Walled("b"))
    n.run()
    (e,) = n.payload()["novel_errors"]
    assert (e["kind"], e["site"], e["message"]) == ("crashed", "", "KeyError: 'x'"), "and no site is called slow"
    assert "[!] The novel search failed: KeyError" in capsys.readouterr().err
    n.update()
    assert [e["kind"] for e in n.payload()["novel_errors"]] == ["crashed"] and n.payload()["novels"] == []
    broken[0] = False
    n.update()
    assert n.payload()["novel_errors"] == [] and [h["site"] for h in n.payload()["novels"]] == ["a"]


def test_a_search_that_breaks_before_it_asks_anyone_says_so(monkeypatch):
    n = _cli(monkeypatch, Walled("a"))
    monkeypatch.setattr(cli, "novel_sources", lambda: 1 / 0)
    n.run()
    n.update()
    assert [e["kind"] for e in n.payload()["novel_errors"]] == ["crashed"]


def test_a_late_answer_of_nothing_is_an_answer():
    done = threading.Event()

    class Late(Asked):
        def search(self, query, net):
            assert done.wait(10)
            return []
    s = begin(Late("late"), Walled("b"), timeout=0.2)
    s.round()
    assert [e["kind"] for e in s.errors()] == ["slow"]
    done.set()
    assert s._asked[0].first.wait(10) and not s.late() and s.errors() == []


def test_rows_stay_when_the_chapters_cannot_be_checked(monkeypatch, capsys):
    monkeypatch.setattr(S, "_probe", lambda *a: 1 / 0)
    s = begin(Walled("a", hit("a", "Moth King", 9)))
    assert [(h["site"], h["suggested"]) for h in s.round()] == [("a", True)] and s.errors() == []
    assert "could not be checked: ZeroDivisionError" in capsys.readouterr().err


def test_each_step_of_a_search_has_its_own_time_read(monkeypatch):
    """What Net.left says at each request: the query's time, the names', then the chapters'. A query that
    used up its own leaves the others theirs."""
    monkeypatch.setattr(S, "NAMES_SECONDS", 40.0)
    monkeypatch.setattr(S, "PROBE_SECONDS", 90.0)
    left = {"query": [], "name": [], "chapters": []}

    class Timed(Asked):
        def search(self, query, net):
            left["query"].append(net.left())
            time.sleep(0.2)
            return super().search(query, net)

        def again(self, name, net):
            left["name"].append(net.left())
            return super().again(name, net)

        def series(self, url, net):
            left["chapters"].append(net.left())
            return super().series(url, net)
    a = Timed("a", hit("a", "Moth King", 1), books={"Moth King": [prose(STORY)]})
    b = Timed("b", by={"Ga no Ou": [hit("b", "Ga no Ou", 1)]})
    S.Search("moth king", [(s, Net(lambda url: None)) for s in (a, b)], 10, Names(found(KING))).round()
    near = lambda x, want: want - 5 < x <= want  # noqa: E731
    assert len(left["query"]) == 2 and all(near(x, 10) for x in left["query"])
    assert left["name"] and all(near(x, 50) or near(x, 40) for x in left["name"])
    assert left["chapters"] and all(near(x, 90) for x in left["chapters"])


# -- with the feed ------------------------------------------------------------------------------

def test_a_site_passes_its_check_during_a_search_with_a_look_up(tmp_path, monkeypatch):
    """From the command line's side: every payload has the names, the check its page until it is
    passed, the look-up is asked once, and the pass counts."""
    f = tmp_path / "db.json"
    f.write_text(json.dumps({"search": {"moth king": [{"id": "n", "kind": "novel", "main": ["Moth King", "Ga no Ou"]}]}}), encoding="utf-8")
    monkeypatch.setenv("AIO_NAMES_SOURCES", f"fixture:{f}")
    passed, refused, looks, sessions = set(), [], [], []

    class OnTheWeb(Walled):
        def _request(self, net):
            self.requests += 1
            if self.walls and "b.test" not in passed:
                cf_state.note_check("https://b.test/n")
                raise Check("behind a check")
    a, b = OnTheWeb("a", hit("a", "Moth King", 9)), OnTheWeb("b", walls=[0], by={"Ga no Ou": [hit("b", "Ga no Ou", 300)]})
    handlers = {x: types.SimpleNamespace(name=f"{x}-site", domains=(f"{x}.test",), OWN_BROWSER=False) for x in "ab"}
    monkeypatch.setattr(cli, "novel_sources", lambda: [(handlers["a"], a), (handlers["b"], b)])
    monkeypatch.setattr(cf_pass, "stored", lambda url: object() if "b.test" in url and passed else None)
    monkeypatch.setattr(cf_pass, "person_may_pass", lambda url: True)
    monkeypatch.setattr(cf_pass, "note_refused", lambda p, why: refused.append(p))
    monkeypatch.setattr(cf_pass, "obtain", lambda url, **kw: types.SimpleNamespace(fresh=True, host="b.test") if passed else None)
    monkeypatch.setattr(cf_pass, "last_failure", lambda url: "no")
    monkeypatch.setattr(cf_pass, "needs_person", lambda url: True)
    real = resolve.Resolver.ask
    monkeypatch.setattr(resolve.Resolver, "ask", lambda *x: looks.append(1) or real(*x))
    feed = check_feed.CheckFeed(person=True)
    args = types.SimpleNamespace(disable_sites=None, blog_search=False, names_lookup=True, names_max_age_hours=24.0)
    novels = cli._NovelSearch("moth king", args, lambda h: sessions.append(h.name), None, 5, feed, cli._names_of(args))

    def until(what):
        end = time.monotonic() + 10
        while not what():
            assert time.monotonic() < end
            time.sleep(0.01)
    novels.run()
    until(lambda: feed.pages_for_person())
    first = novels.payload()
    assert [h["title"] for h in first["novels"]] == ["Moth King"] and first["names"]["works"][0]["id"] == "fixture:n"
    assert [(e["kind"], e["page"]) for e in first["novel_errors"]] == [("check", "https://b.test/n")]
    passed.add("b.test")
    feed.look()
    until(lambda: feed.found("novel"))
    novels.update()
    last = novels.payload()
    assert [(h["title"], h["work"], h["story"]) for h in last["novels"]] == [("Moth King", "fixture:n", 1), ("Ga no Ou", "fixture:n", 1)]
    assert last["names"] == first["names"] and last["novel_errors"] == [] and looks == [1] and refused == []
    assert sessions == ["a-site", "b-site", "b-site"], "a new session for the passed site only"
    assert a.requests == 1 and feed.sites() == []


def test_the_button_stays_while_the_feed_listens(monkeypatch):
    """The comic side can get an ordinary answer from the host meanwhile."""
    handler = types.SimpleNamespace(name="a", domains=("a.test",), OWN_BROWSER=False)
    n = cli._NovelSearch("x", None, None, None, 5, None, None)
    n._handlers = {"a": handler}
    n._search = types.SimpleNamespace(errors=lambda: [{"site": "a", "kind": "check"}])
    monkeypatch.setattr(cf_pass, "person_may_pass", lambda url: True)
    cf_state.note_check("https://a.test/n")
    n._on_check(types.SimpleNamespace(site="a"))
    before = n.payload()
    cf_state.note_passed("a.test")
    assert before["novel_errors"][0]["page"] and before["novel_errors"][0]["at"] > 1e12 and n.payload() == before


@pytest.mark.parametrize("answered, kinds", [(True, []), (False, ["blocked"])])
def test_a_block_behind_a_check_at_another_name_is_no_news(monkeypatch, answered, kinds):
    n = cli._NovelSearch("x", None, None, None, 5, None, None)
    n._handlers = {"a": types.SimpleNamespace(name="a", domains=("a.test",))}
    n._search = types.SimpleNamespace(errors=lambda: [{"site": "a", "kind": "check", **({"answered": True} if answered else {})}])
    monkeypatch.setattr(cf_state, "unread", lambda h: types.SimpleNamespace(kind=cf_state.REFUSED))
    n._gave_up("a", n._handlers["a"])
    assert [e["kind"] for e in n.payload()["novel_errors"]] == kinds
