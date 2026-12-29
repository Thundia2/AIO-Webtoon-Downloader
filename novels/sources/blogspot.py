"""Novels on Blogspot (Blogger) blogs: any blog, one site for all of them.

A novel is the list on its contents page. novels/sources/blogger_list.py reads that list; this
module finds the page, gives the novel one lasting name, and reads the posts. A chapter's
link is followed up to its contents page (_Finder.above). sid = the post, "blog.blogspot.com/2020/01/x.html".

ONE NOVEL, ONE ENTRY. A list can go on at another blog, so a novel has several pages with a link
of their own. The id is made from the page that has the beginning of the story; from then on the
stored link carries it, with every page that was read:
    https://<blog>/<page>#novel=<id>&page=<blog>/<page>
So the entry keeps its name when a page before the first is added, or when the first is gone.
A page's plain link, pasted again, is told by its posts (`posts`, `join`; novels/run.py _known).

WHAT STOPS A RUN. A blog that does not answer raises, so that its chapters are not taken for
dropped ones. A page that is gone (404) is a remark, and the run goes on with the others.

Facts that cost something to get wrong:
- Feeds are asked with redirect=false, so the query must arrive as blogger_list wrote it.
- Blogger serves a blog's own domain with www. only.
- A link on a contents page can open another chapter. Only where the list is read can that be
  seen and repaired (_mend); `text` checks no more than that the post has the title that the list knew.

Search: novels/sources/blogspot_index.py, without a request, and blogspot_live.py for what is newer.
Tests: tests/test_novel_blogspot.py, tests/test_novel_blogspot_live.py.
"""
from __future__ import annotations

import json
import re
import zlib
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from novels import markup
from novels.search import Hit
from novels.sources import LIGHT, UNKNOWN, WEB, BadBody, Edition, Gone, Locked, Net, Page, Series, Source, SourceError, rows_are
from novels.sources import blogger_list as rule
from novels.sources import blogspot_live
from novels.sources.blogspot_index import AI, NOVELS
from novels.sources.registry import canonical, site_of
from novels.text import words
from novels.titles import split_title

# Their owners do not want it (user decision). Never asked, also not for a list that goes on there.
_CLOSED = frozenset({"mznrgntranslations.blogspot.com", "seireitranslations.blogspot.com"})
# Every name of the blogs with a domain of their own (registry.py `hosts`): links use all of them.
_OWN = {"sousetsuka.com": "www.sousetsuka.com", "sousetsuka.blogspot.com": "www.sousetsuka.com"}
_LOOKS = 6     # pages that are opened to find the list above a chapter
_MENDS = 5     # missing chapters that are looked for, two requests and the titles' feed each
Get = Callable[[str], Optional[str]]  # blogger_list's: the text, None for a page that is not there


# -- addresses ---------------------------------------------------------------------------

def _post(url: str) -> str:
    """"blog.blogspot.com/2020/01/x.html" for a post or page of any blog, "" for another address: blogger_list's
    Row.to, with the names of _OWN."""
    return rule.post(url, _OWN)


def _address(post: str) -> str:
    return f"https://{post}"


def _sid(r: rule.Row) -> str:
    return _post(_address(r.to))


def _id(post: str) -> str:
    """The novel's id, from the page with its beginning. The number tells two pages of one name apart."""
    blog, path = post.split("/", 1)
    slug = re.sub(r"[^a-z0-9]+", "-", f"{blog.removeprefix('www.').split('.')[0]}-{path.rsplit('/', 1)[-1].removesuffix('.html')}".lower()).strip("-")
    return f"{slug[:48].strip('-')}-{zlib.crc32(post.encode()):08x}"


class _Link:
    """A link with what our fragment says: (pages, main first; the id or "")."""

    def __init__(self, url: str) -> None:
        said = parse_qs(urlsplit(url).fragment)
        self.id = next((x for x in said.get("novel", ()) if re.fullmatch(r"[\w-]{1,80}", x, re.ASCII)), "")
        self.pages = list(dict.fromkeys(p for p in (_post(url), *(_post(f"https://{x}") for x in said.get("page", ()) if self.id)) if p))

    @staticmethod
    def of(id_: str, pages: List[str]) -> str:
        return f"{_address(pages[0])}#novel={id_}" + "".join(f"&page={quote(p, safe='/')}" for p in pages[1:])


class _Asker:
    """What blogger_list asks with: None where nothing is, or nothing that this site may ask.
    Each address once; `had` has the answers."""

    def __init__(self, net: Net) -> None:
        self.net = net
        self.had: Dict[str, Optional[str]] = {}

    def __call__(self, url: str) -> Optional[str]:
        site, at = site_of(url), urlsplit(canonical(url))
        query = urlsplit(url).query if at.path.startswith("/feeds/") else ""
        url = at._replace(query=query, fragment="").geturl()
        if url not in self.had:
            self.had[url] = None
            if site is not None and site.name == "blogspot" and at.hostname not in _CLOSED:
                try:
                    self.had[url] = self.net.page(url)
                except Gone:
                    pass
                except BaseException:
                    del self.had[url]  # no answer is not "nothing there"
                    raise
        return self.had[url]


# -- the list ----------------------------------------------------------------------------

class _Finder:
    """Reads the pages of one novel. `known`: titles of posts, shared by all of them."""

    def __init__(self, get: Get) -> None:
        self.get = get
        self.known: Dict[str, rule.Post] = {}
        self.remarks: List[str] = []

    def read(self, page: str) -> Optional[rule.Contents]:
        """What the page is, None when it is gone."""
        c = rule.contents(self.get, _address(page), self.known)
        if c is None and self.get(_address(page)) is not None:
            raise SourceError("this page has no text that can be read. Some blogs load it with a script")
        for home in c.own.values() if c and c.kind != "chapters" else ():
            if not _post(f"https://{home}/p/x"):
                raise SourceError(f"this blog has moved to {home}. Of the blogs at an address of their own "
                                  f"only {', '.join(sorted(set(_OWN.values())))} can be read")
        return c

    @staticmethod
    def accepted(c: rule.Contents) -> rule.Contents:
        if c.mixed:
            raise SourceError(f"{c.reason}. Such a page cannot be read. If the novel you want has a page of its own, paste its link")
        if c.kind == "novels":
            raise SourceError(f"this page lists several novels. Open the one you want and paste its link: {rule.listing(c.novels, 30)}")
        if c.kind != "chapters":
            raise SourceError(c.reason)
        return c

    def above(self, chapter: str) -> rule.Contents:
        """The list that a chapter stands in: from the links on its page, the known novels of its
        blog, and last the blog's pages, whose feed has their text."""
        soup, body, _many, _data = rule.page(self.get, _address(chapter))
        path = chapter.split("/", 1)[1]
        first, then, last = [], [], []
        for a in soup.find_all("a", href=True):
            page = _post(rule.address(a, _address(chapter))) if not a["href"].startswith("#") else ""
            if not page or page == chapter:
                continue
            inside, static = body in a.parents, page.split("/", 1)[1].startswith("p/")
            named = _ABOVE.search(a.get_text(" ", strip=True))
            (first if inside and named else then if static and (inside or named) else last if static else []).append(page)
        blog = chapter.split("/", 1)[0]
        mine = [_post(f"https://{n.page}") for n in NOVELS if n.page.startswith(f"{blog}/")]
        tried: List[str] = []
        refused: List[str] = []  # of lists that have the chapter

        def look(pages: Iterable[str]) -> Optional[rule.Contents]:
            for page in dict.fromkeys(pages):
                if page in tried or len(tried) >= _LOOKS:
                    continue
                tried.append(page)
                if page not in first and path.rsplit("/", 1)[-1] not in (self.get(_address(page)) or ""):
                    continue  # `first` may have the chapter on the page of another blog that it leads to
                c = rule.contents(self.get, _address(page), self.known)
                if c and c.kind == "chapters" and any(_sid(r) == chapter for r in c.posts):
                    return c
                if c and c.kind != "chapters" and c.reason != rule.A_CHAPTER and c.key(_address(chapter)) in c.links and len(c.posts) > 2:
                    refused.append(f"the list that this chapter stands in ({_address(page)}) cannot be used: {c.reason}")
            return None
        found = look([*first, *then, *mine, *last])
        if not found:
            feed = self.get(f"https://{blog}/feeds/pages/default?alt=json&redirect=false&max-results=150")
            tried.clear()
            found = look(_holding(feed, blog, path)) if feed else None
        if not found and refused:
            raise SourceError(refused[0])
        if not found:
            raise SourceError("this looks like a chapter, and no page with its novel's list was found. Paste the link of the page that lists the chapters")
        return found


_ABOVE = re.compile(r"^\W*(?:table of contents?|contents?(?: page)?|toc|index|main page|home|(?:chapter )?list(?: of)?(?: chapters?)?|novel page|project page)\b"
                    r"|\b(?:chapters|index|master ?post|contents|toc|chapter list)\W*$", re.I)  # any name is only tried: the list must have the chapter


def _holding(feed: str, blog: str, path: str) -> List[str]:
    """The blog's static pages that link to this post."""
    try:
        entries = json.loads(feed)["feed"].get("entry", [])
        return [p for e in entries if path in e.get("content", {}).get("$t", "")
                for x in e.get("link", []) if x.get("rel") == "alternate" and (p := _post(f"https://{blog}{urlsplit(x['href']).path}"))]
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise SourceError("the blog's list of pages could not be read") from e


def _spot(r: rule.Row) -> Tuple[float, int]:
    return (float(r.vol[7:]) if r.vol else 0.0, r.at.n if r.at else 0)


def _joined(lists: List[rule.Contents]) -> rule.Contents:
    """One list of those that no longer lead to each other. A chapter that two of them have stays the longest one's."""
    best = max(lists, key=lambda c: len(c.posts))
    for c in lists:
        if c is best:
            continue
        have = {r.to for r in best.rows if r.to}
        places = {(r.vol, r.at[:3]) for r in best.posts if r.at}
        new = [r for r in c.posts if r.to not in have and (not r.at or (r.vol, r.at[:3]) not in places)]
        ours, theirs = ([_spot(r) for r in x if r.at] for x in (best.rows, new))
        best.rows = new + best.rows if ours and theirs and max(theirs) < min(ours) else best.rows + new
        best.take(c)
    return best


# -- wrong links -------------------------------------------------------------------------

def _span(r: rule.Row) -> range:
    """The chapters of a row that has a number: both of "Chapter 12 & 13", all of "Chapter 1 - 104" on another site."""
    n = r.at.n
    both = rule.BOTH.search(r.name) or (r.kind != "post" and rule.RANGE.match(r.words))
    last = int(both[2]) if both and both[2].isdigit() else n
    return range(n, max(n, last if r.kind != "post" else min(last, n + 20)) + 1)


def _numbers(c: rule.Contents) -> Dict[str, set]:
    """{volume: the numbers of its chapters}."""
    have: Dict[str, set] = {}
    for r in c.rows:
        if r.number is not None:
            have.setdefault(r.vol, set()).update(_span(r))
    return have


def _accused(c: rule.Contents, wrong: List[Tuple[str, str]]) -> Dict[Tuple[str, int], Tuple[str, str]]:
    """{(volume, number): the entry of c.wrong that names this chapter}; one without its volume names that of each."""
    return {(rule.volume(said) or vol, p.n): (said, why) for said, why in wrong if (p := rule.place(said)) and not p.sub for vol in _numbers(c)}


def _mend(get: Get, c: rule.Contents, known: Dict[str, rule.Post], say: List[str]) -> None:
    """User decision: a link that opens another chapter is repaired when both neighbouring
    chapters link to one other post whose title has the right number. Else the chapter is left
    out and named. What is looked for is a number that the list lacks between two others, so it
    does not matter how the link is wrong: another chapter's, one to nothing, to a translation
    into another language, or none at all."""
    for r in c.posts:
        if "it is in " in rule.english(getattr(known.get(r.to), "text", "")):
            c.wrong.append((f"{r.vol} {r.words}".strip(), f"its link opens a post in another language, \"{known[r.to].title}\""))
            c.rows = [x for x in c.rows if x is not r]
    dead = [r for r in c.rows if r.kind == "gone" and r.at and not r.at.sub]
    told = _accused(c, c.wrong)
    listed = {r.to for r in c.posts} | {_post(p) for p in c.pages}
    places = {(r.vol, r.at.n): r for r in reversed(c.posts) if r.number is not None and not r.at.sub}
    have = _numbers(rule.Contents(c.url, rows=c.posts))
    gaps = [g for v, n in places if n + 1 not in have[v] and (v, n + 2) in places for g in [(v, n + 1)]]
    for gap in sorted(gaps, key=lambda g: g not in told)[:_MENDS]:
        (vol, n), after = gap, places[gap[0], gap[1] + 1]
        there = _links(get, after.to)
        both = [p for p in _links(get, places[vol, n - 1].to) if p in there and p not in listed]
        named = rule.titles(get, both, known) if both else {}
        known.update(named)
        right = [p for p in both if (t := named.get(p)) and t.title and (x := rule.place(t.title)) and (x.n, x.sub) == (n, "")]
        if len(right) != 1:
            continue
        said, why = told.get(gap, ("", ""))
        name = said.removeprefix(vol).strip()
        if not rule.CHAPTER.search(name):  # "115. Anger", or no words at all
            rest = re.sub(r"^\W*\d+\W*", "", name)
            name = f"Chapter {n}: {rest}" if rest else f"Chapter {n}"
        gone = [r for r in dead if (r.vol, r.at.n) == gap]
        c.wrong = [x for x in c.wrong if x != (said, why)]
        c.rows = [r for r in c.rows if not any(r is x for x in gone)]
        c.rows.insert(next(i for i, r in enumerate(c.rows) if r is after), rule.Row(
            said or name, right[0], _address(right[0]), vol, after.section, title=known[right[0]].title, name=name, at=rule.place(name)))
        listed.add(right[0])
        how = "its link on the blog opens another post" if why else "its link on the blog opens nothing" if gone else "the blog's list does not have it"
        say.append(f"{f'{vol} {name}'.strip()}: {how}. The right one was found from the chapters before and after it")


def _links(get: Get, post: str) -> List[str]:
    body = rule.page(get, _address(post))[1]
    return list(dict.fromkeys(p for a in body.find_all("a", href=True) if (p := _post(rule.address(a, _address(post)))))) if body else []


# -- what the app shows ------------------------------------------------------------------

def _ranges(numbers: Iterable[float]) -> str:
    """"1-3, 7"."""
    out: List[list] = []
    for n in sorted(set(numbers)):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(f"{a:g}" if a == z else f"{a:g}-{z:g}" for a, z in out)


def _rows(c: rule.Contents) -> List[dict]:
    """Source.units' rows. A post that the page lists under several volumes is blogger_list's one
    row in the last of them; user decision: it goes to that volume's end and says whose it is."""
    posts = [r for r in c.rows if r.kind == "post"]
    shown = dict(zip(map(id, posts), rule.names(posts)))
    with_chapters = {r.vol for r in posts if r.vol and r.at}
    extras: Dict[int, List[float]] = {}
    for _words, vol, r in c.same:
        if vol and r.vol and vol != r.vol:
            extras.setdefault(id(r), [float(r.vol[7:])]).append(float(vol[7:]))
    order = [r for r in posts if id(r) not in extras]
    for r in posts:
        if id(r) in extras:
            order.insert(max((n for n, x in enumerate(order) if x.vol == r.vol), default=len(order) - 1) + 1, r)
    rows = []
    for r in order:
        label, short = shown[id(r)], shown[id(r)]
        if r.vol and label.startswith(r.vol):
            short = label[len(r.vol):].strip(" .,:|\u2013\u2014-")
        short = re.sub(r"^(?=\d+(?:\.\d+)?[a-z]?(?:$|[:.]\s))", "Chapter ", short)  # a name that is only a number
        short += "]" * (short.count("[") - short.count("]")) + ")" * (short.count("(") - short.count(")"))
        whole = r.vol and r.vol not in with_chapters and not rule.SPECIAL.search(f"{r.name} {r.title}") and (not short or rule.volume_line(r.words))
        if id(r) in extras:
            short = f"{short} (Extra for: Volumes {_ranges(extras[id(r)])})"
        row = {"sid": _sid(r), "label": label if whole else short or label, "volume": r.vol if whole else "", "state": "open"}
        if r.vol and not whole:
            row["within"] = r.vol
        rows.append(row)
    return rows


def _told(c: rule.Contents) -> List[str]:
    """What the user has to know of a list, a line for each matter."""
    out = [t[:1].upper() + t[1:] for t in dict.fromkeys(c.trouble)]
    for kind, what in (("untranslated", "not translated yet"), ("gone", "no longer on the blog"), ("elsewhere", "on another site, so not here")):
        by: Dict[str, List[float]] = {}
        names = []
        for r in c.rows:
            if r.kind == kind:
                if r.number is not None and not r.at.sub:  # not "Side Story 1"
                    by.setdefault(r.vol, []).extend(_span(r))
                else:
                    names.append(f"{r.vol} {r.name or r.words}".strip())
        parts = [f"{v} chapter {_ranges(n)}" if v else f"chapter {_ranges(n)}" for v, n in by.items()]
        out += [f"{what.capitalize()}: {'; '.join([*parts, *([rule.listing(names, 8)] if names else [])])}"] if parts or names else []
    named = _accused(c, c.wrong[:5])  # with the reason, below
    lost = [f"{v} chapter {_ranges(gap)}".strip() for v, n in _numbers(c).items() if (gap := {x for x in range(min(n), max(n)) if (v, x) not in named} - n)]
    out += [f"Not in the blog's list: {rule.listing(lost, 8)}"] if lost else []
    wrong = [f"{said}: {why}" for said, why in c.wrong]
    out += [*wrong[:5], *([f"{len(wrong) - 5} more links of the list contradict the posts they open"] if len(wrong) > 5 else [])]
    out += [f"Nothing says that these are chapters: {rule.listing(odd, 8)}"] if (odd := [r.name for r in c.posts if r.odd]) else []
    out += [f"The blog does not tell the titles of {c.unasked} posts; these are named by its list alone"] if c.unasked else []
    left = [said for said, why in c.left if why == rule.NOT_SURE or why.startswith(rule.UNLISTED)]
    out += [f"Other links of the page, left out: {rule.listing(left, 8)}"] if left else []
    return out


_FORM = re.compile(r"(?:[(\[]\s*)?\b(?:(web[ -]?novel|wn)|(light[ -]?novel|ln))(?: version)?\b(?:\s*[)\]])?", re.I)
_NO_TITLE = re.compile(
    r"\b(?:table of contents?|contents?(?: page)?|main page|master ?post|index(?: of (?:translations?|chapters))?|toc|(?:novel )?summary$|list of all chapters|chapter list|list of chapters|chapters)\b|:\s*main\s*(?=$|/)"
    r"|[(\[]\s*(?:completed?|ongoing|on hold|hiatus|dropped|finished)\s*[)\]]"
    r"|(?:^|[-\u2013\u2014|\[(])\s*english(?: translation)?\s*(?=$|[-\u2013\u2014|\])])", re.I)

# All that the title of a list may say when it is not the novel's name.
_ONLY_LIST = re.compile(r"\W*(?:(?:my|our|all|the|current|english)\s+)*(?:translat\w+\s+)?(?:projects?|novels?|translations?|releases?|(?:volumes?\s*(?:and|&|/)\s*)?chapters?\s*list(?:ing)?s?|listings?)\W*", re.I)


def _title(c: rule.Contents, page: str) -> Tuple[str, str]:
    """(the novel's name, its form)."""
    known = next((n for n in NOVELS if _post(f"https://{n.page}") == page), None)
    said = known.title if known else c.title
    form = {"web": WEB, "light": LIGHT}.get(c.form, "")
    marks = _FORM.findall(c.title)
    if not form and len(marks) == 1:
        form = WEB if marks[0][0] else LIGHT
    form = form or (known.form if known else "") or UNKNOWN
    if known:
        return said, form
    blog, slug = page.split("/", 1)
    blog = blog.removeprefix("www.").split(".")[0]
    text = _NO_TITLE.sub(" ", said)
    text = re.sub(r"[\[(]\s*[\])]", " ", _FORM.sub(" ", text) if len(marks) == 1 else text)
    text = " ".join(text.split()).strip(" -\u2013\u2014|:~/")
    text = re.sub(r"(?:\s*[-\u2013\u2014|:]){2,}\s", " - ", text)
    if len(rule.plain(text)) < 2 or _ONLY_LIST.fullmatch(said) or rule.plain(text) == rule.plain(blog):  # a page without a title of its own has the blog's
        slug = _NO_TITLE.sub(" ", re.sub(r"[-_]+", " ", slug.rsplit("/", 1)[-1].removesuffix(".html")))
        slug = "" if _ONLY_LIST.fullmatch(slug) else slug
        text = next(x for x in (c.novel if len(c.novel) > 3 else "", " ".join(slug.split()), blog.replace("-", " ")) if x).title()
    elif rule.volume_line(text):  # "Vol 11" alone names no novel
        text = f"{blog.replace('-', ' ').title()} {text}"
    return text, form


_FIELD = re.compile(r"^\W*(?:original )?(author|genres?|status)(?:'s name|\(s\)|s)?\b[^:\uff1a'\u2019a-z]{0,12}(?:[:\uff1a]\s*(.*)|$)", re.I)
_SYNOPSIS = re.compile(r"^\W*(?:(?:story )?synopsis|summary|description|author\W?s (?:words|synopsis)|plot)\b\s*(?:\([^)]*\)\s*)?(?:[:\uff1a\u2013-]\s*(.*)|$)", re.I)
_HEADING = re.compile(r"^\W*(?:table of contents?|contents?|chapters?|volumes?|translat\w+|editor|raws?|status|genres?|author|alternative|sneak pe\w+|note|original|links?|updates?|credits?)\b.{0,60}$", re.I)


def _about(get: Get, c: rule.Contents) -> dict:
    """The little that the head of a contents page says in a form that can be relied on."""
    body, out = rule.page(get, c.url)[1], {"authors": [], "tags": [], "status": None, "description": "", "cover": None}
    if body is None:
        return out
    listed = {_sid(r) for r in c.posts}
    start = next((a for a in body.find_all("a", href=True) if _post(rule.address(a, c.url)) in listed), None)
    for x in [*start.find_all_previous("img")][::-1] if start else ():
        if body in x.parents and x.get("src") and not _BADGE.search(x["src"]):
            out["cover"] = _full(urljoin(c.url, x["src"]))
            break
    for x in [start, *start.find_all_next()] if start else ():  # the list and what follows it
        x.clear()
    about, text = [], [line.strip() for b in markup.html_blocks(str(body), "script, style") if b[0] != "img" for line in b[2].splitlines() if line.strip()]
    inside = False
    for line, below in zip(text, [*text[1:], ""]):
        field, begins = _FIELD.match(line), _SYNOPSIS.match(line)
        if field and len(field[2] or "") < 120:
            what, value = field[1].lower(), (field[2] or below).strip()
            if what == "author" and value and not out["authors"]:
                out["authors"] = [value]
            elif what.startswith("genre") and not out["tags"]:
                out["tags"] = [t for x in re.split(r"[,/;]", value) if (t := x.strip(" ."))]
            elif what == "status" and (m := re.match(r"[A-Za-z]+(?: [A-Za-z]+)?", value)):
                out["status"] = out["status"] or m[0]
            inside = False
        elif begins:
            inside = True
            about += [begins[1]] if begins[1] else []
        elif inside and _HEADING.match(line):
            inside = False
        elif inside:
            about.append(line)
    out["description"] = "\n\n".join(about)[:4000]
    return out


# -- a post's text -----------------------------------------------------------------------

_BADGE = re.compile(r"creativecommons\.org|buymeacoffee|ko-?fi|patreon|paypal|\bdonat|/widgets?/|emoji|feedburner", re.I)
_DROP = "script, style, noscript, form, iframe, .post-share-buttons, .sharethis, .addthis_toolbox, .jump-link, .post-labels, .blog-pager, .comments"
_SIZE = re.compile(r"(?<=/)(?:[swh]\d+)(?:-[a-z]{1,3}\d*)*(?=/)")


def _full(src: str) -> str:
    """The picture in its original size, where it is on Blogger's own hosts."""
    host = urlsplit(src).hostname or ""
    if "blogger_img_proxy" in src or not re.search(r"(?:^|\.)(?:bp\.blogspot|googleusercontent)\.com$", host):
        return src
    return _SIZE.sub("s0", src, count=1) if _SIZE.search(src) else re.sub(r"=[swh]\d+(?:-[a-z]{1,3}\d*)*$", "=s0", src)


# One link's worth of navigation. "Next" alone must be a link, see _furniture.
_STEP = (r"(?:(?:go |back |return |continue )?(?:to )?(?:the )?(?:previous|prev|next|first|last|latest)(?: (?:chapter|part|page|volume|post|episode))?"
         r"|(?:go |back |return )?(?:to )?(?:the )?(?:(?:table of )?contents?(?: page)?|toc|index(?: page)?|main(?: ?page)?|back|home(?: ?page)?|top|project page|master ?post|(?:chapters? )?list(?: of)?(?: chapters?)?)"
         r"|(?:(?:previous|next|continue to|back to)\W+)?(?:chapter|ch|part|episode|extra|prologue|epilogue|volume)\W{0,2}(?:\d[\d.]*)?(?: ?part \d+)?)")
_GLUE = r"[\s|\u4e28\u2190-\u21ff\u27f5-\u27ff\u00ab\u00bb\u2039\u203a<>\[\](){}/\\~=*_.:+\u2022\u00b7\u2503\u2502\uff5c\u2013\u2014\u2600-\u27bf\ufe0f\U0001f300-\U0001faff-]"
_ARROW = re.compile(r"[<>\u00ab\u00bb\u2039\u203a\u2190-\u21ff\u27f5-\u27ff]")  # "Next Chapter >>" of the newest one has no link yet
_NAV = re.compile(rf"{_GLUE}*{_STEP}(?:{_GLUE}+{_STEP})*{_GLUE}*", re.I)
_CREDIT = re.compile(
    r"\W*(?:(?:translat(?:ed|or|ors|ion)|edit(?:ed|or|ors|ing)?|proof[ -]?read(?:ers?|ing)?|tl|tlc|ed|pr|qc|raws?|raw provider|beta(?: read(?:er|ers))?|typeset(?:ter)?|"
    r"original(?: work)?|source)(?:\s*(?:/|&|and)\s*(?:edit(?:ed|or|ors)|proof[ -]?read(?:ers?)?|translat(?:ed|or|ors)))*(?:\s+by)?\s*[:\uff1a]"
    r"|(?:translated|edited|proofread)(?: and (?:edited|proofread))? by\b"
    r"|original by\b).{0,160}", re.I | re.S)
_TL = re.compile(r"\W*tl\s*[:\uff1a]\s*[\w.-]+(?: [\w.-]+)?\s*", re.I)  # a name; a longer "TL: ..." is a note
_ITEM = re.compile(r"\W*[\u2022*-]\s*.{1,58}", re.S)
_SERVICE = re.compile(r"patreon|ko-?fi|paypal|buymeacoffee|buy me a coffee|discord|whatsapp|t\.me/|instagram|youtube|facebook\.com|twitter\.com|tumblr", re.I)
_ASK = re.compile(r"\b(?:support|treat|donat\w+|join|follow|subscribe|pledge|become|tip|feed|help|read ahead|advanced?)\b|https?://", re.I)
_LINE = re.compile(
    r"\W*(?:if you (?:like|enjoy)\b.{0,60}\bsupport.{0,60}|share (?:this|to \w+)\b.{0,60}|email ?this.{0,80}|support (?:us|me|the translator)\b.{0,60}|donations? (?:are|is) (?:very |much |greatly )*appreciated.{0,60}"
    r"|your donations? .{0,160}|special thanks to our .{0,40}?supporters?.{0,160}|thanks? to our (?:patrons|supporters).{0,160}|read in other languages|\W{0,3}indonesian / bahasa indonesia"
    r"|(?:read|check out|see) (?:my|our) other (?:\w+ )?(?:tran\w+|novels?|projects?|works?)\b.{0,40}|like what (?:i|we) do"
    r"|(?:watch|read) also|links|dark mode|become a patron|feed \w+|support [A-Z]\w+)\W*", re.I | re.S)
_SHARES = re.compile(r"\W*(?:facebook|twitter|google\+?|stumble(?:upon)?|digg|pinterest|reddit|tumblr|whats ?app|telegram|email|linkedin|x|blogthis)\W*", re.I)
_SHARE = re.compile(r"\W*share\b", re.I)
_PATRONS = re.compile(r"special thanks to our|thanks? to our (?:patrons|supporters)", re.I)
_REMARK = re.compile(r"\W*(?:t\W?/?\W?[nl]\b|a/?n\b|translat\w+\W?s?\W? (?:corner|notes?|thoughts?|comments?)|author\W?s? (?:notes?|thoughts?|words)|notes?\b|footnotes?|\[\d+\]|\(\d+\)|warning)", re.I)
_SPOKEN = re.compile("[\"\u201c\u201d\u300c\u300e]")
_THEFT = re.compile(  # against copies of the blog; stands between the story's lines, anywhere
    r"\W*(?:this )?(?:work|chapter|content|translation|text)\W.{0,30}\bstolen from\b.{0,160}"
    r"|\W*(?:please |kindly )?(?:consider )?read(?:ing)? (?:this|it)?.{0,20}\b(?:on|at|from) the (?:original )?translator\W?s (?:own )?(?:web)?(?:site|blog|page)\b.{0,120}", re.I)
_UNSEEN = re.compile(r"\W*TLN?\W+catch the latest updates\b.{0,30}\bat sousetsuka\W{0,3}com\W*", re.I)  # in the page's own colour, amid the story
_WHO = re.compile(r"\W*(?:translat(?:ed|or|ors)|edit(?:ed|or|ors)|proof[ -]?read(?:er|ers)?)(?: by)?\s*[:\uff1a].{1,50}", re.I)  # may stand behind a greeting
_HEAD, _TAIL = 8, 24  # blocks at either end where a site's own lines are looked for; behind the navigation can stand long notes


def _furniture(line: str, links: FrozenSet[str], behind: str) -> str:
    """The rule by which an edge line is the blog's and not the chapter's, "" when it is the chapter's.
    `links`: what the body's links say. `behind`: what the line before it was."""
    if _TL.fullmatch(line):
        return "credits"
    if _SPOKEN.search(line) and "://" not in line or _REMARK.match(line):
        return ""
    if _NAV.fullmatch(line) and (_ARROW.search(line) or rule.plain(line) in links or any(x and x in rule.plain(line) for x in links if len(x) > 2)):
        return "navigation"
    if len(line) < 200 and _CREDIT.fullmatch(line):
        return "credits"
    if _LINE.fullmatch(line) or (len(line) < 300 and _SERVICE.search(line) and _ASK.search(line)):
        return "support line"
    if behind == "share" and _SHARES.fullmatch(line):
        return "share"
    return ""


def _trim(blocks: list, links: FrozenSet[str], titles: FrozenSet[str]) -> Tuple[list, list]:
    """(blocks without the blog's own lines at both ends, [[rule, line]] of those)."""
    gone: Dict[int, str] = {}
    text = [i for i, b in enumerate(blocks) if b[0] != "img"]
    start, room = len(text), _TAIL
    while start > _HEAD and room:
        start -= 1
        room -= not _ITEM.fullmatch(blocks[text[start]][2])  # the list of supporters may be a long one
    edges = [*text[:_HEAD], *text[max(start, _HEAD):]]
    for i in text:
        if _THEFT.fullmatch(blocks[i][2].strip()) or _UNSEEN.fullmatch(blocks[i][2].strip()):
            gone[i] = "site notice"
    for i in text[_HEAD:_TAIL]:
        if _WHO.fullmatch(blocks[i][2].strip()) and not _SPOKEN.search(blocks[i][2]):
            gone[i] = "credits"
    before = ""
    for i in edges:
        line = blocks[i][2].strip()
        why = _furniture(line, links, before)
        if not why and i in text[:_HEAD] and rule.plain(line) in titles and not _SPOKEN.search(line):
            why = "title"
        if not why and before == "patrons" and _ITEM.fullmatch(line):  # the supporters' names
            why = "patrons"
        if why:
            gone[i] = "support line" if why == "patrons" else why
        before = "patrons" if why and _PATRONS.search(line) else "share" if why and _SHARE.match(line) else why
    # A break that only parted the chapter from such lines has nothing left to part.
    for ends in (range(len(blocks)), range(len(blocks) - 1, -1, -1)):
        for i in ends:
            if i in gone:
                continue
            if blocks[i][0] != "img" and (blocks[i][1] == "break" or not re.search(r"\w", blocks[i][2]) and len(blocks[i][2].strip()) < 4 and not re.search("[?!\u2026.]", blocks[i][2])):
                gone[i] = "break at the edge"
            else:
                break
    return [b for i, b in enumerate(blocks) if i not in gone], [[gone[i], blocks[i][2]] for i in sorted(gone)]


def _plain(blocks: list) -> None:
    """A look that covers nearly the whole chapter is the page's layout, not the author's stress."""
    text = [b for b in blocks if b[0] != "img"]
    size = sum(len(b[2]) for b in text)
    for style in "bi":
        if size and sum(z - a for b in text for a, z, s in b[3] if style in s) > 0.8 * size:
            for b in text:
                b[3] = [[a, z, s.replace(style, "")] for a, z, s in b[3] if s != style]
    heads = [b for b in text if b[0] == "h"]
    if len(heads) > max(10, 0.25 * len(text)):
        for b in heads:
            b[0] = "p"


class Blogspot(Source):
    site = "blogspot"
    whole_list = True
    keeps = frozenset({"italics", "pictures"})

    # -- the novel --
    def series(self, url: str, net: Net) -> Series:
        return self._series(_Link(url), url, _Asker(net))

    def posts(self, series: Series) -> FrozenSet[str]:
        return frozenset(r["sid"] for r in series.extra["rows"])

    def join(self, series: Series, url: str, net: Net) -> Series:
        stored = _Link(url)
        stored.pages += [p for p in _Link(series.url).pages if p not in stored.pages]
        return self._series(stored, url, series.extra["get"])

    def _series(self, link: _Link, url: str, get: Get) -> Series:
        if urlsplit(canonical(url)).hostname in _CLOSED:
            raise SourceError("this blog does not want its novels downloaded")
        if not link.pages:
            here = urlsplit(canonical(url)).hostname
            named = [n.title for n in NOVELS if n.page.startswith(f"{here}/")]
            raise SourceError("this is no novel's page. Open the page that lists the novel's chapters and paste its link"
                              + (f". Novels known there: {rule.listing(named, 20)}" if named else ""))
        find, lists, failed = _Finder(get), [], []
        for page in link.pages:
            if any(page in map(_post, c.pages) for c in lists):
                continue
            try:
                c = find.read(page) if link.id else self._pasted(find, page)
                c = c and find.accepted(c)
            except SourceError as e:
                if e.status is not None or not link.id:  # the blog did not answer: nothing may be concluded
                    raise
                failed.append((page, str(e)))
                continue
            if c is None:
                failed.append((page, "it is no longer there"))
            else:
                lists.append(c)
        if not lists:
            kind = Gone if all(why == "it is no longer there" for _page, why in failed) else SourceError
            raise kind(f"the novel's page: {failed[0][1]}")
        find.remarks += [f"A page of this novel could not be used ({_address(page)}): {why}" for page, why in failed]
        c = _joined(lists)
        pages = list(dict.fromkeys(p for x in c.pages if (p := _post(x))))
        if link.id:
            pages = [*link.pages, *(p for p in pages if p not in link.pages)]
        else:  # the page with the story's beginning, whichever of them was pasted
            first = next((r.to for r in c.posts), "")
            main = min((p for p in pages if first.split("/", 1)[-1] in (get(_address(p)) or "")), default=pages[0])
            if main != _post(c.url) and (other := rule.contents(get, _address(main), find.known)) and other.kind == "chapters" \
                    and {r.to for r in c.posts} <= {r.to for r in other.posts}:
                c = other
            pages = [main, *sorted(p for p in pages if p != main)]
        _mend(get, c, find.known, find.remarks)
        rows = _rows(c)
        if not rows:
            raise SourceError("none of the chapters on this page can be read")
        title, form = _title(c, pages[0])
        about = _about(get, c)
        blogs = list(dict.fromkeys(r["sid"].split("/")[0] for r in rows))
        group = " and ".join(b.removeprefix("www.").removesuffix(".blogspot.com") for b in blogs[:3])
        id_ = link.id or _id(pages[0])
        return Series(
            id=id_, title=title, url=_Link.of(id_, pages), form=form, authors=about["authors"], description=about["description"],
            tags=about["tags"], status=about["status"], cover=about["cover"], rows=rows_are(rows),
            editions=[Edition("", group, len(rows), ai=any(b in AI for b in blogs), first=rows[0]["label"], last=rows[-1]["label"])],
            extra={"rows": rows, "get": get, "titles": {_sid(r): t.title for r in c.posts if (t := find.known.get(r.to)) and t.title}},
            remarks=[*find.remarks, *_told(c)])

    @staticmethod
    def _pasted(find: _Finder, page: str) -> rule.Contents:
        """What a link leads to that someone pasted: the list itself, or a chapter with the list above it."""
        c = find.read(page)
        if c is None:
            raise Gone("there is no page at this address")
        if c.kind:
            return c
        try:
            return find.above(page)
        except SourceError as e:
            if e.status is None and c.reason != rule.A_CHAPTER:
                raise SourceError(f"{c.reason}. Paste the link of the page that lists the novel's chapters") from e
            raise

    def units(self, series: Series, edition: str, net: Net) -> List[dict]:
        return [dict(r) for r in series.extra["rows"]]

    # -- a chapter --
    def text(self, series: Series, row: dict, net: Net) -> Page:
        sid = row["sid"]
        # The list may have opened it. Only once from there: a text that was no good is asked for anew.
        had = series.extra["get"].had if "get" in series.extra else {}
        html = had.pop(_address(sid), None) or net.page(_address(sid))
        soup, body, posts, data = rule.page(lambda _url: html, _address(sid))
        if body is None or posts > 1:
            raise BadBody("this address has no post, or several")
        link = soup.select_one("link[rel=canonical]")
        ident = _post(str(link.get("href") or "")) if link else ""
        title = rule.page_title(soup, data)
        self._right(series, row, title)
        if body.select_one("input[type=password]"):
            raise Locked("the blog asks for a password")
        by_script = body.select_one("script, iframe") is not None
        links = frozenset(rule.plain(a.get_text()) for a in body.find_all("a", href=True))
        for a in body.select("img"):
            if _BADGE.search(str(a.get("src") or "")):
                a.decompose()
        blocks = markup.html_blocks(str(body), _DROP)
        prose = [b[2] for b in blocks if b[0] != "img"]
        if words(blocks) < 5 and len(prose) == len(blocks) or by_script and words(blocks) < 40:
            raise BadBody("its text is loaded by a script or stands in a frame, so it is not in the page" if by_script else "the post is empty")
        if why := rule.english(prose):
            raise BadBody(f"the post cannot be read as English: {why}")
        for b in blocks:
            if b[0] == "img":
                b[1] = _full(urljoin(_address(sid), b[1]))
        _plain(blocks)
        n = rule.place(row["label"])
        names = [title, row["label"], series.title, series.extra.get("titles", {}).get(sid, ""), *([f"Chapter {n.n}"] if n and not n.sub else [])]
        pictures = sum(b[0] == "img" for b in blocks)
        blocks, removed = _trim(blocks, links, frozenset(k for x in names if (k := rule.plain(x))))
        if pictures > 2 and words(blocks) < 12 and n and n.word == "chapter" and not rule.SPECIAL.search(row["label"]):
            raise BadBody("the chapter is only pictures, so this is probably a comic")
        if words(blocks) < 5 and all(b[0] != "img" for b in blocks):
            raise BadBody(f"the post has no text, only \"{' '.join(b[2] for b in blocks)}\"")
        return Page(blocks, ident=ident or sid, removed=removed)

    @staticmethod
    def _right(series: Series, row: dict, title: str) -> None:
        """The page is the post that the list meant. Its title was held against the list when the feed
        told it; one that has changed since, or that the feed did not tell, must not name another chapter."""
        known = series.extra.get("titles", {}).get(row["sid"])
        if known and rule.plain(known) in rule.plain(title):
            return
        there, here = rule.place(title), rule.place(row["label"])
        if there and here and "chapter" == there.word == here.word and there.n != here.n:
            raise BadBody(f"its link opens another chapter, \"{title}\"")
        story = [w for w in split_title(series.title)[0].split() if len(w) > 3]
        name = [w for w in split_title(title[:there.start])[0].split() if len(w) > 3] if there else []
        if there and len(name) > 2 and story and not set(name) & set(story):
            raise BadBody(f"its link opens a post of another novel, \"{title}\"")

    # -- search --
    def search(self, query: str, net: Net) -> List[Hit]:
        """By the titles of blogspot_index.py, and with `live` by those that the blogs have now: all
        of the query's words, in any order, the last one also begun."""
        return self._found(query, net)

    def same(self, a: str, b: str) -> bool:
        """A page in common: a link names every page of its novel, a search result the one it found."""
        return bool(set(_Link(a).pages) & set(_Link(b).pages))

    def again(self, name: str, net: Net) -> List[Hit]:
        return self._found(name, None)

    def _found(self, query: str, net: Optional[Net]) -> List[Hit]:
        """net None: without the blogs' present titles."""
        wanted = split_title(query)[0].split()

        def fits(name: str) -> bool:
            have = split_title(name)[0].split()
            return bool(wanted) and all(w in have for w in wanted[:-1]) and any(h.startswith(wanted[-1]) for h in have)

        def hit(page: str, title: str, form: str, others: Tuple[str, ...] = ()) -> Hit:
            return Hit(self.site, _Link.of(_id(page), [page]), title, form=form or UNKNOWN, alt_titles=list(others), ai=page.split("/")[0] in AI)
        hits = [hit(_post(f"https://{n.page}"), n.title, n.form, n.others) for n in NOVELS if any(map(fits, (n.title, *n.others)))]
        if net and self.live > 0 and wanted:
            # unhurried: `live` is its limit, and a blog cut short by the search's would count as one without an answer.
            for page, title in blogspot_live.found(net.unhurried().page, _post, fits, self.live):
                hits.append(hit(page, *_title(rule.Contents(_address(page), title), page)))
        return hits
