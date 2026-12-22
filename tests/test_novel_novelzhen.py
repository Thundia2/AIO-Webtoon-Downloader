"""novels/sources/novelzhen.py held to the contract of every novel source, and what is its
own. tests/fixtures/novels/novelzhen/ holds pages of 2026-12-19 cut down to their data block:
keys, flat form, tags and marks are the site's, all titles, names and words are made up.
"""
from __future__ import annotations

import io
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from novels import clean
from novels import text as T
from novels.sources import LIGHT, UNKNOWN, BadBody, Empty, Gone, SourceError
from novels.sources.novelzhen import Novelzhen, _data
from tests.novel_site_contract import Answer, NovelSiteContract

FIXTURES = Path(__file__).parent / "fixtures" / "novels" / "novelzhen"
SLUG = "the-lamp-keeper-of-the-quiet-harbour-and-the-gre"  # cut at 48 signs
HOST = "https://novelzhen.com"


def saved(name):
    return (FIXTURES / f"{name}.html").read_text("utf-8")


def page(data):
    """A page with this in its data block, flat as the site has it."""
    flat = [["ShallowReactive", 1], {"data": 2}, ["ShallowReactive", 3]]

    def put(v):
        n = len(flat)
        flat.append(None)
        flat[n] = {k: put(x) for k, x in v.items()} if isinstance(v, dict) else [put(x) for x in v] if isinstance(v, list) else v
        return n
    put(data)
    return f'<html><script type="application/json" data-ssr="true" id="__NUXT_DATA__">{json.dumps(flat)}</script></html>'


NOVEL, LISTED = _data(saved("novel_copy"), "single-novel:"), _data(saved("novel_copy"), "chapters-all-")
FIRST = str(LISTED[0]["id"])


def chapter(sid, content=None, count=None):
    content = f"<p>The first line of {sid}.</p>\n<p>The last line of {sid}.</p>" if content is None else content
    count = len(re.sub("<[^>]+>", " ", content).split()) if count is None else count
    return {"chapter-x": {"chapter": {"id": sid, "novel_id": NOVEL["id"], "content": content, "wordcount": count}, "totalChapters": "7"}}


def numbered(rows):
    """Addresses are places in the list."""
    return [{**r, "index": n, "slug": f"{SLUG}-chapter-{n}"} for n, r in enumerate(rows, 1)]


BAD = {901: chapter(901, "", 0), 902: chapter(902, "", 700), 903: chapter(903, "<p></p>", 3), 904: {"chapter-x": {"chapter": None}},
       905: {"origin-x": {"origin": "english"}}}


class TestNovelzhen(NovelSiteContract):
    site = "novelzhen"
    links = {f"{HOST}/novel/{SLUG}": "70117", f"https://www.novelzhen.com/novel/{SLUG}/": "70117", f"{HOST}/novel/{SLUG}?x=1": "70117",
             f"{HOST}/novel/{SLUG}/{SLUG}-chapter-3": "70117"}
    foreign = (f"{HOST}/", f"{HOST}/novel", f"{HOST}/genre/xianxia", f"{HOST}/search?q=lamp", f"{HOST}/novel/no-such-novel",
               f"{HOST}/novel/{SLUG.title()}")
    labels = ("Prologue: The Lamp", "Chapter 2: The Grey Cat", "Chapter 3: The Keeper's Bread", "Chapter 4: Rain (1/2)", "Chapter 5",
              "Chapter 6 - 710 638 The Table_1", "Chapter 7: Volume Notes")
    texts = {FIRST: ("The lamp on the table burned low.", "Rain fell over quiet fields.", 22), "800109": (
        "The first line of 800109.", "The last line of 800109.", 10)}
    failures = {"901": Empty, "902": BadBody, "903": BadBody, "904": BadBody, "905": BadBody, "906": Gone, "907": SourceError, "999": Gone}
    query = "lamp"
    hits = (("My Lamp Levels Up", 445, True), (NOVEL["title"], 7, False), ("Lamp of the North", 932, True))
    added = "Chapter 2.5: The Bread"
    broken = False  # the list has the rows of `failures` too

    def is_text(self, url):
        return bool(re.search(r"-chapter-\d+$", url))

    def listed(self):
        rows = [*LISTED]
        if self.grown:  # in the middle: every later chapter moves to another address
            rows.insert(2, {**LISTED[0], "id": 800999, "title": self.added})
        if self.broken:
            rows += [{**LISTED[0], "id": n, "title": str(n)} for n in range(901, 908)]
        return numbered(rows)

    def reply(self, url):
        u = urlsplit(url)
        if u.hostname == "media.novelzhen.com":
            buf = io.BytesIO()
            Image.new("RGB", (60, 90), "teal").save(buf, "JPEG")
            return Answer(buf.getvalue(), kind="image/jpeg")
        assert u.hostname == "novelzhen.com"
        if u.path == "/search":
            return Answer(saved("search_lamp" if parse_qs(u.query)["q"] == [self.query] else "search_none"))
        if u.path == f"/novel/{SLUG}":
            rows = self.listed()
            return Answer(page({f"single-novel:{SLUG}": {**NOVEL, "chapter_count": len(rows)}, "chapters-all-70117": rows})
                          if self.grown or self.broken else saved("novel_copy"))
        row = next((r for r in self.listed() if u.path == f"/novel/{SLUG}/{r['slug']}"), None)
        if row is None or row["id"] == 906:
            return Answer(page({}), 404)
        if row["id"] == 907:
            return Answer("busy", 503)
        return Answer(saved("chapter_copy") if row["id"] == LISTED[0]["id"] else page(BAD.get(row["id"]) or chapter(row["id"])))

    def test_what_is_no_text_is_said_and_not_returned(self):
        self.broken = True
        super().test_what_is_no_text_is_said_and_not_returned()

    def test_details(self):
        _src, s, e, _rows = self.read()
        assert (s.form, s.authors, s.status, s.tags) == (UNKNOWN, ["Quill Harbour", "\u71c8\u5b88"], "Ongoing", ["Drama", "Harem", "Comedy"])
        assert s.description == "Filler synopsis, first line.\n\nSecond & last <Lamp> line." and s.cover == NOVEL["image"]
        assert not e.ai and s.remarks == ["Novelzhen copied this novel from novelbuddy.me, without its italics and pictures."]

    def test_a_chapter_put_in_changes_no_other_row_and_its_address_is_todays(self):
        before = self.read()[3]
        self.grown = True
        src, s, _e, after = self.read()
        assert [r for r in after if r["sid"] != "800999"] == before
        moved = src.text(s, after[-1], self.net())
        assert s.extra["slugs"][after[-1]["sid"]].endswith("-chapter-8") and moved.ident == after[-1]["sid"]

    def test_a_list_older_than_the_chapters_gives_the_other_ones_name(self):
        src, s, _e, rows = self.read()
        self.grown = True
        assert src.text(s, rows[-1], self.net()).ident != rows[-1]["sid"], "novels/run.py _whole refuses it"

    def test_a_list_cut_short_is_refused(self):
        with pytest.raises(SourceError, match="only 3 of 7"):
            site(rows=LISTED[:3], chapter_count=7)
        with pytest.raises(SourceError):
            Novelzhen().series(f"{HOST}/novel/{SLUG}", net_of({f"single-novel:{SLUG}": NOVEL}))


def net_of(*answers):
    """The site answers with these data blocks in turn, the last one for ever."""
    left = list(answers)
    net = NovelSiteContract.net(None, lambda url: net.asked.append(url) or Answer(page(left.pop(0) if len(left) > 1 else left[0])))
    net.asked = []
    return net


def site(names=None, rows=None, **details):
    """(series, units) of a novel with these details."""
    rows = numbered([{**LISTED[0], "id": n, "title": x} for n, x in enumerate(names, 1)] if names else rows or LISTED)
    net = net_of({f"single-novel:{SLUG}": {**NOVEL, "chapter_count": len(rows), **details}, f"chapters-all-{NOVEL['id']}": rows})
    s = Novelzhen().series(f"{HOST}/novel/{SLUG}", net)
    return s, Novelzhen().units(s, "", net)


def read(content, label="Chapter 5", volume=False):
    """(page, what the cleaner leaves of it, what it takes out)."""
    s = type("S", (), {"url": f"{HOST}/novel/x", "extra": {"slugs": {"1": "x-chapter-1"}}})
    p = Novelzhen().text(s, {"sid": "1"}, net_of(chapter(1, content)))
    kept, removed, _flags = clean.clean(T.canon(p.blocks), label, rules=Novelzhen.rules, volume=volume)
    return p, [b[2] for b in kept], [t for _rule, t in removed]


@pytest.mark.parametrize("details,ai,remarks", [
    ({"origin": "chinese", "translator": "Gemini 3.1 Flash Lite", "source_site": None}, True, []),
    ({"title": "MTL - Lamp of the North"}, True, ["Novelzhen copied this novel from novelbuddy.me, without its italics and pictures."]),
    ({"translator": "novelbin.me", "source_site": None}, False, ["Novelzhen copied this novel from novelbin.me, without its italics and pictures."]),
    ({"translator": None, "source_site": None}, False, ["Novelzhen has this novel without italics and pictures."])])
def test_where_a_novel_comes_from(details, ai, remarks):
    s, _rows = site(**details)
    assert (s.editions[0].ai, s.remarks) == (ai, remarks)


def test_a_title_whose_rows_are_volumes_gives_one_book_each():
    names = [*(f"Volume {n}" for n in range(1, 24)), "Volume 24 epilogue", "Winter story"]
    s, rows = site(names)
    assert s.form == LIGHT and [r["volume"] for r in rows] == names
    s, rows = site([f"Volume {v}, Chapter {c}: Rain" for v in (1, 2) for c in range(1, 9)])
    assert s.form == UNKNOWN and not any(r["volume"] for r in rows)


def test_what_stands_in_angle_brackets_is_the_storys_and_not_in_the_sites_count():
    p, kept, _removed = read("<p>The <<Guide to Lamps>> lay open.</p>\n<p><I am the King></p>\n<p>3 < 4 and <b>bold</b> <Brave></p>\n<p>a<br/>b</p>")
    assert kept == ["The <<Guide to Lamps>> lay open.", "<I am the King>", "3 < 4 and bold <Brave>", "a\nb"]
    assert p.blocks[2][3] == [[10, 14, "b"]] and (p.stated, p.received) == (8, 8)


def test_the_count_includes_the_invisible_words():
    p, kept, _removed = read("<p>Rain\u200c \u200cfell\u200c \u200c\u200c</p>")
    assert (p.stated, p.received, kept) == (3, 3, ["Rain fell"])


AD = "\U0001d4c9\U0001d4c9\U0001d4c0.\U0001d4c9\U0001d4cc"  # ttk.tw in script letters


@pytest.mark.parametrize("line,left", [
    ("The cat slept. ===== CHAPTER 502 =====", "The cat slept."),
    ("===== CHAPTER 502 =====", None),
    ("The sign said CHAPTER 502 == END", "The sign said CHAPTER 502 == END"),
    (f"Every day a lamp with you, {AD} is very bright.", None),
    (f"The cat slept. Every day a lamp with you, {AD} is very bright. It rained.", "The cat slept. It rained."),
    (f"\u201cThe cat sleeps.\u201d Lamps by {AD}", "\u201cThe cat sleeps.\u201d"),
    ("This Volume is Translated by lampman", None),
    ("This volume is translated by him, and he is proud of it, as he told everybody who came to the harbour that winter.",) * 2,
    ("https://thelamp.wordpress.com/", None),
    ("He typed https://thelamp.wordpress.com/ again.",) * 2,
    ("Translator:\u00a0Lamp Translations\u00a0\u00a0Editor:\u00a0Lamp Translations", None),
    ("Translator: a lamp is also a fool here.",) * 2,
    ("Chapter 710: Chapter 638: Lighting a Lamp_1 Chapter 710: Chapter 638: Lighting a Lamp_1 The cat slept.", "The cat slept."),
    ("Chapter 710: The cat slept on it.",) * 2])
def test_what_is_not_the_storys_goes_and_nothing_else(line, left):
    _p, kept, removed = read(f"<p>The lamp burned.</p>\n<p>{line}</p>\n<p>Rain fell.</p>")
    assert kept == ["The lamp burned.", *([left] if left else []), "Rain fell."]
    assert bool(removed) == (left != line)


def test_the_search_asks_for_what_is_read_first_and_for_a_second_page_only_when_there_is_one():
    def hits(*ids, of):
        return {"search-init-x": [{"id": n, "title": f"Lamp {n}", "slug": f"lamp-{n}", "chapter_count": 3, "origin": "english", "total_count": of}
                                  for n in ids]}
    net = net_of(hits(*range(20), of=20))
    assert len(Novelzhen().search("the lamp", net)) == 20 and net.asked == [f"{HOST}/search?q=the+lamp&sort=views-all"]
    net = net_of(hits(*range(20), of=286), hits(19, 20, of=286))  # equal views: a hit can stand on both
    assert [h.url for h in Novelzhen().search("lamp", net)] == [f"{HOST}/novel/lamp-{n}" for n in range(21)]
    assert net.asked[1:] == [f"{HOST}/search?q=lamp&sort=views-all&page=2"]
    with pytest.raises(SourceError):
        Novelzhen().search("lamp", net_of({"search-init-x": None}))
    with pytest.raises(SourceError):
        Novelzhen().search("lamp", net_of({"splash-top": []}))


def test_a_hit():
    h = Novelzhen().search("lamp", NovelSiteContract.net(None, lambda url: Answer(saved("search_lamp"))))[0]
    assert (h.alt_titles, h.authors, h.status) == (["\u6211\u7684\u71c8\u5347\u7d1a\u4e86"], ["\u71c8\u4e0b\u5ba2"], "Ongoing")
    assert h.url == f"{HOST}/novel/my-lamp-levels-up" and h.cover.startswith("https://media.novelzhen.com/")
