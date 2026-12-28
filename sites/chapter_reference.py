"""Chapter-number references: which chapter numbers of a series exist in English, asked of
databases instead of read off a second download site.

Owns: which sources there are (SOURCES), what each is asked, and the one result shape
(Reference). Tying the series BY ID, keeping the answers and asking side by side:
works/reference.py Run, which novels/reference.py uses too. It decides nothing about
chapters: under --collapse-splits its numbers are one more peer of the list being collapsed
(sites/chapter_merger.py PeerEvidence `reference`), there without a multi-source search.

Readers: aio-dl.py (grep _chapter_reference: download, --list-chapters), aio_search_cli.py
(grep _reference_of: the best match's chapter map, --compare-chapters).
Depends on: works/ (reference; clients works/sources/mangaupdates.py, mangadex_numbers.py)
and, for Atsumaru only, that site's handler (sites/atsumaru.py, grep _database_ids).

Identity is the whole risk: a list of ANOTHER series would keep or drop real chapters. So a
series is never taken by its title alone.
  - The caller's AniList id (the series folder's, from the metadata enrichment) names the
    MangaBaka entry, and that entry names the MangaUpdates series.
  - Without one, the title look-up (works/resolve.py) must select exactly one comic.
  - A MangaDex or Atsumaru entry found by title counts only when one of ITS ids equals one of
    those. Two MangaDex entries with the id: MangaDex says nothing (user decision).
A source that cannot be tied says nothing, which is always safe: the list is then collapsed
as if the source were switched off.

Kept on disk (works/store.py "chapter_reference") for --chapter-reference-max-age-hours; the
ids for a month. When a refetch fails the old answer serves. "This series is not there" is
kept too, or every update check of a library would ask again.
Plan and measurements: sync-temp/plans/collapse-rules-reference-peers.md.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from works import http
from works.rate import Rate
from works.reference import NoMatch, Run, choose
from works.store import Store

from .chapter_merger import _extract_chapter_num

# In the order they are named to the user. Each is also a site name where the site is a
# download site (mangadex, atsumaru): Reference.numbers(exclude=) compares with handler names.
SOURCES = ("mangaupdates", "atsumaru", "mangadex")
DEFAULT_MAX_AGE_H = 168.0
DEADLINE_S = 45.0
_ATSUMARU_HITS = 5      # search hits whose page is read to compare ids
_ATSUMARU_IDS = ("anilist", "mangabaka", "manga_updates")  # of the entry's _database_ids


def parse_sources(text: Any) -> Tuple[str, ...]:
    """--chapter-reference's value: a comma list of SOURCES, in SOURCES' order, each once.
    Raises ValueError naming an unknown one (argparse shows it)."""
    return choose(text, SOURCES, "chapter reference")


@dataclass
class Reference:
    """What the references said. ``by_source``: the numbers of each source that ANSWERED for
    this series, ascending (an empty list is an answer: it lists no chapter). ``notes``: one
    per source asked, {"source", "status", "detail"?, "count"?}; status as in
    works/reference.py gather, or "skipped"."""
    by_source: Dict[str, List[float]] = field(default_factory=dict)
    notes: List[dict] = field(default_factory=list)

    def numbers(self, exclude: Iterable[str] = ()) -> Optional[List[float]]:
        """The sources' numbers as ONE list, or None when none has any. ``exclude``: site
        names that already count (the list being collapsed, its site peers): one site, one
        count. A source that answered with no number at all is left out like an empty site
        list (the rule for peers: only a list that is not empty is one), or a series with
        no release record would count as "peers exist and none lists this decimal"."""
        out = set(exclude)
        lists = [nums for source, nums in self.by_source.items() if source not in out and nums]
        return sorted({n for nums in lists for n in nums}) if lists else None


class _Run(Run):
    """One load(): works/reference.py Run with a method for each of SOURCES."""

    def __init__(self, title: str, make_request: Any, names: Any, **kw: Any) -> None:
        from .search_join import comic_key
        super().__init__(title, key=comic_key, names=lambda: names or _names(), **kw)
        self.make_request = make_request

    # ── the sources ──

    def mangaupdates(self, ids: Dict[str, str]) -> List[float]:
        from works.sources import mangaupdates as mu
        return sorted({n for row in self.releases(ids) for n in mu.numbers(row.chapter)})

    def mangadex(self, ids: Dict[str, str]) -> List[float]:
        from works.sources import mangadex_numbers as md
        from works.sources.mangaupdates import series_id
        mu = ids.get("manga_updates") or ""
        mu_forms = {mu, str(series_id(mu) or "")} - {""}
        rows = self.ask(md.BUCKET, lambda: md.entries(self.title))
        same = {e.id for e in rows
                if (ids.get("anilist") and e.anilist == ids["anilist"]) or (e.manga_updates and e.manga_updates in mu_forms)}
        if len(same) != 1:
            raise NoMatch(f"{len(same)} MangaDex entries carry this series' id")
        texts = self.ask(md.BUCKET, lambda: md.numbers(next(iter(same))))
        return sorted({n for n in map(_extract_chapter_num, texts) if n is not None})

    def atsumaru(self, ids: Dict[str, str]) -> List[float]:
        """Through the site's own handler and its own pacing: a search, the page of up to
        _ATSUMARU_HITS hits until one carries an id of this series, then its chapter list
        (every row, the locked ones too: a number exists whether or not it can be read).
        The handler's search answers [] for a body it cannot read, and its get_chapters falls
        back to partial lists; neither may be kept as an answer, so no hit at all is "no
        answer now" and the list is read through reference_numbers, which raises."""
        from . import get_handler_by_name
        from .base import NovelNotSupportedError
        from .http_session import create_http_session
        handler = get_handler_by_name("atsumaru")
        if handler is None or self.make_request is None:
            raise http.Failed("the Atsumaru handler is not available here")
        scraper = create_http_session()
        handler.configure_session(scraper, SimpleNamespace(cookies=""))
        hits = handler.search(self.title, scraper, self.make_request, limit=_ATSUMARU_HITS)[:_ATSUMARU_HITS]
        if not hits:
            raise http.Failed("the Atsumaru search gave nothing")
        for hit in hits:
            try:
                context = handler.fetch_comic_context(hit.url, scraper, self.make_request)
            except NovelNotSupportedError:
                continue
            theirs = context.comic.get("_database_ids") or {}
            if any(theirs.get(k) and theirs.get(k) == ids.get(k) for k in _ATSUMARU_IDS):
                texts = handler.reference_numbers(context, scraper)
                if not texts:
                    raise NoMatch("Atsumaru gives no full chapter list for this series")
                return sorted({n for n in map(_extract_chapter_num, texts) if n is not None})
        raise NoMatch("no Atsumaru entry carries this series' id")


def _names() -> Any:
    """The title look-up, with the comic search's own key for "the same name"."""
    from novels.titles import name_key
    from works.model import COMIC, NOVEL
    from works.resolve import Resolver

    from .search_join import comic_key
    return Resolver({COMIC: comic_key, NOVEL: name_key})


def load(
    enabled: Sequence[str],
    *,
    title: str,
    anilist_id: Any = None,
    skip: Iterable[str] = (),
    max_age_h: float = DEFAULT_MAX_AGE_H,
    make_request: Any = None,
    deadline_s: float = DEADLINE_S,
    store: Optional[Store] = None,
    rate: Optional[Rate] = None,
    names: Any = None,
    on_status: Optional[Callable[[str], None]] = None,
) -> Reference:
    """Ask the ``enabled`` sources (SOURCES names) about one series. Never raises; a source
    that fails, is not done by ``deadline_s`` or cannot tie the series says nothing.

    ``title``: the series' title on the site it is read from (the title look-up without an
    id, and the search at MangaDex and Atsumaru). ``anilist_id``: the series folder's, when
    it has one. ``skip``: sources not to ask at all, as the site being read is (asking a site
    about its own list is no second opinion). ``make_request``: the caller's site request
    function (aio-dl.py make_request); without it Atsumaru is not asked. ``names``: a
    works/resolve.py Resolver to use for the title look-up (a search has one already).
    """
    skipped = set(skip)
    asked = [s for s in SOURCES if s in set(enabled) and s not in skipped]
    out = Reference(notes=[{"source": s, "status": "skipped"} for s in SOURCES if s in set(enabled) and s in skipped])
    if not asked:
        return out
    run = _Run(title, make_request, names, anilist_id=anilist_id, max_age_h=max_age_h,
               deadline_s=deadline_s, store=store, rate=rate)
    values, notes = run.gather(asked, lambda source, ids: getattr(run, source)(ids))
    for note in notes:
        value = values.get(note["source"])
        if isinstance(value, list):
            out.by_source[note["source"]] = [float(n) for n in value]
            note["count"] = len(value)
        out.notes.append(note)
    _say(on_status, out)
    return out


def _say(on_status: Optional[Callable[[str], None]], ref: Reference) -> None:
    line = "[*] Chapter reference: " + ", ".join(
        f"{n['source']} {n['status']}" + (f" ({n['count']} numbers)" if "count" in n else "")
        + (f" [{n['detail']}]" if n.get("detail") and n["status"] not in ("ok", "cached") else "")
        for n in ref.notes)
    (on_status or (lambda m: print(m, file=sys.stderr)))(line)
