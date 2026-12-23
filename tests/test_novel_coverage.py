"""novels/coverage.py: which chapters each site has, on a common scale; and what of it is said."""
from __future__ import annotations

import time

import pytest

from novels import coverage as C
from novels.sources import Edition, Page, Source


def lst(site, *labels, volumes=(), locked=(), **kw):
    rows = [[f"Volume {v}", str(v), "", "open"] for v in volumes]
    return C.Listed(site, f"https://{site}.test/n", site.upper(), rows=rows + [[x, "", "", "locked" if n in locked else "open"] for n, x in enumerate(labels)], **kw)


def named(numbers, first=1, form="Chapter {n}: {name}"):
    """Chapters called "Lamp 1".. in story order; `numbers`: story place -> the site's number."""
    return [form.format(n=numbers(k), name=f"The lamp of night {'abcdefghijklmnopqrstuvwxyz'[k % 26]}{'abcdefghijklmnopqrstuvwxyz'[k // 26]}") for k in range(first, first + 40)]


def has(scale, site):
    s = next(s for s in scale["strips"] if s["site"] == site)
    return [x for a, b in s["runs"] for x in scale["scale"][a:b + 1]], s


@pytest.mark.parametrize("label, book, number, last, name", [
    ("Chapter 12: The Moth", None, 12, None, "moth"),
    ("Chapter 1168 - 1168: The Moth", None, 1168, None, "moth"),
    ("Book 2: Chapter 5: Rain", 2, 5, None, "rain"),
    ("Volume 7, Chapter 3 - Rain", 7, 3, None, "rain"),
    ("Chapter 387Book 2: : Rain Falls", 2, 387, None, "rain falls"),
    ("1237 Book 2: Chapter 434: Rain", 2, 434, None, "rain"),
    ("Shadow Slave C1137 The Rain", None, 1137, None, "the rain"),
    ("The Lord of Moths Book 2: Chapter 204: Rain", 2, 204, None, "rain"),
    ("Chapter: 2232 Cold Front", None, 2232, None, "cold front"),
    ("Season 1 Chapter 5", 1, 5, None, ""),
    ("Chapters 10-12: The Fall", None, 10, 12, "the fall"),
    ("Chapter 5-1: Rain", None, 5, None, "1 rain"),
    ("Side Story Chapter 36 - Star", None, None, None, "star"),
    ("Chapter 1026-1031", None, 1026, 1031, ""),
    ("Chapter 896.897", None, 896, 897, ""),
    ("Chapter 12.5", None, 12.5, None, ""),
])
def test_a_label(label, book, number, last, name):
    r = C.parse(label)
    assert (r.book, r.number, r.last) == (book, number, last)
    assert name in r.name


def test_a_wide_span_is_not_a_run_of_chapters():
    assert C.parse("Book 15 - Chapter 42 – 108").last is None
    assert C.parse("Volume 24 Chapter 2 — 34 Years Old").last is None


def test_names_place_a_list_that_counts_from_zero():
    [scale] = C.compare([lst("a", *named(lambda k: k)), lst("b", *named(lambda k: k - 1)[:30])])
    got, s = has(scale, "b")
    assert got == [str(n) for n in range(1, 31)] and s["basis"] == "names" and s["counts"] == [["0", -1.0]]


def test_a_shift_may_change_on_the_way():
    # b counts an author's note after the 20th chapter
    [scale] = C.compare([lst("a", *named(lambda k: k)), lst("b", *named(lambda k: k + (k > 20)))])
    got, s = has(scale, "b")
    assert got == [str(n) for n in range(1, 41)] and s["counts"] == [["1", 0.0], ["22", 1.0]]


def test_books_against_numbers_that_run_through():
    by_book = [x for b in range(4) for x in named(lambda k, b=b: k - 10 * b, form=f"Book {b + 1}: Chapter {{n}}: {{name}}")[10 * b:10 * b + 10]]
    [scale] = C.compare([lst("a", *by_book), lst("b", *named(lambda k: k)[:35])])
    assert scale["by_book"] and scale["scale"][0] == "1:1" and scale["scale"][-1] == "4:10"
    got, s = has(scale, "b")
    assert len(got) == 35 and s["counts"] == "through"


def test_a_shorter_list_between_two_long_ones_hides_nothing():
    rows = named(lambda k: k)
    [scale] = C.compare([lst("a", *rows[:39]), lst("b", *(f"{n} {x}" for n, x in enumerate(rows[:10], 101))), lst("c", *rows[:9], "Chapter 10: Another", *rows[10:])])
    assert [s.get("unplaced") for s in scale["strips"]] == [None] * 3


def test_without_names_equal_numbers_count_and_that_is_said():
    a, b = lst("a", *(f"Chapter {n}" for n in range(1, 31))), lst("b", *(f"Chapter {n}" for n in range(1, 21)))
    [scale] = C.compare([a, b])
    got, s = has(scale, "b")
    assert len(got) == 20 and s["basis"] == "numbers" and "copy_of" not in s, "bare numbers are no copy"


def test_a_light_and_a_web_novel_are_not_lined_up_by_numbers():
    a, b = (lst(x, *(f"Chapter {n}" for n in range(1, 31)), lane=lane) for x, lane in (("a", "ln"), ("b", "wn")))
    assert len(C.compare([a, b])) == 2


def test_volumes_and_chapters_are_apart_and_locked_is_not_there():
    scales = C.compare([lst("a", volumes=(1, 2, 3)), lst("b", "Chapter 1", "Chapter 2", "Chapter 3", locked=(2,))])
    assert [s["kind"] for s in scales] == ["volumes", "chapters"]
    got, s = has(scales[1], "b")
    assert got == ["1", "2"] and s["locked"] == [[2, 2]]


def test_a_copy_is_named_and_labels_are_unique():
    a, b = lst("a", *named(lambda k: k)), lst("b", *named(lambda k: k))
    [scale] = C.compare([a, b])
    assert has(scale, "b")[1]["copy_of"] == "A" and "copy_of" not in has(scale, "a")[1]
    assert len(set(scale["scale"])) == len(scale["scale"])


def test_a_note_every_few_chapters_moves_no_chapter():
    rows = named(lambda k: k)
    noted = [x for n in range(0, 40, 4) for x in (*named(lambda k, n=n: k + n // 4)[n:n + 4], f"Chapter {n + n // 4 + 5}: Note {n}")]
    [scale] = C.compare([lst("a", *rows), lst("b", *noted)])
    assert len(scale["scale"]) == 50 and next(s for s in scale["strips"] if s["site"] == "a")["basis"] == "names"
    assert "10" not in has(scale, "a")[0] and "50" not in has(scale, "a")[0], "the notes are what a has not"


def test_side_stories_that_only_one_site_numbers():
    rows = named(lambda k: k)
    [scale] = C.compare([lst("a", *rows), lst("b", *rows[:30], *(x.split(": ")[1] for x in rows[30:]), "Side Story Chapter 5: Tea")])
    got, s = has(scale, "b")
    assert len(got) == 40 and s["extra_names"] == ["Side Story Chapter 5: Tea"]


def test_a_list_without_any_number_is_placed_by_its_names_or_is_on_no_scale():
    rows = named(lambda k: k)
    [scale] = C.compare([lst("a", *rows), lst("b", *(x.split(": ")[1] for x in rows[:20])), lst("c", "Rain", "Snow", "Hail")])
    assert [s["site"] for s in scale["strips"]] == ["a", "b"] and len(has(scale, "b")[0]) == 20


def test_books_that_begin_with_a_prologue():
    rows = [f"Chapter {n}: {'Prologue' if n == 1 else f'Rain {b} {n}'}" for b in range(4) for n in range(1, 11)]
    [scale] = C.compare([lst("a", *rows)])
    assert scale["by_book"] and len(scale["scale"]) == 40


def test_parts_of_a_chapter_are_no_span():
    [scale] = C.compare([lst("a", *(f"Chapter {n}" for n in range(1, 9))), lst("b", "Chapter 1-1", "Chapter 1-2", "Chapter 1-3", *(f"Chapter {n}" for n in range(4, 9)))])
    assert has(scale, "b")[0] == ["1", "4", "5", "6", "7", "8"]


def test_an_omnibus_is_its_volumes():
    x = lst("b")
    x.rows = [[v, v, "", "open"] for v in ("Volume 1-3", "Volumes 10 – 12")]
    [scale] = C.compare([lst("a", volumes=range(1, 13)), x])
    assert has(scale, "b")[0] == ["1", "2", "3", "10", "11", "12"]


def test_nothing_to_compare():
    assert C.compare([]) == [] and C.compare([lst("a")]) == []


# -- reading --------------------------------------------------------------------------------

class Site(Source):
    def __init__(self, site, slow=0.0, error=None):
        self.site, self.slow, self.error, self.read = site, slow, error, 0

    def series(self, url, net):
        self.read += 1
        time.sleep(self.slow)
        if self.error:
            raise self.error
        return type("S", (), {"editions": [Edition("e", "Team", 2)]})()

    def vet(self, s, edition, net):
        pass

    def units(self, s, edition, net):
        return [{"label": f"Chapter {n}", "volume": "", "within": "", "state": "open"} for n in (1, 2)]


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr("works.store.cache_root", lambda: str(tmp_path))


def read(*sites, seconds=5.0):
    return C.read([{"site": s.site, "url": f"https://{s.site}.test/n", "label": s.site.upper()} for s in sites],
                  {s.site: (s, lambda: None) for s in sites}, seconds, lambda site, e: {"site": site, "error": type(e).__name__})


def test_a_site_that_hangs_or_fails_loses_only_itself():
    began = time.monotonic()
    lists, unread = read(Site("a"), Site("slow", slow=5), Site("bad", error=ValueError("x")), seconds=0.8)
    assert time.monotonic() - began < 3
    assert [x.site for x in lists] == ["a"] and unread == [{"site": "slow", "error": "TimeoutError"}, {"site": "bad", "error": "ValueError"}]


def test_a_list_is_read_once_in_fifteen_minutes(monkeypatch):
    a = Site("a")
    first, _ = read(a)
    second, _ = read(a)
    assert a.read == 1 and first == second and first[0].label == "A"
    assert C.CHAPTER_LISTS_S == 15 * 60
    monkeypatch.setattr(C, "CHAPTER_LISTS_S", 0)
    read(a)
    assert a.read == 2
