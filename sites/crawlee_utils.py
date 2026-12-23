"""Anti-bot fetch utilities for bot-protected sites.

Three strategies are provided:
1. impit (Chrome/Firefox TLS impersonation, handles zstd/brotli) — fast, no browser launch.
   Use for sites that are blocked by header/fingerprint checks but serve readable HTML.
2. desktop: sites/cf_pass.py — saved passes, a hidden headless browser that earns one
   (downloads and update checks), and a visible window for a person (downloads only).
3. an embedder-supplied browser (sites/browser_backend.py) — Android installs its in-app
   WebView here. A hidden page usually clears the check by itself (pass_quietly, any job);
   failing that, a download shows it to the person holding the phone (solve_challenge).
   get_cf_session prefers it over cf_pass when one is installed.

Handlers must ask `cf_solver_available()` before deciding they cannot rescue a
challenge; gating on an import flag made the whole rescue vanish on any platform
without that import (grep cf_solver_available for the four handlers this bit).

The window of 2 and the second half of 3 put a challenge in front of a PERSON, so they
are additionally gated on `interactive_solve_allowed()` — an opt-in, dynamically-scoped
permission that only a foreground download grants. The hidden steps have their own
per-process gate (cf_pass.quiet_pass_allowed).

Hosts whose check was not passed are recorded in sites/cf_state.py, so that a
search or an update check can tell "blocked" from "nothing there".
Read the "TWO SEPARATE QUESTIONS" block further down before touching either gate.

All functions are synchronous and safe to call from multiprocessing subprocesses.
"""

from __future__ import annotations

from contextlib import contextmanager as _contextmanager
from contextvars import ContextVar as _ContextVar
from typing import TYPE_CHECKING, List, Optional
from urllib.parse import urljoin

from . import cf_state as _cf_state

if TYPE_CHECKING:  # `ContextVar[bool]` in an annotation, without the runtime import
    from contextvars import ContextVar

# ---------------------------------------------------------------------------
# impit — fast TLS/browser impersonation (part of crawlee's dependency set)
# ---------------------------------------------------------------------------

try:
    import impit as _impit
    IMPIT_AVAILABLE = True
except ImportError:
    IMPIT_AVAILABLE = False


def fetch_html_impit(
    url: str,
    browser: str = "chrome",
    headers: Optional[dict] = None,
    timeout: float = 20.0,
) -> str:
    """Fetch a URL using impit (Chrome/Firefox TLS fingerprint impersonation).

    Handles zstd, brotli, and gzip compression transparently.
    Much faster than Camoufox (no browser launch), but cannot execute JS.

    Args:
        url: Page URL to fetch.
        browser: Browser to impersonate ('chrome' or 'firefox').
        headers: Extra headers to send.
        timeout: Request timeout in seconds.

    Returns:
        Full page HTML string.

    Raises:
        RuntimeError: If impit is not installed.
        impit's own errors when the request fails; for a 4xx/5xx answer with
        `.response` (impit leaves it out), which second_try reads.
    """
    if not IMPIT_AVAILABLE:
        raise RuntimeError("impit is not installed (should be part of crawlee)")
    client = _impit.Client(browser=browser, follow_redirects=True, timeout=timeout)
    resp = client.get(url, headers=headers or {})
    try:
        resp.raise_for_status()
    except Exception as exc:
        exc.response = resp
        raise
    return resp.text


# ---------------------------------------------------------------------------
# The in-process pass cache.
#
# {domain -> {"cookies": [...], "user_agent": str, "ts": float}}, written by
# get_cf_session whoever earned the pass. Readers besides this module:
# sites/mangafire_vrf.py and sites/comix.py (grep _cf_cookie_cache), which inject
# it into their own browsers. On desktop the durable copy is sites/cf_pass.py's
# store; this cache only mirrors it for those readers. On Android it is the rescue's
# own cache (25 min); what the site accepted goes to cf_pass's store too.
# ---------------------------------------------------------------------------

import threading as _threading
import time as _time
from urllib.parse import urlparse as _urlparse

_cf_cookie_cache: dict = {}          # domain -> {cookies, user_agent, ts}
_cf_cookie_lock = _threading.Lock()
_CF_COOKIE_TTL = 25 * 60             # 25 minutes (cf_clearance lasts ~30 min)

# One solve per host at a time (Android path), so workers of different sites do
# not wait for each other's check. Desktop serializes inside cf_pass.obtain.
_cf_solve_locks: dict = {}


def _clearance(cookies) -> str:
    """The cf_clearance value in a [{name, value}] list, or ""."""
    return next((c.get("value") or "" for c in cookies or [] if c.get("name") == "cf_clearance"), "")


def _block_background_solve(base_url: str, domain: str, why: str = "") -> None:
    """Raises InteractiveSolveBlocked, after saying once per host what would help."""
    warn_cf_rescue(
        base_url,
        (why or "did not clear by itself") + ", and this is a background "
        "operation (search / probe / update-check). Not opening a "
        "window; re-run this series as a download to pass it once.",
        kind="background",
    )
    raise InteractiveSolveBlocked(
        f"Cloudflare check on {domain} needs a person, "
        f"which is not permitted in this context" + (f" ({why})" if why else "")
    )


def ask_person_to_pass(base_url: str) -> dict:
    """Show the check at *base_url* to the person, through the embedder's browser
    (Android's window), and return {cookies, user_agent}. Needs the permission
    (interactive_solve_allowed); raises InteractiveSolveBlocked without it. The caller
    saves it (cf_pass.keep) once the site took it: the window also closes on a pass
    the site has stopped accepting.

    For callers that already watched the check fail to clear by itself:
    _embedder_pass here, mangafire_vrf._ensure_cleared, playwright_utils.
    """
    from . import browser_backend as _bb

    domain = _urlparse(base_url).netloc
    if not interactive_solve_allowed():
        _block_background_solve(base_url, domain)
    backend = _bb.custom_backend("cf")
    if backend is None or not backend.supports_challenge_solving:
        raise RuntimeError("no in-app browser to show the check in")
    result = backend.solve_challenge(base_url, timeout_s=_bb.CHALLENGE_SOLVE_TIMEOUT_S)
    with _cf_cookie_lock:
        _cf_cookie_cache[domain] = {"cookies": result["cookies"], "user_agent": result["user_agent"],
                                    "url": result.get("url"), "ts": _time.time()}
    return result


def _embedder_pass(backend, base_url: str, domain: str, rejected: Optional[str], check_seen: bool) -> dict:
    """The embedder's two steps: quietly (any job), then a person (downloads only).

    `rejected` is the clearance the site just refused, "" when it refused a
    session without one, None when nothing was tried yet. A quiet pass that brings
    the same one back cannot help: the site takes the browser but not this
    process's HTTP client, and a window would only earn that pass again.
    """
    from . import cf_pass

    dead = rejected or cf_pass.refused_token(base_url)  # a session's hook may have been refused it
    try:
        got = backend.pass_quietly(base_url, rejected=dead)
        if got.get("outcome") == "busy":
            raise RuntimeError(f"other sites' checks are still being passed; {domain} had to wait too long")
    except Exception:
        # Not loaded, or too many checks at once. A download can still show the window.
        if not (check_seen and interactive_solve_allowed()):
            raise
        return ask_person_to_pass(base_url)
    outcome = got.get("outcome")
    if outcome == "passed":
        if (dead or rejected is not None) and _clearance(got["cookies"]) == dead:
            raise RuntimeError(f"{domain} lets the in-app browser through, but not the downloader")
        return got
    if outcome in ("blocked", "rate_limited"):
        kind = _cf_state.REFUSED if outcome == "blocked" else _cf_state.RATE_LIMITED
        _cf_state.note(base_url, kind, by_browser=True)
        raise Refused(f"{domain} has blocked this connection; wait, or use another source" if outcome == "blocked"
                      else f"{domain} is rate limiting this connection; try again later", kind)
    _cf_state.note_check(base_url, by_browser=True)  # the hidden page saw it, even if the HTTP client did not
    return ask_person_to_pass(base_url)


def _desktop_pass(base_url: str, domain: str, rejected: Optional[str], check_seen: bool) -> dict:
    """get_cf_session's desktop branch: one cf_pass.obtain, mirrored into
    _cf_cookie_cache for its readers (mangafire_vrf, comix).

    THE person gate for desktop is here: may_ask is the caller's
    interactive_solve_allowed(), read on the CALLER's thread (cf_pass runs the
    browser on its own thread, where the ContextVar would read its default).
    Raised, not returned empty: callers already treat a raising solve as "keep
    the challenged body and warn" or "try the next rung"."""
    from . import cf_pass

    may_ask = interactive_solve_allowed()
    p = cf_pass.obtain(base_url, rejected=rejected, may_ask=may_ask)
    if p is None:
        why = cf_pass.last_failure(base_url)
        kind = _cf_state.browser_refusal(base_url)
        if kind:  # from this look or an earlier one: nobody can pass that
            raise Refused(f"{domain}: {why or 'refuses this connection'}", kind)
        if not may_ask:
            if not check_seen and not _cf_state.pending_check(base_url):
                raise InteractiveSolveBlocked(f"{domain} refused the request" + (f" ({why})" if why else ""))
            _block_background_solve(base_url, domain, why)
        raise RuntimeError(f"{domain}: {why or 'the check was not passed'}")
    got = {"cookies": p.live_cookies(), "user_agent": p.user_agent, "ts": _time.time()}
    with _cf_cookie_lock:
        _cf_cookie_cache[domain] = got
    return {**got, "pass": p}


def get_cf_session(
    base_url: str, *, rejected: Optional[str] = None, check_seen: bool = True
) -> "requests.Session":
    """Return a requests.Session pre-loaded with valid CF cookies for *base_url*.

    Cached cookies are reused while fresh. Otherwise:
      * with an embedder browser (Android): the pass its cookie store holds, or
        one a hidden page earns by itself; for a download, then the window. The
        session takes that browser's User-Agent: a pass works with no other
        (measured 2026-12-16).
      * on desktop: sites/cf_pass.obtain — the saved pass, else a hidden
        browser (when this process allows quiet passes), else a window for a
        download. The session takes the pass's User-Agent, which is the
        shared session's own.

    Args:
        base_url: Any URL on the target domain (used to identify / solve CF).
        rejected: The cf_clearance the site just refused ("" = refused without
            one). Skips a cached or saved pass equal to it.
        check_seen: False when the site refused this client without showing a
            check. A background call then reports no check; an embedder's hidden
            page may still find one.

    Raises:
        InteractiveSolveBlocked: a person is needed and this call may not ask.
        Refused: the browser met a block or a rate limit instead of the check.
        RuntimeError: no solver, or the solve failed.
    """
    # Cross-file: sites/browser_backend.py:custom_backend.
    from . import browser_backend as _bb

    _backend = _bb.custom_backend("cf")
    _use_backend = _backend is not None and _backend.supports_challenge_solving

    import requests as _requests

    domain = _urlparse(base_url).netloc
    if not _use_backend:
        got = _desktop_pass(base_url, domain, rejected, check_seen)
        session = _requests.Session()
        session._aio_pass = got["pass"]  # read by fetch_html_with_cf_cookies on a refusal
        session.headers["User-Agent"] = got["user_agent"]
        for c in got["cookies"]:
            session.cookies.set(c["name"], c["value"], domain=c.get("domain") or domain,
                                path=c.get("path") or "/")
        return session

    with _cf_cookie_lock:
        solve_lock = _cf_solve_locks.setdefault(domain, _threading.Lock())

    with solve_lock:
        with _cf_cookie_lock:
            got = _cf_cookie_cache.get(domain)
        if got and _time.time() - got["ts"] >= _CF_COOKIE_TTL:
            got = None
        if got and rejected is not None and _clearance(got["cookies"]) == rejected:
            got = None
        if not got:
            got = _embedder_pass(_backend, base_url, domain, rejected, check_seen)
            got = {"cookies": got["cookies"], "user_agent": got["user_agent"], "url": got.get("url"),
                   "ts": _time.time()}
            with _cf_cookie_lock:
                _cf_cookie_cache[domain] = got

    from . import cf_pass

    session = _requests.Session()
    session.headers["User-Agent"] = got["user_agent"]
    session._aio_pass = cf_pass.embedder_pass(base_url, got)  # saved once the site accepts it
    session._aio_pass.apply(session.cookies)
    return session


_CF_CHALLENGE_PHRASES = (
    "just a moment",
    "checking your browser",
    "enable javascript and cookies",
    "cf-browser-verification",
    "cloudflare ray id",
    "cf_chl_opt",
    "challenge-platform",
)

_CF_PLAIN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def _count_cf_phrases(text: str) -> int:
    """How many of _CF_CHALLENGE_PHRASES appear in *text*.

    The one primitive both detectors below share, so the phrase list can never
    drift between the HTTP-body check and the rendered-DOM check. Bounds the
    scan: an interstitial is ~5 KB of mostly inline script and the markers are
    all near the top, so lowercasing a whole 2 MB reader page would be pure
    waste on the hot path.
    """
    if not text:
        return 0
    lower = text[:200_000].lower()
    return sum(1 for phrase in _CF_CHALLENGE_PHRASES if phrase in lower)


def looks_like_cf_interstitial(text: str, title: Optional[str] = None) -> bool:
    """True when *text* is Cloudflare's interstitial, judged WITHOUT a status code.

    For callers holding a RENDERED DOM rather than an HTTP body — i.e. a
    Playwright `page.content()`. Two things make is_cf_challenge wrong there:
    there is no status code to key on (a browser that followed the challenge
    reports nothing useful), and its 200-branch requires `len(text) < 15_000`,
    which a hydrated interstitial (Turnstile iframe, inline challenge script)
    can exceed. So this drops the length gate and raises the phrase bar to 2 to
    keep the false-positive rate where the length gate used to hold it.

    `title` is checked as well because "just a moment..." is the interstitial's
    <title> and survives even when the body markup is unrecognisable.

    Deliberately NOT merged with sites/comix.py:_looks_like_waf_challenge —
    comix runs Cloudflare AND its own first-party CAPTCHA, only the latter needs
    a human, and conflating them would send a solvable CF challenge down the
    "ask the user" path. Cross-file: sites/mangafire_vrf.py:_challenged.
    """
    if title and "just a moment" in title.lower():
        return True
    return _count_cf_phrases(text) >= 2


def is_cf_challenge(status_code: int, text: str) -> bool:
    """True for a page a browser can pass (a check served as 403, 429, 503 or 200),
    by cf_state.page_kind. False for Cloudflare's block and rate-limit pages and for
    a dead server's error page: no pass helps there, and a rescue would only start a
    browser and then report a check that never was. For those, see second_try."""
    if status_code == 200 and len(text or "") >= 15_000:
        return False
    return status_code in (200, 403, 429, 503) and _cf_state.page_kind(text) == "check"


def is_cf_block(text: str) -> bool:
    """Cloudflare's block page: a refusal, with nothing to pass. Twin: looksLikeBlock
    in android/.../browser/BrowserJs.kt."""
    return _cf_state.page_kind(text) == "blocked"


# Hosts that refused both clients (second_try): not asked twice again in this process.
_refused_twice: set = set()
# Hosts that let the second one in: a page refused later is that page's own matter.
_second_opens: set = set()


def second_try(url: str, status_code: int, text: str, timeout: float = 20.0) -> Optional[str]:
    """The page from the browser-like client (impit), when the usual one was refused
    (401, 403, a block page) and not by a check; else None, and the caller keeps what
    it has. Some servers turn the usual client away by its handshake alone.

    One request per refused page; a host that turns this client away too (a refusal, a
    check, a rate limit) is not tried again (user decision 2026-12-23), one that merely
    failed (a timeout, a 5xx) is. Never after a rate limit: that asks for less. A check
    goes on the record: somebody can pass that, and nobody the bare refusal before it."""
    host = _cf_state._host(url)
    if (not IMPIT_AVAILABLE or host in _refused_twice
            or _cf_state.refusal_kind(status_code, None, text) != _cf_state.REFUSED):
        return None
    try:
        html = fetch_html_impit(url, browser="chrome", timeout=timeout)
        kind = _cf_state.refusal_kind(403, None, html) if _cf_state.page_kind(html) else ""
    except Exception as exc:
        html, kind = "", _refusal_of(exc)
    if kind and host not in _second_opens:
        _refused_twice.add(host)
    if kind == _cf_state.NEEDS_CHECK:
        _cf_state.note_check(url)
    if kind or not html:
        return None
    _second_opens.add(host)
    _cf_state.note_passed(url)
    return html


def second_try_after(exc: BaseException, url: str) -> Optional[str]:
    """second_try for a make_request that RAISED the refusal: it does for a body under
    100 characters ("error code: 1010") and for one it takes for a rate limit
    ("Access Denied"; aio-dl.py _RL_BODY_KEYWORDS). None: let `exc` go on."""
    behind = getattr(exc, "response", None)
    try:
        return second_try(url, behind.status_code, behind.text) if behind is not None else None
    except Exception:
        return None


def _refusal_of(exc: BaseException) -> str:
    """The cf_state kind an exception stands for, "" when it is no refusal."""
    kind = getattr(exc, "kind", "")
    behind = getattr(exc, "response", None)
    if kind or behind is None:
        return kind
    return _cf_state.refusal_kind(behind.status_code, behind.headers, behind.text)


def fetch_html_with_cf_cookies(
    url: str,
    base_url: Optional[str] = None,
    extra_headers: Optional[dict] = None,
    timeout: float = 20.0,
) -> str:
    """Fetch *url*, getting past a Cloudflare check only when there is one.

    1. A plain requests.get() with a realistic User-Agent.
    2. A check, or a bare 403: get_cf_session() and the same request with its
       pass. A pass the site refuses is replaced, so a saved one that expired
       does not end the rescue.

    Anything else that fails (no network, 404, a server error) is raised as what
    it is. It used to go to the solver, which then reported a Cloudflare check
    for a Wi-Fi dropout; and no solve can help, since step 2 sends the same
    request from the same client.

    Args:
        url: Page URL to fetch.
        base_url: Override the URL used to trigger the CF solve (defaults to url).
        extra_headers: Additional headers to send.
        timeout: requests timeout in seconds.

    Raises:
        requests.RequestException: the request failed for a reason of its own.
        RuntimeError: the check was not passed.

    A rate limit or a refusal is put on the record (sites/cf_state.py) here and not
    only by rescue_cf_html: these requests have no session hook to do it, and
    likemanga and kappabeast call this directly.
    """
    try:
        return _fetch_past_check(url, base_url, extra_headers, timeout)
    except InteractiveSolveBlocked:
        raise  # a check, and on record as one
    except Exception as exc:
        kind = _refusal_of(exc)
        if kind:
            behind = getattr(exc, "response", None)
            _cf_state.note_refusal(url, kind, behind is None or bool(_cf_state.page_kind(behind.text)))
        raise


def _fetch_past_check(url: str, base_url: Optional[str], extra_headers: Optional[dict], timeout: float) -> str:
    """fetch_html_with_cf_cookies without the record."""
    import requests as _req
    from . import browser_backend as _bb, cf_pass

    headers = {"User-Agent": _CF_PLAIN_UA}
    if extra_headers:
        headers.update(extra_headers)

    resp = _req.get(url, headers=headers, timeout=timeout)
    check_seen = is_cf_challenge(resp.status_code, resp.text)
    _raise_if_refused(url, resp)
    if check_seen:
        _cf_state.note_check(url)
    elif resp.status_code != 403:
        resp.raise_for_status()
        _cf_state.note_passed(url, resp.url)
        return resp.text

    rejected: Optional[str] = None
    # embedder: saved pass, quiet page, person; desktop: saved pass, fresh one
    embedder = _bb.custom_backend("cf") is not None
    if base_url and _urlparse(base_url).hostname != _urlparse(url).hostname:
        base_url = None  # a handler's other domain: a pass is good for its own host only
    attempts = 3 if embedder else 2
    for _ in range(attempts):
        try:
            session = get_cf_session(base_url or url, rejected=rejected, check_seen=check_seen)
        except Exception as exc:
            if check_seen or isinstance(exc, Refused) or _cf_state.pending_check(url):
                raise
            raise Refused(f"HTTP 403 without a Cloudflare check; {exc}", _cf_state.REFUSED) from exc
        if extra_headers:
            session.headers.update(extra_headers)
        resp = session.get(url, timeout=timeout)
        if not is_cf_challenge(resp.status_code, resp.text):
            _raise_if_refused(url, resp)
            resp.raise_for_status()
            _cf_state.note_passed(url, resp.url)
            if embedder:
                # Only now: the in-app browser also hands out passes the site has
                # stopped accepting.
                cf_pass.keep(session._aio_pass)
            return resp.text
        used = session._aio_pass  # the cf_pass.Pass it was built from
        if not used.sent_in(resp.request.headers.get("Cookie") or ""):
            raise RuntimeError(f"{_urlparse(url).netloc} does not get the cookies of its check")
        cf_pass.note_refused(used, "refused a fresh pass" if used.fresh else "refused its saved pass")
        rejected = _clearance(used.cookies) if embedder else used.token
        if used.fresh:
            break
        check_seen = True
        _cf_state.note_check(url)
    raise RuntimeError(f"{_urlparse(url).netloc} refused the request again after its check was passed")


def _raise_if_refused(url: str, resp) -> None:
    """An HTTPError for an answer that says itself it is a rate limit or a block: no
    pass helps, so no browser is started for it. A bare 403 goes on to the pass,
    since a check may stand behind it."""
    if resp.status_code < 400 or _cf_state.page_kind(resp.text) not in ("blocked", "rate_limited"):
        return
    import requests as _req

    raise _req.HTTPError(f"HTTP {resp.status_code}: {_urlparse(url).netloc} refuses this connection", response=resp)


def sync_cf_cookies(scraper, url: str) -> None:
    """If we have cached CF cookies for url's domain, sync them and User-Agent to scraper."""
    # Gate on the CACHE, not on any solver's import: the cache is written by
    # whoever solved the challenge (get_cf_session, either platform). An old
    # import-flag gate made this a SILENT no-op on Android — every solved
    # challenge got thrown away, cookies never reached the scraper, and the next
    # request was challenged again with no indication why.
    domain = _urlparse(url).netloc
    domain_no_www = domain[4:] if domain.startswith("www.") else domain

    with _cf_cookie_lock:
        cached = _cf_cookie_cache.get(domain) or _cf_cookie_cache.get(domain_no_www)
        if cached:
            # Sync user agent
            scraper.headers["User-Agent"] = cached["user_agent"]
            # Sync cookies
            for c in cached["cookies"]:
                scraper.cookies.set(
                    c["name"],
                    c["value"],
                    domain=c.get("domain", domain),
                    path=c.get("path", "/"),
                )


# ---------------------------------------------------------------------------
# CF rescue seam — the gate + the diversion + the log, shared by every handler
# that detects a Cloudflare interstitial in a response it already has.
#
# Consumers: sites/madara.py (_fetch_html, the chokepoint for 244 handlers),
# sites/manhwaread.py (image path), sites/mangathemesia.py (_fetch_html_guarded,
# 28 handlers), sites/weebcentral.py (its own fallback ladder).
# Offline coverage: tests/test_cf_rescue_seam.py.
#
# TWO SEPARATE QUESTIONS, and conflating them is what shipped a hole here once:
#   cf_solver_available()      — CAPABILITY. "Does this process own a solver?"
#   interactive_solve_allowed() — PERMISSION. "May I interrupt a human RIGHT NOW?"
# A rescue needs both. The first is a property of the install; the second is a
# property of the CALL CONTEXT, which is why it is dynamically scoped rather
# than passed as an argument (see the block below).
# ---------------------------------------------------------------------------

# Is a human sitting in front of this call, expecting it to do work?
#
# DEFAULT IS FALSE — interactive solving is OPT-IN, and main()'s foreground
# download is the only opt-in. That direction is deliberate and was chosen after
# the first attempt at this shipped protecting 1 of ~6 call sites: with opt-OUT,
# a path nobody remembered to mark pops a Chrome window mid-search or launches a
# ChallengeActivity on someone's phone, and the only way to find out is to see it
# happen. With opt-IN, a path nobody remembered to mark merely loses the window —
# it still gets impit, a cached or quiet pass, and says so on stderr.
# Degraded and visible beats surprising and interactive, so the default is the
# one that stays safe the next time a call site is missed.
#
# CONSEQUENCE WORTH KNOWING: `--list-chapters` and `--search` never opt in, so
# desktop library update-checks and the Android update sweep are non-interactive
# BY CONSTRUCTION — those are precisely the runs that must never demand a human.
#
# THREADING TRAP, designed around rather than worked around: a fresh thread does
# NOT inherit the spawning thread's context — it starts empty and reads the
# DEFAULT. So the permission cannot be granted around a pool submission and
# expected to reach the workers, and (the direction that matters here) a worker
# can never accidentally inherit a download's permission. The search probe still
# sets False explicitly in its worker (match_session.py, grep
# interactive_solving) so the guarantee does not rest on how its threads are
# started, e.g. a --multi-source download that probes inside an
# already-opted-in main().
_INTERACTIVE_SOLVE: "ContextVar[bool]" = _ContextVar(
    "aio_cf_interactive_solve", default=False
)


class Refused(RuntimeError):
    """The site refused, and no check is in the way. `kind`: cf_state's word for it."""

    def __init__(self, message: str, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


class InteractiveSolveBlocked(RuntimeError):
    """A solve was needed, a solver existed, and the context forbade using it.

    Distinct from "no solver installed" on purpose: the caller's fallback is the
    same (keep the challenged body / try the next rung) but the OPERATOR's fix is
    opposite — install the browser, versus re-run this as a foreground download.
    """


@_contextmanager
def interactive_solving(allowed: bool = True):
    """Scope permission to open a browser/WebView for a CF solve.

    Restores the previous value on exit, including on exception, so a download
    that raises cannot leave the permission set for whatever runs next in the
    same thread. Enter it INSIDE the thread whose calls it should govern.
    """
    token = _INTERACTIVE_SOLVE.set(bool(allowed))
    try:
        yield
    finally:
        _INTERACTIVE_SOLVE.reset(token)


def allow_interactive_solving_for_this_run() -> None:
    """Grant the permission for the REST OF THIS CONTEXT, with no way to undo it.

    For an entry point that owns its whole process and has no enclosing scope to
    hang a `finally` on — i.e. exactly one caller, aio-dl.py's main(), which runs
    to EOF and returns from many points. Everything else must use
    `interactive_solving()` so the grant is scoped.

    Safe despite being unscoped because every run has a PROCESS of its own on
    both platforms (Android: aio_core/hosts/engine_child.py), so the grant ends
    with the run. Only tests call main() inside a longer-lived process;
    tests/conftest.py undoes it there (grep _no_interactive_solve_leak).
    """
    _INTERACTIVE_SOLVE.set(True)


def interactive_solve_allowed() -> bool:
    """May this call block on a human solving a challenge? See the block above.

    Named for the question it answers, not for the mechanism. The old name at
    this check site (`cf_solver_available`) asked about the INSTALL and read as
    though it had already settled the permission question, which is a large part
    of why a background search reached an interactive solve.
    """
    return bool(_INTERACTIVE_SOLVE.get())


def cf_solver_available(*, embedder_only: bool = False) -> bool:
    """True when SOMETHING in this process can get a caller past a CF interstitial.

    CAPABILITY ONLY — it does not ask whether using that solver is appropriate
    here. Pair it with interactive_solve_allowed() at any site that would open a
    window; get_cf_session enforces that pairing itself, so the common path
    cannot forget.

    Gate every rescue on this, never on an import flag. get_cf_session has
    more than one solver behind it (the embedder's, cf_pass on desktop), so an
    import flag is the wrong question — and four
    handlers kept asking it, inside `except Exception: pass`, which meant the
    interstitial HTML was parsed as the page with nothing logged. The visible
    symptom was never Cloudflare: a challenge page yields no title and no
    chapters, so the run died on "No chapters selected."

    embedder_only=True asks the narrower "did an embedder install a backend via
    sites/browser_backend.set_backend_factory". Only tests use it now: the order
    of the rescue tiers lives in rescue_cf_html.
    """
    try:
        from . import browser_backend as _bb

        backend = _bb.custom_backend("cf")
        if backend is not None and backend.supports_challenge_solving:
            return True
    except Exception:
        pass
    if embedder_only:
        return False
    from . import cf_pass

    return cf_pass.solver_available()


def rescue_cf_html(
    url: str,
    *,
    base_url: Optional[str] = None,
    scraper=None,
    timeout: float = 20.0,
) -> str:
    """Re-fetch *url* through whichever solver this process has, and hand the
    clearance to *scraper*.

    The sync_cf_cookies half is not optional bookkeeping: the handler's own
    later requests (chapter pages, image URLs) go through `scraper`, so without
    it every one of them is challenged again and only the single rescued page
    ever succeeds.

    Raises whatever the solve raises. Callers decide what a failed rescue
    means — for madara/manhwaread/mangathemesia it means "keep the body we
    already had and warn", for weebcentral it means "try the next rung".

    THREE RESCUE TIERS:

      1. impit — headless TLS impersonation, no window, no wait. Always tried
         first and NEVER gated, which is what keeps the interactive gate from
         being a capability regression: a background search on desktop still
         rescues itself here, silently, exactly as it did before the gate.
      2. an embedder browser (Android) — a hidden page, for any job; for a
         download, then a ChallengeActivity.
      3. sites/cf_pass.py (desktop) — the saved pass, a hidden browser when the
         process allows it, a visible window for a download.

    Tiers 2 and 3 both run through get_cf_session, which holds the permission
    check, so this function does not repeat it.
    """
    # Tier 1. A challenged body coming back from impit is not a rescue, so it
    # falls through rather than being returned as the page (the exact mistake
    # this seam exists to stop). Status 200 is the right argument here: impit
    # raises on transport failure, so anything returned WAS a 200 body.
    if IMPIT_AVAILABLE:
        try:
            html = fetch_html_impit(url, browser="chrome", timeout=timeout)
            if html and not is_cf_challenge(200, html):
                _cf_state.note_passed(url, base_url)
                return html
        except Exception:
            pass

    # Tiers 2-3.
    try:
        html = fetch_html_with_cf_cookies(url, base_url=base_url, timeout=timeout)
    except InteractiveSolveBlocked:
        raise  # a check, and on record as one
    except Exception as exc:
        # Recorded because most callers go on with the body they had, which is
        # the check's page: without this its empty parse would count as an answer.
        if not _refusal_of(exc):  # that one is on record already
            _cf_state.note_failed(url, str(exc) or type(exc).__name__)
        raise
    if scraper is not None:
        sync_cf_cookies(scraper, url)
    return html


def fetch_html_guarded(url: str, scraper, make_request, *, base_url: Optional[str] = None) -> str:
    """`make_request(url, scraper).text`, rescued when it is a Cloudflare check.

    For handlers on plain HTTP: make_request hands a check's page back like any
    other 403 (aio-dl.py), and parsed, it is a series without chapters. Never
    raises for a failed rescue: it warns and returns the body it had. What
    make_request raises is raised, unless the second client gets the page.
    Used by: sites/mangathemesia.py, sites/manhuaus.py. sites/madara.py and
    sites/manhwaread.py have their own variants.
    """
    try:
        response = make_request(url, scraper)
    except Exception as exc:
        html = second_try_after(exc, url)
        if html is None:
            raise
        return html
    html = response.text
    try:
        if is_cf_challenge(response.status_code, html):
            if cf_solver_available():
                try:
                    html = rescue_cf_html(url, base_url=base_url, scraper=scraper)
                except Exception as exc:
                    warn_cf_rescue(url, f"rescue failed: {exc}")
            else:
                warn_cf_no_solver(url)
        else:
            html = second_try(url, response.status_code, html) or html
    except Exception:
        pass  # a broken rescue must not kill an otherwise fine fetch
    return html


# One line per (host, kind) per process. These are standing conditions, not
# per-request events: a fully-blocked site would otherwise print the same line
# once per chapter for a 200-chapter run.
_cf_warn_seen: set = set()


def warn_cf_rescue(url: str, reason: str, *, kind: str = "failed") -> None:
    """Report a Cloudflare rescue that did not happen, on **stderr**.

    stderr, not stdout, because aio_search_cli.py writes its JSON to stdout and
    a network-noise line there corrupts the whole `--search-json` payload (same
    reason sites/hardening.py moved its cooldown lines; grep sys.stderr there).

    `kind` is the dedup key, so a host that has no solver at all says so once
    rather than once per chapter.
    """
    host = ""
    try:
        host = _urlparse(url).netloc
    except Exception:
        pass
    key = (host, kind)
    if key in _cf_warn_seen:
        return
    _cf_warn_seen.add(key)
    try:
        import sys as _sys

        print(
            f"[!] Cloudflare challenge on {host or url}: {reason}",
            file=_sys.stderr,
        )
    except Exception:
        pass


def warn_cf_no_solver(url: str) -> None:
    """The challenge was detected and nothing in this process can solve it.

    Split out from warn_cf_rescue only so the wording lives in one place — it
    is the message a user hits on a bare `pip install`-less environment, and it
    has to name the fix rather than the symptom.
    """
    warn_cf_rescue(
        url,
        "no solver available — the app's bundled Chromium (Patchright) is missing; "
        "re-run the app's setup, or run inside the Android app, which solves "
        "challenges in its own WebView. "
        "Serving the challenge page as-is; expect a missing title and no chapters.",
        kind="no-solver",
    )
