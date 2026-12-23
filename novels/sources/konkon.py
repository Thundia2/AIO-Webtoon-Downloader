"""Novels on konkon.ink, through its JSON API.

Links: /read/{slug}, and /read/chapter/{chapter id}/{anything}, which costs one request more
for the novel's slug. The API finds a novel by its slug alone, in its exact letters. Series
id = the novel's number (a slug has up to 255 characters); it finds nothing on the site.

The API (/api/public):
- /novels/{slug}?page=&per_page=500   details and the list, {"data": {.., "volumes": [{"id",
  "chapters": []}], "chapters_pagination"}}. More than 500 a page is cut to 500 without a word.
- /chapters/{id}   `content` (HTML). No word count: only the list has one (Series.extra).
- /novels   the whole catalogue in one answer (930 entries, 0.7 MB), without descriptions.
- /search?q=   not used: it finds "He\u2019s" only by that apostrophe and "I'm" not by "im",
  and sends ten hits a page by alphabet, so a short title can stand on any of them.

Facts that cost something to get wrong:
- Pages go by a chapter's place IN ITS VOLUME: with 606 chapters in 7 volumes the second page
  has the last 18 or so of every volume. So a volume is put together from all pages (_ask_list).
- The volumes are groups of a hundred chapters or of whatever the uploader liked, and can
  contradict the chapters' names, so the novel is one growing book.
- A locked chapter answers 200 with an empty text. `nav.chapters[].locked` in a chapter's
  answer is wrong; `is_locked` is right, there and in the list.
- Most locks have a date in `scheduled_for`, up to two years ahead, "completed" novels too.
- `author` is who uploaded it; the author is `author_name`. `tagline` can be the text "null",
  and some are the Japanese title.
- `chapter_page_message` and `author_note` of a chapter are not its text.
- Nothing says how a translation was made; the terms speak of fan translations.
"""
from __future__ import annotations

import base64
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from novels import markup
from novels.search import Hit
from novels.sources import WEB, BadBody, Edition, Locked, Net, Page, Series, Source, SourceError
from novels.titles import split_title

_SITE = "https://konkon.ink"
_HOST = "https://api-k.konkon.ink"
_API = f"{_HOST}/api/public"
_MONTHS = "January February March April May June July August September October November December".split()
_JAPANESE = re.compile("[\u3040-\u30ff\u4e00-\u9fff]")
_RULE = re.compile("\u30fc{3,}")  # a line of the long vowel mark


def _line(value: Any) -> str:
    text = " ".join(str(value or "").split())
    return "" if text == "null" else text


def _label(title: Any) -> str:
    """"Chapter 001_ Seems Like" comes from a file's name, which can have no colon."""
    return re.sub(r"^(\D{0,20}[\d.]+)_ ", r"\1: ", _line(title))


def _cover(novel: dict) -> Optional[str]:
    key = novel.get("featured_image_key")
    return f"{_HOST}/api/media/k/{base64.b64encode(key.encode()).decode().rstrip('=')}" if key else None


def _opening(chapters: List[dict]) -> str:
    """When the next locked chapter opens by itself, "" when none does. Dates are all
    "2027-02-05T19:00:00.000000Z", so they compare as text."""
    now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    return min((c["scheduled_for"] for c in chapters if c["is_locked"] and (c.get("scheduled_for") or "") > now), default="")


def _day(date: str) -> str:
    """"5 February 2027", whatever the computer's language is."""
    year, month, day = date[:10].split("-")
    return f"{int(day)} {_MONTHS[int(month) - 1]} {year}"


def _blocks(content: str) -> list:
    """Pasted files have their heading as <h0>."""
    return markup.html_blocks(re.sub(r"(</?h)0\b", r"\g<1>1", content))


class Konkon(Source):
    site = "konkon"
    whole_list = True
    keeps = frozenset({"italics", "pictures", "count"})

    def _ask(self, net: Net, path: str) -> Any:
        answer = net.json(_API + path)
        data = answer.get("data") if isinstance(answer, dict) else None
        if not data:
            raise BadBody("konkon.ink did not answer as expected")
        return data

    def _slug(self, url: str, net: Net) -> str:
        path = urlsplit(url).path
        chapter = re.fullmatch(r"/read/chapter/([0-9]+)(?:/[^/]*)?/?", path)
        novel = re.fullmatch(r"/read/([A-Za-z0-9-]+)/?", path)
        if chapter:
            return self._ask(net, f"/chapters/{chapter[1]}")["novel"]["slug"]
        if novel and novel[1] != "chapter":
            return novel[1]
        raise SourceError("this is not a link to a novel on konkon.ink")

    def _ask_list(self, slug: str, net: Net) -> tuple:
        """(the novel, its chapters in the reader's order)."""
        novel: dict = {}
        volumes: Dict[int, List[dict]] = {}
        page = last = 1
        while page <= last:
            novel = self._ask(net, f"/novels/{slug}?page={page}&per_page=500")
            for v in novel["volumes"]:
                volumes.setdefault(v["id"], []).extend(v["chapters"])
            last, total = novel["chapters_pagination"]["last_page"], novel["chapters_pagination"]["total"]
            page += 1
        chapters = [c for v in volumes.values() for c in v]
        if len({c["id"] for c in chapters}) != total or len(chapters) != total:
            raise SourceError(f"konkon.ink returned {len(chapters)} chapters instead of {total}")
        return novel, chapters

    def series(self, url: str, net: Net) -> Series:
        try:
            novel, chapters = self._ask_list(self._slug(url, net), net)
            rows = [{"sid": str(c["id"]), "label": _label(c["title"]) or f"Chapter {n}", "volume": "",
                     "state": "locked" if c["is_locked"] else "open"} for n, c in enumerate(chapters, 1)]
            opening = _opening(chapters)
            return Series(
                id=str(int(novel["id"])), title=_line(novel["title"]), url=f"{_SITE}/read/{novel['slug']}", form=WEB,
                authors=[a for a in [_line(novel.get("author_name"))] if a], description=markup.html_text(_line(novel.get("description"))),
                tags=list({t.casefold(): t for x in novel["tags"] + novel["genres"] for t in [_line(x["name"]).lstrip("#")] if t}.values()),
                status=novel.get("novel_status"), cover=_cover(novel),
                editions=[Edition("", "Konkon", len(rows), first=rows[0]["label"], last=rows[-1]["label"],
                                  locked=sum(r["state"] == "locked" for r in rows))] if rows else [],
                remarks=[f"The next locked chapter opens on {_day(opening)}."] if opening else [],
                extra={"rows": rows, "words": {str(c["id"]): c.get("word_count") for c in chapters}})
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise SourceError(f"konkon.ink did not answer as expected ({type(e).__name__}: {e})") from e

    def units(self, series: Series, edition: str, net: Net) -> List[dict]:
        return [dict(r) for r in series.extra["rows"]]

    def text(self, series: Series, row: dict, net: Net) -> Page:
        c = self._ask(net, f"/chapters/{row['sid']}")
        if c.get("is_locked"):
            raise Locked("it is not open yet on konkon.ink")
        content = c.get("content")
        blocks = _blocks(content) if isinstance(content, str) and content.strip() else []
        if not blocks:
            raise BadBody("konkon.ink returned an empty page")
        removed = []
        for i in range(len(blocks) - 1, -1, -1):
            # One uploader draws it under each heading and last line; elsewhere it is a scene break.
            if blocks[i][0] == "p" and _RULE.fullmatch(blocks[i][2]) and i in (0, 1, len(blocks) - 1):
                removed.insert(0, ["site line", blocks.pop(i)[2]])
        return Page(blocks, stated=series.extra["words"].get(row["sid"]), ident=str(c.get("id") or ""), removed=removed,
                    counted=len(re.sub(r"<[^>]+>|&nbsp;", " ", content).split()))

    def search(self, query: str, net: Net) -> List[Hit]:
        """Titles with all the words, then those with the query as a part of title, author or
        Japanese title."""
        novels = self._ask(net, "/novels")
        if not isinstance(novels, list) or not all(isinstance(n, dict) and n.get("slug") and n.get("title") for n in novels):
            raise SourceError("konkon.ink did not send its list of novels")
        self._novels = novels
        return self.again(query, net)

    def again(self, name: str, net: Net) -> List[Hit]:
        want = split_title(name)[0]
        whole, part = [], []
        for n in self._novels:
            title, author, line = _line(n["title"]), _line(n.get("author_name")), _line(n.get("tagline"))
            words = split_title(title)[0]
            named = set(want.split()) <= set(words.split())
            if not want or not (named or any(want in x for x in (words, *(split_title(y)[0] for y in (author, line))))):
                continue
            (whole if named else part).append(Hit(
                site=self.site, url=f"{_SITE}/read/{n['slug']}", title=title, form=WEB, authors=[author] if author else [],
                alt_titles=[line] if _JAPANESE.search(line) else [], cover=_cover(n), status=n.get("novel_status")))
        return whole + part
