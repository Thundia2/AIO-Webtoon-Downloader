"""Chapter-number references (sites/chapter_reference.py) and their clients
(works/sources/mangaupdates.py, mangadex_numbers.py, mangabaka.py by_anilist).

No request leaves: `works.http.ask` is replaced by a table of answers in the databases' own
shapes (written from what was measured 2026-12; every series here is made up). How the numbers
are used once they are there: tests/test_chapter_merger.py (PeerEvidence `reference`) and
tests/test_collapse_peer_skips.py (the download and the listing).
"""
from __future__ import annotations

import pytest

from sites import chapter_reference as cr
from works import http
from works.rate import Rate
from works.sources import mangadex_numbers as md
from works.sources import mangaupdates as mu
from works.sources.mangabaka import MangaBaka
from works.store import Store

AL = 4242                      # the series folder's AniList id
SLUG = "abc12"                 # its MangaUpdates id as MangaBaka stores it
SERIES = int(SLUG, 36)
MB_BY_ID = f"https://api.mangabaka.org/v1/source/anilist/{AL}"
MU_URL = "https://api.mangaupdates.com/v1/releases/search"
MD_SEARCH = "https://api.mangadex.org/manga"


def _mb_entry(id=77, anilist=AL, slug=SLUG, state="active", **kw):
    return {"id": id, "state": state, "type": "manga", "title": "Made Up", "native_title": None,
            "romanized_title": None, "source": {"anilist": {"id": anilist}, "manga_updates": {"id": slug}}, **kw}


def _mu_page(chapters, total=None, titles=("Made Up",)):
    """A series' rows all carry its title; the site-wide feed has a title a row."""
    return {"total_hits": len(chapters) if total is None else total, "page": 1, "per_page": 100, "results": [
        {"record": {"id": i, "title": titles[i % len(titles)], "volume": None, "chapter": c, "groups": [{"name": "g"}],
                    "release_date": "2026-01-01"}} for i, c in enumerate(chapters)]}


def _md_entry(id, al=None, mu_id=None):
    return {"id": id, "type": "manga", "attributes": {"links": {k: v for k, v in (("al", al), ("mu", mu_id)) if v}}}


def _md_aggregate(*numbers):
    return {"result": "ok", "volumes": {"1": {"volume": "1", "chapters": {n: {"chapter": n, "count": 1} for n in numbers}}}}


class Web:
    """works.http.ask as a table: {url or (url, page): answer | Exception}. Records the calls."""

    def __init__(self, table):
        self.table, self.calls = dict(table), []

    def __call__(self, method, url, **kw):
        page = (kw.get("json") or {}).get("page")
        self.calls.append(url if page is None else (url, page))
        answer = self.table.get((url, page), self.table.get(url))
        if answer is None:
            raise AssertionError(f"a test asked {url} {kw}")
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def ask(monkeypatch, tmp_path):
    """ask(table, sources, **load kwargs) -> (Reference, Web). The store and the request
    limits live in this test's folder and on this test's clock (ask.clock); no turn is waited for."""
    clock = {"now": 1_000_000.0}

    def go(table, sources=("mangaupdates",), **kw):
        web = Web(table)
        monkeypatch.setattr(http, "ask", web)
        kw.setdefault("title", "Made Up")
        kw.setdefault("anilist_id", AL)
        ref = cr.load(sources, store=Store("chapter_reference", str(tmp_path), now=lambda: clock["now"]),
                      rate=Rate(str(tmp_path / "rate.json"), now=lambda: clock["now"], sleep=lambda s: None),
                      on_status=lambda m: None, **kw)
        return ref, web
    go.clock = clock
    return go


def _status(ref):
    return {n["source"]: n["status"] for n in ref.notes}


# ── MangaUpdates' texts ──

@pytest.mark.parametrize("text, want", [
    ("143", [143.0]), ("58.5", [58.5]), (" 7 ", [7.0]),
    ("20-22", [20.0, 21.0, 22.0]),
    ("34-40.5", [34.0, 35.0, 36.0, 37.0, 38.0, 39.0, 40.0, 40.5]),
    ("10.5-12", [10.5, 11.0, 12.0]),
    # inside one chapter: a chapter and its extra, or every piece between (a run to the reader)
    ("7-7.5", [7.0, 7.5]), ("93.1-93.5", [93.1, 93.2, 93.3, 93.4, 93.5]), ("7.1-7.3", [7.1, 7.2, 7.3]), ("7.01-7.05", []),
    ("143 (end)", [143.0]), ("12 + Extra", [12.0]), ("35v2", [35.0]),
    ("1, 2 & 3", [1.0, 2.0, 3.0]),
    # a letter part is the same cut as a site's 7.1 / 7.2: no second opinion (user decision)
    ("7a", []), ("7.5a", []),
    ("Omake", []), ("-101 (Gaiden)", []), ("", []), ("5-3", []), ("1-99999", []),
])
def test_mangaupdates_numbers(text, want):
    assert sorted(mu.numbers(text)) == want


@pytest.mark.parametrize("slug, want", [("hmgyqvf", 38364050571), (SLUG, SERIES), ("", None), (None, None), ("a-b", None)])
def test_mangaupdates_series_id(slug, want):
    assert mu.series_id(slug) == want


def test_mangaupdates_page(monkeypatch):
    web = Web({MU_URL: _mu_page(["1", None, "2.5"], total=250)})
    monkeypatch.setattr(http, "ask", web)
    rows, total = mu.page(SERIES, 3)
    assert [(r.chapter, r.volume) for r in rows] == [("1", ""), ("", ""), ("2.5", "")]
    assert total == 250 and web.calls == [(MU_URL, 3)]


def test_mangaupdates_refuses_the_site_wide_feed(monkeypatch):
    """What an id the site does not know answers (measured: 10,000 hits, a title a row)."""
    monkeypatch.setattr(http, "ask", Web({MU_URL: _mu_page(["1", "2"], total=10000, titles=("One", "Another"))}))
    with pytest.raises(http.Failed):
        mu.page(SERIES, 1)


# ── MangaDex's shapes ──

def test_mangadex_entries_and_numbers(monkeypatch):
    monkeypatch.setattr(http, "ask", Web({
        MD_SEARCH: {"data": [_md_entry("e1", al="4242", mu_id="abc12"), _md_entry("e2")]},
        f"{MD_SEARCH}/e1/aggregate": {"result": "ok", "volumes": {
            "none": {"chapters": {"12": {"chapter": "12"}, "none": {"chapter": "none"}}},
            "2": {"chapters": [{"chapter": "12.10"}]}}},
        f"{MD_SEARCH}/e2/aggregate": {"result": "ok", "volumes": []},
    }))
    assert md.entries("Made Up") == [md.Entry("e1", "4242", "abc12"), md.Entry("e2", "", "")]
    assert sorted(md.numbers("e1")) == ["12", "12.10"]
    assert md.numbers("e2") == []


def test_mangabaka_by_anilist_leaves_out_merged_entries(monkeypatch):
    monkeypatch.setattr(http, "ask", Web({MB_BY_ID: {"data": {"series": [
        _mb_entry(), _mb_entry(id=78, state="merged"), _mb_entry(id=79, merged_with=77)]}}}))
    works = MangaBaka().by_anilist(AL)
    assert [(w.id, w.ext["manga_updates"], w.ext["anilist"]) for w in works] == [("77", SLUG, str(AL))]


# ── load(): by the folder's AniList id ──

_BY_ID = {MB_BY_ID: {"data": {"series": [_mb_entry()]}}}


def test_mangaupdates_is_reached_through_the_anilist_id_and_read_to_the_last_page(ask):
    ref, web = ask({**_BY_ID, (MU_URL, 1): _mu_page(["3", "2.5", "1-2"], total=5), (MU_URL, 2): _mu_page(["4a", "8.1"], total=5)})
    assert ref.by_source == {"mangaupdates": [1.0, 2.0, 2.5, 3.0, 8.1]}
    assert ref.notes == [{"source": "mangaupdates", "status": "ok", "count": 5}]
    assert web.calls == [MB_BY_ID, (MU_URL, 1), (MU_URL, 2)]


def test_an_answer_is_reused_until_it_is_too_old(ask):
    table = {**_BY_ID, MU_URL: _mu_page(["1", "1.5"])}
    ask(table)
    ref, web = ask(table)
    assert _status(ref) == {"mangaupdates": "cached"} and web.calls == []
    ask.clock["now"] += 8 * 86400                      # a week is the default
    ref, web = ask({**table, MU_URL: _mu_page(["1", "1.5", "2"])})
    assert ref.by_source["mangaupdates"] == [1.0, 1.5, 2.0] and web.calls == [(MU_URL, 1)]   # the ids hold a month
    ref, web = ask(table, max_age_h=0)
    assert _status(ref) == {"mangaupdates": "ok"} and web.calls == [(MU_URL, 1)]


@pytest.mark.parametrize("error, status", [(http.Failed("status 503"), "failed"), (http.Limited(120), "limited")])
def test_a_failed_refetch_serves_the_old_answer_and_a_first_failure_says_nothing(ask, error, status):
    ref, _ = ask({**_BY_ID, MU_URL: error})
    assert ref.by_source == {} and _status(ref) == {"mangaupdates": status}
    assert ref.numbers() is None
    ask.clock["now"] += 3600                           # past the park of a refusal
    ask({**_BY_ID, MU_URL: _mu_page(["1", "1.5"])})
    ask.clock["now"] += 8 * 86400
    ref, _ = ask({**_BY_ID, MU_URL: error})
    assert ref.by_source == {"mangaupdates": [1.0, 1.5]} and _status(ref) == {"mangaupdates": "stale"}


def test_a_refusal_parks_the_host_for_everyone(ask, tmp_path):
    ask({**_BY_ID, MU_URL: http.Limited(120)})
    assert not Rate(str(tmp_path / "rate.json"), now=lambda: ask.clock["now"]).take(mu.BUCKET)
    ref, web = ask({**_BY_ID, MU_URL: _mu_page(["1"])})
    assert _status(ref) == {"mangaupdates": "limited"} and web.calls == []


def test_the_site_wide_feed_is_no_answer(ask):
    ref, _ = ask({**_BY_ID, MU_URL: _mu_page(["1", "1.5"], total=10000, titles=("One", "Another"))})
    assert ref.by_source == {} and _status(ref) == {"mangaupdates": "failed"}


def test_a_list_longer_than_is_read_is_no_answer(ask, monkeypatch):
    """Half a list would read as "no such chapter" for the half not read."""
    monkeypatch.setattr(mu, "MAX_PAGES", 2)
    ref, web = ask({**_BY_ID, MU_URL: _mu_page(["1", "2"], total=500)})
    assert ref.by_source == {} and _status(ref) == {"mangaupdates": "failed"}
    assert web.calls == [MB_BY_ID, (MU_URL, 1), (MU_URL, 2)]


def test_an_empty_page_before_the_last_is_no_answer(ask):
    ref, web = ask({**_BY_ID, (MU_URL, 1): _mu_page(["1", "2"], total=250), (MU_URL, 2): _mu_page([], total=250)})
    assert ref.by_source == {} and _status(ref) == {"mangaupdates": "failed"}


def test_a_list_short_of_its_count_by_unread_rows_is_whole(ask, monkeypatch):
    monkeypatch.setattr(mu, "PER_PAGE", 2)
    ref, web = ask({**_BY_ID, (MU_URL, 1): _mu_page(["1", "2"], total=4), (MU_URL, 2): _mu_page(["3"], total=4), (MU_URL, 3): _mu_page([], total=4)})
    assert ref.by_source == {"mangaupdates": [1.0, 2.0, 3.0]}


def test_not_there_refutes_the_answer_kept_before(ask):
    """Two MangaDex entries with the id by now: MangaDex says nothing (D9), also when a later
    request fails. The old numbers must not come back as "stale"."""
    one = {MD_SEARCH: {"data": [_md_entry("ours", mu_id=SLUG)]}, f"{MD_SEARCH}/ours/aggregate": _md_aggregate("8")}
    ref, _ = ask({**_BY_ID, **one}, sources=("mangadex",))
    assert ref.by_source == {"mangadex": [8.0]}
    ask.clock["now"] += 8 * 86400
    ref, _ = ask({**_BY_ID, MD_SEARCH: {"data": [_md_entry("ours", mu_id=SLUG), _md_entry("twin", mu_id=SLUG)]}}, sources=("mangadex",))
    assert _status(ref) == {"mangadex": "no_match"}
    ask.clock["now"] += 8 * 86400
    ref, _ = ask({**_BY_ID, MD_SEARCH: http.Failed("status 503")}, sources=("mangadex",))
    assert ref.by_source == {} and _status(ref) == {"mangadex": "failed"}


def test_an_id_look_up_without_an_answer_is_not_kept_as_not_there(ask):
    """MangaBaka down: the MangaUpdates id is unknown, not absent. Kept as "not there" it
    would silence the source for the whole answer age."""
    md_table = {MD_SEARCH: {"data": [_md_entry("ours", mu_id=SLUG)]}, f"{MD_SEARCH}/ours/aggregate": _md_aggregate("8")}
    ref, _ = ask({MB_BY_ID: http.Failed("status 503"), **md_table}, sources=("mangaupdates", "mangadex"))
    assert ref.by_source == {} and _status(ref) == {"mangaupdates": "failed", "mangadex": "failed"}
    ref, web = ask({**_BY_ID, MU_URL: _mu_page(["1", "1.5"]), **md_table}, sources=("mangaupdates", "mangadex"))
    assert _status(ref) == {"mangaupdates": "ok", "mangadex": "ok"}
    assert ref.by_source == {"mangaupdates": [1.0, 1.5], "mangadex": [8.0]}


@pytest.mark.parametrize("entries", [[], [_mb_entry(), _mb_entry(id=78)], [_mb_entry(slug=None)]],
                         ids=["no entry", "two entries", "an entry without a MangaUpdates id"])
def test_without_one_sure_mangaupdates_id_it_says_nothing_and_that_is_kept(ask, entries):
    table = {MB_BY_ID: {"data": {"series": [{**e, "source": {k: v for k, v in e["source"].items() if v.get("id")}} for e in entries]}}}
    ref, web = ask(table)
    assert ref.by_source == {} and _status(ref) == {"mangaupdates": "no_match"}
    ref, web = ask(table)
    assert _status(ref) == {"mangaupdates": "no_match"} and web.calls == []


def test_a_mangadex_entry_counts_only_by_its_id(ask):
    """The first hit of a title is often another series."""
    table = {**_BY_ID, MD_SEARCH: {"data": [_md_entry("other", al="1"), _md_entry("ours", al=str(AL))]},
             f"{MD_SEARCH}/ours/aggregate": _md_aggregate("8", "8.5", "12.10")}
    ref, web = ask(table, ("mangadex",))
    assert ref.by_source == {"mangadex": [8.0, 8.5, 12.1]}
    assert f"{MD_SEARCH}/other/aggregate" not in web.calls


@pytest.mark.parametrize("mu_link", [SLUG, str(SERIES)], ids=["base 36", "numeric"])
def test_a_mangadex_entry_is_tied_by_its_mangaupdates_id_in_either_form(ask, mu_link):
    table = {**_BY_ID, MD_SEARCH: {"data": [_md_entry("ours", mu_id=mu_link)]}, f"{MD_SEARCH}/ours/aggregate": _md_aggregate("1")}
    assert ask(table, ("mangadex",))[0].by_source == {"mangadex": [1.0]}


@pytest.mark.parametrize("found", [[], [_md_entry("x", al="1")], [_md_entry("a", al=str(AL)), _md_entry("b", al=str(AL))]],
                         ids=["nothing", "only another series", "two entries with the id"])
def test_mangadex_says_nothing_without_exactly_one_entry_of_the_series(ask, found):
    ref, _ = ask({**_BY_ID, MD_SEARCH: {"data": found}}, ("mangadex",))
    assert ref.by_source == {} and _status(ref) == {"mangadex": "no_match"}


def test_the_anilist_id_alone_still_ties_mangadex(ask):
    """MangaBaka does not answer: no MangaUpdates id, but the folder's id is still an id."""
    table = {MB_BY_ID: http.Failed("status 500"), MD_SEARCH: {"data": [_md_entry("ours", al=str(AL))]},
             f"{MD_SEARCH}/ours/aggregate": _md_aggregate("1", "1.5")}
    ref, _ = ask(table, ("mangaupdates", "mangadex"))
    assert ref.by_source == {"mangadex": [1.0, 1.5]}
    # "failed", not "no_match": the id is unknown, and "not there" would be kept for a week.
    assert _status(ref) == {"mangaupdates": "failed", "mangadex": "ok"}


def test_sources_answer_apart_and_count_as_one_list(ask):
    table = {**_BY_ID, MU_URL: _mu_page(["1", "1.5"]), MD_SEARCH: {"data": [_md_entry("ours", al=str(AL))]},
             f"{MD_SEARCH}/ours/aggregate": _md_aggregate("1", "2.5")}
    ref, _ = ask(table, ("mangadex", "mangaupdates"))
    assert ref.numbers() == [1.0, 1.5, 2.5]
    assert ref.numbers(exclude=("mangadex", "mangafire")) == [1.0, 1.5]     # MangaDex is a site peer of this run
    assert ref.numbers(exclude=("mangadex", "mangaupdates")) is None
    assert [n["source"] for n in ref.notes] == ["mangaupdates", "mangadex"]


def test_a_skipped_source_is_not_asked(ask):
    ref, web = ask({**_BY_ID, MU_URL: _mu_page(["1"])}, ("mangaupdates", "mangadex"), skip=("mangadex",))
    assert _status(ref) == {"mangadex": "skipped", "mangaupdates": "ok"} and MD_SEARCH not in web.calls
    ref, web = ask({}, ("mangadex",), skip=("mangadex",))
    assert web.calls == [] and ref.numbers() is None


def test_an_answer_without_any_number_is_no_peer(ask):
    """A series whose records name no chapter. Counted as a list, it would be "peers exist
    and none lists this decimal", which drops a low keeper."""
    ref, _ = ask({**_BY_ID, MU_URL: _mu_page(["Omake"])})
    assert ref.by_source == {"mangaupdates": []} and ref.notes[0]["count"] == 0
    assert ref.numbers() is None


def test_a_source_that_is_not_done_in_time_is_late(ask, monkeypatch, tmp_path):
    import threading
    hold = threading.Event()

    def slow(method, url, **kw):
        if url == MU_URL:
            hold.wait(10)
        return _BY_ID[MB_BY_ID] if url == MB_BY_ID else _mu_page(["1"])
    monkeypatch.setattr(http, "ask", slow)
    ref = cr.load(("mangaupdates",), title="Made Up", anilist_id=AL, deadline_s=0.3, on_status=lambda m: None,
                  store=Store("chapter_reference", str(tmp_path)), rate=Rate(str(tmp_path / "rate.json"), sleep=lambda s: None))
    hold.set()
    _stragglers()
    assert ref.by_source == {} and _status(ref) == {"mangaupdates": "late"}


def _stragglers():
    """A look-up that was late still runs: let it end here, not inside the next test's table."""
    import threading
    for t in threading.enumerate():
        if t.name.startswith("reference-"):
            t.join(5)


def test_an_id_look_up_that_is_not_done_in_time_makes_every_source_late(monkeypatch, tmp_path):
    """The look-up's request is bounded by its own timeouts, not by the caller's deadline."""
    import threading
    import time
    hold = threading.Event()

    def slow(method, url, **kw):
        hold.wait(10)
        return _BY_ID[MB_BY_ID] if url == MB_BY_ID else _mu_page(["1"])
    monkeypatch.setattr(http, "ask", slow)
    began = time.monotonic()
    ref = cr.load(("mangaupdates", "mangadex"), title="Made Up", anilist_id=AL, deadline_s=0.2, on_status=lambda m: None,
                  store=Store("chapter_reference", str(tmp_path)), rate=Rate(str(tmp_path / "rate.json"), sleep=lambda s: None))
    waited = time.monotonic() - began
    hold.set()
    _stragglers()
    assert _status(ref) == {"mangaupdates": "late", "mangadex": "late"} and waited < 3


# ── load(): without an id, by the title look-up ──

class _Names:
    """A works/resolve.py Resolver's face: ask(title, kind).result()."""

    def __init__(self, works=(), same_named=None, notes=()):
        from works.model import Resolution
        self._r = Resolution("Made Up", "comic", tuple(works), tuple(works if same_named is None else same_named), None, list(notes))
        self.asked = []

    def ask(self, query, kind):
        self.asked.append((query, kind))
        return self

    def result(self):
        return self._r


def _work(id="77", source="mangabaka", **ext):
    from works.model import Work
    return Work(source=source, id=id, kind="comic", main=("Made Up",), ext=dict(ext))


def test_without_an_id_the_title_must_name_exactly_one_comic(ask):
    names = _Names([_work(anilist=str(AL), manga_updates=SLUG)])
    ref, web = ask({MU_URL: _mu_page(["1", "1.5"])}, anilist_id=None, names=names)
    assert ref.by_source == {"mangaupdates": [1.0, 1.5]} and names.asked == [("Made Up", "comic")]
    assert web.calls == [(MU_URL, 1)]
    ref, web = ask({}, anilist_id=None, names=_Names())        # the ids are kept: nobody is asked again
    assert _status(ref) == {"mangaupdates": "cached"}


def test_a_work_reached_without_the_title_is_not_the_series(ask):
    """The look-up may answer with the comic of a NOVEL of this name (works/resolve.py follow),
    chosen by its relation alone."""
    from works.model import Work
    other = Work(source="mangabaka", id="9", kind="comic", main=("Bar Chronicles",), ext={"anilist": "9", "manga_updates": SLUG})
    ref, web = ask({}, ("mangaupdates", "mangadex"), anilist_id=None, names=_Names([other]))
    assert ref.by_source == {} and set(_status(ref).values()) == {"no_match"} and web.calls == []


@pytest.mark.parametrize("names", [
    _Names(),
    _Names([_work("1", manga_updates=SLUG), _work("2", manga_updates="zz9")]),
    _Names([_work("1", manga_updates=SLUG)], same_named=[_work("1"), _work("2")]),
], ids=["no comic", "two comics", "one picked of two with the name"])
def test_a_title_that_is_not_one_comic_says_nothing(ask, names):
    ref, web = ask({}, ("mangaupdates", "mangadex"), anilist_id=None, names=names)
    assert ref.by_source == {} and set(_status(ref).values()) == {"no_match"} and web.calls == []


def test_a_title_look_up_that_did_not_answer_is_not_kept_as_no_match(ask):
    late = _Names(notes=[{"source": "", "status": "late"}])
    ref, _ = ask({}, anilist_id=None, names=late)
    assert _status(ref) == {"mangaupdates": "failed"}
    ref, _ = ask({MU_URL: _mu_page(["1"])}, anilist_id=None, names=_Names([_work(manga_updates=SLUG)]))
    assert ref.by_source == {"mangaupdates": [1.0]}


def test_a_work_from_anilist_is_carried_to_mangabaka_by_its_id(ask):
    names = _Names([_work(str(AL), source="anilist", my_anime_list="9")])
    ref, web = ask({**_BY_ID, MU_URL: _mu_page(["1"])}, anilist_id=None, names=names)
    assert ref.by_source == {"mangaupdates": [1.0]} and web.calls[0] == MB_BY_ID


# ── Atsumaru, through its handler ──

class _Atsumaru:
    name = "atsumaru"

    def __init__(self, pages, chapters):
        self.pages, self.chapters, self.read = pages, chapters, []

    def configure_session(self, scraper, args):
        pass

    def search(self, query, scraper, make_request, *, language="en", limit=20):
        from types import SimpleNamespace
        return [SimpleNamespace(url=url) for url in self.pages][:limit]

    def fetch_comic_context(self, url, scraper, make_request):
        from sites.base import NovelNotSupportedError, SiteComicContext
        self.read.append(url)
        if self.pages[url] == "novel":
            raise NovelNotSupportedError("a novel")
        return SiteComicContext(comic={"_database_ids": self.pages[url]}, title="Made Up", identifier=url)

    def reference_numbers(self, context, scraper):
        listed = self.chapters[context.identifier]
        if isinstance(listed, Exception):
            raise listed
        return list(listed)


@pytest.fixture
def atsumaru(monkeypatch):
    def install(pages, chapters):
        import sites
        from sites import http_session
        handler = _Atsumaru(pages, chapters)
        monkeypatch.setattr(sites, "get_handler_by_name", lambda name: handler if name == "atsumaru" else None)
        monkeypatch.setattr(http_session, "create_http_session", lambda: object())
        return handler
    return install


def test_atsumaru_reads_hits_until_one_carries_an_id_of_the_series(ask, atsumaru):
    handler = atsumaru({"u/novel": "novel", "u/other": {"anilist": "1"}, "u/ours": {"manga_updates": SLUG}, "u/later": {"anilist": str(AL)}},
                       {"u/ours": ["1", "1.5", "Oneshot", "2"]})
    ref, _ = ask(_BY_ID, ("atsumaru",), make_request=lambda url, scraper: None)
    assert ref.by_source == {"atsumaru": [1.0, 1.5, 2.0]} and handler.read == ["u/novel", "u/other", "u/ours"]


def test_atsumaru_says_nothing_when_no_hit_carries_an_id(ask, atsumaru):
    atsumaru({"u/other": {"anilist": "1"}, "u/none": {}}, {})
    ref, _ = ask(_BY_ID, ("atsumaru",), make_request=lambda url, scraper: None)
    assert ref.by_source == {} and _status(ref) == {"atsumaru": "no_match"}


def test_atsumaru_without_an_answer_is_not_kept_as_an_answer(ask, atsumaru):
    """Its handler turns an unreadable search into no hits, and a failed full list into a
    partial one: neither is "not there" nor a list."""
    request = lambda url, scraper: None  # noqa: E731
    atsumaru({}, {})
    ref, _ = ask(_BY_ID, ("atsumaru",), make_request=request)
    assert _status(ref) == {"atsumaru": "failed"}
    atsumaru({"u/ours": {"anilist": str(AL)}}, {"u/ours": RuntimeError("status 500")})
    ref, _ = ask(_BY_ID, ("atsumaru",), make_request=request)
    assert _status(ref) == {"atsumaru": "failed"}
    atsumaru({"u/ours": {"anilist": str(AL)}}, {"u/ours": ["1", "2"]})
    ref, _ = ask(_BY_ID, ("atsumaru",), make_request=request)
    assert ref.by_source == {"atsumaru": [1.0, 2.0]}, "asked again, and now answered"


def test_atsumaru_without_a_full_list_says_nothing(ask, atsumaru):
    atsumaru({"u/ours": {"anilist": str(AL)}}, {"u/ours": []})
    ref, _ = ask(_BY_ID, ("atsumaru",), make_request=lambda url, scraper: None)
    assert ref.by_source == {} and _status(ref) == {"atsumaru": "no_match"}


def test_atsumaru_is_not_asked_without_the_callers_request_function(ask, atsumaru):
    handler = atsumaru({"u/ours": {"anilist": str(AL)}}, {"u/ours": ["1"]})
    ref, _ = ask(_BY_ID, ("atsumaru",))
    assert _status(ref) == {"atsumaru": "failed"} and handler.read == []


# ── the flag's value ──

@pytest.mark.parametrize("text, want", [
    ("", ()), ("none", ()), ("mangadex, MangaUpdates,mangadex", ("mangaupdates", "mangadex")),
    ("atsumaru", ("atsumaru",)),
])
def test_parse_sources(text, want):
    assert cr.parse_sources(text) == want


def test_parse_sources_names_what_it_does_not_know():
    with pytest.raises(ValueError, match="anilist"):
        cr.parse_sources("mangadex,anilist")
