"""Which hosts this process could not read, and why: behind a browser check it has
not got past, rate limited, or refused.

Why it exists: handlers swallow a check in many places (a search helper that
reads any refusal as "no hits", a chapter request whose failure means "no
chapters"), so a blocked site used to look like an empty one: an update check
said "up to date", a search said nothing. Raising from the session instead
would be retried by make_request and swallowed by those same handlers. So the
fact is recorded here, and whoever is about to report "nothing" asks first.

Who writes: every shared HTTP session, through watch_session (grep it in
sites/http_session.py); sites/cf_pass.py (what its browser saw);
sites/crawlee_utils.py's rescue; sites/mangafire_vrf.py
and sites/playwright_utils.py for checks seen in a page. Who reads: aio-dl.py
--list-chapters (grep _exit_if_check_pending) and sites/search_orchestrator.py
(grep left_out).

The kinds are apart because what helps differs: NEEDS_CHECK a pass, RATE_LIMITED
waiting, REFUSED nothing here (another source), FAILED a rescue that ended for a
reason of its own, such as a dead server behind the check. refusal_kind is the one
place that tells them apart.

The last answer wins: a host that answers normally again is off the record, and a
refusal does not count once another address of the same site has answered (_recorded).
Two exceptions: a bare 403/429 does not take a check off it (note_refusal), and what
a browser saw stays until the host answers (note, by_browser): the HTTP client goes on
being shown the check in front of it, and says nothing new with that.
Process-wide, which is per job (every run is its own process). Imports nothing
of the project: http_session.py loads it into every run, and cf_pass.py (which
http_session also loads) imports it.
"""

from __future__ import annotations

import itertools
import re
from typing import Any, Callable, Iterable, NamedTuple, Optional
from urllib.parse import urlparse

# The kinds; also the `error` / `status` words the update check and the search
# report them with (FAILED: "unreadable"). Cross-file:
# aio_core/library/update_check.py, aio_core/search.py, SearchTab.jsx.
NEEDS_CHECK = "needs_check"
RATE_LIMITED = "rate_limited"
REFUSED = "refused"
FAILED = "failed"
_RANK = (NEEDS_CHECK, RATE_LIMITED, REFUSED, FAILED)  # of several hosts, the one to name


class Unread(NamedTuple):
    host: str
    kind: str
    why: str  # only for FAILED


# host without www. -> (kind, why) (a dict: its operations are atomic)
_pending: dict = {}
# The hosts whose entry is what a browser saw.
_by_browser: set = set()
# When a host was last put on the record, and when it last answered normally.
_noted_at: dict = {}
_answered_at: dict = {}
_clock = itertools.count(1)
# Called after every change of the record; aio-dl.py --list-chapters sets it.
on_change: Optional[Callable[[], None]] = None
# host -> the first page that showed the check, for whoever passes it: some sites
# check only their search page, and their home page would show nothing to pass.
_check_page: dict = {}


def _host(url_or_host: str) -> str:
    text = str(url_or_host or "")
    host = (urlparse(text).hostname if "://" in text else text.split("/")[0].split(":")[0]) or ""
    host = host.lower()
    return host[4:] if host.startswith("www.") else host


def _changed() -> None:
    if on_change is not None:
        try:
            on_change()
        except Exception:
            pass  # a report must not break a fetch


def note(url_or_host: str, kind: str, why: str = "", by_browser: bool = False) -> None:
    """Put a host on the record as `kind`, whatever it was before; but a check does
    not replace what a browser found in its place or behind it."""
    host = _host(url_or_host)
    if not host:
        return
    _noted_at[host] = next(_clock)
    if by_browser:
        _by_browser.add(host)
    elif host in _by_browser and _pending.get(host, ("",))[0] != kind:
        if kind == NEEDS_CHECK:
            return
        _by_browser.discard(host)
    if kind == NEEDS_CHECK and "://" in str(url_or_host):
        _check_page.setdefault(host, str(url_or_host))
    if _pending.get(host) != (kind, why):
        _pending[host] = (kind, why)
        _changed()


def note_check(url_or_host: str, by_browser: bool = False) -> None:
    note(url_or_host, NEEDS_CHECK, by_browser=by_browser)


def note_refusal(url: str, kind: str, says_so: bool) -> None:
    """What the HTTP client was answered. says_so: the page itself names its kind
    (page_kind); a bare 403/429 of a host behind a check, or one whose browser found
    the reason, says nothing new."""
    host = _host(url)
    if kind == NEEDS_CHECK or says_so or not (
            host in _by_browser or _pending.get(host, ("",))[0] == NEEDS_CHECK):
        note(url, kind)


def browser_refusal(url_or_host: str) -> str:
    """RATE_LIMITED or REFUSED when that is what a browser last met on this host, else ""."""
    host = _host(url_or_host)
    kind = _pending.get(host, ("",))[0] if host in _by_browser else ""
    return kind if kind in (RATE_LIMITED, REFUSED) else ""


def note_failed(url_or_host: str, why: str) -> None:
    note(url_or_host, FAILED, " ".join(str(why).split())[:300] or "unknown error")


def note_passed(*urls_or_hosts: Optional[str]) -> None:
    """Pass the URL asked for AND the one that answered: a site that moved is
    recorded under its new host (the session hook sees the final URL)."""
    for item in urls_or_hosts:
        if item:
            _answered_at[_host(item)] = next(_clock)
            _by_browser.discard(_host(item))
    gone = [_pending.pop(_host(item or ""), None) for item in urls_or_hosts]
    for item in urls_or_hosts:
        _check_page.pop(_host(item or ""), None)
    if any(gone):
        _changed()


def _recorded(urls_or_hosts: Iterable[str]) -> list:
    """An Unread for each of these hosts, or subdomain of one, on the record."""
    hosts = [h for h in map(_host, urls_or_hosts) if h]

    def under(record: dict) -> list:
        return [(p, entry) for h in hosts for p, entry in list(record.items()) if p == h or p.endswith("." + h)]

    # A refusal counts only as the site's LAST answer: a handler goes on to its next
    # address after one, and what that says is the site's word (user decision 2026-12-23).
    answered = max((at for _p, at in under(_answered_at)), default=0)
    return [Unread(p, *entry) for p, entry in under(_pending)
            if entry[0] != REFUSED or _noted_at.get(p, 0) > answered]


def _hosts_of(handler: Any) -> list:
    base = getattr(handler, "base_url", None)
    return [*(getattr(handler, "domains", None) or ()), *([base] if isinstance(base, str) else [])]


def pending_check(*urls_or_hosts: str) -> Optional[str]:
    """The first of these hosts (or a subdomain of one) still behind a check, else None."""
    return next((u.host for u in _recorded(urls_or_hosts) if u.kind == NEEDS_CHECK), None)


def pending_hosts(handler: Any) -> list:
    """Every host of a site handler still behind a check, in its own order."""
    return list(dict.fromkeys(u.host for u in _recorded(_hosts_of(handler)) if u.kind == NEEDS_CHECK))


def pending_for(handler: Any, *urls: str) -> Optional[str]:
    """pending_check for a site handler: its domains, its base_url, and `urls`."""
    return pending_check(*urls, *_hosts_of(handler))


def check_page(host: str) -> str:
    """The page to pass this host's check on (an item of pending_hosts)."""
    return _check_page.get(host) or f"https://{host}/"


def unread(handler: Any, *urls: str, only: Optional[str] = None) -> Optional[Unread]:
    """What kept this process from reading `urls` or the handler's hosts (None: only
    `urls`): of several, the one most worth naming (_RANK). None when nothing did.
    `only`: name nothing but this host. What the others answered still counts
    against a refusal (_recorded), so give the handler too."""
    found = _recorded([*urls, *([only] if only else ()), *(_hosts_of(handler) if handler is not None else ())])
    if only:
        found = [u for u in found if u.host == _host(only)]
    return min(found, key=lambda u: _RANK.index(u.kind), default=None)


def reset() -> None:
    global on_change
    on_change = None
    _pending.clear()
    _by_browser.clear()
    _check_page.clear()
    _noted_at.clear()
    _answered_at.clear()


_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
# Cloudflare's own refusals by a site's rule: banned address, country, browser or rule hit.
_CF_REFUSED_RE = re.compile(r"\berror(?: code:)? (?:100[5-9]|101[0-2]|1020)\b")


def page_kind(body: Any) -> str:
    """What a refusal page is, from its body alone: "check" (a browser check that
    clears by itself or with a click: Cloudflare's managed check, Hostinger's and
    DDoS-Guard's "Checking your browser"), "blocked" (Cloudflare's "you have been blocked", or its
    error page for a rule of the site), "rate_limited" (Cloudflare errors 1015 and,
    for a site past its plan, 1027), or "" for anything else.

    A check needs the check page's own marker (`_cf_chl_opt`), its exact title, or (on a
    short page: DDoS-Guard has it only in the body) its "checking your browser before", not
    phrases such as "challenge-platform": Cloudflare injects that into ordinary pages,
    so a dead site's 503 page read as a check. And a series may be called "Just a
    Moment". Measured on the 2026-12-23 census bodies: 26 Cloudflare and 9 Hostinger
    checks found, the 5 block pages, the 429 and both 503 origin errors not.
    Cross-file: refusal_kind below; crawlee_utils.is_cf_challenge; cf_pass._page_state."""
    if isinstance(body, (bytes, bytearray)):
        body = bytes(body[:200_000]).decode("utf-8", "replace")
    low = str(body or "")[:200_000].lower()
    if not low:
        return ""
    if "you have been blocked" in low:
        return "blocked"
    if ("error code: 1015" in low or "error 1015" in low or "temporarily rate limited" in low
            or "you are being rate limited" in low):
        return "rate_limited"
    if "used cloudflare to restrict access" in low or (len(low) < 15_000 and _CF_REFUSED_RE.search(low)):
        return "blocked"
    if "cf_chl_opt" in low:
        return "check"
    match = _TITLE_RE.search(low)
    title = (match.group(1) if match else "").strip()
    if title in ("just a moment...", "just a moment\u2026") or "checking your browser" in title:
        return "check"
    if len(low) < 15_000 and "checking your browser before" in low:
        return "check"
    return ""


_KIND_OF_PAGE = {"check": NEEDS_CHECK, "blocked": REFUSED, "rate_limited": RATE_LIMITED}


def refusal_kind(status: int, headers: Any = None, body: Any = None) -> str:
    """Why an HTTP answer is not the page asked for: NEEDS_CHECK, RATE_LIMITED,
    REFUSED, or "" (a page, a missing page, a server error).

    The page's own word goes before its status: Cloudflare sends checks as 403, 429
    and 503. A 403 or 401 nobody explains counts as refused, which is true of the
    answer and not always of the site: readers ask only when they found nothing."""
    if str((headers or {}).get("cf-mitigated") or "").lower() == "challenge":
        return NEEDS_CHECK
    page = page_kind(body) if body and status in (200, 401, 403, 429, 503) else ""
    if page == "check" or (page and status != 200):
        return _KIND_OF_PAGE[page]
    return RATE_LIMITED if status == 429 else REFUSED if status in (401, 403, 451) else ""


def response_kind(response: Any, stream: bool = False) -> Optional[str]:
    """refusal_kind of a requests response; None when it cannot be told: a streamed
    body (an image) must not be read here, and a 403 without its page says nothing."""
    known = getattr(response, "_aio_refusal", None)
    if known is not None:
        return known
    status = getattr(response, "status_code", 0)
    headers = getattr(response, "headers", None) or {}
    body = None
    if stream:
        if status in (401, 403, 503) and str(headers.get("cf-mitigated") or "").lower() != "challenge":
            return None
    elif status in (200, 401, 403, 429, 503):
        body = getattr(response, "content", None)
        # A check page is a few KB; a 200 that big is a real page, not worth
        # scanning on every request.
        if status == 200 and len(body or b"") > 60_000:
            body = None
    kind = refusal_kind(status, headers, body)
    try:
        response._aio_refusal = kind  # both session hooks ask (this file's and cf_pass's)
    except Exception:
        pass
    return kind


def watch_response(response: Any, *_args: Any, **kwargs: Any) -> None:
    """A requests response hook: keeps the record by this session's answers."""
    url = getattr(response, "url", "") or ""
    try:
        kind = response_kind(response, bool(kwargs.get("stream")))
    except Exception:
        return  # a body that broke off: the request itself will say so
    if kind:
        note_refusal(url, kind, bool(page_kind(None if kwargs.get("stream") else response.content)))
    elif kind == "" and response.status_code < 500 and not 300 <= response.status_code < 400:
        note_passed(url)  # not for a redirect: this hook sees each hop, and a check may stand behind it


def watch_session(session: Any) -> None:
    session.hooks.setdefault("response", []).append(watch_response)
