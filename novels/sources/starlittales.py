"""Web novels on starlit-tales.com, through its JSON API.

Links: /novel/{slug} and /novel/{slug}/chapter/{number}. The pages are an empty JavaScript
shell, so only the API is asked. The site's terms forbid automated reading; its owners have
allowed the user of this project to do it.

The API (https://api.starlit-tales.com/api, no headers needed):
- /novels/{slug}   details and the whole chapter list, oldest first. By number it is a 401.
- /chapters/{chapter id}   the text as HTML in `content`.
- /novels?search=&page=&pageSize=   `pageSize` has no limit that was met: 5000 gives the
  whole catalogue (about 1000 novels, 550 KB, 2 s), without authors and descriptions.

Facts that cost something to get wrong:
- A locked chapter is a 200 with an empty `content`, its first lines in `preview`. `freeAt`
  is also set on chapters that have long become free; only `isFree` says what is open.
- `search=` takes the text as one phrase, and a straight apostrophe does not find the curly
  one that half of the titles with an apostrophe have: its "nothing" is often wrong. So
  titles are compared here, and `search=` is left for authors.
- Some novels have names without a number for all chapters, some lack chapters, and one
  has 70.1 and 70.2 in place of 70.
- No word count, and no word about how a text was translated; one chapter still had the
  page markup of an AI chat around it.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, List, Tuple
from urllib.parse import urlencode, urlsplit

from novels import markup
from novels.choose import number
from novels.clean import fold
from novels.search import Hit
from novels.sources import WEB, BadBody, Edition, Locked, Net, Page, Series, Source, SourceError
from novels.titles import split_title

_SITE = "https://starlit-tales.com"
_API = "https://api.starlit-tales.com"
_LINK = re.compile(r"/novel/(?!\d+(?:/|$))([a-z0-9-]+)(?:/chapter/[\d.]+)?/?", re.I)
_UNSAID = "This site does not say whether its translations were made by people or by AI."


def _ask(net: Net, path: str, **shape: type) -> dict:
    """`shape`: the fields without which the answer is none, and their types."""
    data = net.json(f"{_API}/api{path}")
    if not isinstance(data, dict) or not all(isinstance(data.get(k), kind) for k, kind in shape.items()):
        raise BadBody("starlit-tales.com did not answer as expected")
    return data


def _line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _label(c: dict) -> str:
    """With the chapter's number: without one, nobody could ask for "chapter 60"."""
    name, n = _line(c["title"]), f"Chapter {c['chapterNumber']:g}"
    if number({"label": name, "volume": ""}) is not None:
        return name
    return f"{n} - {name}" if name else n


def _missing(numbers: Iterable[float]) -> str:
    """A sentence for the user about the numbers that the list leaves out, "" without any."""
    have = sorted({int(n) for n in numbers})
    gaps = [f"{a + 1}-{b - 1}" if b - a > 2 else f"{a + 1}" for a, b in zip([0, *have], have) if b - a > 1]
    if not gaps:
        return ""
    one = len(gaps) == 1 and "-" not in gaps[0]
    return f"Chapter{'' if one else 's'} {', '.join(gaps)} {'is' if one else 'are'} missing on this site."


def _without_button(blocks: list) -> Tuple[list, list]:
    """(blocks, removed). Some chapters end with "Support" over a picture that links to
    Ko-fi, or with what an import left of it: that word alone, in bold. Elsewhere the word
    can be speech."""
    end, removed = len(blocks), []
    if end and blocks[end - 1][0] == "img" and "ko-fi.com/" in blocks[end - 1][1]:
        end -= 1
        removed.append(["site line", blocks[end][2]])
    if end and blocks[end - 1][2] == "Support" and (removed or blocks[end - 1][3] == [[0, 7, "b"]]):
        end -= 1
        removed.append(["site line", "Support"])
    return blocks[:end], removed


class StarlitTales(Source):
    site = "starlittales"
    whole_list = True
    keeps = frozenset({"italics"})

    def series(self, url: str, net: Net) -> Series:
        m = _LINK.fullmatch(urlsplit(url).path)
        if not m:
            raise SourceError("this is not a link to a novel on starlit-tales.com")
        n = _ask(net, f"/novels/{m[1]}", id=int, slug=str, title=str, chapters=list)
        listed = n["chapters"]
        rows = [{"sid": str(c["id"]), "label": _label(c), "volume": "", "state": "open" if c["isFree"] else "locked"} for c in listed]
        # Where the author is not known, the translator's name can stand in the field.
        translators = {_line(t["username"]).lower() for t in n["translators"]}
        author = _line(n["author"])
        return Series(
            id=str(n["id"]), title=_line(n["title"]), url=f"{_SITE}/novel/{n['slug']}", form=WEB,
            authors=[author] if author and author.lower() not in translators else [],
            description=markup.html_text(n["synopsis"] or ""), tags=list(dict.fromkeys([*n["genres"], *n["tags"]])),
            status=n["status"], cover=_API + n["coverImage"] if n["coverImage"] else None,
            editions=[Edition("", "Starlit Tales", len(rows), first=rows[0]["label"], last=rows[-1]["label"],
                              locked=sum(r["state"] == "locked" for r in rows))] if rows else [],
            extra={"rows": rows}, remarks=[_UNSAID, *filter(None, [_missing(c["chapterNumber"] for c in listed)])])

    def units(self, series: Series, edition: str, net: Net) -> List[dict]:
        return [dict(r) for r in series.extra["rows"]]

    def text(self, series: Series, row: dict, net: Net) -> Page:
        c = _ask(net, f"/chapters/{row['sid']}", id=int, novelId=int, isFree=bool, content=str)
        if str(c["novelId"]) != series.id:
            raise BadBody("starlit-tales.com answered with a chapter of another novel")
        if not c["isFree"]:
            raise Locked("the site has not opened this chapter yet")
        blocks, removed = _without_button(markup.html_blocks(c["content"]))
        if not blocks:
            raise BadBody("starlit-tales.com returned an empty chapter")
        # Plain text that the site's reader shows below the chapter. Only its code was seen, no such note.
        if c.get("translatorNote"):
            blocks += [["p", "note", *b[2:]] for b in markup.line_blocks(f"Translator's note: {c['translatorNote']}")]
        return Page(blocks, ident=str(c["id"]), removed=removed)

    def search(self, query: str, net: Net) -> List[Hit]:
        def ask(**more: str) -> List[dict]:
            got = _ask(net, "/novels?" + urlencode({**more, "page": 1, "pageSize": 5000}), items=list, hasNext=bool)
            if got["hasNext"]:
                raise SourceError("starlit-tales.com sent only a part of its list")
            return got["items"]

        self._novels = ask()
        return self._hits(self._named(query) or ask(search=query))

    def again(self, name: str, net: Net) -> List[Hit]:
        return self._hits(self._named(name))

    def _named(self, name: str) -> List[dict]:
        want, found = _words(name), []
        for n in self._novels:
            title = _words(n["title"])
            if set(want.split()) <= set(title.split()):
                found.append(((title != want, not title.startswith(f"{want} "), f" {want} " not in f" {title} "), n))
        return [n for _rank, n in sorted(found, key=lambda x: x[0])]

    def _hits(self, items: List[dict]) -> List[Hit]:
        return [Hit(site=self.site, url=f"{_SITE}/novel/{n['slug']}", title=_line(n["title"]), form=WEB, count=n["chapterCount"],
                    locked=n["premiumChapterCount"], cover=_API + n["coverImage"] if n["coverImage"] else None, status=n["status"])
                for n in items if n["chapterCount"] > n["premiumChapterCount"]][:50]


def _words(title: str) -> str:
    return split_title(fold(title))[0]
