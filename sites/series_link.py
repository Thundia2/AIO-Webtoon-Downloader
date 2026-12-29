"""What a link pasted into the search leads to: the series it names, as an entry the search can use.

    if is_link(text): link = read(text, session_for, request, memo)

A link is resolved once, before anything is searched, and its entry is then an INPUT of the search
(aio_search_cli.py run_search_mode): search_all(seed_hits=) for comics, novels/search.py
Search(pasted=) for novels. It is not one more site's answer: a site may have no search of its own, be
switched off, or fail to answer, and what the user pasted has to be there all the same (user decisions
2026-12-28, plan search-links-parity.md D1-D13).

Any registered site is accepted, by its whole host: BaseSiteHandler.matches looks for a domain anywhere
in the host, which is enough for a download that the user started, but "notmangadex.org" is not MangaDex.

"The page was read" is no evidence of a series. The search's request function hands a 4xx back as an
answer, and most handlers then name the series by the link's last word. So read() keeps the status of
every answer and asks cf_state before it believes a title (_page_problem).

A chapter's link is taken for its series where a rule is known (_series_of): the families that most sites
belong to. Elsewhere the site's reader gives what it gives.

Read by aio_search_cli.py. Depends on cf_state (why a page could not be read), novels/ (a link to a novel).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import requests

from novels.sources.registry import canonical, site_of

from . import cf_state
from .base import BaseSiteHandler, NovelNotSupportedError, SearchHit, SiteBusyError

_SCHEME = re.compile(r"^https?://", re.I)
_BARE = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}(?=[/?#:]|$)", re.I)
_PLACEHOLDERS = {"", "unknown", "unknown title", "loading", "just a moment", "not found", "page not found", "404 not found", "404",
                 "error", "access denied", "attention required"}
# Kinds of `error` that only a link has, besides those of novels/search.py error():
# "unknown_site", "no_series" (a front page, a dead link) and "busy" (SiteBusyError).


@dataclass
class Link:
    url: str                             # with its scheme, on the site's present host
    site: str = ""                       # the handler's name
    label: str = ""
    kind: str = ""                       # "comic" | "novel" | "" while unread
    title: str = ""                      # what the other sites are asked for
    mark: str = ""                       # the version a novel's title names: "ln" | "wn" | "fan" | ""
    names: List[str] = field(default_factory=list)  # the page's other names
    comic: Optional[SearchHit] = None    # one of the two is there when it was read
    novel: Any = None                    # novels/search.py Hit
    error: Optional[dict] = None         # {site, label, kind, message}
    handler: Any = None

    def to_json(self) -> dict:
        out = {k: getattr(self, k) for k in ("url", "site", "label", "kind", "title")}
        return {**out, "error": self.error} if self.error else out


def _with_scheme(text: str) -> str:
    text = text.strip()
    return text if _SCHEME.match(text) else f"https://{text}"


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def handler_of(url: str) -> Optional[BaseSiteHandler]:
    """The site whose own host the link is on, or None. The first that also takes it for a download, so
    that a result of this link is downloaded by the handler that was searched."""
    from . import _REGISTERED_HANDLERS

    host = _host(url)
    if not host:
        return None

    def its_own(h: Any) -> bool:
        if type(h).matches is not BaseSiteHandler.matches:
            return True  # it compares whole hosts itself (sites/novel_only.py)
        return any(host == d or host.endswith(f".{d}") for d in (x.lower().removeprefix("www.") for x in h.domains))
    return next((h for h in _REGISTERED_HANDLERS if h.matches(url) and its_own(h)), None)


def is_link(text: str) -> bool:
    """Whether the typed text is an address and no title. Without its scheme only when a site is known by
    that host: "Dr.Stone" is a title. Twin for the app's screens: UI-source/src/lib/links.js."""
    text = (text or "").strip()
    if not text or re.search(r"\s", text):
        return False
    return bool(_host(text)) if _SCHEME.match(text) else bool(_BARE.match(text)) and handler_of(_with_scheme(text)) is not None


# -- a chapter's link -----------------------------------------------------------------------

_CHAPTER = re.compile(r"^(?:(?:chapter|chapitre|chap|ch|episode|ep|cap[ií]tulo|cap|kapitel|bolum|bölüm|bab|chuong|volume|vol|season|s|c)"
                      r"[-_. ]?\d.*|\d+(?:[-_.]\d+)*)$", re.I)
_ROOT_CHAPTER = re.compile(r"(?:^|-)(?:chapter|chapitre|chap|ch|episode|ep|capitulo|cap|bolum|bab)-?\d", re.I)
_MANGADEX_CHAPTER = re.compile(r"^/chapter/([0-9a-f-]{36})(?:/|$)", re.I)


def _by_path(url: str) -> str:
    """/manga/<series>/chapter-12/ -> /manga/<series>/. Never cuts into the first two parts: a series may
    be called "7 Seeds"."""
    u = urlsplit(url)
    parts = [p for p in u.path.split("/") if p]
    at = next((n for n, p in enumerate(parts) if n >= 2 and _CHAPTER.match(unquote(p))), None)
    return url if at is None else urlunsplit((u.scheme, u.netloc, "/" + "/".join(parts[:at]) + "/", "", ""))


def _by_page(url: str, handler: Any, scraper: Any, request: Callable) -> str:
    """MangaThemesia keeps its chapters at the top of the site, and only the page says of which series."""
    parts = [p for p in urlsplit(url).path.split("/") if p]
    if len(parts) != 1 or not _ROOT_CHAPTER.search(unquote(parts[0])):
        return _by_path(url)
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(getattr(request(url, scraper), "text", "") or "", "html.parser")
    for a in soup.select(".allc a[href], .ts-breadcrumb a[href], .bixbox ol a[href]"):
        found = urljoin(url, a["href"])
        if _host(found) == _host(url) and len([p for p in urlsplit(found).path.split("/") if p]) == 2:
            return found
    return url


def _series_of(url: str, handler: Any, scraper: Any, request: Callable) -> str:
    """The link of the series when `url` is one of its chapters on a site with a known rule, else `url`."""
    from .madara import MadaraSiteHandler
    from .mangathemesia import MangaThemesiaSiteHandler

    if isinstance(handler, MadaraSiteHandler):
        return _by_path(url)
    if isinstance(handler, MangaThemesiaSiteHandler):
        return _by_page(url, handler, scraper, request)
    m = _MANGADEX_CHAPTER.match(urlsplit(url).path) if handler.name == "mangadex" else None
    if m:
        data = request(f"{handler._API_BASE}/chapter/{m[1]}", scraper).json().get("data") or {}
        series = next((r.get("id") for r in data.get("relationships") or [] if r.get("type") == "manga"), None)
        return f"https://mangadex.org/title/{series}" if series else url
    return url


# -- was it the page ------------------------------------------------------------------------

def _words(text: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", unquote(text or "").casefold()).split())


def _status(e: Exception) -> Optional[int]:
    status = getattr(e, "status", None)
    return getattr(getattr(e, "response", None), "status_code", None) if status is None else status


class _Seen:
    """The answers behind one read: (address asked, status, where it ended, cf_state kind). `ask` is the
    request function for the handler. A handler that uses the session directly is seen by its hook."""

    def __init__(self, request: Callable, session: Any) -> None:
        self.answers: List[Tuple[str, int, str, str]] = []
        self._request = request
        hooks = getattr(session, "hooks", None)
        if isinstance(hooks, dict):
            hooks.setdefault("response", []).append(self._hook)

    def _hook(self, r: Any, *_a: Any, **_k: Any) -> None:
        if not 300 <= getattr(r, "status_code", 0) < 400:
            self._note(getattr(getattr(r, "request", None), "url", "") or getattr(r, "url", ""), r)

    def _note(self, url: str, r: Any) -> None:
        status = getattr(r, "status_code", None)
        if not isinstance(status, int):
            return
        try:
            kind = cf_state.response_kind(r) or ""
        except Exception:  # noqa: BLE001 - a body that broke off
            kind = ""
        self.answers.append((url, status, str(getattr(r, "url", "") or url), kind))

    def ask(self, url: str, scraper: Any, *args: Any, **kw: Any) -> Any:
        try:
            r = self._request(url, scraper, *args, **kw)
        except Exception as e:
            if getattr(e, "response", None) is not None:
                self._note(url, e.response)
            raise
        self._note(url, r)
        return r

    def of(self, url: str) -> List[Tuple[str, int, str, str]]:
        """Those for the page itself; a site read through its API has none, then all."""
        def key(u: str) -> tuple:
            return _host(u), urlsplit(u).path.rstrip("/").lower()
        return [a for a in self.answers if key(a[0]) == key(url)] or self.answers


def _problem(kind: str, message: str) -> dict:
    return {"kind": kind, "message": message}


def recorded(handler: Any, url: str) -> Optional[dict]:
    """What cf_state has on record against the site: more certain than what a handler made of it."""
    unread = cf_state.unread(handler, url)
    kind = {cf_state.NEEDS_CHECK: "check", cf_state.RATE_LIMITED: "rate_limited", cf_state.REFUSED: "blocked"}.get(unread.kind if unread else "")
    return _problem(kind, {"check": f"{unread.host} shows a browser check", "rate_limited": f"{unread.host} is rate limiting this connection",
                           "blocked": f"{unread.host} refuses this connection"}[kind]) if kind else None


def _page_problem(title: str, url: str, handler: Any, seen: _Seen, comic: dict) -> Optional[dict]:
    """Why what was read is not the series page, or None when it is."""
    # A handler that finds no title takes the link's own words. A real page has more to say.
    bare = not any(comic.get(k) for k in ("cover", "desc", "alt_names", "authors", "genres"))
    pages = seen.of(url)
    good = [a for a in pages if 200 <= a[1] < 300 and a[3] != cf_state.NEEDS_CHECK]
    if pages and not good:
        if pages[-1][1] in (404, 410):
            return _problem("no_series", f"the site has no such page (HTTP {pages[-1][1]})")
        problem = recorded(handler, url)
        if problem:
            return problem
        # Off the record: another client got the page, which has to show.
        if bare and _words(title) in _words(urlsplit(url).path):
            status = pages[-1][1]
            return _problem("slow" if status >= 500 else "blocked" if status in (401, 403) else "changed", f"HTTP {status}")
    said = _words(title)
    if said in _PLACEHOLDERS or said in (_words(_host(url)), _words(f"www.{_host(url)}")):
        return recorded(handler, url) or _problem("no_series", "the page names no series")
    if bare and title == title.lower() and title in [unquote(p) for p in urlsplit(url).path.split("/")]:
        return recorded(handler, url) or _problem("no_series", "the page names no series")
    # A series that is gone often leads to the site's front page.
    if good and not good[-1][2].split("?")[0].split("//")[-1].partition("/")[2] and urlsplit(url).path.strip("/"):
        return _problem("no_series", "the link leads to the site's front page")
    return None


def _why(e: Exception, handler: Any, url: str, seen: _Seen) -> dict:
    """The exception of a read as `error`'s kind and message."""
    from novels.search import error

    if isinstance(e, SiteBusyError):
        return _problem("busy", str(e))
    last = seen.of(url)[-1:]
    if _status(e) in (404, 410) or (last and last[0][1] in (404, 410)):
        return _problem("no_series", f"the site has no such page ({e})")
    problem = recorded(handler, url)
    if problem:
        return problem
    if last and last[0][1] >= 500:
        return _problem("slow", str(e))  # whatever the handler made of it
    got = error(handler.name, e)
    chain: List[BaseException] = [e]
    while (inner := chain[-1].__cause__ or chain[-1].__context__) and inner not in chain:
        chain.append(inner)
    late = any(isinstance(x, (requests.Timeout, requests.ConnectionError, TimeoutError, ConnectionError)) or "Timeout" in type(x).__name__ for x in chain)
    return _problem("slow" if late and _status(e) is None else got["kind"], got["message"])


# -- the entry ------------------------------------------------------------------------------

def alt_names(context: Any) -> List[str]:
    """The handler-scraped alt_names of a series, as strings.

    Handlers store them on ``context.comic["alt_names"]`` (grep
    `comic["alt_names"]` under sites/) — usually a list, occasionally a single
    string. Anything else, or a context with no comic dict, gives [].
    """
    comic = getattr(context, "comic", None)
    raw = comic.get("alt_names") if isinstance(comic, dict) else None
    raw = [raw] if isinstance(raw, str) else raw
    return [a for a in raw if isinstance(a, str) and a.strip()] if isinstance(raw, (list, tuple)) else []


def comic_hit(url: str, handler: Any, title: str, context: Any) -> SearchHit:
    """A series page as a search hit, with what tells two series of one name apart. For a pasted link,
    and for the series being downloaded (aio_search_cli.py find_alternatives_for_direct_url)."""
    comic = getattr(context, "comic", None)
    comic = comic if isinstance(comic, dict) else {}
    people = comic.get("authors") or []
    people = [people] if isinstance(people, str) else people if isinstance(people, (list, tuple)) else []
    year, cover = comic.get("year"), comic.get("cover")
    return SearchHit(site=getattr(handler, "name", ""), title=title, url=url, alt_titles=alt_names(context),
                     cover=cover if isinstance(cover, str) and cover else None,
                     authors=[p for p in people if isinstance(p, str)], year=year if type(year) is int else None)


def _pasted_comic(link: Link, url: str, context: Any) -> SearchHit:
    comic = context.comic if isinstance(getattr(context, "comic", None), dict) else {}
    own = comic.get("url")
    if not (isinstance(own, str) and _SCHEME.match(own) and handler_of(own) is link.handler):
        own = urlunsplit((*urlsplit(url)[:4], ""))
    hit = comic_hit(own, link.handler, link.title, context)
    hit.raw_score, hit.pasted = 1.0, True
    for key in ("latestChapter", "finalChapter"):  # what the page says; the list is read with the pages (search_all)
        try:
            hit.chapter_count_hint = int(float(comic[key]))
            break
        except (KeyError, TypeError, ValueError):
            continue
    if comic.get("_is_canvas"):  # LINE Webtoon hosts it and does not publish it (SearchHit.is_official)
        hit.is_official = False
    return hit


def read(text: str, session_for: Callable[[Any], Any], request: Callable, memo: Any = None) -> Link:
    """The series behind a link. Never raises: what kept it from being read is `error`.
    session_for(handler): a configured session. request: the search's quick one. memo: the run's
    FetchMemo, which keeps the page and the session for the steps that need them again."""
    from novels.sources import Net
    from novels.sources.registry import label as novel_label

    url = canonical(_with_scheme(text))
    handler = handler_of(url)
    link = Link(url, label=_host(url), handler=handler)

    def failed(problem: dict) -> Link:
        link.error = {"site": link.site, "label": link.label, **problem}
        return link
    if handler is None:
        return failed(_problem("unknown_site", f"{_host(url)} is not a supported site"))
    named = novel_label(handler.name)
    link.site, link.label = handler.name, named if named != handler.name else getattr(handler, "display_name", None) or handler.name
    u = urlsplit(url)
    if not u.path.strip("/") and not u.query and not u.fragment and not getattr(site_of(url), "blogs", ""):
        return failed(_problem("no_series", "this is the site's front page"))
    seen = _Seen(request, None)
    try:
        session = session_for(handler)
        seen = _Seen(request, session)
        url = _series_of(url, handler, session, seen.ask)
        try:
            context = handler.fetch_comic_context(url, session, seen.ask)
        except NovelNotSupportedError as e:  # only the handler can tell, as in aio-dl.py main()
            link.kind = "novel"
            source = handler.novel_source()
            if source is None or not source.built:
                return failed(_problem("unsupported", str(e)))
            from novels.search import link_hit
            from novels.titles import bare_title, volume_of

            hit = link_hit(url, source, Net(lambda a, **kw: seen.ask(a, session, **kw), session))
            volume = volume_of(hit.title)
            link.title, link.mark = bare_title(volume.story if volume else hit.title)
            link.novel, link.url, link.names = hit, hit.url, list(hit.alt_titles)
            return link
        comic = context.comic if isinstance(getattr(context, "comic", None), dict) else {}
        title = " ".join(str(getattr(context, "title", None) or comic.get("title") or "").split())
        problem = _page_problem(title, url, handler, seen, comic)
        if problem:
            return failed(problem)
        link.kind, link.title = "comic", title
        link.comic = _pasted_comic(link, url, context)
        link.url, link.names = link.comic.url, link.comic.alt_titles
        if memo is not None:
            memo.put_context(link.site, link.url, context)
            memo.get_scraper(link.site, link.url, lambda: session)
        return link
    except Exception as e:  # noqa: BLE001 - a changed page raises whatever it likes
        return failed(_why(e, handler, url, seen))
