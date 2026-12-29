"""Novel search with a title look-up: works/join.py (which series a result belongs to), what
novels/search.py does with it, novels/sametext.py, and the way from the setting to the engine.
Every series here is made up. The rules on recorded answers: tools/_test_join_*.py (local)."""
from __future__ import annotations

import itertools
import json
import threading
import time
import types

import pytest

from novels import sametext
from novels import search as S
from novels.sources import LIGHT, Edition, SourceError
from novels.titles import is_fan_tag, name_key
from tests.test_novel_search import RICH, Site, hit, page, rows
from works.join import Item, Join
from works.model import NOVEL, Resolution, Work

KING = Work("db", "1", NOVEL, ("The Moth King", "蛾の王", "Ga no Ou"), ("King of Moths",), ("Aoi Tanaka",), 2010, rank=10)
REMAKE = Work("db", "2", NOVEL, ("The Moth King", "Moth King Zero"), (), ("Bo Berg",), 2020, rank=20)


def found(*works, query="moth king", same=None):
    return Resolution(query, NOVEL, works, tuple(same or works))


def item(title, *alts, site="a", **kw):
    return Item(site, f"{site}/{title}", title, alts, **kw)


# -- which series ---------------------------------------------------------------------------

@pytest.mark.parametrize("title, alts, fan, work", [
    ("Moth King (LN)", [], False, 0), ("MOTH-KING (WN)", [], False, 0), ("King of Moths", [], False, 0), ("蛾の王", [], False, 0),
    ("Lord of Lamps", ["Ga no Ou"], False, 0),              # another name of the site's
    ("Lord of Lamps", ["King of Moths"], False, None),      # but not by a secondary name
    ("Moth King: The Lamp Years", ["蛾の王"], False, None),  # a sequel carries the original's name
    ("蛾の王外伝", ["Ga no Ou"], False, None),
    ("Moth King's Lamp", ["Ga no Ou"], False, 0),           # "King's" is another word
    ("Moth King (Fan Fiction)", ["Ga no Ou"], False, None), ("Lord of Lamps", ["Ga no Ou"], True, None), ("Moth King", [], True, None),
    ("Lamp Realm", ["Ga no Ou", "Blue Elm", "Stone Bird"], False, None),  # a crossover lists the series it borrows from
    ("Lamp Realm", ["Ga no Ou", "Blue Elm"], False, 0), ("Moth King", ["Ga no Ou", "Blue Elm", "Stone Bird"], False, 0),
    ("Lamp Realm", ["Ga no Ou", "蛾の王", "Blue Elm", "Stone Bird"], False, 0), ("Lamp Realm", ["蛾の王", "Blue Elm", "Stone Bird"], False, 0),
    ("Mothkings", [], False, None), ("Something Else", [], False, None)])
def test_which_results_are_of_the_series(title, alts, fan, work):
    (p,) = Join(found(KING), name_key).place([item(title, *alts, fan=fan)])
    assert (p.work, p.named, p.unclear) == (work, work is not None, False)


def test_a_main_name_beats_a_secondary_one():
    other = Work("db", "3", NOVEL, ("King of Moths",), rank=1)
    assert Join(found(KING, other), name_key).place([item("King of Moths")])[0].work == 1


@pytest.mark.parametrize("it, work", [
    (item("Moth King", authors=("Tanaka Aoi",)), 0), (item("Moth King", authors=("Bo Berg",)), 1), (item("Moth King (BERG Bo)"), None),
    (item("Moth King", authors=("Someone Else",)), None), (item("Moth King", year=2011), 0), (item("Moth King", year=2020), 1),
    (item("Moth King", year=1990), None), (item("Moth King"), None),
    (item("Lord of Lamps", "Ga no Ou", "Moth King Zero"), None)])
def test_two_series_of_one_name_are_told_apart_by_what_the_site_says(it, work):
    (p,) = Join(found(KING, REMAKE), name_key).place([it])
    # A title with more words than the name is no name of theirs: apart, without a guess.
    assert (p.work, p.unclear) == (work, work is None and "(" not in it.title)


@pytest.mark.parametrize("title, work", [("Moth King (BERG Bo)", 1), ("Moth King (Reboot)", 1), ("Moth King (2010)", 0), ("Moth King (Official)", None)])
def test_what_a_title_says_in_parentheses_counts_where_the_key_leaves_it_out(title, work):
    (p,) = Join(found(KING, REMAKE), lambda s: name_key(s.split(" (")[0])).place([item(title)])
    assert (p.work, p.unclear) == (work, work is None)


def test_a_short_name_without_its_article_marks_no_title():
    reader = Work("db", "1", NOVEL, ("The Reader", "読者"))
    assert Join(found(reader), name_key).place([item("Omniscient Reader", "読者")])[0].work == 0


def test_without_a_clue_only_a_much_more_popular_one_gets_it():
    far = Work("db", "2", NOVEL, ("The Moth King",), rank=30)
    assert Join(found(KING, far), name_key).place([item("Moth King")])[0].work == 0
    less = Work("db", "2", NOVEL, ("The Moth King",), rank=29)
    assert Join(found(KING, less), name_key).place([item("Moth King")])[0].unclear
    third = Work("db", "4", NOVEL, ("The Moth King",), (), ("Cy Cole",), 2000, rank=99)
    j = Join(found(KING, far, same=(KING, far, third)), name_key)
    assert j.place([item("Moth King", authors=("Cy Cole",))])[0].work is None, "it is the third one"


def test_a_site_has_a_series_once():
    far = Work("db", "2", NOVEL, ("The Moth King",), rank=30)
    items = [item("Moth King", site="a"), Item("a", "z", "Moth King", (), ("Aoi Tanaka",)), item("Moth King", site="b")]
    for order in itertools.permutations(items):
        got = dict(zip(order, Join(found(KING, far), name_key).place(order)))
        assert [got[i].work for i in items] == [None, 0, 0] and got[items[0]].unclear


def test_the_names_to_ask_for():
    j = Join(found(KING), name_key)
    assert j.ask_for() == ["蛾の王", "Ga no Ou", "King of Moths"]
    many = Work("db", "1", NOVEL, ("The Moth King",), ("B", "C", "moth king", "D"))
    assert Join(found(many), name_key).ask_for([item("Moth King", "D"), item("Other", "C")]) == ["D", "B", "C"]


# -- the search -----------------------------------------------------------------------------

class Names:
    def __init__(self, res):
        self.res = res

    def result(self):
        return self.res


class Asked(Site):
    """`by`: name -> what the site finds for it when asked again."""

    def __init__(self, site, *hits, by=None, whole=False, **kw):
        super().__init__(site, *hits, **kw)
        self.by, self.whole_list, self.names = by or {}, whole, []

    def again(self, name, net):
        self.names.append(name)
        got = self.by.get(name, [])
        if isinstance(got, Exception):
            raise got
        return list(got)


def look(*sites, res=None, query="moth king", removed=None):
    hits, errors = S.search(query, [(s, None) for s in sites], 5, Names(res or found(KING)), removed)
    assert errors == []
    return hits


@pytest.fixture(autouse=True)
def no_reading(monkeypatch, request):
    if "read" not in request.node.name:
        monkeypatch.setattr(S, "PROBE_STORIES", 0)


def test_one_series_is_one_row_whatever_the_sites_call_it():
    a = Asked("a", hit("a", "Moth King (LN)", 5, form=LIGHT), hit("a", "Moth King: Lamps", 9))
    b = Asked("b", by={"Ga no Ou": [hit("b", "Ga no Ou", 300), hit("b", "Unrelated", 1)]})
    c = Asked("c", hit("c", "Moth King (WN)", 100))
    hits = look(a, b, c)
    assert rows(hits) == [[("a", "Moth King (LN)"), ("c", "Moth King (WN)"), ("b", "Ga no Ou")], [("a", "Moth King: Lamps")]]
    assert [(h["work"], h.get("lane")) for h in hits[:3]] == [("db:1", "ln"), ("db:1", "wn"), ("db:1", None)] and "work" not in hits[3]
    assert (a.names, b.names, c.names) == ([], ["蛾の王", "Ga no Ou"], []), "only who does not show it, and only until it does"


def test_with_a_version_asked_for_that_one_comes_first():
    a = Asked("a", hit("a", "Moth King (LN)", 900), hit("a", "Moth King (WN)", 5))
    assert [h["lane"] for h in look(a, query="moth king (wn)", res=found(KING, query="moth king (wn)"))] == ["wn", "ln"]


def test_how_many_names_a_site_is_asked_for():
    many = Work("db", "1", NOVEL, ("The Moth King",), tuple(f"Name {n}" for n in range(9)))
    a, b, c = Asked("a"), Asked("b", whole=True), Asked("c", by={"Name 0": SourceError("busy")})
    look(a, b, c, res=found(many))
    assert (len(a.names), len(b.names), len(c.names)) == (S.NAMES, 9, 1)


@pytest.mark.parametrize("mine", [[hit("a", "Moth King", 9, fan=True)], [hit("a", "Moth King: The Lamp Years", 9, alt_titles=["蛾の王"])],
                                  [hit("a", "Moth King", 9)]])
def test_a_site_whose_hits_are_not_the_series_is_asked_again(mine):
    """A fan's work, a sequel, and one that the user took out."""
    a = Asked("a", *mine, by={"蛾の王": [hit("a", "Ga no Ou", 300)]})
    hits = look(a, removed=lambda work: {(h.site, h.url) for h in mine} if mine[0].title == "Moth King" and not mine[0].fan else set())
    assert a.names == ["蛾の王"] and [h["title"] for h in hits if h.get("work")] == ["Ga no Ou"]


@pytest.mark.parametrize("seconds, slow, whole, asked", [(5, 0, False, 3), (0, 0, False, 0), (0.1, 0.3, False, 0), (0.1, 0.3, True, 3), (-1, 0, True, 0)])
def test_no_name_is_begun_that_could_not_be_answered_in_time(monkeypatch, seconds, slow, whole, asked):
    """As slow as the site was with the query; its own list costs no request, only the time that is left."""
    monkeypatch.setattr(S, "NAMES_SECONDS", seconds)
    ready = threading.Event()

    class Slow(Asked):
        def search(self, query, net):
            time.sleep(slow)
            return []

    class Late(Names):
        def result(self):  # the main thread asks once the end is set
            if threading.current_thread() is threading.main_thread():
                ready.set()
            assert ready.wait(10)
            return self.res
    a = Slow("a", whole=whole)
    S.search("moth king", [(a, None)], 5, Late(found(KING)))
    assert len(a.names) == asked


def test_a_site_that_answers_after_the_deadline_is_not_asked_again():
    done = threading.Event()

    class Late(Asked):
        def search(self, query, net):
            time.sleep(0.3)
            threading.Timer(0.3, done.set).start()
            return []
    a = Late("a")
    _hits, errors = S.search("moth king", [(a, None)], 0.1, Names(found(KING)))
    assert done.wait(10) and a.names == [] and [e["kind"] for e in errors] == ["slow"]


def test_what_a_site_answers_too_late_is_in_the_last_result(monkeypatch):
    """Without a site past its check no other round would run."""
    import aio_search_cli as cli
    done = threading.Event()

    class Late(Asked):
        def search(self, query, net):
            assert done.wait(10)
            return super().search(query, net)
    late = Late("late", hit("late", "Moth King", 9))
    monkeypatch.setattr(cli, "novel_sources", lambda: [(types.SimpleNamespace(name=s.site), s) for s in (Asked("a", hit("a", "Moth King", 3)), late)])
    n = cli._NovelSearch("moth king", types.SimpleNamespace(disable_sites=None, blog_search=False), lambda h: None, None, 0.3, None, None)
    n.run()
    before = n.payload()
    n.update()
    assert n.payload() == before and [e["site"] for e in before["novel_errors"]] == ["late"]
    done.set()
    (a,) = [a for a in n._search._asked if a.source is late]
    assert a.first.wait(10)
    n.update()
    assert {h["site"] for h in n.payload()["novels"]} == {"a", "late"} and n.payload()["novel_errors"] == [] and not n._search.late()


@pytest.mark.parametrize("count,said", [("9", ["changed"]), (9, ["crashed"])])
def test_a_late_answer_that_breaks_something_loses_nothing(monkeypatch, capsys, count, said):
    """A count that is no number is the site's error; rows that cannot be made of a good answer are
    this program's. With --search-kind both the comics are printed after either."""
    import aio_search_cli as cli
    done = threading.Event()

    class Late(Asked):
        def search(self, query, net):
            assert done.wait(10)
            return [hit("late", "Moth King", count)]
    late = Late("late")
    monkeypatch.setattr(cli, "novel_sources", lambda: [(types.SimpleNamespace(name=s.site), s) for s in (Asked("a", hit("a", "Moth King", 3)), late)])
    n = cli._NovelSearch("moth king", types.SimpleNamespace(disable_sites=None, blog_search=False), lambda h: None, None, 0.3, None, None)
    n.run()
    before = n.payload()
    done.set()
    (a,) = [a for a in n._search._asked if a.source is late]
    assert a.first.wait(10) and n._search.late() == (said == ["crashed"])
    monkeypatch.setattr(S, "_arrange", lambda *a, **k: 1 / 0)
    n.update()
    assert ("could not be added: ZeroDivisionError" in capsys.readouterr().err) == (said == ["crashed"])
    assert n.payload()["novels"] == before["novels"] and [h["site"] for h in before["novels"]] == ["a"]
    assert [e["site"] for e in before["novel_errors"]] == ["late"]
    assert [e["kind"] for e in n.payload()["novel_errors"]] == said, "it did answer: the site is not slow"


def test_which_names_come_first_waits_for_the_other_sites():
    many = Work("db", "1", NOVEL, ("The Moth King",), tuple(f"Name {n}" for n in range(9)))

    class Late(Asked):
        def search(self, query, net):
            time.sleep(0.3)
            return super().search(query, net)
    a = Asked("a", by={"Name 6": [hit("a", "Name 6", 9)]})
    look(a, Late("b", hit("b", "Moth King", 9, alt_titles=["Name 6"])), res=found(many))
    assert a.names == ["Name 6"]


def test_an_entry_that_comes_twice_is_shown_once():
    title = "Moth King: Lamps"
    hits = look(Asked("a", hit("a", title, 9), by={"蛾の王": [hit("a", title, 9), hit("a", "Ga no Ou", 9)]}))
    assert [h["title"] for h in hits] == ["Ga no Ou", title]


def test_a_result_by_another_name_is_not_cut_off_behind_a_long_answer():
    a = Asked("a", *(hit("a", f"Moth King: Lamp {n}", 9) for n in range(S.PER_SITE + 3)), by={"蛾の王": [hit("a", "Ga no Ou", 9)]})
    hits = look(a)
    assert hits[0]["title"] == "Ga no Ou" and len(hits) == S.PER_SITE


@pytest.mark.parametrize("res", [found(), Resolution("moth king", NOVEL, notes=[{"source": "", "status": "late"}])])
def test_without_an_answer_the_search_is_as_without_a_look_up(res):
    def sites():
        return [Asked("a", hit("a", "Moth King (LN)", 5), hit("a", "Moth King", 5, fan=True)), Asked("b", hit("b", "Ga no Ou", 9, alt_titles=["Moth King"]))]
    mine = sites()
    assert look(*mine, res=res) == S.search("moth king", [(s, None) for s in sites()], 5)[0]
    assert all(s.names == [] for s in mine)
    assert not any(set(S._EXTRA) & set(h) for h in look(*sites(), res=res))


def test_a_machine_translation_stays_last_and_the_query_s_own_finds_come_first():
    a = Asked("a", hit("a", "Moth King", 3, ai=True), hit("a", "Moth King", 3))
    b = Asked("b", hit("b", "Ga no Ou", 300))
    hits = look(a, b)
    assert [(h["title"], h["ai"], h["suggested"]) for h in hits] == [("Moth King", False, True), ("Ga no Ou", False, False), ("Moth King", True, False)]


def test_a_fan_s_work_stays_apart():
    hits = look(Asked("a", hit("a", "Moth King", 9), hit("a", "Moth King", 500, fan=True)))
    assert [(h.get("work"), h.get("fan"), h["story"]) for h in hits] == [("db:1", None, 1), (None, True, 2)]
    hits = look(Asked("a", hit("a", "Moth King", 9, fan=True)), Asked("b", hit("b", "Ga no Ou", 9)))
    assert [h["title"] for h in hits] == ["Ga no Ou", "Moth King"], "nor does it stand above the series for its title"
    assert is_fan_tag("Fan-Fiction") and is_fan_tag(" fanfic ") and not is_fan_tag("Fantasy")


def test_an_unclear_result_is_a_row_below_the_series():
    a = Asked("a", hit("a", "Moth King", 9), hit("a", "Moth King Zero", 9), hit("a", "Moth Kingdom", 9))
    b = Asked("b", hit("b", "Moth King", 9, authors=["Aoi Tanaka"]))
    assert [(h["site"], h["title"], h.get("work"), h.get("unclear")) for h in look(a, b, res=found(KING, REMAKE))] == [
        ("b", "Moth King", "db:1", None), ("a", "Moth King Zero", "db:2", None), ("a", "Moth King", None, True), ("a", "Moth Kingdom", None, None)]


def test_a_title_without_a_name_of_the_series_follows_its_twin():
    a, b = Asked("a", hit("a", "Lamp Lord", 9, alt_titles=["Ga no Ou"])), Asked("b", hit("b", "Lamp Lord", 8))
    assert {h.get("work") for h in look(a, b)} == {"db:1"}
    a, b = Asked("a", hit("a", "Lamp Lord", 9, alt_titles=["Ga no Ou"])), Asked("b", hit("b", "Lamp Lord", 8))
    c = Asked("c", hit("c", "Lamp Lord", 8, alt_titles=["Moth King Zero"]))
    works = {h["site"]: h.get("work") for h in look(a, b, c, res=found(KING, REMAKE))}
    assert works == {"a": "db:1", "b": None, "c": "db:2"}, "two of them have twins of that title"


@pytest.mark.parametrize("res", [found(KING), found()])
def test_not_this_series(res):
    asked = []

    def removed(work):
        asked.append(work)
        return {("a", "Moth King")}
    hits = look(Asked("a", hit("a", "Moth King", 900)), Asked("b", hit("b", "Moth King", 9)), Asked("c", hit("c", "Moth King", 5)), res=res, removed=removed)
    assert [(h["site"], h.get("removed"), h["story"]) for h in hits] == [("b", None, 1), ("c", None, 1), ("a", True, 2)]
    assert set(asked) == {"", *(["db:1"] if res.works else [])}
    if res.works:
        hits = look(Asked("a", hit("a", "Moth King", 900)), Asked("b", hit("b", "Ga no Ou", 9)), removed=lambda work: {("a", hit("a", "Moth King").url)})
        assert [(h["site"], h.get("removed")) for h in hits] == [("b", None), ("a", True)], "below, though its title fits better"


def test_what_was_taken_out_always_shows():
    """It was found only by another name of the series, which no longer counts for it: nothing fits,
    but without a place on the screen it could never be put back."""
    a = Asked("a", hit("a", "Moth King", 9))
    b = Asked("b", by={"Ga no Ou": [hit("b", "Ga no Ou", 300)]})
    hits = look(a, b, removed=lambda work: {("b", hit("b", "Ga no Ou").url)})
    assert [(h["site"], h.get("removed")) for h in hits] == [("a", None), ("b", True)]


def test_the_order_of_the_sites_changes_no_row():
    sites = [Asked("a", hit("a", "Moth King", 9), hit("a", "Moth King: Lamps", 3)), Asked("b", hit("b", "Ga no Ou", 9)), Asked("c", hit("c", "Lamp", 9, alt_titles=["蛾の王"]))]
    sites += [Asked("d", hit("d", "Moth King: Lamps", 3), hit("d", "Moth Kings", 3)), Asked("e", hit("e", "Moth King", 9), hit("e", "Moth Kinga", 3))]
    got = {json.dumps([(h["site"], h["title"], h["story"], h["suggested"]) for h in look(*order)]) for order in itertools.permutations(sites)}
    assert len(got) == 1


# -- the same story? ------------------------------------------------------------------------

STORY = "the old keeper climbed the narrow stairs with a lantern while rain hammered the harbour windows and somebody below was singing about whales " * 6
RETOLD = " ".join(reversed(STORY.replace("climbed", "ascended").replace("harbour", "port").split()))  # the words, no sentence
OTHER = "accountants audited the quarterly ledger before breakfast because the shareholders demanded transparency regarding offshore subsidiaries immediately " * 6


def test_the_text_check():
    assert sametext.compare([STORY], [OTHER, STORY]) == sametext.SAME
    assert sametext.compare([STORY], [RETOLD]) == sametext.TRANSLATION
    assert sametext.compare([STORY], [OTHER]) == sametext.DIFFERENT
    assert sametext.compare(["a notice"], [STORY]) is None and sametext.compare([], [STORY]) is None
    korean = " ".join(["등대지기는 계단을 올랐다"] * 60)
    assert sametext.compare([korean], [korean]) is None, "only English words are compared"
    assert sametext.first_units(["Prologue", "Notes", "Map", "Cast", "Chapter 1"]) == [0, 1, 2, 4]
    assert sametext.first_units(["Chapter 12", "Chapter 1"]) == [0, 1] and sametext.first_units([]) == []


def prose(text):
    return page() if text is None else S.Page([["h", "", "Title", []], ["p", "", text, []]], stated=10, counted=10)


def test_only_results_of_another_name_are_read_and_compared():
    a = Asked("a", hit("a", "Moth King", 3), books={"Moth King": [prose(STORY)] * 3})
    b = Asked("b", hit("b", "Moth King", 2), books={"Moth King": [prose(OTHER)] * 2})
    c = Asked("c", hit("c", "Ga no Ou", 2), books={"Ga no Ou": [prose(OTHER)] * 2}, keeps={"italics"})
    d = Asked("d", hit("d", "King of Moths", 1), books={"King of Moths": [SourceError("busy")]})
    checks = {h["site"]: h.get("textcheck") for h in look(a, b, c, d)}
    assert checks == {"a": None, "b": None, "c": {"verdict": "different", "with": "a"}, "d": {"verdict": "unchecked", "with": "a"}}
    assert a.asked.count("text 1") == 1, "what the probe read is not read again"
    many = Asked("c", *(hit("c", f"Lamp {n}", 9 - n, alt_titles=["Ga no Ou"]) for n in range(S.PROBE_PER_SITE + 1)),
                 books={f"Lamp {n}": [prose(STORY)] for n in range(S.PROBE_PER_SITE + 1)})
    a = Asked("a", hit("a", "Moth King", 3), books={"Moth King": [prose(STORY)] * 3})
    assert [h["textcheck"]["verdict"] for h in look(a, many) if h["site"] == "c"] == ["same"] * S.PROBE_PER_SITE + ["unchecked"]
    assert not any("busy" in str(x) for x in b.asked) and c.asked == ["series Ga no Ou", "units", "text 1", "text 2"]


def test_a_late_request_and_the_reading_never_meet(monkeypatch):
    """Asking again can outlast its time; the same object must not be read meanwhile."""
    monkeypatch.setattr(S, "NAMES_SECONDS", 0.05)
    monkeypatch.setattr(S, "PROBE_SECONDS", 0.3)
    hold = threading.Event()

    class Stuck(Asked):
        def again(self, name, net):
            hold.wait(10)
            return []
    a = Stuck("a", hit("a", "Lamp Lord", 3), books={"Lamp Lord": [page()] * 3})  # in the row by b's twin, and so to be compared
    b = Asked("b", hit("b", "Moth King", 3), hit("b", "Lamp Lord", 2, alt_titles=["Ga no Ou"]), books={"Moth King": [page()], "Lamp Lord": [page()]})
    try:
        hits = look(a, b)
        assert next(h for h in hits if h["site"] == "a")["textcheck"]["verdict"] == "unchecked" and a.asked == [] and b.asked
    finally:
        hold.set()


# -- editions -------------------------------------------------------------------------------

def test_a_list_that_repeats_itself_is_not_the_longest():
    from novels.sources import best_edition
    from novels.sources.lncrawler import _distinct
    assert _distinct([f"Chapter {n}" for n in (*range(1, 41), *range(1, 61))]) == 60, "the same novel twice"
    assert _distinct([f"Chapter {n} - {n}: Moth {n}" for n in range(1, 31)]) == 30, "no ranges"
    assert _distinct(["Chapter 1", "Chapter 2", "Chapter 2-4", "Chapter 3", "Chapter 3", "Chapter 4", "Chapter 5 - 100 Years", "Epilogue"]) == 6
    assert _distinct([f"Book {b} Chapter {n}" for b in (1, 2) for n in range(1, 11)]) == 20
    assert _distinct([f"Chapter {n}" for _b in range(3) for n in range(1, 11)]) == 30, "numbered by book"
    assert _distinct([f"Chapter {n}: {w} {n}" for w in ("Moth", "Lamp") for n in range(1, 11)]) == 20
    assert _distinct(["Chapter 1.1", "Chapter 1.2", "Chapter 2"]) == 3
    long, good, ai = Edition("a", "", 3000, distinct=1600), Edition("b", "", 1650), Edition("c", "", 9000, ai=True)
    assert best_edition([long, good, ai]) is good and best_edition([Edition("a", "", 3000, distinct=2000), good]).id == "a"


# -- the sites ------------------------------------------------------------------------------

def test_a_site_with_its_whole_list_answers_another_name_without_a_request():
    from novels.sources.asura import AsuraNovels
    from novels.sources.blogspot import Blogspot
    from novels.sources.wetriedtls import WeTriedTls
    from novels.sources.konkon import Konkon
    from novels.sources.lnori import Lnori
    from novels.sources.starlittales import StarlitTales
    from novels.sources.weebsread import Weebsread
    from tests import test_novel_asura as au, test_novel_wetriedtls as wt, test_novel_konkon as k, test_novel_lnori as l, test_novel_starlittales as st, test_novel_weebsread as w
    from tests.novel_site_contract import Answer, NovelSiteContract
    for source, reply, query, other in (
            (AsuraNovels(), lambda url: Answer(au.page("novels")), "murim login", None),
            (WeTriedTls(), wt.TestWeTriedTls().reply, "clockmaker", "how to raise a lamp"),
            (Weebsread(), w.blog, "the baker of low street", "beacon for nobody"),
            (Konkon(), lambda url: Answer(k.answer("novels")), "the last lamp", "a cook who thinks he's a baker"),
            (Lnori(), l.TestLnori().reply, "rezero", "perfect insider"),
            (StarlitTales(), lambda url: Answer(st.fixture("catalogue")), "the lamplighters cat", None)):
        asked = []
        net = NovelSiteContract.net(None, lambda url: asked.append(url) or reply(url))
        first = source.search(query, net)
        assert source.whole_list and first and asked, source.site
        asked.clear()
        got = source.again(other or query, net)
        assert got and asked == [], source.site
        assert {h.url for h in got} == {h.url for h in type(source)().search(other or query, net)}, source.site
    assert Blogspot().again("Scepter Ro", None), "the built-in list asks nobody"


def test_a_site_s_tag_for_fan_works():
    from novels.sources.novelarchive import NovelArchive
    from novels.sources.novelbuddy import NovelBuddy
    from tests import test_novel_novelarchive as a
    from tests.novel_site_contract import Answer, NovelSiteContract
    site = a.Archive()
    row = {"id": "b", "name": "B", "slug": "b", "url": "/novel/b", "alt_names": [{"name": "Bee, Cee, Dee, Eee, Eff"}, {"name": "Gee, Aitch?"}, {"name": "Eye / Jay"}], "genres": [{"name": "Fan-Fiction"}], "stats": {"chapters_count": 2}}
    net = NovelSiteContract.net(None, lambda url: Answer({"success": True, "data": {"items": [row, {**row, "id": "c", "slug": "c", "url": "/novel/c", "genres": [{"name": "Fantasy"}]}]}}))
    alts = ["Bee", "Cee", "Dee", "Eee", "Eff", "Gee, Aitch?", "Gee", "Aitch?", "Eye / Jay"]
    assert [(h.fan, h.alt_titles) for h in NovelBuddy().search("b", net)] == [(True, alts), (False, alts)]
    site.add(900, "Moth and Lamp", genres="Fantasy,Fan-Fiction")
    site.add(901, "Moth and Fox", genres="Fantasy")
    assert {h.title: h.fan for h in NovelArchive().search("moth and", site.net())} == {"Moth and Lamp": True, "Moth and Fox": False}


# -- from the setting to the engine ---------------------------------------------------------

def test_the_app_s_options(tmp_path, monkeypatch):
    from aio_core import search as core
    from works import store
    monkeypatch.setattr(store, "cache_root", lambda: str(tmp_path))

    def argv(stored, kind="novels"):
        return core.build_search_args("x", {**core.tab_argv_options(stored, core.tab_options(stored, {"searchKind": kind})), **core.write_not_this_series(stored)})
    plain = argv({})
    assert plain == argv({"namesLookup": False, "namesMaxAgeHours": 5, "notThisSeries": []}) and not any("names" in str(x) for x in plain)
    assert argv({"namesLookup": True})[-3:] == ["--names-lookup", "--names-max-age-hours", "24"]
    assert "0" in argv({"namesLookup": True, "namesMaxAgeHours": 0}) and "24" in argv({"namesLookup": True, "namesMaxAgeHours": "x"})
    entries = [{"kind": "novel", "site": ["x"], "url": {}, "query": "moth king"}, "x", {"kind": "novel", "site": "a", "url": "u", "query": "The Möth King", "work": "db:1"}, {"kind": "comic", "site": "b", "url": "v", "query": "moth king"}]
    args = argv({"notThisSeries": entries})
    path = args[args.index("--not-this-series") + 1]
    assert {"--not-this-series", "--names-lookup"} <= set(argv({"namesLookup": True, "notThisSeries": entries}, "comics"))

    import aio_search_cli as cli
    removed = cli._not_this_series("the MÖTH king (WN)", types.SimpleNamespace(not_this_series=path), "novel")
    assert removed("") == {("a", "u")} and removed("db:1") == {("a", "u")} and removed("db:2") == set()
    assert cli._not_this_series("other", types.SimpleNamespace(not_this_series=path), "novel")("") == set()
    assert cli._not_this_series("x", types.SimpleNamespace(not_this_series=str(tmp_path / "none")), "novel")("") == set()


def test_the_whole_way(tmp_path, monkeypatch):
    """The command line with a database from a file (AIO_NAMES_SOURCES=fixture:...)."""
    import aio_search_cli as cli
    f = tmp_path / "db.json"
    f.write_text(json.dumps({"search": {"Moth King": [{"id": "c", "kind": "comic", "main": ["Moth King"]}]},
                             "related": {"c": [["source", {"id": "n", "kind": "novel", "main": ["Ga no Ou"], "year": 2010, "url": "w"}]]}}), encoding="utf-8")
    monkeypatch.setenv("AIO_NAMES_SOURCES", f"fixture:{f}")
    a = Asked("a", by={"Ga no Ou": [hit("a", "Ga no Ou", 3, form=LIGHT)]})
    monkeypatch.setattr(cli, "novel_sources", lambda: [(types.SimpleNamespace(name="a"), a)])

    def search(query):
        n = cli._NovelSearch(query, args, lambda h: None, None, 5, None, cli._names_of(args))
        n.run()
        return n.payload()
    args = types.SimpleNamespace(disable_sites=None, blog_search=False, names_lookup=True, names_max_age_hours=24.0)
    got = search("Moth King")
    assert [(h["title"], h["work"], h["fit"]) for h in got["novels"]] == [("Ga no Ou", "fixture:n", 5)]
    assert got["names"] == {"works": [{"id": "fixture:n", "title": "Ga no Ou", "year": 2010, "url": "w"}],
                            "via": {"id": "fixture:c", "title": "Moth King", "year": None, "url": ""}, "sources": ["fixture"]}
    assert set(search("Elm")) == {"novels", "novel_errors", "novel_eligible_count"}
    args.names_lookup = False
    a.names.clear()
    assert search("Moth King")["novels"] == [] and a.names == []
