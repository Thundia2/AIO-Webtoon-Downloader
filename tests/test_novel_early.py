"""Books written while a run still fetches (novels/run.py _EARLY, _early): a stopped run
leaves the books it had, and all that is counted at the end counts them too.
"""
from __future__ import annotations

import os
import re
import shutil
import zipfile

import pytest

import novels.run as novel_run
from aio_core import resumable
from novels import locks
from novels.sources import LIGHT, SourceError
from tests.test_novel_run import TITLE, URL, chapters, env, kill_at  # noqa: F401 - fixture
from tests.test_novel_within import Grow, held, vol
from tests.test_volume_pipeline import aio  # noqa: F401 - fixture

VOLUMES = ["Volume 1", "Volume 2", "Volume 3", "Volume 4"]


@pytest.fixture(autouse=True)
def at_once(monkeypatch):
    monkeypatch.setattr(novel_run, "_EARLY_REST", 0)


@pytest.fixture
def light(env):  # noqa: F811
    env.src.form, env.src.lists["g1"] = LIGHT, list(VOLUMES)
    return env


def saved(env):  # noqa: F811
    return [os.path.basename(e["path"]) for e in env.events if e["kind"] == "file_saved"]


def result(env):  # noqa: F811
    return next(e for e in env.events if e["kind"] == "novel_result")


def test_a_stopped_run_leaves_the_volumes_it_had(light):
    kill_at(light, "Volume 3")
    assert light.books() == [vol(1), vol(2)] == saved(light)
    (row,) = resumable.scan(str(light.tmp))
    assert row["cachedChapters"] == 0, "what a book has is no longer waiting"
    assert (row["rows"], row["form"], row["files"]["group"]) == ("volumes", LIGHT, "volume")
    before = {b: (light.folder / b).stat().st_mtime_ns for b in light.books()}
    light.run("--restore-parameters")
    assert light.src.asked == VOLUMES[2:] and light.books() == [vol(n) for n in (1, 2, 3, 4)] and light.tmps() == []
    assert {b: (light.folder / b).stat().st_mtime_ns for b in before} == before, "a finished book is not written again"


def test_one_book_per_chapter_is_there_after_each_chapter(env):  # noqa: F811
    kill_at(env, "Chapter 3", "--komikku")
    assert len(env.books()) == 2 and (env.folder / "ComicInfo.xml").exists() and (env.folder / "cover.jpg").exists()
    env.run("--restore-parameters")
    assert env.src.asked == chapters(3, 4, 5) and len(env.books()) == 5 and env.tmps() == []


def test_the_summary_counts_the_books_written_on_the_way(light):
    light.run()
    assert result(light)["saved"] == 4 and result(light)["waiting"] == 0 and len(saved(light)) == 4
    assert light.meta()["novel"]["units"] == 4


def test_the_books_are_those_of_a_run_that_writes_at_the_end(light, monkeypatch):
    """All but the revision number of a chapter, which counts the writes."""
    def plain(data):
        return re.sub(rb"(&quot;rev&quot;:|aio\.[0-9a-f]{16}\.)\d+", rb"\1N", data)

    def texts():
        out = {}
        for b in light.books():
            with zipfile.ZipFile(light.folder / b) as z:
                assert z.testzip() is None
                out[b] = {n: plain(z.read(n)) for n in z.namelist() if n.endswith((".xhtml", ".jpg"))}
        return out
    light.run()
    early = texts()
    monkeypatch.setattr(novel_run, "_EARLY", ())
    light.root = light.root.parent / "other"
    light.run()
    late = texts()
    diff = [(b, n, early[b].get(n), late[b].get(n)) for b in early for n in {*early[b], *late[b]} if early[b].get(n) != late[b].get(n)]
    assert len(early) == 4 and diff == []


def test_a_growing_book_waits_for_the_end(env):  # noqa: F811
    kill_at(env, "Chapter 4")
    assert env.books() == [] and resumable.scan(str(env.tmp))[0]["cachedChapters"] == 3


def test_a_volume_of_chapters_is_written_when_the_run_leaves_it(env):  # noqa: F811
    site = Grow(env)
    site.rows = [(sid, v, f"{v} {label}") for sid, v, label in site.rows if v]
    kill_at(env, "Volume 2 Chapter 2")
    assert held(env) == {vol(1): ["1.1", "1.2", "1.3"]}, "volume 2 has begun and waits"
    (row,) = resumable.scan(str(env.tmp))
    assert row["cachedChapters"] == 1 and row["rows"] == "within"
    env.run("--restore-parameters")
    assert held(env) == {vol(v): [f"{v}.{n}" for n in (1, 2, 3)] for v in (1, 2)} and len(env.src.asked) == 2


def test_what_an_earlier_run_left_is_saved_before_anything_is_fetched(light, monkeypatch):
    monkeypatch.setattr(novel_run, "_EARLY", ())
    kill_at(light, "Volume 3")
    assert light.books() == []
    monkeypatch.setattr(novel_run, "_EARLY", ("chapter", "volume"))
    kill_at(light, "Volume 3", "--restore-parameters")
    assert light.books() == [vol(1), vol(2)]


def test_a_volume_that_fails_does_not_hold_the_others_back(light):
    light.src.fail = {"Volume 2": SourceError("HTTP 500")}
    kill_at(light, "Volume 4")
    assert light.books() == [vol(1), vol(3)]
    light.src.fail = {}
    light.run("--restore-parameters")
    assert light.src.asked == ["Volume 4", "Volume 2"] and len(light.books()) == 4


def test_books_in_use_are_written_later_and_nothing_is_lost(light, monkeypatch, capsys):
    real, turns = locks.book_lock, []

    def busy(folder, timeout=120.0):
        if timeout == novel_run._EARLY_WAIT:
            turns.append(folder)
            raise locks.Locked("the books are in use")
        return real(folder, timeout)
    monkeypatch.setattr(locks, "book_lock", busy)
    light.run()
    assert len(turns) == 3 and "written later" in capsys.readouterr().out
    assert len(light.books()) == 4 and result(light)["saved"] == 4 and light.tmps() == []


def test_the_writes_do_not_outweigh_the_downloads(light, monkeypatch):
    """A folder of thousands of books takes long to look through."""
    clock = [0.0]
    monkeypatch.setattr(novel_run, "_EARLY_REST", 3)
    monkeypatch.setattr(novel_run.time, "monotonic", lambda: clock[0])
    light.src.lists["g1"] = [f"Volume {n}" for n in range(1, 13)]
    real, writes = novel_run.Run._settle, []

    def slow(self, *a, **kw):
        clock[0] += 10
        writes.append(kw)
        return real(self, *a, **kw)
    monkeypatch.setattr(novel_run.Run, "_settle", slow)
    light.src.hook = lambda row: clock.__setitem__(0, clock[0] + 10)
    light.run()
    assert len(writes) == 5, "after volumes 1, 4, 7 and 10, and at the end"
    assert len(light.books()) == 12


def test_rearranging_waits_for_the_end(env):  # noqa: F811
    """A longer version is compared with the text in the old files."""
    env.run("--chapters", "1-2")
    kill_at(env, "Chapter 5", "--regroup", "--komikku")
    assert env.books() == [f"{TITLE}.epub"]
    env.run("--restore-parameters")
    assert len(env.books()) == 5 and f"{TITLE}.epub" not in env.books()


def test_a_resume_gets_books_again_whose_folder_was_deleted_meanwhile(light):
    kill_at(light, "Volume 3")
    shutil.rmtree(light.folder)
    light.run("--restore-parameters")
    assert light.src.asked == VOLUMES and len(light.books()) == 4 and light.tmps() == []
