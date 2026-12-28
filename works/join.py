"""Which of the sites' results belong to the series that a look-up found.

    join = Join(resolution, key)
    join.ask_for(items)       # under which other names a site should be asked again
    places = join.place(items)
    keys = join.rows(items, places)  # which of them share a row

Every result goes to at most one series (`Place.work`), so two series that the database lists
apart can never share a row. Its own title decides before its other names do: fan works and
sequels carry the original's name among theirs. A name is compared by the caller's `key`
(novels/titles.py name_key, sites/search_join.py comic_key); "" is a name that compares with nothing.

Pure: no requests, no state; the order of the items changes nothing. The rules and their figures
were measured on recorded answers, 2026-12 (plan search-other-names.md 3.3; tools/_test_join_replay.py
repeats it). Readers: novels/search.py, sites/search_join.py.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from .model import Resolution, Work

MUCH_MORE_POPULAR = 3.0  # times; from here on a hit without any clue goes to the first of two series
_NAMED_ENOUGH = 3        # letters of a name that may be found inside a title, 2 where words have no spaces

# Scripts that write no spaces around a name, Hangul for its particles.
_NO_SPACES = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af\u0e00-\u0e7f]")
_LATIN = re.compile(r"[A-Za-z]")
_ARTICLE = re.compile(r"^(?:the|an?)\s+", re.I)
_EDITION = re.compile(r"\s*[(\[]\s*(?:volume|vol|ln|wn|light novel|web ?novel(?: [a-z]{2})?|novel|official)\s*[)\]]\s*$", re.I)
# In parentheses and no author: "(Official)", "(Season 2)".
_NO_AUTHOR = re.compile(r"official|colou?red|full color|digital|novel|ln|wn|web novel|light novel|volume|completed?|one ?shot|webtoon|"
                        r"manhwa|manhua|manga|uncensored|r1[589]|season \d+|remake|reboot|rerun|new|old", re.I)


@dataclass(frozen=True)
class Item:
    """One result of one site."""
    site: str
    url: str
    title: str
    alts: Tuple[str, ...] = ()
    authors: Tuple[str, ...] = ()
    year: Optional[int] = None
    fan: bool = False        # the site says that it is a fan's work


@dataclass(frozen=True)
class Place:
    work: Optional[int] = None  # index into Resolution.works
    named: bool = False         # it carries a name of a selected series as its own or, where that counts, as another one
    unclear: bool = False       # two series have its name and nothing says which it is: a row of its own


def _plain(s: str) -> str:
    return " ".join(re.sub("[\u200b-\u200d\u2060\ufeff]", "", unicodedata.normalize("NFKC", s or "")).split())


def _words(s: str) -> str:
    """" lord of mysteries ": a name stands in a title as whole words. An apostrophe is no end of
    a word, so "Reader" is not in "Reader's"."""
    return f" {' '.join(re.sub(r'[\W_]+', ' ', re.sub('[\u2018\u2019\u02bc`\u00b4\']', '', _plain(s).casefold())).split())} "


def _letters(s: str) -> str:
    return re.sub(r"[\W_]+", "", _plain(s).casefold())


def _people(names: Sequence[str]) -> Set[str]:
    text = unicodedata.normalize("NFKD", " ".join(names)).encode("ascii", "ignore").decode().lower()
    return set(re.findall(r"[^\W_]{3,}", text))


class Join:
    def __init__(self, found: Resolution, key: Callable[[str], str]) -> None:
        self.found, self._key = found, key
        self._main = [self._keys(w.main) for w in found.works]
        self._other = [self._keys(w.other) for w in found.works]
        names = {n for w in found.works for n in w.names}
        # Sites leave the article out: "Moth King: The Lamp Years" is a sequel of "The Moth King".
        # Only of names that keep two words: "Reader" would be in half of all titles.
        self._raw = sorted(names | {n for n in (_ARTICLE.sub("", _plain(n)) for n in names) if " " in n})

    def _keys(self, names: Sequence[str]) -> Set[str]:
        return {self._key(n) for n in names} - {""}

    def is_name(self, title: str) -> bool:
        """The whole title is a name of a selected series."""
        own = self._key(title)
        return any(own in names for names in (*self._main, *self._other))

    # -- asking again --
    def ask_for(self, items: Sequence[Item] = ()) -> List[str]:
        """The names to search for, best first: main names, then those that a result of the series
        already has (the sites know them), then the rest. One of each key, never the typed one."""
        wanted, known = set().union({self._key(self.found.query)}, *self._main), set()
        for i in items:
            keys = self._keys((i.title, *i.alts))
            if keys & wanted:
                known |= keys
        main = [n for w in self.found.works for n in w.main]
        other = sorted((n for w in self.found.works for n in w.other), key=lambda n: self._key(n) not in known)
        out: Dict[str, str] = {}
        for n in main + other:
            out.setdefault(self._key(n), n)
        return [n for k, n in out.items() if k and k != self._key(self.found.query)]

    # -- placing --
    def _of_several(self, item: Item) -> bool:
        """Its other names are names of several series: a crossover ("One Piece, Harry Potter, Naruto")
        whose site does not call it a fan's work. Only names in Latin letters say so: those of one
        series are few there, while a novel's native and translated names are many. Among 71 recorded
        novel searches none is hit by it; without the limit to Latin letters two right ones are. For
        comics there is no such evidence: hardly any site sends three other names."""
        keys = {self._key(a): a for a in item.alts}
        keys = {k: a for k, a in keys.items() if k and k != self._key(item.title)}
        mine = [a for k, a in keys.items() if any(k in names for names in (*self._main, *self._other))]
        others = [a for a in keys.values() if a not in mine and _LATIN.search(a) and not _NO_SPACES.search(a)]
        return len(mine) == 1 and bool(_LATIN.search(mine[0])) and len(others) >= 2

    def extends(self, title: str) -> bool:
        """The title is a name of the series and something more: a sequel, a fan's work."""
        title = _EDITION.sub("", _plain(title))
        letters, words = _letters(title), _words(title)
        for n in self._raw:
            name = _letters(n)
            if name and name != letters:
                if name in letters and len(name) >= 2 if _NO_SPACES.search(n) else len(name) >= _NAMED_ENOUGH and _words(n) in words != _words(n):
                    return True
        return False

    def place(self, items: Sequence[Item]) -> List[Place]:
        out: List[Place] = []
        unsure: List[int] = []
        for n, i in enumerate(items):
            own = self._key(i.title)
            mine = {w for w, names in enumerate(self._main) if own in names} or {w for w, names in enumerate(self._other) if own in names}
            fits = set() if i.fan else set(mine)
            if not i.fan and (mine or not (self.extends(i.title) or self._of_several(i))):
                others = self._keys(i.alts)
                fits |= {w for w, names in enumerate(self._main) if others & names}
            out.append(Place(min(fits), True) if len(fits) == 1 else Place(None, bool(fits), bool(fits)))
            if len(fits) > 1 and mine:  # by its other names alone it is neither: 14 of 14
                unsure.append(n)
        # A site does not list one series twice under one name (33 of 33): the best supported stays.
        taken: Dict[Tuple[str, int], tuple] = {}
        for n in unsure:
            work, support = self._which(items[n])
            if work is not None:
                at, mine = (items[n].site, work), (-support, bool(re.search(r"[(\[]", items[n].title)), items[n].url, n)
                taken[at] = min(taken.get(at, mine), mine)
        for (_site, work), (*_order, n) in taken.items():
            out[n] = Place(work, True)
        return out

    def rows(self, items: Sequence[Item], places: Sequence[Place]) -> List[tuple]:
        """The key of each item's row: ("series", index of the work), ("unclear", site, url) alone, or
        ("title", ...) by its own title. What belongs to no series still goes to the one whose items
        have that very title."""
        titled: Dict[str, Set[int]] = {}
        for i, p in zip(items, places):
            if p.work is not None:
                titled.setdefault(self._key(i.title), set()).add(p.work)
        out: List[tuple] = []
        for i, p in zip(items, places):
            own = self._key(i.title)
            owners = titled.get(own, set()) if own and not (p.unclear or i.fan) else set()
            if p.work is not None:
                out.append(("series", p.work))
            elif p.unclear:
                out.append(("unclear", i.site, i.url))
            elif len(owners) == 1:
                out.append(("series", *owners))
            else:
                out.append(("title", own or i.url, i.fan or own.endswith("(fan)")))
        return out

    def _which(self, item: Item) -> Tuple[Optional[int], int]:
        """(which of the selected series, how much speaks for it) for a result whose name two of
        them have. All series of that name are compared, not only the two: a clue that names a
        third one says that it is neither."""
        named = [*self.found.works, *(w for w in self.found.same_named if w not in self.found.works)]
        points = self._clues(item, named)
        best = max(points)
        top = [n for n, p in enumerate(points) if p == best]
        only = top[0] if len(top) == 1 and top[0] < len(self.found.works) else None
        if best > 0 and len(top) == 1:
            return only, best
        if points[0] < 0:
            return (only if best >= 0 and len(points) == 2 else None), best
        first, second = named[:2]
        return (0 if second.rank >= MUCH_MORE_POPULAR * first.rank else None), points[0]

    @staticmethod
    def _clues(item: Item, works: Sequence[Work]) -> List[int]:
        people, year, again = list(item.authors), item.year, False
        for said in re.findall(r"[(\[]([^()\[\]]+)[)\]]", item.title):  # "Blue (CHIBA Kozue)", "The King's Avatar (Reboot)"
            said = said.strip()
            if re.fullmatch(r"(?:19|20)\d\d", said):
                year = int(said)
            elif re.search(r"remake|reboot|rerun", said, re.I):
                again = True
            elif not _NO_AUTHOR.fullmatch(said):
                people.append(said)
        by, newest, out = _people(people), max((w.year or 0 for w in works), default=0), []
        for w in works:
            theirs, p = _people(w.authors), 0
            if by and theirs:
                p += 2 if by & theirs else -2
            if year and w.year:
                p += 1 if abs(year - w.year) <= 1 else -2 if abs(year - w.year) >= 3 else 0
            if again:
                p += 1 if w.year and w.year == newest else -1
            out.append(p)
        return out
