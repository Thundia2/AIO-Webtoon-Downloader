"""settings.chapterReference / novelReference -> options -> aio-dl.py flags (aio_core/reference.py),
at every place the app starts the engine: a download, a search, "Compare chapters", the update check.
The engine's side of the flags: tests/test_chapter_reference.py, tests/test_collapse_peer_skips.py."""

import pytest

from aio_core import reference as R
from aio_core.argv import build_cli_args
from aio_core.library import update_check as U
from aio_core.recipe import global_args
from aio_core.search import build_search_args, sync_options, tab_options

ON = {"collapseSplits": True, "chapterReference": {"mangadex": True, "mangaupdates": True, "atsumaru": False}}
FLAGS = ["--chapter-reference", "mangaupdates,mangadex"]


def test_the_source_names_are_the_engines():
    from sites.chapter_reference import DEFAULT_MAX_AGE_H, SOURCES
    assert R.COMIC_SOURCES == SOURCES and R.DEFAULT_MAX_AGE_H == DEFAULT_MAX_AGE_H


@pytest.mark.parametrize("stored", [
    {}, {"collapseSplits": True}, {"chapterReference": {"mangadex": True}},            # collapse off
    {"collapseSplits": True, "chapterReference": {"mangadex": False, "nope": True}},
    {"collapseSplits": True, "chapterReference": {"mangadex": "true"}},                # only `true` is on
    {"collapseSplits": True, "chapterReference": "mangadex"},
], ids=["nothing", "no sources", "collapse off", "none on", "not a boolean", "not switches"])
def test_nothing_is_sent_unless_collapse_and_a_source_are_on(stored):
    assert R.chapter_options(stored) == {}
    assert "chapterReference" not in global_args(stored) and "chapterReference" not in tab_options(stored, None)
    assert "--chapter-reference" not in build_cli_args(global_args(stored))
    assert "--chapter-reference" not in build_search_args("q", tab_options(stored, None))


@pytest.mark.parametrize("hours, tail", [(None, []), (168, []), (24, ["--chapter-reference-max-age-hours", "24"]),
                                         (0.5, ["--chapter-reference-max-age-hours", "0.5"]), (-1, []), ("24", []), (True, [])])
def test_the_flags_of_a_download_a_search_and_find_sources(hours, tail):
    stored = {**ON, **({} if hours is None else {"chapterReferenceMaxAgeHours": hours})}
    want = FLAGS + tail
    argv = build_cli_args(global_args(stored))
    assert argv[argv.index("--collapse-splits") + 1:][:len(want)] == want
    for opts in (tab_options(stored, {"multiSource": True}), sync_options(stored)):
        argv = build_search_args("q", opts)
        assert argv[argv.index("--collapse-splits") + 1:][:len(want)] == want


def test_options_that_came_back_from_the_renderer_are_read_as_they_are():
    assert R.chapter_flags({"collapseSplits": True, "chapterReference": ""}) == []
    assert R.chapter_flags({"collapseSplits": True, "chapterReference": ["mangadex"]}) == []
    assert R.chapter_flags({"collapseSplits": False, "chapterReference": "mangadex"}) == []


def test_the_novel_sources_are_their_own_switches():
    assert R.novel_flags({}) == [] and R.novel_flags(ON) == []
    assert R.novel_flags({"novelReference": {"ranobedb": True, "mangaupdates": True}}) == ["--novel-reference", "mangaupdates,ranobedb"]
    assert R.novel_flags({"novelReference": {"ranobedb": True, "atsumaru": True}}) == ["--novel-reference", "ranobedb"]
    # never part of a download
    assert not any("ovel" in k and "eference" in k for k in global_args({"novelReference": {"ranobedb": True}}))


META = {"site": "mangafire", "url": "https://x/1"}


def test_the_update_check_sends_the_series_folder_with_the_references():
    plain = U.list_argv(META, [], "en", True)
    assert plain == ["--list-chapters", "--verbose", "--site", "mangafire", "--collapse-splits", "https://x/1"]
    assert U.list_argv(META, [], "en", True, "D:/lib/S", []) == plain
    assert U.list_argv(META, [], "en", True, "D:/lib/S", FLAGS) == [
        "--list-chapters", "--verbose", "--site", "mangafire", "--collapse-splits", "--series-dir", "D:/lib/S", *FLAGS, "https://x/1"]
    assert "--series-dir" in U.list_argv(META, ["--with-volumes"], None, True, "D:/lib/S", FLAGS)
    # not where the engine would not read them: collapse off, volumes, another language, no folder
    for argv in (U.list_argv(META, [], "en", False, "D:/lib/S", FLAGS), U.list_argv(META, ["--download-volumes"], "en", True, "D:/lib/S", FLAGS),
                 U.list_argv(META, [], "fr", True, "D:/lib/S", FLAGS), U.list_argv(META, [], "en", True, None, FLAGS)):
        assert "--chapter-reference" not in argv and "--series-dir" not in argv


def test_a_listing_with_references_gets_the_longer_limit(tmp_path):
    import json
    (tmp_path / U.LEDGER).write_text(json.dumps({"title": "S", **META, "chapters_downloaded": ["1"]}), encoding="utf-8")
    assert "timeoutMs" not in U.prepare(str(tmp_path), collapse_splits=True)
    got = U.prepare(str(tmp_path), collapse_splits=True, reference_flags=FLAGS)
    assert got["timeoutMs"] == U.REFERENCE_LIST_TIMEOUT_MS > U.LIST_TIMEOUT_MS
    assert got["runs"][0][1][-4:] == [str(tmp_path), *FLAGS, "https://x/1"]
