"""novels/sources/blogspot.py held to the contract of every novel source, and what is its own:
one novel on two blogs, wrong links, posts under several volumes, the blog's lines around a
chapter. How a contents page is read is novels/sources/blogger_list.py's and not tested here.

tests/fixtures/novels/blogspot/ has the shapes of Blogger's pages of 2026-12-20: classes, ids,
the box with another post's snippet, the lines of two blogs that share a novel. Blogs, titles,
names and all text are made up. The feeds are built here as Blogger answers blogger_list's questions.
"""
from __future__ import annotations

import importlib
import io
import json
import re
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from novels import clean, locks
from novels.run import hid_for
from novels.sources import CHAPTERS, LIGHT, UNKNOWN, WEB, WITHIN, BadBody, Gone, Locked, Net, SourceError
from novels.sources import blogspot as B
from novels.sources.blogspot_index import AI, NOVELS
from novels.sources.registry import BY_NAME, canonical, site_of
from novels.text import canon
from tests.novel_site_contract import Answer, NovelSiteContract, Session

FIXTURES = Path(__file__).parent / "fixtures" / "novels" / "blogspot"
FILES = {f.stem: f.read_text("utf-8") for f in FIXTURES.glob("*.html")}
LANTERN, HARBOR = "lantern-example.blogspot.com", "harbor-example.blogspot.com"
FRONT, BACK = f"{LANTERN}/2024/10/the-lamp-of-quiet-harbor-wn.html", f"{HARBOR}/2023/07/the-lamp-of-quiet-harbor-web.html"
NOVEL = "The Lamp of Quiet Harbor"
PROSE = "<p>The keeper climbed the stairs with a can of oil, and the wind came in behind him through the door that he had left open. It was not the first time, and he knew that it would be a long night for all of them.</p>"


class Blogs:
    """What Blogger answers. posts: "blog/path" -> [title, body]; `down`: blogs that answer 503."""

    def __init__(self, posts=()):
        self.posts, self.down, self.asked = {k: list(v) for k, v in dict(posts).items()}, set(), []

    def __call__(self, url) -> Answer:
        u = urlsplit(url)
        host, path = u.hostname, u.path
        self.asked.append(url)
        if host == "blogger.googleusercontent.com":
            buf = io.BytesIO()
            Image.new("RGB", (60, 90), "teal").save(buf, "PNG")
            return Answer(buf.getvalue(), kind="image/png")
        assert u.scheme == "https", url
        if host in self.down:
            return Answer("busy", 503)
        if path.startswith("/feeds/"):
            return self.feed(host, path, parse_qs(u.query))
        assert not u.query, url
        post = f"{host}{path}"
        return Answer(self.page(post)) if post in self.posts else Answer("<html><body>not here</body></html>", 404)

    def page(self, post) -> str:
        title, body = self.posts[post]
        host, path = post.split("/", 1)
        static = path.startswith("p/")
        marks = {"TITLE": title, "BLOGTITLE": "Made-up Tales", "HOST": host, "PATH": f"/{path}", "ID": str(9000 + sorted(self.posts).index(post)),
                 "TYPE_ID": "pageId" if static else "postId", "TYPE": "static_page" if static else "item", "BODY": body}
        return re.sub("@([A-Z_]+)@", lambda m: marks[m[1]], FILES["shell"])

    def feed(self, host, path, q) -> Answer:
        assert q["alt"] == ["json"] and q["redirect"] == ["false"]
        kind, what = path.split("/")[2:4]
        found = []
        for post, (title, body) in self.posts.items():
            blog, p = post.split("/", 1)
            if blog != host or (kind == "pages") != p.startswith("p/"):
                continue
            when = f"{p[:4]}-{p[5:7]}-15T12:00:00.000+00:00" if kind == "posts" else "2024-01-15T12:00:00.000+00:00"
            text = re.sub("<[^>]+>", " ", body)[:400] if what == "summary" else body
            found.append({"title": {"$t": title}, "published": {"$t": when}, "link": [{"rel": "alternate", "href": f"https://{post}"}],
                          "summary" if what == "summary" else "content": {"$t": text}})
        if "path" in q:
            found = [e for e in found if e["link"][0]["href"].endswith(q["path"][0])]
        if "published-min" in q:
            lo, hi = (datetime.strptime(q[f"published-{x}"][0], "%Y-%m-%dT%H:%M:%SZ").isoformat() for x in ("min", "max"))
            found = [e for e in found if lo <= e["published"]["$t"][:19] < hi]
        return Answer({"feed": {"entry": found, "openSearch$totalResults": {"$t": str(len(found))}}})


def link(post, words):
    return f'<p style="text-align: center;"><a href="https://{post}">{words}</a></p>'


def chapter(n, before="", after="", blog=LANTERN, novel=NOVEL):
    name = f"Night {n}"
    body = FILES["chapter"].replace("@HEAD@", f"Chapter {n}").replace("@NAME@", name)
    for at, to in (("&#8592;Previous", before), ("Next&#8594;", after)):
        if to:
            body = re.sub(f'href="[^"]*">{re.escape(at)}', f'href="https://{to}">{at}', body)
    return [f"{novel} [WN] - Chapter {n}", body]


def at(n):
    """Chapters 1 to 4 stand on one blog, the others on the other, as with Yumemiru Danshi."""
    return f"{LANTERN}/2024/11/the-lamp-{n}.html" if n < 5 else f"{HARBOR}/2023/08/the-lamp-{n}.html"


def lamp(last=8, front=True):
    """The novel of two blogs."""
    w = Blogs({at(n): chapter(n, at(n - 1) if n > 1 else "", at(n + 1) if n < last else "") for n in range(1, last + 1)})
    w.posts[FRONT] = [f"{NOVEL} [Web Novel] - English - Table of Contents",
                      FILES["contents_lantern"].replace("@ROWS@", "".join(link(at(n), f"Chapter {n}") for n in range(1, 5)))]
    w.posts[BACK] = [f"{NOVEL} [Web Novel] - Table of Contents",
                     FILES["contents_harbor"].replace("@ROWS@", "".join(link(at(n), f"Chapter {n}") for n in range(5, last + 1))
                                                      + f'<p style="text-align: center;">Chapter {last + 1} (Upcoming)</p>')]
    if not front:
        del w.posts[FRONT]
    w.posts[f"{LANTERN}/p/novels.html"] = ["Novels", "<p>All projects of this blog:</p>" + "".join(
        link(f"{LANTERN}/p/novel-{n}.html", t) for n, t in enumerate(("Red Moon", "Glass Sea", "Salt and Bread", "The Tin Crow"))) + link(FRONT, NOVEL)]
    for n, t in enumerate(("Red Moon", "Glass Sea", "Salt and Bread", "The Tin Crow")):
        w.posts[f"{LANTERN}/p/novel-{n}.html"] = [t, "".join(link(f"{LANTERN}/2022/0{n + 1}/{n}-{i}.html", f"Chapter {i}") for i in range(1, 6))]
        w.posts |= {f"{LANTERN}/2022/0{n + 1}/{n}-{i}.html": [f"{t} - Chapter {i}", PROSE] for i in range(1, 6)}
    return w


def read(world, url):
    return B.Blogspot().series(canonical(url if "//" in url else f"https://{url}"), net(world))


def net(world):
    return NovelSiteContract.net(None, world)


def labels(s):
    return [r["label"] for r in s.extra["rows"]]


ID = "lantern-example-the-lamp-of-quiet-harbor-wn-" + B._id(FRONT)[-8:]
STORED = f"https://{FRONT}#novel={ID}&page={BACK}"


class TestBlogspot(NovelSiteContract):
    site = "blogspot"
    links = {f"https://{FRONT}": ID, f"http://{BACK.replace('.com', '.co.id')}?m=1#top": ID, f"https://www.{at(2)}": ID, f"https://{at(7)}": ID}
    foreign = (f"https://{LANTERN}/", f"https://{LANTERN}/search/label/Novel", f"https://{LANTERN}/p/novels.html", f"https://{LANTERN}/2020/01/gone.html",
               f"https://{LANTERN}/2024/02/lonely.html", "https://mznrgntranslations.blogspot.com/2020/01/x.html", "https://seireitranslations.blogspot.com/p/x.html")
    labels = tuple(f"Chapter {n}" for n in range(1, 9))
    texts = {at(1): ("Night 1", "TL Note: the bell is a ship's bell.", 63), at(8): ("Night 8", "TL Note: the bell is a ship's bell.", 63)}
    failures = {f"{LANTERN}/2024/02/{k}.html": kind for k, kind in (
        ("gone", Gone), ("empty", BadBody), ("script", BadBody), ("locked", Locked), ("indonesian", BadBody), ("swapped", BadBody))}
    query, hits = "boy realist", (("Yumemiru Danshi wa Genjitsushugisha", None, False),)
    added = "Chapter 9"

    def is_text(self, url):
        return "/the-lamp-" in url and "quiet" not in url and "/feeds/" not in url

    def reply(self, url):
        w = lamp(9 if self.grown else 8)
        w.posts |= {f"{LANTERN}/2024/02/{k}.html": [k, body] for k, body in {
            "empty": "<p><br/></p>", "lonely": PROSE, "script": "<div id='text'></div><script>load('text')</script>", "locked": "<form><input type='password'/></form>",
            "indonesian": "<p>Aku tidak tahu apa yang akan dia katakan kepada kami, tetapi itu bukan masalah bagi orang yang sudah pulang ke rumah dengan ibu dan adik, karena semua orang di sini juga akan pergi dari kota ini.</p>",
            "swapped": "<p>" + "Gsv pvvkvi xornyvw gsv hgzrih drgs z xzm lu lro zmw gsv drmw xznv rm yvsrmw srn gsilfts gsv wlli. " * 4 + "</p>"}.items()}
        return w(url)

    def test_an_answer_that_is_none_is_no_empty_result(self):
        """The search asks nobody: it knows its novels (blogspot_index.py)."""
        assert self.source.search(self.query, Net(None))


# -- links --------------------------------------------------------------------------------

def test_which_hosts_are_blogs():
    for url, host in (("http://a-b1.blogspot.com/x?m=1#y", "a-b1.blogspot.com"), ("https://WWW.x.blogspot.co.uk/x", "x.blogspot.com"), ("https://x.blogspot.de/x", "x.blogspot.com"),
                      ("https://x.blogspot.com.br/x", "x.blogspot.com"), ("https://sousetsuka.com/x", "www.sousetsuka.com"), ("https://www.sousetsuka.com/x", "www.sousetsuka.com")):
        assert site_of(url).name == "blogspot" and canonical(url) == f"https://{host}/x", url
    for url in ("https://evilblogspot.com/x", "https://blogspot.com/x", "https://x.blogspot.com.evil.org/x", "https://a.b.blogspot.com/x", "https://x.blogspot.evil/x", "https://notsousetsuka.com/x"):
        assert site_of(url) is None, url
    assert site_of("https://weebsread.blogspot.com/x").name == site_of("https://weebsread.blogspot.de/x").name == "weebsread"
    assert canonical(STORED) == STORED, "our own fragment stays"


def test_an_index_of_novels_is_refused_with_their_names():
    with pytest.raises(SourceError, match="several novels.*Red Moon.*Glass Sea"):
        read(lamp(), f"{LANTERN}/p/novels.html")


def test_a_chapter_is_followed_up_only_to_a_list_that_has_it():
    w = lamp()
    w.posts[at(3)][1] = PROSE + link(f"{LANTERN}/p/novel-1.html", "Table of Contents")  # a wrong link; the feed of the pages does not have it either
    with pytest.raises(SourceError, match="looks like a chapter"):
        read(w, at(3))
    w.posts[f"{LANTERN}/p/lamp.html"] = w.posts.pop(FRONT)
    assert read(w, at(3)).title == NOVEL, "found in the blog's pages, though nothing on the chapter leads there"


def test_a_closed_blog_is_not_asked_even_where_a_list_goes_on_there():
    w = lamp()
    w.posts[FRONT][1] = w.posts[FRONT][1].replace(HARBOR, "seireitranslations.blogspot.com")
    s = read(w, FRONT)
    assert labels(s) == [f"Chapter {n}" for n in range(1, 5)] and s.remarks
    assert not [u for u in w.asked if "seirei" in u]


# -- one novel on two blogs ---------------------------------------------------------------

def test_the_details():
    s = read(lamp(), BACK)
    assert (s.title, s.form, s.rows, s.authors, s.status) == (NOVEL, WEB, CHAPTERS, ["Invented Author"], None)
    assert s.url == STORED and s.description == "A keeper looks after a lamp and a bell.\n\nOne night somebody answers."
    assert s.tags == ["Comedy", "Drama", "Slice of Life"] and s.cover == "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AAlamp/s0/cover.jpg"
    assert s.editions[0].name == "lantern-example and harbor-example"
    assert s.remarks == ["Not translated yet: chapter 9"] == read(lamp(), FRONT).remarks, "the other blog's page says it"


def test_a_blog_that_does_not_answer_stops_the_run_and_a_page_that_is_gone_does_not():
    for url in (FRONT, STORED):
        w = lamp()
        w.down.add(HARBOR)
        with pytest.raises(SourceError) as e:
            read(w, url)
        assert e.value.status == 503 and not isinstance(e.value, Gone)
        w = lamp()
        del w.posts[BACK]
        s = read(w, url)
        assert s.id == ID and labels(s) == [f"Chapter {n}" for n in range(1, 5)] and s.remarks, url


def test_the_entry_outlives_its_first_page():
    s = read(lamp(front=False), STORED)
    assert s.id == ID and s.url == STORED and labels(s) == [f"Chapter {n}" for n in range(5, 9)]
    assert any("no longer there" in x for x in s.remarks)
    with pytest.raises(Gone):
        w = lamp(front=False)
        del w.posts[BACK]
        read(w, STORED)


def test_a_page_of_another_novel_behind_the_link_is_not_mixed_in():
    w = lamp()
    w.posts[BACK] = ["The Tin Crow - Table of Contents", "".join(link(f"{LANTERN}/2022/04/3-{i}.html", f"Chapter {i}") for i in range(5, 9))]
    w.posts |= {f"{LANTERN}/2022/04/3-{i}.html": [f"The Tin Crow - Chapter {i}", PROSE] for i in range(5, 9)}
    s = read(w, FRONT)
    assert labels(s) == [f"Chapter {n}" for n in range(1, 5)] and any("Chapters 5-Onward" in x for x in s.remarks)


def test_chapters_that_both_blogs_have_stand_there_once():
    w = lamp()
    w.posts |= {f"{HARBOR}/2023/09/again-{n}.html": chapter(n) for n in (3, 4)}
    w.posts[BACK][1] = w.posts[BACK][1].replace("Chapters 1-4", "Chapters 1-2").replace(
        link(at(5), "Chapter 5"), "".join(link(f"{HARBOR}/2023/09/again-{n}.html", f"Chapter {n}") for n in (3, 4)) + link(at(5), "Chapter 5"))
    for url in (FRONT, BACK, STORED):
        s = read(w, url)
        assert s.id == ID and labels(s) == [f"Chapter {n}" for n in range(1, 9)], url


def test_two_lists_that_no_longer_name_each_other_are_joined_by_the_stored_link():
    w = cut_apart(lamp())
    s = read(w, STORED)
    assert labels(s) == [f"Chapter {n}" for n in range(1, 9)] and s.id == ID
    w.posts[f"{HARBOR}/2023/09/again.html"] = chapter(4)
    w.posts[BACK][1] = w.posts[BACK][1].replace(link(at(5), "Chapter 5"), link(f"{HARBOR}/2023/09/again.html", "Chapter 4") + link(at(5), "Chapter 5"))
    assert labels(read(w, STORED)) == [f"Chapter {n}" for n in range(1, 9)], "a chapter that both have stands there once"


# -- wrong links --------------------------------------------------------------------------

def wrong(to, before=at(6), after=at(6)):
    """Chapter 6's link opens `to`; what chapters 5 and 7 link to in its place."""
    w = lamp()
    w.posts[BACK][1] = w.posts[BACK][1].replace(link(at(6), "Chapter 6"), link(to, "Chapter 6"))
    w.posts[at(5)], w.posts[at(7)] = chapter(5, at(4), before), chapter(7, after, at(8))
    return w


@pytest.mark.parametrize("to", [at(7), f"{HARBOR}/2023/08/nothing.html"])
def test_a_wrong_link_is_repaired_when_both_neighbours_agree(to):
    s = read(wrong(to), FRONT)
    assert [(r["label"], r["sid"]) for r in s.extra["rows"]] == [(f"Chapter {n}", at(n)) for n in range(1, 9)]
    assert len(s.remarks) == 2 and s.remarks[0].startswith("Chapter 6: ") and "before and after it" in s.remarks[0]


@pytest.mark.parametrize("more", [{"after": f"{LANTERN}/p/novels.html"}, {"before": f"{LANTERN}/p/novels.html"}, {"before": at(8), "after": at(8)}])
def test_a_wrong_link_is_left_out_and_told_when_they_do_not(more):
    s = read(wrong(at(7), **more), FRONT)
    assert labels(s) == [f"Chapter {n}" for n in (1, 2, 3, 4, 5, 7, 8)]
    assert s.remarks == ["Not translated yet: chapter 9", 'Chapter 6: its link opens "Chapter 7"']


def test_a_wrong_link_is_not_repaired_with_a_post_of_another_number():
    w = wrong(at(7))
    w.posts[at(6)][0] = f"{NOVEL} [WN] - Chapter 66"
    assert len(labels(read(w, FRONT))) == 7


def test_a_chapter_must_be_the_one_that_its_row_names():
    w = lamp()
    s = read(w, FRONT)
    row = s.extra["rows"][5]
    for title in (f"{NOVEL} [WN] - Chapter 9", "The Tin Crow Returns Again - Chapter 6"):
        w.posts[at(6)][0] = title
        with pytest.raises(BadBody, match="its link opens"):
            B.Blogspot().text(s, row, net(w))
    w.posts[at(6)][0] = f"{NOVEL} [WN] - Chapter 6 (edited)"
    assert B.Blogspot().text(s, row, net(w)).ident == at(6)


def test_a_page_with_several_whole_posts_is_no_chapter():
    w = lamp()
    s, row = read(w, FRONT), {"sid": at(6), "label": "Chapter 6"}
    html = w.page(at(6))
    own_id = re.sub("id='post-body-\\d+'", "id='post-body'", html)  # a theme that gives the body no number
    assert own_id != html and B.Blogspot().text(s, row, net(lambda u: Answer(own_id))).blocks, "a box with another post's snippet is no second body"
    two = html.replace("<div class='entry-labels'>", f"<div class='post-body entry-content' id='post-body-5'>{PROSE}</div><div class='entry-labels'>")
    assert B.Blogspot().text(s, row, net(lambda u: Answer(two))).blocks, "the page says which of them is its own"
    with pytest.raises(BadBody, match="several"):
        B.Blogspot().text(s, row, net(lambda u: Answer(re.sub("'postId'|post-body-9", "'x'", two))))


def test_a_chapter_that_the_list_has_opened_is_not_asked_for_again():
    w = lamp()
    s = read(w, at(1))
    before = [u for u in w.asked if at(1) in u]
    B.Blogspot().text(s, s.extra["rows"][0], net(w))
    assert len(before) == 1 and [u for u in w.asked if at(1) in u] == before
    B.Blogspot().text(s, s.extra["rows"][0], net(w))
    assert len([u for u in w.asked if at(1) in u]) == 2, "a text that was no good is asked for anew"


# -- volumes ------------------------------------------------------------------------------

BELL = "bell-example.blogspot.com"
TOC = f"{BELL}/p/the-bell.html"


def bell(sizes=(3, 3), extra=(), todo=0):
    """A light novel by chapters in volumes. extra: volumes that list the one same short story."""
    w = Blogs()
    rows = ["<p>Synopsis:</p><p>A bell rings.</p>"]
    for v, size in enumerate(sizes, 1):
        rows.append(f"<h3>Volume {v}</h3>")
        if v in extra:
            rows.append(link(f"{BELL}/2021/09/short.html", "Short Story: The Rope"))
        for n in range(1, size + 1):
            p = f"{BELL}/2021/0{v}/v{v}c{n}.html"
            w.posts[p] = [f"The Bell of Night Volume {v} Chapter {n}", PROSE + f"<p>The last line of {v}.{n}.</p>"]
            rows.append(link(p, f"Chapter {n}"))
    if extra:
        w.posts[f"{BELL}/2021/09/short.html"] = ["The Bell of Night Short Story: The Rope", PROSE]
    if todo:
        rows.append(f"<h3>Volume {len(sizes) + 1}</h3>" + "".join(f"<p>Chapter {n}</p>" for n in range(1, todo + 1)))
    w.posts[TOC] = ["The Bell of Night (Light Novel)", "".join(rows)]
    return w


def test_chapters_of_volumes_and_one_line_for_two_hundred_that_are_not_translated():
    s = read(bell(todo=200), TOC)
    assert (s.rows, s.form) == (WITHIN, LIGHT)
    assert [(r["within"], r["label"]) for r in s.extra["rows"]] == [(f"Volume {v}", f"Chapter {n}") for v in (1, 2) for n in (1, 2, 3)]
    assert s.remarks == ["Not translated yet: Volume 3 chapter 1-200"]


def test_a_post_of_several_volumes_stands_at_the_end_of_the_last_one():
    s = read(bell((3, 3, 3), extra=(1, 3)), TOC)
    (row,) = [r for r in s.extra["rows"] if r["sid"].endswith("short.html")]
    assert row is s.extra["rows"][-1] and row["within"] == "Volume 3"
    assert row["label"].endswith("The Rope (Extra for: Volumes 1, 3)") and s.remarks == []
    s = read(bell((3, 3, 3), extra=(1, 2)), TOC)
    assert s.extra["rows"][6]["label"].endswith("(Extra for: Volumes 1-2)"), "behind volume 2, in front of volume 3"


def test_a_page_of_volumes_that_have_pages_of_their_own():
    w = bell((4, 4))
    top = "".join(link(f"{BELL}/p/bell-{v}.html", f"Volume {v}") for v in (1, 2))
    for v in (1, 2):
        w.posts[f"{BELL}/p/bell-{v}.html"] = [f"The Bell of Night Volume {v}", "".join(link(f"{BELL}/2021/0{v}/v{v}c{n}.html", f"Chapter {n}") for n in range(1, 5))]
    w.posts[TOC][1] = top
    s = read(w, TOC)
    assert s.rows == WITHIN and [(r["within"], r["label"]) for r in s.extra["rows"]] == [(f"Volume {v}", f"Chapter {n}") for v in (1, 2) for n in range(1, 5)]
    w.down.add(BELL)
    with pytest.raises(SourceError):
        read(w, TOC)


# -- the blog's lines around a chapter ----------------------------------------------------

def text_of(body, label="Chapter 6"):
    w = lamp()
    w.posts[at(6)][1] = body
    return B.Blogspot().text(read(w, FRONT), {"sid": at(6), "label": label, "volume": "", "state": "open"}, net(w))


def lines(page):
    return [b[2] for b in page.blocks if b[0] != "img"]


def test_the_blogs_lines_are_cut_and_on_record_and_notes_pictures_and_italics_stay():
    w = lamp()
    page = B.Blogspot().text(read(w, FRONT), {"sid": at(6), "label": "Chapter 6", "volume": "", "state": "open"}, net(w))
    assert lines(page)[0] == "Night 6" and lines(page)[-2:] == ["The last line of Night 6.", "TL Note: the bell is a ship's bell."]
    assert [b[1] for b in page.blocks if b[0] == "img"] == ["https://blogger.googleusercontent.com/img/b/R29vZ2xl/AAstairs/s0/stairs.png"]
    assert any("i" in s for b in page.blocks if b[0] != "img" for _a, _z, s in b[3])
    assert [r for r, _line in page.removed] == ["title", *["credits"] * 3, *["support line"] * 8, "navigation"]


@pytest.mark.parametrize("line,cut", [
    ('<a href="#">&lt; LAST</a> | <a href="#">HOME</a> | <a href="#">NEXT &gt;</a>', True), ('<a href="#">&lt;&lt;Table of Contents&gt;&gt;</a>', True),
    ('Next', False), ('"Next!"', False), ("Translated by: Nobody", True), ("Translator: there was none in the village, so they spoke with their hands.", True),
    ("TL: Somebody", True), ("TL: this is a pun that only works in the original.", False), ("T/N: Thanks for reading!", False),
    ("Join our discord: https://discord.gg/x", True), ('"Join me on Discord," he said.', False), ("[1]: A kind of rope.", False), ("They went home.", False),
    ("Home", False), ('<a href="#">Continue to Part 3</a>', True), ("If you enjoy the story, please consider supporting us!", True),
    ("Special Thanks to Our One and Only Monthly Supporter: Nobody.", True), ("Next Chapter >>", True), ("Read my other translation?", True), ("Back to top", False),
    ('<a href="#">Back to top</a>', True), ('\u219e <a href="#">Previous</a> \u2502 \u2740 <a href="#">Contents</a> \u2740', True)])
def test_what_is_furniture_and_what_is_story(line, cut):
    page = text_of(f"{PROSE}<p>{line}</p>")
    assert (len(lines(page)) == 1) is cut and bool(page.removed) is cut


def test_lines_in_the_middle_of_a_chapter_are_never_touched():
    middle = "<p>Translator: Nobody</p>"
    page = text_of(PROSE * 30 + middle + PROSE * 30)
    assert "Translator: Nobody" in lines(page) and page.removed == []


def test_a_credit_may_stand_behind_the_translators_greeting():
    page = text_of("<p>Hello everyone, and thank you for waiting so long.</p>" * 10 + "<p>Translator: Nobody</p>" + PROSE * 3)
    assert page.removed == [["credits", "Translator: Nobody"]]


def test_a_post_that_only_says_that_it_has_moved():
    with pytest.raises(BadBody, match="Migrated"):
        text_of("<p>Chapter 6</p><p>Migrated to NoPlace!</p>")


def test_a_chapter_whose_list_is_refused_says_why():
    w = lamp()
    other = {f"{BELL}/2024/01/b-{n}.html": [f"Chapter {n}", PROSE * 5] for n in range(8)}
    rows = "".join(link(p, t) for p, (t, _b) in list(other.items())[1:5])
    w.posts |= other | {f"{BELL}/p/toc.html": ["All", f"<p>Red Moon</p>{rows}<p>Glass Sea</p>" + "".join(link(f"{BELL}/2024/02/c-{n}.html", f"Chapter {n}") for n in range(1, 5))]}
    w.posts |= {f"{BELL}/2024/02/c-{n}.html": [f"Chapter {n}", PROSE * 5 + link(f"{BELL}/p/toc.html", "Table of Contents")] for n in range(1, 5)}
    with pytest.raises(SourceError, match="stands in .*toc.html.* cannot be used: .*Red Moon; Glass Sea"):
        read(w, f"{BELL}/2024/02/c-2.html")


def test_a_look_of_the_whole_page_is_no_stress():
    page = text_of(f"<b>{PROSE.replace('wind', '<i>wind</i>')}</b>")
    assert [s for b in page.blocks for _a, _z, s in b[3]] == ["i"]


@pytest.mark.parametrize("src,want", [
    ("https://1.bp.blogspot.com/-x/AA/BB/CC/s640/a.jpg", "https://1.bp.blogspot.com/-x/AA/BB/CC/s0/a.jpg"),
    ("https://blogger.googleusercontent.com/img/a/AVv=s320", "https://blogger.googleusercontent.com/img/a/AVv=s0"),
    ("https://blogger.googleusercontent.com/img/b/R/AA/w400-h225-rw/a.png", "https://blogger.googleusercontent.com/img/b/R/AA/s0/a.png"),
    ("https://lh3.googleusercontent.com/abc", "https://lh3.googleusercontent.com/abc"), ("https://example.org/s640/a.jpg", "https://example.org/s640/a.jpg")])
def test_pictures_are_asked_for_in_their_own_size(src, want):
    assert B._full(src) == want


# -- search -------------------------------------------------------------------------------

def test_the_names_of_blogs_with_a_domain_of_their_own():
    """The registry has their hosts; the source also knows their old names."""
    assert set(BY_NAME["blogspot"].hosts) == {h.removeprefix("www.") for h in B._OWN.values()} == {h for h in B._OWN if "blogspot" not in h}


def test_a_blog_that_has_moved_to_an_unknown_address_says_so():
    w = lamp()
    with pytest.raises(SourceError, match="moved to www.lantern.example"):
        read(lambda u: Answer(w(u).text.replace(f"'homepageUrl': 'https://{LANTERN}/'", "'homepageUrl': 'https://www.lantern.example/'")) if "/feeds/" not in u else w(u), FRONT)


@pytest.mark.parametrize("title, slug, name", [
    ("[Web Novel Version] The Lamp", "x", "The Lamp"), ("The Lamp (completed)", "x", "The Lamp"), ("The Lamp Volume 1: Main/Content Page", "x", "The Lamp Volume 1"),
    ("Table of Contents", "table-of-contents", "Bell Example"), ("", "the-lamp", "The Lamp"), ("Projects", "projects", "Bell Example"), ("Volume and Chapter Listing", "volume-and-chapter-listing", "Bell Example"), ("Project Lamp", "x", "Project Lamp"), ("Vol 11 Chapters", "vol-11-chapters", "Bell Example Vol 11")])
def test_the_title(title, slug, name):
    assert B._title(B.rule.Contents("", title), f"{BELL}/p/{slug}.html")[0] == name


def test_the_index():
    pages = [n.page for n in NOVELS]
    assert len(set(pages)) == len(pages) and AI <= {p.split("/")[0] for p in pages}
    for n in NOVELS:
        assert B._post(f"https://{n.page}") == n.page and n.form in ("", WEB, LIGHT) and n.title.strip() == n.title, n
        assert n.page.split("/")[0] not in B._CLOSED
    src = B.Blogspot()
    (hit,) = src.search("Scepter Ro", Net(None))
    assert hit.form == WEB and B._Link(hit.url).pages and canonical(hit.url) == hit.url
    assert [h.ai for h in src.search("chief conductor", Net(None))] == [True] and src.search("", Net(None)) == []
    assert {h.form for n in NOVELS for h in src.search(n.title, Net(None))} <= {WEB, LIGHT, UNKNOWN}


# -- through the real main() --------------------------------------------------------------

class Library:
    def __init__(self, monkeypatch, tmp_path, capsys):
        self.world, self.root, self.capsys, self.patch = None, tmp_path / "manga", capsys, monkeypatch
        self.aio = importlib.import_module("aio-dl")
        self.session = Session(lambda url: self.world(url))
        monkeypatch.setattr(self.aio, "create_http_session", lambda: self.session)
        monkeypatch.setattr(locks, "_folder", lambda: str(tmp_path / "locks"))
        monkeypatch.setattr(time, "sleep", lambda s: None)
        monkeypatch.setenv("AIO_COORD_ENABLED", "0")
        monkeypatch.chdir(tmp_path)
        (tmp_path / "tmp").mkdir()

    def run(self, post, world, *argv):
        """(what was printed, the names of the chapters that were downloaded)"""
        self.world = world
        self.session.asked.clear()
        self.patch.setattr(sys, "argv", ["aio-dl.py", post if "//" in post else f"https://{post}", "--output-dir", str(self.root), "--temp-dir", str(self.root.parent / "tmp"), *argv])
        self.aio.main()
        out = self.capsys.readouterr().out
        return out, re.findall(r"^\s*\[\d+/\d+\] (.+)$", out, re.M)

    def folders(self):
        return {f.parent.name: json.loads(f.read_text("utf-8")) for f in self.root.rglob(".aio_series.json")}

    def books(self):
        return {f.name: f for f in sorted(self.root.rglob("*.epub"))}


@pytest.fixture
def library(monkeypatch, tmp_path, capsys):
    return Library(monkeypatch, tmp_path, capsys)


def cut_apart(world):
    """Neither list names the other blog."""
    for p, words in ((FRONT, "Chapters 5-Onward"), (BACK, "Chapters 1-4")):
        if p in world.posts:
            world.posts[p][1] = re.sub(f'<a href="[^"]*">{words}</a>', "", world.posts[p][1])
    return world


def test_either_link_updates_the_one_entry(library):
    assert len(library.run(FRONT, lamp())[1]) == 8
    (folder,) = library.folders()
    for url in (BACK, at(7), STORED, FRONT):
        assert library.run(url, lamp())[1] == [], url
        assert list(library.folders()) == [folder]
    assert library.folders()[folder]["url"] == STORED


def test_a_beginning_that_is_added_later_goes_in_front_of_the_same_entry(library):
    """Pasted as a new link, which says nothing of the entry: the posts tell."""
    assert len(library.run(BACK, cut_apart(lamp(front=False)))[1]) == 4
    ((folder, before),) = library.folders().items()
    assert before["hid"] == hid_for("blogspot", B._id(BACK))
    out, asked = library.run(FRONT, lamp())
    ((after_folder, after),) = library.folders().items()
    assert (after_folder, after["hid"]) == (folder, before["hid"]) and len(asked) == 4
    assert after["novel"]["units"] == 8
    with zipfile.ZipFile(next(iter(library.books().values()))) as z:
        held = [u["rec"]["info"]["sid"] for u in json.loads(z.read("META-INF/aio-novel.json"))["units"]]
    assert held == [at(n) for n in range(1, 9)]
    assert library.run(after["url"], lamp())[1] == []


def test_the_first_page_disappears_and_nothing_is_lost(library):
    library.run(FRONT, lamp())
    ((folder, before),) = library.folders().items()
    for url in (before["url"], BACK):
        _out, asked = library.run(url, cut_apart(lamp(9, front=False)))
        ((again, after),) = library.folders().items()
        assert (again, after["hid"]) == (folder, before["hid"]) and after["novel"]["units"] == 9, url
    assert asked == [], "chapter 9 came with the first of the two"


def test_a_blog_that_does_not_answer_changes_nothing(library):
    library.run(FRONT, lamp())
    before = {n: f.read_bytes() for n, f in library.books().items()}
    w = lamp(9)
    w.down.add(LANTERN)
    with pytest.raises(SystemExit):
        library.run(FRONT, w)
    assert {n: f.read_bytes() for n, f in library.books().items()} == before


def test_another_novel_of_the_blog_is_an_entry_of_its_own(library):
    library.run(FRONT, lamp())
    library.run(f"{LANTERN}/p/novel-1.html", lamp())
    assert len(library.folders()) == 2


def test_one_shared_chapter_makes_no_one_novel(library):
    library.run(FRONT, lamp())
    w = lamp()
    side = {f"{LANTERN}/2025/01/side-{n}.html": chapter(n) for n in range(2, 6)}
    w.posts |= side
    w.posts[f"{LANTERN}/p/side.html"] = [f"{NOVEL}: Another Ending", link(at(1), "Chapter 1") + "".join(link(p, f"Chapter {n}") for n, p in enumerate(side, 2))]
    assert len(library.run(f"{LANTERN}/p/side.html", w)[1]) == 5 and len(library.folders()) == 2


def test_a_volume_grows_by_a_chapter_and_an_edit_survives(library):
    library.run(TOC, bell((3, 2), todo=2))
    assert len(library.books()) == 2
    path = next(f for n, f in library.books().items() if "Volume 02" in n)
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    page = next(n for n, data in parts.items() if b"The last line of 2.1." in data)
    parts[page] = parts[page].replace(b"The last line of 2.1.", b"MY OWN WORDS.")
    with zipfile.ZipFile(path, "w") as z:
        for n, data in parts.items():
            z.writestr(n, data, zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)
    other = next(f for n, f in library.books().items() if "Volume 01" in n).read_bytes()
    _out, asked = library.run(TOC, bell((3, 3), todo=2))
    assert asked == ["Volume 2 Chapter 3"]
    (meta,) = library.folders().values()
    assert meta["novel"]["asks"] == [] and meta["novel"]["missing"] == 0 and not list(library.root.rglob("Kept copies"))
    with zipfile.ZipFile(path) as z:
        text = b"".join(z.read(n) for n in z.namelist())
    assert b"MY OWN WORDS." in text and b"The last line of 2.3." in text
    assert next(f for n, f in library.books().items() if "Volume 01" in n).read_bytes() == other


def test_a_line_in_the_pages_own_colour_is_not_the_storys():
    line = '<span style="color: #f3f3f3;">&lt;TLN: Catch the latest updates and edits at Sousetsuka .com &gt;</span>'
    half = "<p>" + "The rain fell on the old town and on the roofs of its houses. " * 3 + "</p>"
    page = text_of(half * 12 + f"<p>{line}</p><p>\u201cCatch the latest updates at the gate,\u201d he said.</p>" + half * 12)
    lines = [b[2] for b in page.blocks]
    assert not any("Sousetsuka" in x for x in lines) and any("at the gate" in x for x in lines)
    assert [rule for rule, x in page.removed if "Sousetsuka" in x] == ["site notice"]


def test_the_cleaner_leaves_the_rest_alone():
    page = text_of(FILES["chapter"].replace("@HEAD@", "Chapter 6").replace("@NAME@", "Night 6"))
    kept, removed, _flags = clean.clean(canon(page.blocks), "Chapter 6", rules=B.Blogspot.rules)
    assert len(kept) == len(page.blocks) and not removed


# ---------------------------------------------------------------- what the second blind test of 2026-12-20 found

def test_a_chapter_of_pictures_is_a_comic():
    with pytest.raises(BadBody, match="comic"):
        text_of("".join(f'<p><img src="https://blogger.googleusercontent.com/img/b/x{n}/s1600/{n}.jpg"/></p>' for n in range(6)) + "<p>End of Chapter 6</p>")


def test_lines_against_copies_go_wherever_they_stand():
    half = PROSE * 4
    page = text_of(half + "<p>Work stolen from https://lantern.blogspot.com</p><p>The sword was stolen from the king.</p>"
                   "<p>Please consider reading this on the translator's website: lantern.blogspot.com</p>" + half)
    assert [k for k, _t in page.removed] == ["site notice"] * 2
    assert any("stolen from the king" in str(b) for b in page.blocks)


@pytest.mark.parametrize("line", ["Previous Chapter / Master Post / Next Chapter", "TOC\u4e28Next", "Subscribe to my YouTube Channel", "Treat me to a Ko-Fi"])
def test_more_lines_that_are_not_the_story(line):
    page = text_of(PROSE * 5 + link(at(5), line))
    assert [t for _k, t in page.removed] == [line]


@pytest.mark.parametrize("words", ["Chapter Index", "Red Moon Chapters", "Master Post"])
def test_names_of_a_link_to_the_list(words):
    assert B._ABOVE.search(words)
