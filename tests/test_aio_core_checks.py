"""aio_core/checks.py: the "Pass the check" window as an engine op, and its state."""

from __future__ import annotations

import pytest

from aio_core.checks import Checks, host_of
from aio_core.engine import Engine

from tests.test_aio_core_engine import Events, FakeHost

A, B = "https://www.a.test/search?q=x", "https://b.test/"
OK = {"exitCode": 0, "stdout": ""}


@pytest.fixture
def world():
    host, ev = FakeHost(), Events()
    eng = Engine(host.request)
    checks = Checks(eng, ev, now_ms=lambda: 7)
    yield checks, eng, host, ev
    eng.stop()


def call(checks, method, **p):
    return checks.methods()["core.checks." + method](p)


def states(ev):
    return [{s["host"]: s["state"] for s in p["sites"]} for _m, p in ev.items]


def test_one_window_for_all_sites_and_each_answer_at_once(world):
    checks, eng, host, ev = world
    passed = []
    checks.on_passed.append(passed.append)
    assert call(checks, "pass", pages=[A, B, "https://a.test/other", "file:///c", None]) == {"ok": True, "opened": 2}
    (params, fut), = host.wait_exec()
    assert params["argv"] == ["--pass-checks", A, B] and params["stream"] is True
    ev.wait(lambda _: states(ev)[-1] == {"a.test": "open", "b.test": "open"})
    assert states(ev)[0] == {"a.test": "waiting", "b.test": "waiting"}
    assert call(checks, "pass", pages=[B]) == {"ok": True, "opened": 0}, "it is open"
    eng.record({"opId": params["opId"], "record": {"page": A, "passed": True, "why": ""}})
    ev.wait(lambda _: states(ev)[-1] == {"a.test": "passed", "b.test": "open"})
    eng.record({"opId": params["opId"], "record": {"page": B, "passed": False, "why": "it was closed"}})
    ev.wait(lambda _: states(ev)[-1]["b.test"] == "failed")
    eng.call(lambda: None).result(5)
    assert passed == ["a.test"]
    n = len(ev.items)
    fut.set_result(OK)
    eng.call(lambda: None).result(5)
    snap = call(checks, "state")
    assert len(ev.items) == n and snap["seq"] == ev.items[-1][1]["seq"] == n
    assert snap["sites"] == [{"host": "a.test", "page": A, "state": "passed", "why": "", "at": 7},
                             {"host": "b.test", "page": B, "state": "failed", "why": "it was closed", "at": 7}]
    assert call(checks, "pass", pages=[B])["opened"] == 1, "a second try"


@pytest.mark.parametrize("reply, why", [
    ({"cancelled": True, "exitCode": None}, "cancelled"),
    ({"exitCode": 1, "stderrTail": "Traceback\nNo browser"}, "No browser"),
    ({"spawnError": "python not found"}, "The browser window could not start: python not found"),
])
def test_a_window_that_ends_early_says_why(world, reply, why):
    checks, _eng, host, ev = world
    call(checks, "pass", pages=[A])
    host.wait_exec()[0][1].set_result(reply)
    ev.wait(lambda _: states(ev)[-1] == {"a.test": "failed"})
    assert call(checks, "state")["sites"][0]["why"] == why


def test_nothing_to_open_is_refused(world):
    with pytest.raises(ValueError):
        call(world[0], "pass", pages=["javascript:alert(1)", ""])


def test_a_new_core_says_so(world):
    checks, eng, _host, ev = world
    other = Checks(eng, ev)
    assert other.snapshot()["epoch"] != checks.snapshot()["epoch"]
    other.adopted("host")
    assert ev.items[-1] == ("checks.progress", other.snapshot())


def test_hosts_are_named_as_the_engine_names_them():
    from sites import cf_state

    for url in (A, B, "http://WWW.X.org:8080/a", "https://m.x.org"):
        assert host_of(url) == cf_state._host(url)
    assert host_of("ftp://x.org") == host_of(None) == host_of("https://[") == ""


def test_cancel_closes_only_the_window_of_those_pages(world):
    checks, _eng, host, ev = world
    call(checks, "pass", pages=[A])
    call(checks, "pass", pages=[B])
    ev.wait(lambda _: states(ev)[-1] == {"a.test": "open", "b.test": "open"})
    call(checks, "cancel", pages=[B])
    ev.wait(lambda _: any(c[0] == "host.engine.cancel" for c in host.calls))
    b_op = next(p["opId"] for p, _f in host.wait_exec(2) if B in p["argv"])
    assert [c[1]["opId"] for c in host.calls if c[0] == "host.engine.cancel"] == [b_op]
