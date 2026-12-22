"""novels/sources/raeinovels.py held to the contract of every novel source, and what is its
own. tests/fixtures/novels/raeinovels/ has answers in the shape the API gave on 2026-12-19,
without the fields nobody reads; all novels, names and words in them are made up.
"""
from __future__ import annotations

import copy
import io
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from novels import text as T
from novels.sources import WEB, BadBody, Gone, Locked, SourceError
from novels.sources.raeinovels import RaeiNovels
from tests.novel_site_contract import Answer, NovelSiteContract

FIXTURES = Path(__file__).parent / "fixtures" / "novels" / "raeinovels"
ID, SLUG = "6a50c0ffee00000000000001", "the-lamp-keepers-ledger"
PICS = "https://ewr1.vultrobjects.com/novel-covers/the-lamp-keepers-ledger"


def answer(name):
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


def sid(n):
    return f"6a50c0ffee000000000001{n:02d}"


CHAPTERS = {n: answer(f"chapter_{name}") for n, name in ((1, "notes"), (2, "windows"), (3, "pictures"))}


def chapter(n, html=None, **more):
    c = copy.deepcopy(CHAPTERS[3])
    html = f"<p>The first line of {n}.</p>\n<p>The last line of {n}.</p>\n" if html is None else html
    c["data"].update(id=sid(n), chapterNumber=n, chapterContentHtml=html, novelBlocks=[], stats={"wordCount": 10}, **more)
    return c


def listed(grown):
    """`grown`: chapter 5 is no longer ready but posted."""
    data = answer("chapters")
    if grown:
        row = data["data"]["scheduledChapters"].pop(0)
        row["raeiNovels"]["chapterStatus"] = "posted"
        data["data"]["chapters"].append(row)
        data["data"]["pagination"]["total"] += 1
    return data


class TestRaeiNovels(NovelSiteContract):
    site = "raeinovels"
    links = {f"https://raeinovels.com/novel/{SLUG}/3": ID, f"https://raeinovels.com/novel/{SLUG}": ID,
             f"http://www.raeinovels.com/novel/{SLUG}/0/?x=1": ID, "https://raeinovels.com/novel/The-Lamp-Keepers-Ledger/": ID}
    foreign = ("https://raeinovels.com/", "https://raeinovels.com/novel", "https://raeinovels.com/about", "https://raeinovels.com/novel/no-such-novel",
               f"https://raeinovels.com/novel/{SLUG}/edit", "https://raeinovels.com/novel/the-locked-lamp")
    labels = ("Chapter 0: Prologue", "Chapter 1 (v1c1): 1. The Ledger", "Chapter 2 (v1c2)", "Chapter 3", "Chapter 4", "Chapter 5",
              "Chapter 6: A Gift", "Chapter 7")
    locked = ("Chapter 5", "Chapter 7")
    texts = {sid(0): ("The first line of 0.", "The last line of 0.", 10),
             sid(1): ("The keeper read The Book of Wicks[1] by the window.", "[2] lol", 47),
             sid(2): ("A New Task!", "Then it was dark.", 42), sid(3): ("The tower stood.", "And it went on standing.", 16)}
    failures = {sid(5): Locked, sid(7): Locked, "6a50c0ffee000000000001ff": Gone}
    query = "lamp"
    hits = (("The Lamp Keeper's Ledger", 8, True), ("Lamp Oil", 12, True))
    added = "Chapter 5"

    def is_text(self, url):
        return "/chapters/" in url

    def reply(self, url):
        u = urlsplit(url)
        if u.hostname == "ewr1.vultrobjects.com":
            buf = io.BytesIO()
            Image.new("RGB", (60, 90), "teal").save(buf, "WEBP")
            return Answer(buf.getvalue(), kind="image/webp") if " " not in url else Answer("?", 400)
        q, parts = parse_qs(u.query), u.path.split("/")[1:]
        assert u.hostname == "api.raeinovels.com" and parts[0] == "novels" and q["public"] == ["true"]
        if len(parts) == 1:
            return Answer(answer("search") if q["search"] == [self.query] else {"success": True, "data": {"novels": [], "total": 0}})
        if len(parts) == 2 and parts[1] == "the-locked-lamp":
            return Answer({"success": True, "data": answer("search")["data"]["novels"][0]})
        if len(parts) == 2 and parts[1].lower() == SLUG:  # in any spelling, but only here
            return Answer(answer("novel"))
        if parts[1] != SLUG:
            return Answer({"success": False, "message": "Novel not found"}, 404)
        if len(parts) == 3:
            assert q["limit"] == ["1000"], "the default is 50"
            return Answer(listed(self.grown))
        n = int(parts[3])
        assert n != 7 and (n != 5 or self.grown), "a chapter that is not posted is never asked for"
        return Answer(CHAPTERS.get(n) or chapter(n))

    def test_details(self):
        s = self.read()[1]
        assert (s.title, s.form, s.authors, s.status) == ("The Lamp Keeper's Ledger", WEB, ["등대"], "Ongoing")
        assert s.url == f"https://raeinovels.com/novel/{SLUG}" and s.cover == f"{PICS}/Lamp%20cover_1783.webp"
        assert s.description == "A keeper counts lamps.\n\nOne is missing." and s.tags == ["fantasy", "drama", "slow burn"]
        assert s.editions[0].ai

    def page(self, n, data=None):
        src, s, _e, rows = self.read()
        row = next(r for r in rows if r["sid"] == sid(n))
        return src.text(s, row, self.net((lambda url: Answer(data)) if data else None))

    def test_a_note_stands_at_the_end_and_leaves_its_number(self):
        page = self.page(1)
        assert T.canon(page.blocks) == [
            ["p", "", "The keeper read The Book of Wicks[1] by the window.", [[16, 36, "i"]]],
            ["p", "", "It would burn forever…[2] & a day.", []],
            ["p", "break", "* * *", []],
            ["p", "", "She closed The Book[1] and the shutters.", []],  # no such note
            ["p", "", "{a thought in braces}", [[1, 20, "i"]]],         # the story's own
            ["p", "break", "* * *", []],                                # a line of "@"
            ["p", "", "The tide came in.", []],                         # a note without a text
            ["p", "footnote", "[1] a play on <wax> & words", []],
            ["p", "footnote", "[2] lol", []]]
        assert page.received == page.stated == 35, "the notes do not stand in for words that are missing"

    def test_a_window_keeps_its_lines(self):
        blocks = T.canon(self.page(2).blocks)
        assert [(b[1], b[2]) for b in blocks] == [
            ("system", "A New Task!"), ("system", "Light <seven> lamps."), ("system", "Reward: oil"), ("", "The words hung in the air."),
            ("system", "[Talk] Who lit the old tower?"), ("system", "- It was not me"), ("system", "> Nor me"), ("system", "- Somebody did"),
            ("", "She scrolled down."), ("", "First remark"), ("", "Second remark"), ("", "Then it was dark.")]

    def test_a_box_becomes_its_pictures_and_no_card_for_another_novel(self):
        page = self.page(3)
        assert [b[1:3] for b in page.blocks if b[0] == "img"] == [
            [f"{PICS}/The%20Keeper_1784.webp", "The Keeper"], [f"{PICS}/The%20Tower%20&%20Sea_1784.webp", "The Tower & Sea"]]
        assert "block:" not in str(page.blocks) and page.removed == [["site line", "[novels]"]] and len(page.remarks) == 1

    @pytest.mark.parametrize("data,kind", [
        (chapter(0, raeiNovels={"chapterStatus": "ready"}), Locked), (chapter(0, "", raeiNovels={"chapterStatus": "ready"}), Locked),
        (chapter(0, ""), BadBody), (chapter(0, "<p> </p>"), BadBody), ({"success": True, "data": {"id": sid(0)}}, BadBody), ({"success": True}, BadBody)])
    def test_a_page_that_is_no_open_chapter(self, data, kind):
        with pytest.raises(kind):
            self.page(0, data)

    @pytest.mark.parametrize("later,ok", [([3, 4, 6], True), ([3, 4], False), ([2, 3, 4], False)])
    def test_a_list_in_pages_is_read_to_the_end_or_refused(self, later, ok):
        rows = {c["chapterNumber"]: c for c in answer("chapters")["data"]["chapters"]}

        def reply(url):
            if "/chapters?" not in url:
                return self.reply(url)
            numbers = later if "page=2" in url else [0, 1, 2]
            return Answer({"success": True, "data": {"chapters": [rows[n] for n in numbers], "pagination": {"total": 6, "pages": 2}}})
        link = f"https://raeinovels.com/novel/{SLUG}"
        if ok:
            assert [r["sid"] for r in RaeiNovels().series(link, self.net(reply)).extra["rows"]] == [sid(n) for n in (0, 1, 2, 3, 4, 6)]
        else:
            with pytest.raises(SourceError, match="of 6 chapters"):
                RaeiNovels().series(link, self.net(reply))

    def test_a_private_novel_is_refused_before_its_list_is_asked_for(self):
        asked = []
        with pytest.raises(SourceError, match="does not show"):
            RaeiNovels().series("https://raeinovels.com/novel/the-locked-lamp", self.net(lambda url: asked.append(url) or self.reply(url)))
        assert len(asked) == 1

    def test_a_hit_says_what_is_open(self):
        hit = RaeiNovels().search(self.query, self.net())[0]
        assert (hit.count, hit.locked, hit.alt_titles, hit.url) == (8, 2, ["등대지기의 장부"], f"https://raeinovels.com/novel/{SLUG}")
