"""Offline coverage for sites/cf_pass.py: the pass store, obtain(), the session
hook every create_http_session session carries, and when a browser may run.

No browser and no network: the site is a requests adapter mounted on a real
create_http_session session (so cloudscraper's request path is the one under
test), and the browser is a fake `_Solver` whose run() returns what a real pass
would. Cross-file: sites/cf_state.py (page_kind), sites/crawlee_utils.py
(get_cf_session's desktop branch), tests/conftest.py (the store path and the
no-browser switch every other test runs under).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List

import pytest
import requests
from requests.adapters import BaseAdapter

from sites import browser_backend as bb
from sites import cf_pass, cf_state, crawlee_utils
from sites.http_session import SESSION_USER_AGENT, create_http_session

CF_CHECK = ("<!DOCTYPE html><html><head><title>Just a moment...</title></head><body>"
            "<script>window._cf_chl_opt={cvId: '3'};</script></body></html>")
HCDN_CHECK = "<html><head><title>Checking your browser before accessing. Just a moment...</title></head></html>"
BLOCK = "<html><head><title>Attention Required! | Cloudflare</title></head><body>Sorry, you have been blocked</body></html>"
DDOS_GUARD = ("<html><head><title>DDoS-Guard</title></head><body>"
              "<h1>Checking your browser before accessing site.test</h1></body></html>")
RATE_LIMIT = "<html><head><title>This website has been temporarily rate limited</title></head><body>error code: 1015</body></html>"
DEAD_503 = ("<html><head><title>503 Service Unavailable</title></head><body>"
            "<script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script></body></html>")
PAGE = "<html><head><title>Series</title></head><body>chapters</body></html>"

HOST = "site.test"
URL = f"https://{HOST}/manga/x"


class Site(BaseAdapter):
    """A site behind a check: answers PAGE when the request carries one of the
    `good` cookie values, else the check (with Cloudflare's header if `header`)."""

    def __init__(self, good: Dict[str, str], *, check: str = CF_CHECK, header: bool = True, ua: str = "") -> None:
        super().__init__()
        self.good, self.check, self.header = good, check, header
        self.ua = ua  # the only User-Agent the pass counts with, "" for any
        self.seen: List[dict] = []

    def send(self, request, **kwargs):
        cookies = cf_pass._parse_cookie_header(request.headers.get("Cookie", ""))
        self.seen.append({"method": request.method, "body": request.body, "cookies": cookies,
                          "ua": request.headers.get("User-Agent")})
        ok = (any(cookies.get(k) == v for k, v in self.good.items())
              and self.ua in ("", request.headers.get("User-Agent")))
        r = requests.Response()
        r.status_code = 200 if ok else 403
        r.headers["Server"] = "fake"  # not "cloudflare": keeps cloudscraper's own solver out of it
        if not ok and self.header:
            r.headers["cf-mitigated"] = "challenge"
        r._content = (PAGE if ok else self.check).encode()
        r._content_consumed = True
        r.encoding, r.url, r.request, r.raw = "utf-8", request.url, request, None
        return r

    def close(self):
        pass


class FakeSolver:
    """Stands in for cf_pass._Solver. `results` is consumed per call; the last one repeats."""

    def __init__(self, *results: dict) -> None:
        self.results = list(results) or [passed("good")]
        self.calls: List[tuple] = []

    def run(self, kind, url, wait_s):
        self.calls.append((kind, url))
        return dict(self.results.pop(0) if len(self.results) > 1 else self.results[0])


def passed(value: str, name: str = "cf_clearance", expires: float = -1) -> dict:
    return {"outcome": "passed", "by": "quiet", "user_agent": SESSION_USER_AGENT,
            "cookies": [{"name": name, "value": value, "domain": "." + HOST, "path": "/", "expires": expires}]}


def stuck() -> dict:
    return {"outcome": "check", "why": "did not clear by itself"}


@pytest.fixture
def browser(monkeypatch):
    """A fake browser any job may use: quiet passes on, the no-browser switch off."""
    monkeypatch.delenv(cf_pass.NO_BROWSER_ENV, raising=False)
    cf_pass.allow_quiet_passes()
    solver = FakeSolver()
    monkeypatch.setattr(cf_pass, "_solver", lambda: solver)
    return solver


def session_for(site: Site):
    s = create_http_session()
    s.mount(f"https://{HOST}", site)
    return s


# --------------------------------------------------------------------------
# page_kind: what counts as a check
# --------------------------------------------------------------------------


def test_page_kind_tells_checks_from_blocks_rate_limits_and_dead_sites():
    assert cf_state.page_kind(CF_CHECK) == "check"
    assert cf_state.page_kind(HCDN_CHECK) == "check"  # Hostinger's CDN, no Cloudflare header
    assert cf_state.page_kind(BLOCK) == "blocked"
    assert cf_state.page_kind(RATE_LIMIT) == "rate_limited"
    # The census case: Cloudflare injects its script into ordinary pages, so a
    # dead origin's 503 must not read as a check.
    assert cf_state.page_kind(DEAD_503) == ""
    assert cf_state.page_kind(PAGE.encode()) == ""


def test_a_series_called_just_a_moment_is_no_check():
    page = "<html><head><title>Just a Moment - Read Online</title></head><body>chapters</body></html>"
    assert cf_state.page_kind(page) == "" and not crawlee_utils.is_cf_challenge(200, page)


@pytest.mark.parametrize("status,headers,body,kind", [
    (403, {"CF-Mitigated": "challenge"}, "", "needs_check"),
    (429, {}, CF_CHECK, "needs_check"),  # Cloudflare sends checks as 429 too
    (429, {}, "slow down", "rate_limited"),
    (403, {}, "error code: 1015", "rate_limited"),
    (403, {}, "error code: 1020", "refused"),
    (403, {}, BLOCK, "refused"),
    (403, {}, "Forbidden", "refused"),
    (401, {}, "", "refused"),
    (503, {}, DEAD_503, ""),
    (404, {}, "", ""),
    (200, {}, "Chapter 3: Error 1015", ""),  # a page may say what it likes
])
def test_refusal_kind(status, headers, body, kind):
    from requests.structures import CaseInsensitiveDict
    assert cf_state.refusal_kind(status, CaseInsensitiveDict(headers), body) == kind


def test_a_refusal_counts_only_as_the_last_answer_of_the_site():
    """A handler with several addresses goes on after a refusal; "no results" from
    the next one is the site's answer."""
    site = type("H", (), {"domains": ("a.test", "b.test")})()
    cf_state.note("https://a.test/s", cf_state.REFUSED)
    assert cf_state.unread(site).kind == "refused"
    cf_state.note_passed("https://b.test/s")
    assert cf_state.unread(site) is None
    cf_state.note("https://a.test/s", cf_state.REFUSED)
    assert cf_state.unread(site).host == "a.test"


# --------------------------------------------------------------------------
# second_try
# --------------------------------------------------------------------------


@pytest.fixture
def impit(monkeypatch):
    """The browser-like client: answers `page`, or refuses when it is None."""
    client = type("C", (), {"page": PAGE, "asked": []})()

    def fetch(url, browser="chrome", timeout=20.0):
        client.asked.append(url)
        if isinstance(client.page, Exception):
            raise client.page
        if client.page is None:
            raise _http_error(403, "Forbidden")
        return client.page

    client.asked = []
    monkeypatch.setattr(crawlee_utils, "IMPIT_AVAILABLE", True)
    monkeypatch.setattr(crawlee_utils, "fetch_html_impit", fetch)
    monkeypatch.setattr(crawlee_utils, "_refused_twice", set())
    monkeypatch.setattr(crawlee_utils, "_second_opens", set())
    return client


def _http_error(status, body):
    r = requests.Response()
    r.status_code, r._content = status, body.encode()
    return requests.HTTPError(f"HTTP {status}", response=r)


def _guarded(status, body, url=URL):
    r = type("R", (), {"status_code": status, "text": body})()
    return crawlee_utils.fetch_html_guarded(url, None, lambda u, s: r)


def test_a_refused_page_is_asked_for_once_more_by_the_browser_like_client(impit):
    cf_state.note(URL, cf_state.REFUSED)
    assert _guarded(403, "Forbidden") == PAGE and cf_state.unread(None, URL) is None
    assert _guarded(200, "a page") == "a page" and _guarded(404, "gone") == "gone"
    assert _guarded(429, "slow down") == "slow down", "a rate limit asks for fewer requests"
    assert len(impit.asked) == 1


@pytest.mark.parametrize("second,kind", [
    (None, "refused"), (BLOCK, "refused"), (RATE_LIMIT, "refused"), (_http_error(429, "slow down"), "refused"),
    (CF_CHECK, "needs_check"), (_http_error(403, CF_CHECK), "needs_check")])
def test_a_site_that_refuses_both_clients_is_not_asked_twice_again(impit, second, kind):
    impit.page = second
    cf_state.note(URL, cf_state.REFUSED)
    assert [_guarded(403, "Forbidden") for _ in range(3)] == ["Forbidden"] * 3
    assert len(impit.asked) == 1 and cf_state.unread(None, URL).kind == kind


@pytest.mark.parametrize("hiccup", [TimeoutError("read timed out"), _http_error(502, "Bad Gateway")])
def test_a_hiccup_of_the_second_client_does_not_end_the_rescue(impit, hiccup):
    impit.page = hiccup
    assert _guarded(403, "Forbidden") == "Forbidden"
    impit.page = PAGE
    assert _guarded(403, "Forbidden") == PAGE


def test_one_page_refused_twice_does_not_close_a_site_that_opened(impit):
    assert _guarded(403, "Forbidden") == PAGE
    impit.page = None
    assert _guarded(403, "Forbidden", URL + "/locked") == "Forbidden"
    impit.page = PAGE
    assert _guarded(403, "Forbidden", URL + "/2") == PAGE


@pytest.mark.parametrize("body", ["error code: 1010", "<TITLE>Access Denied</TITLE>"])
@pytest.mark.parametrize("family", ["guarded", "madara"])
def test_a_refusal_that_make_request_raises_gets_its_second_try(impit, body, family):
    """aio-dl.py make_request raises for a short body and for one it takes for a rate limit."""
    from sites.madara import MadaraSiteHandler

    failure = _http_error(403, body)

    def make_request(url, scraper):
        raise failure

    def fetch():
        if family == "guarded":
            return crawlee_utils.fetch_html_guarded(URL, None, make_request)
        handler = MadaraSiteHandler.__new__(MadaraSiteHandler)
        handler.use_zendriver = False
        return handler._fetch_html(URL, None, make_request)

    assert fetch() == PAGE
    impit.page = None
    failure = _http_error(429, "slow down")
    with pytest.raises(requests.HTTPError, match="429"):
        fetch()
    assert len(impit.asked) == 1


def test_the_browser_like_client_says_what_it_was_answered(monkeypatch):
    """impit's own error has no response, and second_try must tell a refusal from a failure."""
    class Answer:
        status_code, headers, text = 403, {}, "Forbidden"

        def raise_for_status(self):
            raise RuntimeError("HTTP status error occurred with status code 403.")

    client = types.SimpleNamespace(get=lambda url, headers: Answer())
    monkeypatch.setattr(crawlee_utils, "IMPIT_AVAILABLE", True)
    monkeypatch.setattr(crawlee_utils, "_impit", types.SimpleNamespace(Client=lambda **kw: client), raising=False)
    with pytest.raises(RuntimeError) as e:
        crawlee_utils.fetch_html_impit(URL)
    assert crawlee_utils._refusal_of(e.value) == cf_state.REFUSED


# --------------------------------------------------------------------------
# The hook
# --------------------------------------------------------------------------


def test_a_check_is_passed_once_and_the_pass_serves_the_next_job(browser):
    site = Site({"cf_clearance": "good"})
    r = session_for(site).get(URL, timeout=5)
    assert r.status_code == 200 and r.text == PAGE
    assert browser.calls == [("quiet", URL)]
    assert cf_state.pending_check(URL) is None  # the re-sent answer took it off the record

    # A later job: the saved pass is in the session from birth, no check, no browser.
    site2 = Site({"cf_clearance": "good"})
    r2 = session_for(site2).get(URL, timeout=5)
    assert r2.status_code == 200
    assert len(site2.seen) == 1 and site2.seen[0]["cookies"].get("cf_clearance") == "good"
    assert browser.calls == [("quiet", URL)]


def test_a_post_is_re_sent_with_its_body(browser):
    """Madara's search is a POST to admin-ajax; the re-send must carry the form."""
    site = Site({"cf_clearance": "good"})
    r = session_for(site).post(f"https://{HOST}/wp-admin/admin-ajax.php",
                               data={"action": "wp-manga-search-manga", "title": "solo"}, timeout=5)
    assert r.status_code == 200
    assert [s["body"] for s in site.seen] == ["action=wp-manga-search-manga&title=solo"] * 2


def test_hostinger_check_without_the_header_is_passed_too(browser):
    browser.results = [passed("h1", name="hcdn")]
    site = Site({"hcdn": "h1"}, check=HCDN_CHECK, header=False)
    assert session_for(site).get(URL, timeout=5).status_code == 200
    assert cf_pass.stored(HOST).cookies[0]["name"] == "hcdn"


def test_a_refused_saved_pass_is_replaced_once(browser):
    browser.results = [passed("old")]
    session_for(Site({"cf_clearance": "old"})).get(URL, timeout=5)
    # The site stops taking "old".
    browser.results = [passed("new")]
    site = Site({"cf_clearance": "new"})
    r = session_for(site).get(URL, timeout=5)
    assert r.status_code == 200
    assert [c[0] for c in browser.calls] == ["quiet", "quiet"]
    assert cf_pass.stored(HOST).token == "new"


def test_a_refused_fresh_pass_stops_relaunches_in_every_job(browser):
    """The review's blocker: a site that takes the browser but refuses its pass in
    this connection must not cost a browser launch per request or per job."""
    browser.results = [passed("never-taken")]
    site = Site({"cf_clearance": "something-else"})
    for _ in range(3):
        assert session_for(site).get(URL, timeout=5).status_code == 403
    assert len(browser.calls) == 1
    assert cf_pass.refuses_fresh_passes(HOST)
    # ... and it is told apart from a check nobody passed: no button, another message.
    assert cf_pass.pass_refused(["other.test", HOST]) and not cf_pass.pass_refused(["other.test"])
    assert not cf_pass.person_may_pass(URL)
    assert cf_pass.stored(HOST) is None
    cf_pass.reset_for_tests()  # a new process: the memo is gone, the stored verdict is not
    cf_pass.allow_quiet_passes()
    session_for(site).get(URL, timeout=5)
    assert len(browser.calls) == 1


def test_a_failed_quiet_pass_is_not_relaunched_by_the_handler_rescue(browser):
    browser.results = [stuck()]
    site = Site({"cf_clearance": "good"})
    assert session_for(site).get(URL, timeout=5).status_code == 403
    assert cf_state.pending_check(URL) == HOST
    with pytest.raises(crawlee_utils.InteractiveSolveBlocked):
        crawlee_utils.get_cf_session(URL)
    assert len(browser.calls) == 1


def test_no_browser_unless_the_process_allows_it(browser):
    cf_pass.allow_quiet_passes(False)  # a search process, gui.py, api.py
    site = Site({"cf_clearance": "good"})
    assert session_for(site).get(URL, timeout=5).status_code == 403
    assert browser.calls == []
    assert cf_state.pending_check(URL) == HOST


def test_a_thread_that_opts_out_uses_saved_passes_only(browser):
    site = Site({"cf_clearance": "good"})
    with cf_pass.no_quiet_pass():
        assert session_for(site).get(URL, timeout=5).status_code == 403
    assert browser.calls == []


def test_pool_threads_of_a_download_may_pass(browser):
    """Image pools are bare threads with an empty context: the gate is per process."""
    site = Site({"cf_clearance": "good"})
    s = session_for(site)
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(lambda _: s.get(URL, timeout=5).status_code, range(4)))
    assert codes == [200] * 4
    assert len(browser.calls) == 1  # one pass per host, the other threads waited for it


def test_a_streamed_body_is_judged_by_the_header_only(browser):
    site = Site({"cf_clearance": "good"}, check=HCDN_CHECK, header=False)
    r = session_for(site).get(URL, timeout=5, stream=True)
    assert r.status_code == 403 and browser.calls == []
    site.header = True
    assert session_for(site).get(URL, timeout=5, stream=True).status_code == 200


def test_default_tests_never_reach_a_browser(monkeypatch):
    """conftest's switch holds even with quiet passes on: no _Solver is ever built."""
    monkeypatch.setattr(cf_pass, "_solver_instance", None)
    cf_pass.allow_quiet_passes()
    assert session_for(Site({"cf_clearance": "good"})).get(URL, timeout=5).status_code == 403
    assert cf_pass._solver_instance is None


def test_a_handler_that_pins_its_own_user_agent_still_gets_through(browser):
    """kappabeast/mangago-style pins: the re-send carries the pass's UA, and the
    pinned session is not mistaken for a refusal (no relaunch per request)."""
    site = Site({"cf_clearance": "good"})
    s = session_for(site)
    s.headers["User-Agent"] = "Mozilla/5.0 Chrome/124.0.0.0 pinned"
    for _ in range(3):
        assert s.get(URL, timeout=5).status_code == 200
    assert len(browser.calls) == 1
    assert site.seen[1]["ua"] == SESSION_USER_AGENT
    assert s.headers["User-Agent"].endswith("pinned")  # the handler's pin is not overwritten


# --------------------------------------------------------------------------
# The store
# --------------------------------------------------------------------------


def test_expired_cookies_are_dropped_and_session_cookies_kept():
    past, future = time.time() - 60, time.time() + 3600
    cf_pass._put(cf_pass.Pass(HOST, [
        {"name": "cf_clearance", "value": "v", "domain": "." + HOST, "path": "/", "expires": past}],
        SESSION_USER_AGENT, time.time(), "quiet"))
    assert cf_pass.stored(HOST) is None
    cf_pass._put(cf_pass.Pass(HOST, [
        {"name": "hcdn", "value": "s", "domain": HOST, "path": "/", "expires": -1},
        {"name": "x", "value": "y", "domain": HOST, "path": "/", "expires": future}],
        SESSION_USER_AGENT, time.time(), "quiet"))
    p = cf_pass.stored(HOST)
    assert {c["name"] for c in p.live_cookies()} == {"hcdn", "x"}


def test_forget_deletes_only_the_pass_that_was_refused():
    cf_pass._put(cf_pass.Pass(HOST, [{"name": "cf_clearance", "value": "newer", "domain": HOST}],
                              SESSION_USER_AGENT, time.time(), "quiet"))
    assert cf_pass.forget("older") is False
    assert cf_pass.stored(HOST).token == "newer"
    assert cf_pass.forget("newer") is True
    assert cf_pass.stored(HOST) is None


_WRITER = r"""
import os, sys, time
sys.path.insert(0, sys.argv[1])
from sites import cf_pass
for i in range(60):
    cf_pass._put(cf_pass.Pass("w%d.test" % (i % 5), [{"name": "cf_clearance", "value": str(i), "domain": "x"}],
                              "ua", time.time(), "quiet"))
"""


def test_store_survives_a_writer_in_another_process():
    """Windows refuses os.replace onto a file a reader has open; the writer retries
    and a reader never sees a half-written store."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    writer = subprocess.Popen([sys.executable, "-c", _WRITER, root], env=dict(os.environ))
    reads = 0
    while writer.poll() is None:
        cf_pass._cache_key = None
        data = cf_pass._read()
        assert isinstance(data, dict)
        cf_pass.all_stored()
        reads += 1
    assert writer.returncode == 0
    with open(cf_pass.store_path(), encoding="utf-8") as fh:
        assert len(json.load(fh)["passes"]) == 5
    assert reads > 0


# --------------------------------------------------------------------------
# get_cf_session on desktop: the person step
# --------------------------------------------------------------------------


def test_a_download_gets_the_window_when_the_quiet_pass_fails(browser):
    browser.results = [stuck(), {**passed("by-hand"), "by": "person"}]
    with crawlee_utils.interactive_solving(True):
        s = crawlee_utils.get_cf_session(URL)
    assert [c[0] for c in browser.calls] == ["quiet", "person"]
    assert s.cookies.get("cf_clearance") == "by-hand"
    assert cf_pass.stored(HOST).by == "person"
    # Mirrored for the readers of the in-process cache (mangafire_vrf, comix).
    assert crawlee_utils._cf_cookie_cache[HOST]["user_agent"] == SESSION_USER_AGENT


def test_a_background_job_never_gets_the_window(browser):
    browser.results = [stuck()]
    with pytest.raises(crawlee_utils.InteractiveSolveBlocked):
        crawlee_utils.get_cf_session(URL)
    assert [c[0] for c in browser.calls] == ["quiet"]


# -- the look at the page (_pass_steps) and what other jobs found out ---------------------


class _Page:
    """A page whose check has cleared before anybody looked at it."""

    def __init__(self, statuses):
        self.url, self.main_frame = "https://a.test/", object()
        self._statuses, self._on = statuses, None

    def on(self, event, fn):
        assert event == "response"
        self._on = fn

    def goto(self, url, **_kw):
        for status, headers in self._statuses:
            request = types.SimpleNamespace(is_navigation_request=lambda: True)
            self._on(types.SimpleNamespace(request=request, frame=self.main_frame, status=status, headers=headers))

    def is_closed(self):
        return False

    def content(self):
        return "<html><body>" + "a series list " * 300 + "</body></html>"


@pytest.mark.parametrize("statuses, outcome", [
    ([(403, {"cf-mitigated": "challenge"}), (200, {})], "passed"),
    ([(202, {}), (200, {})], "passed"),                 # another CDN's check: it loaded itself again
    ([(301, {}), (200, {})], "no_check"),               # a site that moved
    ([(200, {})], "no_check"),
])
def test_a_check_that_cleared_unseen_still_counts(statuses, outcome):
    page = _Page(statuses)
    ctx = types.SimpleNamespace(new_page=lambda: page, close=lambda: None, cookies=lambda: [
        {"name": "cf_clearance", "value": "v", "domain": ".a.test", "path": "/", "expires": -1}])
    solver = types.SimpleNamespace(user_agent=lambda: "UA", quiet_browser=lambda: types.SimpleNamespace(
        new_context=lambda **_k: ctx))
    steps = cf_pass._pass_steps(solver, "quiet", "https://a.test/", 30)
    try:
        while True:
            next(steps)
            time.sleep(0.05)
    except StopIteration as done:
        assert done.value["outcome"] == outcome


def test_what_another_job_found_out_while_we_waited_counts(monkeypatch):
    import file_lock

    real = file_lock.get

    class Lock:
        def acquire(self, *_a, **_k):
            cf_pass._mark("needs_person", ["a.test"], 600, "did not clear by itself")
            return True

        def release(self):
            pass
    monkeypatch.setattr(file_lock, "get", lambda p: Lock() if "cf-pass-locks" in p else real(p))
    monkeypatch.setattr(cf_pass, "_browser_allowed", lambda: True)
    monkeypatch.setattr(cf_pass, "_solver", lambda: pytest.fail("a second browser for the same answer"))
    assert cf_pass.obtain("https://a.test/", quiet=True) is None
    assert cf_pass.last_failure("a.test") == "did not clear by itself"


@pytest.mark.parametrize("page,kind", [(BLOCK, "refused"), (RATE_LIMIT, "rate_limited"), ("Forbidden", "refused")])
def test_a_refusal_starts_no_browser_and_is_on_record(browser, page, kind):
    s = session_for(Site({}, check=page, header=False))
    assert s.get(URL).status_code == 403
    assert browser.calls == [] and cf_state.unread(None, URL).kind == kind


def test_a_bare_refusal_does_not_take_a_check_off_the_record(browser):
    """admin-ajax answers a bare 403 on a site whose pages show the check: the pass
    is still what helps."""
    browser.results = [stuck()]
    site = Site({})
    s = session_for(site)
    s.get(URL)
    site.check, site.header = "Forbidden", False
    s.get(f"https://{HOST}/wp-admin/admin-ajax.php")
    assert cf_state.pending_check(URL) == HOST
    site.check = BLOCK
    s.get(URL)
    assert cf_state.unread(None, URL).kind == "refused", "this page says so itself"


def test_what_the_pass_browser_met_goes_on_the_record(browser):
    """kunmanga, 2026-12-23: a check, and a block page once it had cleared."""
    browser.results = [{"outcome": "blocked", "why": "the site has blocked this connection", "refusal": "refused"}]
    s = session_for(Site({}))
    s.get(URL)
    assert cf_state.unread(None, URL).kind == "refused"


def _limited():
    return {"outcome": "blocked", "why": "the site is rate limiting this connection", "refusal": "rate_limited"}


def test_what_the_pass_browser_met_outlives_the_check_in_front_of_it(browser):
    """The HTTP client is shown the check again and again; nobody can pass it."""
    browser.results = [_limited()]
    site = Site({})
    s = session_for(site)
    s.get(URL)
    cf_state.note_check(URL)  # aio-dl.py make_request, for the same answer
    s.get(URL + "/2")
    site.check, site.header = "Forbidden", False
    s.get(URL + "/3")
    assert cf_state.unread(None, URL).kind == "rate_limited"
    assert len(browser.calls) == 1
    site.good = {"": None}  # answers normally again
    cf_state.note_passed(URL)
    cf_state.note_check(URL)
    assert cf_state.pending_check(URL) == HOST


def test_a_redirect_is_not_an_answer():
    """The hook sees every hop: a www or https redirect stands before the check."""
    cf_state.note(URL, cf_state.RATE_LIMITED, by_browser=True)
    hop = requests.Response()
    hop.status_code, hop.url, hop._content = 301, URL, b""
    cf_state.watch_response(hop)
    cf_state.note_check(URL)
    assert cf_state.unread(None, URL).kind == "rate_limited"


def test_a_check_the_person_leaves_is_one_whatever_the_quiet_pass_met(browser):
    browser.results = [_limited(), stuck()]
    assert cf_pass.obtain(URL, may_ask=True, quiet=True) is None
    assert [c[0] for c in browser.calls] == ["quiet", "person"]
    assert cf_state.pending_check(URL) == HOST


def test_a_bare_rate_limit_does_not_take_a_check_off_for_a_direct_fetch_either(monkeypatch):
    cf_state.note_check(URL)
    r = _http_error(429, "slow down").response
    r.url = URL
    monkeypatch.setattr(requests, "get", lambda *a, **k: r)
    with pytest.raises(requests.HTTPError):
        crawlee_utils.fetch_html_with_cf_cookies(URL)
    assert cf_state.pending_check(URL) == HOST


@pytest.mark.parametrize("status,body", [(403, CF_CHECK), (403, "Forbidden")])
def test_a_rescue_whose_browser_meets_a_rate_limit_says_so(browser, monkeypatch, status, body):
    """Before the rescue knew it: a check "that needs a person", or a refusal (a strike)."""
    browser.results = [_limited()]
    monkeypatch.setattr(crawlee_utils, "IMPIT_AVAILABLE", False)
    r = _http_error(status, body).response
    r.url = URL
    monkeypatch.setattr(requests, "get", lambda *a, **k: r)
    for _ in range(2):  # the second one starts no browser and must know it still
        with pytest.raises(crawlee_utils.Refused, match="rate limiting") as e:
            crawlee_utils.rescue_cf_html(URL)
        assert e.value.kind == "rate_limited" and cf_state.unread(None, URL).kind == "rate_limited"
    assert len(browser.calls) == 1


@pytest.mark.parametrize("status,body,kind", [(429, "slow down", "rate_limited"), (403, BLOCK, "refused"),
                                              (404, "gone", None)])
def test_a_direct_fetch_puts_a_refusal_on_the_record(monkeypatch, status, body, kind):
    """likemanga and kappabeast call it without rescue_cf_html, on no hooked session."""
    r = _http_error(status, body).response
    r.url = URL
    monkeypatch.setattr(requests, "get", lambda *a, **k: r)
    with pytest.raises(requests.HTTPError):
        crawlee_utils.fetch_html_with_cf_cookies(URL)
    unread = cf_state.unread(None, URL)
    assert (unread.kind if unread else None) == kind


def test_a_check_that_names_itself_only_in_its_text_is_one():
    assert crawlee_utils.is_cf_challenge(403, DDOS_GUARD)
    assert cf_state.refusal_kind(403, {}, DDOS_GUARD) == "needs_check"
    page = PAGE.replace("chapters", "He was checking your browser before " + "she came. " * 2000)
    assert not crawlee_utils.is_cf_challenge(200, page)


# --------------------------------------------------------------------------
# A person passes it: the app's button (ask_person, person_may_pass)
# --------------------------------------------------------------------------


def test_the_button_asks_for_every_site_and_says_how_each_ended(monkeypatch):
    monkeypatch.delenv(cf_pass.NO_BROWSER_ENV, raising=False)

    class Two(FakeSolver):
        def run(self, kind, url, wait_s):
            self.calls.append((kind, url, wait_s))
            assert cf_pass.needs_person(url), "other jobs must not queue behind this window"
            return passed("p") if "a.test" in url else {"outcome": "check", "why": "it was closed"}
    solver = Two()
    monkeypatch.setattr(cf_pass, "_solver", lambda: solver)
    said = []
    cf_pass.ask_person(["https://a.test/", "https://b.test/"], lambda page, p, why: said.append((page, bool(p), why)))
    assert sorted(said) == [("https://a.test/", True, ""), ("https://b.test/", False, "it was closed")]
    assert {(k, w) for k, _u, w in solver.calls} == {("person", cf_pass.BUTTON_WAIT_S)}
    assert cf_pass.stored("a.test") and not cf_pass.needs_person("a.test") and cf_pass.needs_person("b.test")


def test_no_button_where_passing_changes_nothing(browser):
    assert cf_pass.person_may_pass(URL)
    browser.results = [{"outcome": "no_check", "why": "a browser gets in without a check", "no_use": True}]
    assert cf_pass.obtain(URL, may_ask=True) is None
    cf_pass.reset_for_tests()  # another process: the search that offers the button
    assert not cf_pass.person_may_pass(URL)
    cf_pass._put(cf_pass.Pass(HOST, passed("x")["cookies"], "UA", 0, "window"))
    assert cf_pass.person_may_pass(URL)


@pytest.mark.parametrize("ending", [
    {"outcome": "blocked", "why": "blocked", "refusal": "refused"},
    {"outcome": "error", "why": "the page did not load", "unloaded": True},
])
def test_no_button_for_what_a_browser_met_instead_of_the_check(browser, ending):
    cf_state.note_check(URL)
    browser.results = [ending]
    assert cf_pass.obtain(URL) is None and not cf_pass.person_may_pass(URL)
    assert cf_pass.page_for_person([HOST, "other.test"]) == "https://other.test/"


def test_the_search_says_when_a_site_refused_its_pass(browser):
    """What the app's left-out line is written from (aio_search_cli._with_page): a page for a
    check a person may pass, `pass_refused` for a pass the site refused, neither otherwise."""
    import aio_search_cli

    handler = types.SimpleNamespace(name="x", base_url=URL, domains=[HOST])
    entry = {"site": "x", "status": cf_state.NEEDS_CHECK}
    cf_state.note_check(URL)
    assert aio_search_cli._with_page(entry, handler).get("page")
    cf_pass.note_refused(cf_pass.Pass(HOST, passed("x")["cookies"], "UA", time.time(), "quiet", fresh=True), "refused")
    assert aio_search_cli._with_page(entry, handler) == {**entry, "pass_refused": True}
    assert aio_search_cli._with_page(entry, None) == entry


def test_no_answer_behind_the_check_is_not_a_refused_pass(browser):
    """Tablet, 2026-12-25: the check was passed, the request sent again with the pass timed
    out at the site's own server, and the site was closed for hours as "refuses its pass"."""
    class Slow(Site):
        def send(self, request, **kwargs):
            if "cf_clearance" in request.headers.get("Cookie", ""):
                self.seen.append({"timed_out": True})
                raise requests.exceptions.ReadTimeout("read timed out")
            return super().send(request, **kwargs)

    browser.results = [passed("good")]
    site = Slow({"cf_clearance": "good"})
    with pytest.raises(requests.exceptions.ReadTimeout):
        session_for(site).get(URL, timeout=5)
    assert site.seen[-1] == {"timed_out": True}
    assert not cf_state.pending_check(URL)  # what the feed calls a refusal by
    assert cf_pass.refuses_fresh_passes(HOST) is None and not cf_pass.pass_refused([HOST])
    assert cf_pass.stored(HOST) is not None  # kept for when the site answers again


def test_a_pass_for_another_address_is_not_called_refused(browser):
    """Cookies of www.site.test are not sent to site.test: the site refused nothing."""
    cookies = [{**passed("good")["cookies"][0], "domain": "www." + HOST}]
    cf_pass._put(cf_pass.Pass(HOST, cookies, SESSION_USER_AGENT, 0, "window"))
    assert session_for(Site({"cf_clearance": "good"})).get(URL, timeout=5).status_code == 403
    assert cf_pass.stored(HOST) is not None and cf_pass.refuses_fresh_passes(HOST) is None


# --------------------------------------------------------------------------
# Android: the app's WebView is the solver
# --------------------------------------------------------------------------


class WebView:
    """pass_quietly hands out what its cookie store holds, live or dead (QuietPass.kt)."""

    supports_challenge_solving = True

    def __init__(self, saved="", earns="", person="", url=URL):
        self.saved, self.earns, self.person, self.url, self.calls = saved, earns, person, url, []

    def _answer(self, outcome, value):
        cookies = [{"name": "cf_clearance", "value": value, "domain": HOST}] if value else []
        return {"outcome": outcome, "cookies": cookies, "user_agent": "WebView UA", "url": self.url}

    def pass_quietly(self, url, *, rejected=""):
        self.calls.append(("quiet", rejected))
        if self.saved and self.saved != rejected:
            return self._answer("passed", self.saved)
        self.saved = self.earns or self.saved
        return self._answer("passed", self.earns) if self.earns else self._answer("check", "")

    def solve_challenge(self, url, *, timeout_s, interactive=True):
        self.calls.append(("person", timeout_s))
        if not self.person:
            raise RuntimeError("verification cancelled")
        self.saved = self.person
        return self._answer("", self.person)


@pytest.fixture
def android(monkeypatch):
    monkeypatch.delenv(cf_pass.NO_BROWSER_ENV, raising=False)
    monkeypatch.setattr(cf_pass, "_solver_instance", None)

    def use(view):
        bb.set_backend_factory(lambda profile: view)
        return view
    yield use
    bb.set_backend_factory(None)


def test_android_sessions_use_saved_passes_and_earn_none(android):
    view = android(WebView(earns="new"))
    cf_pass.allow_quiet_passes()  # aio-dl.py main() says so on every platform
    site = Site({"cf_clearance": "good"}, ua="WebView UA")  # measured 2026-12-16: no other works
    assert session_for(site).get(URL, timeout=5).status_code == 403 and view.calls == []
    cf_pass.keep(cf_pass.embedder_pass(URL, view._answer("passed", "good")))
    assert session_for(site).get(URL, timeout=5).status_code == 200
    assert site.seen[-1]["ua"] == "WebView UA" and view.calls == []


def test_a_dead_pass_in_the_webview_is_not_taken_for_a_new_one(android):
    """The site stops taking a pass long before its cookie ends. The WebView still
    has it and calls it passed; the site must not be marked as refusing every pass."""
    view = android(WebView(saved="dead", earns="new"))
    cf_pass.keep(cf_pass.embedder_pass(URL, view._answer("passed", "dead")))
    assert session_for(Site({"cf_clearance": "new"})).get(URL, timeout=5).status_code == 403
    assert cf_pass.stored(HOST) is None and cf_pass.refused_token(HOST) == "dead"
    got = cf_pass.obtain(URL, quiet=True)
    assert got.token == "new" and view.calls == [("quiet", "dead")] and cf_pass.person_may_pass(URL)


def test_the_button_on_android_opens_the_window(android):
    view = android(WebView(person="by hand", url="https://moved.test/x"))
    said = []
    cf_pass.ask_person([URL], lambda page, p, why: said.append((page, p.token)))
    assert said == [(URL, "by hand")] and view.calls == [("person", cf_pass.BUTTON_WAIT_S)]
    assert cf_pass.stored(HOST).cookies[0]["domain"] == ".moved.test" and cf_pass.stored("moved.test")
    view.person = ""
    assert cf_pass.obtain("https://b.test/", may_ask=True) is None
    assert cf_pass.last_failure("b.test") == "verification cancelled" and cf_pass.person_may_pass("https://b.test/")


def test_the_android_rescue_saves_only_what_the_site_took(android, monkeypatch):
    android(WebView(saved="dead", earns="new"))
    site = Site({"cf_clearance": "new"})
    real = requests.Session

    def session():
        s = real()
        s.mount("https://", site)
        return s
    monkeypatch.setattr(requests, "Session", session)
    monkeypatch.setattr(requests, "get", lambda url, **k: session().get(url, **k))
    monkeypatch.setattr(crawlee_utils, "_cf_cookie_cache", {})
    assert crawlee_utils.fetch_html_with_cf_cookies(URL) == PAGE
    assert cf_pass.stored(HOST).token == "new" and cf_pass.refused_token(HOST) == "dead"


def by_person(value: str) -> dict:
    return {**passed(value), "by": "person"}


def test_the_button_never_answers_with_a_saved_pass(browser):
    cf_pass.obtain(URL, may_ask=True)
    browser.calls.clear()
    cf_pass.allow_quiet_passes(False)  # as in aio-dl.py --pass-checks
    browser.results = [by_person("new")]
    said = []
    cf_pass.ask_person([URL], lambda page, p, why: said.append(p.token))
    assert said == ["new"] and [k for k, _u in browser.calls][-1] == "person"


def test_a_pass_a_person_earned_in_the_window_and_the_site_refuses_ends_the_button(browser, monkeypatch):
    """The window is another process: nothing but its age says the pass was new."""
    browser.results = [by_person("useless")]
    cf_pass.ask_person([URL], lambda *a: None)
    cf_pass.reset_for_tests()
    monkeypatch.setattr(cf_pass, "_solver", lambda: browser)
    browser.results = [stuck()]
    assert session_for(Site({"cf_clearance": "good"})).get(URL, timeout=5).status_code == 403
    assert cf_pass.refuses_fresh_passes(HOST) and not cf_pass.person_may_pass(URL)


def test_a_persons_pass_that_worked_and_ended_early_keeps_the_button(browser, monkeypatch):
    """The site took it in one job and refuses it minutes later in the next."""
    browser.results = [by_person("good")]
    cf_pass.ask_person([URL], lambda *a: None)
    assert session_for(Site({"cf_clearance": "good"})).get(URL, timeout=5).status_code == 200
    cf_pass.reset_for_tests()
    monkeypatch.setattr(cf_pass, "_solver", lambda: browser)
    assert cf_pass.stored(HOST).accepted
    browser.results = [stuck()]
    assert session_for(Site({"cf_clearance": "newer"})).get(URL, timeout=5).status_code == 403
    assert cf_pass.stored(HOST) is None and cf_pass.person_may_pass(URL)


def test_an_old_pass_of_a_person_only_expired(browser):
    browser.results = [by_person("old")]
    p = cf_pass.obtain(URL, may_ask=True)
    p.fresh, p.earned = False, time.time() - cf_pass.FIRST_USE_S - 1
    cf_pass.note_refused(p, "refused its saved pass")
    assert cf_pass.refuses_fresh_passes(HOST) is None and cf_pass.person_may_pass(URL)


def test_a_tab_the_person_closed_is_not_opened_again_by_the_same_job(browser):
    browser.results = [stuck(), {**stuck(), "closed": True}, by_person("good")]
    assert cf_pass.obtain(URL, may_ask=True) is None and cf_pass.obtain(URL, may_ask=True) is None
    assert [k for k, _u in browser.calls] == ["quiet", "person"]
    said = []
    cf_pass.ask_person([URL], lambda page, p, why: said.append(p is not None))
    assert said == [True], "the button is a new question"


@pytest.mark.parametrize("answer, button", [
    ({"outcome": "busy", "why": "x"}, True), ({"outcome": "error", "why": "the browser did not answer in time"}, True),
    ({"outcome": "error", "why": "could not load the page", "unloaded": True}, False)])
def test_only_a_page_that_did_not_load_costs_the_button(browser, answer, button):
    browser.results = [answer]
    assert cf_pass.obtain(URL) is None and cf_pass.person_may_pass(URL) is button


def test_a_pass_that_was_not_sent_was_not_refused(browser, monkeypatch):
    """A handler's other domain: the pass of its first one stays, and its own is asked for."""
    cf_pass.keep(cf_pass.Pass(HOST, passed("good")["cookies"], SESSION_USER_AGENT, time.time(), "quiet"))
    asked = []

    def session(url, **k):
        asked.append(url)
        raise RuntimeError("no pass")
    monkeypatch.setattr(crawlee_utils, "get_cf_session", session)
    site = Site({})
    real = requests.Session

    def get(url, **k):
        s = real()
        s.mount("https://", site)
        return s.get(url, **k)
    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(RuntimeError):
        crawlee_utils.fetch_html_with_cf_cookies("https://mirror.example/x", base_url=URL)
    assert asked == ["https://mirror.example/x"] and cf_pass.stored(HOST).token == "good"


def test_profiles_of_killed_windows_are_removed_and_live_ones_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(cf_pass.tempfile, "gettempdir", lambda: str(tmp_path))
    dead, live, other = (tmp_path / n for n in ("aio-cf-pass-dead", "aio-cf-pass-live", "someone-else"))
    for d in (dead, live, other):
        (d / "Default").mkdir(parents=True)
    lock = cf_pass._profile_lock(live.name)
    assert lock.acquire(0.0)
    try:
        cf_pass._remove_dead_profiles()
        assert not dead.exists() and live.exists() and other.exists()
    finally:
        cf_pass._drop_lock(lock)
