"""Saved passes through site checks, and the one place on desktop that may open a
browser to earn one.

What this module owns:
  * the pass store: one JSON file per user (`cf-passes.json` in
    browser_backend.app_data_root(), or $AIO_CF_PASS_STORE), read by every job.
    A pass is the cookies a check set, per host, kept until each cookie's own
    expiry; a pass the site refuses is deleted and replaced. Session cookies (no
    expiry, e.g. Hostinger's `hcdn`) are kept until refused (user, 2026-12-23).
  * obtain(): THE entry point that may launch a browser for a check. Used by the
    session hook below and by crawlee_utils.get_cf_session on desktop, so a hook
    and a handler's own rescue can never both launch for one host.
  * the session hook: installed on every create_http_session session. A check
    answer (Cloudflare's `cf-mitigated: challenge` header, or a body that
    cf_state.page_kind calls a check) is replaced by the same request re-sent
    once with a pass.
  * the solver: one worker thread per process that owns Patchright (its sync API
    is bound to the thread that started it) and works on several passes at once. Quiet = headless, nothing on screen
    or taskbar; person = a tab in one visible window, for a foreground download and
    the "Pass the check" button (ask_person).

Who reads it: sites/http_session.py (watch_session at session birth),
sites/crawlee_utils.py (get_cf_session's desktop branch, cf_solver_available),
aio-dl.py main() (allow_quiet_passes for downloads and --list-chapters), the
search workers (no_quiet_pass; grep it), sites/check_feed.py (obtain(quiet=True)
beside a search), aio-dl.py --pass-checks (ask_person). person_may_pass decides which
checks get the button (page_for_person): aio-dl.py --list-chapters, aio_search_cli.py.

Depends on: sites/cf_state.py (page_kind, host keys), sites/browser_backend.py
(app_data_root, embedder_installed), sites/browser_identity.py (channel + UA
pin), file_lock.py (cross-process locks). Patchright is imported lazily on the
solver thread only.

WHY THE PASS IS PLAIN COOKIES (measured 2026-12-22/23): a check clears in headless
Chromium only with channel="chromium" AND the User-Agent pinned to its stabilized
form (HeadlessChrome -> Chrome, build reduced); that string equals the session's
own (http_session.SESSION_USER_AGENT), so the cookies work in the app's ordinary
connection with no browser, adapter or TLS change: 10/10 sampled hosts, GET and
Madara's search POST. The UA this browser pins is cached (UA_FILE) and
http_session starts every session with it, so the two stay equal when the bundled
Chromium moves to a new major version.

ANDROID: the same store, hook and obtain(), with the app's WebView as the solver
(_EmbedderSolver, over browser_backend.custom_backend("cf")). Two differences:
  * The hook uses saved passes only (quiet_pass_allowed is False there): downloads
    and update checks keep crawlee_utils' own rescue, which earns quietly itself and
    saves what the site accepted (keep()).
  * The WebView's cookie store keeps passes a site stopped accepting, and hands them
    out as "passed". So the last refused token of each host is remembered in the
    store ("refused") and sent along as `rejected`.
A pass there works only with the WebView's own User-Agent, which it carries.

Env: AIO_CF_PASS_STORE (store path; its folder also holds UA_FILE and the locks),
AIO_CF_PASS_NO_BROWSER=1 (never launch a browser; tests/conftest.py sets both).
"""

from __future__ import annotations

import atexit
import concurrent.futures as _futures
import contextlib
import functools
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import weakref
from typing import Any, Dict, List, Optional

import requests

from . import cf_state

STORE_ENV = "AIO_CF_PASS_STORE"
NO_BROWSER_ENV = "AIO_CF_PASS_NO_BROWSER"
UA_FILE = "cf-pass-ua.txt"

# How long a quiet pass waits for the check to clear, counted from the page's
# first load (the launch before it takes 1-4 s more). Measured 2026-12-23: 3-13 s
# after load on hosts that clear by itself, so 20 s from launch failed now and
# then; manganato's search check never clears without a person.
QUIET_WAIT_S = 30.0
# How long a person has to pass a check in the window: a download that waits for it,
# and the button, where nothing waits and several tabs may be open.
PERSON_WAIT_S = 180.0
BUTTON_WAIT_S = 600.0
# A host whose FRESH pass was refused on first use is not retried by a quiet pass
# for this long, in any job: a relaunch would earn the same refused pass again.
REFUSES_TTL_S = 6 * 3600.0
# A host whose check a quiet pass could not clear is left to a person for this
# long, in any job: every try costs QUIET_WAIT_S of a hidden browser, and an update
# sweep is one job per series. Short, because a slow moment looks the same.
NEEDS_PERSON_TTL_S = 30 * 60.0
NOT_BY_ITSELF = "did not clear by itself"
# A host where a look found that passing changes nothing (no check for a browser, or
# no cookie to keep) gets no "Pass the check" button for this long.
NO_USE_TTL_S = 30 * 60.0
# A pass a person earned that is refused this soon counts as a refused FRESH one: the
# window ran in another process, so `fresh` does not say it, and the button would come
# back for ever. Not one that has worked (Pass.accepted): that one only ended early.
FIRST_USE_S = 10 * 60.0
# Quiet passes at once (a search can meet dozens of checks), and how long the
# headless browser stays open for the next one.
QUIET_TABS = 4
IDLE_CLOSE_S = 10.0

# Analytics cookies a check page's scripts set beside the pass; never stored.
_ANALYTICS_RE = re.compile(r"^(_ga|_gid|_gat|_gcl|_fbp|__gads|__gpi|__eoi|_pk_|_hj|__qca|_clck|_clsk|FCNEC|FCCDCF)")

# The stabilized UA shape the session accepts from UA_FILE. Anything else (a
# corrupt file, a HeadlessChrome leak) is ignored in favour of FALLBACK_UA.
_STABLE_UA_RE = re.compile(r"^Mozilla/5\.0 \([^)]+\) AppleWebKit/537\.36 \(KHTML, like Gecko\) "
                           r"Chrome/\d+\.0\.0\.0 Safari/537\.36$")


def _embedder() -> bool:
    try:
        from . import browser_backend as _bb
        return _bb.embedder_installed()
    except Exception:
        return False


def _host(url_or_host: str) -> str:
    return cf_state._host(url_or_host)


def _dir() -> str:
    override = (os.environ.get(STORE_ENV) or "").strip()
    if override:
        return os.path.dirname(os.path.abspath(override))
    from . import browser_backend as _bb
    return _bb.app_data_root()


def store_path() -> str:
    override = (os.environ.get(STORE_ENV) or "").strip()
    return os.path.abspath(override) if override else os.path.join(_dir(), "cf-passes.json")


def stable_user_agent() -> Optional[str]:
    """The UA the solver's browser presents (stabilized), as last cached, or None.
    http_session starts every session with it (FALLBACK_UA when None)."""
    try:
        with open(os.path.join(_dir(), UA_FILE), "r", encoding="utf-8") as fh:
            ua = fh.read().strip().split("|")[-1]
    except Exception:
        return None
    return ua if _STABLE_UA_RE.match(ua) else None


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------


class Pass:
    """The cookies a check set for one host, and the UA they were earned with."""

    __slots__ = ("host", "cookies", "user_agent", "earned", "by", "fresh", "hosts", "accepted")

    def __init__(self, host: str, cookies: List[dict], user_agent: str, earned: float,
                 by: str, fresh: bool = False, answered: str = "", accepted: bool = False) -> None:
        self.host, self.cookies, self.user_agent = host, cookies, user_agent
        self.earned, self.by, self.fresh = earned, by, fresh
        self.accepted = accepted  # the site has answered normally to it (note_accepted)
        # The host asked for, and the one that answered if the site moved.
        self.hosts = tuple(dict.fromkeys(h for h in (host, answered) if h))

    @property
    def token(self) -> str:
        """What identifies this pass: its cf_clearance (the value crawlee_utils'
        `rejected` arguments carry), else all its cookies."""
        for c in self.cookies:
            if c.get("name") == "cf_clearance":
                return str(c.get("value") or "")
        return "&".join(sorted(f"{c.get('name')}={c.get('value')}" for c in self.cookies))

    def live_cookies(self, now: Optional[float] = None) -> List[dict]:
        now = time.time() if now is None else now
        return [c for c in self.cookies if not (_expiry(c) and _expiry(c) <= now)]

    def apply(self, jar) -> None:
        """Put the live cookies into a requests cookie jar, domain-scoped."""
        for c in self.live_cookies():
            kwargs = {"domain": c.get("domain") or self.host, "path": c.get("path") or "/"}
            exp = _expiry(c)
            if exp:
                kwargs["expires"] = int(exp)
            try:
                jar.set(c["name"], c["value"], **kwargs)
            except Exception:
                pass

    def sent_in(self, cookie_header: str) -> bool:
        """True when a request's Cookie header carried any of this pass's cookies."""
        sent = _parse_cookie_header(cookie_header)
        return any(sent.get(c.get("name")) == c.get("value") for c in self.cookies)

    def to_json(self) -> dict:
        return {"cookies": self.cookies, "user_agent": self.user_agent, "earned": self.earned, "by": self.by,
                "accepted": self.accepted}

    @classmethod
    def from_json(cls, host: str, data: dict) -> Optional["Pass"]:
        try:
            cookies = [dict(c) for c in data.get("cookies") or [] if c.get("name")]
            return cls(host, cookies, str(data.get("user_agent") or ""), float(data.get("earned") or 0),
                       str(data.get("by") or ""), accepted=bool(data.get("accepted")))
        except Exception:
            return None


def _expiry(cookie: dict) -> Optional[float]:
    """The cookie's expiry as a Unix time, None for a session cookie."""
    try:
        exp = float(cookie.get("expires"))
    except (TypeError, ValueError):
        return None
    return exp if exp > 0 else None


def _parse_cookie_header(header: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in str(header or "").split(";"):
        name, sep, value = part.strip().partition("=")
        if sep:
            out[name] = value
    return out


# Parsed store, re-read only when the file changes (search builds a session per
# site, and every session birth loads the store).
_cache_key: Optional[tuple] = None
_cache: dict = {}
_store_guard = threading.RLock()  # file_lock is re-entrant across THREADS, so it needs this beside it


def _read() -> dict:
    global _cache_key, _cache
    path = store_path()
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (path, st.st_mtime_ns, st.st_size)
    with _store_guard:
        if key == _cache_key:
            return _cache
    for _ in range(5):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            break
        except (OSError, ValueError):
            time.sleep(0.05)  # a writer mid-replace on Windows; never fatal
    else:
        return {}
    if not isinstance(data, dict):
        data = {}
    with _store_guard:
        _cache_key, _cache = key, data
    return data


@contextlib.contextmanager
def _writing():
    """Read-modify-write of the store under the cross-process store lock. Yields
    the parsed store; whatever it holds on exit is written back atomically."""
    import file_lock

    path = store_path()
    lock = file_lock.get(path)
    with _store_guard:
        held = lock.acquire(10.0)
        try:
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if not isinstance(data, dict):
                    data = {}
            except (OSError, ValueError):
                data = {}
            data.setdefault("passes", {})
            data.setdefault("refuses", {})
            data.setdefault("needs_person", {})
            data.setdefault("no_use", {})
            data.setdefault("refused", {})  # host -> the last token it refused
            yield data
            data["v"] = 1
            _write_atomic(path, data)
        finally:
            if held:
                lock.release()


def _write_atomic(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    # Windows refuses os.replace while a reader has the target open; readers hold
    # it for milliseconds, so a short retry covers it.
    for attempt in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    try:
        os.remove(tmp)
    except OSError:
        pass


def stored(url_or_host: str) -> Optional[Pass]:
    """The saved pass for this host with at least one live cookie, or None."""
    host = _host(url_or_host)
    data = (_read().get("passes") or {}).get(host)
    p = Pass.from_json(host, data) if isinstance(data, dict) else None
    return p if p is not None and p.live_cookies() else None


def all_stored() -> List[Pass]:
    out = []
    for host, data in (_read().get("passes") or {}).items():
        p = Pass.from_json(host, data) if isinstance(data, dict) else None
        if p is not None and p.live_cookies():
            out.append(p)
    return out


def _put(p: Pass) -> None:
    """Save under every host it is for: a site that moved is asked for by its old
    address and answers from its new one."""
    with _writing() as data:
        for host in p.hosts:
            data["passes"][host] = p.to_json()
            data["refuses"].pop(host, None)
            data["needs_person"].pop(host, None)
            data["no_use"].pop(host, None)


def keep(p: Pass) -> None:
    """Save a pass earned outside obtain() that the site has just accepted (Android:
    crawlee_utils._fetch_past_check, mangafire_vrf, playwright_utils)."""
    if p.live_cookies():
        p.accepted = True
        _put(p)


def note_accepted(p: Pass) -> None:
    """The site answered normally to this saved pass. Kept in the store because the job
    that meets its refusal is another one (note_refused)."""
    if p.accepted:
        return
    p.accepted = True
    with _writing() as data:
        for host, d in data["passes"].items():
            if (cur := Pass.from_json(host, d or {})) is not None and cur.token == p.token:
                d["accepted"] = True


def forget(token: str, hosts=()) -> bool:
    """Delete the saved pass the site refused, under every host it was saved for.
    By its token: another job may have stored a newer pass meanwhile. `hosts`: who
    refused it, for a pass that was never saved."""
    with _writing() as data:
        gone = [host for host, d in data["passes"].items()
                if (cur := Pass.from_json(host, d or {})) is not None and cur.token == token]
        for host in gone:
            del data["passes"][host]
        for host in {*gone, *hosts}:
            data["refused"][host] = token
    return bool(gone)


def refused_token(url_or_host: str) -> str:
    """The last token this host refused, "" when none is known."""
    return str((_read().get("refused") or {}).get(_host(url_or_host)) or "")


def _mark(kind: str, hosts, ttl_s: float, why: str) -> None:
    with _writing() as data:
        for host in hosts:
            data[kind][host] = {"until": time.time() + ttl_s, "why": why[:300]}


def _marked(kind: str, url_or_host: str) -> Optional[str]:
    entry = (_read().get(kind) or {}).get(_host(url_or_host))
    if isinstance(entry, dict) and float(entry.get("until") or 0) > time.time():
        return str(entry.get("why") or "") or "refused"
    return None


def refuses_fresh_passes(url_or_host: str) -> Optional[str]:
    """Why this host is known to refuse a freshly earned pass, while that holds."""
    return _marked("refuses", url_or_host)


def needs_person(url_or_host: str) -> Optional[str]:
    """Why this host's check is left to a person, while that holds."""
    return _marked("needs_person", url_or_host)


# ---------------------------------------------------------------------------
# When a browser may run
# ---------------------------------------------------------------------------

# Per PROCESS, not a ContextVar: download image pools and other bare threads start
# with an empty context (memory contextvar-worker-thread-trap), and a gate they
# cannot read is a gate that silently says no. Off by default: a process that
# never says otherwise (tests, api.py, gui.py) only ever uses saved passes.
_quiet_mode = False
_thread_opt = threading.local()


def allow_quiet_passes(allowed: bool = True) -> None:
    """Set by aio-dl.py main() for downloads and --list-chapters: any thread of this
    process may earn a pass in a hidden browser."""
    global _quiet_mode
    _quiet_mode = bool(allowed)


@contextlib.contextmanager
def no_quiet_pass():
    """No quiet pass from this thread while inside: saved passes only. For work
    that must not wait on a browser, e.g. a cross-site search's fan-out running
    inside a download process (search_orchestrator, match_session)."""
    prev = getattr(_thread_opt, "off", 0)
    _thread_opt.off = prev + 1
    try:
        yield
    finally:
        _thread_opt.off = prev


def quiet_pass_allowed() -> bool:
    return (_quiet_mode and not getattr(_thread_opt, "off", 0) and _browser_allowed()
            and not _embedder())


def _browser_allowed() -> bool:
    return (os.environ.get(NO_BROWSER_ENV) or "").strip() != "1"


def _embedder_browser():
    from . import browser_backend as _bb

    return _bb.custom_backend("cf")


def can_earn_quietly() -> bool:
    """May and can this install run a hidden pass, whatever the process mode:
    for obtain(quiet=True)."""
    return _browser_allowed() and solver_available()


def solver_available() -> bool:
    """CAPABILITY: can this install run the pass browser at all (Patchright or
    Playwright importable, and no launch failure recorded in this process)."""
    if _solver_unavailable:
        return False
    if _embedder():
        backend = _embedder_browser()
        return backend is not None and backend.supports_challenge_solving
    import importlib.util
    return any(importlib.util.find_spec(m) is not None for m in ("patchright", "playwright"))


# ---------------------------------------------------------------------------
# obtain
# ---------------------------------------------------------------------------

_host_locks: Dict[str, threading.Lock] = {}
_host_locks_guard = threading.Lock()
# host -> why its quiet pass failed in THIS process; no second launch.
_failed: Dict[str, str] = {}
_last_failure: Dict[str, str] = {}
# Hosts whose page did not even load in this process's hidden browser (person_may_pass).
_unloaded: set = set()
# Hosts whose tab the person closed: this job does not open it again for the next page.
_skipped: set = set()


def last_failure(url_or_host: str) -> str:
    """Why the last obtain() for this host came back empty, "" if it did not."""
    return _last_failure.get(_host(url_or_host), "")


def obtain(url: str, *, rejected: Optional[str] = None, may_ask: bool = False,
           quiet: bool = False, person_wait_s: float = PERSON_WAIT_S, since: float = 0.0) -> Optional[Pass]:
    """A pass for url's host, or None (last_failure says why).

    1. The saved pass, unless it is `rejected` (the token the site just refused,
       which is then deleted from the store).
    2. A quiet pass, if this thread may run one (quiet_pass_allowed, or `quiet`:
       the search's feed, sites/check_feed.py, which runs beside the search
       instead of holding it up) and the host neither failed one in this process
       nor is known to refuse fresh passes or to need a person.
    3. If `may_ask` (the caller holds the person permission; crawlee_utils
       interactive_solve_allowed), a tab in the visible window. Not again in this
       process after the person closed it.
    `since`: only a pass earned after that time will do (ask_person).
    One call per host at a time in this process and across processes; whoever
    waited re-reads the store first, so a pass another job just earned is used.
    """
    host = _host(url)
    if not host:
        return None
    with _host_locks_guard:
        lock = _host_locks.setdefault(host, threading.Lock())
    def usable(p: Optional[Pass]) -> bool:
        return p is not None and p.token != rejected and p.earned >= since

    with lock:
        p = stored(host)
        if usable(p):
            return p
        if p is not None and p.token == rejected:
            note_refused(p, "the site does not accept its pass from this app")
        known = _failed.get(host) or refuses_fresh_passes(host) or needs_person(host)
        quiet = (quiet_pass_allowed() or (quiet and _browser_allowed())) and not known
        ask = bool(may_ask) and _browser_allowed() and (since > 0 or host not in _skipped)
        may_quiet = quiet
        if not (quiet or ask):
            _last_failure[host] = known or f"{NOT_BY_ITSELF}, and this job may not open a browser"
            return None
        cross = _cross_lock(host)
        # Who may ask waits as long as the button's window may stay open; the others are
        # turned away before this by the needs_person mark a window sets.
        if not cross.acquire(BUTTON_WAIT_S + 30 if ask else QUIET_WAIT_S * 3, strict=True):
            p = stored(host)
            if usable(p):
                return p
            _last_failure[host] = "another job is passing this check"
            return None
        try:
            p = stored(host)  # earned by another job while we waited
            if usable(p):
                return p
            if may_quiet:  # and what another job found out while we waited
                known = refuses_fresh_passes(host) or needs_person(host)
                quiet = not known
                if known and not ask:
                    _last_failure[host] = known
                    return None
            got = None
            if quiet:
                got = _solver().run("quiet", url, QUIET_WAIT_S)
                if got.get("outcome") == "check":
                    cf_state.note_check(url, by_browser=True)  # the browser saw it, even if the HTTP client did not
                if got.get("outcome") not in ("passed", "busy"):
                    _failed[host] = got.get("why") or NOT_BY_ITSELF
                    if got.get("outcome") == "check":
                        _mark("needs_person", [host], NEEDS_PERSON_TTL_S, _failed[host])
                    elif got.get("unloaded"):
                        _unloaded.add(host)
            if (got is None or got.get("outcome") != "passed") and ask:
                # First, so that no other job waits minutes for this window.
                _mark("needs_person", [host], NEEDS_PERSON_TTL_S, "a person is asked to pass it")
                got = _solver().run("person", url, person_wait_s)
                if got.get("outcome") == "check":  # and not what the quiet pass met before it
                    cf_state.note_check(url, by_browser=True)
                if got.get("closed"):
                    _skipped.add(host)
            if not got or got.get("outcome") != "passed":
                _last_failure[host] = (got or {}).get("why") or "did not clear"
                if (got or {}).get("no_use"):
                    # In the store: the window is in another process than the search
                    # or the update check that offers the button.
                    _mark("no_use", [host], NO_USE_TTL_S, _last_failure[host])
                if (got or {}).get("refusal"):  # behind the check, or in its place
                    cf_state.note(url, got["refusal"], by_browser=True)
                return None
            p = Pass(host, got["cookies"], got["user_agent"], time.time(), got["by"], fresh=True,
                     answered=got.get("host") or "")
            _put(p)
            _last_failure.pop(host, None)
            return p
        finally:
            cross.release()


def _cross_lock(host: str):
    import file_lock

    return file_lock.get(os.path.join(_dir(), "cf-pass-locks", host))


def being_passed(url_or_host: str) -> bool:
    """Is ANOTHER process passing this host's check right now (its window may be open)?"""
    lock = _cross_lock(_host(url_or_host))
    if not lock.acquire(0.0, strict=True):
        return True
    lock.release()
    return False


def person_may_pass(url: str) -> bool:
    """Is it worth showing this check to a person? THE rule for the button. Not where a
    pass changes nothing (the site refuses fresh ones from this app, a browser gets in
    without one), where a browser met a block or a rate limit instead, or where the
    page did not load in it."""
    host = _host(url)
    return (bool(host) and _browser_allowed() and solver_available() and host not in _unloaded
            and refuses_fresh_passes(host) is None and _marked("no_use", host) is None
            and not cf_state.browser_refusal(host))


def page_for_person(hosts) -> str:
    """The page of the first of these checked hosts (cf_state.pending_hosts) a person
    may pass, "" when there is none. What the app's button opens."""
    return next((page for page in map(cf_state.check_page, hosts) if person_may_pass(page)), "")


def pass_refused(hosts) -> bool:
    """Did one of these checked hosts refuse a pass this app had just earned (so there is
    no button: person_may_pass)? Then the app must not say the check could not be passed:
    it was, and the site turned the connection away all the same. Consumers: grep
    pass_refused (aio_search_cli.py, aio-dl.py, aio_core/library/update_check.py,
    UI-source/src/lib/checks.js)."""
    return any(refuses_fresh_passes(host) is not None for host in hosts)


def ask_person(pages: List[str], on_result) -> None:
    """The "Pass the check" button: every page in a tab of one window, at once; any
    order, and closing a tab skips that site. on_result(page, pass or None, why) as each
    ends, one at a time. Returns when all have. A saved pass is no answer: the check
    was seen in spite of it."""
    said = threading.Lock()
    clicked = time.time()

    def one(page: str) -> None:
        try:
            p = obtain(page, may_ask=True, person_wait_s=BUTTON_WAIT_S, since=clicked)
            why = "" if p is not None else last_failure(page) or "the check was not passed"
        except Exception as exc:  # noqa: BLE001 - one site must not end the others
            p, why = None, _one_line(exc)
        with said:
            on_result(page, p, why)

    threads = [threading.Thread(target=one, args=(page,), name="ask-person", daemon=True) for page in pages]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def note_refused(p: Pass, why: str) -> None:
    """The site refused pass `p`: a fresh one (FIRST_USE_S) makes the host "refuses
    fresh passes" for REFUSES_TTL_S across jobs; a saved one is just deleted."""
    forget(p.token, p.hosts)
    if p.fresh or (p.by in ("person", "window") and not p.accepted and time.time() - p.earned < FIRST_USE_S):
        for host in p.hosts:
            _failed[host] = why
        _mark("refuses", p.hosts, REFUSES_TTL_S, why)


# ---------------------------------------------------------------------------
# The session hook
# ---------------------------------------------------------------------------

_RESEND_MARK = "_aio_cf_pass_resend"


def watch_session(session: Any) -> None:
    """Load every saved pass into `session` and hook it so a check answer is
    re-sent once with a pass. Called by http_session.create_http_session."""
    try:
        for p in all_stored():
            p.apply(session.cookies)
    except Exception:
        pass
    session.hooks.setdefault("response", []).append(functools.partial(_on_response, weakref.ref(session)))


def _is_check(response: Any, stream: bool) -> bool:
    # A streamed body (an image) is judged by its header alone; handlers keep that case.
    try:
        return cf_state.response_kind(response, stream) == cf_state.NEEDS_CHECK
    except Exception:
        return False


def _on_response(session_ref, response, *args, **kwargs):
    """requests response hook. Returns a replacement response, or None to keep
    `response`. A broken pass must not break a fetch, so nothing of the pass's own is
    raised. One thing is: the request sent again WITH the pass getting no answer
    (_NoAnswer). Kept as "still the check", that read as the site refusing its pass and
    closed the site for REFUSES_TTL_S (tablet, 2026-12-25: manhuaus's server timed out
    behind its check). The caller gets the timeout it would have got without a check."""
    try:
        return _answer_with_pass(session_ref, response, kwargs)
    except _NoAnswer as gone:
        raise gone.error from None
    except Exception:
        return None


class _NoAnswer(Exception):
    """The request sent again with a pass raised `error` (a timeout, a dropped connection)."""

    def __init__(self, error: BaseException) -> None:
        super().__init__(str(error))
        self.error = error


def _answer_with_pass(session_ref, response, kwargs):
    """_on_response's work. Raises _NoAnswer; anything else it raises is swallowed there."""
    request = response.request
    if getattr(request, _RESEND_MARK, False):
        return None
    stream = bool(kwargs.get("stream"))
    if not _is_check(response, stream):
        _accepted_by(response)
        return None
    cf_state.note_check(response.url)
    session = session_ref()
    if session is None:
        return None
    sent_ua = request.headers.get("User-Agent", "")
    for _ in range(2):  # a saved pass refused -> one fresh one
        saved = stored(response.url)
        rejected = (saved.token if saved is not None and saved.sent_in(request.headers.get("Cookie", ""))
                    and sent_ua == saved.user_agent else None)
        p = obtain(response.url, rejected=rejected)
        if p is None:
            return None
        p.apply(session.cookies)
        if _session_default_ua(session) and p.user_agent:
            session.headers["User-Agent"] = p.user_agent
        try:
            new = _resend(session, request, p, kwargs)
        except requests.RequestException as exc:
            # Not a verdict on the pass, and no longer "behind a check": the site
            # did not answer. Off the record as a check, or the search's feed
            # (sites/check_feed.py _one, refuse) calls the pass refused.
            cf_state.note_failed(response.url, f"no answer behind its check: {type(exc).__name__}")
            raise _NoAnswer(exc)
        if new is None:
            return None
        if not _is_check(new, stream):
            _close(response)
            _accepted_by(new)
            kind = cf_state.response_kind(new, stream)
            if kind:  # past the check, and refused behind it
                cf_state.note(new.url, kind)
            return new
        _close(new)
        if not p.sent_in(new.request.headers.get("Cookie", "")):
            return None  # its cookies are not for this address: nothing was refused
        note_refused(p, f"refused a fresh pass (sent as {sent_ua[:60]!r})" if p.fresh
                     else "refused its saved pass")
        if p.fresh:
            return None
    return None


def _accepted_by(response) -> None:
    """Remember that the site took the pass this request carried. Only for a person's:
    nothing asks it of the others, and this runs on every answer."""
    if response.status_code < 300:
        p = stored(response.url)
        if (p is not None and p.by in ("person", "window") and not p.accepted
                and p.sent_in(response.request.headers.get("Cookie", ""))):
            note_accepted(p)


def _session_default_ua(session) -> bool:
    """True when the session still has the shared identity (no handler pinned its
    own UA), so it may adopt a pass's UA for every later request."""
    from .http_session import SESSION_USER_AGENT
    return session.headers.get("User-Agent") == SESSION_USER_AGENT


def _resend(session, request, p: Pass, kwargs: dict):
    body = request.body
    if body is not None and not isinstance(body, (bytes, str)):
        return None  # a generator or file body cannot be replayed
    prep = request.copy()
    prep.headers.pop("Cookie", None)
    prep.prepare_cookies(session.cookies)
    if p.user_agent:
        prep.headers["User-Agent"] = p.user_agent
    setattr(prep, _RESEND_MARK, True)
    send_kwargs = {k: kwargs[k] for k in ("timeout", "verify", "proxies", "stream", "cert") if k in kwargs}
    # No redirects here: the outer send follows them from what this returns.
    return session.send(prep, allow_redirects=False, **send_kwargs)


def _close(response) -> None:
    try:
        response.close()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# The solver thread
# ---------------------------------------------------------------------------

_solver_unavailable = ""
_solver_instance: Optional["_Solver"] = None
_solver_guard = threading.Lock()


def _solver():
    global _solver_instance
    with _solver_guard:
        if _solver_instance is None:
            _solver_instance = _EmbedderSolver() if _embedder() else _Solver()
        return _solver_instance


class _EmbedderSolver:
    """Android: run() of _Solver, by the app's WebView. It has one window for people,
    so its checks come one after another (ChallengeSolver.kt), not in tabs."""

    def run(self, kind: str, url: str, wait_s: float) -> dict:
        backend = _embedder_browser()
        rejected = refused_token(url)
        try:
            if backend is None:
                raise RuntimeError("no in-app browser")
            got = (backend.solve_challenge(url, timeout_s=wait_s) if kind == "person"
                   else backend.pass_quietly(url, rejected=rejected))
        except Exception as exc:  # noqa: BLE001 - declined, timed out, not loaded
            return {"outcome": "check" if kind == "person" else "error", "why": _one_line(exc), "unloaded": True}
        outcome = got.get("outcome") or "passed"
        if outcome == "busy":
            return {"outcome": outcome, "why": "other checks were being passed first"}
        if outcome != "passed":
            kinds = {"blocked": cf_state.REFUSED, "rate_limited": cf_state.RATE_LIMITED}
            return {"outcome": outcome, "why": NOT_BY_ITSELF if outcome == "check" else "the site refuses this connection",
                    "refusal": kinds.get(outcome, "")}
        cookies = got.get("cookies") or []
        if not cookies:
            return {"outcome": "error", "why": "the check cleared but set no cookie", "no_use": True}
        p = embedder_pass(url, got)
        if rejected and p.token == rejected:
            return {"outcome": "error", "why": "the site lets the in-app browser through, but not this app",
                    "no_use": True}
        return {"outcome": "passed", "cookies": p.cookies, "user_agent": p.user_agent,
                "by": "window" if kind == "person" else "webview", "host": p.hosts[-1]}

    def stop(self) -> None:
        pass


def embedder_pass(url: str, got: dict) -> Pass:
    """What the embedder's browser earned for `url`, as a Pass. Its cookie store tells
    names and values only, so the cookies are given to the whole answering host (with
    and without www, as a check sets them) and kept until refused."""
    answered = _host(got.get("url") or url)
    cookies = [{**c, "domain": "." + answered, "path": c.get("path") or "/"} for c in got.get("cookies") or []]
    return Pass(_host(url), cookies, str(got.get("user_agent") or ""), time.time(), "webview", answered=answered)


class _Solver:
    """The one thread that owns Patchright (its sync API is bound to the thread
    that started it). It works on several passes at once: each is a generator
    (_pass_steps) that gives the thread back between looks at its page.

    Quiet passes share one headless browser, a fresh context per pass (nothing
    leaks between hosts), QUIET_TABS at a time; it is closed after IDLE_CLOSE_S
    without work. Measured 2026-12-23: 6 hosts cleared in 17 s that way, 3 hosts
    took 62 s in browsers of their own, one after the other. What a person passes is
    in a browser of its own, one window with a tab per site (_Window), as many as asked."""

    def __init__(self) -> None:
        self._q: "queue.Queue" = queue.Queue()
        self._pw = None
        self._browser = None  # the shared headless one
        self._window: Optional["_Window"] = None
        self._ua = ""
        self._thread = threading.Thread(target=self._loop, name="cf-pass", daemon=True)
        self._thread.start()

    def run(self, kind: str, url: str, wait_s: float) -> dict:
        """One pass, blocking the caller; any thread, several at once:
        {"outcome": "passed" | "check" | "no_check" | "blocked" | "error" | "busy"
        (Android: no page was free), "why", "cookies", "user_agent", "by", "host" (who
        answered, after redirects), "closed" (by the person), "unloaded" (the page)}."""
        if _solver_unavailable:
            return {"outcome": "error", "why": _solver_unavailable}
        fut: _futures.Future = _futures.Future()
        self._q.put((fut, kind, url, wait_s))
        try:
            return fut.result(timeout=wait_s + 90)
        except _futures.TimeoutError:
            fut.cancel()  # still queued: the loop skips it
            return {"outcome": "error", "why": "the browser did not answer in time"}
        except Exception as exc:
            return {"outcome": "error", "why": _one_line(exc)}

    def stop(self) -> None:
        self._q.put(None)
        self._thread.join(timeout=10)

    def _loop(self) -> None:
        waiting: List[tuple] = []  # asked for, not started
        active: List[tuple] = []   # (future, steps, kind)
        try:
            while True:
                try:
                    if active or waiting:
                        item = self._q.get_nowait()
                    else:
                        item = self._q.get(timeout=IDLE_CLOSE_S if self._browser else None)
                    if item is None:
                        return
                    waiting.append(item)
                    continue  # take everything that is queued before working on
                except queue.Empty:
                    if not (active or waiting):
                        self._close_browser()
                        continue
                asked = False
                for item in list(waiting):
                    fut, kind, url, wait_s = item
                    if kind != "person" and sum(1 for job in active if job[2] != "person") >= QUIET_TABS:
                        continue
                    waiting.remove(item)
                    if fut.set_running_or_notify_cancel():
                        active.append((fut, _pass_steps(self, kind, url, wait_s), kind))
                        asked = asked or kind == "person"
                for job in list(active):
                    try:
                        next(job[1])
                        continue
                    except StopIteration as done:
                        result = done.value
                    except BaseException as exc:  # noqa: BLE001 - reported to the caller
                        result = {"outcome": "error", "why": _one_line(exc)}
                    active.remove(job)
                    job[0].set_result(result)
                if asked and self._window is not None:
                    self._window.show_first()
                if active:
                    time.sleep(0.25)
        finally:
            for fut, steps, _kind in active:
                steps.close()  # runs its finally: closes the page
                fut.set_result({"outcome": "error", "why": "the job is ending"})
            for item in waiting:
                if item[0].set_running_or_notify_cancel():
                    item[0].set_result({"outcome": "error", "why": "the job is ending"})
            self._close_browser()
            if self._pw is not None:
                try:
                    self._pw.stop()
                except Exception:
                    pass

    # -- on the solver thread only --

    def playwright(self):
        if self._pw is None:
            self._pw = _start_playwright()
        return self._pw

    def quiet_browser(self):
        """The shared headless browser, started again if it died."""
        if self._browser is not None and not self._browser.is_connected():
            self._browser = None
        if self._browser is None:
            self._browser = _launching(lambda: self.playwright().chromium.launch(
                headless=True, channel=_channel()))
        return self._browser

    def person_window(self) -> "_Window":
        """The visible window, opened again if the person closed it."""
        if self._window is None or self._window.closed:
            self._window = _Window(self)
        return self._window

    def user_agent(self) -> str:
        if not self._ua:
            self._ua = _pinned_user_agent(self)
        return self._ua

    def _close_browser(self) -> None:
        browser, self._browser = self._browser, None
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass


class _Window:
    """The one visible window of a process: a tab per check, gone with its last tab.
    On the solver thread only."""

    def __init__(self, solver: "_Solver") -> None:
        self.closed = False
        self._tabs: list = []
        _remove_dead_profiles()
        self._profile = tempfile.mkdtemp(prefix=_PROFILE_PREFIX)
        # Held as long as this process lives: tells _remove_dead_profiles it is in use.
        self._in_use = _profile_lock(self._profile)
        self._in_use.acquire(5.0)  # a sweep may be looking at the new, still empty folder
        try:
            # no_viewport: a window a person uses must show the page at the window's
            # own size (memory playwright-viewport-vs-window).
            self.ctx = _launching(lambda: solver.playwright().chromium.launch_persistent_context(
                self._profile, headless=False, channel=_channel(), user_agent=solver.user_agent(), no_viewport=True))
        except Exception:
            self._remove_profile()
            raise
        self.ctx.on("close", lambda *_: setattr(self, "closed", True))
        self._blank = self.ctx.pages[0] if self.ctx.pages else None  # the tab it opens with

    def open_tab(self):
        page, self._blank = self._blank or self.ctx.new_page(), None
        self._tabs.append(page)
        return page

    def show_first(self) -> None:
        """Each new tab comes to the front; begin with the first."""
        try:
            self._tabs[0].bring_to_front()
        except Exception:
            pass  # closed meanwhile

    def close_tab(self, page) -> None:
        self._tabs.remove(page)
        try:
            if self._tabs:
                page.close()
            else:
                self.closed = True
                self.ctx.close()
        except Exception:
            pass
        if not self._tabs:
            # A window closed by its X is still ending, and holds its files.
            for _ in range(30):
                if self._remove_profile():
                    break
                time.sleep(0.1)

    def _remove_profile(self) -> bool:
        shutil.rmtree(self._profile, ignore_errors=True)
        if os.path.exists(self._profile):
            return False
        _drop_lock(self._in_use)
        return True


_PROFILE_PREFIX = "aio-cf-pass-"


def _profile_lock(profile: str):
    import file_lock

    return file_lock.get(os.path.join(_dir(), "cf-pass-locks", os.path.basename(profile)))


def _drop_lock(lock) -> None:
    lock.release()
    try:
        os.remove(lock.path)
    except OSError:
        pass


def _remove_dead_profiles() -> None:
    """Profiles of windows whose process was killed (Cancel in the app, a quit)."""
    root = tempfile.gettempdir()
    try:
        names = [n for n in os.listdir(root) if n.startswith(_PROFILE_PREFIX)]
    except OSError:
        return
    for name in names:
        lock = _profile_lock(name)
        if not lock.held() and lock.acquire(0.0, strict=True):
            shutil.rmtree(os.path.join(root, name), ignore_errors=True)
            _drop_lock(lock)


def _stop_solver() -> None:
    if _solver_instance is not None:
        try:
            _solver_instance.stop()
        except Exception:
            pass


atexit.register(_stop_solver)


def _one_line(exc: BaseException) -> str:
    text = " ".join(str(exc).split()) or type(exc).__name__
    return text[:200]


def _start_playwright():
    global _solver_unavailable
    try:
        from patchright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
        except ImportError:
            _solver_unavailable = "Patchright is not installed"
            raise RuntimeError(_solver_unavailable)
    return sync_playwright().start()


def _channel() -> str:
    from .browser_identity import BROWSER_CHANNEL
    return BROWSER_CHANNEL


def _launching(launch):
    """Run a browser launch. channel="chromium" only: the headless shell (the
    default headless launch) never clears a check (measured), so there is no
    fallback to it. A failure makes the solver unavailable for this process,
    said once."""
    global _solver_unavailable
    try:
        return launch()
    except Exception as exc:
        _solver_unavailable = f"the bundled Chromium did not start: {_one_line(exc)}"
        print(f"[!] Check pass: {_solver_unavailable}", file=sys.stderr)
        raise RuntimeError(_solver_unavailable)


def _pinned_user_agent(solver: "_Solver") -> str:
    """The browser's own UA, stabilized (browser_identity), probed once per
    Chromium build and cached in UA_FILE as "<executable>|<mtime>|<ua>"."""
    from .browser_identity import FALLBACK_UA, probe_true_user_agent, stabilize_user_agent

    exe = ""
    try:
        exe = solver.playwright().chromium.executable_path
        key = f"{exe}|{int(os.path.getmtime(exe))}"
    except Exception:
        key = exe or "?"
    path = os.path.join(_dir(), UA_FILE)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            cached_key, _, ua = fh.read().strip().rpartition("|")
        if cached_key == key and _STABLE_UA_RE.match(ua):
            return ua
    except Exception:
        pass
    ctx = solver.quiet_browser().new_context()
    try:
        ua = stabilize_user_agent(probe_true_user_agent(ctx, ctx.new_page())) or ""
    finally:
        ctx.close()
    if not _STABLE_UA_RE.match(ua):
        ua = FALLBACK_UA
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"{key}|{ua}")
    except Exception:
        pass
    return ua


def _page_state(page) -> str:
    """cf_state.page_kind of the live page, "" for a normal page, "navigating"
    while a check replaces its document (page.content() raises then) or before
    there is a page to judge."""
    try:
        html = page.content()
        if len(html) < 2_000 and page.evaluate("document.readyState") == "loading":
            return "navigating"
    except Exception:
        return "navigating"
    return cf_state.page_kind(html)


def _pass_steps(solver: _Solver, kind: str, url: str, wait_s: float):
    """One pass as a generator: yields between looks at the page, returns
    _Solver.run's result."""
    ua = solver.user_agent()
    person = kind == "person"
    t_launch = time.monotonic()
    if person:
        window = solver.person_window()
        ctx, page = window.ctx, window.open_tab()
    else:
        ctx = solver.quiet_browser().new_context(user_agent=ua)
    try:
        if not person:
            page = ctx.new_page()
        documents: List[bool] = []  # the page's answers so far: was it marked as a check?
        page.on("response", lambda r: _note_document(page, r, documents))
        try:
            # "commit", not a loaded page: this call holds up the other passes.
            page.goto(url, wait_until="commit", timeout=20_000)
        except Exception as exc:
            return {"outcome": "error", "why": f"could not load the page: {_one_line(exc)}", "unloaded": True}
        t0 = time.monotonic()  # the wait starts at the page, not at the launch
        saw_check = False
        while True:
            if page.is_closed():
                return {"outcome": "check", "why": "it was closed before the check was passed", "closed": True}
            state = _page_state(page)
            if state == "check":
                saw_check = True
            elif state == "blocked":
                return {"outcome": "blocked", "why": "the site has blocked this connection",
                        "refusal": cf_state.REFUSED}
            elif state == "rate_limited":
                return {"outcome": "blocked", "why": "the site is rate limiting this connection",
                        "refusal": cf_state.RATE_LIMITED}
            elif state != "navigating":
                # A look can miss the check: another pass's page load holds this
                # thread for seconds. Then its trail says so: the answer was marked
                # as one, or the page has loaded itself again since.
                if saw_check or any(documents[:-1]) or len(documents) > 1:
                    break  # cleared
                return {"outcome": "no_check", "why": "a browser gets in without a check, "
                        "but this connection is refused", "no_use": True}
            if time.monotonic() - t0 >= wait_s:
                return {"outcome": "check", "why": "the check was not passed in time" if person
                        else NOT_BY_ITSELF}
            yield
        t_clear = time.monotonic()
        while time.monotonic() - t_clear < 1.5:  # let the clearance cookie land
            yield
        # The host that ANSWERED: a site that moved forwards to its new address,
        # and the check, with its cookies, is the new address's.
        host = _host(page.url) or _host(url)
        cookies = [_cookie_json(c) for c in ctx.cookies() if _belongs(c, host)
                   and not _ANALYTICS_RE.match(c.get("name") or "")]
        if not cookies:
            return {"outcome": "error", "why": "the check cleared but set no cookie", "no_use": True}
        print(f"[*] Check pass: {host} cleared in {time.monotonic() - t_launch:.1f}s "
              f"({'window' if person else 'hidden browser'})", file=sys.stderr)
        return {"outcome": "passed", "cookies": cookies, "user_agent": ua, "by": kind, "host": host}
    finally:
        if person:
            window.close_tab(page)
        else:
            try:
                ctx.close()
            except Exception:
                pass


def _note_document(page, response, documents: List[bool]) -> None:
    """A response event of _pass_steps' page: keep the main document's answers,
    without the redirects that led to them."""
    try:
        if (response.request.is_navigation_request() and response.frame == page.main_frame
                and not 300 <= response.status < 400):
            documents.append(str(response.headers.get("cf-mitigated") or "").lower() == "challenge")
    except Exception:
        pass  # a response without a frame (a service worker's), or a closing page


def _belongs(cookie: dict, host: str) -> bool:
    domain = _host((cookie.get("domain") or "").lstrip("."))
    return bool(domain) and (host == domain or host.endswith("." + domain) or domain.endswith("." + host))


def _cookie_json(c: dict) -> dict:
    return {"name": c.get("name", ""), "value": c.get("value", ""), "domain": c.get("domain", ""),
            "path": c.get("path", "/"), "expires": c.get("expires", -1)}


def reset_for_tests() -> None:
    global _cache_key, _cache, _quiet_mode, _solver_unavailable
    _cache_key, _cache = None, {}
    _failed.clear()
    _last_failure.clear()
    _unloaded.clear()
    _skipped.clear()
    _quiet_mode = False
    _solver_unavailable = ""
