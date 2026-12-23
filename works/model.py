"""What a title database knows about one series, and what a look-up answers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

COMIC, NOVEL = "comic", "novel"


@dataclass(frozen=True)
class Work:
    """One series of one database. A comic and the novel it is drawn from are two works."""
    source: str                 # "mangabaka", "anilist"
    id: str
    kind: str                   # COMIC, NOVEL, "" (art books and the like: never selected)
    main: Tuple[str, ...]       # its title, native title and romanized title
    other: Tuple[str, ...] = ()
    authors: Tuple[str, ...] = ()
    year: Optional[int] = None
    # Lower is more popular, and a ratio of two means something ("3x more popular"). Comparable
    # only within one source.
    rank: float = 1e9
    url: str = ""
    ext: Dict[str, str] = field(default_factory=dict, hash=False)  # its id at other databases

    @property
    def names(self) -> Tuple[str, ...]:
        return self.main + self.other

    @property
    def ref(self) -> str:
        """Its name in results and in what the user took out of it: "mangabaka:86193"."""
        return f"{self.source}:{self.id}"


def to_json(work: Work) -> dict:
    return asdict(work)


def from_json(d: Dict[str, Any]) -> Work:
    return Work(**{**d, **{k: tuple(d.get(k) or ()) for k in ("main", "other", "authors")}})


@dataclass(frozen=True)
class Resolution:
    """The answer for one typed name and one kind."""
    query: str
    kind: str
    works: Tuple[Work, ...] = ()       # at most two, the likelier first; empty = search as if nobody had asked
    same_named: Tuple[Work, ...] = ()  # every work of the kind with the typed name (with `via`: related to it), `works` included
    via: Optional[Work] = None         # the work of the other kind whose relation led here
    # One per source asked: {"source", "status": "ok" | "cached" | "limited" | "failed" | "late", "detail"?}
    notes: List[dict] = field(default_factory=list, hash=False)

    @property
    def selected(self) -> bool:
        """The one gate: nothing in search may change while this is false."""
        return bool(self.works)
