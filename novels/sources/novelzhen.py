"""Novels on novelzhen.com, from the data block of its pages.

Links: /novel/{slug} and /novel/{slug}/{slug}-chapter-{n}. Case matters, and a slug is cut
at 48 signs, so it is never made from a title. /api/ is closed by robots.txt and not needed.

The block (<script id="__NUXT_DATA__">) is one flat JSON list, in which a number inside an
object or a list is the place of the value in that list (_data). What is read of it:
- /novel/{slug}   "single-novel:{slug}", and "chapters-all-{id}" with the whole list.
- /novel/{slug}/{chapter slug}   "chapter-...": the text. The visible page has the words of
  a glossary in between.
- /search?q=&sort=&page=   "search-init-...": 20 a page, `total_count` in every hit.

Facts that cost something to get wrong:
- Most novels are copies of other sites: `origin` is "english" and `translator` the site they
  come from. The others are its own machine translations from Chinese, `translator` the model.
- A chapter's address is its place in the list: after a chapter is put in, all later ones
  have another. Its `id` is the row of the database and stays, but is in no order. So a row
  is named by the id, and its address is today's (Series.extra); the list can be an hour
  older than the chapters, and then Page.ident shows the wrong one.
- `content` is <p> and nothing else, with no sign escaped: "<Guide>" is the story's.
- `wordcount` is exact when everything in angle brackets counts as a space. It is that of
  the stored text: a machine translation that breaks off in the middle fits it too.
- The search finds a piece of the title, or the Chinese title, as it is typed: no author, no
  other order of words. By itself it puts the newest first, which are the copies made today;
  by views, what is read comes first and with it the site's own translations.
- Nothing is locked here.
"""
from __future__ import annotations

import json
import re
from html import unescape
from typing import Any, List
from urllib.parse import quote, unquote, urlencode, urlsplit

from novels import markup
from novels.search import Hit
from novels.sources import LIGHT, UNKNOWN, BadBody, Edition, Empty, Gone, Net, Page, Rules, Series, Source, SourceError
from novels.sources.novelbuddy import MTL, whole_volumes  # copied from there, names and rows are the same

_SITE = "https://novelzhen.com"
_BLOCK = re.compile(r'<script[^>]* id="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S)
_PAGE = 20
# A "<" that opens none of the tags a text could have. In small letters only, and without
# attributes where it can be a word: "<I am the King>" is a title in a game.
_STORYS = re.compile(r"<(?!/?(?:(?:p|br|hr|img)(?:\s[^<>=]*=[^<>]*)?|b|i|em|strong)\s*/?>)")


def _data(page: str, prefix: str) -> Any:
    """The value under the first key that begins with `prefix`."""
    m = _BLOCK.search(page)
    try:
        flat = json.loads(m[1]) if m else []

        def at(i: int) -> Any:
            v = flat[i] if i >= 0 else None  # -1 and below: undefined and its like
            if isinstance(v, dict):
                return {k: at(n) for k, n in v.items()}
            if isinstance(v, list):
                if v and isinstance(v[0], str):  # ["Ref", 12]: what is at 12; ["Date", "..."]: none that is read here
                    return at(v[1]) if isinstance(v[1], int) else None
                return [at(n) for n in v]
            return v
        root = next(x for x in flat if isinstance(x, dict) and "data" in x)
        keys = flat[root["data"]]
        keys = keys if isinstance(keys, dict) else flat[keys[1]]
        return at(next(n for k, n in keys.items() if k.startswith(prefix)))
    except (ValueError, StopIteration, LookupError, TypeError, AttributeError) as e:
        raise BadBody("novelzhen.com did not answer as expected") from e


def _name(value: Any) -> str:
    """A name as the reader sees it: "&#39;", "1\\/4" and U+200C around every word occur."""
    return " ".join(re.sub("[\u200b-\u200d\ufeff]", "", unescape(str(value or ""))).replace("\\/", "/").split())


def _list(value: Any) -> List[str]:
    """"A, B, A" without what repeats itself."""
    return list(dict.fromkeys(filter(None, map(_name, str(value or "").split(",")))))


def _ai(t: dict) -> bool:
    """Its own translation, or the copy of one that says so in its name."""
    return t.get("origin") != "english" or bool(MTL.match(_name(t.get("title"))))


def _remarks(t: dict) -> List[str]:
    if t.get("origin") != "english":
        return []
    of = next((x for x in (t.get("source_site"), t.get("translator")) if "." in str(x or "")), "")
    return [f"Novelzhen copied this novel from {of}, without its italics and pictures." if of else
            "Novelzhen has this novel without italics and pictures."]


def _synopsis(t: dict) -> str:
    return "\n\n".join(b[2] for b in markup.line_blocks(str(t.get("synopsis") or "")))


class Novelzhen(Source):
    site = "novelzhen"
    keeps = frozenset({"count"})
    rules = Rules(
        lines=(re.compile(r"this volume is translated by .{1,60}"), re.compile(r"https?://[\w-]+\.wordpress\.com/?"),
               re.compile(r"translators?:\s*\S.{0,60}?\s+editors?:\s*\S.{0,60}")),
        # The chapter's heading twice, and the story behind it in the same paragraph.
        tails=(re.compile(r"\A(Chapter \d+: .{1,200}?)\s+\1(?:\s+|\Z)"),),
        inline=(re.compile(r"\s*=====\s*chapter \d+\s*====="),  # where a batch of the translation was cut apart
                # An advert of the Chinese source, translated with it: the sentence around the address.
                re.compile(r"(?:^|(?<=[.!?\u2026\"\u201d]))[^.!?\u2026\"\u201c\u201d]*(?<!\w)ttk\.tw(?!\w)[^.!?\u2026\"\u201c\u201d]*[.!?\u2026]?")))

    def series(self, url: str, net: Net) -> Series:
        parts = [p for p in urlsplit(url).path.split("/") if p]
        if not 2 <= len(parts) <= 3 or parts[0] != "novel":
            raise SourceError("this is not a link to a novel on novelzhen.com")
        page = net.page(f"{_SITE}/novel/{quote(unquote(parts[1]))}")
        t = _data(page, "single-novel:")
        if not isinstance(t, dict) or not t.get("id") or not t.get("slug") or not _name(t.get("title")):
            raise SourceError("novelzhen.com did not return this novel")
        listed, said = _data(page, f"chapters-all-{t['id']}"), t.get("chapter_count")
        if not isinstance(listed, list):
            raise SourceError("novelzhen.com returned no chapter list")
        # The two have always been equal; a list cut short would look like chapters taken away.
        if isinstance(said, int) and len(listed) < 0.9 * said:
            raise SourceError(f"novelzhen.com returned only {len(listed)} of {said} chapters")
        rows = [(str(r["id"]), _name(r["title"]) or f"Chapter {n}") for n, r in enumerate(listed, 1)]
        labels = [label for _i, label in rows]
        return Series(
            id=str(t["id"]), title=_name(t["title"]), url=f"{_SITE}/novel/{quote(t['slug'])}",
            form=LIGHT if whole_volumes(labels) else UNKNOWN, authors=_list(t.get("author")), description=_synopsis(t),
            tags=_list(t.get("genre")), status=t.get("status"), cover=t.get("image") or None,
            editions=[Edition("", "Novelzhen", len(rows), ai=_ai(t), first=labels[0], last=labels[-1])] if rows else [],
            extra={"rows": rows, "slugs": {str(r["id"]): r["slug"] for r in listed}}, remarks=_remarks(t))

    def units(self, series: Series, edition: str, net: Net) -> List[dict]:
        return [{"sid": i, "label": label, "volume": label if series.form == LIGHT else "", "state": "open"}
                for i, label in series.extra["rows"]]

    def text(self, series: Series, row: dict, net: Net) -> Page:
        slug = series.extra["slugs"].get(row["sid"])
        if not slug:
            raise Gone("novelzhen.com does not list it any more")
        c = _data(net.page(f"{series.url}/{quote(slug)}"), "chapter-")
        c = c.get("chapter") if isinstance(c, dict) else None
        if not isinstance(c, dict) or not isinstance(c.get("content"), str):
            raise BadBody("novelzhen.com returned no text")
        content, stated = c["content"], c.get("wordcount")
        blocks = markup.html_blocks(_STORYS.sub("&lt;", content))
        if not blocks:
            raise Empty("the site has no text for it") if stated == 0 else BadBody("novelzhen.com returned an empty page")
        return Page(blocks, stated=stated if isinstance(stated, int) else None,
                    counted=len(re.sub(r"<[^>]+>", " ", content).split()), ident=str(c.get("id") or ""))

    def search(self, query: str, net: Net) -> List[Hit]:
        found: dict = {}  # id -> hit: many have equal views, so the second page can repeat the first
        for page in (1, 2):
            asked = {"q": query, "sort": "views-all", **({"page": page} if page > 1 else {})}
            items = _data(net.page(f"{_SITE}/search?{urlencode(asked)}"), "search-init-")
            if not isinstance(items, list):
                raise SourceError("novelzhen.com did not answer the search")
            found.update((t["id"], t) for t in items if t["id"] not in found)
            if not items or (items[0].get("total_count") or 0) <= page * _PAGE:
                break
        out = []
        for t in found.values():
            title, count = _name(t["title"]), t.get("chapter_count")
            if not title or not count:
                continue
            m = MTL.match(title)
            out.append(Hit(
                site=self.site, url=f"{_SITE}/novel/{quote(t['slug'])}", title=title[m.end():] if m else title, count=count, ai=_ai(t),
                alt_titles=_list(t.get("chinese_title")), authors=_list(t.get("author")), cover=t.get("image") or None,
                status=t.get("status"), description=_synopsis(t)[:600]))
        return out
