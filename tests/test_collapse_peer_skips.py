"""The --collapse-splits rules (sites/chapter_merger.py decide_floor) outside the merger:
the peers discovery reports (aio_search_cli `peer_numbers`), the peers a download hands the
rules, and the ledger record `chapters_skipped_by_peers` of what those peers dropped
(aio-dl.py, grep PEER_SKIPS_KEY), which aio_core/library/update_check.py reads.

main() runs offline here: fake site handlers, a temp series folder, and the discovery's
answer stubbed where aio_search_cli would have searched.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import pytest

import series_ledger
from tests.test_cli_flag_parsing import _load_aio_dl_module
from tests.test_placeholder_download_path import _FakeHandler, _hosted

URL = "https://mangafire.to/title/s"
TODAY = time.strftime("%Y-%m-%d", time.gmtime())


@pytest.fixture(scope="module")
def aio():
    return _load_aio_dl_module()


# ── discovery ──

def _record(site, readable, listed=None):
    """A _fetch_chapters_for_winner record: `readable` rows, `listed` numbers (locked ones too)."""
    rec = {"site": site, "url": f"https://{site}/s", "chapters": [_hosted(c) for c in readable],
           "scraper": object(), "handler": object(), "context": object()}
    return rec if listed is None else {**rec, "numbers": listed}


def test_discovery_reports_what_every_alternative_lists():
    import aio_search_cli
    primary = type("H", (), {"name": "mangafire"})()
    records = [
        _record("a", ["8", "8.1", "8.5"], [8.0, 8.1, 8.5]),
        _record("b", ["8"], [8.0, 8.1, 8.5, 9.0]),      # 8.1, 8.5 and 9 listed but locked
        _record("c", ["7"]),                            # no "numbers": read off its rows
        _record("d", [], []),                           # listed nothing: no peer
        _record("mangafire", ["1"], [1.0]),             # the primary's own site is not its peer
    ]
    out = aio_search_cli.build_alternatives_from_records(
        records, [], primary, [_hosted(c) for c in ["8", "8.1", "8.5"]],
        argparse.Namespace(collapse_splits=True))
    assert out["peer_numbers"] == {"a": [8.0, 8.1, 8.5], "b": [8.0, 8.1, 8.5, 9.0], "c": [7.0]}
    # Two peers list 8.1, so the primary keeps it, and it has its alternative.
    assert sorted(out["alternatives_by_chap_num"]) == [8.0, 8.1, 8.5]
    assert [a["site"] for a in out["alternatives_by_chap_num"][8.1]] == ["a"]


def test_row_numbers_are_each_number_once_in_order():
    import aio_search_cli
    rows = [{"chap": "8.10"}, {"chap": "8.1"}, {"chap": "Oneshot"}, {"chap": "2"}, {"chap": "0"}]
    assert aio_search_cli._row_numbers(rows) == [0.0, 2.0, 8.1]


# ── the record ──

@pytest.mark.parametrize("prev, dropped, floors, downloaded, want", [
    # a run with peer data: its drops, dated today
    ({}, {"3.4"}, {1, 2, 3}, set(), {"3.4": TODAY}),
    # ... replace what was recorded for the whole numbers it looked at, and only those
    ({"3.4": "2026-01-01", "3.2": "2026-01-01", "9.1": "2026-01-02"}, {"3.4"}, {1, 2, 3}, set(),
     {"3.4": TODAY, "9.1": "2026-01-02"}),
    # peers list it now: it leaves the record
    ({"3.4": "2026-01-01"}, set(), {3}, set(), {}),
    # a run without an opinion (collapse off, no peer data) carries the record
    ({"3.4": "2026-01-01"}, set(), None, set(), {"3.4": "2026-01-01"}),
    # a downloaded chapter is never in it
    ({"3.4": "2026-01-01", "5.1": "2026-01-01"}, {"7.2"}, None, {"3.4"}, {"5.1": "2026-01-01"}),
    ({}, {"3.4"}, {3}, {"3.4"}, {}),
    # labels are the ledger's (:g), and a record of another shape is dropped
    ({"3.40": "2026-01-01", "x": "2026-01-01", "4.1": 5}, set(), None, set(), {"3.4": "2026-01-01"}),
])
def test_merge_peer_skips(aio, prev, dropped, floors, downloaded, want):
    assert aio._merge_peer_skips({aio.PEER_SKIPS_KEY: prev}, dropped, floors, downloaded) == want


@pytest.mark.parametrize("meta", [{}, {"chapters_skipped_by_peers": ["3.4"]}, {"chapters_skipped_by_peers": None}])
def test_merge_peer_skips_without_a_record(aio, meta):
    assert aio._merge_peer_skips(meta, set(), None, set()) == {}
    assert aio._merge_peer_skips(meta, {"3.4"}, {3}, set()) == {"3.4": TODAY}


# ── main() ──

@pytest.fixture
def run(aio, monkeypatch, tmp_path):
    """run(chapters, peer_numbers, *argv) -> the series folder. main() downloads from a fake
    MangaFire whose list is `chapters`; discovery answers `peer_numbers` ({site: numbers}, or
    None for a run without --multi-source)."""
    import aio_search_cli
    folder = tmp_path / "manga" / "Series"

    def go(chapters, peer_numbers, *argv):
        monkeypatch.setattr(aio, "resolve_site_handler",
                            lambda url, site: _FakeHandler("mangafire", [_hosted(c) for c in chapters]))
        monkeypatch.setattr(aio, "allocate_series_output_dir", lambda *a, **k: str(folder))
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("AIO_COORD_ENABLED", "0")
        extra = []
        if peer_numbers is not None:
            alts = tmp_path / "alts.json"
            alts.write_text(json.dumps({"alternatives": [{"site": "x", "url": "https://x/s"}]}), encoding="utf-8")
            monkeypatch.setattr(aio_search_cli, "build_alternatives_from_prefetched", lambda **kw: {
                "alternatives_by_chap_num": {}, "consensus_set": None, "consensus_max": None,
                "resolved_sources": [], "readable_sites": [], "peer_numbers": peer_numbers})
            extra = ["--multi-source", "--multi-source-prefetched", str(alts)]
        monkeypatch.setattr(sys, "argv", ["aio-dl.py", "--collapse-splits", *extra, *argv, URL])
        return aio.main()
    go.folder = str(folder)
    return go


def _ledger(folder, **meta):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, series_ledger.SERIES_META_FILE), "w", encoding="utf-8") as f:
        json.dump({"url": URL, "site": "mangafire", "chapters_downloaded": ["1", "2", "3"], **meta}, f)


_LIST = ["1", "2", "3", "3.2", "3.4"]          # of 3's decimals 3.4 is the keeper, and it is a low one
_SILENT = {"a": [1.0, 2.0, 3.0], "b": [1.0, 2.0, 3.0]}


def test_an_update_for_a_chapter_the_peers_dropped_records_it(run):
    """The update check offers 3.4 (its list is read alone, which keeps it); the download it
    starts has peers that do not list it. That run ends at "No chapters selected", before
    the ledger write at the end of a run, and must still leave the record, or the check
    offers 3.4 again at once."""
    _ledger(run.folder)
    with pytest.raises(SystemExit) as exc:
        run(_LIST, _SILENT, "--chapters", "3.4")
    assert str(exc.value.code) == "No chapters selected."
    meta = series_ledger.load_series_meta(run.folder)
    assert meta["chapters_skipped_by_peers"] == {"3.4": TODAY}
    assert meta["chapters_downloaded"] == ["1", "2", "3"]      # nothing else touched


def test_the_record_is_replaced_once_a_peer_lists_the_chapter(run):
    _ledger(run.folder, chapters_skipped_by_peers={"3.4": "2026-01-01", "9.1": "2026-01-01"})
    with pytest.raises(SystemExit):
        run(_LIST, {"a": [1.0, 2.0, 3.0, 3.4], "b": [1.0, 3.0]}, "--chapters", "77")
    assert series_ledger.load_series_meta(run.folder)["chapters_skipped_by_peers"] == {"9.1": "2026-01-01"}


@pytest.mark.parametrize("peer_numbers", [None, {}, {"a": []}], ids=["no multi-source", "nothing found", "empty list"])
def test_a_run_without_peer_data_leaves_the_record_alone(run, peer_numbers):
    _ledger(run.folder, chapters_skipped_by_peers={"3.4": "2026-01-01"})
    before = open(os.path.join(run.folder, series_ledger.SERIES_META_FILE), encoding="utf-8").read()
    with pytest.raises(SystemExit) as exc:
        run(_LIST, peer_numbers, "--chapters", "77")
    assert str(exc.value.code) == "No chapters selected."
    assert open(os.path.join(run.folder, series_ledger.SERIES_META_FILE), encoding="utf-8").read() == before


def test_no_ledger_is_made_for_the_record(run):
    with pytest.raises(SystemExit):
        run(_LIST, _SILENT, "--chapters", "3.4")
    assert not os.path.exists(os.path.join(run.folder, series_ledger.SERIES_META_FILE))


@pytest.mark.parametrize("peer_numbers, chapter, selected", [
    (None, "3.4", True),                                    # read alone: the keeper stays
    (_SILENT, "3.4", False),
    ({"a": [3.0, 3.4]}, "3.4", True),                       # one peer listing it is enough for the keeper
    (_SILENT, "3.2", False),                                # not the keeper: needs two peers
    ({"a": [3.0, 3.2, 3.7], "b": [3.0, 3.2]}, "3.2", True),
    ({"a": [3.0, 3.2, 3.7], "mangafire": [3.0, 3.2]}, "3.2", True),   # the names are the discovery's, taken as given
])
def test_the_download_groups_with_the_peers_discovery_found(aio, run, monkeypatch, peer_numbers, chapter, selected):
    """main() is stopped at its `chapters_selected` event when the chapter survived the
    rules; it exits with "No chapters selected." when they dropped it."""
    class _Selected(Exception):
        pass

    def emit(event, **fields):
        if event == "chapters_selected":
            raise _Selected(fields["total"])

    _ledger(run.folder)
    monkeypatch.setattr(aio, "_emit", emit)
    with pytest.raises((SystemExit, _Selected)) as exc:
        run(_LIST, peer_numbers, "--chapters", chapter)
    if selected:
        assert exc.type is _Selected and exc.value.args == (1,)
    else:
        assert str(exc.value.code) == "No chapters selected."


# ── the reference sources (--chapter-reference; sites/chapter_reference.py) ──

@pytest.fixture
def reference(monkeypatch):
    """reference(by_source) makes the sources answer that, and returns the list of the
    keyword arguments each load() got (empty: nobody was asked)."""
    from sites import chapter_reference

    def install(by_source):
        calls = []

        def load(enabled, **kw):
            calls.append({"enabled": tuple(enabled), **kw})
            return chapter_reference.Reference(
                {s: list(n) for s, n in by_source.items()},
                [{"source": s, "status": "ok", "count": len(n)} for s, n in by_source.items()])
        monkeypatch.setattr(chapter_reference, "load", load)
        return calls
    return install


def _selected(aio, run, monkeypatch, *argv_and_lists):
    """True when main() reaches its `chapters_selected` event, False for "No chapters selected."."""
    class _Selected(Exception):
        pass

    def emit(event, **fields):
        if event == "chapters_selected":
            raise _Selected()
    monkeypatch.setattr(aio, "_emit", emit)
    with pytest.raises((SystemExit, _Selected)) as exc:
        run(*argv_and_lists)
    assert exc.type is _Selected or str(exc.value.code) == "No chapters selected."
    return exc.type is _Selected


@pytest.mark.parametrize("peer_numbers, answers, chapter, selected", [
    # alone the reference counts as two: it keeps a decimal that is not the keeper
    (None, {"mangaupdates": [3.0, 3.2]}, "3.2", True),
    (None, {"mangaupdates": [3.0]}, "3.2", False),
    # beside a site it is one list like the others
    ({"a": [3.0]}, {"mangaupdates": [3.0, 3.2]}, "3.2", False),
    ({"a": [3.0, 3.2, 3.7]}, {"mangaupdates": [3.0, 3.2]}, "3.2", True),
    # several sources are still one list
    (None, {"mangaupdates": [3.0], "mangadex": [3.0, 3.2]}, "3.2", True),
    ({"a": [3.0]}, {"mangaupdates": [3.0, 3.2], "mangadex": [3.0, 3.2]}, "3.2", False),
    # a source that is a site peer of this run is not counted twice
    ({"mangadex": [3.0, 3.2, 3.7]}, {"mangadex": [3.0, 3.2]}, "3.2", False),
    # a reference without the low keeper is peer data: it drops it; with it, it stays
    (None, {"mangaupdates": [1.0, 2.0, 3.0]}, "3.4", False),
    (None, {"mangaupdates": [3.4]}, "3.4", True),
    # its own run is the same cut, not a second opinion
    (None, {"mangaupdates": [3.0, 3.1, 3.2]}, "3.2", False),
    # no source answered: the list is read alone
    (None, {}, "3.4", True),
])
def test_the_reference_is_one_more_peer_of_the_download(aio, run, monkeypatch, reference, peer_numbers, answers, chapter, selected):
    _ledger(run.folder)
    calls = reference(answers)
    assert _selected(aio, run, monkeypatch, _LIST, peer_numbers, "--chapter-reference", "mangaupdates,mangadex", "--chapters", chapter) == selected
    assert len(calls) == 1


def test_the_reference_is_asked_by_the_folders_anilist_id_and_not_about_its_own_site(aio, run, monkeypatch, reference):
    _ledger(run.folder, anilist_id=4242)
    calls = reference({})
    _selected(aio, run, monkeypatch, _LIST, None, "--chapter-reference", "mangadex,mangaupdates",
              "--chapter-reference-max-age-hours", "12", "--chapters", "1")
    (call,) = calls
    assert call["enabled"] == ("mangaupdates", "mangadex") and call["skip"] == ("mangafire",)
    assert (call["anilist_id"], call["title"], call["max_age_h"]) == (4242, "Goblin Slayer", 12.0)
    assert call["make_request"] is aio.make_request


def test_a_reference_drop_is_recorded_for_the_update_check(run, reference):
    _ledger(run.folder)
    reference({"mangaupdates": [1.0, 2.0, 3.0]})
    with pytest.raises(SystemExit):
        run(_LIST, None, "--chapter-reference", "mangaupdates", "--chapters", "3.4")
    assert series_ledger.load_series_meta(run.folder)["chapters_skipped_by_peers"] == {"3.4": TODAY}


@pytest.mark.parametrize("chapters, argv", [
    (["1", "2", "2.5", "3"], ["--chapter-reference", "mangaupdates"]),                 # no decision depends on it
    (_LIST, []),                                                                        # no source named
    (_LIST, ["--chapter-reference", "mangaupdates", "--language", "fr"]),              # the references count English releases
], ids=["a list that does not ask", "switched off", "another language"])
def test_the_reference_is_not_asked_when_it_cannot_matter(aio, run, monkeypatch, reference, chapters, argv):
    _ledger(run.folder)
    calls = reference({"mangaupdates": [3.0, 3.2]})
    _selected(aio, run, monkeypatch, chapters, None, *argv, "--chapters", "1")
    assert calls == []


def test_a_listing_asks_the_reference_and_says_what_it_answered(run, reference, capsys):
    """The update check's view. Its --series-dir names the folder whose AniList id is used."""
    _ledger(run.folder, anilist_id=4242)
    calls = reference({"mangaupdates": [3.0, 3.2]})
    try:
        run(_LIST, None, "--chapter-reference", "mangaupdates", "--list-chapters", "--series-dir", run.folder)
    except SystemExit as e:
        assert not e.code
    listing = next(d for d in map(_json_or_none, capsys.readouterr().out.splitlines()) if d and "chapters" in d)
    # 3.2 is kept by the reference; 3.4, the low keeper, is dropped because it lists no 3.4.
    assert listing["chapters"] == ["1", "2", "3", "3.2"]
    assert listing["reference"] == [{"source": "mangaupdates", "status": "ok", "count": 2}]
    assert calls[0]["anilist_id"] == 4242

    capsys.readouterr()
    try:
        run(_LIST, None, "--list-chapters")
    except SystemExit as e:
        assert not e.code
    listing = next(d for d in map(_json_or_none, capsys.readouterr().out.splitlines()) if d and "chapters" in d)
    assert listing["chapters"] == ["1", "2", "3", "3.4"] and "reference" not in listing


def _json_or_none(line):
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


@pytest.mark.parametrize("params, want", [
    ({"collapse_splits": True, "chapter_reference": ["mangaupdates", "mangadex"], "chapter_reference_max_age_hours": 168.0},
     ["--collapse-splits", "--chapter-reference", "mangaupdates,mangadex"]),
    ({"collapse_splits": True, "chapter_reference": ["atsumaru", "gone"], "chapter_reference_max_age_hours": 24},
     ["--collapse-splits", "--chapter-reference", "atsumaru", "--chapter-reference-max-age-hours", "24"]),
    ({"collapse_splits": True, "chapter_reference": []}, ["--collapse-splits"]),
    ({"collapse_splits": True}, ["--collapse-splits"]),                          # saved before the flag existed
    ({"collapse_splits": False, "chapter_reference": ["mangadex"]}, []),         # it does nothing alone
])
def test_an_update_all_child_asks_the_same_references(aio, params, want):
    cmd = []
    aio._append_saved_update_options(cmd, params)
    assert cmd[:2] == ["--scaling", "100"] and cmd[2:] == want     # the scaling default is always replayed


def test_the_flag_refuses_a_source_it_does_not_know(aio, run):
    with pytest.raises(SystemExit) as exc:
        run(_LIST, None, "--chapter-reference", "mangadex,anilist")
    assert exc.value.code == 2


def test_a_chapter_map_counts_the_reference_as_a_peer_of_every_list():
    """The search's best match and "Compare chapters". A source that is one of the map's own
    sites is left out of the reference."""
    import aio_search_cli
    from sites.chapter_reference import Reference
    records = [_record("mangafire", ["8", "8.1", "8.5"], [8.0, 8.1, 8.5]), _record("mangadex", ["8"], [8.0, 8.1, 8.5])]
    numbers = lambda ref: [c["chapter_num"] for c in aio_search_cli.build_chapter_map("S", records, True, ref)[0]["chapters"]]
    assert numbers(None) == [8.0, 8.5]                                   # one peer each is not two
    ref = Reference({"mangaupdates": [8.0, 8.1]}, [{"source": "mangaupdates", "status": "ok", "count": 2}])
    assert numbers(ref) == [8.0, 8.1, 8.5]
    assert numbers(Reference({"mangadex": [8.0, 8.1]}, [])) == [8.0, 8.5]
    # A site whose list was not read is no peer, so its reference still is one.
    records[1] = _record("mangadex", [], [])
    assert numbers(Reference({"mangadex": [8.0, 8.1]}, [])) == [8.0, 8.1, 8.5]
    records[1] = _record("mangadex", ["8"], [8.0, 8.1, 8.5])
    assert aio_search_cli.build_chapter_map("S", records, True, ref)[0]["reference"] == ref.notes
    assert "reference" not in aio_search_cli.build_chapter_map("S", records, True)[0]


@pytest.mark.parametrize("argv, asked", [
    ({"chapter_reference": ("mangaupdates",), "collapse_splits": True}, True),
    ({"chapter_reference": (), "collapse_splits": True}, False),
    ({"chapter_reference": ("mangaupdates",), "collapse_splits": False}, False),
    ({"chapter_reference": ("mangaupdates",), "collapse_splits": True, "search_language": "fr"}, False),
])
def test_a_chapter_map_asks_the_reference_only_when_it_can_matter(reference, argv, asked):
    import aio_search_cli
    calls = reference({"mangaupdates": [8.0, 8.1]})
    records = [_record("mangafire", ["8", "8.1", "8.5"], [8.0, 8.1, 8.5])]
    ref = aio_search_cli._reference_of(argparse.Namespace(**argv), "S", records, None)
    assert (ref is not None) == asked == bool(calls)
    assert aio_search_cli._reference_of(argparse.Namespace(chapter_reference=("mangaupdates",), collapse_splits=True),
                                        "S", [_record("mangafire", ["8", "8.5"])], None) is None
