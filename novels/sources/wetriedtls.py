"""Web novels on wetriedtls.com, a fan translation group, through the site's JSON API.

Links: /series/{slug} and /series/{slug}/{chapter slug}. Series id = the novel's number;
whether the site itself opens a novel by it is not known. The site's terms ask not to copy,
scrape, repost or sell its translations; the user decided to have this source, for personal
reading.

The API (https://api.wetriedtls.com, no headers needed):
- /series/{slug}   details. `meta.chapters_count`, a string, counts open and locked together.
- /chapters/{id}   the open chapters, /chapters/{id}/paid the locked ones, each row in one of
  the two. ?page=&perPage=&order=asc, at most 1000 a page.
- /chapter/{slug}/{chapter slug}   the text as HTML in `chapter.chapter_content`.
- /query?query_string=&page=&perPage=   the search, without authors in its answer; with
  nothing to find, the catalogue (190 entries, 0.7 MB). perPage=1000 is a 422 here, 200 is not.

Facts that cost something to get wrong:
- An unknown id in /chapters is a 200 with an empty list, and a novel that exists was once a
  404, then found with ?adult=true. So the two lists have to add up to the count, and a 404
  is asked again.
- `index` only orders the list: the row "Chapter 735" has 735.5, and 735.0 is a Q&A.
- Locked rows have a price, open ones 0. What the API answers for a locked text was not
  tried, and they are never asked for.
- The search takes the query as one phrase: "reader viewpoint" finds nothing. So titles are
  compared here, and it is left for authors.
- A novel and its comic have the same title. A translation into another language is a series
  of its own, which the search does not list.
- Messages of the story's system, chats, signs and screens stand in <blockquote data-box="...">,
  which the site draws as a box, in a font of its own; elsewhere it uses <blockquote> plainly.
- No word count, and no word on how a text was translated; translators are named in each.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Any, Iterator, List, Optional, Tuple
from urllib.parse import quote, urlsplit

from novels import markup
from novels.clean import fold
from novels.search import Hit
from novels.sources import WEB, BadBody, Edition, Gone, Locked, Net, Page, Series, Source, SourceError
from novels.titles import split_title

_SITE = "https://wetriedtls.com"
_API = "https://api.wetriedtls.com"
_LINK = re.compile(r"/series/([a-z0-9-]+)(?:/[a-z0-9-]+)?/?", re.I)
_TEST = 243  # the site's own formatting test, listed as a novel

# The group's lines, against clean.fold of one line of a paragraph. _ROLES only at the very
# top: a chat in a story about writers has an "Editor:" of its own.
_GROUP = re.compile(r"we ?tried (?:tls|translations)(?: x [\w ]{1,30})?|(?:join our discord(?: at)?|discord) ?:? ?(?:https?://)?dsc\.gg/wetried\.?"
                    r"|join the discord for chapter updates(?: and important news)?!?")
_BOX = re.compile(r"<blockquote(?=[^>]*\sdata-box=)", re.I)
_ROLE = "(?:translator|editor|proofreader)s?"
_ROLES = re.compile(rf"{_ROLE}(?: ?[/&] ?{_ROLE})* ?: ?.{{1,60}}")


def _ask(net: Net, path: str, key: str, kind: type) -> dict:
    """`key`: the field without which the answer is none, and its type."""
    try:
        data = net.json(_API + path)
    except Gone:
        data = net.json(f"{_API}{path}{'&' if '?' in path else '?'}adult=true")
    if not isinstance(data, dict) or not isinstance(data.get(key), kind):
        raise BadBody("wetriedtls.com did not answer as expected")
    return data


def _all(net: Net, path: str) -> List[dict]:
    """Every row of a chapter list, from all its pages."""
    rows: List[dict] = []
    page = last = 1
    while page <= last:
        data = _ask(net, f"{path}?page={page}&perPage=1000&order=asc", "data", list)
        rows += data["data"]
        last, total = data["meta"]["last_page"], data["meta"]["total"]
        page += 1
    if len(rows) != total:
        raise SourceError(f"wetriedtls.com returned {len(rows)} chapters instead of {total}")
    return rows


def _line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _label(c: dict) -> str:
    """"Author's Q&A" has the title "Author's Q&A (1)"."""
    name, title = _line(c["chapter_name"]), _line(c["chapter_title"])
    return title if re.match(rf"{re.escape(name)}(?!\w)", title) else ": ".join(filter(None, (name, title)))


def _refusal(n: dict) -> str:
    """Why an entry is not for this source, "" when it is."""
    if n["series_type"] != "Novel":
        return "this is a comic, and only novels are downloaded from wetriedtls.com"
    if n["id"] == _TEST:
        return "this entry is the site's own formatting test, not a novel"
    return "" if n["language"] == "en" else "only the English translations of wetriedtls.com are downloaded, and this one is in another language"


def _locked(n: dict) -> int:
    """Of a search result, by their numbers: it names only its two newest locked and open
    chapters. The newest open one can have a number above those that are still locked."""
    def numbers(rows: List[dict]) -> List[int]:
        return [int(m[1]) for c in rows for m in [re.fullmatch(r"Chapter (\d+)", _line(c["chapter_name"]))] if m]
    paid = n["paid_chapters"]
    last = max(numbers(paid), default=0)
    free = max((x for x in numbers(n["free_chapters"]) if x < last), default=last)
    return max(len(paid), last - free)


def _is_group(text: str, *, top: bool = False) -> bool:
    return all(_GROUP.fullmatch(x.strip()) or top and _ROLES.fullmatch(x.strip()) for x in fold(text).split("\n"))


def _key(s: str) -> str:
    return re.sub(r"[\W_]+", "", s).casefold()


def _without_credits(blocks: list, novel: str, headings: Tuple[str, ...]) -> Tuple[list, list]:
    """(blocks, removed). A chapter begins with the group, its translators, the novel's title
    and the chapter's, in this order, each of which can lack, and ends with the empty heading
    "Footnotes:" and the Discord link. Lines between them are drawn around those only."""
    lines = [i for i, b in enumerate(blocks) if b[0] != "img" and b[1] not in ("break", "footnote")]
    gone = {i: "site line" for i in lines if _is_group(blocks[i][2])}
    top = 0
    while top < len(lines) and _is_group(blocks[lines[top]][2], top=True):
        gone[lines[top]] = "site line"
        top += 1
    if top < len(lines) and _key(blocks[lines[top]][2]) == _key(novel):
        gone[lines[top]] = "title"
        top += 1
    # The title of a part can stand above the chapter's.
    heading = next((i for i in lines[top:top + 2] if _key(blocks[i][2]) in map(_key, headings)), None)
    if heading is not None:
        gone[heading] = "title"
    start = next((i for i in lines if i not in gone), len(blocks))
    for i, b in enumerate(blocks):
        if b[1] == "break" and (i < start or i - 1 == heading):
            gone[i] = "site line"
    for i in reversed(range(len(blocks))):
        b = blocks[i]
        if i in gone or b[1] == "footnote":
            continue
        if b[0] == "img" or b[1] != "break" and not re.fullmatch(r"footnotes?:?", fold(b[2]).strip()):
            break
        gone[i] = "site line"
    return [b for i, b in enumerate(blocks) if i not in gone], [[gone[i], blocks[i][2]] for i in sorted(gone)]


@contextmanager
def _as_expected() -> Iterator[None]:
    try:
        yield
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        raise SourceError(f"wetriedtls.com did not answer as expected ({type(e).__name__}: {e})") from e


class WeTriedTls(Source):
    site = "wetriedtls"
    whole_list = True
    keeps = frozenset({"italics", "pictures"})

    def series(self, url: str, net: Net) -> Series:
        m = _LINK.fullmatch(urlsplit(url).path)
        if not m:
            raise SourceError("this is not a link to a novel on wetriedtls.com")
        try:
            # A chapter that comes or opens between the requests breaks the sum, but not twice.
            found = self._whole(m[1].lower(), net) or self._whole(m[1].lower(), net)
            if not found:
                raise SourceError("wetriedtls.com did not send the whole list of chapters")
            n, listed = found
            rows = [{"sid": str(int(c["id"])), "label": _label(c), "volume": "", "state": "locked" if c["price"] else "open"} for c in listed]
            locked = sum(r["state"] == "locked" for r in rows)
            return Series(
                id=str(int(n["id"])), title=_line(n["title"]), url=f"{_SITE}/series/{n['series_slug']}", form=WEB,
                authors=[a for a in (_line(x["name"]) for x in n["authors"] or [{"name": n["author"]}]) if a],
                description=markup.html_text(n["description"] or ""), tags=[_line(t["name"]) for t in n["tags"]],
                status=n["status"], cover=n["thumbnail"] or None,
                editions=[Edition("", "We Tried TLS", len(rows), first=rows[0]["label"], last=rows[-1]["label"], locked=locked)] if rows else [],
                extra={"rows": rows, "slugs": {str(c["id"]): c["chapter_slug"] for c in listed}, "slug": n["series_slug"]})
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise SourceError(f"wetriedtls.com did not answer as expected ({type(e).__name__}: {e})") from e

    def _whole(self, slug: str, net: Net) -> Optional[Tuple[dict, List[dict]]]:
        """The novel and its chapters in the reader's order; None when they are not as many
        as the novel says."""
        n = _ask(net, f"/series/{slug}", "id", int)
        if _refusal(n):
            raise SourceError(_refusal(n))
        count = int(n["meta"]["chapters_count"])
        rows = _all(net, f"/chapters/{n['id']}")
        if len(rows) < count:
            rows += _all(net, f"/chapters/{n['id']}/paid")
        if not len(rows) == len({c["id"] for c in rows}) == count:
            return None
        return n, sorted(rows, key=lambda c: float(c["index"]))

    def units(self, series: Series, edition: str, net: Net) -> List[dict]:
        return [dict(r) for r in series.extra["rows"]]

    def text(self, series: Series, row: dict, net: Net) -> Page:
        slug = series.extra["slugs"].get(row["sid"])
        if slug is None:
            raise Gone("wetriedtls.com does not list this chapter")
        c = _ask(net, f"/chapter/{series.extra['slug']}/{quote(slug)}", "chapter", dict)["chapter"]
        if c.get("paywall") or c.get("price"):
            raise Locked("it is not open yet on wetriedtls.com")
        content = c.get("chapter_content")
        if not isinstance(content, str):
            raise BadBody("wetriedtls.com sent no text for this chapter")
        name, title = _line(c.get("chapter_name")), _line(c.get("chapter_title"))
        content = _BOX.sub('<blockquote class="system"', content)
        blocks, removed = _without_credits(markup.html_blocks(markup.footnotes(content)), series.title, (f"{name} {title}", name, row["label"]))
        if not blocks:
            raise BadBody("wetriedtls.com returned an empty chapter")
        return Page(blocks, ident=str(c.get("id") or ""), removed=removed)

    def search(self, query: str, net: Net) -> List[Hit]:
        """By titles and other names, the equal ones first. What the site itself finds comes
        behind them when there are none, or when the catalogue no longer fits into one answer."""
        self._novels: List[dict] = []
        if not split_title(query)[0]:
            return []
        with _as_expected():
            catalogue = _ask(net, "/query?query_string=&page=1&perPage=200", "data", list)
            self._novels = catalogue["data"]
            items = self._named(query)
            if not items or catalogue["meta"]["last_page"] > 1:
                got = {n["id"] for n in items}
                items += [n for n in _ask(net, f"/query?query_string={quote(query)}&page=1&perPage=200", "data", list)["data"] if n["id"] not in got]
            return self._hits(items)

    def again(self, name: str, net: Net) -> List[Hit]:
        with _as_expected():
            return self._hits(self._named(name))

    def _named(self, name: str) -> List[dict]:
        want, found = split_title(name)[0], []
        for n in self._novels if want else ():
            names = [split_title(x)[0] for x in (n["title"], *(n["alternative_names"] or "").split("|"))]
            # By how words begin: "reader" is meant to find "Reader's". Korean has no spaces that one could count on.
            fits = [(x != want, f" {want}" not in f" {x}", at > 0) for at, x in enumerate(names)
                    if all(f" {w}" in f" {x}" for w in want.split()) or not want.isascii() and want in x]
            if fits:
                found.append((min(fits), n))
        return [n for _fit, n in sorted(found, key=lambda x: x[0])]

    def _hits(self, items: List[dict]) -> List[Hit]:
        return [Hit(site=self.site, url=f"{_SITE}/series/{n['series_slug']}", title=_line(n["title"]), form=WEB,
                    count=int(n["meta"]["chapters_count"]), locked=_locked(n), status=n["status"], cover=n["thumbnail"] or None,
                    alt_titles=[x for x in map(_line, (n["alternative_names"] or "").split("|")) if x], description=markup.html_text(n["description"] or ""))
                for n in items if not _refusal(n) and n["free_chapters"]]
