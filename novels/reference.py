"""What databases know of a novel's chapters and volumes, beside the sites' lists in "Compare
chapters". For the eyes only: nothing here is a source, is counted in what the sites have, is
kept with their lists (novels/coverage.py keep) or reaches a download.

Owns: which sources there are (SOURCES), what each is asked, and where its answer stands on the
FINISHED scales of coverage.compare(). An answer never goes through compare() itself: a bare
1-400 list would become the scale and turn every placement by names into one by numbers.

Reader: aio_search_cli.py _compare_novels (--novel-reference), nothing else. Drawn by
UI-source/src/lib/chapterCoverage.js novelReferences; the shape is at beside().
Depends on: works/reference.py (the series tied by id, kept answers), works/sources/mangaupdates.py
and ranobedb.py, and coverage.py for the labels of a scale. The series is tied through the title
look-up, which must select exactly one novel; a RanobeDB series only by that novel's ids.
Plan and measurements: sync-temp/plans/collapse-rules-reference-peers.md (D4, D8, section 8).
"""
from __future__ import annotations

import sys
import time
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

from novels.coverage import COUNT_ALIKE, LISTED, Key, _plain, _runs, _says, _volume
from novels.titles import name_key, split_title, volume_of
from works.model import COMIC, NOVEL
from works.rate import Rate
from works.reference import NoMatch, Run, choose
from works.sources import mangaupdates as mu
from works.sources import ranobedb as rdb
from works.store import Store

LABELS = {"mangaupdates": "MangaUpdates", "ranobedb": "RanobeDB"}
SOURCES = tuple(LABELS)  # in the order they are shown
MAX_AGE_H = 168.0
DEADLINE_S = 20.0        # on top of the time for the sites' lists; a person is waiting
_HITS = 5                # RanobeDB hits that are read to compare their ids
OWN_LISTED = 40          # ranges of a list of its own that are sent along (a volume is one range)


def parse_sources(text: Any) -> Tuple[str, ...]:
    """--novel-reference's value. Raises ValueError naming an unknown source."""
    return choose(text, SOURCES, "novel reference")


# -- asking --------------------------------------------------------------------------------

def _names() -> Any:
    from sites.search_join import comic_key
    from works.resolve import Resolver
    return Resolver({COMIC: comic_key, NOVEL: name_key})


def _releases(run: Run, ids: Dict[str, str]) -> List[list]:
    return [list(r) for r in run.releases(ids)]


def _books(run: Run, ids: Dict[str, str]) -> List[list]:
    wanted = ids.get("anilist"), ids.get("my_anime_list")
    if not any(wanted):
        raise NoMatch("the novel has no AniList or MyAnimeList id to compare")
    words, mark = split_title(run.title)  # "(Light Novel)" is the site's word, not the title's
    for hit in run.ask(rdb.BUCKET, lambda: rdb.search(words if mark else run.title, _HITS)):
        s = run.ask(rdb.BUCKET, lambda: rdb.series(hit))
        if (s.anilist and s.anilist == wanted[0]) or (s.mal and s.mal == wanted[1]):
            return [list(b) for b in s.books]
    raise NoMatch("no RanobeDB series carries this novel's id")


_ASK: Dict[str, Callable[[Run, Dict[str, str]], List[list]]] = {"mangaupdates": _releases, "ranobedb": _books}


def load(enabled: Sequence[str], title: str, *, deadline_s: float = DEADLINE_S, store: Optional[Store] = None,
         rate: Optional[Rate] = None, names: Any = None) -> Tuple[Dict[str, List[list]], List[dict]]:
    """(source -> its rows, notes) as in works/reference.py gather. Rows: mangaupdates.Release and
    ranobedb.Book as lists. Never raises."""
    run = Run(title, kind=NOVEL, key=name_key, names=lambda: names or _names(), max_age_h=MAX_AGE_H,
              deadline_s=deadline_s, store=store, rate=rate)
    return run.gather([s for s in SOURCES if s in enabled], lambda source, ids: _ASK[source](run, ids))


# -- placing -------------------------------------------------------------------------------

class _Entry(NamedTuple):
    key: Key   # (book, number) as on a scale; book 0 where the numbers run through
    part: int  # mangaupdates.Part


def _spots(e: _Entry, scale: Dict[str, int]) -> List[int]:
    """Where an entry stands. A site may list chapter 7 whole or as 7.1 and 7.2 ("7 part 1" stands at
    7), and the database either way too: 7a is at 7.1 and at 7, a whole 7 without a place of its own at
    all of 7.1, 7.2 ..."""
    book, number = e.key

    def piece(n: int) -> Optional[int]:
        return scale.get(_says((book, round(number + n / 10, 1)))) if n <= 9 and number == int(number) else None
    whole = scale.get(_says(e.key))
    if e.part:
        return [at for at in (whole, piece(e.part)) if at is not None]
    if whole is not None:
        return [whole]
    pieces: List[int] = []
    while (at := piece(len(pieces) + 1)) is not None:
        pieces.append(at)
    return pieces if len(pieces) > 1 else []  # a lone 7.1 is not chapter 7


def _ranges(keys: Set[Key]) -> List[str]:
    """"4", "248-250", "5:1-5:12"."""
    out: List[List[Key]] = []
    for k in sorted(keys):
        if out and k[1] == int(k[1]) and out[-1][1] == (k[0], k[1] - 1):
            out[-1][1] = k
        else:
            out.append([k, k])
    return [_says(a) if a == b else f"{_says(a)}-{_says(b)}" for a, b in out]


def _column(entries: Set[_Entry], n: int, scale: dict) -> Optional[dict]:
    """The entries on scale number `n`, or None when they count another way: fewer than half of the
    shorter one's have a place (as coverage.py COUNT_ALIKE has it for the sites)."""
    at = {label: place for place, label in enumerate(scale["scale"])}
    spots = {e: _spots(e, at) for e in entries}
    keys = {e.key for e in entries}
    there = {e.key for e, places in spots.items() if places}
    if not there or len(there) < COUNT_ALIKE * min(len(keys), len(at)):
        return None
    more = _ranges(keys - there)
    return {"scale": n, "kind": scale["kind"], "runs": _runs([p for places in spots.values() for p in places]), "count": len(there),
            **({"more": more[:LISTED], "more_count": len(keys - there)} if more else {}),
            **({"more_cut": len(more) - LISTED} if len(more) > LISTED else {})}


def _own(keys: Set[Key], kind: str) -> dict:
    """A source's numbers as a list of their own: no scale takes them."""
    lists = _ranges(keys)
    return {"scale": None, "kind": kind, "lists": lists[:OWN_LISTED], "count": len(keys),
            **({"more_cut": len(lists) - OWN_LISTED} if len(lists) > OWN_LISTED else {})}


def _chapters(rows: List[list], scales: List[dict]) -> dict:
    """MangaUpdates: records numbered inside each volume go on scales that begin again in every book,
    records numbered through the story on the others (user decision D8). Where no scale takes them
    they are a list of their own, with the note saying why (user, 2026-12-25: a list to compare
    against by eye is the point, a sentence alone is not one)."""
    said = [(chapter, mu.parts(chapter), mu.volume(volume)) for chapter, volume in rows]
    said = [x for x in said if x[1]]
    if not said:
        return {"note": {"kind": "nothing"}}
    numbers = sorted({p.number for p in said[0][1]})
    # The same range once per volume is a list by volume, and "7a-7c" is one chapter in parts.
    if len({(chapter, volume) for chapter, _parts, volume in said}) == 1 and len(numbers) > 1:
        return {"note": {"kind": "one_record", "text": f"{numbers[0]:g}-{numbers[-1]:g}"}}
    volumes: Dict[float, set] = {}
    for _chapter, parts, volume in said:
        for p in parts if volume is not None else ():
            volumes.setdefault(p.number, set()).add(volume)
    twice = sum(len(v) > 1 for v in volumes.values())
    # The rule of coverage.py _List.by_book: a few numbers twice are slips.
    by_volume = twice > max(2, 0.02 * len(volumes))
    # The records alone cannot tell with few numbers twice (short volumes, or slips) or with one
    # volume named for all (it is all there is of a list by volume, or of one through the story):
    # then both readings are tried, each on the scales that count its way.
    unsure = not by_volume and (twice > 0 or len({v for vs in volumes.values() for v in vs}) == 1)
    per = {_Entry((volume, p.number), p.part) for _chapter, parts, volume in said if volume is not None for p in parts}
    flat = {_Entry((0.0, p.number), p.part) for _chapter, parts, _volume in said for p in parts}
    lines = [(n, s) for n, s in enumerate(scales) if s["kind"] == "chapters"]
    readings = [(per, True)] * (by_volume or unsure) + [(flat, False)] * (not by_volume)
    alike = [(n, s, entries) for entries, by_book in readings for n, s in lines if bool(s["by_book"]) == by_book]
    columns = [c for n, s, entries in alike if (c := _column(entries, n, s))]
    if columns:
        return {"columns": sorted(columns, key=lambda c: c["scale"])}
    why = "no_chapters" if not lines else "elsewhere" if alike else "by_volume" if by_volume else "through"
    return {"columns": [_own({e.key for e in (per if by_volume or twice else flat)}, "chapters")], "note": {"kind": why}}


def _volumes(rows: List[list], scales: List[dict], today: int) -> dict:
    """RanobeDB: the volumes out in English on the scale of volumes, or as a list of their own where
    there is none or it counts another way. A date to come is an announcement."""
    out: Set[Key] = set()
    coming: Set[Key] = set()
    extras: List[str] = []
    for title, main, english in rows:
        if not english:
            continue
        vol = volume_of(title) if main else None
        if vol:
            keys = [] if vol.extra else [(float(vol.arc[0]) if vol.arc[1] else 0.0, vol.number)]
        else:
            keys = _volume(title) if main else []  # "Volume 1-3" in one book, a bare number at the end
        if keys:
            (out if english <= today else coming).update(keys)
        elif english <= today:
            extras.append(_plain(title))
    more: Dict[str, Any] = {}
    if coming - out:
        more["coming"] = _ranges(coming - out)
    if extras:
        more.update(extras=len(extras), extra_names=extras[:LISTED])
    if not out:
        return {"note": {"kind": "nothing"}, **more}
    entries = {_Entry(k, 0) for k in out}
    columns = [c for n, s in enumerate(scales) if s["kind"] == "volumes" and (c := _column(entries, n, s))]
    return {"columns": columns or [_own(out, "volumes")], **more}


def beside(scales: List[dict], values: Dict[str, List[list]], notes: List[dict], today: Optional[int] = None) -> List[dict]:
    """One entry per source asked, in SOURCES' order; `scales` (coverage.compare's) stay as they are:
      {"source", "label", "status", "detail"?, "columns": [column, ...],
       "note"?: {"kind", "text"?}, "coming"?: [label, ...], "extras"?, "extra_names"?}
    status, detail: works/reference.py gather. A column is what the source has of one scale:
      {"scale": index into `scales`, "kind", "runs": [first, last] places on it, "count": its entries
       that have a place, "more"?: labels and ranges of those that have none, "more_count"?: how many
       those are, "more_cut"?: ranges left out of "more"}
    or, for what no scale takes, a list of its own ("2:5" is chapter 5 of volume 2, or volume 5 of
    part 2):
      {"scale": null, "kind", "lists": ["1-26"], "count", "more_cut"?: ranges left out of "lists"}.
    note.kind says why an answer has no place on a scale. Without any column: "nothing" (no numbered
    chapter, no volume in English), "one_record" (a single row for all of `text`). Beside
    MangaUpdates' list of its own: "no_chapters" (no site lists any), "by_volume" / "through" (it
    counts so, and the sites the other way), "elsewhere" (its numbers meet too few of theirs).
    coming: volumes announced in English; extras: books that are no numbered volume."""
    today = today or int(time.strftime("%Y%m%d"))
    out = []
    for note in notes:
        rows, placed = values.get(note["source"]), {}
        if rows is not None:
            placed = _chapters(rows, scales) if note["source"] == "mangaupdates" else _volumes(rows, scales, today)
        out.append({"label": LABELS[note["source"]], **note, "columns": [], **placed})
    return out


def references(enabled: Sequence[str], title: str, scales: List[dict]) -> List[dict]:
    """beside() for one row of the search. Never raises: a comparison without them is whole."""
    try:
        out = beside(scales, *load(enabled, title))
    except Exception as e:  # a kept answer of an older form
        out = [{"source": s, "label": LABELS[s], "status": "failed", "detail": f"{type(e).__name__}: {e}", "columns": []}
               for s in SOURCES if s in enabled]
    for r in out:
        why = r.get("detail") or (r.get("note") or {}).get("kind")
        print(f"[*] Novel reference: {r['label']} {r['status']}, {len(r['columns'])} columns{f' [{why}]' if why else ''}", file=sys.stderr)
    return out
