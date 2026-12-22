"""Web novels on raeinovels.com, through its JSON API.

Links: /novel/{slug} and /novel/{slug}/{chapter number}. The pages are an empty JavaScript
shell, so only the API is asked.

The API (https://api.raeinovels.com, {success, data} around everything, no headers needed):
- /novels/{slug or id}?public=true   details.
- /novels/{slug}/chapters?public=true&limit=1000   oldest first, 50 without `limit`.
- /novels/{slug}/chapters/{number}?public=true   the text. These two do not take the id.
- /novels?public=true&search=   looks in titles, original titles and more.

Facts that cost something to get wrong:
- The chapters that patrons read ahead stand apart, in `scheduledChapters` ("ready"). Asked
  for by number, one has been answered whole and marked "posted" all the same: so a row is
  open only when the list has it as posted, and nothing else is ever asked for.
- `stats.totalChapters` counts unfinished drafts too.
- A private novel is found by the search, with its number of chapters; its list is a 404.
- The site's own markup is still in the HTML: {words}(#id) has a note in `marks`,
  [[block:id]] is a box in `novelBlocks`, and a line of "@" is a scene break. The story's
  own windows (system messages, forum threads, chats) have lost their tags and are bare
  lines between the paragraphs; only the line ends keep them apart.
- `chapterRaws` beside the text is the original, `chapterContentPreProofread` an old state.
- Nothing for readers says how the texts are translated; the API names a claude.ai project
  for nearly every novel. They are taken for machine translations (user decision).
"""
from __future__ import annotations

import re
from html import escape
from typing import Any, List, Tuple
from urllib.parse import quote, urlencode, urlsplit

from novels import markup
from novels.search import Hit
from novels.sources import WEB, BadBody, Edition, Gone, Locked, Net, Page, Series, Source, SourceError

_SITE = "https://raeinovels.com"
_API = "https://api.raeinovels.com/novels"
_LINK = re.compile(r"/novel/([^/]+)(?:/\d+)?/?")
_NOTE = re.compile(r"\{([^{}]+)\}\(#([A-Za-z0-9]+)\)")
_BOX = re.compile(r"\[\[block:([^\[\]]+)\]\]")
_WINDOW = re.compile(r"(^|</(?:p|[uo]l|h[1-6]|blockquote)>|<hr ?/?>)([^<]*[^<\s][^<]*)")  # text in no tag at all


def _ask(net: Net, path: str, **shape: type) -> dict:
    """`shape`: the fields without which the answer is none, and their types."""
    data = net.json(_API + path)
    data = data.get("data") if isinstance(data, dict) else None
    if not isinstance(data, dict) or not all(isinstance(data.get(k), kind) for k, kind in shape.items()):
        raise BadBody("raeinovels.com did not answer as expected")
    return data


def _line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _address(url: Any) -> str:
    """A picture's: file names there have spaces."""
    return quote(url or "", safe=":/?&=%")


def _about(n: dict) -> dict:
    """What a Series and a Hit have in common."""
    return {"title": _line(n["novelTitle"]), "url": f"{_SITE}/novel/{n['novelTitleId']}", "form": WEB,
            "authors": list(filter(None, [_line(n.get("novelAuthor"))])), "status": n["raeiNovels"].get("novelStatus"),
            "cover": _address(n.get("coverUrl")) or None,
            "description": "\n\n".join(b[2] for b in markup.line_blocks(n.get("novelSummary") or ""))}


def _label(c: dict) -> str:
    """The site shows a tag ("v3c10") in place of the number. Here both stand: without the
    number nobody could ask for "chapter 60". A few titles have asterisks around them."""
    tag, title = _line(c.get("chapterTag")), _line(c.get("chapterTitle")).strip("* ")
    return f"Chapter {c['chapterNumber']}" + (f" ({tag})" if tag else "") + (f": {title}" if title else "")


def _listed(net: Net, slug: str) -> List[dict]:
    """Every chapter, posted or ready, by number: one can be posted before its turn."""
    path = f"/{quote(slug)}/chapters?public=true&limit=1000"
    first = _ask(net, path, chapters=list, pagination=dict)
    posted = first["chapters"]
    for page in range(2, first["pagination"]["pages"] + 1):
        posted = posted + _ask(net, f"{path}&page={page}", chapters=list)["chapters"]
    said = first["pagination"]["total"]
    if len({c["id"] for c in posted}) != said:
        raise SourceError(f"raeinovels.com returned {len(posted)} of {said} chapters")
    return sorted([*posted, *first.get("scheduledChapters", [])], key=lambda c: c["chapterNumber"])


def _text(c: dict) -> Tuple[list, list, List[str]]:
    """(blocks, lines removed, remarks for the user)."""
    marks = {m["id"]: _line(m.get("content")) for m in c.get("marks") or []}
    boxes = {b["id"]: b for b in c.get("novelBlocks") or []}
    called: List[str] = []
    removed: list = []
    remarks: List[str] = []

    def note(m: Any) -> str:
        if not marks.get(m[2]):
            return m[1]
        if m[2] not in called:
            called.append(m[2])
        return f"{m[1]}[{called.index(m[2]) + 1}]"

    def box(m: Any) -> str:
        b = boxes.get(m[1]) or {}
        if b.get("kind", "illustrations") != "illustrations":  # the site's code has cards for other novels too
            removed.append(["site line", f"[{b['kind']}]"])
            return ""
        slides = [s for s in b.get("slides") or [] if s.get("imageUrl")]
        if not slides:
            remarks.append("the site has no picture where one should stand")
        return "".join(f'<img src="{escape(_address(s["imageUrl"]))}" alt="{escape(_line(s.get("title")))}">' for s in slides)

    def window(m: Any) -> str:
        lines = (re.sub(r"^(?:title|label)\s*:\s*", "", x.strip(), flags=re.I) for x in m[2].splitlines())
        return m[1] + "".join(f'<p class="system">{x}</p>' for x in lines if x)

    html = _WINDOW.sub(window, re.sub(r"<p>\s*@\s*</p>", "<hr>", c["chapterContentHtml"]))
    blocks = markup.html_blocks(_BOX.sub(box, _NOTE.sub(note, html)))
    return blocks + [["p", "footnote", f"[{n}] {marks[i]}", []] for n, i in enumerate(called, 1)], removed, remarks


class RaeiNovels(Source):
    site = "raeinovels"
    keeps = frozenset({"italics", "pictures", "count"})

    def series(self, url: str, net: Net) -> Series:
        m = _LINK.fullmatch(urlsplit(url).path)
        if not m:
            raise SourceError("this is not a link to a novel on raeinovels.com")
        n = _ask(net, f"/{quote(m[1], safe='%')}?public=true", id=str, novelTitleId=str, novelTitle=str, raeiNovels=dict)
        if n["raeiNovels"].get("accessLevel") != "public":
            raise SourceError("raeinovels.com does not show this novel to the public")
        listed = _listed(net, n["novelTitleId"])
        rows = [{"sid": c["id"], "label": _label(c), "volume": "",
                 "state": "open" if c["raeiNovels"]["chapterStatus"] == "posted" else "locked"} for c in listed]
        return Series(
            id=n["id"], **_about(n), tags=list(dict.fromkeys([*(n.get("genre") or []), *(n.get("novelTags") or [])])),
            editions=[Edition("", "Raei Novels", len(rows), ai=True, first=rows[0]["label"], last=rows[-1]["label"],
                              locked=sum(r["state"] == "locked" for r in rows))] if rows else [],
            extra={"rows": rows, "slug": n["novelTitleId"],
                   "numbers": {c["id"]: c["chapterNumber"] for c, r in zip(listed, rows) if r["state"] == "open"}})

    def units(self, series: Series, edition: str, net: Net) -> List[dict]:
        return [dict(r) for r in series.extra["rows"]]

    def text(self, series: Series, row: dict, net: Net) -> Page:
        number = series.extra["numbers"].get(row["sid"])
        if number is None:
            if any(r["sid"] == row["sid"] for r in series.extra["rows"]):
                raise Locked("the site has not opened this chapter yet")
            raise Gone("the site does not list this chapter any more")
        c = _ask(net, f"/{quote(series.extra['slug'])}/chapters/{number}?public=true", id=str, raeiNovels=dict)
        if c["raeiNovels"].get("chapterStatus") != "posted":
            raise Locked("the site has not opened this chapter yet")
        if not isinstance(c.get("chapterContentHtml"), str):
            raise BadBody("raeinovels.com returned no text")
        blocks, removed, remarks = _text(c)
        if not blocks:
            raise BadBody("raeinovels.com returned an empty chapter")
        # Counted before anything was changed: the notes must not stand in for words that are missing.
        counted = len(re.sub(r"<[^>]+>", " ", c["chapterContentHtml"]).split())
        return Page(blocks, stated=c["stats"]["wordCount"], counted=counted, ident=c["id"], removed=removed, remarks=remarks)

    def search(self, query: str, net: Net) -> List[Hit]:
        found = _ask(net, "?" + urlencode({"public": "true", "search": query}), novels=list)["novels"]
        out = []
        for n in found:
            posted, ready = n["stats"]["postedChapters"], n["stats"].get("readyChapters") or 0
            if posted and n["raeiNovels"].get("accessLevel") == "public":
                out.append(Hit(site=self.site, **_about(n), count=posted + ready, locked=ready, ai=True,
                               alt_titles=list(filter(None, [_line(n.get("sourceTitle"))]))))
        return out
