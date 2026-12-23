"""Web novels on weebsread.com, a Blogger blog, through its JSON feed.

Links: /{year}/{month}/{slug}.html, for a novel as for a chapter. A novel is a post with the
label "novel", a chapter one with "chapter", and both carry the label of their novel. The
terms allow reading the chapters for personal use and forbid scraping or collecting them to
make or share another archive.

The feed (https://www.weebsread.com/feeds/posts; robots.txt closes only /search and
/share-widget). `summary` has the first 350 letters of a post, `default` the whole of it:
- /default/-/novel   every novel with author, synopsis and cover (23, 430 KB), and in
  `category` every label of the blog.
- /summary/-/{label}/chapter   the chapter list, newest first. The site's own list is made of it.
- /default/{post id}   one chapter.
- /default?path=/{year}/{month}/{slug}.html   the post of a link, to find a chapter's novel.

Facts that cost something to get wrong:
- An answer has 150 posts or fewer (119 of 237 was one), whatever was asked for, and its
  `next` link jumps over the rest. Only openSearch$totalResults says how many there are.
- A label that does not exist, also one in other letter case, is a 200 with no posts. One
  novel's own label is misspelt; the one of its chapters is the title without its signs.
- The dates are not the reading order: the number in the title is. The heading in the text
  has the chapter's name, and in one novel a number that is one too high.
- Chapters get posted again, under a new id, and some stand there twice.
- The labels "completed" and "dropped" stay on novels that get new chapters every day. They
  are shown as they are: Check All covers finished novels, too (user decision 2026-12-20).
- Nothing says how a translation was made, or how many words a chapter has.
"""
from __future__ import annotations

import math
import re
from contextlib import contextmanager
from html import unescape
from typing import Iterator, List, Tuple
from urllib.parse import quote, urlsplit

from novels import markup
from novels.search import Hit
from novels.sources import WEB, BadBody, Edition, Net, Page, Series, Source, SourceError
from novels.titles import split_title

_SITE = "https://weebsread.com"
_FEED = "https://www.weebsread.com/feeds/posts"  # the bare host leads there
_LINK = re.compile(r"/\d{4}/\d\d/[\w-]+\.html")
_HEADING = r"(?:Chapter|Episode)\s+\d+(?:\.\d+)?\s*[:.\u2013\u2014-]?\s*(?P<name>\S.*?)\s*"
# The start of a text in `summary`: of some posts with their line breaks, of others in one piece.
_OPENING = re.compile(rf"\s*(?:Translation by\b[^\n]*\n\s*)?{_HEADING}(?:\n|Translation by ?:)")
_CREDIT = re.compile(r"Translation by ?:.{0,60}")  # "Translation by : <name> || Part of Weebsread" and an emoji


@contextmanager
def _as_expected() -> Iterator[None]:
    try:
        yield
    except (LookupError, TypeError, AttributeError, ValueError) as e:
        raise BadBody(f"weebsread.com did not answer as expected ({type(e).__name__}: {e})") from e


def _line(value: str) -> str:
    return " ".join(unescape(value).replace("\u200b", "").split())


def _letters(value: str) -> str:
    return re.sub(r"[\W_]+", "", value).casefold()


def _id(post: dict) -> str:
    return re.search(r"\.post-(\d+)$", post["id"]["$t"])[1]


def _path(post: dict) -> str:
    return [urlsplit(x["href"]).path for x in post["link"] if x["rel"] == "alternate"][0]


def _labels(post: dict) -> List[str]:
    return [c["term"] for c in post["category"]]


def _posts(net: Net, kind: str, labels: List[str]) -> Tuple[List[dict], List[str]]:
    """(all posts that have one of the labels, all labels of the blog). A label is asked for
    with its second one: "X/chapter"."""
    found, known = {}, []
    for label in labels:
        got, total = [], None
        while total is None or len(got) < total:
            feed = net.json(f"{_FEED}/{kind}/-/{label}?alt=json&start-index={len(got) + 1}&max-results=150")["feed"]
            posts, before, total = feed.get("entry", []), total, int(feed["openSearch$totalResults"]["$t"])
            got += posts
            if before not in (None, total) or not posts and len(got) < total:
                raise SourceError("the list of weebsread.com changed or broke off while it was read")
        if len({_id(p) for p in got}) != total:
            raise SourceError(f"weebsread.com returned {len({_id(p) for p in got})} posts instead of {total}")
        found.update((_id(p), p) for p in got)
        known = _labels(feed)
    if not found:
        raise SourceError("weebsread.com returned an empty list")
    return list(found.values()), known


def _chapter_labels(novel: dict, known: List[str]) -> List[str]:
    """Those of the blog's labels that are the novel's title; its own ones when none is. The
    site's code also provides for "<label>-1" and so on, for very long novels."""
    title = _letters(novel["title"]["$t"])
    return ([x for x in known if title == _letters(re.sub(r"-\d+$", "", x))]
            or [x for x in _labels(novel) if x not in ("novel", "featured", "completed", "dropped")])


def _rows(posts: List[dict]) -> Tuple[List[dict], List[float]]:
    """(the rows in reading order, their numbers). Posts without a number, of which there are
    none yet, come last. Of two posts with the same text the older one is the row."""
    rows, numbers, seen = [], [], set()
    listed = []
    for p in posts:
        title = _line(p["title"]["$t"])
        m = re.search(r" - Chapter (\d+(?:\.\d+)?)$", title)
        listed.append((float(m[1]) if m else math.inf, p["published"]["$t"], _id(p), title, unescape(p["summary"]["$t"]).replace("\u200b", "")))
    for number, _date, sid, title, opening in sorted(listed):
        if (number, _letters(opening)[:150]) in seen:
            continue
        seen.add((number, _letters(opening)[:150]))
        label, named = title.rsplit(" - ", 1)[-1], _OPENING.match(opening)
        if number < math.inf:
            label = f"Chapter {number:g}" + (f": {_line(named['name'])}" if named else "")
        rows.append({"sid": sid, "label": label, "volume": "", "state": "open"})
        numbers.append(number)
    return rows, numbers


def _missing(numbers: List[float]) -> List[str]:
    have = sorted({int(n) for n in numbers if n < math.inf})
    gaps = [f"{a + 1}-{b - 1}" if b - a > 2 else f"{a + 1}" for a, b in zip([0, *have], have) if b - a > 1]
    one = len(gaps) == 1 and "-" not in gaps[0]
    return [f"Chapter{'' if one else 's'} {', '.join(gaps)} {'is' if one else 'are'} missing on this site."] if gaps else []


class _About:
    """What a novel's post says of it."""

    def __init__(self, novel: dict) -> None:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(novel["content"]["$t"], "lxml")
        self.title, self.url = _line(novel["title"]["$t"]), _SITE + _path(novel)
        author, cover, names, synopsis = map(soup.select_one, (".hero-content h1 + p span", "img[src]", "#novel-alt-names-extra", "#synopsis .prose"))
        self.authors = [_line(author.text)] if author and _line(author.text) not in ("", "Unknown") else []
        self.cover = cover and cover["src"]
        # One name a line, with a comma behind it; names have commas of their own.
        self.names = list(dict.fromkeys(filter(None, (_line(x).rstrip(",") for x in names.text.splitlines())))) if names else []
        self.description = markup.html_text(str(synopsis)) if synopsis else ""
        self.tags = [_line(x.text) for x in soup.select(".genre-tag")]


class Weebsread(Source):
    site = "weebsread"
    whole_list = True

    def series(self, url: str, net: Net) -> Series:
        path = urlsplit(url).path
        if not _LINK.fullmatch(path):
            raise SourceError("this is not a link to a novel on weebsread.com")
        with _as_expected():
            novels, known = _posts(net, "default", ["novel"])
            novel = next((n for n in novels if _path(n) == path), None)
            if novel is None:
                linked = set(_labels(net.json(f"{_FEED}/default?path={path}&alt=json")["feed"]["entry"][0]))
                novel = next((n for n in novels if linked & set(_chapter_labels(n, known))), None)
            if novel is None:
                raise SourceError("this is not a link to a novel on weebsread.com")
            posts, _known = _posts(net, "summary", [f"{quote(x, safe='')}/chapter" for x in _chapter_labels(novel, known)])
            rows, numbers = _rows(posts)
            about = _About(novel)
            return Series(
                id=_id(novel), title=about.title, url=about.url, form=WEB, authors=about.authors, description=about.description, tags=about.tags,
                status=next((x for x in _labels(novel) if x in ("completed", "dropped")), "ongoing"), cover=about.cover, editions=[Edition("", "Weebsread", len(rows), first=rows[0]["label"], last=rows[-1]["label"])],
                extra={"rows": rows}, remarks=_missing(numbers))

    def units(self, series: Series, edition: str, net: Net) -> List[dict]:
        return [dict(r) for r in series.extra["rows"]]

    def text(self, series: Series, row: dict, net: Net) -> Page:
        with _as_expected():
            post = net.json(f"{_FEED}/default/{row['sid']}?alt=json")["entry"]
            # Between its lines many a chapter has one of nothing but an invisible space.
            blocks, ident = markup.html_blocks(post["content"]["$t"].replace("\u200b", "")), _id(post)
        name, removed = row["label"].partition(": ")[2], []
        for i in (1, 0):  # the credit can stand above the heading
            line = blocks[i][2] if i < len(blocks) else ""
            heading = re.fullmatch(_HEADING, line)
            if _CREDIT.fullmatch(line):
                removed.insert(0, ["site line", blocks.pop(i)[2]])
            elif heading and name == _line(heading["name"]):  # the cleaner would leave one with another number
                removed.insert(0, ["title", blocks.pop(i)[2]])
        if not blocks:
            raise BadBody("weebsread.com returned an empty chapter")
        return Page(blocks, ident=ident, removed=removed)

    def search(self, query: str, net: Net) -> List[Hit]:
        """Titles with all the words, then novels with the query in their author or in one of
        their other names. Without a status, which is often out of date."""
        with _as_expected():
            self._novels = [_About(n) for n in _posts(net, "default", ["novel"])[0]]
        return self.again(query, net)

    def again(self, name: str, net: Net) -> List[Hit]:
        want, whole, part = split_title(name)[0], [], []
        for n in self._novels:
            named = set(want.split()) <= set(split_title(n.title)[0].split())
            if want and (named or any(want in split_title(x)[0] for x in (*n.authors, *n.names))):
                (whole if named else part).append(Hit(site=self.site, url=n.url, title=n.title, form=WEB, alt_titles=n.names,
                                                      authors=n.authors, cover=n.cover))
        return whole + part
