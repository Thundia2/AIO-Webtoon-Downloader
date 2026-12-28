"""Chinese web novels in English on inkserial.live, from its ordinary pages.

Links: /novels/{slug}/, with chapters/ or chapter/{number}/ behind it. The slug is the only
id, in small letters; some are only digits.

Pages:
- /novels/{slug}/   details.
- /novels/{slug}/chapters/?order=oldest&page=N   the list, 100 rows a page.
- /novels/{slug}/chapter/{number}/   the text; #reader-shell names novel and chapter.
- /novels/?q=   the search in title, author and synopsis, 24 a page, the last updated first.

Facts that cost something to get wrong:
- The site says on /about/ that AI models make its translations, and that a chapter which
  fails its checks stays out until it is translated again. So lists have holes, in one
  finished novel nearly half of it, and a late chapter goes into its hole under its own
  number: the number is the chapter's name, not its place in the list.
- Without an account a visitor gets the site's own translation of the first _FREE chapters
  only (since 2026-12). The rest are marked "Google" in the list, and their pages have no
  text, only a script that fetches Google's. Such a chapter is locked: raw machine
  translation is not wanted here, and an account is not supported.
- A page number past the end is answered with the last page once more.
- The word count is the text's, split at white space. It is taken from the same stored
  text, so it does not show a chapter that reached the site cut short.
- A chapter can still be Chinese as a whole, spelled in Latin letters ("Jian Jie"): number
  1 of trxs-12368, whose others are English. Saved, it would never be asked for again (_is_english).
- <br> stands between two sentences without a space.
- A few novels were taken from other sites, with the lines of those in the text (rules).
"""
from __future__ import annotations

import re
from typing import Any, Iterable, List
from urllib.parse import urlencode, urljoin, urlsplit

from novels import markup
from novels.search import Hit
from novels.sources import WEB, BadBody, Edition, Locked, Net, Page, Rules, Series, Source, SourceError

_SITE = "https://inkserial.live"
_FREE = 100  # only for the search, whose cards do not say it; the list marks each chapter
_LINK = re.compile(r"/novels/([A-Za-z0-9-]+)(?:/(?:chapters|chapter(?:/\d+)?))?/?")


def _soup(html: str) -> Any:
    from bs4 import BeautifulSoup

    return BeautifulSoup(html, "lxml")


def _line(tag: Any) -> str:
    return " ".join(tag.get_text().split()) if tag else ""


def _number(pattern: str, text: str) -> int:
    m = re.search(pattern, text)
    if not m:
        raise BadBody("inkserial.live did not answer as expected")
    return int(m[1].replace(",", ""))


def _status(said: str) -> str:
    """"Complete in English." and "Ongoing, 292 chapters"; "3500 of 4017 translated" is none."""
    word = re.match(r"[A-Za-z]+", said)
    return "Completed" if word and word[0] == "Complete" else word[0] if word else ""


def _cover(tag: Any) -> Any:
    img = tag.select_one("img[src]") if tag else None
    return urljoin(_SITE, img["src"]) if img else None


def _pages(soup: Any) -> int:
    """What fits on one page comes without the bar. _listed still counts its rows."""
    bar = soup.select_one("nav.pagination")
    return _number(r"^Page \d+ of (\d+)$", _line(bar.select_one(".muted"))) if bar else 1


def _listed(net: Net, slug: str) -> List[tuple]:
    """[(number, title, open to everyone)], all that the site says it has published; since 2026-12 its list also
    has the chapters that are not translated yet, in another state. Its pages are kept for
    minutes, so they can be of different age: the highest number said is the one to meet."""
    rows: dict = {}
    page, last, said = 1, 1, 0
    while page <= last:
        soup = _soup(net.page(f"{_SITE}/novels/{slug}/chapters/?order=oldest&page={page}"))
        tools = soup.select_one(".chapter-tools[data-total]")
        said = max(said, _number(r"^(\d+)$", tools["data-total"]) if tools
                   else _number(r"^(\d+) chapters? published\b", _line(soup.select_one(".page-head .lead"))))
        if not said:
            return []
        rows.update((int(li["data-chapter-number"]), (_line(li.strong), li.select_one(".chapter-tag-basic") is None)) for li in soup.select("ol.chapter-list li[data-chapter-number]")
                    if li.get("data-chapter-state", "ready") == "ready")
        last = _pages(soup)
        page += 1
    if len(rows) != said:
        raise SourceError(f"inkserial.live returned {len(rows)} of {said} chapters")
    return [(n, *row) for n, row in sorted(rows.items())]


def _spans(numbers: Iterable[int]) -> List[str]:
    """[1, 4, 5, 6] -> ["1", "4-6"]."""
    runs: List[list] = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return [f"{a}" if a == z else f"{a}-{z}" for a, z in runs]


def _is_english(blocks: list) -> bool:
    """These four are 8 to 16 of 100 words in every chapter read, and none in the Chinese one."""
    said = re.findall(r"[a-z]+", " ".join(b[2] for b in blocks if b[0] != "img").lower())
    return len(said) < 100 or sum(w in ("the", "and", "of", "to") for w in said) >= 0.02 * len(said)


class Inkserial(Source):
    site = "inkserial"
    keeps = frozenset({"italics", "count"})
    rules = Rules(
        lines=(re.compile(r"to see the ununderlined version of the novel, please download\W*"),),
        tails=(re.compile(r"\s*\(To be continued\.[^()]*\b(?:votes?|tickets?|support)\b[^()]*\)\s*$", re.I),))

    def series(self, url: str, net: Net) -> Series:
        m = _LINK.fullmatch(urlsplit(url).path)
        if not m:
            raise SourceError("this is not a link to a novel on inkserial.live")
        slug = m[1]
        soup = _soup(net.page(f"{_SITE}/novels/{slug}/"))
        info = soup.select_one(".work-hero")
        title = _line(info and info.h1)
        if not title:
            raise SourceError("inkserial.live did not return this novel")
        listed = _listed(net, slug)
        rows = [{"sid": f"{n}", "label": f"Chapter {n}" + (f": {name}" if name and name != f"Chapter {n}" else ""), "volume": "", "state": "open" if free else "locked"}
                for n, name, free in listed]
        # A list that begins at 0 has no more than one that begins at 1.
        there, highest = {n for n, *_row in listed}, max((n for n, *_row in listed), default=0)
        missing = [n for n in range(1, highest + 1) if n not in there]
        refuse, remarks = "", []
        if len(missing) > 0.05 * highest:
            refuse = f"inkserial.live lacks {len(missing):,} of the {highest:,} chapters of this novel, so it is not downloaded."
        elif missing:
            one = len(missing) == 1
            remarks = [f"Chapter{'' if one else 's'} {', '.join(_spans(missing))} {'is' if one else 'are'} missing on this site."]
        locked = sum(r["state"] == "locked" for r in rows)
        if locked:
            remarks.append(f"{locked:,} of the {len(rows):,} chapters need an account on inkserial.live, so they are not downloaded.")
        author = _line(info.select_one(".work-byline strong"))
        return Series(
            id=slug, title=title, url=f"{_SITE}/novels/{slug}/", form=WEB, authors=[author] if author else [],
            description=markup.html_text(str(info.select_one(".synopsis") or "")), tags=[_line(a) for a in info.select(".tag-row a.pill")],
            status=_status(_line(info.select_one(".work-state strong, .badge"))), cover=_cover(soup.select_one(".work-cover-wrap")),
            editions=[Edition("", "Inkserial", len(rows), ai=True, first=rows[0]["label"], last=rows[-1]["label"], locked=locked)] if rows else [],
            extra={"rows": rows}, remarks=remarks, refuse=refuse)

    def units(self, series: Series, edition: str, net: Net) -> List[dict]:
        return [dict(r) for r in series.extra["rows"]]

    def text(self, series: Series, row: dict, net: Net) -> Page:
        soup = _soup(net.page(f"{_SITE}/novels/{series.id}/chapter/{row['sid']}/"))
        shell, body = soup.select_one("#reader-shell"), soup.select_one("article.chapter-content")
        if shell is None or body is None or shell.get("data-work") != series.id or not shell.get("data-chapter"):
            raise BadBody("inkserial.live did not return this chapter")
        if shell.get("data-basic") or shell.get("data-no-text"):
            raise Locked("inkserial.live shows its translation of this chapter only to people with an account")
        blocks = markup.html_blocks(body.decode_contents())
        if not blocks:
            raise BadBody("inkserial.live returned an empty chapter")
        if not _is_english(blocks):
            raise BadBody("the site has not translated it yet: it is Chinese in Latin letters")
        return Page(blocks, stated=_number(r"(?:^|\| )([\d,]+) words?$", _line(soup.select_one("[data-reader-word-count], .chapter-heading .muted"))), ident=shell["data-chapter"])

    def search(self, query: str, net: Net) -> List[Hit]:
        found, pages = {}, 1
        for page in (1, 2):  # what fits best can stand anywhere, but a search has no time for more
            if page > pages:
                break
            soup = _soup(net.page(f"{_SITE}/novels/?" + urlencode({"q": query, **({"page": page} if page > 1 else {})})))
            results = soup.select_one("#work-results")
            cards = results.select("article.work-card") if results else []
            if not cards:
                if results and _line(results.select_one(".empty-state h3")).startswith("No novels match"):
                    break
                raise SourceError("inkserial.live did not answer the search")
            pages = _pages(results)
            for card in cards:
                link = card.select_one("a.card-title-link")
                # "3500 of 4017 translated", "Ongoing, 1,459 chapters". A card without it is still a hit.
                line = _line(card.select_one(".card-translation, .card-count"))
                said = re.search(r"\d[\d,]*", line)
                count = int(said[0].replace(",", "")) if said else None
                author = _line(card.select_one(".card-author"))
                if count != 0:
                    found.setdefault(link["href"], Hit(
                        site=self.site, url=urljoin(_SITE, link["href"]), title=_line(link), form=WEB, count=count, locked=max(0, (count or 0) - _FREE), ai=True,
                        authors=[author] if author else [], cover=_cover(card),
                        status=_line(card.select_one(".badge")) or _status(line)))
        return list(found.values())
