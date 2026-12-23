"""Do two entries of a search hold the same text, two translations of one story, or two stories?

first_units(labels): which rows of a list to read for it.
compare(a, b): the texts of those of each side -> SAME, TRANSLATION, DIFFERENT, or None without enough
text. Read by novels/search.py for the results that another name than the row's own brought
into it. Measured 2026-12 on 125 pairs that were labelled by reading them: 4 errors, and a thin
margin between TRANSLATION and DIFFERENT, so the answer is a remark and never moves a result.
A fan's work that copies the original's chapters is SAME to any such test. Three chapters and
not one: sites differ in whether the prologue is chapter 1. Names are left out: translators
spell them differently, and a fan's work has the original's.

Pure functions; imports nothing of the project. tools/_test_sametext_replay.py repeats the figures.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Dict, List, Optional, Sequence, Set

SAME, TRANSLATION, DIFFERENT = "same", "translation", "different"
_UNITS = 3              # chapters of each side, and the one numbered 1 where the list begins with others
SHORTEST = 50           # English words; a chapter below that is a notice or a page of credits, or not in English
_SAME_FROM, _STORY_FROM = 0.50, 0.20
_WORDS_OF_A_VOLUME = 3000  # as many of a unit count for how rare a word is

# Capitalised inside a sentence and yet no names.
_NO_NAMES = frozenset("""i i'm i'd i'll i've mr mrs ms miss sir lord lady god gods king queen prince princess duke count
master teacher father mother brother sister young old the a an and but or so if then oh ah um uh hmm huh
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august
september october november december chapter volume prologue epilogue part translator editor tl tn ed note
english japanese chinese korean level skill status hp mp exp system quest stats strength guild dungeon
empire kingdom academy church tower city village heaven earth hell demon dragon hero heroes sword magic
mana boss human humans elf elves dwarf beast beasts sect clan family house mountain river lake sea ok okay
yes no hey well what why how who where when this that these those my your his her our their its we you he
she they it is are was were be been am do does did not dr professor captain general emperor empress
saintess saint holy grand great high first second third one two three four five six seven eight nine ten""".split())


_FIRST = re.compile(r"(?:.*\b(?:chapter|ch|episode|ep)\b)?[\W_]*0*1(?![\d.]*\d)", re.I)


def first_units(labels: Sequence[str]) -> List[int]:
    begin = list(range(min(_UNITS, len(labels))))
    first = next((n for n, label in enumerate(labels) if _FIRST.match(label)), None)
    return begin if first is None or first in begin else [*begin, first]


def compare(a: Sequence[str], b: Sequence[str]) -> Optional[str]:
    a, b = ([_plain(t) for t in side if len(_words(t)) >= SHORTEST] for side in (a, b))
    if not a or not b:
        return None
    runs_a, runs_b = [_runs(t) for t in a], [_runs(t) for t in b]
    if max(len(x & y) / max(1, min(len(x), len(y))) for x in runs_a for y in runs_b) >= _SAME_FROM:
        return SAME
    docs = [_stems(" ".join(t.split()[:_WORDS_OF_A_VOLUME])) for t in (*a, *b)]
    seen = Counter(w for d in docs for w in set(d))
    rare = {w: math.log((len(docs) + 1) / (n + .5)) for w, n in seen.items()}
    alike = max(_alike(x, y, rare) for x in a for y in b)
    return TRANSLATION if alike >= _STORY_FROM else DIFFERENT


def _plain(t: str) -> str:
    return re.sub("[\u2018\u2019]", "'", re.sub("[\u200b\u200c]", "", unicodedata.normalize("NFKC", t)))


def _words(t: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", t.lower().replace("'", ""))


def _runs(t: str) -> Set[tuple]:
    w = _words(t)
    return set(zip(w, w[1:], w[2:], w[3:]))


def _stem(w: str) -> str:
    return next((w[:-len(end)] for end in ("ingly", "edly", "ing", "ed", "es", "ly", "s") if w.endswith(end) and len(w) - len(end) >= 4), w)


def _stems(t: str) -> List[str]:
    return [_stem(w) for w in _words(t)]


def _names(t: str) -> Set[str]:
    small = set(re.findall(r"\b[a-z][a-z'\-]+\b", t))
    inside = {m.lower() for m in re.findall(r"(?<=[a-z0-9,;:] )([A-Z][a-zA-Z'\-]{2,})", t)}
    anywhere = Counter(m.lower() for m in re.findall(r"\b([A-Z][a-z]{2,})\b", t))
    found = Counter({w: n for w, n in anywhere.items() if w not in _NO_NAMES and w not in small and (w in inside or n >= 3)})
    return {_stem(w) for w, _n in found.most_common(200)}


def _alike(x: str, y: str, rare: Dict[str, float]) -> float:
    """The cosine of their rare words. Of a volume against a chapter only the beginning counts."""
    wx, wy = x.split(), y.split()
    x, y = " ".join(wx[:2 * len(wy)]) if len(wx) > 2 * len(wy) else x, " ".join(wy[:2 * len(wx)]) if len(wy) > 2 * len(wx) else y
    names = _names(x) | _names(y)
    p, q = ({w: (1 + math.log(n)) * rare.get(w, 0) for w, n in Counter(_stems(t)).items() if w not in names} for t in (x, y))
    size = math.sqrt(sum(v * v for v in p.values()) * sum(v * v for v in q.values()))
    return sum(v * q.get(w, 0) for w, v in p.items()) / size if size else 0.0
