"""--novel-reference: what MangaUpdates and RanobeDB know of a novel beside the sites' lists in
"Compare chapters" (novels/reference.py, works/sources/ranobedb.py, the novel half of
works/sources/mangaupdates.py), its drawing in UI-source/src/lib, and that none of it reaches a
download. No request leaves: works.http.ask is a table of answers in the databases' own shapes
(live calls of 2026-12; every series here is made up)."""
from __future__ import annotations

import importlib
import json
import shutil
import types

import pytest

import aio_search_cli as cli
from novels import coverage as C
from novels import reference as R
from tests.test_chapter_reference import MU_URL, SERIES, SLUG, Web, _mu_page, _Names
from tests.test_novel_coverage import lst, named
from tests.test_search_updates_js import ROOT, node
from works import http
from works.model import NOVEL, Work
from works.rate import Rate
from works.sources import mangaupdates as mu
from works.sources import ranobedb as rdb
from works.store import Store

SEARCH = "https://ranobedb.org/api/v0/series"
OK = [{"source": "mangaupdates", "status": "ok"}]
TODAY = 20261225


def _series(id, anilist=None, mal=None, books=()):
    return {"series": {"id": id, "anilist_id": anilist, "mal_id": mal, "books": [
        {"id": n, "title": t, "book_type": kind, "sort_order": n, "c_release_dates": {"ja": 20140101, **({"en": en} if en else {})}}
        for n, (t, kind, en) in enumerate(books, 1)]}}


def _novel(id="77", source="mangabaka", **ext):
    return Work(source=source, id=id, kind=NOVEL, main=("Moth King",), ext=ext)


def _chapters(rows, scales):
    [entry] = R.beside(scales, {"mangaupdates": [list(r) for r in rows]}, OK)
    return entry


def _marked(column, scales):
    return [x for a, b in column["runs"] for x in scales[column["scale"]]["scale"][a:b + 1]]


BY_BOOK = C.compare([lst("a", *(f"Volume {v} Chapter {n}" for v in range(1, 5) for n in range(1, 7)))])
PLAIN = C.compare([lst("a", *(f"Chapter {n}" for n in range(1, 31)))])


# ── MangaUpdates' texts, read for a novel ──

@pytest.mark.parametrize("text, want", [
    ("7", [(7, 0)]), ("7a", [(7, 1)]), ("7B", [(7, 2)]), ("7.5a", [(7.5, 1)]),
    ("1a-1c", [(1, 1), (1, 2), (1, 3)]), ("23-24a", [(23, 0), (24, 1)]),
    ("5 (c.170)", [(5, 0)]), ("5-7 (c.24-27) + Special", [(5, 0), (6, 0), (7, 0)]),
    ("1 + 3 + 11.5 (c.133 + 135)", [(1, 0), (3, 0), (11.5, 0)]), ("9v2 (c.28v2)", [(9, 0)]),
    ("34-36.5", [(34, 0), (35, 0), (36, 0), (36.5, 0)]), ("1 + Prologue", [(1, 0)]),
    ("Epilogue", []), ("", []), ("5-3", []), ("1-99999", []),
])
def test_parts(text, want):
    assert sorted(mu.parts(text)) == want


def test_the_comic_reading_still_ignores_letter_parts():
    assert mu.numbers("7a") == frozenset() and mu.numbers("5 (c.170)") == frozenset()


@pytest.mark.parametrize("text, want", [("7", 7), ("LN 7", 7), ("LN1", 1), ("Vol. 3", 3), ("0", 0), ("6-7", None), ("", None), ("Extra", None)])
def test_volume(text, want):
    assert mu.volume(text) == want


# ── where MangaUpdates' chapters stand (D8) ──

def test_records_per_volume_stand_by_volume_and_chapter():
    assert BY_BOOK[0]["by_book"]
    entry = _chapters([(str(n), f"LN {v}") for v in range(1, 4) for n in range(1, 7)] + [("9", "2"), ("4", ""), ("9.5 + 10.5", "3")], BY_BOOK)
    [column] = entry["columns"]
    assert _marked(column, BY_BOOK) == [f"{v}:{n}" for v in range(1, 4) for n in range(1, 7)]
    assert (column["count"], column["more"], column["more_count"]) == (18, ["2:9", "3:9.5", "3:10.5"], 3)


def test_records_through_the_story_stand_on_plain_scales():
    entry = _chapters([(str(n), "1" if n < 9 else "2") for n in range(1, 21)] + [("31-33", ""), ("40", "")], PLAIN)
    [column] = entry["columns"]
    assert _marked(column, PLAIN) == [str(n) for n in range(1, 21)] and column["more"] == ["31-33", "40"] and column["more_count"] == 4


@pytest.mark.parametrize("rows, scales, kind, lists, count", [
    ([(str(n), str(v)) for v in range(1, 4) for n in range(1, 7)], PLAIN, "by_volume", ["1:1-1:6", "2:1-2:6", "3:1-3:6"], 18),
    ([(str(n), "") for n in range(1, 21) if n != 7], BY_BOOK, "through", ["1-6", "8-20"], 19),
    ([(str(n), "") for n in range(500, 540)], PLAIN, "elsewhere", ["500-539"], 40),
    ([("7a", ""), ("7b", ""), *((str(n), "") for n in range(1, 7))], C.compare([lst("a", volumes=(1, 2))]), "no_chapters", ["1-7"], 7),
])
def test_what_fits_on_no_scale_is_a_list_of_its_own_with_the_reason(rows, scales, kind, lists, count):
    entry = _chapters(rows, scales)
    assert entry["columns"] == [{"scale": None, "kind": "chapters", "lists": lists, "count": count}] and entry["note"] == {"kind": kind}


def test_a_long_list_of_its_own_is_cut():
    rows = [(str(n), "") for n in range(1, 2 * R.OWN_LISTED + 20, 2)]  # every second number: each its own range
    [column] = _chapters(rows, BY_BOOK)["columns"]
    assert len(column["lists"]) == R.OWN_LISTED and column["more_cut"] == 10 and column["count"] == R.OWN_LISTED + 10


def test_records_that_cannot_tell_how_they_count_are_tried_both_ways():
    """One volume named for all, or volumes too short to repeat a number often: by volume and
    chapter on the scales by book, by number on the plain ones."""
    one = [(str(n), "3") for n in range(1, 7)]
    assert _marked(_chapters(one, BY_BOOK)["columns"][0], BY_BOOK) == [f"3:{n}" for n in range(1, 7)]
    assert _marked(_chapters(one, PLAIN)["columns"][0], PLAIN) == [str(n) for n in range(1, 7)]
    short = [(str(n), str(v)) for v in (1, 2, 3) for n in (1, 2)]
    [column] = _chapters(short, BY_BOOK)["columns"]
    assert _marked(column, BY_BOOK) == [f"{v}:{n}" for v in (1, 2, 3) for n in (1, 2)] and column["count"] == 6
    nowhere = _chapters([(str(n), "9") for n in range(50, 60)], BY_BOOK)
    assert nowhere["note"] == {"kind": "elsewhere"} and nowhere["columns"][0]["lists"] == ["50-59"], "not said to count through"


def test_the_same_range_in_every_volume_is_a_list_by_volume():
    entry = _chapters([("1-6", str(v)) for v in (1, 2, 3)], BY_BOOK)
    assert _marked(entry["columns"][0], BY_BOOK) == [f"{v}:{n}" for v in (1, 2, 3) for n in range(1, 7)] and "note" not in entry
    assert _chapters([("1-1436", ""), ("1-1436", "")], PLAIN)["note"] == {"kind": "one_record", "text": "1-1436"}
    assert _chapters([("7a-7c", "")], PLAIN).get("note", {}).get("kind") != "one_record", "one chapter in parts is not a range"


def test_no_numbered_chapter_is_a_note():
    entry = _chapters([("Prologue", "1"), ("Images", "")], PLAIN)
    assert entry["columns"] == [] and entry["note"] == {"kind": "nothing"}


def test_a_lone_range_record_is_a_note():
    entry = _chapters([("1-1436", ""), ("Extras", "")], PLAIN)
    assert entry["columns"] == [] and entry["note"] == {"kind": "one_record", "text": "1-1436"}


def test_letter_parts_stand_at_a_sites_parts():
    """D4. A site has 7 as 7.1 and 7.2, 8 whole ("8 part 1" stands at 8 too), 9 both ways."""
    labels = [*(f"Chapter {n}" for n in range(1, 7)), "Chapter 7.1", "Chapter 7.2", "Chapter 8", "Chapter 9", "Chapter 9.1", "Chapter 10.1"]
    scales = C.compare([lst("a", *labels)])
    mark = lambda *rows: _marked(_chapters([(str(n), "") for n in range(1, 7)] + [(r, "") for r in rows], scales)["columns"][0], scales)[6:]  # noqa: E731
    assert mark("7a", "8b") == ["7.1", "8"]
    assert mark("9a") == ["9", "9.1"]
    assert mark("7") == ["7.1", "7.2"], "whole in the database, cut on the site"
    assert mark("10") == [], "a lone 10.1 is not chapter 10"


def test_the_scales_are_not_changed():
    before = json.dumps(PLAIN)
    _chapters([(str(n), "") for n in range(1, 400)], PLAIN)
    assert json.dumps(PLAIN) == before


# ── RanobeDB's volumes ──

def _books(scales, *books):
    [entry] = R.beside(scales, {"ranobedb": [list(b) for b in books]}, [{"source": "ranobedb", "status": "ok"}], TODAY)
    return entry


def test_volumes_stand_on_the_scale_by_the_number_in_the_title():
    scales = C.compare([lst("a", volumes=(1, 2, 3))])
    entry = _books(scales, ("Moth King, Vol. 1", True, 20200101), ("Moth King 1.5 Guide", False, 20200601), ("Moth King, Vol. 2", True, 20200901),
                   ("蛾の王 3", True, 0), ("Moth King, Vol. 4", True, 20210101), ("Moth King, Vol. 5", True, 20270309), ("Moth King Vol. 1 Fanbook", True, 20200101))
    [column] = entry["columns"]
    assert _marked(column, scales) == ["1", "2"] and column["more"] == ["4"]
    assert entry["coming"] == ["5"] and entry["extras"] == 2


def test_volumes_of_parts_stand_on_a_scale_by_part():
    scales = C.compare([lst("a", volumes=()), C.Listed("b", "u", "B", rows=[[f"Part {p} Volume {v}", f"Part {p} Volume {v}", "", "open"] for p in (1, 2) for v in (1, 2)])])
    entry = _books(scales, *((f"Moth King! Part {p}: The Name Volume {v}", True, 20200101) for p in (1, 2) for v in (1, 2)))
    assert _marked(entry["columns"][0], scales) == ["1:1", "1:2", "2:1", "2:2"]


@pytest.mark.parametrize("scales", [[], PLAIN, C.compare([lst("a", volumes=(101, 102, 103))])], ids=["nothing", "chapters only", "another way of counting"])
def test_without_a_scale_that_takes_them_the_volumes_are_a_list_of_their_own(scales):
    entry = _books(scales, *((f"Moth King Vol. {n}", True, 20200101) for n in (1, 2, 3, 5)))
    assert entry["columns"] == [{"scale": None, "kind": "volumes", "lists": ["1-3", "5"], "count": 4}]


def test_nothing_in_english_is_a_note():
    entry = _books(PLAIN, ("蛾の王 1", True, 0))
    assert entry["columns"] == [] and entry["note"] == {"kind": "nothing"}


# ── whose series it is ──

@pytest.fixture
def ask(monkeypatch, tmp_path):
    def go(table, enabled=R.SOURCES, works=(), title="Moth King (LN)", **names):
        web = Web(table)
        monkeypatch.setattr(http, "ask", web)
        values, notes = R.load(enabled, title, store=Store("chapter_reference", str(tmp_path)),
                               rate=Rate(str(tmp_path / "rate.json"), sleep=lambda s: None), names=_Names(works, **names))
        return values, {n["source"]: n["status"] for n in notes}, web
    return go


BOOKS = [("Moth King Vol. 1", "main", 20200101)]


def test_a_series_of_ranobedb_counts_only_by_its_id(ask):
    table = {SEARCH: {"series": [{"id": 1, "title": "Moth King"}, {"id": 2, "title": "Moth Kings"}]},
             f"{SEARCH}/1": _series(1, anilist=9), f"{SEARCH}/2": _series(2, mal=55, books=BOOKS)}
    values, status, web = ask(table, ("ranobedb",), [_novel(anilist="42", my_anime_list="55")])
    assert values == {"ranobedb": [["Moth King Vol. 1", True, 20200101]]} and status == {"ranobedb": "ok"}
    assert web.calls == [SEARCH, f"{SEARCH}/1", f"{SEARCH}/2"]
    _values, status, web = ask({}, ("ranobedb",))
    assert status == {"ranobedb": "cached"} and web.calls == []


def test_the_same_title_with_another_id_or_none_says_nothing(ask):
    table = {SEARCH: {"series": [{"id": 1}, {"id": 2}]}, f"{SEARCH}/1": _series(1, anilist=9), f"{SEARCH}/2": _series(2)}
    values, status, _ = ask(table, ("ranobedb",), [_novel(anilist="42")])
    assert values == {} and status == {"ranobedb": "no_match"}


def test_a_novel_without_an_id_to_compare_is_not_searched(ask):
    values, status, web = ask({MU_URL: _mu_page(["1"])}, works=[_novel(manga_updates=SLUG)])
    assert status == {"mangaupdates": "ok", "ranobedb": "no_match"} and web.calls == [(MU_URL, 1)]
    assert values == {"mangaupdates": [["1", ""]]}


@pytest.mark.parametrize("works, same", [([], None), ([_novel("1", anilist="1"), _novel("2", anilist="2")], None), ([_novel("1", anilist="1")], [_novel("1"), _novel("2")])])
def test_a_title_that_is_not_one_novel_says_nothing(ask, works, same):
    values, status, web = ask({}, works=works, same_named=same)
    assert values == {} and set(status.values()) == {"no_match"} and web.calls == []


def test_the_look_up_is_for_novels_and_its_answer_is_not_the_comics(monkeypatch, tmp_path):
    from sites import chapter_reference as cr
    monkeypatch.setattr(http, "ask", Web({MU_URL: _mu_page(["1a"])}))
    kw = {"store": Store("chapter_reference", str(tmp_path)), "rate": Rate(str(tmp_path / "r.json"), sleep=lambda s: None)}
    names = _Names([_novel(manga_updates=SLUG)])
    values, _notes = R.load(("mangaupdates",), "Moth King", names=names, **kw)
    assert names.asked == [("Moth King", NOVEL)] and values == {"mangaupdates": [["1a", ""]]}
    comic = cr.load(("mangaupdates",), title="Moth King", names=_Names(), on_status=lambda m: None, **kw)
    assert comic.by_source == {} and comic.notes[0]["status"] == "no_match"


def test_ranobedb_refuses_answers_of_another_form(monkeypatch):
    monkeypatch.setattr(http, "ask", Web({SEARCH: {"error": "x"}, f"{SEARCH}/1": {"series": {"id": 1}}}))
    with pytest.raises(http.Failed):
        rdb.search("x", 5)
    with pytest.raises(http.Failed):
        rdb.series("1")


# ── the flag, the comparison's JSON, and downloads ──

def test_parse_sources():
    assert R.parse_sources("ranobedb, MangaUpdates") == ("mangaupdates", "ranobedb") and R.parse_sources("") == ()
    with pytest.raises(ValueError, match="mangadex"):
        R.parse_sources("mangadex")


def compare(monkeypatch, tmp_path, capsys, kind="novel", **args):
    lists = [lst("a", *(f"Chapter {n}" for n in range(1, 31)))]
    kept = []
    monkeypatch.setattr(C, "read", lambda *a: (lists, []))
    monkeypatch.setattr(C, "keep", lambda *a: kept.append(a))
    path = tmp_path / "row.json"
    path.write_text(json.dumps({"kind": kind, "title": "Moth King", "language": "en", "sources": [{"site": "a", "url": lists[0].url}]}), encoding="utf-8")
    cli.run_compare_mode(types.SimpleNamespace(compare_chapters=str(path), language="en", **args), None)
    assert kept == []
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])["compare"]


def test_the_references_are_beside_the_scales_and_change_nothing_of_them(monkeypatch, tmp_path, capsys):
    asked = []
    monkeypatch.setattr(R, "load", lambda enabled, title: (asked.append((enabled, title)), ({"mangaupdates": [[str(n), ""] for n in range(1, 41)]}, OK))[1])
    without = compare(monkeypatch, tmp_path, capsys)
    assert "references" not in without and asked == []
    got = compare(monkeypatch, tmp_path, capsys, novel_reference=("mangaupdates",))
    assert asked == [(("mangaupdates",), "Moth King")]
    assert {k: v for k, v in got.items() if k != "references"} == without
    assert got["references"] == [{"label": "MangaUpdates", "source": "mangaupdates", "status": "ok", "columns": [
        {"scale": 0, "kind": "chapters", "runs": [[0, 29]], "count": 30, "more": ["31-40"], "more_count": 10}]}]


def test_a_fault_in_a_reference_leaves_the_comparison_whole(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(R, "load", lambda *a: ({"mangaupdates": [["1"]]}, OK))
    got = compare(monkeypatch, tmp_path, capsys, novel_reference=("mangaupdates",))
    assert len(got["scales"]) == 1 and [(r["status"], r["columns"]) for r in got["references"]] == [("failed", [])]


def test_no_download_and_no_search_row_holds_a_reference():
    """A novel job's command line with the switches on, what a resume or an update run would
    replay, and the fields of a search row."""
    from dataclasses import fields

    from aio_core.argv import build_engine_argv
    from aio_core.recipe import novel_args
    from novels.search import Hit
    settings = {"novelReference": {"mangaupdates": True, "ranobedb": True}}
    job = novel_args({"job": {"edition": "g1"}}, settings)
    argv = build_engine_argv(job, "https://a.test/n", settings)
    assert any("--novel-job" in str(a) for a in argv)
    said = json.dumps([job, argv]).lower()
    assert "reference" not in said and "ranobedb" not in said and "mangaupdates" not in said
    aio = importlib.import_module("aio-dl")
    assert "novel_reference" in aio._RESUME_TRANSIENT_DESTS
    assert not [f.name for f in fields(Hit) if "reference" in f.name]


def test_only_the_comparison_reads_the_references():
    readers = {p.relative_to(ROOT).as_posix() for folder in (".", "novels", "sites", "works", "aio_core") for p in
               ((ROOT / folder).glob("*.py") if folder == "." else (ROOT / folder).rglob("*.py")) if "novels.reference" in p.read_text(encoding="utf-8")}
    assert {"aio-dl.py", "aio_search_cli.py"} <= readers and not {r for r in readers if r.startswith(("novels/", "sites/", "works/"))}


# ── the app's side ──

js = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _lib(name):
    return json.dumps((ROOT / "UI-source" / "src" / "lib" / name).as_uri())


@js
def test_references_are_drawn_apart_from_the_sources():
    scales = PLAIN
    references = R.beside(scales, {"mangaupdates": [[str(n), ""] for n in range(1, 41) if n != 5], "ranobedb": [["Moth King Vol. 1", True, 20200101], ["Moth King Vol. 2", True, 99999999]]},
                          [*OK, {"source": "ranobedb", "status": "stale", "detail": "status 503"}], TODAY)
    out = node("""
const M = await import(%s); const compare = %s;
const bare = M.novelScales({ scales: compare.scales }), s = M.novelScales(compare), r = M.novelReferences(compare, s);
const text = (x) => x.notes.map((n) => n.text);
console.log(JSON.stringify({ same: JSON.stringify(bare) === JSON.stringify(s), strips: s[0].strips.length, of: s[0].model.chapterNums.length,
  on: r.onScale.map((l) => l.map((x) => [x.name, x.count, x.label, text(x)])), own: r.own.map((x) => [x.name, x.text, text(x)]), silent: r.silent,
  none: M.novelReferences({ scales: compare.scales }, s) }));
""" % (_lib("chapterCoverage.js"), json.dumps({"scales": scales, "references": references})))
    assert out["same"] and out["strips"] == 1 and out["of"] == 30
    assert out["on"] == [[["MangaUpdates", "29 chapters", "MangaUpdates, for comparison: 29 chapters. Not in it: 5",
                           ["Not in it: 5", "Not on this line: 31-40", "Matched by number only"]]]]
    assert out["own"] == [["RanobeDB", "1 volume in English: 1", ["From an older answer", "Announced: 2"]]] and out["silent"] == []
    assert out["none"] == {"onScale": [[]], "own": [], "silent": []}


@js
def test_a_list_by_part_says_how_to_read_it():
    entry = _books([], *((f"Moth King Part {p}: Name Volume 1", True, 20200101) for p in (1, 2)))
    out = node("""
const M = await import(%s);
console.log(JSON.stringify(M.novelReferences({ scales: [], references: [%s] }, []).own));
""" % (_lib("chapterCoverage.js"), json.dumps(entry)))
    assert out == [{"name": "RanobeDB", "text": "2 volumes in English: 1:1, 2:1", "notes": [{"text": "2:5 means part 2, volume 5"}]}]


@js
def test_chapters_that_fit_no_line_are_drawn_as_a_list_with_the_reason():
    entry = _chapters([(str(n), str(v)) for v in range(1, 4) for n in range(1, 7)], PLAIN)
    cut = {**entry, "columns": [{**entry["columns"][0], "more_cut": 4}], "note": {"kind": "through"}}
    out = node("""
const M = await import(%s);
const r = M.novelReferences({ scales: [], references: %s }, []);
console.log(JSON.stringify([r.own.map((x) => [x.text, x.notes.map((n) => n.text)]), r.silent]));
""" % (_lib("chapterCoverage.js"), json.dumps([entry, cut])))
    assert out[1] == [] and out[0][0] == ["18 chapters: 1:1-1:6, 2:1-2:6, 3:1-3:6", [
        "Not on a line: it begins again at 1 in every volume, the sources here don't", "2:5 means volume 2, chapter 5"]]
    assert out[0][1][0].endswith("3:1-3:6 and 4 more") and out[0][1][1][0].startswith("Not on a line: it counts through")


@js
def test_every_reason_for_no_column_has_words():
    kinds = ["nothing", "one_record", "no_chapters", "by_volume", "through", "elsewhere"]
    entries = [{"source": "ranobedb", "label": "X", "status": "ok", "columns": [], "note": {"kind": k, "text": "1-9"}} for k in kinds]
    entries += [{"source": "mangaupdates", "label": "X", "status": s, "columns": []} for s in ("no_match", "limited", "failed", "late")]
    out = node("""
const M = await import(%s); const references = %s;
console.log(JSON.stringify([M.novelReferences({ scales: [], references }, []).silent.map((x) => x.text), M.canReadAgain([], references.slice(0, 7)), M.canReadAgain([], references)]));
""" % (_lib("chapterCoverage.js"), json.dumps(entries)))
    assert len(set(out[0])) == 10 and not [t for t in out[0] if "not understood" in t] and out[1:] == [False, True]


@js
def test_a_row_of_one_source_is_compared_only_with_a_reference():
    out = node("""
const S = await import(%s);
const row = (reference, ...urls) => ({ kind: "novel", reference, sources: urls.map((url) => ({ url })) });
const api = { run: () => new Promise(() => {}), stop() {} };
const on = S.referenceOf({ ranobedb: true, mangaupdates: true }), out = {};
out.on = [on, S.referenceOf({ ranobedb: "yes", mangaupdates: false }), S.referenceOf(undefined)];
out.shown = [S.comparable(row("", "u")), S.comparable(row(on, "u")), S.comparable(row(undefined, "u", "v"))];
S.toggle(row(on, "u"), 1, api);
const e = S.entryOf(row(on, "u"), 1);
out.state = [e.state, S.entryOf(row("", "u"), 1), S.changed(e, row(on, "u")), S.changed(e, row("ranobedb", "u"))];
// A row of two, one taken out: the comparison is one row's, not both's.
S.toggle(row(on, "a", "b"), 2, api);
out.split = [!!S.entryOf(row(on, "a"), 2), !!S.entryOf(row(on, "b"), 2), !!S.entryOf(row(on, "a", "b"), 2)];
// A comic's comparison is of the settings it was read under.
const comic = (options) => ({ kind: "comic", options, sources: [{ url: "x" }, { url: "y" }] });
const under = S.comicOptionsOf({ collapseSplits: true, chapterReference: { mangadex: true, atsumaru: "yes" } });
S.toggle(comic(under), 3, api);
const c = S.entryOf(comic(under), 3);
out.comic = [under, S.comicOptionsOf({ chapterReference: { mangadex: true } }), S.comicOptionsOf(undefined),
  S.changed(c, comic(under)), S.changed(c, comic("collapse ")), S.changed(c, comic(""))];
console.log(JSON.stringify(out));
""" % _lib("compareStore.js"))
    assert out == {"on": ["mangaupdates,ranobedb", "", ""], "shown": [False, True, True], "state": ["running", None, False, True],
                   "split": [True, False, True], "comic": ["collapse mangadex", "", "", False, True, True]}
