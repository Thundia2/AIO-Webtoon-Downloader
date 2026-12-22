"""novels/choose.py: what a typed --chapters means. The lists are made up after real ones:
a count that starts again in every volume or part, one from chapter 0, gaps, interludes."""
from __future__ import annotations

import pytest

from novels.choose import Unclear, choose, extent, number, tokens


def rows(*labels, volumes=False):
    return [{"label": n, "volume": n if volumes else ""} for n in labels]


PLAIN = rows(*(f"Chapter {n}" for n in range(1, 6)))
ZERO = rows("Chapter 0", "Chapter 1: Lamp", "Chapter 2", "Interlude", "Chapter 3", "Chapter 3.5", "Chapter 4", "Epilogue")
AGAIN = rows("Volume 1 Prologue", "Volume 1 Chapter 1", "Volume 1 Chapter 2", "Volume 2 Chapter 1", "Volume 2 Chapter 2", "Volume 2 Chapter 3")
BOOKWORM = rows("Part 4: Founder of the Committee Volume 6", "Part 4: Founder of the Committee Volume 7", "Part 5: Avatar of a Goddess Volume 6", volumes=True)
CLASSROOM = rows("Volume 5", "Volume 6", "Year 2 Volume 5", "Year 2 Volume 6", volumes=True)
GAPS = rows("Volume 2: Run", "Volume 4.5", "Volume 6: Dusk", "Alter.1: The Reaper", "Volume 7", volumes=True)


@pytest.mark.parametrize("listed, spec, want", [
    (PLAIN, "all", [0, 1, 2, 3, 4]), (PLAIN, "", [0, 1, 2, 3, 4]), (PLAIN, "2", [1]), (PLAIN, "2-3, 5", [1, 2, 4]),
    (PLAIN, "4-", [3, 4]), (PLAIN, "-2", [3, 4]), (PLAIN, "1-99", [0, 1, 2, 3, 4]), (PLAIN, "0", []), (PLAIN, "9", []),
    (PLAIN, "3-2", []), (PLAIN, "-0", []), (PLAIN, "1.0 - 2.0", [0, 1]), (PLAIN, "9-", []),
    (ZERO, "0", [0]), (ZERO, "3", [4]), (ZERO, "3.5", [5]),
    (ZERO, "2-3", [2, 3, 4]),                # what stands between comes along
    (ZERO, "1-2", [1, 2]), (ZERO, "4", [6]), (ZERO, "3-", [4, 5, 6, 7]), (ZERO, "1-4", [1, 2, 3, 4, 5, 6]),
    (ZERO, "interlude", [3]), (ZERO, "ch. 1", [1]), (ZERO, "LAMP", [1]), (ZERO, "interlude - chapter 4", [3, 4, 5, 6]),
    (ZERO, "interlude -", [3, 4, 5, 6, 7]),
    (AGAIN, "3", [5]), (AGAIN, "vol 1 ch 2", [2]), (AGAIN, "volume 2 chapter 1 - 3", [3, 4, 5]), (AGAIN, "volume 2 chapter 2-", [4, 5]),
    (BOOKWORM, "7", [1]), (BOOKWORM, "part 5 volume 6", [2]), (BOOKWORM, "Part 4 Vol. 06", [0]), (BOOKWORM, "avatar of a goddess", [2]),
    (CLASSROOM, "volume 6", [1]), (CLASSROOM, "year 2 volume 6", [3]), (CLASSROOM, "volume 5 - volume 6", [0, 1]),
    (GAPS, "6", [2]), (GAPS, "1-4", [0]), (GAPS, "4.5,7-", [1, 4]), (GAPS, "6-7", [2, 3, 4]), (GAPS, "volume 6", [2]), (GAPS, "alter 1", [3]),
    (rows("So, a Lamp", "So, What?"), "so, what?", [1]), (rows("Chapter 1 -First part-", "Chapter 2"), "chapter 1 -first part-", [0]),
])
def test_what_is_chosen(listed, spec, want):
    assert choose(spec, listed)[0] == want


@pytest.mark.parametrize("listed, spec, says", [
    (AGAIN, "1", ["Volume 1 Chapter 1", "Volume 2 Chapter 1"]), (AGAIN, "1-3", ["Volume 1 Chapter 1", "in \"1-3\""]),
    (AGAIN, "volume 1", ["Volume 1 Prologue", "Volume 1 Chapter 2"]), (AGAIN, "chapter 2", ["Volume 1 Chapter 2", "Volume 2 Chapter 2"]),
    (BOOKWORM, "6", ["Founder", "Avatar", "volumes"]), (CLASSROOM, "6", ["Year 2 Volume 6"]),
    (rows("First Blood", "3000 Years Later"), "3", ["no numbers"]), (PLAIN, "chapter 9", ["called \"chapter 9\""]), (PLAIN, "1-2-3", ["cannot be read"]),
    (CLASSROOM, "year 2 volume 6 - volume 5", ["before"]), (rows("Interlude", "Interlude"), "interlude", ["choose in the app"]),
    (rows(*(f"Volume {n} Chapter 1" for n in range(30))), "1", ["and 20 more"]),
])
def test_what_fits_several_or_none_is_never_guessed(listed, spec, says):
    with pytest.raises(Unclear) as e:
        choose(spec, listed)
    assert all(x in str(e.value) for x in says), e.value


def within(*pairs):
    return [{"label": label, "volume": "", **({"within": v} if v else {})} for v, label in pairs]


# 0 a prologue, 1-2 volume 1, 3-5 volume 2, 6 between volumes, 7-8 volume 3, 9 not in a volume yet
INSIDE = within(("", "Prologue"), ("Volume 1", "Chapter 1"), ("Volume 1", "Chapter 2: Lamp"),
                ("Volume 2: Dusk", "Chapter 1"), ("Volume 2: Dusk", "Chapter 2"), ("Volume 2: Dusk", "Afterword"),
                ("", "Side Story"), ("Volume 3", "Chapter 1"), ("Volume 3", "Volume 3 Chapter 2"), ("", "Chapter 41"))
RUNNING = within(*((f"Volume {1 + n // 10}", f"Chapter {n}") for n in range(1, 40)))  # chapters 10-19 are volume 2


@pytest.mark.parametrize("listed, spec, want", [
    (INSIDE, "2", [3, 4, 5]), (INSIDE, "volume 2", [3, 4, 5]), (INSIDE, "Vol. 02", [3, 4, 5]), (INSIDE, "dusk", [3, 4, 5]),
    (INSIDE, "volume 2 chapter 2", [4]), (INSIDE, "volume 1 chapter 2", [2]), (INSIDE, "volume 3 chapter 2", [8]),
    (INSIDE, "volume 2 chapter 9, 1", "called \"volume 2 chapter 9\""), (INSIDE, "lamp", [2]), (INSIDE, "afterword", [5]), (INSIDE, "prologue", [0]),
    (INSIDE, "volume 1 - volume 2", [1, 2, 3, 4, 5]), (INSIDE, "volume 2 - volume 3", [3, 4, 5, 6, 7, 8]),
    (INSIDE, "1-2", [1, 2, 3, 4, 5]), (INSIDE, "2-3", [3, 4, 5, 6, 7, 8]), (INSIDE, "volume 2 - 3", [3, 4, 5, 6, 7, 8]),
    (INSIDE, "1,3", [1, 2, 7, 8]), (INSIDE, "3-", [7, 8, 9]), (INSIDE, "volume 2 chapter 2 - volume 3 chapter 1", [4, 5, 6, 7]),
    (INSIDE, "-1", [7, 8, 9]), (INSIDE, "-2", [3, 4, 5, 6, 7, 8, 9]), (INSIDE, "-9", list(range(1, 10))), (INSIDE, "41", []), (INSIDE, "chapter 41", [9]),
    (INSIDE, "all", list(range(10))), (INSIDE, "chapter 1", "Volume 2: Dusk Chapter 1"), (INSIDE, "volume 2 chapter 1 - 2", [3, 4]),
    (INSIDE, "vol 2 chapters 1-2, 1", [1, 2, 3, 4]), (INSIDE, "volume 2 chapter 1-7", "called \"volume 2 chapter 7\""),
    (INSIDE, "chapter -3", [7, 8, 9]), (INSIDE, "chapters -99", list(range(10))), (INSIDE, "chapter -0", []), (PLAIN, "chapter -2", [3, 4]),
    (INSIDE, "afterword - 3", "3 alone is a volume"),
    (RUNNING, "2", list(range(9, 19))), (RUNNING, "chapter 12", [11]), (RUNNING, "chapter 12 - chapter 14", [11, 12, 13]),
    (RUNNING, "chapter 12 - 14", [11, 12, 13]), (RUNNING, "4", list(range(29, 39))), (RUNNING, "9", []),
    (within(("Volume 1", "Chapter 1"), ("Year 2 Volume 1", "Chapter 1")), "1", "Year 2 Volume 1"),
    (within(("Volume 1", "Chapter 1"), ("Year 2 Volume 1", "Chapter 1")), "volume 1", [0]),
    (within(("Extras", "Extras"), ("Extras", "More")), "extras", [0, 1]),
    (within(("Dawn", "Chapter 1"), ("Dusk", "Chapter 1")), "1", "no numbers"),
    ([*rows("Volume 1", "Volume 2", volumes=True), *within(("Volume 3", "Chapter 1"), ("Volume 3", "Chapter 2"))], "2-3", [1, 2, 3]),
])
def test_a_number_is_the_volume_where_chapters_lie_in_volumes(listed, spec, want):
    if isinstance(want, str):
        with pytest.raises(Unclear) as e:
            choose(spec, listed)
        assert want in str(e.value)
    else:
        assert choose(spec, listed)[0] == want


def test_what_the_list_has_in_words():
    assert extent(INSIDE) == "the site has volumes 1 to 3" and extent(PLAIN) == "the site has chapters 1 to 5"
    assert extent(rows("Dawn", "Dusk", volumes=True)) == "the list has 2 volumes" and extent(within(("Dawn", "a"), ("Dawn", "b"))) == "the list has 2 chapters"


def test_what_the_site_lacks_is_told():
    assert choose("2, 9, 12-14", PLAIN) == ([1], ["9", "12-14"])


@pytest.mark.parametrize("name, n", [
    ("Chapter 12: 3 Lamps", 12), ("Volume 2 Chapter 3 \u2014 Ready", 3), ("Vol 1 Chapter 1.0: Welcome", 1), ("12. The Lamp", 12), ("12", 12),
    ("3000 Years Later", None), ("Volume 24 epilogue", None), ("Prologue", None), ("\uff23hapter 7", 7)])
def test_the_number_in_a_chapters_name(name, n):
    assert number({"label": name, "volume": ""}) == n


def test_names_are_compared_without_spelling():
    assert tokens("Vol. 06: Academy\u2019s So-Called") == tokens("volume 6 academys so called")
