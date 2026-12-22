"""Which rows of a site's list a typed --chapters means: by the number the site prints, or
by name. Never by place in the list (user decision 2026-12-19): lists start at chapter 0,
lack volumes, and shift when the site puts a row in.

A number or name that fits several rows is an error that names them (Unclear), never a
guess. Numbers do repeat in about a third of the lists (a new count in every volume); two
rows with the same whole name were in none of 39.

In a list whose chapters lie in volumes (a row's `within`) a bare number means the VOLUME
(user decision 2026-12-19), and a volume's number or name means all of its rows; one
chapter is "volume 2 chapter 3".

Pure functions. Used by novels/run.py _download, which also keeps what was chosen for a
resume (grep `chosen` there).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Callable, Dict, List, Optional, Tuple

from novels.titles import row_name, volume_of

SHOWN = 10  # candidates in a message

_TOKEN = re.compile(r"\d+(?:\.\d+)?|[^\W\d_]+")
_SAME = {"vol": "volume", "vols": "volume", "volumes": "volume", "ch": "chapter", "chap": "chapter", "chapters": "chapter",
         "ep": "episode", "pt": "part"}
# "Chapter 12", or a name that is only a number or begins with one set off: "12. The Lamp".
# Not "3000 Years Later".
_CHAPTER = re.compile(r"\b(?:ch(?:apter|ap)?|ep(?:isode)?)\b\.?\s*(\d+(?:\.\d+)?)|^\W*(\d+(?:\.\d+)?)\s*(?:$|[.:)\]\u2013\u2014-])", re.I)
_NUMBER = r"\d+(?:\.\d+)?"


class Unclear(ValueError):
    """What was typed names no single row; the message is for the user."""


def tokens(name: str) -> List[str]:
    """Comparable words: "Vol. 06: So-Called" is volume 6 so called."""
    s = re.sub("['\u2018\u2019\u02bc`\u00b4]", "", unicodedata.normalize("NFKC", name).casefold())
    return [f"{float(t):.10g}" if t[0].isdecimal() else _SAME.get(t, t) for t in _TOKEN.findall(s)]


def number(row: dict) -> Optional[float]:
    """The volume's number where the row is one or lies in one, else the chapter's; None without one."""
    volume = row["volume"] or row.get("within")
    if volume:
        v = volume_of(f"X {volume}")  # it wants a story before the number
        return v.number if v else None
    m = _CHAPTER.search(unicodedata.normalize("NFKC", row["label"]))
    return float(m[1] or m[2]) if m else None


def choose(spec: str, rows: List[dict]) -> Tuple[List[int], List[str]]:
    """(positions in `rows`, in their order; parts of `spec` that the site does not have).
    `spec`: "all", "-3" (the latest three; volumes where chapters lie in volumes), "chapter -3"
    (the latest three chapters), or parts between commas, each a number, a name or
    enough of it, or a range of those ("1-10", "20-", "part 5 volume 1 - part 5 volume 6").
    A range takes every row listed between its ends, also those without a number."""
    spec = (spec or "all").strip()
    if spec.lower() in ("", "all"):
        return list(range(len(rows))), []
    pick = _Picker(rows)
    if re.fullmatch(r"-\d+", spec):
        return pick.latest(int(spec[1:])), []
    last = re.fullmatch(r"chapters?\s+-\s*(\d+)", spec, re.I)
    if last and (pick.volumes or pick.what == "chapter"):
        return list(range(len(rows)))[-int(last[1]):] if int(last[1]) else [], []
    # A name can have commas of its own, and end with a dash.
    whole = pick.called(lambda name: name.casefold() == spec.casefold())
    if len(whole) == 1 and not re.fullmatch(_NUMBER, spec):
        return whole[0][1], []
    whole = pick.called(lambda name: pick.words(name) == tokens(spec)) if re.search(r"[^\W\d_].*[^-]$", spec) else []
    if len(whole) == 1:
        return whole[0][1], []
    out, lacking = set(), []
    for part in filter(None, (p.strip() for p in spec.split(","))):
        got = pick.part(part)
        out.update(got)
        if not got:
            lacking.append(part)
    return sorted(out), lacking


def extent(rows: List[dict]) -> str:
    """What numbers the list has, for a message: "the site has volumes 1 to 12"."""
    pick = _Picker(rows)
    return (f"the site has {pick.what}s {min(pick.real):g} to {max(pick.real):g}" if pick.real
            else f"the list has {len(rows)} {'chapters' if pick.volumes else pick.what + 's'}")


class _Picker:
    def __init__(self, rows: List[dict]) -> None:
        self.rows = rows
        self._words: Dict[str, List[str]] = {}   # tokens() of the names, which each part is compared with
        self.volumes: Dict[str, List[int]] = {}  # the volumes that chapters lie in -> their rows
        # What a number counts: those volumes, or the rows themselves. A chapter that the site
        # puts into no volume is an entry without a number: "12" must not be both.
        self.entries: List[Tuple[str, List[int]]] = []
        for i, r in enumerate(rows):
            name = r.get("within")
            if name in self.volumes:
                self.volumes[name].append(i)
                continue
            self.entries.append((name or r["label"], [i]))
            if name:
                self.volumes[name] = self.entries[-1][1]
        self.numbers = [number(rows[at[0]]) if not self.volumes or self._volume_of(at[0]) else None for _name, at in self.entries]
        self.real = [x for x in self.numbers if x is not None]
        self.what = "volume" if self.volumes or any(r["volume"] for r in rows) else "chapter"

    def _volume_of(self, i: int) -> str:
        return self.rows[i]["volume"] or self.rows[i].get("within") or ""

    def words(self, name: str) -> List[str]:
        if name not in self._words:
            self._words[name] = tokens(name)
        return self._words[name]

    def latest(self, n: int) -> List[int]:
        """The last `n` volumes or rows. What follows the last volume comes along: its chapters
        are the newest ones, and have no volume yet."""
        counted = [e for e, (_name, at) in enumerate(self.entries) if not self.volumes or self._volume_of(at[0])]
        return self._rows(range(counted[-n:][0], len(self.entries))) if n and counted else []

    def part(self, part: str) -> List[int]:
        m = re.fullmatch(rf"({_NUMBER})(?:\s*(-)\s*({_NUMBER})?)?", part)
        if m:
            if not self.real:
                raise Unclear(f"The {self.what}s of this novel have no numbers on the site. Use their names instead of \"{part}\", "
                              "all, or -3 for the latest three.")
            if not m[2]:
                return self._single(part)
            return self._numbers(part, float(m[1]), float(m[3]) if m[3] else float("inf"))
        if not re.search(r"[^\W\d_]", part):
            raise Unclear(f"\"{part}\" cannot be read. Use numbers such as 1-10,15 or 20-, or names.")
        # "volume 3 -" is open at its end; a dash inside may belong to a name.
        found = [] if part.endswith("-") else self._single(part, must=False)
        if found:
            return found
        inside = re.fullmatch(rf"(.*\bch(?:apter|\.)?)s?\s*({_NUMBER})\s*-\s*({_NUMBER})", part, re.I) if self.volumes else None
        if inside:  # "volume 2 chapter 3-5": both ends are chapters of it
            first, last = self._single(f"{inside[1]} {inside[2]}"), self._single(f"{inside[1]} {inside[3]}")
            return self._between(part, first[0], last[-1])
        ends = re.fullmatch(r"(.+?)\s*-", part) or re.fullmatch(r"(.+?)\s+-\s+(.+)", part)
        if not ends:
            self._nobody(part)
        first, to = self._single(ends[1]), ends[2] if ends.re.groups == 2 else ""
        if self.volumes and first and re.fullmatch(_NUMBER, to) and not any(first is at for at in self.volumes.values()):
            raise Unclear(f"\"{part}\": {to} alone is a volume, and \"{ends[1]}\" is a chapter. Say \"chapter {to}\" or \"volume {to}\".")
        last = self._single(to) if to else [len(self.rows) - 1]
        if not first or not last:  # a number the site does not have; an unknown name has raised
            return []
        return self._between(part, first[0], last[-1])

    def _single(self, text: str, must: bool = True) -> List[int]:
        """The rows of the one thing that is called so, [] for a number that none has."""
        if re.fullmatch(_NUMBER, text):
            found = [x for x, n in zip(self.entries, self.numbers) if n == float(text)]
        else:
            found = self._fitting(text)
            if not found and must:
                self._nobody(text)
        if len(found) > 1:
            self._several(text, found)
        return found[0][1] if found else []

    def called(self, fits: Callable[[str], bool]) -> List[Tuple[str, List[int]]]:
        """[(name, rows)] of the volumes that fit, and of the rows outside of these that do, by
        their label or their full name."""
        volumes = [(name, at) for name, at in self.volumes.items() if fits(name)]
        inside = {i for _name, at in volumes for i in at}
        return volumes + [(row_name(r), [i]) for i, r in enumerate(self.rows)
                          if i not in inside and any(fits(n) for n in {r["label"], row_name(r)})]

    def _fitting(self, text: str) -> List[Tuple[str, List[int]]]:
        """The whole name first, then names that begin like that, then those with all of it in
        this order: "volume 6" is not "Year 2 Volume 6" when there is a plain Volume 6."""
        typed = tokens(text)
        if not typed:
            return []
        groups: List[List[str]] = []  # a number belongs to the word before it
        for t in typed:
            if t[0].isdecimal() and groups and len(groups[-1]) == 1 and not groups[-1][0][0].isdecimal():
                groups[-1].append(t)
            else:
                groups.append([t])

        def holds(name: List[str]) -> bool:
            at = 0
            for g in groups:
                at = next((i + len(g) for i in range(at, len(name) - len(g) + 1) if name[i:i + len(g)] == g), -1)
                if at < 0:
                    return False
            return True
        for fits in (lambda n: n == typed, lambda n: n[:len(typed)] == typed, holds):
            found = self.called(lambda name: fits(self.words(name)))
            if found:
                return found
        return []

    def _numbers(self, part: str, a: float, b: float) -> List[int]:
        inside = [x for x in self.real if a <= x <= b]
        if not inside:
            return []
        if len(set(self.real)) < len(self.real):
            # A count that starts again says nothing about the rows between, only the ends do.
            first = self._end(part, min(inside))
            return self._between(part, first[0], len(self.rows) - 1 if b == float("inf") else self._end(part, max(inside))[-1])
        out, waiting, taken = [], [], False  # waiting: entries without a number since the last one
        for i, x in enumerate(self.numbers):
            if x is None:
                waiting.append(i)
                continue
            was, taken = taken, a <= x <= b
            out += (waiting if was and taken else []) + ([i] if taken else [])
            waiting = []
        return self._rows(out + (waiting if taken and b == float("inf") else []))

    def _end(self, part: str, x: float) -> List[int]:
        found = [e for e, y in zip(self.entries, self.numbers) if y == x]
        if len(found) > 1:
            self._several(f"{x:.10g}", found, f" in \"{part}\"")
        return found[0][1]

    def _rows(self, entries) -> List[int]:
        return sorted(i for e in entries for i in self.entries[e][1])

    def _between(self, part: str, first: int, last: int) -> List[int]:
        if first > last:
            raise Unclear(f"\"{part}\": the site lists \"{row_name(self.rows[last])}\" before \"{row_name(self.rows[first])}\".")
        return list(range(first, last + 1))

    def _nobody(self, text: str) -> None:
        raise Unclear(f"No {'volume or chapter' if self.volumes else self.what} on the site is called \"{text}\".")

    def _several(self, text: str, found: List[Tuple[str, List[int]]], where: str = "") -> None:
        names = [name for name, _at in found]
        more = [f"... and {len(names) - SHOWN} more"] if len(names) > SHOWN else []
        twins = len({tuple(tokens(name)) for name in names}) == 1
        say = "They have the same name, so choose in the app, where they can be ticked" if twins else "Use more of the name"
        what = self.what if all(name in self.volumes for name in names) or not self.volumes else "chapter"
        raise Unclear(f"\"{text}\"{where} fits several {what}s. {say}:" + "".join(f"\n  {n}" for n in [*names[:SHOWN], *more]))
