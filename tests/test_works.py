"""works/: which series a typed name means. Every series here is made up."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time

import pytest

from works import http, model, resolve, sources, store
from works.model import COMIC, NOVEL, Work
from works.rate import Bucket, Rate

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS = {k: (lambda s: re.sub(r"[\W_]+", "", s.casefold())) for k in (COMIC, NOVEL)}


def work(id, kind, main, other=(), rank=100.0, **kw):
    return Work(source="fake", id=id, kind=kind, main=tuple(main), other=tuple(other), rank=rank, **kw)


class Fake:
    search_bucket = related_bucket = Bucket("fake.test", "all", 0.0, 1)

    def __init__(self, found=(), related=(), name="fake", fail=None, wait=None):
        self.name, self.found, self.rel, self.fail, self.wait, self.calls = name, list(found), list(related), fail, wait, []

    def _answer(self, call, value):
        self.calls.append(call)
        if self.wait:
            self.wait.wait(10)
        if self.fail:
            raise self.fail
        return value

    def search(self, query):
        return self._answer(("search", query), self.found)

    def related(self, w):
        return self._answer(("related", w.id), self.rel)


@pytest.fixture
def make(tmp_path):
    def build(*srcs, **kw):
        return resolve.Resolver(KEYS, srcs, store=store.Store("names", str(tmp_path)),
                                rate=Rate(str(tmp_path / "rate.json"), sleep=lambda s: None), **kw)
    return build


def ids(r):
    return [w.id for w in r.works]


# --- selection -------------------------------------------------------------

LAKE = [work("1", NOVEL, ["Lake of Glass"], rank=50), work("2", NOVEL, ["Glass Lake"], ["Lake of Glass"], rank=1),
        work("3", NOVEL, ["Lake of Glass"], rank=5), work("4", NOVEL, ["Lake of Glass"], rank=500),
        work("5", COMIC, ["Lake of Glass"], rank=2), work("6", "", ["Lake of Glass"], rank=1),
        work("7", NOVEL, ["Lake of Glass Shards"], rank=1)]


@pytest.mark.parametrize("query, kind, want, named", [
    ("lake of GLASS", NOVEL, ["3", "1"], ["3", "1", "4", "2"]),  # a main name beats a more popular other one
    ("Glass Lake", NOVEL, ["2"], ["2"]),
    ("Lake of Glass", COMIC, ["5"], ["5"]),                      # an art book is neither
    ("Lake", NOVEL, [], []),
    ("???", NOVEL, [], [])])                                     # a name without a comparable form
def test_select(query, kind, want, named):
    picked, same = resolve.select(LAKE, query, kind, KEYS[kind])
    assert ([w.id for w in picked], [w.id for w in same]) == (want, named)


COMIC_OF_IT = work("c", COMIC, ["Moth King"], ["Ga no Ou"])


@pytest.mark.parametrize("related, want", [
    ([("side_story", work("s", NOVEL, ["Moth King"], rank=1)), ("adaptation", work("n", NOVEL, ["Mottenkoenig"]))], ["n"]),
    # A shared name wins over a label, and over a more popular work without one.
    ([("source", work("a", NOVEL, ["Other"], rank=1)), ("other", work("b", NOVEL, ["Ga no Ou"], rank=9))], ["b"]),
    ([("adaptation", work("a", NOVEL, ["Other"], rank=1)), ("source", work("b", NOVEL, ["Another"], rank=9))], ["b"]),
    # A second one only by a main name.
    ([("source", work("a", NOVEL, ["Moth King"], rank=1)), ("other", work("b", NOVEL, ["Moth King"], rank=2)),
      ("other", work("d", NOVEL, ["X"], ["Moth King"], rank=1.5))], ["a", "b"]),
    # Related in two ways is still one work.
    ([("source", work("a", NOVEL, ["Moth King"])), ("adaptation", work("a", NOVEL, ["Moth King"]))], ["a"]),
    ([("source", work("a", COMIC, ["Moth King"])), ("sequel", work("b", NOVEL, ["Moth Queen"]))], []),
    ([], [])])
def test_follow_a_relation(related, want):
    assert [w.id for w in resolve.follow(COMIC_OF_IT, related, NOVEL, KEYS[NOVEL])[0]] == want


# --- the resolver ----------------------------------------------------------

def test_the_comics_name_finds_the_novel(make):
    src = Fake([COMIC_OF_IT], [("source", work("n", NOVEL, ["Ga no Ou"]))])
    r = make(src).ask("Moth King", NOVEL).result()
    assert (ids(r), r.via.id, r.selected) == (["n"], "c", True)
    assert src.calls == [("search", "Moth King"), ("related", "c")]


def test_no_relation_is_asked_for_when_the_name_matched(make):
    src = Fake([COMIC_OF_IT, work("n", NOVEL, ["Moth King"])])
    assert ids(make(src).ask("Moth King", NOVEL).result()) == ["n"]
    assert src.calls == [("search", "Moth King")]


def test_comics_and_novels_together_ask_once(make):
    hold = threading.Event()
    src = Fake([COMIC_OF_IT, work("n", NOVEL, ["Moth King"])], wait=hold)
    names = make(src)
    a, b = names.ask("Moth King", COMIC), names.ask("Moth  King ", NOVEL)
    hold.set()
    assert (ids(a.result()), ids(b.result())) == (["c"], ["n"])
    assert len(src.calls) == 1


def test_the_next_source_is_asked_only_when_the_first_selects_nothing(make):
    first, second = Fake([work("1", NOVEL, ["Elm"])], name="one"), Fake([work("2", NOVEL, ["Oak"])], name="two")
    names = make(first, second)
    assert ids(names.ask("Elm", NOVEL).result()) == ["1"] and second.calls == []
    r = names.ask("Oak", NOVEL).result()
    assert ids(r) == ["2"] and [n["source"] for n in r.notes] == ["one", "two"]


def test_an_answer_is_kept_for_its_age_an_empty_one_too(make):
    src = Fake()
    make(src).ask("Elm", NOVEL).result()
    r = make(src).ask("Elm", NOVEL).result()
    assert r.notes == [{"source": "fake", "status": "cached"}] and not r.selected and len(src.calls) == 1
    make(src, max_age_h=0).ask("Elm", NOVEL).result()
    assert len(src.calls) == 2


def test_a_failure_is_no_answer_and_only_sweeps_remember_it(make):
    src = Fake([work("1", NOVEL, ["Elm"])], fail=http.Failed("status 500"))
    r = make(src).ask("Elm", NOVEL).result()
    assert not r.selected and r.notes == [{"source": "fake", "status": "failed", "detail": "status 500"}]
    make(src, sweep=True).ask("Elm", NOVEL).result()
    assert len(src.calls) == 1
    later = make(src, sweep=True)
    later._store._now = lambda: time.time() + 16 * 60  # not for long: a short outage must not cost a day
    later.ask("Elm", NOVEL).result()
    assert len(src.calls) == 2
    src.calls.pop()
    src.fail = None
    assert ids(make(src).ask("Elm", NOVEL).result()) == ["1"]
    assert ids(make(src, sweep=True).ask("Elm", NOVEL).result()) == ["1"] and len(src.calls) == 2


def test_told_to_wait_the_next_search_does_not_ask(make):
    src = Fake(fail=http.Limited(30))
    assert make(src).ask("Elm", NOVEL).result().notes[0]["status"] == "limited"
    assert make(src).ask("Oak", NOVEL).result().notes == [{"source": "fake", "status": "limited"}]
    assert len(src.calls) == 1


def test_a_fault_in_a_source_ends_nothing(make):
    r = make(Fake(fail=KeyError("x")), Fake([work("2", NOVEL, ["Elm"])], name="two")).ask("Elm", NOVEL).result()
    assert ids(r) == ["2"] and r.notes[0]["status"] == "failed"


def test_a_sweep_does_not_meet_the_same_fault_twice(make):
    src = Fake(fail=AttributeError("x"))
    for _ in range(3):
        assert make(src, sweep=True).ask("Elm", NOVEL).result().notes[0]["status"] == "failed"
    assert len(src.calls) == 1


def test_a_failure_serves_one_search_not_the_whole_process(make, monkeypatch):
    src = Fake([work("1", NOVEL, ["Elm"])], fail=http.Failed("status 500"))
    names = make(src)
    names.ask("Elm", NOVEL).result()
    names.ask("Elm", COMIC).result()
    assert len(src.calls) == 1
    src.fail = None
    later = time.monotonic() + 60
    monkeypatch.setattr(resolve.time, "monotonic", lambda: later)
    assert ids(names.ask("Elm", NOVEL).result()) == ["1"] and len(src.calls) == 2


def test_a_sweep_too_is_answered_in_the_end(make, monkeypatch):
    monkeypatch.setattr(resolve, "WAIT_SWEEP_S", 0.05)
    hold = threading.Event()
    assert make(Fake(wait=hold), sweep=True).ask("Elm", NOVEL).result().notes[0]["status"] == "late"
    hold.set()


def test_a_late_answer_stays_out_of_the_search_and_serves_the_next(make, monkeypatch):
    monkeypatch.setattr(resolve, "WAIT_S", 0.05)
    hold = threading.Event()
    src = Fake([work("1", NOVEL, ["Elm"])], wait=hold)
    names = make(src)
    a = names.ask("Elm", NOVEL)
    assert a.result().notes == [{"source": "", "status": "late"}]
    hold.set()
    monkeypatch.setattr(resolve, "WAIT_S", 5)
    assert ids(names.ask("Elm", NOVEL).result()) == ["1"]
    assert not a.result().selected  # every part of the first search saw the same


def test_following_a_relation_gets_more_time(make, monkeypatch):
    monkeypatch.setattr(resolve, "WAIT_S", 1.5)

    class Slow(Fake):
        def related(self, w):
            time.sleep(2.0)
            return super().related(w)
    src = Slow([COMIC_OF_IT], [("source", work("n", NOVEL, ["Moth King"]))])
    assert ids(make(src).ask("Moth King", NOVEL).result()) == ["n"]


def test_without_sources_nothing_is_waited_for(make):
    assert make().ask("Elm", NOVEL).result() == model.Resolution("Elm", NOVEL)


# --- request limits --------------------------------------------------------

class Clock:
    def __init__(self):
        self.t, self.slept = 1000.0, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


SLOW = Bucket("h.test", "search", 2.0, 3)


def test_a_burst_then_one_per_interval(tmp_path):
    c = Clock()
    r = Rate(str(tmp_path / "r"), c.now, c.sleep)
    assert [r.take(SLOW) for _ in range(4)] == [True, True, True, False]
    c.t += 2.0
    assert [r.take(SLOW) for _ in range(2)] == [True, False]
    assert r.take(SLOW, 60) and c.slept == [pytest.approx(2.0)]


def test_waiting_ones_queue_behind_each_other(tmp_path):
    c, slept = Clock(), []
    r = Rate(str(tmp_path / "r"), c.now, slept.append)  # time stands still: all wait at once
    assert all(r.take(SLOW, 60) for _ in range(12))
    assert slept == [pytest.approx(2.0 * i) for i in range(1, 10)]


def test_a_park_holds_for_the_whole_host_and_another_process(tmp_path):
    c = Clock()
    Rate(str(tmp_path / "r"), c.now).park("h.test", 30)
    r = Rate(str(tmp_path / "r"), c.now)
    r.park("h.test", 5)                      # never shortens it
    assert not r.take(SLOW) and not r.take(Bucket("h.test", "other", 1, 5)) and r.take(Bucket("i.test", "x", 1, 1))
    c.t += 31
    assert r.take(SLOW)


def test_a_clock_set_back_closes_nothing_for_long(tmp_path):
    c = Clock()
    c.t = 1e9
    r = Rate(str(tmp_path / "r"), c.now)
    assert [r.take(SLOW) for _ in range(4)] == [True, True, True, False]
    r.park("h.test", 60)
    assert set(json.loads((tmp_path / "r").read_text())) == {"h.test/search", "h.test/park"}
    c.t = 1000.0
    for rate in (Rate(str(tmp_path / "r"), c.now), r):  # another process, and the one that remembers
        assert rate.take(SLOW)


def test_a_sweep_leaves_places_to_people(tmp_path):
    c = Clock()
    r = Rate(str(tmp_path / "r"), c.now, c.sleep)
    assert r.take(SLOW, 60, 2) and c.slept == []
    assert r.take(SLOW, 60, 2) and c.slept == [pytest.approx(2.0)]
    assert [r.take(SLOW) for _ in range(3)] == [True, True, False]
    assert Rate(str(tmp_path / "one"), c.now).take(Bucket("h.test", "x", 1, 1), 0, 2)


def test_a_park_is_kept_when_the_file_is_locked(tmp_path, monkeypatch):
    c = Clock()
    r = Rate(str(tmp_path / "r"), c.now)
    with monkeypatch.context() as m:
        m.setattr("works.rate.file_lock.get", lambda path: type("Busy", (), {"acquire": lambda self, s: False})())
        r.park("h.test", 30)
        assert not r.take(SLOW)
    assert not r.take(SLOW)
    assert not Rate(str(tmp_path / "r"), c.now).take(SLOW)  # and it reached the file


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to replace an open file")
def test_a_file_another_program_holds_open_costs_no_time(tmp_path):
    s, r = store.Store("names", str(tmp_path)), Rate(str(tmp_path / "r"))
    s.put("k", 1)
    r.take(SLOW)
    (path,) = (tmp_path / "names").iterdir()
    with open(path), open(tmp_path / "r"):
        t = time.monotonic()
        s.put("k", 2)
        assert r.take(SLOW) and time.monotonic() - t < 2  # atomic_io would take 4 s for each
    assert s.get("k", 60) == 1 and len(list((tmp_path / "names").iterdir())) == 1


def test_without_a_writable_file_the_process_keeps_count(tmp_path, monkeypatch):
    def no(*a, **k):
        raise PermissionError
    monkeypatch.setattr("works.rate.store.write", no)
    c = Clock()
    r = Rate(str(tmp_path / "r"), c.now)
    assert [r.take(SLOW) for _ in range(4)] == [True, True, True, False]


_WORKER = """
import sys, threading, time
from works.rate import Bucket, Rate
r = Rate(sys.argv[1]); out = [time.time()]
def go():
    for _ in range(3):
        if r.take(Bucket("h.test", "search", 0.4, 2), 60): out.append(time.time())
ts = [threading.Thread(target=go) for _ in range(2)]
[t.start() for t in ts]; [t.join() for t in ts]
print(" ".join(map(repr, out)))
"""


def test_two_processes_with_two_threads_each_share_one_limit(tmp_path):
    path = str(tmp_path / "r")
    ps = [subprocess.Popen([sys.executable, "-c", _WORKER, path], cwd=REPO, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    outs = [[float(x) for x in p.communicate(timeout=120)[0].split()] for p in ps]
    assert [len(o) for o in outs] == [7, 7]
    # 2 at once, then one per 0.4 s, counted from before the first was asked for: a slow computer
    # can only make the last one later.
    assert max(map(max, outs)) - min(o[0] for o in outs) >= 10 * 0.4 - 0.05


# --- answers on disk -------------------------------------------------------

def test_store_reads_only_what_is_whole_and_young(tmp_path):
    t = [1000.0]
    s = store.Store("names", str(tmp_path), lambda: t[0])
    s.put("k", ["ö"])
    assert s.get("k", 60) == ["ö"] and s.get("other", 60) is None
    t[0] = 1061.0
    assert s.get("k", 60) is None
    t[0] = 10.0
    assert s.get("k", 60) is None     # the clock was set back
    (path,) = (tmp_path / "names").iterdir()
    path.write_text('{"key": "k", "at":', encoding="utf-8")
    assert s.get("k", 1e9) is None


def test_two_processes_write_the_store_at_once(tmp_path):
    code = "import sys\nfrom works.store import Store\ns = Store('names', sys.argv[1])\n" \
           "for i in range(25):\n s.put(f'{sys.argv[2]}{i}', i); s.put('same', [sys.argv[2]] * 500)"
    ps = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path), n], cwd=REPO) for n in "ab"]
    assert [p.wait(120) for p in ps] == [0, 0]
    s = store.Store("names", str(tmp_path))
    assert all(s.get(f"{n}{i}", 600) == i for n in "ab" for i in range(25))
    assert s.get("same", 600) in (["a"] * 500, ["b"] * 500)


def test_prune_removes_old_answers_only(tmp_path):
    s = store.Store("names", str(tmp_path))
    s.put("old", 1)
    (old,) = (tmp_path / "names").iterdir()
    os.utime(old, (time.time() - 40 * 86400,) * 2)
    s.put("new", 2)
    store.prune(str(tmp_path))
    assert s.get("new", 60) == 2 and not old.exists()
    store.prune(str(tmp_path / "none"))


def test_prune_goes_on_after_a_file_it_cannot_delete(tmp_path, monkeypatch):
    s = store.Store("names", str(tmp_path))
    for i in range(4):
        s.put(str(i), i)
    unlink, tried = os.unlink, []

    def first_is_held(path):
        tried.append(path)
        if len(tried) == 1:
            raise PermissionError
        unlink(path)
    monkeypatch.setattr(store.os, "unlink", first_is_held)
    store.prune(str(tmp_path), time.time() + 40 * 86400)
    assert len(tried) == 4 and len(list((tmp_path / "names").iterdir())) == 1


def test_half_a_character_is_kept_or_ignored(tmp_path):
    s = store.Store("names", str(tmp_path))
    s.put("k", ["a\ud83d"])
    s.put("a\ud83d", 1)
    assert s.get("k", 60) == ["a\ud83d"] and s.get("a\ud83d", 60) is None


def test_cache_folder(monkeypatch):
    from aio_core import resumable
    assert resumable.cache_dir() == store.cache_root()
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    fresh = importlib.util.spec_from_file_location("works_store_copy", store.__file__)  # conftest.py replaced the real one's
    m = importlib.util.module_from_spec(fresh)
    fresh.loader.exec_module(m)
    assert m.cache_root() == os.path.join(os.path.expanduser("~"), ".aio-dl", "cache")
    monkeypatch.setenv("XDG_CACHE_HOME", os.path.join("x", "cache"))
    assert m.cache_root() == os.path.join("x", "cache", "AIO-Webtoon-Downloader")


# --- the databases ---------------------------------------------------------

class Response:
    def __init__(self, body, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def json(self):
        if isinstance(self.body, str):
            raise ValueError
        return self.body


@pytest.fixture
def answers(monkeypatch):
    sent, queue = [], []

    def send(method, url, **kw):
        sent.append((method, url, kw))
        return queue.pop(0)
    monkeypatch.setattr(http, "send", send)
    return sent, queue


def _entry(id, type="novel", **kw):
    return {"id": id, "state": "active", "merged_with": None, "type": type, "title": "Moth King",
            "native_title": "蛾の王", "romanized_title": "Ga no Ou", **kw}


def test_mangabaka(answers):
    from works.sources.mangabaka import MangaBaka
    sent, queue = answers
    queue.append(Response({"data": [
        _entry(7, secondary_titles={"en": [{"title": "King of Moths"}, {"title": "Moth King"}], "ko": None}, authors=["A. Writer"],
               artists=["B. Painter", "A. Writer"], year=2019, popularity={"global": {"current": 12}},
               source={"anilist": {"id": 99}, "kitsu": {"id": None}}, canonical_url="https://mangabaka.org/novel/7"),
        _entry(8, "other"), _entry(9, state="deleted"), _entry(10, merged_with=7), _entry(11, "manhwa", native_title=None)]}))
    found = MangaBaka().search("moth & king")
    assert found[0] == Work("mangabaka", "7", NOVEL, ("Moth King", "蛾の王", "Ga no Ou"), ("King of Moths",), ("A. Writer", "B. Painter"),
                            2019, 12.0, "https://mangabaka.org/novel/7", {"anilist": "99"})
    assert [(w.id, w.kind) for w in found] == [("7", NOVEL), ("8", ""), ("11", COMIC)]
    assert model.from_json(json.loads(json.dumps(model.to_json(found[0])))) == found[0]
    (method, url, kw), = sent
    assert (method, kw["params"]) == ("GET", {"q": "moth & king", "limit": 10})
    assert re.fullmatch(r"AIO-Webtoon-Downloader/\S+ \(\+https://github\.com/\S+\)", kw["headers"]["User-Agent"])
    queue.append(Response({"data": [{"relation_type": "source", "series": _entry(12)}, {"relation_type": "other", "series": _entry(13, state="x")}]}))
    assert [(label, w.id) for label, w in MangaBaka().related(found[2])] == [("source", "12")]


@pytest.mark.parametrize("bad", [
    {"secondary_titles": [1]}, {"popularity": 5}, {"popularity": {"global": {"current": "many"}}}, {"source": [1]}, {"type": ["novel"]}, {"authors": "John"}])
def test_an_unreadable_row_costs_only_itself(answers, bad):
    from works.sources.mangabaka import MangaBaka
    _, queue = answers
    row = _entry(1, **{"artists": ["B"], **bad})
    queue += [Response({"data": [row, _entry(2)]}), Response({"data": [row]}), Response({"data": []})]
    assert [w.id for w in MangaBaka().search("x")] == ["2"]
    with pytest.raises(http.Failed):  # not "nothing found", which would be stored
        MangaBaka().search("x")
    assert MangaBaka().search("x") == []


def test_anilist(answers):
    from works.sources.anilist import AniList
    sent, queue = answers
    media = {"id": 5, "idMal": 6, "type": "MANGA", "format": "NOVEL", "siteUrl": "u", "popularity": 1000, "synonyms": ["King of Moths"],
             "title": {"romaji": "Ga no Ou", "english": None, "native": "蛾の王"}, "startDate": {"year": 2019},
             "staff": {"edges": [{"role": "Story", "node": {"name": {"full": "A. Writer"}}}, {"role": "Lettering", "node": {"name": {"full": "X"}}}]}}
    queue.append(Response({"data": {"Page": {"media": [media, {**media, "id": 4, "format": "MANGA", "popularity": 3000}]}}}))
    novel, comic = AniList().search("ga")
    assert (novel.kind, novel.main, novel.other, novel.authors, novel.year) == (NOVEL, ("蛾の王", "Ga no Ou"), ("King of Moths",), ("A. Writer",), 2019)
    assert comic.kind == COMIC and novel.rank / comic.rank == pytest.approx(3)
    queue.append(Response({"data": {"Media": {"relations": {"edges": [
        {"relationType": "SOURCE", "node": media}, {"relationType": "ADAPTATION", "node": {**media, "type": "ANIME"}}]}}}}))
    assert [(label, w.id) for label, w in AniList().related(comic)] == [("source", "5")]
    queue.append(Response({"errors": [{"message": "no"}], "data": None}))
    with pytest.raises(http.Failed):
        AniList().search("ga")


@pytest.mark.parametrize("response, wait", [
    (Response({}, 429, {"Retry-After": "17"}), 17), (Response({}, 429), 60), (Response({}, 429, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}), 60),
    (Response({}, 503), None), (Response("<html>"), None)])
def test_no_answer(answers, response, wait):
    answers[1].append(response)
    with pytest.raises(http.Failed) as e:
        http.ask("GET", "https://h.test")
    assert getattr(e.value, "retry_after_s", None) == wait


def test_which_sources(monkeypatch, capsys):
    monkeypatch.delenv("AIO_NAMES_SOURCES")
    assert [s.name for s in sources.configured()] == ["mangabaka", "anilist"]
    assert [s.name for s in sources.configured(["anilist"])] == ["anilist"] and sources.configured([]) == []
    monkeypatch.setenv("AIO_NAMES_SOURCES", "none")
    assert sources.configured(["anilist"]) == []
    monkeypatch.setenv("AIO_NAMES_SOURCES", "mangabaka, nosuch")
    assert [s.name for s in sources.configured()] == ["mangabaka"] and "nosuch" in capsys.readouterr().err


def test_a_run_without_anilist_never_loads_it_and_the_package_stays_a_leaf():
    code = "import sys, works.resolve, works.sources as s\nassert [x.name for x in s.configured()] == ['mangabaka']\n" \
           "print([m for m in sys.modules if m.split('.')[0] in ('sites', 'novels', 'aio_core') or 'anilist' in m])"
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, env={**os.environ, "AIO_NAMES_SOURCES": "mangabaka"}, capture_output=True, text=True)
    assert out.stdout.strip() == "[]", out.stderr


def test_answers_from_a_file(tmp_path, monkeypatch, make):
    f = tmp_path / "f.json"
    f.write_text(json.dumps({"search": {"Moth King": [{"id": "c", "kind": COMIC, "main": ["Moth King"]}]},
                             "related": {"c": [["source", {"id": "n", "kind": NOVEL, "main": ["Ga"]}]]}}), encoding="utf-8")
    monkeypatch.setenv("AIO_NAMES_SOURCES", f"fixture:{f}")
    assert ids(make(*sources.configured()).ask("Moth King", NOVEL).result()) == ["n"]


# --- what else uses the package --------------------------------------------

def test_the_enrichment_sends_what_it_sent_before(answers, monkeypatch):
    from sites import external_metadata as em
    slept = []
    monkeypatch.setattr(em.time, "sleep", slept.append)
    sent, queue = answers
    queue += [Response({}, 429, {"Retry-After": "2"}), Response({}, 502), Response({"data": {"Media": {"id": 1}}})]
    assert em._fetch_by_id(1) == {"id": 1} and slept == [2.0, 0.7]
    assert sent[0] == sent[2] == ("POST", "https://graphql.anilist.co", {
        "json": {"query": em._QUERY_BY_ID, "variables": {"id": 1}}, "timeout": 15,
        "headers": {"Content-Type": "application/json", "Accept": "application/json"}})


def test_both_apps_pack_it():
    for path in ("UI-source/scripts/prepare-src.js", "android/app/build.gradle.kts"):
        with open(os.path.join(REPO, path), encoding="utf-8") as f:
            assert '"works"' in f.read(), path
