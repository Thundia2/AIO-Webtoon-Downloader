"""novels/sources/wetriedtls.py held to the contract of every novel source, and what is its
own. tests/fixtures/novels/wetriedtls/ has the shapes of the API's answers of 2026-12-19, cut
to a few rows: fields, tags and the group's own lines are real; titles, names, ids and all
words are made up.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from novels import clean
from novels import text as T
from novels.choose import number
from novels.sources import WEB, BadBody, Gone, Locked, SourceError, wetriedtls
from novels.sources.wetriedtls import WeTriedTls
from tests.novel_site_contract import Answer, NovelSiteContract

FIXTURES = Path(__file__).parent / "fixtures" / "novels" / "wetriedtls"
SLUG = "the-clockmaker-who-counts-backwards"
TITLE = "The Clockmaker Who Counts Backwards"
LINK = f"https://wetriedtls.com/series/{SLUG}"
RULE = "\u2500" * 6
DISCORD = "Join our discord at https://dsc.gg/wetried"


def answer(name):
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


class TestWeTriedTls(NovelSiteContract):
    site = "wetriedtls"
    links = {LINK: "911", f"https://www.wetriedtls.com/series/{SLUG}/chapter-3-4/?x=1": "911", f"https://wetriedtls.com/series/{SLUG.upper()}": "911"}
    foreign = ("https://wetriedtls.com/", "https://wetriedtls.com/series", "https://wetriedtls.com/series/", "https://wetriedtls.com/comics",
               "https://wetriedtls.com/store/checkout", f"{LINK}/chapter-1/x", "https://wetriedtls.com/series/no-such-novel")
    labels = ("Chapter 1: Prologue - Three Ways to Wind a Clock", "Author's Q&A (1)", "Chapter 2: Episode 1: Rust (1)",
              "Chapter 3 + 4: The Bell \u27e8End\u27e9 + Afterword", "Chapter 5: Side Story: The Lamp", "Chapter 6: Side Story: The Oil")
    locked = labels[4:]
    texts = {
        "3001": ("\u201cEditor: nobody,\u201d the form said.", "[2] Nine eggs.", 37),
        "3009": ("Author\u2019s Note:", "Sprocket\u2019s Notes: The name is a pun on soup.", 25),
        "3002": ("First Arc, In Which It Rains", "Nobody in the street found that odd.", 22),
        "3003": ("Chapter 3: The Bell \u27e8End\u27e9", "Thank you for counting with me.", 22)}
    failures = {"3005": Locked, "1": Gone}  # 3005 as a site that locks it again would say it
    query = "clockmaker counts"
    hits = ((TITLE, 6, False),)
    added = labels[4]

    def is_text(self, url):
        return "/chapter/" in url

    def reply(self, url):
        u = urlsplit(url)
        if u.hostname == "media.reaperscans.net":
            buf = io.BytesIO()
            Image.new("RGB", (60, 90), "teal").save(buf, "PNG")
            return Answer(buf.getvalue(), kind="image/png")
        assert u.hostname == "api.wetriedtls.com", "nothing else is ever asked"
        q = parse_qs(u.query, keep_blank_values=True)
        if u.path == "/query":
            assert int(q["perPage"][0]) <= 200, "more is a 422"
            return Answer(answer({"": "catalogue", "ora dial": "found_author"}.get(q["query_string"][0], "found_nothing")))
        if u.path.startswith("/chapters/"):
            opened, shut = answer("chapters"), answer("chapters_paid")
            if self.grown:
                opened["data"].append({**shut["data"].pop(0), "price": 0})
                opened["meta"]["total"], shut["meta"]["total"] = 5, 1
            return Answer({"/chapters/911": opened, "/chapters/911/paid": shut}[u.path])
        if u.path == f"/series/{SLUG}":
            return Answer(answer("series"))
        _, kind, _novel, *chapter = u.path.split("/")
        if kind == "chapter":
            c = answer(f"text_{chapter[0]}")
            if chapter[0] == "chapter-5" and not self.grown:
                c["chapter"]["price"] = 10
            return Answer(c)
        return Answer(answer("error_404"), 404)

    def changed(self, change):
        """The net with change(path, answer) made to every answer."""
        def reply(url):
            r = self.reply(url)
            data = r.json()
            return change(urlsplit(url).path, data) or Answer(data, r.status_code)
        return self.net(reply)

    def test_details(self):
        s = self.read()[1]
        assert (s.title, s.form, s.authors, s.url, s.status) == (TITLE, WEB, ["Ora Dial"], LINK, "Ongoing")
        assert s.description == "Filler synopsis, first paragraph.\n\nSecond &\u00a0last." and s.tags == ["Clocks", "Slow Life"]
        assert s.cover == "https://media.reaperscans.net/file/7BSHk1m/cover911.png" and s.editions[0].name == "We Tried TLS"

    def test_the_number_is_the_names_and_the_order_is_the_indexs(self):
        def change(path, data):
            if path == "/chapters/911":
                data["data"].reverse()
        src = WeTriedTls()
        rows = src.units(src.series(LINK, self.changed(change)), "", None)
        assert [r["label"] for r in rows] == list(self.labels)
        assert [number(r) for r in rows] == [1, None, 2, 3, 5, 6]

    # -- a list that is not whole --
    def test_the_locked_list_is_asked_only_when_open_ones_lack(self):
        asked = []

        def change(path, data):
            asked.append(path)
            if path.startswith("/series/"):
                data["meta"]["chapters_count"] = "4"
        s = WeTriedTls().series(LINK, self.changed(change))
        assert asked == [f"/series/{SLUG}", "/chapters/911"] and (s.editions[0].count, s.editions[0].locked) == (4, 0)

    @pytest.mark.parametrize("wrong,ok", [(1, True), (2, False)])
    def test_a_sum_that_does_not_fit_is_asked_once_more(self, wrong, ok):
        seen = []

        def change(path, data):
            if path == "/chapters/911":
                seen.append(path)
                if len(seen) <= wrong:
                    data["data"].pop()
                    data["meta"]["total"] -= 1
        if ok:
            assert WeTriedTls().series(LINK, self.changed(change)).editions[0].count == 6
        else:
            with pytest.raises(SourceError, match="whole list"):
                WeTriedTls().series(LINK, self.changed(change))
        assert len(seen) == 2

    def test_a_chapter_in_both_lists_is_no_whole_list(self):
        def change(path, data):
            if path == "/chapters/911/paid":
                data["data"][0]["id"] = 3003
        with pytest.raises(SourceError, match="whole list"):
            WeTriedTls().series(LINK, self.changed(change))

    @pytest.mark.parametrize("change", [
        lambda p, d: p == "/chapters/911" and d["data"].pop() and None, lambda p, d: p == "/chapters/911" and d.pop("meta") and None,
        lambda p, d: "/series/" in p and d["meta"].pop("chapters_count") and None, lambda p, d: "/chapters/" in p and d["data"][0].pop("price") and None,
        lambda p, d: "/chapters/" in p and d["data"][0].update(index=None), lambda p, d: Answer({"data": [], "meta": {"total": 0, "last_page": 1}})
        if "/chapters/" in p else None, lambda p, d: Answer("<html></html>")])
    def test_a_changed_answer_is_refused(self, change):
        with pytest.raises(SourceError):
            WeTriedTls().series(LINK, self.changed(change))

    def test_a_list_of_two_pages(self):
        def reply(url):
            r, u = self.reply(url), urlsplit(url)
            if u.path != "/chapters/911":
                return r
            n, data = int(parse_qs(u.query)["page"][0]), r.json()
            data["meta"]["last_page"], data["data"] = 2, data["data"][3 * n - 3:3 * n]
            return Answer(data)
        assert WeTriedTls().series(LINK, self.net(reply)).editions[0].count == 6

    # -- what is refused, and the false 404 --
    @pytest.mark.parametrize("fields,says", [({"series_type": "Comic"}, "a comic"), ({"language": "vi"}, "another language"), ({"id": 243}, "formatting test")])
    def test_what_is_not_for_this_source(self, fields, says):
        asked = []

        def change(path, data):
            asked.append(path)
            data.update(fields)
        with pytest.raises(SourceError, match=says):
            WeTriedTls().series(LINK, self.changed(change))
        assert asked == [f"/series/{SLUG}"]

    def test_a_404_is_believed_the_second_time(self):
        asked = []

        def reply(url):
            asked.append(url.split(".com")[1])
            return self.reply(url) if "adult=true" in url else Answer(answer("error_404"), 404)
        assert WeTriedTls().series(LINK, self.net(reply)).id == "911"
        assert asked[:4] == [f"/series/{SLUG}", f"/series/{SLUG}?adult=true", "/chapters/911?page=1&perPage=1000&order=asc",
                             "/chapters/911?page=1&perPage=1000&order=asc&adult=true"]
        with pytest.raises(Gone):
            WeTriedTls().series("https://wetriedtls.com/series/no-such-novel", self.net())

    @pytest.mark.parametrize("said,count,want", [("Completed", "6", "Completed"), ("Completed", "4", "Completed"), ("Dropped", "6", "Cancelled")])
    def test_the_status_is_the_sites_also_while_chapters_are_locked(self, said, count, want):
        def change(path, data):
            if path.startswith("/series/"):
                data["status"], data["meta"]["chapters_count"] = said, count
        assert WeTriedTls().series(LINK, self.changed(change)).status == want

    # -- texts --
    @pytest.mark.parametrize("fields,kind", [
        ({"price": 10}, Locked), ({"paywall": True}, Locked), ({"chapter_content": None}, BadBody), ({"chapter_content": ""}, BadBody),
        ({"chapter_content": f"<p>Translator: Cogwheel</p><p>{DISCORD}</p>"}, BadBody)])
    def test_what_is_no_chapter(self, fields, kind):
        src, s, _e, rows = self.read()
        with pytest.raises(kind):
            src.text(s, rows[0], self.changed(lambda _path, data: data["chapter"].update(fields)))

    def test_locked_chapters_are_never_asked_for(self):
        asked = []
        s = WeTriedTls().series(LINK, self.net(lambda url: asked.append(url) or self.reply(url)))
        assert s.editions[0].locked == 2 and not any(map(self.is_text, asked))

    def test_a_whole_text(self):
        src, s, _e, rows = self.read()
        p = src.text(s, rows[0], self.net())
        assert [(b[0], b[1], b[2]) for b in p.blocks] == [
            ("img", "https://media.reaperscans.net/file/7BSHk1m/page1.png", ""), ("p", "", "\u201cEditor: nobody,\u201d the form said."),
            ("p", "", "A spring cost three coins.[1] A good one cost nine.[2]"), ("p", "break", RULE), ("p", "system", "[The bell has been wound.]"),
            ("p", "", "The shop was quiet again."), ("p", "footnote", "[1] A coin is worth about one egg."), ("p", "footnote", "[2] Nine eggs.")]
        assert p.blocks[2][3] == [[32, 36, "i"]]
        assert p.removed == [
            ["site line", "WE TRIED TRANSLATIONS"], ["site line", "Translator: Cogwheel"], ["site line", "Editor: pend_ulum\nDiscord: https://dsc.gg/wetried"],
            ["site line", "* * *"], ["title", f"\u25c8 {TITLE} \u25c8"], ["title", "Chapter 1: Prologue. Three Ways to Wind a Clock"], ["site line", "* * *"],
            ["site line", DISCORD]]
        assert clean.clean(T.canon(p.blocks), rows[0]["label"], rules=src.rules) == (p.blocks, [], [])

    def test_messages_in_a_box_stay_in_one(self):
        src, s, _e, rows = self.read()
        said = ('<p>He read it.</p><blockquote data-box="thread"><p><span style="font-family:IBM Plex Sans">[You have <em>1</em> letter.]</span></p></blockquote>'
                '<p>He sat down.</p><blockquote class="x" data-box="sign"><p>CLOSED</p></blockquote><blockquote><p>A line of verse.</p></blockquote>')

        def reply(url):
            got = self.reply(url)
            data = json.loads(got.text)
            data["chapter"]["chapter_content"] = said
            return Answer(json.dumps(data))
        assert src.text(s, rows[0], self.net(reply)).blocks == [
            ["p", "", "He read it.", []], ["p", "system", "[You have 1 letter.]", [[10, 11, "i"]]], ["p", "", "He sat down.", []],
            ["p", "system", "CLOSED", []], ["p", "", "A line of verse.", []]]

    # -- search --
    @pytest.mark.parametrize("query,want,requests", [
        ("clockmaker", [(TITLE, 6, 2), ("The Second Clockmaker", 294, 13)], 1), ("\uc138\ub294 \uc2dc\uacc4", [(TITLE, 6, 2)], 1),
        ("the lamp's backwards", [("How to Raise a Lamp", 40, 0)], 1), ("backwards", [(TITLE, 6, 2), ("How to Raise a Lamp", 40, 0)], 1),
        ("ora dial", [("How to Raise a Lamp", 40, 0), (TITLE, 6, 2)], 2), ("no such novel", [], 2), ("test1", [], 1), ("", [], 0)])
    def test_what_the_search_finds(self, query, want, requests):
        asked = []
        found = WeTriedTls().search(query, self.net(lambda url: asked.append(url) or self.reply(url)))
        assert sorted((h.title, h.count, h.locked) for h in found) == sorted(want) and len(asked) == requests

    def test_the_best_title_comes_first(self):
        titles = [h.title for q in ("the clockmaker", "the second clockmaker") for h in WeTriedTls().search(q, self.net())]
        assert titles == [TITLE, "The Second Clockmaker", "The Second Clockmaker"]
        h = WeTriedTls().search("tcwcb", self.net())[0]
        assert (h.alt_titles, h.description, h.form) == (["\uac70\uafb8\ub85c \uc138\ub294 \uc2dc\uacc4\uacf5", "TCWCB"], "Filler.", WEB)

    def test_a_catalogue_that_outgrew_one_answer_asks_the_site_too(self):
        def reply(url):
            r = self.reply(url)
            data = r.json()
            if "query_string=&" in url:
                data["meta"]["last_page"] = 2
            return Answer(data)
        assert [h.title for h in WeTriedTls().search("ora dial", self.net(reply))] == ["How to Raise a Lamp", TITLE]
        asked = []
        found = WeTriedTls().search("second clockmaker", self.net(lambda url: asked.append(url) or reply(url)))
        assert [h.title for h in found] == ["The Second Clockmaker"] and len(asked) == 2


def cut(*lines, name="Chapter 7", title="The Oil"):
    """(what is kept, what is removed) of a chapter with these paragraphs; None is an <hr>."""
    html = "".join("<hr>" if x is None else f"<p>{x}</p>" for x in lines)
    chapter = {"id": 7, "price": 0, "chapter_name": name, "chapter_title": title, "chapter_content": html}
    series = SimpleNamespace(title="How to Write Clocks", extra={"slug": "s", "slugs": {"7": "chapter-7"}})
    page = WeTriedTls().text(series, {"sid": "7", "label": f"{name}: {title}"}, NovelSiteContract.net(None, lambda url: Answer({"chapter": chapter})))
    return [b[2] for b in page.blocks], [x for _rule, x in page.removed]


@pytest.mark.parametrize("top", [
    ["WeTried TLS", "Translators: A, B", "Editor: C"], ["we tried translations x Lamp Comics", "Translator/Editor: A"], ["Translator &amp; Proofreader : A"],
    ["Translator: A<br>Editor: B<br>Discord: https://dsc.gg/wetried"], ["Discord: dsc.gg/wetried", "Join the Discord for chapter updates!"]])
@pytest.mark.parametrize("titles", [[], ["HOW TO WRITE CLOCKS", "Chapter 7: The Oil"], ["Chapter 7 - \u201cThe Oil\u201d"], ["\u25c8 How to Write Clocks", "Chapter 7"]])
def test_the_head_goes(top, titles):
    kept, removed = cut(*top, None, *titles, RULE, "Tick.", RULE, "Tock.")
    assert kept == ["Tick.", RULE, "Tock."]
    # markup.py draws two breaks in a row as one
    assert [x for x in removed if x not in (RULE, "* * *")] == [x.replace("<br>", "\n").replace("&amp;", "&") for x in (*top, *titles)]


def test_what_looks_like_credits_in_the_story_stays():
    talk = ["Editor: Where is my manuscript?", "Translator: It is late.", "How to Write Clocks", "Footnotes", "Chapter 7"]
    assert cut("Translator: A", "Chapter 7: The Oil", *talk, "Tock.")[0] == [*talk, "Tock."]
    assert cut("Tick.", *talk, "Tock.")[0] == ["Tick.", *talk, "Tock."]
    notes = ["Translator's Note: It rhymes.", "Editor's note: It does not.", "The man from Discord said: join our discord"]
    assert cut("Translator: A", *notes, "Tock.", *notes) == ([*notes, "Tock.", *notes], ["Translator: A"])


def test_the_end():
    assert cut("Tick.", None, "Tock.", None, "Footnotes:&nbsp;", DISCORD) == (["Tick.", "* * *", "Tock."], ["* * *", "Footnotes:\u00a0", DISCORD])
    assert cut("Tick.", "Footnotes:", "1. A note typed by hand.", DISCORD) == (["Tick.", "Footnotes:", "1. A note typed by hand."], [DISCORD])
    assert cut("Tick.", DISCORD, "T/N: Back on Monday.") == (["Tick.", "T/N: Back on Monday."], [DISCORD])


@pytest.mark.parametrize("name,title,want", [
    ("Chapter 1 ", " The  Lamp", "Chapter 1: The Lamp"), ("Author's Q&A", "Author's Q&A (1)", "Author's Q&A (1)"), ("Afterword", "Afterword", "Afterword"),
    ("Chapter 1", "Chapter 10 Is a Lie", "Chapter 1: Chapter 10 Is a Lie"), ("Chapter 5", None, "Chapter 5"), ("Chapter 148 (IF)", "Rain", "Chapter 148 (IF): Rain")])
def test_labels(name, title, want):
    assert wetriedtls._label({"chapter_name": name, "chapter_title": title}) == want


@pytest.mark.parametrize("free,paid,want", [
    ([912, 911], [962, 961], 50), ([294, 280], [293, 292], 13), ([40], [], 0), (["Afterword"], ["Epilogue 2", "Epilogue 1"], 2), ([], [3, 2], 2)])
def test_how_many_are_locked(free, paid, want):
    def rows(numbers):
        return [{"chapter_name": f"Chapter {n}" if isinstance(n, int) else n} for n in numbers]
    assert wetriedtls._locked({"free_chapters": rows(free), "paid_chapters": rows(paid)}) == want
