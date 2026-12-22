"""novels/sources/weebsread.py held to the contract of every novel source, and what is its
own. tests/fixtures/novels/weebsread/ has the shapes of the blog's feed of 2026-12-19, cut to
the fields that mean something: tags, classes, line breaks and the translators' credits are
real; titles, names, ids and all text are made up.
"""
from __future__ import annotations

import copy
import io
import json
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from PIL import Image

from novels.sources import WEB, BadBody, Gone, SourceError
from novels.sources.weebsread import Weebsread
from tests.novel_site_contract import Answer, NovelSiteContract

FIXTURES = Path(__file__).parent / "fixtures" / "novels" / "weebsread"
NOVEL_URL = "https://weebsread.com/2026/02/the-lamp-keepers-quiet-harbor.html"
LABEL = "The_Lamp_Keepers_Quiet_Harbor"
CREDIT = "Translation by: Weebsread\U0001f479"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


def sid_of(post):
    return post["id"]["$t"].rsplit("-", 1)[1]


def path_of(post):
    return urlsplit(post["link"][-1]["href"]).path


NOVELS, LISTED = fixture("novels"), fixture("chapters")["feed"]["entry"]
TEXTS = {sid_of(a["entry"]): a for a in (fixture(f.stem) for f in sorted(FIXTURES.glob("chapter_*.json")))}


def chapter(sid, content=None):
    content = f"Chapter 0: None<br/>\n\u200b<br/>\n{CREDIT}<br/>\nThe first line of {sid}.<br/>\nThe last line.<br/>\n" if content is None else content
    return {"entry": {**LISTED[0], "id": {"$t": f"tag:blogger.com,1999:blog-1.post-{sid}"}, "content": {"type": "html", "$t": content}}}


def added(number, when="2026-03-10T08:00:00.000+08:00", opening="", sid="5099"):
    return {**copy.deepcopy(LISTED[0]), "id": {"$t": f"tag:blogger.com,1999:blog-1.post-{sid}"}, "published": {"$t": when},
            "title": {"$t": f"The Lamp Keepers Quiet Harbor - {number}"}, "summary": {"$t": opening}}


def blog(url, posts=LISTED, piece=3, novels=NOVELS):
    """The feed's answer; a list comes in pieces of `piece`, whatever was asked for."""
    u = urlsplit(url)
    q, path = parse_qs(u.query), unquote(u.path).removeprefix("/feeds/posts/")
    assert (u.hostname, q["alt"]) == ("www.weebsread.com", ["json"])
    if path == "default":
        found = [p for p in [*posts, *novels["feed"]["entry"]] if path_of(p) == q["path"][0]]
        return Answer({"feed": {"entry": found[:1]}}) if found else Answer("Entry not found", 404)
    if "/-/" not in path:
        return Answer("busy", 503)
    assert q["max-results"] == ["150"]
    kind, labels = path.split("/-/")
    if labels == "novel":
        assert kind == "default"
        return Answer(novels)
    if labels != f"{LABEL}/chapter":
        posts = []
    start = int(q["start-index"][0]) - 1
    feed = {**novels["feed"], "openSearch$totalResults": {"$t": str(len(posts))}, "entry": posts[start:start + piece]}
    if not feed["entry"]:
        del feed["entry"]
    return Answer({"feed": feed})


class TestWeebsread(NovelSiteContract):
    site = "weebsread"
    links = {NOVEL_URL: "700000000000000001", "http://www.weebsread.com/2026/02/the-lamp-keepers-quiet-harbor.html?m=1": "700000000000000001",
             "https://weebsread.blogspot.com" + path_of(LISTED[1]) + "#c": "700000000000000001"}
    foreign = ("https://weebsread.com/", "https://weebsread.com/p/library.html", "https://weebsread.com/search/label/novel",
               "https://weebsread.com/2026/01/no-such-page.html", "https://weebsread.com/2026/02/")
    labels = ("Chapter 1: “Is Anybody There?”", "Chapter 2: Oil and Rope", "Chapter 3: Fog…", "Chapter 4: The Second Lamp: Lit",
              "Chapter 6: Going Live – Author’s Note", "Chapter 7: A Visitor", "Chapter 8: The Bell Again!")
    texts = {"5001": ("The keeper called into the dark.", "It did not come.", 27),
             "5004": ("Nobody had asked for it.", "The lamp has no name in the raw.", 29),
             "5008": ("It rang twice.", "Translation by: hand, the sign said.", 9)}
    failures = {"gone": Gone, "71": BadBody, "72": BadBody, "73": BadBody, "down": SourceError}
    query, hits = "quiet lamp", (("The Lamp Keepers Quiet Harbor", None, False),)
    added = "Chapter 9: One More Night"

    def is_text(self, url):
        return urlsplit(url).path.removeprefix("/feeds/posts/default/").isdigit()

    def reply(self, url):
        u = urlsplit(url)
        if u.hostname == "blogger.googleusercontent.com":
            buf = io.BytesIO()
            Image.new("RGB", (60, 90), "teal").save(buf, "PNG")
            return Answer(buf.getvalue(), kind="image/png")
        sid = u.path.removeprefix("/feeds/posts/default/")
        special = {"gone": Answer("Entry not found", 404), "71": Answer(chapter(71, f"<p>{CREDIT}</p><p><br /></p>")), "72": Answer(chapter(72, "\u200b<br/>")),
                   "73": Answer({"entry": {"id": {"$t": "x"}}})}
        if sid in special or sid.isdigit():
            return special.get(sid) or Answer(TEXTS.get(sid) or chapter(sid))
        return blog(url, [added("Chapter 9", opening=f"Chapter 9: One More Night\n\u200b\n{CREDIT}"), *LISTED] if self.grown else LISTED)

    def test_details(self):
        s = self.read()[1]
        assert (s.title, s.form, s.authors, s.url) == ("The Lamp Keepers Quiet Harbor", WEB, ["Invented Author"], NOVEL_URL)
        assert s.description == "Also known as: The Quiet Lamp.\n\nA keeper looks after a lamp & a bell."
        assert s.tags == ["Slice of Life", "Mystery & Fog"] and s.cover.endswith("/s1150/lamp%20keeper.png")
        assert s.remarks == ["Chapter 5 is missing on this site."]

    def test_what_was_cut_is_on_record(self):
        src, s, _e, rows = self.read()
        cut = {sid: src.text(s, next(r for r in rows if r["sid"] == sid), self.net()).removed for sid in self.texts}
        assert cut == {"5001": [["title", "Chapter 1: “Is Anybody There?”"], ["site line", CREDIT]],
                       "5004": [["title", "Chapter 5 – The Second Lamp: Lit"], ["site line", CREDIT]],  # the list says 4
                       "5008": [["site line", CREDIT], ["title", "Chapter 8: The Bell Again!"]]}

    def test_a_heading_that_is_not_the_rows_name_stays(self):
        src, s, _e, _rows = self.read()
        row = {"sid": "5001", "label": "Chapter 1", "volume": "", "state": "open"}
        assert src.text(s, row, self.net()).blocks[0][2] == "Chapter 1: “Is Anybody There?”"


def series(posts=LISTED, url=NOVEL_URL, **more):
    return Weebsread().series(url, NovelSiteContract.net(None, lambda u: blog(u, posts, **more)))


def rows(posts):
    return [(r["sid"], r["label"]) for r in series(posts).extra["rows"]]


def test_a_chapter_that_stands_there_twice_is_one_row_always_the_older_one():
    both = [p for p in LISTED if sid_of(p) in ("5002", "9002")]
    assert rows(LISTED) == rows(LISTED[::-1]) and rows(both) == rows(both[::-1]) == [("5002", "Chapter 2: Oil and Rope")]


def test_two_chapters_of_one_number_are_both_there():
    posts = [added("Chapter 1", opening="Chapter 1: Another One\nA boat."), LISTED[-1]]
    assert [label for _sid, label in rows(posts)] == ["Chapter 1: “Is Anybody There?”", "Chapter 1: Another One"]


@pytest.mark.parametrize("title,opening,label", [
    ("Chapter 04", f"Chapter 4 — Oil{CREDIT}Rain.", "Chapter 4: Oil"), ("Chapter 62", "Chapter 62 Hidden Lamp: 【Oil】!\n\u200b\nRain", "Chapter 62: Hidden Lamp: 【Oil】!"),
    ("Chapter 143", "Chapter 143. If the Lamp\u2003Is Out\nRain", "Chapter 143: If the Lamp Is Out"), ("Chapter 12.5", "Rain fell.", "Chapter 12.5"),
    ("Chapter 9", "Chapter 9: A name that has no end in what the feed shows", "Chapter 9"), ("Epilogue", "Epilogue\nRain", "Epilogue")])
def test_a_label_has_the_titles_number_and_the_headings_name(title, opening, label):
    assert rows([added(title, opening=opening)]) == [("5099", label)]


def test_a_post_without_a_number_comes_last():
    assert rows([*LISTED, added("Epilogue", when="2026-01-01T08:00:00.000+08:00")])[-1] == ("5099", "Epilogue")


def test_the_status_is_the_sites_word():
    assert series(LISTED).status == "Completed"
    novels = copy.deepcopy(NOVELS)
    own = novels["feed"]["entry"][1]["category"]
    own[0]["term"] = "dropped"
    assert series(novels=novels).status == "Cancelled"
    del own[0]
    assert series(novels=novels).status == "Ongoing"


def test_the_novels_own_label_is_taken_when_none_is_its_title():
    novels = copy.deepcopy(NOVELS)
    novel = novels["feed"]["entry"][1]
    novel["title"]["$t"], novel["category"][1]["term"] = "The Keeper, Renamed", LABEL
    assert len(series(novels=novels).extra["rows"]) == 7


def test_a_label_without_chapters_is_an_error_and_not_an_empty_novel():
    with pytest.raises(SourceError, match="empty list"):
        series(url="https://weebsread.com/2025/06/the-baker-of-low-street.html")


def test_a_very_long_novel_goes_on_under_a_second_label():
    novels = copy.deepcopy(NOVELS)
    novels["feed"]["category"].append({"term": f"{LABEL}-2"})
    asked = []

    def reply(url):
        asked.append(url)
        return blog(url.replace("-2/chapter", "/chapter"), [added("Chapter 601")] if "-2/" in url else LISTED, novels=novels)
    s = Weebsread().series(NOVEL_URL, NovelSiteContract.net(None, reply))
    assert s.editions[0].count == 8 and s.editions[0].last == "Chapter 601" and "Chapters 5, 9-600 are missing" in s.remarks[0]


@pytest.mark.parametrize("size", [1, 5, 7, 150])
def test_a_list_is_whole_whatever_an_answer_holds(size):
    assert len(series(piece=size).extra["rows"]) == 7


@pytest.mark.parametrize("second", [
    lambda f: f.pop("entry"),                                          # it breaks off
    lambda f: f["openSearch$totalResults"].update({"$t": "9"}),         # a post came in meanwhile
    lambda f: f["entry"].__setitem__(0, LISTED[0]),                     # the same post twice, so another is not there
    lambda f: f.pop("openSearch$totalResults")])
def test_a_list_that_is_not_whole_is_refused(second):
    def reply(url):
        answer = blog(url)
        if "start-index=4" not in url:
            return answer
        data = answer.json()
        second(data["feed"])
        return Answer(data)
    with pytest.raises(SourceError):
        Weebsread().series(NOVEL_URL, NovelSiteContract.net(None, reply))


def test_requests():
    asked = []

    def reply(url):
        asked.append(unquote(url.split("/posts/")[1].split("&")[0].split("?alt")[0]) if "/posts/" in url else url)
        return blog(url, piece=150)
    net = NovelSiteContract.net(None, reply)
    src = Weebsread()
    src.units(src.series(NOVEL_URL, net), "", net)
    assert asked == ["default/-/novel", f"summary/-/{LABEL}/chapter"]
    asked.clear()
    src.search("lamp", net)
    assert asked == ["default/-/novel"]
    asked.clear()
    for link in TestWeebsread.foreign[:3]:
        with pytest.raises(SourceError, match="not a link to a novel"):
            src.series(link, net)
    assert not asked


@pytest.mark.parametrize("query,want", [
    ("harbor keepers lamp", ["The Lamp Keepers Quiet Harbor"]), ("the lamp keeper\u2019s quiet harbor, or the bell", ["The Lamp Keepers Quiet Harbor"]),
    ("beacon for nobody", ["The Lamp Keepers Quiet Harbor"]), ("\u4f1a\u5531\u6b4c\u7684\u6c34\u58f6", ["Im Told, My Kettle Can Sing"]),
    ("I'm told my kettle can sing (web novel)", ["Im Told, My Kettle Can Sing"]), ("second writer", ["The Baker of Low Street"]),
    ("the", ["The Lamp Keepers Quiet Harbor", "The Baker of Low Street"]), ("unknown", []), ("", [])])
def test_what_the_search_finds(query, want):
    found = Weebsread().search(query, NovelSiteContract.net(None, blog))
    assert [h.title for h in found] == want
    assert all(h.status is None and h.authors != ["Unknown"] for h in found)
