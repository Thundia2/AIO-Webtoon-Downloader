"""novels/sources/inkserial.py held to the contract of every novel source, and what is its
own. tests/fixtures/novels/inkserial/ has the site's pages of 2026-12 (novel and chapter: of the 28th) cut to what is
read and what stands beside it. One row or card in them is the pattern for all ({number},
{title} ...); all novels, names and words are made up.
"""
from __future__ import annotations

import io
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from novels import clean
from novels import text as T
from novels.sources import WEB, BadBody, Gone, Locked, SourceError
from novels.sources.inkserial import Inkserial, _is_english
from tests.novel_site_contract import Answer, NovelSiteContract

PAGES = {f.stem: f.read_text("utf-8") for f in (Path(__file__).parent / "fixtures" / "novels" / "inkserial").glob("*.html")}
SLUG = "shuba-900001"
LINK = f"https://inkserial.live/novels/{SLUG}/"
HOLE = 13
TITLES = {0: "Before the Kettle", **{n: f"Chapter {n}" for n in range(1, 25)}, 2: "Steam &amp; Smoke", 13: "The Late One"}
TEXTS = {
    1: "\n<p>Đọc tại sangtacviet.tk</p>\n<p>The kettle sang.</p>\n<p>He poured <em>one</em> cup.</p>\n"
       "<p>To see the ununderlined version of the novel, please download</p>\n",
    2: "<p>\"Who else?\"He asked the kettle.<br>It said nothing.<br/>So he asked again.</p>\n<p>===========</p>\n<p>PS: See you tomorrow.</p>",
    3: "<p>The story went on.</p>\n<p>He slept.(To be continued. If you like this work, you are welcome to cast monthly tickets; "
       "your support is my greatest motivation.)</p>"}


def fill(name, **values):
    page = PAGES[name]
    for key, value in values.items():
        page = page.replace("{%s}" % key, str(value))
    assert not re.search(r"\{\w+\}", page), name
    return page


def repeated(name, pattern, items, **values):
    """The page with its one <pattern> written once for each of `items`."""
    page = PAGES[name]
    one = re.search(pattern, page, re.S)[0]
    many = "\n".join(re.sub(r"\{(\w+)\}", lambda m: str(item.get(m[1], m[0])), one) for item in items)
    PAGES["_"] = page.replace(one, many)
    return fill("_", **values)


def chapters(url, numbers, said=None, size=10):
    """A page of the list. One past the end is the last one again, as on the site."""
    pages = max(1, -(-len(numbers) // size))
    page = min(int(parse_qs(urlsplit(url).query)["page"][0]), pages)
    rows = [{"number": n, "title": TITLES.get(n, f"Chapter {n}")} for n in numbers[(page - 1) * size:page * size]]
    return Answer(repeated("chapters", r'<li data-chapter-number=.*?</li>', rows, said=len(numbers) if said is None else said, page=page, pages=pages))


def chapter(n, text=None, **more):
    text = text or TEXTS.get(n) or f"<p>The first line of {n}.</p>\n<p>The last line of {n}.</p>\n"
    return Answer(fill("chapter", number=n, text=text, words=more.get("words") or len(re.sub("<[^>]+>", " ", text).split())))


def cards(found, page=1, pages=1):
    return Answer(repeated("search", r'<article class="work-card">.*?</article>', [
        {"slug": s, "title": t, "count": c} for s, t, c in found], page=page, pages=pages))


def test_english_is_told_from_chinese_in_latin_letters():
    def said(line, times):
        return _is_english([["p", "", line, []]] * times)
    assert said("He looked at the kettle and shut the door.", 20) and not said("Cha Ren Kan Zhe Hu, He Shang Le Men.", 20)
    assert said("Ding! Ding! Ding!", 10), "a short one proves nothing"


class TestInkserial(NovelSiteContract):
    site = "inkserial"
    links = {f"{LINK}chapter/5/": SLUG, LINK: SLUG, f"https://www.inkserial.live/novels/{SLUG}": SLUG, f"{LINK}chapters/?order=oldest&page=2": SLUG,
             f"{LINK}chapter/?number=4": SLUG}
    foreign = ("https://inkserial.live/", "https://inkserial.live/novels/", "https://inkserial.live/novels/?q=tea", "https://inkserial.live/genre/action/",
               "https://inkserial.live/novels/SHUBA-900001/", f"{LINK}chapter/5/audio/", "https://inkserial.live/about/")
    # Chapter 13 is not there yet.
    labels = ("Chapter 0: Before the Kettle", "Chapter 1", "Chapter 2: Steam & Smoke", *(f"Chapter {n}" for n in range(3, 25) if n != HOLE))
    texts = {"1": ("Đọc tại sangtacviet.tk", "To see the ununderlined version of the novel, please download", 20),
             "2": ("\"Who else?\"He asked the kettle.\nIt said nothing.\nSo he asked again.", "PS: See you tomorrow.", 17),
             "4": ("The first line of 4.", "The last line of 4.", 10)}
    failures = {"13": Gone, "901": BadBody, "902": BadBody, "903": BadBody, "905": BadBody, "904": SourceError}
    query = "tea"
    hits = (("The Tea Seller Ascends", 24, True), ("Tea & Swords", 1484, True), ("Cold Tea", 3, True))
    added = "Chapter 13: The Late One"

    def is_text(self, url):
        return "/chapter/" in url

    def numbers(self):
        return [n for n in range(0, 25) if n != HOLE or self.grown]

    def reply(self, url):
        u = urlsplit(url)
        assert u.hostname == "inkserial.live"
        if u.path.startswith("/media/"):
            buf = io.BytesIO()
            Image.new("RGB", (60, 90), "teal").save(buf, "JPEG")
            return Answer(buf.getvalue(), kind="image/jpeg")
        q = parse_qs(u.query)
        if u.path == "/novels/":
            if q["q"] != [self.query]:
                return Answer(PAGES["search_nothing"])
            page = int(q.get("page", ["1"])[0])
            assert page <= 2, "a search has two requests"
            return cards([(SLUG, "The Tea Seller Ascends", 24), ("2000", "Tea &amp; Swords", 1484)] if page == 1 else
                         [("2000", "Tea &amp; Swords", 1484), ("no-text", "Empty Cup", 0), ("cold-tea", "Cold Tea", 3)], page, 3)
        if u.path == f"/novels/{SLUG}/":
            return Answer(PAGES["novel"])
        if u.path == f"/novels/{SLUG}/chapters/":
            assert q["order"] == ["oldest"]
            return chapters(url, self.numbers())
        m = re.fullmatch(rf"/novels/{SLUG}/chapter/(\d+)/", u.path)
        n = int(m[1]) if m else -1
        odd = {901: Answer(PAGES["novel"]), 902: chapter(902, "<p> </p>"), 905: chapter(905, "<p>Cha Ren Kan Zhe Hu, He Shang Le Men.</p>\n" * 20), 904: Answer("busy", 503),
               903: Answer(chapter(903).text.replace(f'data-work="{SLUG}"', 'data-work="another"'))}
        return odd.get(n) or (chapter(n) if n in self.numbers() else Answer(PAGES["not_found"], 404))

    def test_details(self):
        s = self.read()[1]
        assert (s.title, s.form, s.authors, s.status, s.url) == ("The Tea Seller Ascends", WEB, ["Cha Ren"], "Completed", LINK)
        assert s.description == "A tea seller finds a kettle that isn't empty." and s.tags == ["Action", "Male Lead"]
        assert s.cover == "https://inkserial.live/media/covers/shuba-900001-0a1b2c3d.jpg" and s.editions[0].ai
        assert s.remarks == ["Chapter 13 is missing on this site."] and not s.refuse

    def test_a_late_chapter_moves_no_other(self):
        before = self.read()[3]
        self.grown = True
        assert [r for r in self.read()[3] if r["sid"] != "13"] == before

    def listed(self, reply):
        return Inkserial().series(LINK, self.net(lambda url: reply(url) if "/chapters/" in url else self.reply(url)))

    @pytest.mark.parametrize("numbers,refuse,remark", [
        (range(2, 965, 2), "inkserial.live lacks 482 of the 964 chapters of this novel", ""),
        (range(100, 153), "inkserial.live lacks 99 of the 152 chapters of this novel", ""),
        ([*range(1, 19), 20], "", "Chapter 19 is missing on this site."),  # 5 of 100 is not more than 5%
        ([*range(1, 18), 19], "inkserial.live lacks 1 of the 19 chapters of this novel", ""),
        ([n for n in range(3, 101) if n not in (50, 51)], "", "Chapters 1-2, 50-51 are missing on this site."),
        (range(1, 30), "", ""), (range(0, 30), "", ""), ([0], "", "")])
    def test_holes(self, numbers, refuse, remark):
        s = self.listed(lambda url: chapters(url, list(numbers)))
        assert s.refuse.startswith(refuse) and bool(s.refuse) == bool(refuse) and s.remarks == [remark] * bool(remark)
        assert s.editions[0].count == len(numbers)

    def test_what_only_an_account_shows_is_locked(self):
        """The site marks it in the list, and its page has the text of no translation."""
        def reply(url):
            page = chapters(url, list(range(1, 25)))
            return Answer(re.sub(r'(<li data-chapter-number="2[34]">.*?)(<span class="arrow")', r'\1<span class="chapter-tag chapter-tag-basic">Google</span>\2',
                                 page.text, flags=re.S))
        s = self.listed(reply)
        rows = Inkserial().units(s, "", None)
        assert [r["sid"] for r in rows if r["state"] == "locked"] == ["23", "24"] and (s.editions[0].count, s.editions[0].locked) == (24, 2)
        assert s.remarks == ["2 of the 24 chapters need an account on inkserial.live, so they are not downloaded."] and not s.refuse
        shut = chapter(23).text.replace('data-chapter="23"', 'data-chapter="23" data-basic="true" data-no-text="true"')
        with pytest.raises(Locked):
            Inkserial().text(s, rows[22], self.net(lambda url: Answer(shut)))

    def test_a_list_that_is_not_all_of_it_is_refused(self):
        with pytest.raises(SourceError, match="25 of 26"):
            self.listed(lambda url: chapters(url, list(range(1, 26)), said=26))
        # The first page of an hour ago, the others of now: 10 moved from page 1 to page 2.
        old, new = list(range(1, 25)), [0, *range(1, 25)]
        with pytest.raises(SourceError, match="24 of 25"):
            self.listed(lambda url: chapters(url, old[:-1] + [24] if "page=2" in url else new) if "page=3" not in url else chapters(url, old))
        with pytest.raises(BadBody):
            self.listed(lambda url: Answer(PAGES["not_found"]))

    def test_a_novel_without_chapters_has_no_edition(self):
        s = self.listed(lambda url: chapters(url, []))
        assert s.editions == [] and not s.refuse

    @pytest.mark.parametrize("n,kept", [
        (1, ["The kettle sang.", "He poured one cup."]),
        (2, ["\"Who else?\"He asked the kettle.\nIt said nothing.\nSo he asked again.", "===========", "PS: See you tomorrow."]),
        (3, ["The story went on.", "He slept."])])
    def test_lines_that_are_not_the_storys(self, n, kept):
        src, s, _e, rows = self.read()
        row = next(r for r in rows if r["sid"] == str(n))
        blocks, removed, flags = clean.clean(T.canon(src.text(s, row, self.net()).blocks), row["label"], rules=src.rules)
        assert [b[2] for b in blocks] == kept and len(removed) == {1: 2, 2: 0, 3: 1}[n] and not flags

    def test_what_a_story_says_itself_stays(self):
        lines = ["(To be continued.)", "He read the note (To be continued. They said so.)", "To see the version of the novel, please download it first, she said."]
        assert [b[2] for b in clean.clean([["p", "", x, []] for x in lines], "", rules=Inkserial.rules)[0]] == lines


def test_the_cards_of_december_2026_and_a_result_without_a_page_bar():
    """The site's new form: how much is translated, and no bar for what fits on one page."""
    def search(change, page=lambda t: re.sub(r'<nav class="pagination".*?</nav>', "", t, flags=re.S)):
        text = page(cards([("a", "Lamp", 3500)]).text)
        assert '<span class="card-count">3500 chapters</span>' in text
        return [(h.title, h.count) for h in Inkserial().search("lamp", NovelSiteContract.net(None, lambda url: Answer(
            text.replace('<span class="card-count">3500 chapters</span>', change))))]
    assert search('<span class="card-translation">3500 of 4017 translated</span>') == [("Lamp", 3500)]
    assert search('<span class="card-translation"><span class="card-long">Complete in English, </span>4,335 chapters</span>') == [("Lamp", 4335)]
    assert search("") == [("Lamp", None)] and search('<span class="card-translation">0 of 9 translated</span>') == []
    with pytest.raises(SourceError):
        search("", lambda t: t.replace("Page 1 of 1", "more"))
