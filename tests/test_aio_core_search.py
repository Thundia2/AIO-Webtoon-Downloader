"""P3 S5: cross-site search in the app core (aio_core/search.py).

Two kinds of proof:
- ORACLE: the original JavaScript at git 1d8e8b5 (tests/js/old_search.js runs
  searcher.js buildSearchArgs + its close handler, useSearch.js's option merge
  and foldSiteHealth, main.js's network cap, find-sources' _searchOptions) on
  the same cases as the Python port; argv, shown options, multi-source flag,
  health folds and error messages must be equal. Plus the line hygiene: what
  searcher.js logged vs what today's engine-host.js streams for the same bytes.
- SESSION: the Search tab's session and Device Sync's find op against the REAL
  engine scheduler (aio_core/engine.py) with a fake host whose processes end
  when the test says so: newest wins, cancel, lines, the done event and site
  health, persistence + interrupted restore, the sync lane's wait rule.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import threading
import time
from concurrent.futures import Future
from pathlib import Path

import pytest

from aio_core import search as S
from aio_core.engine import Engine

REPO = Path(__file__).resolve().parent.parent
HARNESS = REPO / "tests" / "js" / "old_search.js"
REV = "1d8e8b5"
NODE = shutil.which("node")


def _have_rev() -> bool:
    return subprocess.run(["git", "cat-file", "-e", f"{REV}^{{commit}}"], cwd=REPO,
                          capture_output=True).returncode == 0


needs_oracle = pytest.mark.skipif(not NODE or not _have_rev(), reason=f"needs node and git {REV}")


def _num(v):
    """JSON numbers as one type: JS writes 1.2345678901234568e+20 as
    123456789012345680000, which Python reads back as an int."""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, list):
        return [_num(x) for x in v]
    if isinstance(v, dict):
        return {k: _num(x) for k, x in v.items()}
    return v


def old_js(tmp, **payload) -> dict:
    out = subprocess.run([NODE, str(HARNESS)], input=json.dumps({"rev": REV, "tmp": str(tmp), **payload}),
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert out.returncode == 0, out.stderr[-3000:]
    return json.loads(out.stdout)


# ── case generators (JSON values only: everything crosses IPC as JSON) ──

_VALUES = [None, True, False, 0, 1, 2, 2.5, -0.0, 1e21, 1.5e-7, 123456789012345680000.0, "", "en", "0", " x ",
           [], ["asura"], ["a", None, 3, True], {}, {"a": 1}]
_OPT_KEYS = ["searchLanguage", "searchTimeout", "searchMinMatch", "searchParallelism", "multiSourceQualityMin",
             "seededOnly", "multiSource", "collapseSplits", "disabledSites", "enableMlRating", "unknownKey"]
_LEVELS = ["high", "balanced", "low", "unlimited", "HIGH", "Low", None, 3, "weird", ""]


def _rand_opts(r: random.Random) -> dict:
    return {k: r.choice(_VALUES) for k in r.sample(_OPT_KEYS, r.randint(0, len(_OPT_KEYS)))}


def _rand_settings(r: random.Random) -> dict:
    s: dict = {}
    if r.random() < 0.7:
        s["collapseSplits"] = r.choice([True, False, None, 1, "true"])
    if r.random() < 0.7:
        s["disabledSites"] = r.choice([[], ["asura"], ["a", "b"], None, "asura", 0, ["x", None]])
    if r.random() < 0.8:
        s["networkLimit"] = r.choice(_LEVELS)
    if r.random() < 0.8:
        s["searchOpts"] = r.choice([None, "", 0, "str", [], [1, 2], {}, _rand_opts(r)])
    return s


HAND_TAB = [
    ({}, {}),
    ({"collapseSplits": True, "disabledSites": ["asura", "comix"], "networkLimit": "balanced"},
     {"searchLanguage": "en", "searchTimeout": 30, "seededOnly": True, "multiSource": True, "searchParallelism": 8}),
    ({"disabledSites": ["asura"]}, {"disabledSites": ["comix"]}),  # the callout's explicit list wins
    ({"networkLimit": "low"}, {"searchParallelism": None}),
    ({"networkLimit": "unlimited"}, {"searchParallelism": 0, "searchMinMatch": 0.8}),
    ({"collapseSplits": "true"}, {"collapseSplits": True}),  # the tab's own value wins
    ({}, {"enableMlRating": True, "multiSourceQualityMin": 0.55}),  # no ML flag any more
]


@needs_oracle
def test_tab_and_sync_argv_match_old_js(tmp_path):
    def argv(query, opts):
        """Without the limit on sites, which the old code did not have."""
        out = S.build_search_args(query, opts)
        at = out.index("--search-max-sites") if "searchMaxSites" in opts else len(out)
        return out[:at] + out[at + 2:]
    r = random.Random(5)
    tab = [{"query": "Frieren", "settings": s, "opts": o} for s, o in HAND_TAB]
    tab += [{"query": r.choice(["One Piece", "  spaced  ", "Ébc ～"]), "settings": _rand_settings(r),
             "opts": _rand_opts(r)} for _ in range(500)]
    sync = [{"query": "Bungo Stray Dogs", "settings": {}},
            {"query": "q", "settings": {"searchOpts": {"seededOnly": False, "searchTimeout": 30}, "collapseSplits": True,
                                        "disabledSites": ["asura"], "networkLimit": "high"}},
            {"query": "q", "settings": {"searchOpts": {"multiSource": True}}}]
    sync += [{"query": "x", "settings": _rand_settings(r)} for _ in range(500)]
    old = old_js(tmp_path, tab=tab, sync=sync)
    for c, want in zip(tab, old["tab"]):
        shown = S.tab_options(c["settings"], c["opts"])
        assert _num(shown) == _num(want["shown"]), c
        assert argv(c["query"], S.tab_argv_options(c["settings"], shown)) == want["argv"], c
    for c, want in zip(sync, old["sync"]):
        opts = S.sync_options(c["settings"])
        assert argv(c["query"], opts) == want["argv"], c
        assert (opts.get("multiSource") is True) == want["multiSource"], c


def _rand_health(r: random.Random) -> dict:
    sites = ["asura", "comix", "mangafire", "weebcentral", "mangapill"]
    health = []
    for site in r.sample(sites, r.randint(0, 3)):
        h = {"site": site, "status": r.choice(["slow", "down", "busy", None])}
        for k, pool in (("reason", ["timeout", "", None]), ("fanout_s", [1.5, 0, None]), ("probe_s", [2, None]),
                        ("display_name", ["Asura", "", None]), ("host", ["x.example", None])):
            if r.random() < 0.6:
                h[k] = r.choice(pool)
        health.append(h)
    if r.random() < 0.1:
        health.append({"status": "down"})  # no site: skipped
    res: dict = {"site_health": health} if r.random() < 0.9 else {}
    if r.random() < 0.8:
        res["tested_sites"] = r.sample(sites, r.randint(0, len(sites)))
    return res


def test_a_needed_check_is_no_strike():
    prev = {"a": {"strikes": 1}}
    refused = S.fold_site_health({}, {"site_health": [{"site": "b", "status": "refused", "reason": "refused"}]}, 5)["b"]
    assert (refused["strikes"], refused["lastStatus"], refused["lastReason"]) == (2, "down", "refused")
    assert S.fold_site_health(prev, {"site_health": [{"site": "a", "status": "rate_limited"}], "tested_sites": []}, 5) == prev
    got = S.fold_site_health(prev, {"site_health": [{"site": "a", "status": "needs_check"}], "tested_sites": []}, 5)
    assert got == prev


def test_a_site_s_novels_never_strike_its_comics():
    comics = {"a": {"strikes": 1, "lastStatus": "slow"}}
    novel = {"site_health": [{"site": "a", "status": "slow", "kind": "novel"}], "tested_sites": []}
    got = S.fold_site_health(comics, novel, 5)
    assert got["a"] == comics["a"] and (got["novel:a"]["strikes"], got["novel:a"]["displayName"]) == (1, "a")
    assert set(S.fold_site_health(got, {"tested_sites": ["a"]}, 6)) == {"novel:a"}, "nor does the comics' answer clear them"
    assert set(S.fold_site_health(got, {"tested_sites": ["novel:a"]}, 6)) == {"a"}


@needs_oracle
def test_site_health_fold_matches_old_js(tmp_path):
    r = random.Random(7)
    cases, chains = [], []
    for _ in range(60):  # chains of folds, each step fed the previous OLD output
        chains.append([_rand_health(r) for _ in range(r.randint(1, 8))])
    # One oracle call per step depth: prev comes from the old JS itself.
    prevs = [{} for _ in chains]
    for depth in range(max(len(c) for c in chains)):
        idx = [i for i, c in enumerate(chains) if depth < len(c)]
        cases = [{"prev": prevs[i], "result": chains[i][depth], "now": 1000 + depth} for i in idx]
        old = old_js(tmp_path, health=cases)["health"]
        for i, c, want in zip(idx, cases, old):
            got = S.fold_site_health(c["prev"], c["result"], c["now"])
            assert _num(got) == _num(want), (c, got, want)
            prevs[i] = want
    assert S.fold_site_health({"a": {"strikes": 1}}, {}, 5) == {"a": {"strikes": 1}}  # prev itself


CLOSE_CASES = [
    {"exitCode": 0, "signal": None, "stdout": '{"candidates": [{"title": "x"}]}'},
    {"exitCode": 0, "signal": None, "stdout": '﻿ {"candidates": []}\n'},
    {"exitCode": 0, "signal": None, "stdout": "[1, 2]"},
    {"exitCode": 0, "signal": None, "stdout": ""},
    {"exitCode": 0, "signal": None, "stdout": "  \n\t "},
    {"exitCode": 0, "signal": None, "stdout": "Traceback (most recent call last): " + "x" * 300},
    {"exitCode": 0, "signal": None, "stdout": "not json 🙂 " + "é" * 250},
    {"exitCode": 0, "signal": None, "stdout": '{"a": NaN}'},
    {"exitCode": 0, "signal": None, "stdout": '{"a": 1} trailing'},
    {"exitCode": 1, "signal": None, "stdout": '{"candidates": []}'},
    {"exitCode": 2, "signal": None, "stdout": ""},
    {"exitCode": None, "signal": "SIGTERM", "stdout": ""},
    {"exitCode": None, "signal": "SIGKILL", "stdout": ""},
    {"exitCode": 1, "signal": None, "stdout": "", "cancel": True},  # taskkill /f: code 1, no signal
]


@needs_oracle
def test_result_reading_matches_old_searcher(tmp_path):
    old = old_js(tmp_path, close=CLOSE_CASES)["close"]
    for c, want in zip(CLOSE_CASES, old):
        reply = {"exitCode": c["exitCode"], "signal": c["signal"], "cancelled": bool(c.get("cancel")),
                 "stdout": c["stdout"], "spawnError": None}
        status, result, error = S.read_result(reply)
        if want["ok"]:
            assert (status, result) == ("done", want["value"]), c
        else:
            assert error == want["error"], c
            assert (status == "cancelled") == want["cancelled"], c


@needs_oracle
def test_streamed_lines_match_old_searcher(tmp_path):
    cases = [
        {"query": "Frieren", "opts": {"seededOnly": True, "disabledSites": ["a", "b"]},
         "chunks": ["[*] Searching 22 sites for 'Frieren'...\n[*] Probing", " image quality\n",
                    "\x1b[33mwarn\x1b[39m colour\r\n", "\n\n", "[*] --auto-pick selected x\n",
                    "[!] Error: boom\n", "Playwright noise: Target page, context or browser has been closed\n",
                    "tail without newline"]},
        {"query": "한국어 query", "opts": {"searchTimeout": 2.5}, "chunks": ["ok line\n", "chapter alignment 3/4\n"]},
    ]
    for c in cases:
        c["argv"] = S.build_search_args(c["query"], c["opts"])
    old = old_js(tmp_path, lines=cases)["lines"]
    for c, pair in zip(cases, old):
        assert pair["old"][0]["line"].startswith("$ python -u aio-dl.py --search "), pair
        assert pair["now"] == pair["old"], c


def test_capped_parallelism_uses_the_shared_presets():
    from aio_core.argv import NETWORK_PRESETS
    assert S.capped_parallelism(9, "unlimited") == 9
    assert S.capped_parallelism(None, None) is None
    for lvl, p in NETWORK_PRESETS.items():
        assert S.capped_parallelism(9, lvl.upper()) == p["searchParallelism"]
        assert S.max_sites({"networkLimit": lvl}) == {"searchMaxSites": p["searchMaxSites"]}
    assert S.max_sites({}) == {} == S.max_sites({"networkLimit": "unlimited"})
    assert [NETWORK_PRESETS[lvl]["searchMaxSites"] for lvl in ("low", "balanced", "high")] == [4, 8, 16]  # user decision


def test_a_look_up_without_an_age_leaves_it_to_the_engine():
    assert S.build_search_args("x", {"namesLookup": True})[-1] == "--names-lookup"


def test_the_user_ends_a_sites_pause(rig):
    from novels import pauses
    _, _, svc, _, _ = rig
    for _ in range(pauses.AFTER):
        pauses.failed("lnori")
    assert pauses.paused("lnori")
    assert call(svc, "core.search.askSite", site="lnori") == {"ok": True} and not pauses.paused("lnori")
    with pytest.raises(ValueError):
        call(svc, "core.search.askSite", site="")


# ── the session against the real scheduler ──

class FakeHost:
    """host.engine.exec / cancel: an exec stays open until finish() or a cancel."""

    def __init__(self):
        self.execs: dict = {}  # opId → (params, Future)
        self.lock = threading.Lock()
        self.cv = threading.Condition(self.lock)

    def request(self, method, params):
        f: Future = Future()
        if method == "host.engine.exec":
            with self.cv:
                self.execs[params["opId"]] = (params, f)
                self.cv.notify_all()
            return f
        if method == "host.engine.cancel":
            with self.lock:
                entry = self.execs.get(params["opId"])
            if entry and not entry[1].done():
                entry[1].set_result({"exitCode": 1, "signal": None, "cancelled": True, "stdout": ""})
            f.set_result({"ok": True})
            return f
        f.set_exception(RuntimeError(method))
        return f

    def wait_exec(self, n, timeout=5):
        end = time.time() + timeout
        with self.cv:
            while len(self.execs) < n:
                left = end - time.time()
                assert left > 0, f"only {len(self.execs)} execs"
                self.cv.wait(left)
        return list(self.execs.values())[n - 1][0]

    def finish(self, op_id, reply):
        self.execs[op_id][1].set_result({"exitCode": 0, "signal": None, "cancelled": False, **reply})


class Events:
    def __init__(self):
        self.items: list = []
        self.cv = threading.Condition()

    def __call__(self, method, params):
        with self.cv:
            self.items.append((method, json.loads(json.dumps(params))))
            self.cv.notify_all()

    def of(self, method, kind=None):
        with self.cv:
            return [p for m, p in self.items if m == method and (kind is None or p.get("kind") == kind)]

    def wait(self, pred, timeout=5):
        end = time.time() + timeout
        with self.cv:
            while not pred(self):
                left = end - time.time()
                if left <= 0:
                    raise AssertionError(f"timed out; events: {self.items}")
                self.cv.wait(left)


@pytest.fixture
def rig(tmp_path):
    host, ev = FakeHost(), Events()
    engine = Engine(host.request)
    stored = {"collapseSplits": True, "disabledSites": ["asura"], "networkLimit": "low",
              "searchOpts": {"multiSource": True, "searchTimeout": 30}}
    svc = S.Search(str(tmp_path), engine, lambda: stored, ev)
    svc.adopted("session-1")
    svc.methods()["core.search.state"]({}).result(5)  # adopt has run
    yield host, ev, svc, engine, stored
    svc.stop()
    engine.stop()


def call(svc, method, **p):
    r = svc.methods()[method](p)
    return r.result(5) if isinstance(r, Future) else r


def test_search_runs_streams_and_finishes(rig, tmp_path):
    host, ev, svc, engine, _ = rig
    sid = call(svc, "core.search.start", query="Frieren", opts={"seededOnly": True})["searchId"]
    params = host.wait_exec(1)
    assert params["kind"] == "search" and params["owner"] == "search-tab" and params["stream"] is True
    assert params["argv"] == ["--search", "Frieren", "--search-json", "--search-parallelism", "2", "--search-max-sites", "4", "--seeded-only",
                              "--collapse-splits", "--disable-sites", "asura", "--search-stream"]
    started = ev.of("search.progress", "started")[0]
    assert started["opts"] == {"collapseSplits": True, "disabledSites": ["asura"], "seededOnly": True}
    engine.lines({"opId": params["opId"], "lines": [{"line": "$ python …", "level": "info"},
                                                    {"line": "[*] Searching", "level": "info"}]})
    ev.wait(lambda e: e.of("search.progress", "lines"))
    result = {"candidates": [{"title": "F"}], "site_health": [{"site": "comix", "status": "down"}],
              "tested_sites": ["comix", "mangafire"]}
    host.finish(params["opId"], {"stdout": json.dumps(result)})
    ev.wait(lambda e: e.of("search.progress", "done"))
    done = ev.of("search.progress", "done")[0]
    assert done["searchId"] == sid and done["status"] == "done" and done["results"] == result
    assert done["siteHealth"]["comix"]["strikes"] == 2
    snap = call(svc, "core.search.state")
    assert snap["search"]["status"] == "done" and [l["line"] for l in snap["logs"]] == ["$ python …", "[*] Searching"]
    seqs = [p["seq"] for m, p in ev.items if m == "search.progress"]
    assert seqs == sorted(seqs) and snap["seq"] == seqs[-1]


def _streaming(rig, query="Frieren"):
    """A started search: (its op id, record(**fields) that sends one and waits for its event)."""
    host, ev, svc, engine, _ = rig
    n = len(host.execs)
    call(svc, "core.search.start", query=query, opts={})
    op_id = host.wait_exec(n + 1)["opId"]

    def record(**fields):
        seen = len(ev.of("search.progress"))
        engine.record({"opId": op_id, "record": fields})
        ev.wait(lambda e: len(e.of("search.progress")) > seen)
        return ev.of("search.progress")[-1]
    return op_id, record


WALLED = [{"site": "walled", "label": "Walled", "state": "passing"}]


def test_results_grow_after_the_search_is_done(rig):
    host, ev, svc, engine, _ = rig
    op_id, record = _streaming(rig)
    first = {"candidates": [], "site_health": [{"site": "slow", "status": "down"}, {"site": "walled", "status": "needs_check"}],
             "tested_sites": ["slow"]}
    e = record(results=first, waiting=WALLED)
    assert (e["kind"], e["status"], e["results"], e["waiting"]) == ("done", "done", first, WALLED)
    assert e["siteHealth"]["slow"]["strikes"] == 2

    e = record(waiting=[{**WALLED[0], "state": "searching"}])
    assert e["kind"] == "waiting" and "results" not in e and e["waiting"][0]["state"] == "searching"

    # a log line of the wait is still the search's
    engine.lines({"opId": op_id, "lines": [{"line": "[*] Check pass: walled", "level": "info"}]})
    ev.wait(lambda e: e.of("search.progress", "lines"))

    # The slow site answered after all: its strikes are taken back, not added to.
    more = {"candidates": [{"title": "F"}], "site_health": [], "tested_sites": ["slow", "walled"]}
    e = record(results=more, waiting=[])
    assert e["results"] == more and e["siteHealth"] == {}

    host.finish(op_id, {"stdout": ""})
    engine.call(lambda: None).result(5)
    snap = call(svc, "core.search.state")["search"]
    assert (snap["status"], snap["results"], snap["error"], snap["waiting"]) == ("done", more, None, [])
    assert call(svc, "core.search.cancel") == {"ok": True, "wasRunning": False}


@pytest.mark.parametrize("end", ["stop", "crash"])
def test_a_wait_that_ends_early_keeps_the_results(rig, end):
    host, ev, svc, _engine, _ = rig
    op_id, record = _streaming(rig)
    record(results={"candidates": [{"title": "F"}]}, waiting=WALLED)
    if end == "stop":
        assert call(svc, "core.search.cancel") == {"ok": True, "wasRunning": True}  # FakeHost answers it
    else:
        host.finish(op_id, {"exitCode": 1})
    ev.wait(lambda e: any(p["waiting"] == [] for p in e.of("search.progress", "waiting")))
    snap = call(svc, "core.search.state")["search"]
    assert snap["status"] == "done" and snap["results"] == {"candidates": [{"title": "F"}]} and snap["waiting"] == []


FIRST = {"candidates": [], "novels": [{"title": "N"}], "pending": ["comics"], "novel_errors": []}


def test_a_running_search_shows_what_it_has(rig):
    """The novels of a search for both kinds, while the comics are searched."""
    host, ev, svc, engine, _ = rig
    op_id, record = _streaming(rig)
    e = record(results=FIRST, waiting=WALLED, more="work")
    assert (e["kind"], e["results"], e["waiting"]) == ("partial", FIRST, WALLED) and "siteHealth" not in e
    snap = call(svc, "core.search.state")["search"]
    assert (snap["status"], snap["results"]) == ("running", FIRST) and "endedAt" not in snap
    e = record(waiting=[], more="work")
    assert e["kind"] == "waiting" and call(svc, "core.search.state")["search"]["status"] == "running"

    whole = {"candidates": [{"title": "F"}], "novels": [{"title": "N"}], "site_health": [{"site": "slow", "status": "down"}]}
    e = record(results=whole, waiting=[])
    assert (e["kind"], e["status"], e["results"]) == ("done", "done", whole) and e["siteHealth"]["slow"]["strikes"] == 2


def _flags(engine, op_id):
    def read():
        op = engine.model.running[op_id]
        return op.delivered, op.idle
    return engine.call(read).result(5)


def test_only_a_search_at_work_holds_device_sync_and_its_place(rig):
    """A person, then work, then the end. What only waits may be ended for something else (idle)."""
    _host, _ev, svc, engine, _ = rig
    op_id, record = _streaming(rig)
    person = [{**WALLED[0], "state": "person"}]
    e = record(results=FIRST, waiting=person, more="person")
    assert e["kind"] == "partial" and _flags(engine, op_id) == (True, True)
    record(waiting=[], more="work")
    assert _flags(engine, op_id) == (False, False)
    record(waiting=person, more="work")
    assert _flags(engine, op_id) == (False, False), "a check beside the work is no reason to end it"
    e = record(waiting=[])
    assert (e["kind"], e["status"], e["results"]) == ("done", "done", FIRST), "nothing new is an end too"
    assert _flags(engine, op_id) == (True, False)


@pytest.mark.parametrize("end,status", [("cancel", "cancelled"), ("crash", "error"), ("silence", "error"), ("answer", "done")])
def test_a_running_search_that_ends_keeps_what_was_shown(rig, end, status):
    host, ev, svc, _engine, _ = rig
    op_id, record = _streaming(rig)
    record(results=FIRST, waiting=WALLED, more="work")
    if end == "cancel":
        assert call(svc, "core.search.cancel") == {"ok": True, "wasRunning": True}
    else:  # "answer": an install without a browser prints the end as one answer, not as a record
        host.finish(op_id, {"crash": {"exitCode": 1}, "silence": {"stdout": ""}, "answer": {"stdout": '{"candidates": [1]}'}}[end])
    ev.wait(lambda e: e.of("search.progress", "done"))
    e = ev.of("search.progress", "done")[0]
    kept = {"candidates": [1]} if end == "answer" else FIRST
    assert (e["status"], e["results"], e["waiting"], bool(e["error"])) == (status, kept, [], status != "done")
    snap = call(svc, "core.search.state")["search"]
    assert (snap["status"], snap["results"], snap["waiting"]) == (status, kept, [])


def test_a_record_just_before_the_end_is_not_lost(rig):
    """Both come down one pipe; the record must not be overtaken by the reply."""
    host, ev, svc, engine, _ = rig
    for n in range(20):
        op_id, _record = _streaming(rig, f"q{n}")
        engine.record({"opId": op_id, "record": {"results": {"n": n}, "waiting": []}})
        host.finish(op_id, {"stdout": ""})
        ev.wait(lambda e: any(p["results"] == {"n": n} for p in e.of("search.progress", "done")))
    assert not [p for p in ev.of("search.progress", "done") if p["status"] == "error"]


def test_a_newer_search_ends_the_wait_of_the_older(rig):
    host, ev, svc, engine, _ = rig
    old, record = _streaming(rig, "old")
    record(results={"q": "old"}, waiting=WALLED)
    call(svc, "core.search.start", query="new", opts={})
    engine.record({"opId": old, "record": {"results": {"q": "late"}, "waiting": []}})
    host.wait_exec(2)
    snap = call(svc, "core.search.state")["search"]
    assert (snap["query"], snap["status"], snap["results"], snap["waiting"]) == ("new", "running", None, [])


def test_non_json_stdout_is_an_error(rig):
    host, ev, svc, _, _ = rig
    call(svc, "core.search.start", query="q", opts={})
    params = host.wait_exec(1)
    host.finish(params["opId"], {"stdout": "log\n{\"candidates\": []}"})
    ev.wait(lambda e: e.of("search.progress", "done"))
    done = ev.of("search.progress", "done")[0]
    assert done["status"] == "error" and done["error"].startswith("Search produced non-JSON stdout (")


def test_newest_search_wins(rig):
    host, ev, svc, _, _ = rig
    a = call(svc, "core.search.start", query="old", opts={})["searchId"]
    pa = host.wait_exec(1)
    b = call(svc, "core.search.start", query="new", opts={})["searchId"]
    pb = host.wait_exec(2)  # granted once the old one's cancel reply lands
    assert host.execs[pa["opId"]][1].result(5)["cancelled"] is True
    ev.wait(lambda e: e.of("search.progress", "started")[-1]["searchId"] == b)
    host.finish(pb["opId"], {"stdout": '{"candidates": []}'})
    ev.wait(lambda e: e.of("search.progress", "done"))
    dones = ev.of("search.progress", "done")
    assert [d["searchId"] for d in dones] == [b], "the replaced search reports nothing"
    assert a != b


def test_cancel_and_clear_logs(rig):
    host, ev, svc, _, _ = rig
    call(svc, "core.search.start", query="q", opts={})
    host.wait_exec(1)
    assert call(svc, "core.search.cancel") == {"ok": True, "wasRunning": True}
    ev.wait(lambda e: e.of("search.progress", "done"))
    assert ev.of("search.progress", "done")[0]["status"] == "cancelled"
    assert ev.of("search.progress", "done")[0]["error"] == "Search cancelled"
    assert call(svc, "core.search.cancel") == {"ok": True, "wasRunning": False}
    call(svc, "core.search.clearLogs")
    assert ev.of("search.progress", "logsCleared") and call(svc, "core.search.state")["logs"] == []


def test_restart_restores_an_interrupted_search(rig, tmp_path):
    host, ev, svc, _, _ = rig
    sid = call(svc, "core.search.start", query="q", opts={})["searchId"]
    host.wait_exec(1)
    svc._ex.submit(svc._write).result(5)  # what a debounced write would have left
    # A second core of the same app session (the first one's process died with it).
    host2, ev2 = FakeHost(), Events()
    eng2 = Engine(host2.request)
    svc2 = S.Search(str(tmp_path), eng2, lambda: {}, ev2)
    try:
        svc2.adopted("session-1")
        ev2.wait(lambda e: e.of("search.progress", "snapshot"))
        snap = ev2.of("search.progress", "snapshot")[0]["snapshot"]
        assert snap["search"]["searchId"] == sid and snap["search"]["status"] == "error"
        assert snap["search"]["interrupted"] is True and "interrupted" in snap["search"]["error"]
        nxt = call(svc2, "core.search.start", query="again", opts={})["searchId"]
        assert int(nxt.split("_")[1]) > int(sid.split("_")[1]), "ids never repeat in an app session"
    finally:
        svc2.stop()
        eng2.stop()
    # A new app session starts empty.
    svc3 = S.Search(str(tmp_path), eng2, lambda: {}, Events())
    svc3.adopted("session-2")
    assert call(svc3, "core.search.state")["search"]["status"] == "idle"
    svc3.stop()


def test_a_core_that_dies_mid_search_keeps_what_was_shown(rig, tmp_path):
    _host, _ev, _svc, _engine, _ = rig
    _op_id, record = _streaming(rig)
    record(results=FIRST, waiting=WALLED, more="work")
    call(_svc, "core.search.state")  # the record is written after its event
    ev2 = Events()
    eng2 = Engine(FakeHost().request)
    svc2 = S.Search(str(tmp_path), eng2, lambda: {}, ev2)
    try:
        svc2.adopted("session-1")
        ev2.wait(lambda e: e.of("search.progress", "snapshot"))
        s = ev2.of("search.progress", "snapshot")[0]["snapshot"]["search"]
        assert (s["status"], s["results"], s["waiting"]) == ("error", FIRST, [])
    finally:
        svc2.stop()
        eng2.stop()


def test_sync_find_waits_for_the_tab_search_and_reports(rig):
    host, ev, svc, engine, _ = rig
    call(svc, "core.search.start", query="tab", opts={})
    tab = host.wait_exec(1)
    assert call(svc, "core.search.find", opId="f1", query="Sync Q") == {"accepted": True}
    time.sleep(0.2)
    assert len(host.execs) == 1, "a Device Sync search waits while a Search-tab search exists"
    host.finish(tab["opId"], {"stdout": '{"candidates": []}'})
    find = host.wait_exec(2)
    assert find["owner"] == "sync" and find["stream"] is False
    assert find["argv"] == S.build_search_args("Sync Q", S.sync_options(rig[4]))
    host.finish(find["opId"], {"stdout": '{"candidates": [1]}'})
    ev.wait(lambda e: e.of("search.found"))
    assert ev.of("search.found")[0] == {"opId": "f1", "ok": True, "result": {"candidates": [1]}, "multiSource": True}


def test_sync_find_waits_for_a_sweep_and_cancels(rig):
    host, ev, svc, engine, _ = rig
    engine.set_flag("sweep_active", True)
    call(svc, "core.search.find", opId="f2", query="q")
    time.sleep(0.2)
    assert not host.execs
    call(svc, "core.search.cancelFind")
    ev.wait(lambda e: e.of("search.found"))
    assert ev.of("search.found")[0] == {"opId": "f2", "ok": False, "cancelled": True, "error": "Search cancelled"}


def test_sync_find_leaves_out_what_was_taken_out_of_its_series(rig, tmp_path, monkeypatch):
    host, _, svc, _, stored = rig
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    entries = [{"kind": "comic", "site": "a", "url": "https://a/x", "query": "q", "work": ""}]
    stored.update(namesLookup=True, notThisSeries=entries)
    call(svc, "core.search.find", opId="f3", query="q")
    argv = host.wait_exec(1)["argv"]
    assert "--names-sweep" in argv
    with open(argv[argv.index("--not-this-series") + 1], encoding="utf-8") as f:
        assert json.load(f) == entries


def test_sync_argv_is_find_sources_rule(rig):
    _, _, _, _, stored = rig
    assert S.build_search_args("Sync Q", S.sync_options(stored)) == [
        "--search", "Sync Q", "--search-json", "--search-timeout", "30", "--search-parallelism", "2",
        "--search-max-sites", "4", "--seeded-only", "--multi-source", "--collapse-splits", "--disable-sites", "asura"]


def test_bad_queries_are_refused(rig):
    _, _, svc, _, _ = rig
    for q in (None, "", "   ", 5):
        with pytest.raises(ValueError):
            call(svc, "core.search.start", query=q, opts={})
        with pytest.raises(ValueError):
            call(svc, "core.search.find", opId="x", query=q)


# ── "Compare chapters" ──

ROW = {"kind": "comic", "title": "F", "language": "en", "sources": [{"site": "mangafire", "url": "u"}, {"site": "b", "url": "v"}]}


def test_a_comparison_runs_beside_the_search_and_answers(rig):
    host, ev, svc, engine, _ = rig
    call(svc, "core.search.start", query="Frieren")
    host.wait_exec(1)
    call(svc, "core.search.compare", opId="o1", key="k", row=ROW)
    params = host.wait_exec(2)
    flag, path, *rest = params["argv"]
    assert (params["kind"], flag, rest) == ("compare", "--compare-chapters", ["--collapse-splits"])
    with open(path, encoding="utf-8") as f:
        assert json.load(f) == ROW
    assert engine.model.running[params["opId"]].holds == ("profile:mangafire",)
    host.finish(params["opId"], {"stdout": "[*] log\n" + json.dumps({"compare": {"kind": "comic", "map": None, "unread": []}})})
    ev.wait(lambda e: e.of("ops.done"))
    assert ev.of("ops.done") == [{"opId": "o1", "ok": True, "result": {"compare": {"kind": "comic", "map": None, "unread": []}}}]
    assert not os.path.exists(path)


@pytest.mark.parametrize("end", ["close", "search"])
def test_a_comparison_ends_with_its_panel_or_a_new_search(rig, end):
    host, ev, svc, _, _ = rig
    for n in (1, 2):
        call(svc, "core.search.compare", opId=f"o{n}", key=f"k{n}", row=ROW)
    path = host.wait_exec(1)["argv"][1]
    if end == "close":
        call(svc, "core.search.cancelCompare", key="k1")
        ev.wait(lambda e: e.of("ops.done"))
        assert host.wait_exec(2)["kind"] == "compare", "the next one waits for its turn"
        call(svc, "core.search.cancelCompare", key="k2")
    else:
        call(svc, "core.search.start", query="Other")
    ev.wait(lambda e: len(e.of("ops.done")) == 2)
    assert {p["opId"]: p["result"] for p in ev.of("ops.done")} == {"o1": {"cancelled": True}, "o2": {"cancelled": True}}
    assert not os.path.exists(path)


def test_a_comparison_asks_the_references_of_its_kind(rig):
    """A comic's: one more list of the collapse. A novel's: shown beside the sites (aio_core/reference.py)."""
    host, _, svc, _, stored = rig
    stored.update(chapterReference={"mangadex": True}, novelReference={"ranobedb": True})

    def tail(n, row):
        call(svc, "core.search.compare", opId=f"o{n}", key=f"k{n}", row=row)
        params = host.wait_exec(n)
        host.finish(params["opId"], {"stdout": json.dumps({"compare": {"kind": row["kind"], "map": None, "unread": []}})})
        return params["argv"][2:]

    assert tail(1, ROW) == ["--collapse-splits", "--chapter-reference", "mangadex"]
    assert tail(2, {**ROW, "kind": "novel"}) == ["--collapse-splits", "--novel-reference", "ranobedb"]
    stored["collapseSplits"] = False
    assert tail(3, ROW) == []


def test_a_comparison_that_fails_says_why(rig):
    host, ev, svc, _, _ = rig
    call(svc, "core.search.compare", opId="o", key="k", row=ROW)
    host.finish(host.wait_exec(1)["opId"], {"exitCode": 1, "stderrTail": "boom"})
    ev.wait(lambda e: e.of("ops.done"))
    assert ev.of("ops.done")[0]["result"] == {"error": "boom"}
    with pytest.raises(ValueError):
        call(svc, "core.search.compare", opId="o", key="k", row={"kind": "comic"})
