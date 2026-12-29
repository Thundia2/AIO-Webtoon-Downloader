"""What a novel's title says: which story it is, in which version, and which volume.

Read by novels/search.py (which hits are one row, how well a title fits) and by sources
of sites that sell a series volume by volume (volume_of). Vol.key is stored: it stands in
novelarchive.st links and is the base of those series' ids (novels/sources/novelarchive.py
_series_id), so a change to fold_title, split_title or volume_of must keep old keys
findable. row_name is for single chapters. Pure functions; imports nothing of the project. The patterns are those of real titles: tests/test_novel_titles.py
has every one that was met.

The version is part of the comparable title, because the texts differ: a light novel
"(ln)", its web novel "(wn)", a fan's work "(fan)". A mark for a machine translation is
not: it is the same story, and Hit.ai says the rest.
"""
from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple, Optional, Tuple

_MTL = re.compile(r"^\W*mtl\b[\s\]):\u2013-]*", re.I)
# In this order: "(Light Novel fan fiction)" is fan work. A bare "Light Novel" counts only at
# the end; "(Volume)" is how atsu.moe marks the entries that list whole volumes.
_MARKS = (
    ("fan", re.compile(r"[(\[]?\s*\bfan[\s-]*(?:fic(?:tion|s)?|made)\b\s*[)\]]?", re.I)),
    ("wn", re.compile(r"[(\[]\s*(?:wn|web\s*novel)\b[^)\]]*[)\]]|\s(?:wn|web\s*novel)$", re.I)),
    ("ln", re.compile(r"[(\[]\s*(?:ln|light\s*novel|volume)\s*[)\]]|\s(?:ln|light\s*novel)$", re.I)),
)
_LN = re.compile(r"[(\[]\s*(?:ln|light\s*novel)\s*[)\]]", re.I)


def _plain(s: str) -> str:
    """One kind of space and of letter: "Ｖｏｌ．４" is "Vol.4". Keeps case and punctuation."""
    return " ".join(re.sub("[\u200b-\u200d\u2060\ufeff]", "", unicodedata.normalize("NFKC", s or "")).split())


def _words(s: str) -> str:
    s = s.casefold()
    # A title of signs only must not be equal to every other one.
    return " ".join(re.sub(r"[\W_]+", " ", re.sub("['\u2018\u2019\u02bc`\u00b4]", "", s)).split()) or s.strip()


def is_fan_tag(genre: str) -> bool:
    """"Fan-Fiction", as a site files a work."""
    return bool(re.fullmatch(r"\s*fan[\s-]*fic(?:tion|s)?\s*", genre, re.I))


def bare_title(s: str) -> Tuple[str, str]:
    """(the title as people type it, "ln" | "wn" | "fan" | ""): what other sites are asked for."""
    s, mark = _MTL.sub("", _plain(s)) or _plain(s), ""
    for name, pattern in _MARKS:
        rest = pattern.sub(" ", s).strip()
        if rest and rest != s:
            s, mark = rest, mark or name
    return " ".join(s.split()), mark


def split_title(s: str) -> Tuple[str, str]:
    """(comparable words, "ln" | "wn" | "fan" | "")."""
    s, mark = bare_title(s)
    return _words(s), mark


def fold_title(s: str) -> str:
    """Equal for two titles of the same story in the same version, however they are
    spelled: "Overlord (Light Novel)" and "OVERLORD [LN]" are "overlord (ln)"."""
    words, mark = split_title(s)
    return f"{words} ({mark})" if mark else words


def joined(words: str) -> str:
    """split_title's words without a leading article and without spaces: sites write "Yumemiru Danshi"
    and "Yume Miru Danshi". Between two digits the space stays: it was the point of "Vol. 1.5", which
    is not volume 15. The price: "Now Here" is "Nowhere"."""
    return re.sub(r"(?<!\d) | (?!\d)", "", re.sub(r"^(?:the|an?) (?=.)", "", words))


def name_key(s: str) -> str:
    """Equal for two spellings of one name: "The Dreaming Boy (LN)" and "Dreaming-boy". The light
    novel and the web novel have one key, a fan's work keeps its own. "" for no name."""
    words, mark = split_title(s)
    key = joined(words)
    return f"{key} (fan)" if key and mark == "fan" else key


def row_name(row: dict) -> str:
    """A chapter by its full name, from a list's row or a stored info. Many lists begin again at
    "Chapter 1" in every volume, so wherever a chapter stands alone (a file, a line of the log,
    --chapters) its volume goes before it. Twin: UI-source/src/lib/novel.js unitName."""
    within, label = row.get("within") or "", row.get("label") or ""
    return f"{within} {label}" if within and within.casefold() not in label.casefold() else label


class Vol(NamedTuple):
    key: str                # fold_title(story): equal for the volumes of one series
    story: str              # the series' name as people read it
    arc: Tuple[int, str]    # (5, "Part 5"); (1, "") for a volume outside of any. Order: (arc[0], number)
    number: float           # 4.5 exists
    subtitle: str           # behind the number: "The Lizardman Heroes"
    extra: str              # words behind the number that make it another book; part of story and key


_VOL = re.compile(r"\bvol(?:ume)?s?\b\.?\s*(\d+(?:\.\d+)?)(?!\w)", re.I)
_RANGE = re.compile(r"\s*(?:[-\u2013\u2014~,&+/]|to\b|and\b)\s*\d", re.I)
_NUMBERS = {w: n for n, pair in enumerate(("one i", "two ii", "three iii", "four iv", "five v", "six vi", "seven vii", "eight viii",
                                           "nine ix", "ten x"), 1) for w in pair.split()}
# Numbers in letters only where a name cannot run on: "The Best Part I Ever Had" has no part 1.
_ARC = re.compile(rf"^(?P<story>.*\w.*?)[\s:,\u2013\u2014-]+(?P<arc>(?:part|year)\s+(?P<n>\d+\b|(?:{'|'.join(_NUMBERS)})(?=\s*(?:$|[:,\u2013\u2014-]))))(?P<name>.*)$", re.I)
_SIDE = re.compile(r"\b(?:ex|alter|bonus|fan\s*book|anthology|(?:short|side)\s+stor(?:y|ies))\b", re.I)


def _trim(s: str) -> str:
    """Without the separators that stood before the number; "-Life in Another World-" keeps its own dash."""
    return re.sub(r"(?:[\s,:;(\[]|\s[-\u2013\u2014])+$", "", s)


def volume_of(title: str) -> Optional[Vol]:
    """The one volume a title names, or None: no number, several volumes ("Vol 1-17"), or
    no story before it ("Volume 3", a row of a list).

    Parts and years are stretches of their story. Everything else between story and
    number ("Ex", "Fanbook", "Short Story Collection"), and words behind the number
    without a colon or dash, make it a book of another story, so that it can never
    take the place of a real volume. A machine translation gets the key of the real
    ones: whoever collects volumes leaves those out first."""
    text = _LN.sub(" ", _MTL.sub("", _plain(title)))
    text = " ".join(text.split())
    m = _VOL.search(text)
    if m is None or _RANGE.match(text, m.end()):
        return None
    story, rest = _trim(text[:m.start()]), text[m.end():].lstrip(")] .")
    if not re.search(r"\w", story):
        return None
    subtitle = re.match(r"(?::|[-\u2013\u2014]\s)\s*(.*)", rest)
    extra = "" if subtitle else rest.strip()
    arc, a = (1, ""), _ARC.match(story)
    if a and not _SIDE.search(a["name"]):
        n = a["n"].lower()
        story, arc = _trim(a["story"]), (_NUMBERS.get(n) or int(n), " ".join(a["arc"].split()).capitalize())
    if extra:
        story = f"{story} {extra}"
    return Vol(fold_title(story), story, arc, float(m[1]), subtitle[1].strip() if subtitle else "", extra)
