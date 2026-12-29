"""A pasted link before anything is searched (sites/series_link.py): what counts as one, which site it is
on, whether what came back is a series, and a chapter's link."""

import socket
import types

import pytest
import requests

import sites
from novels.search import Hit
from novels.sources import Check, Edition, Series, Source
from sites import cf_state, crawlee_utils, series_link
from sites.base import NovelNotSupportedError, SiteBusyError, SiteComicContext
from sites.fetch_memo import FetchMemo

CHECK = "<html><head><title>Just a moment...</title></head>checking your browser challenge-platform cf-browser-verification</html>"
READERS = list({type(h).fetch_comic_context: h for h in reversed(sites._REGISTERED_HANDLERS)}.values())


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no(*a, **k):
        raise requests.ConnectionError("a test went to the network")
    monkeypatch.setattr(socket.socket, "connect", no)
    monkeypatch.setattr(socket, "getaddrinfo", no)
    for name in ("rescue_cf_html", "fetch_html_impit"):
        monkeypatch.setattr(crawlee_utils, name, no)
    monkeypatch.setattr("time.sleep", lambda s: None)


class Answer(requests.Response):
    def __init__(self, text="", status=200, url="", headers=None):
        super().__init__()
        self.status_code, self._content, self.url, self.encoding = status, text.encode(), url, "utf-8"
        self.headers.update(headers or {"Content-Type": "text/html"})


class Web(requests.Session):
    """A session whose every request, also a handler's own, is answered by reply(url)."""

    def __init__(self, reply):
        super().__init__()
        self.reply, self.asked = reply, []
        cf_state.watch_session(self)  # as sites/http_session.py does

    def request(self, method, url, **kw):
        self.asked.append(url)
        got = self.reply(url)
        got.url = got.url or url
        got.request = requests.Request("GET", url).prepare()
        for hook in self.hooks["response"]:
            hook(got)
        return got


def request(url, scraper, headers=None, left=None):
    r = scraper.get(url)
    if r.status_code >= 500:
        raise requests.HTTPError(f"server error {r.status_code}", response=r)
    return r


def read(link, reply, memo=None):
    web = Web(reply)
    link = series_link.read(link, lambda h: web, request, memo)
    link.asked = web.asked
    return link


# -- what is a link ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, want", [
    ("https://mangadex.org/title/x", True), ("  http://nowhere.example/x ", True), ("mangadex.org/title/x", True),
    ("www.lnori.com/series/1/x", True), ("some-blog.blogspot.com/2020/01/a.html", True), ("mangadex.org", True),
    ("Dr.Stone", False), ("One.Piece/x", False), ("nowhere.example/x", False), ("Re:Zero", False), ("", False),
    ("see https://mangadex.org/title/x", False), ("https://", False), ("x mangadex.org", False)])
def test_what_counts_as_a_link(text, want):
    assert series_link.is_link(text) is want


def test_a_site_is_known_by_its_whole_host():
    of = lambda u: (h := series_link.handler_of(u)) and h.name  # noqa: E731
    assert of("https://mangadex.org/title/x") == of("https://www.mangadex.org/title/x") == of("https://api.mangadex.org/x") == "mangadex"
    assert of("https://notmangadex.org/title/x") is None and of("https://mangadex.org.evil.example/x") is None
    assert of("https://asurascans.com/novels/x") == "asura"


def test_every_site_accepts_a_link_to_itself_and_downloads_it_with_the_same_handler():
    for h in sites._REGISTERED_HANDLERS:
        for d in h.domains:
            url = f"https://{d}/series/x"
            mine = series_link.handler_of(url)
            assert mine is not None and mine is sites.get_handler_for_url(url), url


# -- was it a series ----------------------------------------------------------------------------

def _link(h):
    return {"mangadex": "https://mangadex.org/title/0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d/x", "mangafire": "https://mangafire.to/title/abc-some-series",
            "blogspot": "https://a.blogspot.com/2020/01/x.html"}.get(h.name, f"https://{h.domains[0]}/series/some-series/")


@pytest.mark.parametrize("handler", READERS, ids=lambda h: h.name)
@pytest.mark.parametrize("answer, kinds", [
    (("<html><title>Page not found</title><h1>404</h1></html>", 404), {"no_series"}),
    ((CHECK, 403), {"check"}),
    (("<html><title>Forbidden</title></html>", 403), {"blocked"}),
    (("slow down", 429), {"rate_limited"}),
    (("<html><title>502</title></html>", 502), {"slow"}),
], ids=("gone", "check", "refused", "limited", "down"))
def test_a_page_that_is_none_is_no_series(handler, answer, kinds, monkeypatch):
    """One of each way of reading a page. Most of them name a series by its link when they find no title."""
    if handler.name in ("mangafire", "likemanga"):
        pytest.skip("reads with its own browser")
    link = read(_link(handler), lambda url: Answer(*answer))
    assert link.error, (link.title, link.asked)
    assert link.site == handler.name and link.comic is None and link.novel is None
    # One that asks nothing has refused the made-up link itself.
    assert link.error["kind"] in kinds | (set() if link.asked else {"changed"}), link.error


class Page:
    """A handler with one made-up page."""
    OWN_BROWSER = False
    domains = ("one.test",)
    name, display_name = "one", "One"

    def __init__(self, context=None, raises=None, ask=True, then=None):
        self.context, self.raises, self.ask, self.then = context, raises, ask, then

    def fetch_comic_context(self, url, scraper, make_request):
        if self.ask:
            make_request(url, scraper)
        if self.then:
            self.then(url)
        if self.raises:
            raise self.raises
        return self.context

    def novel_source(self):
        return self.source


@pytest.fixture
def one(monkeypatch):
    def go(link="https://one.test/series/some-series", reply=None, memo=None, source=None, **kw):
        h = Page(**kw)
        h.source = source
        monkeypatch.setattr(series_link, "handler_of", lambda url: h)
        return read(link, reply or (lambda url: Answer("<html></html>")), memo)
    return go


def ctx(title="Some Series", **comic):
    return SiteComicContext(comic={"title": title, **comic}, title=title, identifier="x", soup=None)


def test_a_series_page_becomes_a_hit(one):
    memo = FetchMemo(persist=False)
    c = ctx(alt_names=["Other"], authors="Bo", year=2020, cover="https://c", latestChapter="12.5")
    link = one(context=c, memo=memo, link="https://one.test/series/some-series?ref=1#top")
    h = link.comic
    assert h.pasted is True and (link.error, link.kind, link.title, link.names) == (None, "comic", "Some Series", ["Other"])
    assert (h.site, h.url, h.title, h.alt_titles, h.authors, h.year, h.cover, h.chapter_count_hint, h.actual_chapter_count) == (
        "one", "https://one.test/series/some-series?ref=1", "Some Series", ["Other"], ["Bo"], 2020, "https://c", 12, None)
    assert memo.get_context(link.handler, h.url, None, None) is c
    assert link.to_json() == {"url": h.url, "site": "one", "label": "One", "kind": "comic", "title": "Some Series"}


def test_a_link_without_its_scheme_is_read(one):
    assert one(link="one.test/series/some-series", context=ctx()).url == "https://one.test/series/some-series"


def test_a_canvas_series_is_not_its_publishers(one):
    assert one(context=ctx(_is_canvas=True)).comic.is_official is False and one(context=ctx()).comic.is_official is None


@pytest.mark.parametrize("title", ["", "Unknown Title", "Loading...", "Just a moment...", "some-series", "one.test", "404 - Not Found"])
def test_a_title_that_is_none(one, title):
    assert one(context=ctx(title)).error["kind"] == "no_series"


def test_a_title_like_the_link_is_one_when_the_page_has_more_to_say(one):
    assert one(link="https://one.test/series/berserk", context=ctx("berserk", desc="A swordsman.")).title == "berserk"
    assert one(link="https://one.test/series/berserk", context=ctx("Berserk")).title == "Berserk"


def test_a_front_page_is_no_series(one):
    assert one(link="https://one.test/", context=ctx()).error["kind"] == "no_series"
    gone = one(context=ctx(), reply=lambda url: Answer("<html></html>", url="https://one.test/"))
    assert gone.error["kind"] == "no_series" and "front page" in gone.error["message"]


def test_a_page_that_another_client_got_past_its_check_is_good(one):
    """sites/crawlee_utils.py rescue_cf_html, which the request function does not see."""
    walled = lambda url: Answer(CHECK, 403)  # noqa: E731
    assert one(context=ctx(desc="x"), reply=walled, then=cf_state.note_passed).title == "Some Series"
    assert one(context=ctx(desc="x"), reply=walled).error["kind"] == "check"


@pytest.mark.parametrize("raised, kind", [
    (SiteBusyError("in use"), "busy"), (requests.Timeout("t"), "slow"), (requests.ConnectionError("c"), "slow"), (KeyError("data"), "changed"),
    (requests.HTTPError("gone", response=Answer(status=404)), "no_series"), (requests.HTTPError("no", response=Answer(status=451)), "blocked")])
def test_why_it_could_not_be_read(one, raised, kind):
    error = one(raises=raised, ask=False).error
    assert error["kind"] == kind and error["site"] == "one" and error["label"] == "One" and error["message"]


def test_no_answer_is_no_answer_whatever_the_handler_made_of_it(one):
    try:
        raise RuntimeError("context fetch failed") from requests.ConnectionError("c")
    except RuntimeError as e:
        assert one(raises=e, ask=False).error["kind"] == "slow"


def test_a_site_nobody_knows():
    link = read("https://nowhere.example/series/x", None)
    assert (link.error["kind"], link.label, link.asked) == ("unknown_site", "nowhere.example", [])


# -- a novel -------------------------------------------------------------------------------------

def novel(title, **kw):
    class One(Source):
        site = "lnori"

        def series(self, url, net):
            if isinstance(title, Exception):
                raise title
            return Series("i", title, "https://lnori.com/series/1/x", editions=[Edition("a", "A", 9)], **kw)
    return One()


def test_a_novels_link_is_searched_without_its_version(one):
    link = one(raises=NovelNotSupportedError("x"), source=novel("The Moth King (LN)"))
    assert (link.kind, link.title, link.mark, link.url, link.comic) == ("novel", "The Moth King", "ln", "https://lnori.com/series/1/x", None)
    assert isinstance(link.novel, Hit) and link.novel.title == "The Moth King (LN)" and link.novel.count == 9


def test_a_single_volume_is_searched_as_its_series(one):
    assert one(raises=NovelNotSupportedError("x"), source=novel("Overlord, Vol. 4: The Lizardman Heroes")).title == "Overlord"


def test_a_novel_that_cannot_be_read(one):
    of = lambda source: one(raises=NovelNotSupportedError("x"), source=source).error["kind"]  # noqa: E731
    unbuilt = types.SimpleNamespace(built=False, site="lnori")
    assert [of(None), of(unbuilt), of(novel(Check("behind a check")))] == ["unsupported", "unsupported", "check"]


# -- a chapter's link -------------------------------------------------------------------------------

@pytest.mark.parametrize("path, want", [
    ("/manga/solo/chapter-12/", "/manga/solo/"), ("/manga/solo/chapter-12-5/", "/manga/solo/"), ("/manga/solo/volume-1/chapter-3/", "/manga/solo/"),
    ("/manga/solo/ch-001/?style=list", "/manga/solo/"), ("/manga/solo/12/", "/manga/solo/"), ("/webtoon/solo/capitulo-7/", "/webtoon/solo/"),
    ("/manga/solo/season-2-chapter-4/", "/manga/solo/"), ("/manga/solo/", "/manga/solo/"), ("/manga/7-seeds/", "/manga/7-seeds/"),
    ("/manga/chapter-of-love/", "/manga/chapter-of-love/"), ("/manga/solo/side-story/", "/manga/solo/side-story/"),
    ("/en/manga/100-girls/", "/en/manga/100-girls/")])
def test_the_series_of_a_madara_chapter(path, want):
    from sites.madara import MadaraSiteHandler

    h = next(h for h in sites._REGISTERED_HANDLERS if isinstance(h, MadaraSiteHandler))
    assert series_link._series_of(f"https://{h.domains[0]}{path}", h, None, None) == f"https://{h.domains[0]}{want}"


CHAPTER = '<div class="ts-breadcrumb bixbox"><ol><li><a href="/">Home</a></li><li><a href="/manga/solo/">Solo</a></li><li><a href="/solo-chapter-12/">12</a></li></ol></div>'
ALL = '<div class="headpost"><div class="allc">All chapters are in <a href="https://{0}/manga/solo/">Solo</a></div></div>'


@pytest.mark.parametrize("page", [CHAPTER, ALL])
def test_the_series_of_a_mangathemesia_chapter(page):
    from sites.mangathemesia import MangaThemesiaSiteHandler

    h = next(h for h in sites._REGISTERED_HANDLERS if type(h) is MangaThemesiaSiteHandler)
    host = h.domains[0]
    web = Web(lambda url: Answer(page.replace("{0}", host)))
    assert series_link._series_of(f"https://{host}/solo-chapter-12/", h, web, request) == f"https://{host}/manga/solo/"
    web.asked.clear()
    assert series_link._series_of(f"https://{host}/manga/solo/", h, web, request) == f"https://{host}/manga/solo/" and not web.asked


def test_the_series_of_a_mangadex_chapter():
    h = sites.get_handler_by_name("mangadex")
    chapter, series = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d", "11111111-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    web = Web(lambda url: Answer('{"data": {"relationships": [{"type": "scanlation_group", "id": "g"}, {"type": "manga", "id": "%s"}]}}' % series))
    assert series_link._series_of(f"https://mangadex.org/chapter/{chapter}/3", h, web, request) == f"https://mangadex.org/title/{series}"
    assert web.asked == [f"{h._API_BASE}/chapter/{chapter}"]
