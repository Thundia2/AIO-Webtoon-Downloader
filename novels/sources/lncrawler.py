"""Novels on lncrawler.monster, through its JSON API. The site stores copies of many other
sites ("sources") under one novel, and beside them its own copy of published volumes
(source "lncrawler", here the house copy). These are two series:

- House copy: id "{uuid}-house", form LIGHT, a unit is a whole volume that is put together
  here from its rows, each a file of the volume's EPUB. A sid is the name that the file gives
  the volume ("v7", "fanbook-v2"), so another upload or title is still the same volume.
- Mirrors: id "{uuid}", an edition for each usable English source, sid = the row's id.

Links: /novels/{slug}[/{source}[/chapterlist | /gallery | /chapter/{place}]]. The site
ignores a fragment, and ours keeps the two series apart: ".../lncrawler#novel={uuid}" and
"/novels/{slug}#mirrors={uuid}". A bare link means the house copy where there is one. The
API knows slugs only, and slugs change; the uuid shows when one has gone to another novel.

The API (every request needs "Accept: application/json", or a web page comes back):
- /novels/{slug}/   id, slug of today, sources. It has no title of its own.
- /novels/{slug}/{source}/   title, authors, synopsis, cover.
- /novels/{slug}/{source}/chapters/?page=&page_size=500   500 is the most it gives.
- /novels/{slug}/{source}/chapter/{place}/   `body` (HTML), `images_path`.
- /novels/search/?query=&languages=en   one source of each novel, the "suggested" one.

Facts that cost something to get wrong:
- `id` names a row for good; `chapter_id` is only its place in today's list, and the place is
  what a text is asked by. So a text is taken only when it names the row's id.
- A page past the end is the last page again.
- A source can be listed with all its rows and have null for every text, or a shop's preview
  as a chapter. No field tells, so some texts are read before it is offered (vet).
- A row with `has_content` false answers 404, and can be filled later. Nothing is locked.
- `volume` is a running number, and often an invented one (a "volume" for every 100
  chapters). The true one stands in `url`. In a source with the latest volume first, the
  list as a whole runs backwards but for the order inside each volume (_in_order).
- The house copy has some volumes twice, from two shops, and fan books in between.
- Equal chapter counts do not mean the same translation: never mix sources.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, NamedTuple, Optional, Tuple
from urllib.parse import quote, urlencode, urlsplit

from novels import clean, markup
from novels.search import Hit
from novels.sources import LIGHT, UNKNOWN, BadBody, Edition, Gone, Net, Page, Rules, Series, Source, SourceError, best_edition
from novels.sources.lnori import plain_tags, printed  # both read the same publishers' markup
from novels.text import words
from novels.titles import volume_of

_SITE = "https://lncrawler.monster"
_API = "https://api.lncrawler.monster"
_JSON = {"Accept": "application/json"}
_HOUSE = "lncrawler"
_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_TESTED = 4   # mirrors, with two requests each
_MUCH_LONGER = 1.15  # than the next list: then its rows are counted
_TEASER = 200  # words; the preview that was met has 126

# Why a source is not offered. The names are those of _bare. A list of our own and not the
# registry's: a site added there must not take the translation away from a book that has it.
_LEFT_OUT = (
    ("this app reads the site itself", re.compile(r"lnori|novelbuddy|novelarchive")),
    ("the site does not want to be copied", re.compile(r"lightnovelto$|woopread|bunkobon|asurascans|toasteful|seireitranslations")),
    ("a shop, with previews for chapters", re.compile(r"^(?:m?webnovelcom|tapas|wuxiaworldcom|goodnovel|dreame|radish|yonder|bookwalker|jnovelclub)")),
    ("a site for comics", re.compile(r"manga|manhwa|manhua|webtoon|comic|toon")))

_FILE = re.compile(r"local://([^/]+)\.epub(?:/|$)", re.I)
_NUMBERED = re.compile(r"(?P<story>.*?)[\s-]*\bvolume\s+(?P<n>\d+(?:\.\d+)?)(?!\w)(?P<rest>.*)|(?P<story2>.*?)\s+(?P<n2>\d+(?:\.\d+)?)", re.I)
_FURNITURE = re.compile(r"(?:\w+ )?newsletter(?: sign-?up)?|title ?page|(?:table of )?contents(?: page)?|(?:epub )?nav(?:igation)?", re.I)
_VOLUME = re.compile(r"[/-]vol(?:ume)?-?(\d+)(?!\d)", re.I)
_CREDITS = re.compile(r"(?: ?(?:translator|editor|proofreader)s? ?: ?[\w.&'-]+(?:,? [\w.&'-]+){0,3}){1,3}", re.I)


def _line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _bare(slug: str) -> str:
    """One name for "www-novelhall-com", "novelhallcom" and "wwwnovelhallcom"."""
    return re.sub(r"[\W_]+", "", slug.lower()).removeprefix("www")


def _why_not(slug: str) -> str:
    return next((why for why, names in _LEFT_OUT if names.search(_bare(slug))), "")


def _is_ai(source: dict) -> bool:
    """No field says it."""
    return "mtl" in _bare(source["source_slug"]) or bool(re.search(r"\bMTL\b", str(source.get("title") or "")))


def _house_title(title: str) -> str:
    """"Log Horizon,lightnovel", "Rokka, (light novel) (Rokka (Light Novel))"."""
    return re.sub(r"[\s,]*\((?:light )?novel\).*$|,?\s*lightnovel$", "", title, flags=re.I).strip() or title


def _slug(s: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", clean.fold(s)))


# -- the house copy ------------------------------------------------------------------------

class _Row(NamedTuple):
    id: str
    place: int
    title: str


class _Volume(NamedTuple):
    sid: str
    name: str       # "Volume 7", "Fanbook 2"
    label: str      # "Volume 7: Side Colors"
    rest: str       # what the file's name has behind the number
    rows: List[_Row]


def _subtitle(title: str, number: float) -> str:
    """What the title of a volume says beyond the series and the volume's number."""
    v = volume_of(title)
    if v is None:  # "The Marches King", but not "Sword Art Online Progressive 7"
        return "" if re.search(r"\d\W*$", title) else title
    return v.subtitle or (f"{v.arc[1]} Volume {v.number:g}" if v.arc[1] and v.number != number else "")


def _volumes(rows: List[dict]) -> Tuple[List[_Volume], List[str], int]:
    """(the volumes in the site's order, names of those it has twice, rows without a text).
    The files are named "Story - Volume 07 [Publisher][Shop].epub", "Story - Fanbook 01 [...]"
    or "Story - Complete [...]"; the story that most of them have is the series' own."""
    files: Dict[str, List[dict]] = {}
    for r in rows:
        m = _FILE.match(str(r.get("url") or ""))
        if not m:
            raise SourceError("lncrawler.monster names its volumes in a way that this version does not know")
        files.setdefault(m[1], []).append(r)
    named = []
    for file in files:
        stem = _line(re.sub(r"\[[^\]]*\]", " ", file))
        m = _NUMBERED.fullmatch(stem)
        story, n, rest = (m["story"] or m["story2"] or "", m["n"] or m["n2"], m["rest"] or "") if m else (stem, None, "")
        named.append((story.strip(" -"), n, rest.strip(" -")))
    main = Counter(story for story, _n, _rest in named).most_common(1)[0][0]
    out: Dict[str, _Volume] = {}
    twice, holes = [], 0
    for (story, n, rest), listed in zip(named, files.values()):
        kept = [r for r in listed if not _FURNITURE.fullmatch(_line(r.get("title")))]
        holes += sum(not r.get("has_content") for r in kept)
        mine = [_Row(str(r["id"]), r["chapter_id"], _line(r.get("title"))) for r in kept if r.get("has_content")]
        side = "" if story == main else story.removeprefix(main).strip(" -") or story
        title = _line(listed[0].get("volume_title"))
        if n:
            number = float(n)
            sid, name = "-".join(filter(None, (_slug(side), f"v{number:g}"))), f"{side or 'Volume'} {number:g}"
            subtitle = _subtitle(title, number)
        else:
            sid, name, subtitle = _slug(side or story) or "book", title or side or story, ""
        if sid in out and rest and out[sid].rest and _slug(rest) != _slug(out[sid].rest):
            sid, name = f"{sid}-{_slug(rest)}", f"{name} - {rest}"  # another book of this number
        v = _Volume(sid, name, f"{name}: {subtitle}" if subtitle else name, rest, mine)
        if sid in out:
            twice.append(name)
        if mine and (sid not in out or len(mine) > len(out[sid].rows)):
            out[sid] = v
    return list(out.values()), list(dict.fromkeys(twice)), holes


def _file_blocks(body: str) -> list:
    """A row of the house copy. Files of the book that its list of contents does not name
    are joined onto the one before with an <hr>, which is no scene break."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(body, "lxml")
    for hr in soup.select("body > hr"):
        if "p" not in {x.name for x in (hr.find_previous_sibling(), hr.find_next_sibling()) if x}:
            hr.decompose()
    plain_tags(soup, soup)
    return markup.html_blocks(str(soup))


# -- the mirrors ---------------------------------------------------------------------------

_NOTHING = "lncrawler.monster has no English copy of this novel that can be used."


def _not_offered(left: Dict[str, List[str]]) -> List[str]:
    """{why: names} as a remark, or none."""
    said = "; ".join(f"{', '.join(names)} ({why})" for why, names in left.items())
    return [f"Copies that are not offered: {said}."] if said else []


def _label(r: dict) -> str:
    """"1 Chapter 1 - Crimson 4 years ago" without what the origin's list had around it, and
    "Ch 1", which stands in every volume, with its volume."""
    title = re.sub(r"^\d+ (?=Chapter\b)|\s+\d+ (?:second|minute|hour|day|week|month|year)s? ago$", "", _line(r.get("title")))
    volume = _VOLUME.search(str(r.get("url") or ""))
    return f"Vol {volume[1]} {title}" if volume and re.fullmatch(r"Ch(?:apter)?\b[\s\d.]*", title) else title


_BOOK = re.compile(r"\b(?:vol(?:ume)?|book)\b\.?\s*(\d+)", re.I)
_CHAPTER = re.compile(r"\b(?:ch(?:apter)?|episode|ep)\b\.?\s*(\d+(?:\.\d+)?)", re.I)
# Behind the number: "300-303 Title", "300 - 303"; not "1 - 1: Title" or "5 - 100 Years".
_TO = re.compile(r"[-\u2013~](\d+)(?![\d.]*\d)|\s*[-\u2013~]\s*(?:ch(?:apter)?\.?\s*)?(\d+)\s*$", re.I)


def _distinct(labels: List[str]) -> int:
    """How many chapters a list really has: (book, number) pairs, without the rows that stand for
    a range of chapters and without repeated ones. Where the numbers begin at 1 again a new book
    begins, unless that row's name was there before or this happens once, without names: that is
    the same novel twice (1 to 1319, then 1 to 1648). A row without a number counts by its words."""
    found, names, books, last, named = set(), set(), [set()], 0.0, False
    for label in labels:
        words, chapter = _line(label).casefold(), _CHAPTER.search(label)
        if not chapter:
            found.add(words)
            continue
        number, to = float(chapter[1]), _TO.match(label, chapter.end())
        if to and number < int(to[1] or to[2]) <= number + 100:
            continue
        name, book = chapter.end() < len(label.rstrip()), _BOOK.search(label)
        if name:
            if words in names:
                continue
            names.add(words)
        if book:
            found.add((book[1], number))
            continue
        if number <= 1 < last:
            books.append(set())
            named = named or name
        last = number
        books[-1].add(number)
    if len(books) == 2 and not named:
        books = [books[0] | books[1]]
    return len(found) + sum(map(len, books))


def _in_order(rows: List[dict]) -> List[dict]:
    """In a list that falls from volume to volume the volumes are turned around. One that
    starts over at 1 for a second arc falls once and is left as it is."""
    found = [_VOLUME.search(str(r.get("url") or "")) for r in rows]
    if not all(found):
        return rows
    at = [int(m[1]) for m in found]
    steps = [b - a for a, b in zip(at, at[1:]) if a != b]
    if sum(s < 0 for s in steps) <= len(steps) / 2:
        return rows
    return [r for _n, r in sorted(zip(at, rows), key=lambda x: x[0])]


def _untitled(blocks: list, title: str) -> Tuple[list, list]:
    """(blocks, removed) without what is certainly not the chapter's: the heading that the
    site puts before every text, the credits under it, and Baka-Tsuki's links at the end."""
    removed = []
    if blocks and blocks[0][0] == "h" and _line(blocks[0][2]) == title:
        removed, blocks = [["title", title]], blocks[1:]
    for b in [b for b in blocks[:5] if b[0] == "p" and _CREDITS.fullmatch(_line(b[2]))]:
        removed.append(["credits", b[2]])
        blocks.remove(b)
    end = next((n for n, b in enumerate(blocks) if b[1] == "footnote"), len(blocks))  # the notes stand behind the links
    links = next((n for n in range(max(0, end - 3), end) if blocks[n][2] == "Return to Main Page"), end)
    return blocks[:links] + blocks[end:], removed + [["site line", b[2]] for b in blocks[links:end]]


def _pictures(blocks: list, path: Any) -> Tuple[list, int]:
    """(blocks with whole addresses, number of pictures that the site gives none for)."""
    out, lost = [], 0
    for b in blocks:
        if b[0] == "img":
            file = b[1].rsplit("/", 1)[-1]
            b[2] = "" if b[2] == file else b[2]
            if not re.match(r"https?://", b[1]):
                if not path:
                    lost += 1
                    continue
                b[1] = f"{str(path).rstrip('/')}/{file}"
        out.append(b)
    return out, lost


class LnCrawler(Source):
    site = "lncrawler"
    keeps = frozenset({"italics"})  # of the mirrors; the house copy has pictures too (search)
    rules = Rules(lines=(re.compile(r"please report us if you find any errors so we can fix it asap!"),))

    def __init__(self) -> None:
        self._held: Optional[dict] = None  # of a volume that failed, so that a second ask repeats only the rest

    # -- requests --
    def _ask(self, net: Net, path: str) -> dict:
        data = net.json(f"{_API}/novels/{path}", _JSON)
        if not isinstance(data, dict):
            raise BadBody("lncrawler.monster did not answer as expected")
        return data

    def _list(self, slug: str, source: str, net: Net) -> List[dict]:
        rows: List[dict] = []
        page, pages = 0, 1
        while page < pages:
            page += 1
            d = self._ask(net, f"{slug}/{source}/chapters/?page={page}&page_size=500")
            some, pages = d.get("chapters"), d.get("total_pages")
            if not isinstance(some, list) or not isinstance(pages, int) or d.get("current_page") != page or d.get("source_slug") != source:
                raise SourceError("lncrawler.monster did not answer with its chapter list")
            rows += some
        if not d.get("count") == len(rows) == len({r["id"] for r in rows}):
            raise SourceError(f"lncrawler.monster returned {len(rows)} of {d.get('count')} chapters")
        return rows

    def _chapter(self, slug: str, source: str, place: int, sid: str, net: Net) -> dict:
        try:
            d = self._ask(net, f"{slug}/{source}/chapter/{place}/")
        except Gone as e:  # also said of a row that is listed and will be filled again
            raise BadBody("lncrawler.monster has no text for it at present") from e
        if str(d.get("id")) != sid:
            raise BadBody("lncrawler.monster answered with another chapter")
        if not isinstance(d.get("body"), str) or not d["body"].strip():
            raise BadBody("lncrawler.monster returned no text")
        return d

    # -- links --
    @staticmethod
    def _link(url: str) -> Tuple[str, str, str]:
        """(slug, "house" | "mirrors" | "" for the one that there is, the id that our own links name)."""
        u = urlsplit(url)
        parts = [p for p in u.path.split("/") if p]
        if len(parts) < 2 or parts[0] != "novels" or parts[1] == "search":
            raise SourceError("this is not a link to a novel on lncrawler.monster")
        kind, _, novel = u.fragment.partition("=")
        ours = {"novel": "house", "mirrors": "mirrors"}.get(kind, "")
        named = "house" if parts[2:3] == [_HOUSE] else "mirrors" if parts[2:] else ""
        return quote(parts[1], safe="%"), ours or named, novel if ours else ""

    def same(self, a: str, b: str) -> bool:
        """A search result can come without its kind or its id (search `other`)."""
        try:
            (slug, kind, sid), (slug_b, kind_b, sid_b) = self._link(a), self._link(b)
        except SourceError:
            return False
        return (sid == sid_b if sid and sid_b else slug == slug_b) and (not kind or not kind_b or kind == kind_b)

    def series(self, url: str, net: Net) -> Series:
        slug, kind, wanted = self._link(url)
        novel = self._ask(net, f"{slug}/")
        sid, slug, sources = novel.get("id"), novel.get("slug"), novel.get("sources")
        if not _ID.fullmatch(str(sid)) or not slug or not isinstance(sources, list):
            raise SourceError("lncrawler.monster did not return this novel")
        if wanted and sid != wanted:
            raise Gone("this address on lncrawler.monster now leads to another novel")
        if novel.get("is_dmca"):
            raise SourceError("lncrawler.monster has taken this novel down")
        novel["slug"] = quote(slug)
        sources = [s for s in sources if s.get("language") == "en" and not s.get("is_disabled") and s.get("available_chapters_count")]
        house = any(s["source_slug"] == _HOUSE for s in sources)
        mirrors = [s for s in sources if s["source_slug"] != _HOUSE]
        if kind == "house" and not house:
            raise Gone("lncrawler.monster has no volumes of its own of this novel")
        return self._house(novel, mirrors, net) if house and kind != "mirrors" else self._mirrors(novel, mirrors, house, net)

    @staticmethod
    def _address(slug: str, sid: str, house: bool) -> str:
        return f"{_SITE}/novels/{slug}/{_HOUSE}#novel={sid}" if house else f"{_SITE}/novels/{slug}#mirrors={sid}"

    def _about(self, slug: str, source: str, net: Net) -> dict:
        d = self._ask(net, f"{slug}/{source}/")
        if d.get("source_slug") != source or not _line(d.get("title")):
            raise SourceError("lncrawler.monster did not return this novel")
        synopsis = markup.html_text(str(d.get("synopsis") or ""))
        return dict(
            title=_line(d["title"]), authors=list(dict.fromkeys(filter(None, map(_line, d.get("authors") or [])))),
            description="" if synopsis.startswith("Converted from EPUB files") else synopsis, tags=list(map(_line, d.get("tags") or [])),
            status=None if d.get("status") == "Unknown" else d.get("status"), cover=d.get("cover_url") or None)

    # -- the two kinds of series --
    def _house(self, novel: dict, mirrors: List[dict], net: Net) -> Series:
        about = self._about(novel["slug"], _HOUSE, net)
        volumes, twice, holes = _volumes(self._list(novel["slug"], _HOUSE, net))
        about["title"] = _house_title(about["title"])
        # The creators of every file: "Jyuu Ayakura", "Isuna Hasekura and Jyuu Ayakura".
        about["authors"] = list(dict.fromkeys(n for a in about["authors"] for n in filter(None, map(_line, re.split(r",|\band\b", a)))))
        more = any(not _why_not(s["source_slug"]) for s in mirrors)
        return Series(
            id=f"{novel['id']}-house", url=self._address(novel["slug"], novel["id"], True), form=LIGHT, **about,
            editions=[Edition("", "LNCrawler", len(volumes), first=volumes[0].label, last=volumes[-1].label)] if volumes else [],
            extra={"slug": novel["slug"], "volumes": {v.sid: v for v in volumes}},
            remarks=[*([f"On this site twice, the longer one is taken: {', '.join(twice)}."] if twice else []),
                     *([f"Parts of its volumes that have no text on this site, left out: {holes}."] if holes else []),
                     *([f"The site also has copies from other sites, in chapters: {self._address(novel['slug'], novel['id'], False)}"] if more else [])])

    def _mirrors(self, novel: dict, sources: List[dict], house: bool, net: Net) -> Series:
        """Every mirror that may be usable, by size. `vet` reads some texts of them."""
        left: Dict[str, List[str]] = {}
        usable = []
        for s in sources:
            why = _why_not(s["source_slug"])
            left.setdefault(why, []).append(s["source_name"]) if why else usable.append(s)
        # The oldest import first among equals: the choice must not change from run to run.
        usable.sort(key=lambda s: (-s["available_chapters_count"], s["id"]))
        remarks = [f"The site also has whole volumes of its own: {self._address(novel['slug'], novel['id'], True)}"] if house else []
        if not usable:
            raise SourceError(" ".join([_NOTHING, *_not_offered(left), *remarks]))
        return Series(
            id=novel["id"], url=self._address(novel["slug"], novel["id"], False), form=UNKNOWN, remarks=remarks,
            editions=[Edition(s["source_slug"], s["source_name"], s["available_chapters_count"], ai=_is_ai(s)) for s in usable],
            extra={"slug": novel["slug"], "sources": {s["source_slug"]: s for s in usable}, "left": left},
            **self._about(novel["slug"], usable[0]["source_slug"], net))

    def vet(self, series: Series, saved: Optional[str], net: Net) -> None:
        if series.form == LIGHT:
            return
        left = {why: list(names) for why, names in series.extra["left"].items()}
        kept, tested = [], 0
        for e in series.editions:
            s = series.extra["sources"][e.id]
            if e.id != saved:
                if tested == _TESTED:
                    left.setdefault(f"only the {_TESTED} largest are tested", []).append(e.name)
                    continue
                tested += 1
                first = self._sound(series.extra["slug"], s, net)
                if first is None:
                    left.setdefault("its texts are empty or only a preview", []).append(e.name)
                    continue
                last = s.get("latest_available_chapter") or {}
                fro, to = (_VOLUME.search(str(r.get("url") or "")) for r in (first, last))
                if not (fro and to and int(fro[1]) > int(to[1])):  # backwards: then neither is what it looks like
                    e.first, e.last = _label(first), _label(last)
            kept.append(e)
            if s["chapters_count"] > e.count:
                series.remarks.append(f"{e.name}: listed chapters that have no text on this site, left out: {s['chapters_count'] - e.count}.")
        series.remarks += _not_offered(left)
        if not kept:
            raise SourceError(" ".join([_NOTHING, *series.remarks]))
        series.editions = kept
        # The longest list is the one a download takes. When it is much longer than the next one,
        # that may be repeated rows and ranges (once 3093 rows for 1648 chapters).
        first = None if saved is not None else best_edition(kept)
        others = [e.count for e in kept if first and e is not first and e.ai == first.ai]
        if others and first.count > _MUCH_LONGER * max(others):
            try:
                rows = series.extra.setdefault("lists", {})[first.id] = self._list(series.extra["slug"], first.id, net)
            except SourceError:
                return  # a run that wants this list will say so
            first.distinct = _distinct([_label(r) for r in rows if r.get("has_content")])

    def _sound(self, slug: str, source: dict, net: Net) -> Optional[dict]:
        """Its first chapter, {} when that one has no text at present; None for a source
        without texts. The other place that is read is a power of two, between 3/8 and 3/4 of
        the list: it stays the same while chapters are added, or one that is short by nature
        would take the source away for a while. A hole says nothing; two of them do."""
        n, first, holes = source["chapters_count"], {}, 0
        middle = 1 << max(0, (3 * n // 4).bit_length() - 1)
        places = sorted({1, middle})
        for place in places:
            try:
                d = self._ask(net, f"{slug}/{source['source_slug']}/chapter/{place}/")
            except Gone:
                holes += 1
                continue
            if "body" not in d:
                raise BadBody("lncrawler.monster did not answer as expected")
            blocks = markup.html_blocks(d["body"] or "")
            if not blocks or place == middle and words(blocks) < _TEASER and not any(b[0] == "img" for b in blocks):
                return None
            first = d if place == 1 else first
        return first if holes < len(places) else None

    def units(self, series: Series, edition: str, net: Net) -> List[dict]:
        if series.form == LIGHT:
            return [{"sid": v.sid, "label": v.label, "volume": v.name, "state": "open"} for v in series.extra["volumes"].values()]
        rows = series.extra.get("lists", {}).pop(edition, None) or self._list(series.extra["slug"], edition, net)
        rows = [r for r in rows if r.get("has_content")]
        series.extra["places"] = {str(r["id"]): (edition, r["chapter_id"]) for r in rows}
        return [{"sid": str(r["id"]), "label": _label(r) or f"Chapter {r['chapter_id']}", "volume": "", "state": "open"} for r in _in_order(rows)]

    def facts(self, series: Series, edition: str) -> Dict[str, Any]:
        return {"parts": {sid: len(v.rows) for sid, v in series.extra["volumes"].items()}} if series.form == LIGHT else {}

    # -- texts --
    def text(self, series: Series, row: dict, net: Net) -> Page:
        slug, sid = series.extra["slug"], row["sid"]
        if series.form == LIGHT:
            v = series.extra["volumes"].get(sid)
            if v is None:
                raise Gone("lncrawler.monster does not have this volume")
            return self._volume(slug, v, net)
        at = series.extra.get("places", {}).get(sid)
        if at is None:
            raise Gone("lncrawler.monster does not list this chapter")
        d = self._chapter(slug, *at, sid, net)
        blocks = markup.html_blocks(markup.footnotes(d["body"]) if 'href="#' in d["body"] else d["body"])
        blocks, removed = _untitled(blocks, _line(d.get("title")))
        blocks, lost = _pictures(blocks, d.get("images_path"))
        if not blocks:
            raise BadBody("lncrawler.monster returned an empty page")
        return Page(blocks, ident=sid, removed=removed, remarks=[f"pictures of it that are not on this site: {lost}"] if lost else [])

    def _part(self, slug: str, r: _Row, net: Net) -> Tuple[list, list, int]:
        """(blocks, removed, lost pictures) of one row, cleaned: its first and last lines
        cannot be found again in the volume. Its title is the only heading in it."""
        d = self._chapter(slug, _HOUSE, r.place, r.id, net)
        blocks, lost = _pictures(_file_blocks(d["body"]), d.get("images_path"))
        blocks, removed = clean.clean_part(blocks, r.title, rules=self.rules)
        for b in blocks:
            if b[0] == "h":
                b[0], b[3] = "p", [[0, len(b[2]), "b"]]
        if r.title and words(blocks):
            blocks.insert(0, ["h", "", r.title, []])
            if not any(rule == "title" for rule, _t in removed):  # it can be printed in pieces
                again = printed(blocks, 0)
                removed += [["title", blocks[n][2]] for n in sorted(again)]
                blocks = [b for n, b in enumerate(blocks) if n not in again]
        return blocks, removed, lost

    def _volume(self, slug: str, v: _Volume, net: Net) -> Page:
        if self._held is None or self._held["of"] != (slug, v.sid):
            self._held = {"of": (slug, v.sid), "rows": {}, "again": False}
        got, missed = self._held["rows"], []
        for r in v.rows:
            if r.id not in got:
                try:
                    got[r.id] = self._part(slug, r, net)
                except BadBody:
                    missed.append(r.title)
        if missed and (not self._held["again"] or 2 * len(missed) > len(v.rows)):
            self._held["again"] = True
            raise BadBody(f"{len(missed)} of its {len(v.rows)} parts were not to be had")
        self._held = None
        parts = [got[r.id] for r in v.rows if r.id in got]
        blocks = [b for part in parts for b in part[0]]
        if not blocks:
            raise BadBody("there is nothing in any of its parts")
        lost = sum(part[2] for part in parts)
        return Page(blocks, parts=len(parts), lacking=bool(missed), removed=[x for part in parts for x in part[1]], remarks=[
            *([f"parts of it were not to be had: {', '.join(missed)}"] if missed else []),
            *([f"pictures of it that are not on this site: {lost}"] if lost else [])])

    # -- search --
    def search(self, query: str, net: Net) -> List[Hit]:
        d = self._ask(net, "search/?" + urlencode({"query": query, "page": 1, "page_size": 50, "languages": "en"}))
        found = d.get("results")
        if not isinstance(found, list) or not found and d.get("count") != 0:
            raise SourceError("lncrawler.monster did not answer the search")
        out = []
        for h in found:
            s = h["suggested_source"]
            if not s.get("available_chapters_count") or h.get("is_dmca"):
                continue
            house, title = s["source_slug"] == _HOUSE, _line(s.get("title"))
            # A hit tells of one source only. If that is one we leave out, a bare link finds what else there is.
            other = not house and bool(_why_not(s["source_slug"]))
            out.append(Hit(
                site=self.site, url=f"{_SITE}/novels/{quote(h['slug'])}" if other else self._address(quote(h["slug"]), h["id"], house),
                title=_house_title(title) if house else title, form=LIGHT if house else UNKNOWN,
                count=None if house or other else s["available_chapters_count"],  # the house copy's rows are no volumes
                ai=not other and _is_ai(s), authors=[a for a in map(_line, s.get("authors") or []) if a][:4], cover=s.get("cover_min_url") or None,
                keeps=["italics", "pictures"] if house else None))
        return out
