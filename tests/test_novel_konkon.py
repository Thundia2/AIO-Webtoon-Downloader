"""novels/sources/konkon.py held to the contract of every novel source, and what is its
own. tests/fixtures/novels/konkon/ has the shapes of the API's answers of 2026-12-19, cut to
a few rows: fields, tags, styles and the lines of "\u30fc" are real; titles, names, ids and all
words are made up, and word_count is that of the filler.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from novels import clean
from novels.sources import WEB, BadBody, Gone, Locked, SourceError
from novels.sources import konkon
from novels.sources.konkon import Konkon
from tests.novel_site_contract import Answer, NovelSiteContract

FIXTURES = Path(__file__).parent / "fixtures" / "novels" / "konkon"
SLUG = "the-lamp-keeper-who-was-sent-away-comes-home"
TITLE = "The Lamp Keeper Who Was Sent Away Comes Home ~I'm Done With the Sea~"
RULE = "\u30fc" * 20


def answer(name):
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


CHAPTERS = {str(a["data"]["id"]): a for a in (answer(f.stem) for f in sorted(FIXTURES.glob("chapter_*.json")))}


def chapter(sid, content=None, locked=False):
    content = f"<p>The first line of {sid}.</p><p>{'word ' * 22}</p><p>The last line.</p>" if content is None else content
    return {"data": {"id": int(sid) if sid.isdigit() else sid, "is_locked": locked, "content": content, "novel": {"slug": SLUG}}}


class TestKonkon(NovelSiteContract):
    site = "konkon"
    links = {
        f"https://konkon.ink/read/{SLUG}": "4711", f"https://www.konkon.ink/read/{SLUG}/?x=1": "4711",
        "https://konkon.ink/read/chapter/901/chapter-1-the-lamp": "4711", "https://konkon.ink/read/chapter/882/": "4711"}
    foreign = ("https://konkon.ink/", "https://konkon.ink/search", "https://konkon.ink/shorts", "https://konkon.ink/player/3/a-lamp",
               "https://konkon.ink/u/uploader", "https://konkon.ink/terms", "https://konkon.ink/read", "https://konkon.ink/read/chapter",
               "https://konkon.ink/read/chapter/x1/y", "https://konkon.ink/read/chapter/999", "https://konkon.ink/read/no-such-novel",
               f"https://konkon.ink/read/{SLUG.upper()}", f"https://konkon.ink/read/{SLUG}/reviews")
    labels = ("Chapter 1 : The Lamp", "Chapter 2: The Grey Cat", "3", "Vol 6 Chapter 81", "Chapter 82 & 83", "Chapter 84", "Chapter 85")
    locked = ("Chapter 84", "Chapter 85")
    texts = {
        "901": ("Chapter 1: The Lamp", "Rain fell over quiet fields until the boat was ready, and the keeper went down to the harbour "
                "with nothing but a coat and the lamp.", 67),
        "902": ("The Grey Cat", "It was no answer.", 50),
        "903": ("Chapter 3 - The Boat", "T/N: In the original the boat has a name that rhymes with green, which nobody could save.", 41)}
    failures = {"882": Locked, "gone": Gone, "hollow": BadBody, "blank": BadBody, "odd": BadBody, "down": SourceError}
    query = "lamp"
    hits = ((TITLE, None, False), ("The Last Lamp", None, False), ("Lamplight and Other Misfortunes", None, False))
    added = "Chapter 4"

    def is_text(self, url):
        return "/public/chapters/" in url

    def reply(self, url):
        u = urlsplit(url)
        assert u.hostname == "api-k.konkon.ink", "nothing else is ever asked"
        if u.path.startswith("/api/media/k/"):
            buf = io.BytesIO()
            Image.new("RGB", (60, 90), "teal").save(buf, "WEBP")
            return Answer(buf.getvalue(), kind="image/webp")
        kind, *name = u.path.removeprefix("/api/public/").split("/")
        if kind == "novels" and not name:
            return Answer(answer("novels"))
        if kind == "novels":
            q = parse_qs(u.query)
            assert q["per_page"] == ["500"]
            if name != [SLUG]:
                return Answer(answer("error_404_novel"), 404)
            novel = answer(f"novel_page_{q['page'][0]}")
            if self.grown:  # at the end of the FIRST volume, on the second page
                novel["data"]["chapters_pagination"]["total"] += 1
                if q["page"] == ["2"]:
                    first = novel["data"]["volumes"][0]["chapters"]
                    first.append({**first[0], "id": 904, "title": self.added, "word_count": 30})
            return Answer(novel)
        assert kind == "chapters"
        sid = name[0]
        return {"gone": Answer(answer("error_404_chapter"), 404), "999": Answer(answer("error_404_chapter"), 404),
                "hollow": Answer(chapter(sid, "")), "blank": Answer(chapter(sid, "<p>&nbsp;</p><p><br></p>")),
                "odd": Answer({"data": None}), "down": Answer("busy", 503)}.get(sid) or Answer(CHAPTERS.get(sid) or chapter(sid))

    def test_details(self):
        s = self.read()[1]
        assert (s.title, s.form, s.authors, s.url) == (TITLE, WEB, ["\u71c8\u53f0 \u5b88"], f"https://konkon.ink/read/{SLUG}")
        assert s.description == "Filler synopsis, first paragraph.\n\nSecond & last."
        assert s.tags == ["Romance", "Lighthouse", "Rated 18"]
        assert s.cover == ("https://api-k.konkon.ink/api/media/k/bm92ZWxzLzAwMDAwMDAwLTExMTEtMjIyMi0zMzMzLTQ0NDQ0NDQ0NDQ0NC9jb3Zlci53ZWJw")

    def test_a_volume_goes_on_with_the_next_page(self):
        assert [r["sid"] for r in self.read()[3]] == ["901", "902", "903", "880", "881", "882", "883"]

    def changed(self, change):
        """The net with `change` made to every page of the list."""
        def reply(url):
            r = self.reply(url)
            if f"/novels/{SLUG}" not in url:
                return r
            data = r.json()
            change(data["data"])
            return Answer(data)
        return self.net(reply)

    def series(self, change):
        return Konkon().series(f"https://konkon.ink/read/{SLUG}", self.changed(change))

    @pytest.mark.parametrize("change", [
        lambda d: d["volumes"][1]["chapters"].pop(), lambda d: d["chapters_pagination"].update(last_page=1),
        lambda d: d["volumes"][0]["chapters"][0].update(id=901), lambda d: d["volumes"].clear(),
        lambda d: d.pop("volumes"), lambda d: d.pop("chapters_pagination"), lambda d: d["volumes"][0]["chapters"][0].pop("is_locked")])
    def test_a_list_that_is_not_whole_is_refused(self, change):
        with pytest.raises(SourceError):
            self.series(change)

    @pytest.mark.parametrize("said,when,want", [
        ("completed", "2099-02-05T19:00:00.000000Z", "Completed"), ("hiatus", "2099-02-05T19:00:00.000000Z", "Hiatus"),
        ("completed", "2020-02-05T19:00:00.000000Z", "Completed"), ("completed", None, "Completed"),
        ("hiatus", None, "Hiatus"), ("ongoing", None, "Ongoing")])
    def test_the_status_is_the_sites_also_while_locks_have_a_date(self, said, when, want):
        def change(d):
            d["novel_status"] = said
            for v in d["volumes"]:
                for c in v["chapters"]:
                    # an open chapter keeps the date it had; it counts for nothing
                    c["scheduled_for"] = when if c["is_locked"] else "2099-01-01T00:00:00.000000Z"
        assert self.series(change).status == want

    def test_a_novel_without_chapters_has_no_edition(self):
        def change(d):
            d["volumes"], d["chapters_pagination"] = [], {"last_page": 1, "total": 0}
            d.update(featured_image_key=None, author_name=None, description="<p></p>")
        s = self.series(change)
        assert (s.editions, s.cover, s.authors, s.description) == ([], None, [], "")

    def test_requests(self):
        asked = []

        def reply(url):
            asked.append(url.split("/public")[1].split("?")[0])
            return self.reply(url)
        net = self.net(reply)
        Konkon().search(self.query, net)
        assert asked == ["/novels"]
        asked.clear()
        for link in self.foreign[:9]:
            with pytest.raises(SourceError, match="not a link to a novel"):
                Konkon().series(link, net)
        assert not asked
        s = Konkon().series("https://konkon.ink/read/chapter/882/chapter-84", net)
        Konkon().units(s, "", net)
        assert asked == ["/chapters/882", f"/novels/{SLUG}", f"/novels/{SLUG}"]


def page(content, words=None):
    series = type("S", (), {"extra": {"words": {"7": words}}})
    return Konkon().text(series, {"sid": "7"}, NovelSiteContract.net(None, lambda url: Answer(chapter("7", content))))


def lines(p):
    return [(b[1], b[2]) for b in p.blocks]


def test_a_line_of_long_vowel_marks_is_a_break_inside_and_layout_at_the_edges():
    p = page("".join(f"<p>{x}</p>" for x in ("Chapter 7: A", RULE, "B", RULE, "C\u30fc", "\u30fc", "D", RULE)), 12)
    assert lines(p) == [("", "Chapter 7: A"), ("", "B"), ("break", RULE), ("", "C\u30fc"), ("", "\u30fc"), ("", "D")]
    assert p.removed == [["site line", RULE]] * 2 and p.received == 10
    p = page("".join(f"<p>{x}</p>" for x in (RULE, "A", "B", RULE, "T/N: It rhymes.")))
    assert lines(p) == [("", "A"), ("", "B"), ("break", RULE), ("", "T/N: It rhymes.")]
    assert page(f"<p>{RULE}</p>").blocks == []  # novels/run.py _whole refuses it


def test_styles_are_italics_and_bold_and_h0_is_a_heading():
    blocks = Konkon().text(type("S", (), {"extra": {"words": {}}}), {"sid": "902"},
                           NovelSiteContract.net(None, lambda url: Answer(CHAPTERS["902"]))).blocks
    assert blocks[0][0] == "h" and blocks[2][3] == [[11, 14, "i"], [29, 32, "b"]]
    assert page('<p><span style="font-weight: 400;">plain</span> <span style="font-style: italic; font-weight: bold;">both</span></p>'
                ).blocks[0][3] == [[6, 10, "b"], [6, 10, "i"]]


def test_only_the_chapter_is_the_text():
    p = page(CHAPTERS["903"]["data"]["content"])
    kept, removed, flags = clean.clean(p.blocks, "3", rules=Konkon.rules)
    assert kept == p.blocks and not removed and not flags, "the heading has the chapter's only name, a note stays"
    assert ["img", "https://api-k.konkon.ink/api/media/k/ZWRpdG9yLWltYWdlcy94LnBuZw", "", ""] in kept


@pytest.mark.parametrize("query,want", [
    ("a cook who thinks he's a baker", ["A Cook Who Thinks He\u2019s a Baker"]), ("COOK hes baker (Web Novel)", ["A Cook Who Thinks He\u2019s a Baker"]),
    ("\u30d1\u30f3\u5c4b\u3067\u306f\u306a\u3044", ["A Cook Who Thinks He\u2019s a Baker"]), ("\u71c8\u53f0", [TITLE]), ("the last lamp", ["The Last Lamp"]),
    ("writer", ["Lamplight and Other Misfortunes", "A Cook Who Thinks He\u2019s a Baker"]), ("null", []), ("", [])])
def test_what_the_search_finds(query, want):
    found = Konkon().search(query, NovelSiteContract.net(None, lambda url: Answer(answer("novels"))))
    assert [h.title for h in found] == want
    for h in found:
        assert h.form == WEB and h.alt_titles == (["\u30d1\u30f3\u5c4b\u3067\u306f\u306a\u3044\u6599\u7406\u4eba"] if "Cook" in h.title else [])
        assert h.status == ("Completed" if h.title == TITLE else "Hiatus" if "Last" in h.title else "Ongoing")


@pytest.mark.parametrize("body", [{"data": []}, {"data": {"a": 1}}, {"data": [{"title": "No slug"}]}, {"results": []}])
def test_a_changed_catalogue_is_no_empty_result(body):
    with pytest.raises(SourceError):
        Konkon().search("lamp", NovelSiteContract.net(None, lambda url: Answer(body)))


@pytest.mark.parametrize("title,want", [
    ("Chapter 001_ The Cat: Part 1", "Chapter 001: The Cat: Part 1"), ("12.5_ Rain", "12.5: Rain"),
    ("Chapter 3 - a_ b", "Chapter 3 - a_ b"), ("The_Cat", "The_Cat"), ("Chapter 4_5", "Chapter 4_5")])
def test_a_names_colon_that_a_file_could_not_have(title, want):
    assert konkon._label(title) == want


def test_the_next_opening_is_told(monkeypatch):
    def row(when, locked=True):
        return {"is_locked": locked, "scheduled_for": when}
    monkeypatch.setattr(konkon.time, "gmtime", lambda: (2027, 2, 1, 0, 0, 0, 0, 0, 0))
    dates = [row("2027-03-05T19:00:00.000000Z"), row("2027-02-05T19:00:00.000000Z"), row("2027-01-05T19:00:00.000000Z"), row(None), row("2027-02-02T19:00:00.000000Z", False)]
    assert konkon._day(konkon._opening(dates)) == "5 February 2027" and konkon._opening(dates[2:]) == ""
