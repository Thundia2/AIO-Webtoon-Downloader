"""novels/sources/blogger_list.py: the list of chapters on a Blogger contents page.

The blogs here are made up: pages with the markup that Blogger serves (ids, classes and the data for
its own scripts, 2026-12), feeds with the fields that are read, and filler words. Each trap stands
for something that a real blog does. `Blog` answers like one, and fails where a real one would.
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlsplit

import pytest

from novels.sources import blogger_list as L

RED = "redblog.blogspot.com"
INTRO = "<p>This is the story of a girl who was not what she was said to be, and of the man with the sword.</p>"
SENTENCE = "She went on and the rain did not stop, and he was with her at the end of the road. "
CIPHER = "Zkh fqgt bkv wpfgt vjg ncor cpf ycu pqv uwtg yjcv jg jcf uggp vjgtg. "  # letters swapped one for one


class Blog:
    """One blog. posts: {path: title}; a path with no title is a post that is gone."""

    def __init__(self, at=RED, excerpt=SENTENCE):
        self.at, self.excerpt = at, excerpt
        self.pages, self.posts, self.asked = {}, {}, []

    def add(self, path, body, title="Red Moon", boxes="", data=True, name_it=True):
        """A page. boxes: what the theme shows beside it."""
        number = str(1000 + len(self.pages))
        static = path.startswith("p/")
        kind = "'pageType': 'static_page', 'pageId'" if static else "'pageType': 'item', 'postId'"
        kind = f"{kind}: '{number}', "
        name = f"'pageName': '{title}', " if name_it else ""
        told = f"{{'homepageUrl': 'https://{self.at}/', {kind}{name}}}"
        script = f"<script>_WidgetManager._SetDataContext([{{'name': 'blog', 'data': {told}}}]);</script>"
        self.pages[f"/{path}"] = (
            f"<html><head><title>The Blog: {title}</title><meta content='{title}' property='og:title'/></head><body>"
            f"<div class='post-body entry-content' id='post-body-{number}'>{body}</div>{boxes}{script if data else ''}</body></html>")
        return f"https://{self.at}/{path}"

    def link(self, words, title="", at="", path=""):
        """The HTML of a link to a post with this title; title None: the post is gone."""
        path = path or f"2020/01/post-{len(self.posts)}.html"
        self.posts[f"/{path}"] = words if title == "" else title
        return f'<a href="https://{at or self.at}/{path}">{words}</a>'

    def chapters(self, numbers, title="Red Moon Chapter {}", words="Chapter {}"):
        return [self.link(words.format(n), title.format(n)) for n in numbers]

    def __call__(self, url):
        self.asked.append(url)
        u = urlsplit(url)
        assert u.hostname == self.at, f"nothing answers at {u.hostname}"
        if not u.path.startswith("/feeds/"):
            return self.pages.get(u.path)
        query, static = dict(parse_qsl(u.query)), u.path.startswith("/feeds/pages/")
        there = [p for p, t in self.posts.items() if t is not None and p.startswith("/p/") == static and query.get("path", p) == p]
        if "path" in query and not there:
            return None
        rows = [{"title": {"$t": self.posts[p]}, "summary": {"$t": self.excerpt}, "published": {"$t": "2020-01-15T00:00:00Z"},
                 "link": [{"rel": "self", "href": "https://www.blogger.com/x"}, {"rel": "alternate", "href": f"http://{self.at}{p}"}]}
                for p in there]
        return json.dumps({"feed": {"entry": rows, "openSearch$totalResults": {"$t": str(len(rows))}}})


@pytest.fixture
def blog():
    return Blog()


def read(blog, some, title="Red Moon", intro=INTRO, path="p/toc.html", **more):
    """The contents of a page that has these lines."""
    body = some if isinstance(some, str) else "".join(f"<div>{x}</div>" for x in some)
    return L.contents(blog, blog.add(path, intro + body, title, **more))


def shown(c):
    assert (c.kind, c.reason) == ("chapters", "")
    return L.names(c.rows)


def told(c):
    """Everything that the list says beside its posts."""
    return "\n".join([*c.trouble, *(f"{r.kind}: {r.name}" for r in c.rows if r.kind != "post"), *(f'"{x}": {why}' for x, why in [*c.wrong, *c.left]),
                      *(f'"{vol} {x}": the post of {L.label(r)}' for x, vol, r in c.same)])


def C(*numbers, vol=""):
    return [f"{vol} Chapter {n}".strip() for n in numbers]


def table(rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{x}</td>" for x in r) + "</tr>" for r in rows) + "</table>"


# -- layouts -----------------------------------------------------------------------------

def test_plain_list(blog):
    c = read(blog, blog.chapters(range(1, 6)))
    assert shown(c) == C(1, 2, 3, 4, 5)
    assert [r.to for r in c.rows] == [f"{RED}/2020/01/post-{n}.html" for n in range(5)]
    assert told(c) == ""
    assert [u for u in blog.asked if "/feeds/" not in u] == [c.url], "no chapter is opened to see that it is one"


def test_name_comes_from_title_or_page(blog):
    c = read(blog, [blog.link("Chapter 1", "Red Moon Chapter 1: Rain"), blog.link("Chapter 2: Snow", "Red Moon Chapter 2"),
                    blog.link("Wind", "Red Moon Chapter 3"), blog.link("Chapter 4", "Red Moon Chapter 4")])
    assert shown(c) == ["Chapter 1: Rain", "Chapter 2: Snow", "Chapter 3: Wind", "Chapter 4"]


def test_volumes_and_specials(blog):
    c = read(blog, ["Volume 1", *blog.chapters((1, 2)), blog.link("Interlude", "Red Moon Interlude"), "Volume 2: The Long Way Home",
                    *blog.chapters((3, 4)), blog.link("Epilogue", "Red Moon Epilogue")])
    assert shown(c) == [*C(1, 2, vol="Volume 1"), "Volume 1 Interlude", *C(3, 4, vol="Volume 2"), "Volume 2 Epilogue"]


def test_arcs_keep_equal_names_apart(blog):
    c = read(blog, [x for a in ("Arc 1: Red", "Arc 2: Glass") for x in [a, *blog.chapters((1, 2, 3), title="Chapter {}")]])
    assert shown(c) == [f"{a}: Chapter {n}" for a in ("Arc 1: Red", "Arc 2: Glass") for n in (1, 2, 3)]


def test_parts_under_a_chapter_name(blog):
    c = read(blog, [x for n, w in ((1, "The Gate"), (2, "The Well")) for x in (
        f"Chapter {n}: {w}", " | ".join(blog.link(f"Part {p}", f"Red Moon Chapter {n} Part {p}") for p in (1, 2)))])
    assert shown(c) == [f"Chapter {n}: {w}, Part {p}" for n, w in ((1, "The Gate"), (2, "The Well")) for p in (1, 2)]


@pytest.mark.parametrize("cells, right", [
    ([[n, n + 5] for n in range(1, 6)], list(range(1, 11))),         # read downwards
    ([[n, n + 1, n + 2] for n in (1, 4, 7)], list(range(1, 10))),    # read by rows
    ([[7, 2], [3, 9], [8, 1], [4, 6], [10, 5]], None),
])
def test_table(blog, cells, right):
    c = read(blog, table([blog.chapters(r) for r in cells]))
    if right:
        assert shown(c) == C(*right)
    else:
        assert c.kind == "" and "order" in c.reason


def test_table_with_a_column_for_each_volume(blog):
    c = read(blog, table([["Volume 1", "Volume 2"], *[blog.chapters((n, n), title="Chapter {}") for n in (1, 2, 3)]]))
    assert shown(c) == [*C(1, 2, 3, vol="Volume 1"), *C(1, 2, 3, vol="Volume 2")]


def test_chapters_in_two_numbers(blog):
    """"Chapter 1-4" is a fourth part here, not a range; the table reads downwards."""
    grid = [[f"{v}-{n}", f"{v}-{n + 3}"] for v in (1, 2) for n in (1, 2, 3)]
    c = read(blog, "".join(table([blog.chapters(r, title="Red Moon {}") for r in grid[i:i + 3]]) for i in (0, 3)))
    assert shown(c) == [f"Chapter {v}-{n}" for v in (1, 2) for n in range(1, 7)]


def test_whole_volume_beside_its_chapters_is_left_out(blog):
    c = read(blog, [*blog.chapters(("1-1", "1-2", "1-3"), title="Red Moon {}"), blog.link("Vol.1 Full Text", "Red Moon Volume 1"),
                    *blog.chapters(("2-1", "2-2"), title="Red Moon {}")])
    assert shown(c) == C("1-1", "1-2", "1-3", "2-1", "2-2")
    assert "a whole volume" in told(c)


def test_newest_first(blog):
    c = read(blog, ["Volume 2", *blog.chapters((6, 5, 4)), "Volume 1", *blog.chapters((3, 2, 1))])
    assert shown(c) == [*C(1, 2, 3, vol="Volume 1"), *C(4, 5, 6, vol="Volume 2")]
    assert "turned round" in told(c)


def test_words_cut_by_tags(blog):
    c = read(blog, [blog.link("<b>C</b>hapter 9", "Red Moon Chapter 9"), blog.link("Chapter 1<i>0</i>", "Red Moon Chapter 10"),
                    "<b>C</b>hapter 11: " + blog.link("The End", "Red Moon Chapter 11")])
    assert shown(c) == ["Chapter 9", "Chapter 10", "Chapter 11: The End"]


def test_number_in_the_novels_name(blog):
    c = read(blog, blog.chapters(range(1, 6), title="Level 99 Maid - Chapter {}"), title="Level 99 Maid")
    assert shown(c) == C(1, 2, 3, 4, 5)


# -- pages behind the links --------------------------------------------------------------

def test_volumes_with_lists_of_their_own(blog):
    links = [blog.link(f"Volume {v}", f"Red Moon Volume {v}", path=f"2020/01/book-{v}.html") for v in (1, 2, 3)]
    blog.add("2020/01/book-1.html", INTRO + "<br/>".join(blog.chapters(range(1, 6))), "Red Moon Volume 1")
    blog.add("2020/01/book-2.html", SENTENCE * 100, "Red Moon Volume 2")
    c = read(blog, links)
    assert shown(c) == [*C(1, 2, 3, 4, 5, vol="Volume 1"), "Volume 2", "Volume 3"] and [r.kind for r in c.rows[5:]] == ["post", "gone"]
    assert len(c.pages) == 2


def test_volume_whose_list_cannot_be_used_is_told(blog):
    """Its page is not the volume's text, so it is no row."""
    links = [blog.link(f"Volume {v}", f"Red Moon Volume {v}", path=f"2020/01/book-{v}.html") for v in (1, 2, 3)]
    blog.add("2020/01/book-1.html", INTRO + "<br/>".join(blog.chapters((1, 2, 3))), "Red Moon Volume 1")
    blog.add("2020/01/book-2.html", INTRO + "<br/>".join(blog.chapters((5, 2, 9, 3, 8, 4, 10, 6, 7))), "Red Moon Volume 2")
    blog.add("2020/01/book-3.html", INTRO, "Red Moon Volume 3")
    c = read(blog, links)
    assert shown(c) == C(1, 2, 3, vol="Volume 1")
    assert "Volume 2: the chapter numbers jump back" in told(c) and f"Volume 3: {L.NO_LIST}" in told(c)


@pytest.mark.parametrize("title, vol", [("Vol 11 Chapters", "Volume 11"), ("Red Moon Volume 1-3", ""), ("Red Moon", "")])
def test_volume_from_the_pages_own_title(blog, title, vol):
    assert {r.vol for r in read(blog, blog.chapters((1, 2, 3), title="Chapter {}"), title=title).rows} == {vol}


def test_volumes_that_are_texts(blog):
    links = [blog.link(f"Volume {v}", f"Red Moon Volume {v}", path=f"2020/01/book-{v}.html") for v in (1, 2, 3)]
    blog.add("2020/01/book-1.html", SENTENCE * 200, "Red Moon Volume 1")
    assert shown(read(blog, links)) == ["Volume 1", "Volume 2", "Volume 3"]


def test_list_that_goes_on_elsewhere(blog):
    links = [*blog.chapters((1, 2, 3)), blog.link("Chapters 4-6", "Red Moon more", path="p/more.html")]
    blog.add("p/more.html", INTRO + "<br/>".join(blog.chapters((4, 5, 6))))
    c = read(blog, links)
    assert shown(c) == C(1, 2, 3, 4, 5, 6) and len(c.pages) == 2


def test_page_that_only_leads_to_other_lists(blog):
    """Chapter 4 is announced on the first of them and stands on the second."""
    links = [blog.link(w, "Red Moon more", path=f"p/{n}.html") for n, w in (("a", "Chapters 1-4"), ("b", "Chapters 4-6"))]
    blog.add("p/a.html", INTRO + "".join(f"<div>{x}</div>" for x in [*blog.chapters((1, 2, 3)), "Chapter 4 (Upcoming)"]))
    blog.add("p/b.html", INTRO + "<br/>".join(blog.chapters((4, 5, 6))))
    c = read(blog, links)
    assert shown(c) == C(1, 2, 3, 4, 5, 6) and {r.kind for r in c.rows} == {"post"} and told(c) == ""


def test_everything_about_the_numbers_comes_from_the_other_page(blog):
    links = [*blog.chapters((1, 2, 3)), blog.link("Chapters 4-8", "Red Moon more", path="p/more.html")]
    old = blog.chapters((2, 3))  # a translation that the first page has replaced
    blog.add("p/more.html", INTRO + "".join(f"<div>{x}</div>" for x in [
        *old, blog.link("Side Story 1", "Red Moon Side Story 1"), *blog.chapters((4, 5)), blog.link("Interlude", "Red Moon Interlude"),
        blog.link("Chapter 6", None), "Chapter 7: Not Yet", *blog.chapters((8,)), blog.link("Epilogue", "Red Moon Epilogue"), *blog.chapters((9,))]))
    c = read(blog, links)
    assert [(r.kind, r.name) for r in c.rows] == [
        *[("post", f"Chapter {n}") for n in range(1, 6)], ("post", "Interlude"), ("gone", "Chapter 6"), ("untranslated", "Chapter 7: Not Yet"),
        ("post", "Chapter 8"), ("post", "Epilogue")]
    assert '"Chapter 2": the list has' in told(c) and f'"Side Story 1": {L.UNLISTED}' in told(c) and f'"Chapter 9": {L.UNLISTED}' in told(c)


# -- what is not there -------------------------------------------------------------------

def test_every_kind_of_gap_is_told(blog):
    c = read(blog, [*blog.chapters((1, 2)), blog.link("Chapter 3", None), "Chapter 4: Not Yet",
                    '<a href="https://other.example/c5">Chapter 5</a>', *blog.chapters((6, 8, 9, 10))])
    assert [r.kind for r in c.rows] == ["post", "post", "gone", "untranslated", "elsewhere"] + ["post"] * 4
    assert [r.name for r in c.rows[2:5]] == ["Chapter 3", "Chapter 4: Not Yet", "Chapter 5"]


def test_blog_that_does_not_answer_is_no_empty_list(blog):
    def get(url):
        if "/feeds/" in url:
            raise OSError("no answer")
        return blog(url)
    blog.add("p/toc.html", "".join(blog.chapters((1, 2, 3, 4))))
    with pytest.raises(OSError):
        L.contents(get, f"https://{RED}/p/toc.html")


def test_no_page(blog):
    assert L.contents(blog, f"https://{RED}/p/nothing.html") is None


def test_known_titles_are_not_asked_for_again(blog):
    url, known = blog.add("p/toc.html", INTRO + "<br/>".join(blog.chapters(range(1, 6)))), {}
    L.contents(blog, url, known)
    feeds = [u for u in blog.asked if "/feeds/" in u]
    L.contents(blog, url, known)
    assert feeds and [u for u in blog.asked if "/feeds/" in u] == feeds


def test_other_place_with_a_chapter_that_the_blog_has_is_no_gap(blog):
    c = read(blog, [*blog.chapters((1, 2)), '<a href="https://other.example/c2">Chapter 2</a>', '<a href="https://other.example/c3">Chapter 3</a>'])
    assert [(r.kind, r.name) for r in c.rows] == [("post", "Chapter 1"), ("post", "Chapter 2"), ("elsewhere", "Chapter 3")]
    assert '"Chapter 2": leads to another site (other.example)' in told(c)


# -- wrong links -------------------------------------------------------------------------

def test_link_to_a_chapter_that_has_its_own(blog):
    links = blog.chapters((1, 2, 3, 4, 5))
    links[1] = links[4].replace("Chapter 5", "Chapter 2")
    c = read(blog, links)
    assert shown(c) == C(1, 3, 4, 5)
    assert '"Chapter 2": its link opens "Chapter 5"' in told(c)


def test_two_links_mixed_up(blog):
    c = read(blog, [*blog.chapters((1,)), blog.link("Chapter 2", "Red Moon Chapter 3"), blog.link("Chapter 3", "Red Moon Chapter 2"),
                    *blog.chapters((4, 5, 6))])
    assert shown(c) == C(1, 2, 3, 4, 5, 6)
    assert [r.to[-6] for r in c.rows] == list("021345")


def test_page_that_contradicts_its_posts_is_refused(blog):
    c = read(blog, [blog.link(f"Chapter {n}", f"Red Moon Chapter {n * 7 % 31}") for n in range(1, 30)])
    assert c.kind == "" and c.reason


def test_post_of_another_novel(blog):
    c = read(blog, [*blog.chapters(range(1, 12)), blog.link("Chapter 12", "Glass Sea Chapter 3"), *blog.chapters((13, 14))])
    assert "Chapter 12" not in shown(c) and "a post of another novel" in told(c)


def test_every_link_is_a_row_or_told(blog):
    c = read(blog, [blog.link("About me", "About me"), '<a href="https://shop.example/x">Buy the book</a>', *blog.chapters((1, 2, 3)),
                    blog.link("Chapter 3", "Red Moon Chapter 3"), blog.link("A poll for you", "Vote"), '<a href="#top">up</a>',
                    '<a href="https://shop.example/y"><img src="https://shop.example/y.png"/></a>', *blog.chapters((4, 5))])
    links = re.findall(r'<a href="(https[^"]+)">(?!<img)([^<]+)<', blog.pages["/p/toc.html"])
    assert len(links) == 9
    rows = {r.url for r in c.rows}
    for url, words in links:
        assert url in rows or f'"{words}"' in told(c), words
    assert "1 linked picture" in told(c)


# -- refused -----------------------------------------------------------------------------

@pytest.mark.parametrize("numbers", [(5, 2, 9, 3, 8, 4, 10, 6, 7)])
def test_no_order(blog, numbers):
    c = read(blog, blog.chapters(numbers))
    assert c.kind == "" and "order" in c.reason


def test_chapters_of_several_novels(blog):
    c = read(blog, [x for a in ("Red Moon", "Glass Sea") for x in [a, *blog.chapters((1, 2, 3), title=a + " Chapter {}")]], title="Projects")
    assert c.kind == "novels" and c.novels == ["Red Moon", "Glass Sea"]


def test_two_novels_where_the_posts_do_not_say(blog):
    c = read(blog, [x for a in ("Red Moon", "Glass Sea") for x in [a, *blog.chapters((1, 2, 3, 4), title="Chapter {}")]])
    assert c.kind == "novels" and "Glass Sea" in c.reason


@pytest.mark.parametrize("intro, word", [
    ("<p>Ini adalah cerita yang dimulai dengan seorang gadis dan pedang itu, untuk kalian.</p>", "Indonesian"),
    ("<p>Esta es la historia de una chica que no era lo que los demas decian, y del hombre con una espada para ella.</p>", "Spanish"),
])
def test_list_in_another_language(blog, intro, word):
    c = read(blog, blog.chapters(range(1, 6)), intro=intro)
    assert c.kind == "" and word in c.reason


def test_posts_with_swapped_letters(blog):
    """The titles are plain English; only the excerpts show it. The titles begin with the novel's name and have no "Chapter"."""
    blog.excerpt = CIPHER * 3
    c = read(blog, blog.chapters(range(1, 9), title="Red Moon {}: Rain"))
    assert c.kind == "" and "swapped" in c.reason


# -- 1. where a blog lives ---------------------------------------------------------------

def test_own_domain_is_asked_where_the_page_stands():
    blog = Blog("www.redmoon.example")
    c = read(blog, blog.chapters(range(1, 6)))
    assert shown(c) == C(1, 2, 3, 4, 5)
    assert c.rows[0].to == "www.redmoon.example/2020/01/post-0.html" == L.post("http://redmoon.example/2020/01/post-0.html", c.own)


def test_old_blogspot_name_of_an_own_domain():
    """Links under both names; the old one answers with the posts of the new one."""
    blog = Blog("www.redmoon.example")
    links = [blog.link(f"Chapter {n}", f"Red Moon Chapter {n}", at=RED if n % 2 else "") for n in range(1, 11)]
    links.append(links[0].replace(RED, blog.at))
    c = L.contents(lambda u: blog(u.replace(RED, blog.at)), blog.add("p/toc.html", INTRO + "<br/>".join(links)))
    assert shown(c) == C(*range(1, 11))
    assert {r.to.split("/")[0] for r in c.rows} == {blog.at} and c.own[RED] == blog.at


# -- 2. which body is the page's ---------------------------------------------------------

def test_snippets_in_the_themes_boxes(blog):
    box = "".join(f"<div class='container post-body entry-content' id='post-snippet-{n}'>{SENTENCE}</div>" for n in (77, 78))
    c = read(blog, blog.chapters(range(1, 6)), boxes=box)
    assert shown(c) == C(1, 2, 3, 4, 5)


def test_page_with_several_posts_is_refused(blog):
    more = f"<div class='post-body entry-content' id='post-body-77'>{SENTENCE}</div>"
    c = read(blog, blog.chapters(range(1, 6)), boxes=more, data=False)
    assert c.kind == "" and "several posts" in c.reason


def test_title_of_a_page_without_one(blog):
    """og:title has the blog's name then, which is not the novel's."""
    c = read(blog, blog.chapters(range(1, 6)), title="")
    assert c.title == ""


# -- 3. what stands in front of the first link -------------------------------------------

def test_untranslated_chapters_in_front_of_the_first_link(blog):
    c = read(blog, ["Chapters: 12", "Prologue", "Chapter 1: Rain", "Chapter 2: " + "A Long Name " * 10, blog.link("Chapter 3", "Red Moon Chapter 3"),
                    "Chapter 4", *blog.chapters((5, 6))])
    assert [(r.kind, r.name.split(":")[0]) for r in c.rows] == [
        ("untranslated", "Prologue"), ("untranslated", "Chapter 1"), ("untranslated", "Chapter 2"), ("post", "Chapter 3"),
        ("untranslated", "Chapter 4"), ("post", "Chapter 5"), ("post", "Chapter 6")]


def test_volume_heading_over_untranslated_chapters(blog):
    c = read(blog, ["Volume 8", "Description", *[f"Chapter {n} Rain" for n in range(1, 14)], blog.link("Epilogue", "Red Moon Epilogue")])
    assert {r.vol for r in c.rows} == {"Volume 8"} and len(c.rows) == 14


# -- 4. a text with links is no list -----------------------------------------------------

def test_row_whose_foreword_links_to_chapters(blog):
    """The only translated row of its volume; the links in its foreword are not a second level."""
    blog.add("2020/01/end.html", INTRO + " ".join(blog.chapters((1, 2, 3, 4))) + SENTENCE * 100, "Red Moon Epilogue")
    c = read(blog, ["Volume 2", blog.link("Epilogue", "Red Moon Epilogue", path="2020/01/end.html"), "Afterword"])
    assert shown(c) == ["Volume 2 Epilogue", "Volume 2 Afterword"]


def test_text_that_links_to_chapters(blog):
    c = read(blog, INTRO + " ".join(blog.chapters((1, 2, 3, 4))) + SENTENCE * 100, title="Red Moon Epilogue")
    assert (c.kind, c.reason) == ("", L.A_CHAPTER)


def test_epilogue_is_the_only_translated_row(blog):
    c = read(blog, ["Chapter 1", "Chapter 2", blog.link("Epilogue", "Red Moon Epilogue")])
    assert shown(c) == ["Chapter 1", "Chapter 2", "Epilogue"]


# -- 5. links in the text above the list -------------------------------------------------

def test_links_in_the_text_above(blog):
    text = ("Below is the list of all chapters of the story. I will add more links to it soon, so please be patient. Click "
            + blog.link("here", "Red Moon Volumes 7-11 Heavy Spoilers") + " for spoilers, and "
            + blog.link("here for volume 10", "Red Moon Vol 10 Chapters") + " if you have not read that one.")
    c = read(blog, [text, *blog.chapters((1, 2, 3))])
    assert shown(c) == C(1, 2, 3)
    assert '"here": before the list' in told(c) and '"here for volume 10": before the list' in told(c)


# -- 6. English --------------------------------------------------------------------------

NAMES = "Rain Moon Garden Winter Stone River Lantern Silver Crown Harbor Meadow Thunder Arrow Maple Shadow Ember " * 3


@pytest.mark.parametrize("text, word", [
    (SENTENCE * 4, ""), (NAMES, L.FEW), (CIPHER * 4, L.SWAPPED),
    ("Глава первая о девочке и человеке с мечом. " * 8, "Latin"),
    ("Dan dia tidak ada di rumah itu, karena seorang yang datang dengan pedang sudah pergi. " * 4, "Indonesian"), ("Too short", ""),
])
def test_english(text, word):
    assert L.english(text) == word if word in ("", L.FEW, L.SWAPPED) else word in L.english(text)


def test_excerpts_that_are_lists_of_names(blog):
    blog.excerpt = NAMES
    c = read(blog, [blog.link(t, f"{t} - Table of Contents") for t in ("Red Moon", "Glass Sea", "Iron Crown", "Last Winter")], title="Projects")
    assert c.kind == "novels" and "English" not in c.reason


# -- 7. lists of novels ------------------------------------------------------------------

@pytest.mark.parametrize("novels", [("Red Moon",), ("Red Moon", "Glass Sea"), ("Red Moon", "Glass Sea", "Iron Crown", "Last Winter")])
def test_list_of_novels(blog, novels):
    links = []
    for n, name in enumerate(novels):
        links.append(blog.link(name, path=f"p/novel-{n}.html"))
        blog.add(f"p/novel-{n}.html", INTRO + "<br/>".join(blog.chapters((1, 2, 3), title=name + " Chapter {}")), name)
    c = read(blog, links, title="Projects")
    assert (c.kind, c.novels) == ("novels", list(novels))
    assert "lists novels" in c.reason


def test_page_that_leads_to_no_list(blog):
    for n in (0, 1):
        blog.add(f"p/other-{n}.html", SENTENCE * 3, "Something")
    c = read(blog, [blog.link("About me", "", path="p/other-0.html"), blog.link("Other blogs", "", path="p/other-1.html")], title="Links")
    assert (c.kind, c.reason) == ("", L.NO_LIST)


# -- 8. names ----------------------------------------------------------------------------

def test_a_note_on_every_chapter_is_no_name(blog):
    c = read(blog, blog.chapters(range(1, 6), words="Chapter {} (edited)"))
    assert shown(c) == C(1, 2, 3, 4, 5)


def test_a_note_on_one_chapter_stays(blog):
    c = read(blog, [*blog.chapters(range(1, 5)), blog.link("Chapter 5: (END)", "Red Moon Chapter 5")])
    assert shown(c) == [*C(1, 2, 3, 4), "Chapter 5 (END)"]


def test_machine_translation_stays_in_every_name(blog):
    c = read(blog, blog.chapters(range(1, 6), words="Chapter {} (MTL)"))
    assert shown(c) == [f"Chapter {n} (MTL)" for n in range(1, 6)]


def test_open_bracket_in_front_of_the_parts(blog):
    parts = ", ".join(f'<a href="https://other.example/{n}">part {n}</a>' for n in (1, 2))
    c = read(blog, [*blog.chapters((6, 7, 8)), f"Chapter 9 Time to Go ( {parts})"])
    assert shown(c) == [*C(6, 7, 8), "Chapter 9 Time to Go part 1", "Chapter 9 Time to Go part 2"]


def test_untranslated_chapter_without_a_name(blog):
    assert shown(read(blog, [*blog.chapters((1, 2)), "Chapter 3:", "Chapter 4 : -"])) == C(1, 2, 3, 4)


def test_date_of_the_list_is_no_name(blog):
    c = read(blog, ["(Updated: 14/09/24)", " ~ ".join(blog.link(str(n), None if n == 2 else f"RM {n}") for n in range(1, 7))])
    assert "Updated" not in " ".join(shown(c)) and c.rows[1].name == "2"


def test_brackets_stay_whole(blog):
    c = read(blog, [*blog.chapters((1, 2)), blog.link("Chapter 3 [FINAL]", "Red Moon Chapter 3 [FINAL]")])
    assert shown(c)[-1] == "Chapter 3 [FINAL]"


def test_number_in_front_of_a_special_is_the_chapters(blog):
    """The title has no "Chapter", so that the number looks like the end of the novel's name."""
    rows = [x for n in (4, 5) for x in (*blog.chapters((f"{n}-1", f"{n}-2"), title="Red Moon {}"),
                                        blog.link(f"Chapter {n} Intermission 1", f"Red Moon {n} Intermission 1"))]
    assert shown(read(blog, rows)) == [x for n in (4, 5) for x in (*C(f"{n}-1", f"{n}-2"), f"Chapter {n} Intermission 1")]


def test_number_in_front_of_a_special_is_the_names(blog):
    c = read(blog, [x for b in (1, 2) for x in (*blog.chapters((1, 2, 3), title=f"Red Moon Book {b} - Chapter {{}}"),
                                                blog.link("Epilogue [FINAL]", f"Red Moon Book {b} - Epilogue"))])
    assert [n.split(": ")[-1] for n in L.names(c.rows)][3::4] == ["Epilogue [FINAL]", "Epilogue [FINAL] (2)"]


def test_other_chapters_beside_the_list_are_not_counted_with_it(blog):
    """Two links to other cases do not make "Case 6", the heading, a chapter that is missing."""
    c = read(blog, ["Case 6: The Well", *(blog.link(f"0{n} - Rain", f"Red Moon Chapter {n}") for n in range(1, 8)), "Case 6 closed",
                    blog.link("Case 5: The Gate", None) + " | " + blog.link("Case 7: The Roof", None)])
    assert [r.name for r in c.rows if r.kind == "untranslated"] == []


def test_untranslated_rows_in_the_pages_own_way_of_counting(blog):
    """The page says "250 - Goodbye", the posts' titles "Chapter 250"."""
    c = read(blog, [*(blog.link(f"{n}.0 - Goodbye", f"Red Moon Chapter {n}") for n in (248, 249, 250)), "251.1 - Alone", "251.2 - Alone"])
    assert [r.name for r in c.rows if r.kind == "untranslated"] == ["251.1 - Alone", "251.2 - Alone"]


@pytest.mark.parametrize("words, number", [
    ("Chapter 7: The Wall", ("chapter", 7, "")), ("Ch.7.5", ("chapter", 7, "5")), ("Chapter Seven", ("chapter", 7, "")),
    ("Chapter 7 Part 2", ("chapter", 7, "2")), ("Chapter 7b", ("chapter", 7, "2")), ("Day 3", ("day", 3, "")), ("7 - The Wall", ("", 7, "")),
    ("She is the Law - /001.", ("", 1, "")), ("1-6", ("", 1, "6")),
])
def test_place(words, number):
    assert L.place(words)[:3] == number


@pytest.mark.parametrize("words", ["The 7 Walls", "Volume 3", "Epilogue", "86 Ways to Go"])
def test_no_place(words):
    assert L.place(words) is None


@pytest.mark.parametrize("url, name", [
    ("http://redblog.blogspot.com.au/2020/01/x.html?m=1#more", f"{RED}/2020/01/x.html"), (f"https://{RED}/p/toc.html", f"{RED}/p/toc.html"),
    (f"https://{RED}/search/label/x", ""), ("https://redmoon.example/2020/01/x.html", ""), ("http://[broken", ""),
])
def test_post(url, name):
    assert L.post(url) == name


# ---------------------------------------------------------------- pages that the blind test of 2026-12-20 found misread or refused

def test_two_novels_by_their_volumes(blog):
    """Both have a volume 1, only one has its name in the titles, and its heading stands above the volume's."""
    c = read(blog, ["The Red Moon - A. Writer", "Volume 1", *blog.chapters(range(1, 6), title="Chapter {}: The Road"),
                    "Glass Sea - B. Writer", "It is the second work of its author.", "Volume 1: The Shore",
                    *blog.chapters(range(1, 5), title="Glass Sea: Volume 1 Chapter {}")], title="Translations")
    assert c.kind != "chapters" and c.mixed and "several novels" in c.reason


@pytest.mark.parametrize("second", ["Glass Sea: Chapter {}", "Glass Sea (Chapter {} - Salt and Sand 1)"])
def test_a_novel_without_volumes_behind_one_with_volumes(blog, second):
    c = read(blog, ["Volume 1", *blog.chapters(range(1, 6), title="Volume 1 - Chapter {}"), "Volume 2", *blog.chapters(range(1, 6), title="Volume 2 - Chapter {}"),
                    "Glass Sea", "Childhood Arc", *blog.chapters(range(1, 6), title=second)], title="Table of Contents")
    assert c.kind != "chapters" and c.mixed


@pytest.mark.parametrize("over, title", [("Part Two", "Chapter {}"), ("The Return", "Red Moon Chapter {}: The Way")])
def test_one_novel_may_begin_to_count_anew(blog, over, title):
    c = read(blog, ["Part One", *blog.chapters(range(1, 6), title=title), over, *blog.chapters(range(1, 6), title=title + " Back")])
    assert c.kind == "chapters" and len(c.posts) == 10


@pytest.mark.parametrize("a, b", [("My Love Story", "The Jungle Book"), ("A Special Girl", "The Part-Time King")])
def test_a_novels_name_is_no_section(blog, a, b):
    c = read(blog, [a, *blog.chapters(range(1, 6), title="Chapter {}: Rain"), b, *blog.chapters(range(1, 6), title="Chapter {}: Snow")], title="Translations")
    assert c.mixed and c.novels == [a, b]


def test_columns_made_with_spaces(blog):
    """The last column is a placeholder: all its links open one post."""
    a, b = blog.chapters(range(1, 9)), blog.chapters(range(9, 17))
    c = read(blog, ["&nbsp; &nbsp; &nbsp;".join(x) for x in zip(a, b, [b[4].replace("Chapter 13", f"Chapter {n}") for n in range(17, 20)] + [""] * 5)])
    assert c.kind == "chapters" and [r.number for r in c.posts] == list(range(1, 17)) and len(c.wrong) == 3


def test_parts_side_by_side_stay_in_rows(blog):
    c = read(blog, ["&nbsp; &nbsp;".join(blog.link(f"Chapter {n} Part {p}", f"Red Moon Chapter {n} Part {p}") for p in (1, 2)) for n in range(1, 6)])
    assert [(r.at.n, r.at.sub) for r in c.posts] == [(n, p) for n in range(1, 6) for p in "12"]


def test_short_marks_in_titles(blog):
    c = read(blog, [blog.link(f"Chapter {n} Part {p}", t.format(n, p)) for t, n in (("RM CH {} P {}", 1), ("RM C{}P{}", 2), ("C{}P{}", 3)) for p in (1, 2)])
    assert c.kind == "chapters" and [(r.at.n, r.at.sub) for r in c.posts] == [(n, p) for n in (1, 2, 3) for p in "12"]


def test_a_word_of_one_letter_is_no_part(blog):
    c = read(blog, [blog.link(f"Chapter {n} (2)", f"Red Moon Chapter {n} A Road in the Rain (2)") for n in (1, 2, 3)])
    assert not c.wrong and [r.at.sub for r in c.posts] == ["2"] * 3
    assert L.place("Chapter 7a The Road").sub == "1" and L.place("Chapter 7 A").sub == "1"


def test_posts_that_only_say_that_they_moved():
    blog = Blog(excerpt="Chapter 1. Migrated to another place!")
    c = read(blog, blog.chapters((1, 2, 3)))
    assert c.kind == "" and "no longer" in c.reason


def test_a_lost_letter_at_the_end_of_an_address(blog):
    some = blog.chapters((1, 2, 3))
    c = read(blog, [some[0], some[1].replace(".html", ".htm"), some[2]])
    assert [r.kind for r in c.rows] == ["post"] * 3


def test_a_chapter_that_names_its_list_is_no_index_of_novels(blog):
    blog.posts |= {"/p/list.html": "RM content", "/p/before.html": "Other 1x"}
    blog.add("p/list.html", "".join(f"<p>{x}</p>" for x in blog.chapters((1, 2, 3))) + f'<p><a href="https://{RED}/p/here.html">Chapter 4</a></p>', title="RM content")
    blog.posts["/p/here.html"] = "Red Moon Chapter 4"
    c = read(blog, [f'<a href="https://{RED}/p/list.html">content</a>'], title="A day", path="p/here.html")
    assert c.kind == "" and not c.novels


# ---------------------------------------------------------------- and the second one, on other blogs

def test_a_heading_with_an_empty_cell_beside_it_parts_a_table(blog):
    """Two columns of chapters; "Part 2" stands in the first of two cells. Read as whole columns, part 2 came in the middle."""
    def cells(rows):
        return "".join("<tr>" + "".join(f"<td>{x}</td>" for x in row) + "</tr>" for row in rows)
    one = blog.chapters(range(1, 11), title="Part 1, Chapter {}")
    two = blog.chapters(range(1, 4), title="Part 2, Chapter {}")
    c = read(blog, ["<table>" + cells([("Part 1", ""), *zip(one[:5], one[5:]), ("Part 2", ""), (two[0], two[2]), (two[1], "")]) + "</table>"])
    assert c.kind == "chapters" and [r.number for r in c.posts] == [*range(1, 11), 1, 2, 3]
    assert [r.section for r in c.posts] == ["Part 1"] * 10 + ["Part 2"] * 3


def test_a_comic_is_no_novel():
    blog = Blog(excerpt="End of Chapter 1. Continued on next chapter.")
    c = read(blog, blog.chapters(range(1, 9)))
    assert c.kind == "" and "comic" in c.reason


def test_parts_whose_posts_carry_the_chapters_name(blog):
    def part(name, over, n):
        return [over, " ".join(blog.link(t, f"{name} - {t}") for t in ("Introduction", *(f"Part {p}" for p in range(1, n)), "End"))]
    c = read(blog, [*part("Rain", "Chapter 1: Rain", 6), *part("Salt & Sand", "Chapter 2: Salt and Sand", 5), *part("The Lamp", "Chapter 3: The Lamp", 9),
                    *part("Old Tree", "Prequel: Old Tree", 4)], title="The House of Tea")
    assert c.kind == "chapters" and not c.wrong and len(c.posts) == 7 + 6 + 10 + 5
    assert c.posts[8].title == "Chapter 2: Salt and Sand, Part 1" and c.posts[-1].title == "Prequel: Old Tree, End"


def test_parts_of_a_chapter_with_two_numbers(blog):
    names = [f"{a}-{b} Part {p}" for a in (1, 2) for b in (1, 2) for p in (1, 2)]
    c = read(blog, [blog.link(t, f"Red Moon: {t}") for t in names])
    assert c.kind == "chapters" and [r.at.sub for r in c.posts] == ["1.1", "1.2", "2.1", "2.2"] * 2 and not c.trouble


def test_a_foreword_whose_title_names_the_book_before(blog):
    some = blog.chapters(range(1, 9), title="Red Moon: Part Two - Chapter {}")
    c = read(blog, [blog.link("Translator's Foreword", "Translator's Foreword - Red Moon: Part One"), *some])
    assert len(c.posts) == 9 and not c.wrong


def test_a_part_above_its_chapters_is_not_untranslated(blog):
    c = read(blog, ["Part 1: The Girl", *blog.chapters((1, 2, 3)), "Part 2: The Man", *blog.chapters((4, 5, 6))])
    assert {r.kind for r in c.rows} == {"post"}


def test_a_chapters_own_count_is_not_the_lists(blog):
    """"Filming (1)" opens chapter 5: no sign that page and posts count differently."""
    c = read(blog, [*blog.chapters(range(1, 5)), *(blog.link(f"Filming ({n})", f"Red Moon Chapter {n + 4}: Filming (Part {n})") for n in (1, 2, 3)), *blog.chapters((8, 9))])
    assert [r.number for r in c.posts] == list(range(1, 10)) and not c.trouble


def test_a_theme_that_calls_the_text_post(blog):
    u = blog.add("p/toc.html", "".join(f"<p>{x}</p>" for x in blog.chapters((1, 2, 3))))
    blog.pages["/p/toc.html"] = re.sub(r"class='post-body entry-content' id='[\w-]+'", "class='post'", blog.pages["/p/toc.html"])
    assert len(L.contents(blog, u, {}).posts) == 3
