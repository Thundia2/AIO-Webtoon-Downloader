"""novels/sources/starlittales.py held to the contract of every novel source, and what is
its own. tests/fixtures/novels/starlittales/ has the shapes of the API's answers of
2026-12-19: keys, tags, attributes and the Ko-fi button are real; titles, names, ids and
all text are made up.
"""
from __future__ import annotations

import copy
import io
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from novels import choose
from novels.sources import WEB, BadBody, Gone, Locked, SourceError
from novels.sources.starlittales import StarlitTales, _label, _missing, _without_button
from tests.novel_site_contract import Answer, NovelSiteContract

FIXTURES = Path(__file__).parent / "fixtures" / "novels" / "starlittales"
SLUG = "the-lamplighter-s-quiet-cat-quick-transmigration"
NOVEL_URL = f"https://starlit-tales.com/novel/{SLUG}"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


CHAPTERS = {str(c["id"]): c for c in (fixture(f.stem) for f in sorted(FIXTURES.glob("chapter_*.json")))}
BLANK = CHAPTERS["5102"]


def chapter(sid, **more):
    return {**BLANK, "id": int(sid), "content": f"<p>The first line of {sid}.</p><p>The last line of {sid}.</p><p><br></p>", **more}


class TestStarlitTales(NovelSiteContract):
    site = "starlittales"
    links = {NOVEL_URL: "901", f"{NOVEL_URL}/chapter/3": "901", f"https://www.starlit-tales.com/novel/{SLUG}/?x=1#top": "901",
             "https://starlit-tales.com/novel/The-Lamplighter-s-Quiet-Cat-Quick-Transmigration/chapter/10.5/": "901"}
    foreign = ("https://starlit-tales.com/", "https://starlit-tales.com/novel", "https://starlit-tales.com/novel/901", "https://starlit-tales.com/novel/901/chapter/1",
               "https://starlit-tales.com/translator/marigold", "https://starlit-tales.com/post/5", "https://starlit-tales.com/novel/no-such-novel")
    labels = ("Chapter 1 - The Lamp – “Lit at Last.”", "Chapter 2: The Cat’s Window", "Chapter 3 - A Letter for the Gardener (1)", "Chapter 4 - Month 2: Rain",
              "Chapter 7", 'Chapter 8 - "Who Rang?"', "Chapter 10 - The Long Road", "Chapter 11 - The Very Last Bell")
    locked = ("Chapter 10 - The Long Road", "Chapter 11 - The Very Last Bell")
    texts = {"5101": ("“The lamp is lit.”", "The button is not below the story.", 43),
             "5102": ("The cat sat.", "“Who left the door open?”", 44),
             "5103": ("Rain fell on the garden.", "The letter was wet.", 22),
             "5104": ("The first line of 5104.", "The last line of 5104.", 10)}
    failures = {"5109": Locked, "5111": Gone, "5113": BadBody, "5114": BadBody, "5115": BadBody, "5116": SourceError}
    query = "the lamplighter's cat"
    hits = (("The Lamplighter’s Cat", 120, False), ("After the Rain, the Lamplighter's Cat Came Back", 40, False),
            ("The Lamplighter’s “Quiet” Cat [Quick Transmigration]", 8, False))
    added = "Chapter 12 - One More Bell"

    def is_text(self, url):
        return "/api/chapters/" in url

    def reply(self, url):
        u = urlsplit(url)
        assert u.hostname == "api.starlit-tales.com", "its pages are empty shells"
        if u.path.startswith("/uploads/covers/"):
            buf = io.BytesIO()
            Image.new("RGB", (60, 90), "teal").save(buf, "JPEG")
            return Answer(buf.getvalue(), kind="image/jpeg")
        if u.path == "/api/novels":
            listed = fixture("catalogue")
            assert parse_qs(u.query)["pageSize"] == ["5000"]
            return Answer({**listed, "items": [], "totalCount": 0, "totalPages": 0} if "search" in parse_qs(u.query) else listed)
        kind, name = u.path.removeprefix("/api/").split("/")
        if kind == "novels":
            assert not name.isdecimal(), "a 401"
            if name.lower() != SLUG:
                return Answer(fixture("error_404"), 404)
            novel = fixture("novel")
            if self.grown:
                novel["chapters"].append({**novel["chapters"][0], "id": 5199, "chapterNumber": 12.0, "title": "One More Bell"})
            return Answer(novel)
        return {"5111": Answer(fixture("error_404"), 404), "5112": Answer(chapter(1)), "5113": Answer(chapter(5113, content="<p><br></p>")),
                "5114": Answer(chapter(5114, novelId=902)), "5115": Answer({}), "5116": Answer("busy", 503),
                }.get(name) or Answer(CHAPTERS.get(name) or chapter(name))

    def test_another_chapter_than_the_asked_one_is_known_by_its_id(self):
        src, s, _e, _rows = self.read()
        assert src.text(s, {"sid": "5112"}, self.net()).ident == "1"  # novels/run.py _whole refuses it

    def test_details(self):
        s = self.read()[1]
        assert (s.title, s.form, s.authors, s.status) == ("The Lamplighter’s “Quiet” Cat [Quick Transmigration]", WEB, ["Invented Author"], "Completed")
        assert s.url == NOVEL_URL and s.cover.startswith("https://api.starlit-tales.com/uploads/covers/")
        assert s.description == "A filler synopsis, first paragraph.\n\nTheme: Second & last."
        assert s.tags == ["Drama", "Mystery", "Rebirth", "Slow Burn Romance"]
        assert not s.editions[0].ai and not s.refuse
        assert s.remarks == ["This site does not say whether its translations were made by people or by AI.",
                             "Chapters 5-6, 9 are missing on this site."]

    def test_the_lock_is_read_from_isfree_and_never_from_freeat(self):
        rows = self.read()[3]
        listed = {str(c["id"]): c for c in fixture("novel")["chapters"]}
        assert {listed[r["sid"]]["freeAt"] is not None for r in rows if r["state"] == "open"} == {True, False}

    def test_the_first_lines_of_a_locked_chapter_are_not_taken_for_it(self):
        assert CHAPTERS["5109"]["preview"] and not CHAPTERS["5109"]["content"]
        src, s, _e, rows = self.read()
        with pytest.raises(Locked):
            src.text(s, next(r for r in rows if r["sid"] == "5109"), self.net())

    def test_every_chapter_can_be_asked_for_by_its_number(self):
        rows = self.read()[3]
        assert [rows[i]["sid"] for i in choose.choose("3-4,8", rows)[0]] == ["5103", "5104", "5107"]


def series(**more):
    """The fixture's novel, changed."""
    net = NovelSiteContract.net(None, lambda url: Answer({**fixture("novel"), **more}))
    return StarlitTales().series(NOVEL_URL, net)


@pytest.mark.parametrize("title,label", [
    ("Chapter 12 - Name", "Chapter 12 - Name"), ("Chapter 12", "Chapter 12"), ("12. Name", "12. Name"), (" Name  of it ", "Chapter 12 - Name of it"),
    ("Side Story 1 (Part 1)", "Chapter 12 - Side Story 1 (Part 1)"), ("", "Chapter 12"), (None, "Chapter 12")])
def test_a_name_without_a_number_gets_it(title, label):
    assert _label({"title": title, "chapterNumber": 12.0}) == label


def test_a_chapter_in_two_parts():  # 70.1 and 70.2, and no 70: seen on one novel
    assert _label({"title": "Chapter 70.1", "chapterNumber": 70.1}) == "Chapter 70.1"
    assert _label({"title": "Name", "chapterNumber": 70.2}) == "Chapter 70.2 - Name"


@pytest.mark.parametrize("numbers,said", [
    ([], ""), ([1, 2, 3], ""), ([0, 1, 2], ""), ([1, 2.1, 2.2, 3], ""), ([1, 3], "Chapter 2 is missing on this site."),
    ([1, 5], "Chapters 2-4 are missing on this site."), ([3, 5], "Chapters 1-2, 4 are missing on this site.")])
def test_missing_numbers(numbers, said):
    assert _missing(map(float, numbers)) == said


def test_authors_that_are_none():
    assert series(author=None).authors == series(author=" marigold").authors == []
    assert series(translators=[]).authors == ["Invented Author"]


def test_a_novel_without_chapters_has_nothing_to_download_and_a_list_that_is_none_is_said():
    assert series(chapters=[]).editions == []
    with pytest.raises(SourceError):
        series(chapters=None)


P = ["p", "", "She spoke.", []]
BUTTON = ["img", "https://storage.ko-fi.com/cdn/kofi5.png", "Support me on Ko-fi", ""]


@pytest.mark.parametrize("blocks,left", [
    ([P, ["p", "", "Support", []], BUTTON], 1), ([P, BUTTON], 1), ([P, ["p", "", "Support", [[0, 7, "b"]]]], 1), ([BUTTON], 0), ([], 0),
    ([P, ["p", "", "Support", []]], 2),                              # plain: a word of the story
    ([P, ["p", "", "Support", [[0, 7, "b"]]], P], 3), ([P, BUTTON, P], 3),  # not at the end
    ([P, ["img", "https://pics.example.com/a.jpg", "", ""]], 2)])
def test_the_button_goes_from_the_very_end_only(blocks, left):
    kept, removed = _without_button(blocks)
    assert kept == blocks[:left] and [text for _rule, text in removed] == [b[2] for b in reversed(blocks[left:])]


def text_of(**more):
    net = NovelSiteContract.net(None, lambda url: Answer(chapter(5102, **more)))
    return StarlitTales().text(type("S", (), {"id": "901"}), {"sid": "5102"}, net)


def test_what_was_cut_is_on_record():
    assert text_of(content=CHAPTERS["5101"]["content"]).removed == [["site line", "Support me on Ko-fi"], ["site line", "Support"]]
    assert text_of(content=BLANK["content"]).removed == [["site line", "Support"]]
    with pytest.raises(BadBody):
        text_of(content='<p>Support</p><img src="https://storage.ko-fi.com/cdn/kofi5.png">')


def test_the_translators_note_stands_below_the_chapter():
    assert text_of(translatorNote="A bell is a clock here.\nMore soon.").blocks[-2:] == [
        ["p", "note", "Translator's note: A bell is a clock here.", []], ["p", "note", "More soon.", []]]


def found(query, change=None):
    """(titles, how many requests) of a search over the fixture's catalogue."""
    asked = []

    def reply(url):
        asked.append(parse_qs(urlsplit(url).query).get("search"))
        listed = copy.deepcopy(fixture("catalogue"))
        listed.update(change or {})
        if asked[-1]:
            listed["items"] = [n for n in listed["items"] if n["id"] == 905] if asked[-1] == ["Invented Author"] else []
        return Answer(listed)
    return [h.title for h in StarlitTales().search(query, NovelSiteContract.net(None, reply))], asked


@pytest.mark.parametrize("query", ["the lamplighter's cat", "The Lamplighter’s Cat", "THE LAMPLIGHTERS CAT"])
def test_either_apostrophe_finds_a_title_with_one_request(query):
    titles, asked = found(query)
    assert titles[0] == "The Lamplighter’s Cat" and len(titles) == 3 and asked == [None]


def test_words_in_any_order_and_without_accents():
    assert found("bees fiance")[0] == found("my fiancé keeps")[0] == ["My Fiancé Keeps Bees"]


def test_a_word_inside_another_is_no_match_here():
    assert found("light") == ([], [None, ["light"]])  # the Lamplighter's


def test_an_author_is_asked_for_at_the_site():
    assert found("Invented Author") == (["My Fiancé Keeps Bees"], [None, ["Invented Author"]])


def test_a_novel_that_is_all_locked_is_no_hit():
    assert found("is not open")[0] == []


def test_a_catalogue_cut_short_is_no_answer():
    with pytest.raises(SourceError, match="only a part"):
        found("bees", {"hasNext": True})
