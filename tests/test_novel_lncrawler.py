"""novels/sources/lncrawler.py held to the contract of every novel source, once for each of its
two kinds of series, and what is its own. tests/fixtures/novels/lncrawler/ has answers of the
API of 2026-12-19: keys, shapes, markup, marks and file names are the site's, the novel and
all its words are invented. `Monster` answers from them as the site was seen to.
"""
from __future__ import annotations

import copy
import io
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from novels import clean
from novels import text as T
from novels.sources import LIGHT, UNKNOWN, BadBody, Gone, Net, SourceError, best_edition
from novels.sources import lncrawler as L
from novels.sources.lncrawler import LnCrawler
from tests.novel_site_contract import Answer, NovelSiteContract

FIXTURES = Path(__file__).parent / "fixtures" / "novels" / "lncrawler"
SITE = "https://lncrawler.monster/novels/lamp-and-fox"
ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
HOUSE, MIRRORS = f"{SITE}/lncrawler#novel={ID}", f"{SITE}#mirrors={ID}"
PICTURES = "https://api.lncrawler.monster/lightnovels/lamp%20and%20fox/LNCrawler/images"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


def body_of(*lines):
    return "".join(f"<p>{x}</p>" for x in lines)


LONG = body_of(*["The lamp on the stairs burned low while snow fell over the quiet harbor."] * 20)


class Monster:
    """The site. A case changes `novel`, `lists` or `texts` before it is asked."""

    def __init__(self):
        self.novel, self.asked, self.per_page, self.down = fixture("novel"), [], 500, {}
        self.about = {"lncrawler": fixture("source_house")}
        self.lists = {"lncrawler": fixture("chapters_house"), "novelphoenix-com": fixture("chapters_mirror")}
        kept = [fixture(f"chapter_{n}") for n in ("joined_files", "inline_styles", "credits", "wiki")]
        self.texts = {("lncrawler" if d["id"] < 100000 else "novelphoenix-com", d["chapter_id"]): d for d in kept}

    def source(self, slug):
        return next(s for s in self.novel["sources"] if s["source_slug"] == slug)

    def add(self, source, row, **changed):
        listed = self.lists[source]
        n = len(listed["chapters"]) + 1
        listed["chapters"].append({**listed["chapters"][-1], "id": listed["chapters"][-1]["id"] + 1, "chapter_id": n, "has_content": True, **row})
        listed["count"] = n
        self.source(source).update(chapters_count=n, available_chapters_count=sum(r["has_content"] for r in listed["chapters"]))

    def body(self, source, place, body):
        self.texts[source, place] = {**self.text(source, place), "body": body}

    def text(self, source, place):
        row = next((r for r in self.lists.get(source, {}).get("chapters", []) if r["chapter_id"] == place), {"id": 5, "title": f"Chapter {place}"})
        if row["title"] == "Cover":
            return {**fixture("chapter_cover"), "id": row["id"], "chapter_id": place}
        return self.texts.get((source, place)) or {**fixture("chapter_credits"), "id": row["id"], "chapter_id": place, "title": row["title"],
                                                   "body": f"<h1>{row['title']}</h1>" * (source != "lncrawler") + LONG}

    def __call__(self, url):
        self.asked.append(url)
        u = urlsplit(url)
        if u.path.startswith("/lightnovels/"):
            buf = io.BytesIO()
            Image.new("RGB", (60, 90), "teal").save(buf, "JPEG")
            return Answer(buf.getvalue(), kind="image/jpeg")
        assert u.hostname == "api.lncrawler.monster" and u.path.endswith("/")
        errors, parts, query = fixture("errors"), u.path.strip("/").split("/")[1:], parse_qs(u.query)
        if self.down.pop(u.path, 0):
            return Answer("busy", 503)
        if parts[0] == "search":
            assert query["languages"] == ["en"]
            return Answer(fixture("search" if query["query"] == ["lamp and fox"] else "search_nothing"))
        if parts[0] not in ("lamp-and-fox", "old-lamp"):  # an old slug answers too
            return Answer(errors["novel"], 404)
        if len(parts) == 1:
            return Answer(self.novel)
        source = parts[1]
        if source not in [s["source_slug"] for s in self.novel["sources"]]:
            return Answer(errors["source"], 404)
        if len(parts) == 2:
            return Answer(self.about.get(source) or {**fixture("source_mirror"), "source_slug": source})
        if parts[2] == "chapters":
            d = copy.deepcopy(self.lists.get(source) or {**fixture("chapters_mirror"), "source_slug": source})
            pages = max(1, -(-len(d["chapters"]) // self.per_page))
            page = min(int(query["page"][0]), pages)  # past the end comes the last page again
            d.update(total_pages=pages, current_page=page, chapters=d["chapters"][(page - 1) * self.per_page:page * self.per_page])
            return Answer(d)
        place = int(parts[3])
        if any(r["chapter_id"] == place and not r["has_content"] for r in self.lists.get(source, {}).get("chapters", [])):
            return Answer(errors["no_text"], 404)
        found = self.text(source, place)
        return found if isinstance(found, Answer) else Answer(found)


class _Both(NovelSiteContract):
    site = "lncrawler"
    foreign = ("https://lncrawler.monster/", "https://lncrawler.monster/novels", "https://lncrawler.monster/novels/search?query=x",
               "https://lncrawler.monster/audiobooks/lamp-and-fox", "https://lncrawler.monster/novels/no-such-novel")
    query = "lamp and fox"
    # The house copy's rows are no volumes, and a source that is left out says nothing of the others.
    hits = (("Lamp and Fox", None, False), ("Lamp And Fox Girl", 88, False), ("Fox Lamp", None, False), ("Lamp Of Foxes", 500, True))

    def reply(self, url):
        monster = Monster()
        if self.grown:
            self.more(monster)
        return monster(url)


class TestHouseCopy(_Both):
    links = {f"{SITE}/lncrawler": f"{ID}-house", SITE: f"{ID}-house", f"{SITE}/": f"{ID}-house", HOUSE: f"{ID}-house",
             f"{SITE}/lncrawler/chapter/7": f"{ID}-house", "https://www.lncrawler.monster/novels/old-lamp/lncrawler/gallery": f"{ID}-house"}
    labels = ("Fanbook 1", "Volume 1", "Volume 2: Cold Harbor")
    texts = {"v1": ("Prologue", "Nobody answered them.", 47), "v2": ("Chapter One", "The lamp on the stairs burned low while snow fell over the quiet harbor.", 282)}
    failures = {"v9": Gone}
    added = "Volume 3"

    def is_text(self, url):
        return url.endswith(("/chapter/2/", "/chapter/7/", "/chapter/11/", "/chapter/15/"))  # one row of each volume

    def more(self, monster):
        for title in ("Cover", "Chapter One"):
            monster.add("lncrawler", {"title": title, "url": "local://Lamp and Fox - Volume 03 [Yen Press][Kobo].epub/Text/x.xhtml", "volume": 4,
                                      "volume_title": "Lamp and Fox, Vol. 3"})


class TestMirrors(_Both):
    unlike = True  # it finds the house copy
    links = {f"{SITE}/novelphoenix-com": ID, MIRRORS: ID, f"{SITE}/novelphoenix-com/chapter/4": ID, f"{SITE}/novelfull-com/chapterlist": ID,
             f"{SITE}/lnori-com": ID}
    labels = tuple(f"Chapter {i} - {w}" for i, w in enumerate("Wick Oil Soot Glass Stairs Door Snow Tracks Den Teeth Ash Embers".split(), 1) if i != 10)
    texts = {"3855001": ("Chapter 1: Wick", "Please report us if you find any errors so we can fix it asap!", 298),
             "3855002": ("Part 1.", "[1] A jar cost a week of wages.", 19)}
    failures = {"90007": Gone}
    added = "Chapter 13 - Dawn"

    def is_text(self, url):
        return "/chapter/" in url

    def more(self, monster):
        monster.add("novelphoenix-com", {"title": "13 Chapter 13 - Dawn 1 hour ago", "url": "https://novelphoenix.com/lamp-and-fox/chapter-13"})

    def test_a_download_and_an_update(self, monkeypatch, tmp_path, capsys):
        # The texts that are read before a mirror is offered have their own tests below.
        monkeypatch.setattr(LnCrawler, "_sound", lambda self, slug, source, net: {})
        super().test_a_download_and_an_update(monkeypatch, tmp_path, capsys)


# -- helpers ------------------------------------------------------------------------------------

@pytest.fixture
def monster():
    return Monster()


def read(monster, url, src=None):
    """(source, series, rows of the best edition, net)."""
    def request(link, headers=None):
        assert headers == {"Accept": "application/json"}, "or the site answers with a web page"
        r = monster(link)
        if r.status_code >= 500:
            r.raise_for_status()
        return r
    src, net = src or LnCrawler(), Net(request)
    s = src.series(url, net)
    src.vet(s, None, net)
    return src, s, src.units(s, best_edition(s.editions).id, net), net


def lines(page):
    return [b[2] for b in page.blocks if b[0] != "img"]


# -- links and facts ----------------------------------------------------------------------------

def test_the_two_series_lead_back_to_themselves_and_name_each_other(monster):
    _src, house, _rows, _net = read(monster, SITE)
    _src, mirrors, _rows, _net = read(monster, f"{SITE}/novelfull-com")
    assert (house.url, house.form, mirrors.url, mirrors.form) == (HOUSE, LIGHT, MIRRORS, UNKNOWN)
    assert any(MIRRORS in r for r in house.remarks) and any(HOUSE in r for r in mirrors.remarks)


def test_a_novel_without_a_house_copy_gives_its_mirrors(monster):
    monster.novel["sources"] = [s for s in monster.novel["sources"] if s["source_slug"] != "lncrawler"]
    assert read(monster, SITE)[1].id == ID
    with pytest.raises(Gone, match="no volumes of its own"):
        read(monster, f"{SITE}/lncrawler")


def test_a_slug_that_went_to_another_novel_is_noticed(monster):
    monster.novel["id"] = ID[:-1] + "0"
    for url in (HOUSE, MIRRORS):
        with pytest.raises(Gone, match="another novel"):
            read(monster, url)


def test_a_novel_that_was_taken_down_is_refused(monster):
    monster.novel["is_dmca"] = True
    with pytest.raises(SourceError, match="taken this novel down"):
        read(monster, SITE)


def test_details(monster):
    house, mirrors = read(monster, SITE)[1], read(monster, MIRRORS)[1]
    assert (house.title, house.authors, house.description, house.status) == ("Lamp and Fox", ["Mika Ober", "Tarn Vale"], "", None)
    assert (mirrors.title, mirrors.authors, mirrors.status) == ("Lamp and Fox", ["Tarn Vale"], "Completed")
    assert mirrors.description == "A lamp burns in an empty house.\n\nA fox knows why." and mirrors.cover.endswith("/novelfull.com/cover.jpg")


@pytest.mark.parametrize("title,want", [
    ("Log of Foxes,lightnovel", "Log of Foxes"), ("Foxes!!, (novel)", "Foxes!!"), ("Den!lightnovel", "Den!"), ("Foxes (Light Novel) 1", "Foxes"),
    ("Den of Foxes, (light novel) (Den of Foxes (Light Novel))", "Den of Foxes"), ("The Novel Fox", "The Novel Fox"), ("Lightnovel", "Lightnovel")])
def test_house_titles(title, want):
    assert L._house_title(title) == want


# -- the list -----------------------------------------------------------------------------------

def test_a_list_of_several_pages_is_read_to_its_end_and_no_further(monster):
    monster.per_page = 5
    assert len(read(monster, SITE)[2]) == 3
    assert [parse_qs(urlsplit(u).query)["page"][0] for u in monster.asked if "/chapters/" in u] == ["1", "2", "3"]


@pytest.mark.parametrize("change", [{"count": 14}, {"chapters": []}, {"current_page": 2}, {"source_slug": "lnori-com"}, {"total_pages": None}, {"chapters": None}])
def test_a_list_that_is_not_whole_is_refused(monster, change):
    def reply(url):
        r = monster(url)
        return Answer({**r.json(), **change}) if "/chapters/" in url else r
    with pytest.raises(SourceError):
        LnCrawler().series(SITE, NovelSiteContract.net(None, reply))


def test_a_page_that_repeats_the_one_before_is_no_whole_list(monster):
    monster.lists["lncrawler"]["chapters"][1] = monster.lists["lncrawler"]["chapters"][0]
    with pytest.raises(SourceError, match="13 of 13|of 13 chapters"):
        read(monster, SITE)


def rows_of(*files):
    """House rows, one for each (file, title of the volume[, number of rows])."""
    return [{"id": f"{n}-{i}", "chapter_id": i, "title": f"Chapter {i}", "url": f"local://{f[0]}.epub/Text/{i}.xhtml", "volume": n, "volume_title": f[1],
             "has_content": True} for n, f in enumerate(files, 1) for i in range(1, (f[2:] or (1,))[0] + 1)]


def named(*files):
    volumes, twice, _holes = L._volumes(rows_of(*files))
    return [(v.sid, v.label) for v in volumes], twice


def test_a_volume_has_the_number_of_its_file_and_never_the_running_one():
    got = named(("Fox - Fanbook 01 [A][Kobo]", "Fox: Fanbook 1"), ("Fox - Volume 01 [A][Kobo]", "Fox: Part 1 Hill Volume 1"),
                ("Fox - Volume 02 [A][Kobo]", "Fox: Part 2 River Volume 1"), ("Fox - Volume 02.5 [A][Kobo]", "Fox, Vol. 2.5: Snow"),
                ("Fox - Volume 10 - Ring II [A][Kobo]", "The Silver Den"))
    assert got == ([("fanbook-v1", "Fanbook 1"), ("v1", "Volume 1"), ("v2", "Volume 2: Part 2 Volume 1"), ("v2.5", "Volume 2.5: Snow"),
                    ("v10", "Volume 10: The Silver Den")], [])


def test_a_volume_that_is_there_twice_is_taken_once_the_longer_one():
    files = ("Fox - Volume 01 [A][Kobo]", "Fox: Volume 1", 2), ("Fox - Volume 01 [A][Premium]", "Fox: Volume 1", 3), ("Fox - Volume 02 [A][Kobo]", "Fox: Volume 2")
    assert named(*files) == ([("v1", "Volume 1"), ("v2", "Volume 2")], ["Volume 1"])
    assert [len(v.rows) for v in L._volumes(rows_of(*files))[0]] == [3, 1]


def test_two_books_of_one_number_are_two_and_a_book_without_a_number_is_one():
    assert named(("Fox - Volume 01 - Hill [A]", "Fox 1"), ("Fox - Volume 01 - River [A]", "Fox 1"))[0] == [("v1", "Volume 1"), ("v1-river", "Volume 1 - River")]
    assert named(("The Fox XV - Complete [A][Kobo]", "The Fox"))[0] == [("the-fox-xv-complete", "The Fox")]
    with pytest.raises(SourceError, match="does not know"):
        L._volumes([{"id": 1, "chapter_id": 1, "title": "x", "url": "https://example.com/1", "has_content": True}])


def test_the_volumes_parts_are_counted_without_the_books_furniture(monster):
    src, s, rows, _net = read(monster, SITE)
    assert src.facts(s, "") == {"parts": {"fanbook-v1": 2, "v1": 3, "v2": 2}}
    assert [r["volume"] for r in rows] == ["Fanbook 1", "Volume 1", "Volume 2"]
    assert "Parts of its volumes that have no text on this site, left out: 1." in s.remarks


@pytest.mark.parametrize("title,out", [
    ("Yen Newsletter", True), ("YEN NEWSLETTER", True), ("Newsletter", True), ("Title Page", True), ("Table of Contents", True), ("Table of Contents Page", True),
    ("Navigation", True), ("ePub NAV", True), ("Cover", False), ("Insert", False), ("Color Illustrations", False), ("World Map", False), ("The Navigation of Foxes", False)])
def test_what_of_the_book_is_left_out(title, out):
    assert bool(L._FURNITURE.fullmatch(title)) is out


# -- the mirrors ----------------------------------------------------------------------------------

def test_which_mirrors_are_offered_and_why_the_others_are_not(monster):
    _src, s, _rows, _net = read(monster, MIRRORS)
    assert [(e.id, e.name, e.count, e.ai, e.first, e.last) for e in s.editions] == [
        ("novelphoenix-com", "novelphoenix.com", 11, False, "Chapter 1 - Wick", "Chapter 12 - Embers"),
        ("novelfull-com", "novelfull.com", 10, False, "Chapter 1", "Chapter 10 - Teeth"),
        ("sonicmtlcom", "sonicmtl.com", 10, True, "Chapter 1", "Chapter 10"), ("bednovel-com", "bednovel.com", 9, False, "Chapter 1", "Chapter 9")]
    told = " ".join(s.remarks)
    assert "lnori.com (this app reads" in told and "lightnovel.to (the site does not want" in told and "allnovel.org (only the 4 largest" in told
    assert "novelphoenix.com: listed chapters that have no text on this site, left out: 1." in told and "czbooks" not in told
    tried = [u.split("lamp-and-fox/")[1] for u in monster.asked if "/chapter/" in u]
    assert len(tried) == 8 and tried[:2] == ["novelphoenix-com/chapter/1/", "novelphoenix-com/chapter/8/"]


@pytest.mark.parametrize("place,answer,offered", [
    (1, None, False), (8, None, False), (8, body_of("The fox slept.", "Then it"), False),        # nothing; a preview
    (1, body_of("For my sister."), True), (8, '<p><img src="images/a.jpg"></p>', True)])          # a dedication; a page of pictures
def test_a_mirror_is_read_before_it_is_offered(monster, place, answer, offered):
    monster.body("novelphoenix-com", place, answer)
    s = read(monster, MIRRORS)[1]
    assert ("novelphoenix-com" in [e.id for e in s.editions]) is offered
    assert any("novelphoenix.com (its texts are empty or only a preview)" in r for r in s.remarks) is not offered


def test_the_longest_list_is_counted_when_it_is_much_longer(monster):
    """It can have every chapter twice, and a download would take it for its length."""
    assert [e.distinct for e in read(monster, MIRRORS)[1].editions] == [None] * 4, "the lists are nearly equal"
    for n in range(1, 9):
        monster.add("novelphoenix-com", {"title": f"Chapter {n}"})
    monster.asked.clear()
    _src, s, rows, _net = read(monster, MIRRORS)
    assert [(e.id, e.count, e.distinct) for e in s.editions[:2]] == [("novelphoenix-com", 19, 11), ("novelfull-com", 10, None)]
    assert len(rows) == 19 and sum("/chapters/" in u for u in monster.asked) == 1, "and its list is not asked for twice"


def test_a_longest_list_that_cannot_be_read_stays(monster):
    for n in range(1, 9):
        monster.add("novelphoenix-com", {"title": f"Chapter {n}"})
    monster.lists["novelphoenix-com"]["count"] = 3
    with pytest.raises(SourceError, match="returned 20 of 3 chapters"):
        read(monster, MIRRORS)


def test_a_hole_where_a_mirror_is_tried_says_nothing_but_two_do(monster):
    rows = monster.lists["novelphoenix-com"]["chapters"]
    rows[7]["has_content"] = False
    assert read(monster, MIRRORS)[1].editions[0].id == "novelphoenix-com"
    rows[0]["has_content"] = False
    assert "novelphoenix-com" not in [e.id for e in read(monster, MIRRORS)[1].editions]


def test_a_site_that_is_down_while_mirrors_are_tried_does_not_take_one_away(monster):
    monster.down["/novels/lamp-and-fox/novelphoenix-com/chapter/8/"] = 1
    with pytest.raises(SourceError):
        read(monster, MIRRORS)


def test_the_second_place_that_is_tried_stays_while_chapters_are_added(monster):
    def place(n):
        monster.asked.clear()
        monster.source("novelfull-com").update(chapters_count=n, available_chapters_count=n)
        LnCrawler()._sound("lamp-and-fox", monster.source("novelfull-com"), NovelSiteContract.net(None, monster))
        return int(monster.asked[-1].rstrip("/").rsplit("/", 1)[1])
    assert [place(n) for n in (1, 2, 3, 12, 1400, 1432, 2700)] == [1, 1, 2, 8, 1024, 1024, 1024]


def test_a_novel_with_nothing_to_offer_says_why(monster):
    monster.novel["sources"] = [monster.source("lnori-com")]
    with pytest.raises(SourceError, match=r"no English copy.*lnori.com \(this app reads the site itself\)"):
        read(monster, SITE)


@pytest.mark.parametrize("slug,out", [
    ("lnori-com", True), ("novelbuddy-me", True), ("novelarchive-cc", True), ("lightnovel-to", True), ("m-webnovel-com", True), ("www-webnovel-com", True),
    ("tapas-io", True), ("wwwmangareadorg", True), ("freewebnovel-com", False), ("lite-wuxiaworld-com", False), ("www-novelhall-com", False),
    ("wuxia-click", False), ("lightnovelstranslations-com", False), ("novelfire-net", False), ("www-royalroad-com", False)])
def test_sources_that_are_left_out(slug, out):
    assert bool(L._why_not(slug)) is out


def volume_rows(*numbers, url="https://example.org/fox/volume-{}/chapter-{}"):
    return [{"id": n, "url": url.format(v, n), "title": f"Ch {n}"} for n, v in enumerate(numbers, 1)]


def test_a_list_with_its_volumes_backwards_is_turned_around():
    def order(*numbers, **kw):
        return [r["id"] for r in L._in_order(volume_rows(*numbers, **kw))]
    assert order(3, 3, 2, 2, 1) == [5, 3, 4, 1, 2]
    assert order(1, 1, 2, 3, 1, 2) == [1, 2, 3, 4, 5, 6], "a second arc"
    assert order(3, 2, 1, url="https://example.org/fox/{}/{}") == [1, 2, 3], "nothing names a volume"
    assert [L._label(r) for r in volume_rows(8, 8)] == ["Vol 8 Ch 1", "Vol 8 Ch 2"]


def test_a_backward_mirror_does_not_name_its_ends_wrongly(monster):
    monster.source("novelphoenix-com")["latest_available_chapter"]["url"] = "https://example.org/fox/volume-1/chapter-9"
    monster.texts["novelphoenix-com", 1]["url"] = "https://example.org/fox/volume-4/chapter-1"
    e = read(monster, MIRRORS)[1].editions[0]
    assert (e.first, e.last) == ("", "")


# -- texts ----------------------------------------------------------------------------------------

def text(monster, url, sid):
    src, s, rows, net = read(monster, url)
    return src.text(s, next(r for r in rows if r["sid"] == sid), net)


def test_a_volume_is_put_together_from_its_files(monster):
    page = text(monster, SITE, "v1")
    assert page.blocks == T.canon(page.blocks)
    assert [b[:3] for b in page.blocks] == [
        ["img", f"{PICTURES}/0f0e0d0c-1111-4222-8333-444455556666.jpg", ""], ["h", "", "Prologue"],
        ["img", f"{PICTURES}/0f0e0d0c-1111-4222-8333-444455556667.jpg", ""],  # its file was joined on: no scene break
        ["p", "", "Nobody had lit the lamp, and still it burned."], ["p", "", "The fox sat beside it."], ["p", "break", "* * *"],
        ["p", "", "By morning both of them were gone."], ["h", "", "Chapter 1: The Empty House"], ["p", "", "The door stood open when she came."],
        ["p", "", "Who is it? asked the stairs."], ["p", "", "2"], ["p", "", "Nobody answered them."]]
    assert page.blocks[3][3] == [[0, 45, "i"]] and page.blocks[9][3] == [[0, 10, "i"]] and page.blocks[10][3] == [[0, 1, "b"]]
    assert (page.parts, page.lacking, page.remarks) == (3, False, [])
    assert page.removed == [["title", "PROLOGUE"], ["title", "Chapter 1:\nThe Empty House"]]


def test_a_title_that_is_printed_in_pieces_stands_once(monster):
    monster.body("lncrawler", 7, "<h1>CHAPTER 1</h1><h2>THE EMPTY HOUSE</h2><p>The door stood open.</p>")
    page = text(monster, SITE, "v1")
    assert lines(page)[-2:] == ["Chapter 1: The Empty House", "The door stood open."]
    assert page.removed[1:] == [["title", "CHAPTER 1"], ["title", "THE EMPTY HOUSE"]]


def test_a_volume_that_lacks_a_part_is_asked_again_for_that_part_only(monster):
    monster.body("lncrawler", 7, None)
    src, s, rows, net = read(monster, SITE)
    monster.asked.clear()
    with pytest.raises(BadBody, match="1 of its 3 parts"):
        src.text(s, rows[1], net)
    page = src.text(s, rows[1], net)
    assert [u.rsplit("/", 2)[1] for u in monster.asked] == ["3", "6", "7", "7"]
    assert (page.parts, page.lacking) == (2, True) and "Chapter 1: The Empty House" in page.remarks[0]


def test_a_volume_that_lacks_most_of_it_is_no_volume(monster):
    monster.body("lncrawler", 6, None)
    monster.body("lncrawler", 7, None)
    src, s, rows, net = read(monster, SITE)
    for _again in range(3):
        with pytest.raises(BadBody, match="2 of its 3 parts"):
            src.text(s, rows[1], net)


def test_a_mirrors_text_loses_headings_credits_and_links_on_record(monster):
    page = text(monster, MIRRORS, "3855001")
    kept, removed, _flags = clean.clean(page.blocks, "Chapter 1 - Wick", rules=LnCrawler.rules)
    assert [b[2] for b in kept][0] == "Dark!" and len(kept) == 2
    assert page.removed == [["title", "1 Chapter 1 - Wick 4 years ago"], ["credits", "Translator: Lampworks Editor: Lampworks"]]
    assert [rule for rule, _t in removed] == ["title", "site line"]
    page = text(monster, MIRRORS, "3855002")
    assert page.blocks[-1][:3] == ["p", "footnote", "[1] A jar cost a week of wages."] and "Oil is dear in winter.[1]" in lines(page)
    assert [t for rule, t in page.removed if rule == "site line"] == ["Return to Main Page", "Back to Chapter 1", "Forward to Chapter 3"]
    assert not any("NewPP" in x for x in lines(page))


def test_a_story_about_an_editor_keeps_its_lines():
    said = [["p", "", x, []] for x in ("“Editor: that is my trade.”", "Translator: none. She had never needed one.", "Return to the main page of the book.")]
    assert L._untitled(list(said), "Chapter 1") == (said, [])


@pytest.mark.parametrize("change,message", [({"body": None}, "no text"), ({"body": " "}, "no text"), ({"body": "<div></div>"}, "empty page"), ({"id": 3855005}, "another chapter")])
def test_an_answer_that_is_no_chapter_is_refused(monster, change, message):
    monster.texts["novelphoenix-com", 4] = {**monster.text("novelphoenix-com", 4), **change}
    with pytest.raises(BadBody, match=message):
        text(monster, MIRRORS, "3855004")


def test_a_404_for_a_listed_row_does_not_say_that_the_chapter_is_gone(monster):
    monster.texts["novelphoenix-com", 4] = Answer(fixture("errors")["no_text"], 404)
    with pytest.raises(BadBody, match="at present"):
        text(monster, MIRRORS, "3855004")


def test_a_picture_without_an_address_is_told(monster):
    monster.body("novelphoenix-com", 4, '<p>A lamp.</p><p><img src="images/a.jpg"><img src="https://pics.example.com/b.jpg" alt="B"></p>')
    page = text(monster, MIRRORS, "3855004")
    assert [b[1:3] for b in page.blocks if b[0] == "img"] == [["https://pics.example.com/b.jpg", "B"]] and page.remarks == ["pictures of it that are not on this site: 1"]


# -- search ---------------------------------------------------------------------------------------

def test_a_hit_leads_to_what_it_describes():
    monster = Monster()
    found = LnCrawler().search("lamp and fox", NovelSiteContract.net(None, monster))
    assert len(monster.asked) == 1
    assert [(h.form, re.sub(r"[\w-]{36}$", "", h.url.split("/novels/")[1])) for h in found] == [
        (LIGHT, "lamp-and-fox/lncrawler#novel="), (UNKNOWN, "lamp-and-fox-girl-2#mirrors="), (UNKNOWN, "fox-lamp"), (UNKNOWN, "lamp-of-foxes#mirrors=")]
    assert found[0].url == HOUSE and found[0].authors == ["Tarn Vale", "Mika Ober"]
    with pytest.raises(SourceError, match="did not answer the search"):
        LnCrawler().search("x", NovelSiteContract.net(None, lambda url: Answer({"count": 3, "results": []})))


def test_a_saved_mirror_stays_untested_and_whatever_its_size(monster):
    net = NovelSiteContract.net(None, monster)
    src = LnCrawler()
    s = src.series(MIRRORS, net)
    assert not any("/chapter/" in u for u in monster.asked), "an update of a saved novel reads no samples"
    assert s.editions[-1].id == "allnovel-org"
    src.vet(s, "allnovel-org", net)
    assert len(s.editions) == 5 and s.editions[-1].id == "allnovel-org"
    assert not any("allnovel-org/chapter/" in u for u in monster.asked)
