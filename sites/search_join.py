"""The comic search with a title look-up that found the series: which hits are shown, which share a
row, and in what order the rows stand.

search_orchestrator.py search_all calls this in place of its grouping by equal titles when
works/resolve.py answered in time; without an answer nothing here runs. The rules of what belongs
to a series are works/join.py's, the same as for novels. Here is only what comics have of their own:
the key of a title, the match floor, and that a site has one source in a row.
Measured on recorded searches, 2026-12 (plan search-other-names.md 3.3, 3.4;
tools/_test_join_replay_comics.py repeats it).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Sequence, Set, Tuple

from works.join import Item, Join
from works.model import Resolution

from .base import SearchHit
from .search_orchestrator import _title_merge_key, same_page

_IN_PARENS = re.compile(r"\(([^)]*)\)")
_OTHER_KIND = re.compile(r"\b(?:(novel)s?|(guide)(?:\s*book)?|(art)\s*books?|(anthology))\b", re.I)


def comic_key(title: str) -> str:
    """The key by which two titles are one name; "" compares with nothing. _title_merge_key drops
    what stands in parentheses, but a "(Novel)", "(Guide Book)", "(Artbook)" or "(Anthology)" is not
    the comic: that word stays in the key."""
    base = _title_merge_key(title)
    kinds = {next(filter(None, m)).lower() for part in _IN_PARENS.findall(title or "") for m in _OTHER_KIND.findall(part)}
    return f"{base}#{'+'.join(sorted(kinds))}" if base and kinds else base


def item(hit: SearchHit) -> Item:
    """A title that names another kind of work goes by itself alone: a "(Novel)" has the comic's
    other names too."""
    alts = () if "#" in comic_key(hit.title or "") else tuple(hit.alt_titles or ())
    return Item(hit.site, hit.url, hit.title or "", alts, tuple(hit.authors or ()), hit.year)


def join_of(found: Resolution) -> Join:
    return Join(found, comic_key)


@dataclass
class Row:
    key: tuple                                     # works/join.py Join.rows
    members: List[Tuple[float, SearchHit]] = field(default_factory=list)  # one of a site, with its title match
    by_name: Set[str] = field(default_factory=set)  # urls of those that only a name of the series brought in

    @property
    def work(self) -> Optional[int]:
        return self.key[1] if self.key[0] == "series" else None

    @property
    def unclear(self) -> bool:
        return self.key[0] == "unclear"


def rows(join: Join, scored: Sequence[Tuple[float, SearchHit]], floor: float, home: Optional[SearchHit] = None) -> List[Row]:
    """The rows of a search in display order. `scored`: every hit with its title match against the query.

    A hit is shown when its title match reaches `floor`, when its own title is a title of a hit that
    does (and then with that one's match), or when it carries a name of the series: then its match is
    0, which puts it behind every source that the query itself found (source_rank_key), so that no
    name of the database alone decides where a series is downloaded from.

    First the rows with the typed name, then those of the series, then what may be of either of two
    series, then the rest.

    `home`: the page this search started from, a pasted link or the series being downloaded. Its row
    is the first whatever the titles say, unclear or not, and it stands for its site there; what is
    known of it (author, year) helps to tell its series. It takes part though its site did not find it.
    It keeps its own link, by which its rating is stored. A result under another name that the page itself
    gives is in its row too: the database need not know that name."""
    typed = comic_key(join.found.query)
    scored = list(scored)
    at_home = None
    if home is not None:
        here = [n for n, (_s, h) in enumerate(scored) if h.site == home.site and same_page(h.url, home.url)]
        at_home = min(here, key=lambda n: scored[n][1].url != home.url, default=len(scored))
        scored[at_home:at_home + 1] = [(1.0, replace(scored[at_home][1], url=home.url) if here else home)]
    items = [item(h) for _s, h in scored]
    if home is not None:
        i, more = items[at_home], item(home)
        items[at_home] = replace(i, title=more.title or i.title, alts=(*i.alts, *more.alts), authors=(*i.authors, *more.authors), year=i.year or more.year)
    own = [comic_key(i.title) for i in items]
    anchor: Dict[str, float] = {}  # by the own titles of what the query found, and by their other names
    listed: Dict[str, float] = {}
    for i, k, (score, _h) in zip(items, own, scored):
        if score >= floor:
            anchor[k] = max(anchor.get(k, 0.0), score)
            for name in map(comic_key, i.alts):
                listed[name] = max(listed.get(name, 0.0), score)
    shown: List[tuple] = []  # (item, place, own match, match, hit, its place in the site's answer)
    for n, (i, place, k, (score, hit)) in enumerate(zip(items, join.place(items), own, scored)):
        match = score if score >= floor else anchor.get(k) if k else None
        # Another site's list of names shows what would be missing; it says nothing of a series
        # that the database knows.
        if match is None and k and not place.named:
            match = listed.get(k)
        if match is not None or place.named:
            shown.append((i, place, score, match, hit, n))
    out: Dict[tuple, Row] = {}
    exact: Set[tuple] = set()
    best: Dict[Tuple[tuple, str], tuple] = {}
    keys = join.rows([s[0] for s in shown], [s[1] for s in shown])
    first = next((k for k, s in zip(keys, shown) if s[-1] == at_home), None)
    if first is not None and first[0] != "unclear":
        named = {comic_key(t) for t in (items[at_home].title, *items[at_home].alts)} - {""}
        keys = [first if k[0] == "title" and comic_key(s[0].title) in named and not join.extends(s[0].title) else k for k, s in zip(keys, shown)]
    for key, (i, _place, score, match, hit, n) in zip(keys, shown):
        out.setdefault(key, Row(key))
        # The other names count only within the series: a sequel lists the typed name among them.
        if score >= floor and typed and typed in {comic_key(t) for t in ((i.title, *i.alts) if key[0] == "series" else (i.title,))}:
            exact.add(key)
        # A site's best: found by the query, the better match, a title that is a name of the series,
        # no "(Official Colored)" behind it, then what the site itself put first.
        rank = (n != at_home, match is None, -(match or 0.0), not join.is_name(i.title), "(" in i.title or "[" in i.title, n)
        at = key, i.site
        if at not in best or rank < best[at][0]:
            best[at] = rank, match, hit
    for (key, _site), (_rank, match, hit) in best.items():
        out[key].members.append((match or 0.0, hit))
        if match is None:
            out[key].by_name.add(hit.url)

    def order(r: Row) -> tuple:
        band = 0 if r.key in exact and not r.unclear else 1 if r.work is not None else 2 if r.unclear else 3
        return r.key != first, band, -max(m for m, _h in r.members), -len(r.members), min((h.site, h.url) for _m, h in r.members)
    for r in out.values():
        r.members.sort(key=lambda m: (-m[0], m[1].site, m[1].url))
    return sorted(out.values(), key=order)


def only_match(join: Join, found: Sequence[Row]) -> bool:
    """Whether the first row is the typed series beyond doubt: the database has the typed name for one
    comic only (not merely for a novel that led to one), its row is the first, and no other row holds a
    source of just that title. Device Sync may download it into a folder unasked
    (UI-source/src/components/sync/findView.js matchReady, which also wants two sites)."""
    typed = comic_key(join.found.query)
    return bool(found) and found[0].work is not None and join.found.via is None and len(join.found.same_named) == 1 and not any(
        typed == comic_key(h.title or "") for r in found[1:] for _m, h in r.members)
