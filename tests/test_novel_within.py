"""A volume that grows by chapters: rows with `within` (novels/sources/__init__.py units).
Which book a chapter goes into and stays in when the site changes the volumes, the layouts,
--chapters, and what every place calls the things it counts. Through the real main() with
the fake site of test_novel_run.py. Which rows a --chapters means: test_novel_choose.py; the
app's words: test_novel_ui_twin.py.
"""
from __future__ import annotations

import json
import re
import zipfile

import pytest

from aio_core.library import update_check
from novels.sources import LIGHT
from novels.store import INDEX
from tests.test_novel_job import LOCAL, hold, look, no_site, order
from tests.test_novel_run import env  # noqa: F401 - fixture
from tests.test_volume_pipeline import TITLE, aio  # noqa: F401 - fixture

OTHER = f"{TITLE} - Other chapters.epub"


def vol(n):
    return f"{TITLE} - Volume {n:02d}.epub"


class Grow:
    """The site's list: (id, volume or "", label, "locked"?). The count starts again in every volume."""

    def __init__(self, env):  # noqa: F811
        self.rows = [("p", "", "Prologue"), *((f"{v}.{n}", f"Volume {v}", f"Chapter {n}") for v in (1, 2) for n in (1, 2, 3))]
        env.src.form = LIGHT
        env.src.lists = {"g1": ["x"]}
        env.src.units = lambda *a: [{"sid": sid, "label": label, "volume": "", "state": "".join(lock) or "open",
                                     **({"within": v} if v else {})} for sid, v, label, *lock in self.rows]

    def add(self, v, *ns):
        self.rows += [(f"{v}.{n}", f"Volume {v}", f"Chapter {n}") for n in ns]

    def call(self, old, new):
        self.rows = [(sid, new if v == old else v, *rest) for sid, v, *rest in self.rows]


@pytest.fixture
def site(env):  # noqa: F811
    return Grow(env)


def held(env):  # noqa: F811
    """book -> the ids in it, in its order"""
    out = {}
    for name in env.books():
        with zipfile.ZipFile(env.folder / name) as z:
            assert z.testzip() is None
            out[name] = [u["rec"]["info"]["sid"] for u in json.loads(z.read("META-INF/aio-novel.json"))["units"]]
    return out


def stamps(env):  # noqa: F811
    return {name: ((env.folder / name).stat().st_mtime_ns, (env.folder / name).stat().st_size) for name in env.books()}


def member(env, name, pattern):  # noqa: F811
    with zipfile.ZipFile(env.folder / name) as z:
        return next(z.read(n).decode("utf-8") for n in z.namelist() if re.search(pattern, n))


def edit(env, name, sid, old, new):  # noqa: F811
    """What an EPUB editor does to one chapter."""
    path = env.folder / name
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist()}
        page = next(u["file"] for u in json.loads(parts["META-INF/aio-novel.json"])["units"] if u["rec"]["info"]["sid"] == sid)
    assert old.encode() in parts[page]
    parts[page] = parts[page].replace(old.encode(), new.encode())
    with zipfile.ZipFile(path, "w") as z:
        for n, data in parts.items():
            z.writestr(n, data, zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)


def mine(env, name):  # noqa: F811
    with zipfile.ZipFile(env.folder / name) as z:
        return sum(b"MY OWN WORDS" in z.read(n) for n in z.namelist())


THREE = {OTHER: ["p"], vol(1): ["1.1", "1.2", "1.3"], vol(2): ["2.1", "2.2", "2.3"]}


# -- a book grows ------------------------------------------------------------------------

def test_a_new_chapter_goes_into_the_book_of_its_volume_and_touches_nothing_else(env, site, capsys):  # noqa: F811
    env.run()
    assert held(env) == THREE and env.tmps() == []
    edit(env, vol(2), "2.1", "long enough", "MY OWN WORDS")
    before = stamps(env)
    site.add(2, 4)
    site.add(3, 1)
    env.run()
    assert len(env.src.asked) == 2, "only what is new is fetched"
    assert held(env) == {**THREE, vol(2): ["2.1", "2.2", "2.3", "2.4"], vol(3): ["3.1"]}
    after = stamps(env)
    assert {n for n in before if before[n] != after[n]} == {vol(2)}
    assert mine(env, vol(2)) == 1
    novel = env.meta()["novel"]
    assert novel["asks"] == [] and not (env.folder / "Kept copies").exists(), "nothing is asked, nothing is put aside"
    assert (novel["units"], novel["rows"], novel["form"], novel["files"]["group"]) == (9, "within", LIGHT, "volume")
    capsys.readouterr()
    env.run()
    assert env.src.asked == [] and stamps(env) == after and "No chapters selected" in capsys.readouterr().out


def test_a_chapter_put_in_before_others_takes_its_place(env, site):  # noqa: F811
    env.run()
    site.rows.insert(2, ("1.15", "Volume 1", "Chapter 1.5"))
    env.run()
    assert held(env) == {**THREE, vol(1): ["1.1", "1.15", "1.2", "1.3"]}


def test_a_book_names_only_its_own_missing_chapters(env, site):  # noqa: F811
    """Prologue and side story share a book; all volumes lie between them."""
    site.rows += [("s", "", "Side Story")]
    site.rows[2] = (*site.rows[2], "locked")
    env.run()
    assert held(env) == {OTHER: ["p", "s"], vol(1): ["1.1", "1.3"], vol(2): ["2.1", "2.2", "2.3"]}
    assert "Chapter 2: locked on the site" in member(env, vol(1), "/gap-")
    with zipfile.ZipFile(env.folder / OTHER) as z:
        assert not [n for n in z.namelist() if "/gap-" in n]


# -- the site changes its volumes ------------------------------------------------------------

def test_a_renamed_volume_keeps_its_book_and_goes_on_growing_there(env, site):  # noqa: F811
    env.run()
    before = stamps(env)
    site.call("Volume 2", "Volume 2: Dusk")
    env.run()
    assert stamps(env) == before and env.src.asked == []
    site.rows.append(("2.4", "Volume 2: Dusk", "Chapter 4"))
    env.run()
    assert held(env) == {**THREE, vol(2): ["2.1", "2.2", "2.3", "2.4"]}


def test_volumes_that_are_counted_anew_stay_apart(env, site):  # noqa: F811
    """Yesterday's volume 1 is volume 2 today: the new first one is another book."""
    env.run()
    site.call("Volume 2", "Volume 3")
    site.call("Volume 1", "Volume 2")
    site.rows[1:1] = [("0.1", "Volume 1", "Chapter 1"), ("0.2", "Volume 1", "Chapter 2")]
    for new in ((), ("0.3", "Volume 1", "Chapter 3")):  # and once more, when that book is known
        site.rows[3:3] = [new] if new else []
        site.rows.append((f"2.{9 + len(new)}", "Volume 3", "Chapter 9"))
        env.run()
    first = f"{TITLE} - Volume 01 (2).epub"
    assert held(env) == {**THREE, first: ["0.1", "0.2", "0.3"], vol(2): ["2.1", "2.2", "2.3", "2.9", "2.12"]}


def test_a_chapter_that_moves_to_a_new_volume_does_not_take_its_book_along(env, site):  # noqa: F811
    env.run()
    site.rows[-1] = ("2.3", "Volume 3", "Chapter 1")
    site.add(3, 2, 3)
    env.run()
    assert held(env) == {**THREE, vol(3): ["3.2", "3.3"]}


def test_chapters_without_a_volume_wait_in_one_book_until_the_site_names_it(env, site):  # noqa: F811
    site.rows += [("3.1", "", "Chapter 1"), ("3.2", "", "Chapter 2")]
    env.run()
    assert held(env) == {**THREE, OTHER: ["p", "3.1", "3.2"]}
    edit(env, OTHER, "3.1", "long enough", "MY OWN WORDS")
    site.rows[-2:] = [("3.1", "Volume 3", "Chapter 1"), ("3.2", "Volume 3", "Chapter 2")]
    site.add(3, 3)
    env.run()
    assert len(env.src.asked) == 1 and held(env) == {**THREE, vol(3): ["3.1", "3.2", "3.3"]}
    assert mine(env, vol(3)) == 1 and not (env.folder / "Kept copies").exists()


def test_a_volume_whose_header_goes_keeps_its_chapters(env, site):  # noqa: F811
    env.run()
    before = stamps(env)
    site.call("Volume 2", "")
    env.run()
    assert stamps(env) == before


def test_a_whole_volume_and_chapters_of_one_name_are_two_books(env, site):  # noqa: F811
    real = env.src.units
    env.src.units = lambda *a: [{"sid": "w", "label": "Volume 1", "volume": "Volume 1", "state": "open"}, *real(*a)]
    env.run()
    assert held(env) == {OTHER: ["p"], vol(1): ["w"], f"{TITLE} - Volume 01 (2).epub": ["1.1", "1.2", "1.3"], vol(2): ["2.1", "2.2", "2.3"]}
    site.add(1, 4)
    env.run()
    assert held(env)[f"{TITLE} - Volume 01 (2).epub"] == ["1.1", "1.2", "1.3", "1.4"] and env.src.asked == ["Chapter 4"]


# -- how it is cut into files ------------------------------------------------------------------

SINGLE = ["Prologue", *(f"Volume {v} Chapter {n}" for v in (1, 2) for n in (1, 2, 3))]


def names(env, folder=""):  # noqa: F811
    return [re.sub(r"^\d+ ", "", b.removeprefix(folder).removesuffix(".epub")) for b in env.books() if b.startswith(folder) and ("/" in b) == bool(folder)]


@pytest.mark.parametrize("argv", [["--komikku"], [order(layout={"group": "chapter"})], [order(default_layout={"group": "chapter", "keep": True})]])
def test_single_chapters(env, site, argv):  # noqa: F811
    env.run(*argv)
    assert names(env) == SINGLE, "\"Chapter 1\" alone would stand there twice"
    assert f"{TITLE} - Volume 1 Chapter 1" in member(env, env.books()[1], r"\.opf$")


@pytest.mark.parametrize("argv", [["--keep-chapters"], [order(layout={"group": "volume", "keep": True})],
                                  [order(default_layout={"group": "book", "keep": True})], [order(default_layout={"group": "split", "split": ["ch", 2], "keep": True})]])
def test_a_book_per_volume_and_a_file_per_chapter(env, site, argv):  # noqa: F811
    env.run(*argv)
    assert names(env, "Chapters/") == SINGLE and {k: v for k, v in held(env).items() if "/" not in k} == THREE
    assert env.meta()["novel"]["files"] == {"group": "volume", "split": None, "keep": True}
    site.add(2, 4)
    env.run()
    assert names(env, "Chapters/") == [*SINGLE, "Volume 2 Chapter 4"] and held(env)[vol(2)][-1] == "2.4"


def test_rearranging_works_without_the_site(env, site, capsys):  # noqa: F811
    env.run()
    no_site(env)
    env.run(order(**LOCAL, layout={"group": "chapter"}))
    assert names(env) == SINGLE and env.meta()["novel"]["rows"] == "within"
    env.run(order(**LOCAL, layout={"group": "book"}))
    assert held(env) == THREE and "one book per volume" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [[order(layout={"group": "chapter"})], [order(layout={"group": "book", "keep": True})]])
def test_whole_volumes_stay_a_book_each_whatever_is_chosen(env, argv):  # noqa: F811
    env.src.form, env.src.lists["g1"] = LIGHT, ["Volume 1", "Volume 2"]
    env.run(*argv)
    assert env.books() == [vol(1), vol(2)] and env.meta()["novel"]["files"] == {"group": "volume", "split": None, "keep": False}
    assert env.meta()["novel"]["rows"] == "volumes"


# -- which chapters -----------------------------------------------------------------------------

@pytest.mark.parametrize("spec, want", [("2", {vol(2): THREE[vol(2)]}), ("volume 2 chapter 3", {vol(2): ["2.3"]}), ("volume 1 - volume 2", {**THREE, OTHER: None}),
                                        ("prologue", {OTHER: ["p"]}), ("-1", {vol(2): THREE[vol(2)]})])
def test_the_typed_chapters(env, site, spec, want):  # noqa: F811
    env.run("--chapters", spec)
    assert held(env) == {k: v for k, v in want.items() if v}


def test_what_fits_several_names_them_with_their_volumes(env, site):  # noqa: F811
    said = env.stop("--chapters", "chapter 2")
    assert "Volume 1 Chapter 2" in said and "Volume 2 Chapter 2" in said and not env.root.exists()
    assert "the site has volumes 1 to 2" in env.stop("--chapters", "7")


def test_a_resume_finds_a_chosen_chapter_by_its_full_name(env, site):  # noqa: F811
    """With new ids, "Chapter 2" alone would be either volume's."""
    def stop(row):
        raise KeyboardInterrupt
    env.src.hook = stop
    with pytest.raises(KeyboardInterrupt):
        env.run("--chapters", "volume 2 chapter 2")
    env.src.hook = None
    site.rows = [(f"new{sid}", *rest) for sid, *rest in site.rows]
    env.run("--restore-parameters")
    assert held(env) == {vol(2): ["new2.2"]}


# -- the words ---------------------------------------------------------------------------------

def test_the_log_counts_chapters_and_says_how_far_each_volume_is(env, site, capsys):  # noqa: F811
    env.run()
    out = capsys.readouterr().out
    assert "Selected 7 of 7 chapters: Prologue ... Volume 2 Chapter 3." in out and "[3/7] Volume 1 Chapter 2" in out
    assert f"{vol(2)} (Volume 2, 3 chapters so far)" in out and f"{OTHER} (Other chapters, 1 chapter so far)" in out
    assert any(e["kind"] == "chapter_start" and e["label"] == "Volume 1 Chapter 1" for e in env.events)
    site.add(2, 4)
    env.run()
    out = capsys.readouterr().out
    assert f"{vol(2)} (Volume 2, 4 chapters so far)" in out and "Volume 1" not in out


def test_the_log_of_whole_volumes_counts_volumes(env, capsys):  # noqa: F811
    env.src.form, env.src.lists["g1"] = LIGHT, ["Volume 1", "Volume 2"]
    env.run()
    out = capsys.readouterr().out
    assert "Selected 2 of 2 volumes" in out and "so far" not in out


def test_the_list_and_the_check_say_what_the_rows_are(env, site, capsys):  # noqa: F811
    env.run("--chapters", "1")
    site.call("Volume 1", "Volume 1: Dawn")
    data = look(env, capsys)
    assert data["rows"] == "within" and data["units_total"] == 7
    assert data["units"][0].get("within") is None and data["units"][1]["within"] == "Volume 1", "the book it is in"
    assert (data["units"][4]["within"], data["units"][4]["is"]) == ("Volume 2", "new")
    result, _units = update_check.diff_novel(update_check.prepare(str(env.folder)), data)
    assert result["novel"]["rows"] == "within" and result["novel"]["new"] == 4
    assert result["novel"]["items"][1]["within"] == "Volume 2"


# -- what was there before ----------------------------------------------------------------------

@pytest.mark.parametrize("form, labels", [("unknown", ["Chapter 1", "Chapter 2"]), (LIGHT, ["Volume 1", "Volume 2"])])
def test_rows_without_the_field_are_stored_as_ever(env, form, labels):  # noqa: F811
    """One field more in a record is a new revision of it, and that rewrites every book."""
    env.src.form, env.src.lists["g1"] = form, labels
    env.run()
    index = json.loads((env.folder / INDEX).read_text("utf-8"))
    assert [u["info"] for u in index["units"].values()] == [
        {"sid": f"g1-{t}", "label": t, "volume": t if form == LIGHT else ""} for t in labels]
    before = stamps(env)
    real = env.src.units
    env.src.units = lambda *a: [{**r, "within": " "} for r in real(*a)]  # an empty one says nothing
    env.run()
    assert stamps(env) == before and json.loads((env.folder / INDEX).read_text("utf-8"))["units"] == index["units"]


def test_a_run_that_was_stopped_keeps_the_volumes_of_its_chapters(env, site):  # noqa: F811
    """The site renames a volume between the two runs; what waits is of the old name."""
    count = []

    def stop(row):
        count.append(row)
        if len(count) == 6:
            raise KeyboardInterrupt
    env.src.hook = stop
    with pytest.raises(KeyboardInterrupt):
        env.run()
    env.src.hook = None
    site.call("Volume 2", "Volume 2: Dusk")
    env.run()
    assert held(env) == THREE and len(env.src.asked) == 2


def test_an_open_book_of_one_volume_does_not_hold_up_the_others(env, site):  # noqa: F811
    env.run()
    let_go = hold(env, vol(1))
    site.add(1, 4)
    site.add(2, 4)
    env.run()
    assert any(e["kind"] == "pending_finish" and e["files"] == [vol(1)] for e in env.events) and held(env)[vol(2)][-1] == "2.4"
    let_go()
    no_site(env)
    env.run(order(**LOCAL))
    assert held(env)[vol(1)] == ["1.1", "1.2", "1.3", "1.4"]
