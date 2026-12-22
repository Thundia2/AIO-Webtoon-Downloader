"""The list of chapters of a novel on a Blogspot (Blogger) blog, read from its contents page.

A contents page is written by hand: links in some order, between a synopsis, pictures and links to
other places. Read by novels/sources/blogspot.py, the source; nothing here knows the app. The text
of a chapter is the source's work.

get(address) -> the text of the answer, or None when there is nothing at that address (404). Any
other trouble has to be an exception, and is not caught here, so that a blog that does not answer
never looks like one without chapters.

    contents(get, address)    Contents, with the pages behind its links. kind "chapters": `rows` is the
                              list, in reading order. Else it is refused, and `reason` is a sentence for
                              the user: "novels", an index of novels, or of chapters of several, `novels`
                              has the names found; "", neither. None: there is no such page, or no post in it
    names(posts)              what the app shows; never one name twice
    page, page_title          the post's own body, and its title, at any address of a blog
    place, volume, label ...  the one rule for where a name says that it stands
    english(text)             "" when a chapter's text can be read as English, else why not
    titles(get, posts)        {post: Post}; title None: the blog has no such post; a post that was
                              not asked for (LIMIT) is missing
    post(address, c.own)      a post's one name, "name.blogspot.com/2020/01/x.html", as in Row.to. A
                              blog on its own domain has that one, as its pages write it ("www.")

What is wrong with an accepted list, or not in it, is told by `wrong`, `same`, `left`, `trouble` and the
kinds of the rows; blogspot.py puts it into sentences.

`known` (of contents and titles) holds the titles from an earlier run; contents fills it.

THE METHOD. The contents page gives only the order, the volume, and what is not translated or stands
elsewhere. Name and number come from the post's own title, which the blog tells in its feeds; the
words around the link are the second witness. They name a chapter whose title has only a number, and
a number in which the two differ is told. In this order:
 1. page, lines    the post's body as lines of text and links
 2. titles         of every post in it, with an excerpt each, which shows another language
 3. shared         the novel's name: what the titles have in common in front of their numbers
 4. walk           lines to rows: post | gone (not on the blog) | untranslated | elsewhere | range
                   ("Chapters 51-63", a list on another page)
 5. several        posts of another novel, when the numbers do not go on where the last ended
 6. settle, single name and number from title and words; one row for one post
 7. arrange        the numbers must rise; a list with the newest on top is turned round
 8. judge          every reason to refuse
 9. levels, volumes, leads, follow    pages behind the links: volumes, novels, the rest of a list

WHEN IN DOUBT IT REFUSES: that costs the user a message, a wrong list ends up in a book. Every link
of an accepted page is a row, a second name of one, or in those fields. No rule is made for one blog.

Facts that cost something to get wrong:
- A blog on its own domain may answer only with "www.", and links to its old blogspot.com name are
  links to itself. The page (homepageUrl) and the feeds (a post's address) say where it lives.
- A theme may give the snippets in its boxes the class of a post's body. The page says which post it
  shows (pageType, postId, pageId). A page without a title has the blog's name in og:title.
- The feeds give at most 150 rows, fewer when the posts are long, and their "next" address skips the
  rows that were cut off. But published-min/max, a label, and path=/2020/01/x.html work, for posts
  and static pages alike. A post's address has its month, so titles() asks for the months that it
  needs: 1 to 8 requests for nearly every novel. Whole volumes in a post come 4 to 11 an answer.
- A blog may show swapped letters through a font of its own; the text is garbage.
- A chapter's foreword links to other chapters. It is told from a list by its length (is_text).
"""
from __future__ import annotations

import difflib
import html as entities
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import NamedTuple
from urllib.parse import quote, urljoin, urlsplit

from bs4 import BeautifulSoup, NavigableString

LIMIT = 80     # requests for the titles of one page. Posts beyond that are named by the page alone, and told; see UNKNOWN
UNKNOWN = 0.5  # a list is refused when more than this share of its posts has no known title: the page's words are not enough
MISSES = 5     # single posts that are looked for in vain before the other missing ones count as gone, too

# ---------------------------------------------------------------- words

NUM = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen".split())}
ROMAN = "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX".split()
_N = r"(?:\d+|" + "|".join(list(NUM)[1:]) + r")"
_V = r"(?:\d+(?:\.\d+)?|" + "|".join(NUM) + r")"
VOL = re.compile(rf"(?:\b(?:volume|vol)\b\.?|\bv\.?(?=\s?\d))\s*({_V})(?!\w)", re.I)
VOLUME_LINE = re.compile(
    rf"^(?:volume|vol)\b\.?\s*{_V}(?!\w)\s*(?P<rest>$|[:/(\u2013\u2014-].*|(?:act|arc|part)\b.*)", re.I)
VOLUMES = re.compile(rf"{VOL.pattern}\s*(?:-|\u2013|\u2014|~|&|,|\+|and|to)\s*(?:v\w*\W*)?\d", re.I)  # "Volume 1-3"
CHAPTER = re.compile(rf"\b(?:chapters?|chap|ch|episodes?|ep)(?:\b|(?=\d))\W{{0,3}}({_N})(?!\w{{2}})", re.I)
SHAPE = re.compile(r"^\W*((?:(?:[^\W\d_]|')+\W+){0,2}?)(\d+)(?=[a-z]?(?:\W|$))", re.I)  # "Day 3", "7 - Title", "Side Story 2"
LAST = re.compile(r"[-\u2013\u2014:/|]\s*/?(\d{1,4})\W*$")  # "She is the Law - /001."
SUB = re.compile(  # 7.1, 7a, 7 part 1, 7-1; not "Chapter 7 A Doctor in the Rain"
    r"^(?:\.(\d+)|([a-h])\b|\s([a-h])\b(?!\s+[a-z])|\W*(?:part|pt)\W{0,2}(\d+|[a-h]\b)|\s*[(\u2013\u2014-]\s*(\d+)\b)", re.I)
PIECE = re.compile(  # the same at the end of a name
    r"\b(?:[Pp]art|PART|[Pp]t)(?:\b\W{0,2}(\w+)|(\d+))|\((\d+)\)|\b([Ff]irst|[Ss]econd) half|\s(\d+|[A-H])\W*$")
BOTH = re.compile(r"\b(?:chapters?|chap|ch)\W{0,3}(\d+)\s*(?:&|and|,|-|~)\s*(?:ch\w*\W*)?(\d+)", re.I)  # two chapters in one post
SPECIAL = re.compile(
    r"\b(?:prolog(?:ue|o)?|epilog(?:ue|o)?|interludes?|intermissions?|afterwords?|foreword|preface|extras?|side (?:story|stories)|"
    r"short stor(?:y|ies)|ss(?=\W|\d|$)|bonus|specials?(?! thanks)|illustrations?|colou?r pages?|character (?:introductions?|profiles?|list)|"
    r"final chapter|appendix|postscript|teaser|sidetrack)\b", re.I)
OPENING = re.compile(r"\b(?:prolog|preface|foreword|illustration|colou?r page|teaser)", re.I)  # may stand in front of the first number
CONTENTS = re.compile(r"^\W*(?:table of )?contents?(?:\W*toc)?\W*$|^\W*chapters?(?:\s*list)?\W*$", re.I)
LIST_WORD = re.compile(r"\b(?:contents?|toc|list|index|chapters)\b", re.I)
SHORT = re.compile(  # "V1C3", "c12", "C7P1", "CH 2 P 1" in a title
    r"\b[Vv](?:ol\.?)?\s?(\d+)\s?[Cc](?:h\.?)?\s?(\d+)|\b[Cc](\d+)\b|\b(?:[Cc][Hh]?\.?)\s?(\d+)\s?[Pp](?:art|t)?\s?(\d+)\b")
SECTION = re.compile(  # a heading inside one novel
    r"\b(?:arc|part|book|season|act|volume|extras?|side|special|stor(?:y|ies)|bonus)\b", re.I)
ANEW = re.compile(  # a heading inside one novel under which the chapters may count from 1 again; "My Love Story" is a novel's name
    r"\barc\b|\b(?:part|book|season|act|volume)\W{0,3}(?:\d|[ivx]+\b|" + "|".join(list(NUM)[1:]) + r")|\b(?:first|second|third|fourth|fifth|last|final)\s+"
    r"(?:part|book|season|act|volume|half)\b|^\W*(?:extras?|specials?|bonus)\b|\b(?:side|short|extra|bonus|special)\s+(?:stor(?:y|ies)|chapters?|episodes?)\b", re.I)
PART = re.compile(r"^\W*parts?\W{0,2}\d", re.I)
PREQUEL = re.compile(r"^\W*prequel\b", re.I)
PART_OF = re.compile(r"^\W*(?:introduction|intro|end|ending)\W*$|" + PART.pattern, re.I)  # beside "Part 1" under a chapter's line
BARE = re.compile(r"^\W*\d{1,4}(?:\.\d+)?\W*$")
NAV = re.compile(
    r"^\W*(?:previous|next|prev|main page|table of contents?|toc|index|home|back|contents?)\b|^\W*main\W*$", re.I)
RANGE = re.compile(
    r"^\W*(?:chapters?|ch\.?)\s*(\d+)\s*(?:-|\u2013|\u2014|~|to|until|till)\s*(?:chapters?\s*)?(\d+|onwards?|latest|end)", re.I)
TOKEN = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")
NOTE = re.compile(r"\s*[(\[]\s*([^()\[\]\d]{1,40}?)\s*[)\]]\W*$")  # "(edited)" at a name's end
MACHINE = re.compile(r"\b(?:mtl|machine|ai)\b", re.I)  # the one note that stays in every name
# A plugin's accordion that never got to its script: [item title="Volume 1"]. The title is a line.
SHORTCODE = re.compile(r"\[/?(?:accordion|item|tabs?|toggle|spoiler)\b(?:\s+title=\W?([^\]\"\u201d]*))?[^\]]*\]", re.I)
MOVED = re.compile(r"\b(?:migrated|moved|relocated) to\b", re.I)  # with MOVED_WORDS: all that is left of a post
MOVED_WORDS = 40
PICTURE = re.compile(r"\.(?:jpe?g|png|gif|webp)$", re.I)
_PAGE = re.compile(
    r"\b(?:table of contents?|contents?(?: page)?|toc|english|web novel|light novel|chapters?(?: list)?|wn|ln)\b", re.I)


class Place(NamedTuple):
    """Where a name says that it stands: ("chapter", 7, "2", start, end) for "Chapter 7 Part 2".
    start, end: where that is in the name."""
    word: str
    n: int
    sub: str
    start: int
    end: int


def plain(t: str) -> str:
    return re.sub(r"[\W_]+", "", t.lower())


def words(t: str) -> list:
    return [re.sub("['\u2019]", "", x).lower() for x in TOKEN.findall(t)]


def tidy(t: str) -> str:
    """Without what led on to something that is not part of the name: "Chapter 4:", "Face the Truth (".
    A sign that belongs to a word stays: "-Avengers-"."""
    return re.sub(r"(?:[\s:,(\[]|\s[-|\u2013\u2014]+$)+$", "", re.sub(r"^\.(?!\.)", "", t.strip(" #\u00bb")))


def many(n: int, what: str) -> str:
    return f"{n} {what}{'s' * (n != 1)}"


def place(t: str) -> Place | None:
    """None when the name has no number where chapters have theirs."""
    m, word, g = CHAPTER.search(t), "chapter", 1
    if not m and (m := SHAPE.match(t)):
        word, g = " ".join(words(m[1])), 2
        if re.search(r"\b(?:volumes?|vol|v|book|page|the|a)\b", word) or (
                not word and not re.match(r"^\W*\d+[a-z]?(?:\s*(?:[.:)\u2013\u2014-]|of\b)|\W*$)", t, re.I)):
            m = None
    if not m and not re.match(r"^\W*\d", t) and (m := LAST.search(t)):
        word, g = "", 1
    if not m:
        return None
    near = SUB.match(t[m.end(g):])
    far = near or PIECE.search(t[m.end(g):])
    sub = next((x.lower() for x in far.groups() if x), "") if far else ""
    sub = str(ord(sub) - 96) if re.fullmatch("[a-h]", sub) else {"first": "1", "second": "2"}.get(sub, sub.lstrip("0"))
    n = NUM[m[g].lower()] if m[g].lower() in NUM else int(m[g])
    end = m.end(g) + (near.end() if near else 0)
    if near and near[0].lstrip(" ")[:1] in ("-", "\u2013") and (more := re.match(r"\W{0,3}(?:part|pt)\W{0,2}(\d+)\b", t[end:], re.I)):
        sub, end = f"{sub}.{more[1]}", end + more.end()  # "2-1 Part 2"
    return Place(word, n, sub, m.start(), end)


def volume(t: str) -> str:
    m = VOL.search(t)
    return f"Volume {NUM.get(m[1].lower(), m[1].lstrip('0') or '0')}" if m else ""


def own_volume(t: str) -> str:
    """The volume at the start of a title without the novel's name; "Manga V2 Special" is no chapter of volume 2."""
    m = VOL.search(t)
    return volume(t) if m and not words(t[:m.start()]) else ""


def volume_line(t: str) -> str:
    """The volume that a line is the heading of: "Volume 3", "Vol. 3: Contact", "III"."""
    if t.strip(" .:") in ROMAN:
        return f"Volume {ROMAN.index(t.strip(' .:')) + 1}"
    return volume(t) if VOLUME_LINE.match(t) and not CHAPTER.search(t) else ""


# ---------------------------------------------------------------- addresses

def parts(u: str):
    try:
        return urlsplit(u)
    except ValueError:  # "http://[broken"
        return urlsplit("")


def host(u: str) -> str:
    return (parts(u).hostname or "").lower().removeprefix("www.").strip(".")


def blog(u: str) -> str:
    """"name.blogspot.com" for every country's address of a blog; "" for another site."""
    m = re.fullmatch(r"([\w-]+)\.blogspot\.(?:com?\.)?[a-z]{2,3}", host(u))
    return f"{m[1]}.blogspot.com" if m else ""


def post(u: str, own: dict | None = None) -> str:
    """One name for a post, whatever its link looks like: "name.blogspot.com/2020/01/x.html"; "" when it is no post.
    own: Contents.own, {another name of the blog: its own domain}."""
    b = blog(u)
    b = (own or {}).get(b or host(u), b)
    m = re.fullmatch(r"/(?:\d{4}/\d\d|p)/[^/]+", parts(u).path) if b else None
    return b + re.sub(r"\.htm$", ".html", m[0]) if m else ""  # Blogger has no ".htm": the author lost a letter


def address(a, base: str) -> str:
    try:
        return urljoin(base, a["href"].strip()) if a.get("href") else ""
    except ValueError:
        return a["href"]


# ---------------------------------------------------------------- 2. the titles

class Post(NamedTuple):
    title: str | None  # None: the blog has no such post
    text: str = ""     # how it begins
    url: str = ""      # its address, as the blog gives it


def _entry(e: dict) -> tuple:
    """(path, Post, when, labels) of a feed's row."""
    u = next((x["href"] for x in e.get("link", []) if x.get("rel") == "alternate"), "")
    title = " ".join(entities.unescape(e["title"].get("$t", "")).split())
    text = re.sub(r"<[^>]+>", " ", e.get("summary", {}).get("$t", ""))
    when = datetime.fromisoformat(e["published"]["$t"].replace("Z", "+00:00")).astimezone(timezone.utc)
    return parts(u).path, Post(title, text, u), when.replace(tzinfo=None, microsecond=0), {x["term"] for x in e.get("category", [])}


def titles(get, posts, known: dict | None = None) -> dict:
    """{post: Post} for the posts, named as post() does, of one or more blogs."""
    found, left = {k: known[k] for k in posts if k in (known or {})}, LIMIT

    def ask(b, kind, label="", **more):
        """(the rows of _entry, with the post's name for its path; how many there are), (None, 0) for a 404."""
        nonlocal left
        left -= 1
        text = get(f"https://{b}/feeds/{kind}/summary" + (f"/-/{quote(label, safe='')}" if label else "") + "?alt=json&redirect=false"
                   + "".join(f"&{k.replace('_', '-')}={quote(str(v), safe=':/')}" for k, v in more.items()))
        if text is None:
            return None, 0
        feed = json.loads(text)["feed"]
        rows = [(b + path, *rest) for path, *rest in map(_entry, feed.get("entry", []))]
        return rows, int(feed.get("openSearch$totalResults", {}).get("$t", len(rows)))

    def month(k):
        m = re.search(r"/(\d{4})/(\d\d)/", k)
        return datetime(int(m[1]), min(max(int(m[2]), 1), 12), 1)

    def by_months(b, kind, want):
        """Fills `found`, the newest first. True when every post that the feed has must have been seen; None when the
        blog has no feed."""
        day, stamp = timedelta(days=1), "%Y-%m-%dT%H:%M:%SZ"
        label, top, passed = "", None, set()
        while left > 0 and len(todo := want - set(found) - passed) > 3:
            window = {"max_results": 150, "orderby": "published"}
            if kind == "posts":
                # A day more on both sides: the address has the month of the blog's own time.
                until = (max(map(month, todo)) + 32 * day).replace(day=1) + day
                window["published_min"] = (min(map(month, todo)) - day).strftime(stamp)
                window["published_max"] = (min(until, top) if top else until).strftime(stamp)
            elif top:
                window["published_max"] = top.strftime(stamp)
            rows, total = ask(b, kind, label, **window)
            if rows is None:
                return None
            mine = [r for r in rows if r[0] in todo]
            found.update({r[0]: r[1] for r in mine})
            missing = len(want - set(found))
            if not rows or total <= len(rows):
                if not label:
                    return True
                if missing < 9:
                    return False
                label, top, passed = "", None, set()  # the label is not on all of them
                continue
            oldest = min(r[2] for r in rows)
            if top and oldest >= top or (total - len(rows)) / len(rows) > missing:  # asking for each is cheaper
                return False
            top = oldest
            passed |= {k for k in want if kind == "posts" and month(k) > top}
            if not label and 4 < len(mine) < 0.7 * len(rows):  # other novels fill the answer: go on by the label that ours share
                good = [x for x, n in Counter(x for r in mine for x in r[3]).items() if n >= 0.9 * len(mine)]
                label = min(good, key=lambda x: sum(x in r[3] for r in rows), default="")
                label = label if sum(label in r[3] for r in rows) < 0.8 * len(rows) else ""
        return False

    groups: dict = {}
    for k in posts:
        if k not in found:
            b, path = k.split("/", 1)
            groups.setdefault((b, "pages" if path.startswith("p/") else "posts"), set()).add(k)
    for (b, kind), want in groups.items():
        seen_all = by_months(b, kind, want)
        misses = hits = 0
        for k in sorted(want - set(found)) if seen_all is not None else ():
            if seen_all and misses >= MISSES and not hits:  # a hit: posts here were dated anew, their addresses have another month
                found[k] = Post(None)
            elif left > 0:
                rows = ask(b, kind, path="/" + k.split("/", 1)[1])[0] or []
                found[k] = next((r[1] for r in rows if r[0] == k), Post(None))
                misses, hits = misses + (found[k].title is None), hits + (found[k].title is not None)
    return {k: found[k] for k in posts if k in found}  # in the page's order: what is counted alike, the first one decides


# ---------------------------------------------------------------- the language

ENGLISH = set(
    "the and of to is with for that was his her you my this not from it at on are be who what by when if all she he they your have "
    "has will an i we but as had him me so there were their would could".split())
# Small words that neither English nor romanised Japanese, Chinese or Korean names use much, and the words of a list.
FOREIGN = {n: set(w.split()) for n, w in (
    ("Indonesian or Malay", "yang dan dengan untuk ini itu dari tidak adalah pada dalam akan sudah juga karena seorang aku kalau "
                            "bab jilid bagian ilustrasi"),
    ("Spanish", "el los las una que por para del pero como su es y cap\u00edtulo cap\u00edtulos pr\u00f3logo ep\u00edlogo volumen"),
    ("Portuguese", "os uma que n\u00e3o com para dos em mas seu voc\u00ea cap\u00edtulo cap\u00edtulos pr\u00f3logo ep\u00edlogo"),
    ("Italian", "il che della gli nel una per sono con capitoli"),
    ("French", "le les des une est et dans pour qui pas sur du chapitre chapitres"),
    ("German", "der das und ist nicht mit ein eine sie von auf kapitel"),
    ("Turkish", "ve bir bu i\u00e7in ile olarak \u00e7ok b\u00f6l\u00fcm cilt"),
    ("Vietnamese", "c\u1ee7a v\u00e0 l\u00e0 kh\u00f4ng m\u1ed9t ng\u01b0\u1eddi ch\u01b0\u01a1ng t\u1eadp quy\u1ec3n"),
    ("Polish", "si\u0119 nie jest z w rozdzia\u0142"),
    ("Filipino", "ang mga ng sa kabanata"),
    ("Dutch", "het een van niet en hoofdstuk"),
    ("Romanian", "\u0219i este din pentru capitolul"))}
LANGUAGE = re.compile(
    r"\b(?:bahasa(?: indonesia| melayu)?|espa\u00f1ol|spanish|portugu[e\u00ea]s|portuguese|pt-?br|italiano|italian|fran\u00e7ais|"
    r"french|deutsch|german|t\u00fcrk\u00e7e|turkish|ti\u1ebfng vi\u1ec7t|vietnamese|indonesian?|russian)\b", re.I)
NOT_LATIN, FEW = "it is not in Latin letters", "it has almost no English words"
SWAPPED = FEW + "; perhaps its letters are swapped and only the page's own font shows them right"


def english(text, least: int = 30) -> str:
    """"" when the text can be read as English, else why not. Takes plain text or a list of blocks of it; says nothing
    about fewer than `least` words. For prose: a list of names has few English words, too (FEW)."""
    text = text if isinstance(text, str) else "\n".join(str(x) for x in text)
    letters = [x for x in text if x.isalpha()]
    if len(letters) > 20 and sum(ord(x) > 0x36F and not 0x1E00 <= ord(x) < 0x2000 for x in letters) * 2 > len(letters):
        return NOT_LATIN
    w = re.findall(r"[^\W\d_]+", text.lower())
    if len(w) < least:
        return ""
    ours = sum(x in ENGLISH for x in w)
    language, theirs = max(((n, sum(x in s for x in w)) for n, s in FOREIGN.items()), key=lambda x: x[1])
    if theirs > ours and theirs > max(2, 0.05 * len(w)):
        return f"it is in {language}"
    if ours >= 0.15 * len(w):
        return ""
    # Where every letter stands for another one, a quarter of the words have no vowel; no list of names comes near.
    long = [x for x in w if len(x) > 2]
    return SWAPPED if sum(x.isascii() and not re.search(r"[aeiouy]", x) for x in long) > 0.15 * len(long) else FEW


# ---------------------------------------------------------------- what is read

@dataclass
class Row:
    words: str               # what the page says
    to: str = ""             # post(); "" without one
    url: str = ""
    vol: str = ""            # "Volume 3"
    section: str = ""
    kind: str = "post"       # post | gone | untranslated | elsewhere | range
    title: str = ""          # what the post's title says, without the novel's name and the volume
    said: str = ""           # the volume in the post's title
    after: str = ""          # the volume that a picture or a plain line in front of this row may have ended, or not
    name: str = ""
    at: Place | None = None  # the number that counts
    slip: bool = False       # the post's title has another number than the page, and the title counts
    odd: bool = False        # nothing says that it is a chapter: told
    under: int = 0           # which of the page's headings it stands under, counted from the top

    @property
    def number(self) -> int | None:
        """The chapter's number; None for "Side Story 2" and for a name without one."""
        return self.at.n if self.at and self.at.word in ("chapter", "") else None


@dataclass
class Contents:
    url: str
    title: str = ""                              # the page's; "" when it has none
    kind: str = ""                               # chapters | novels | ""; volumes, until those were read
    reason: str = ""
    novels: list = field(default_factory=list)   # names, when the page lists several
    mixed: bool = False                          # their chapters stand on this very page, so there is no other one to open
    novel: str = ""                              # the name or short name in front of the posts' titles, in small letters
    form: str = ""                               # web | light | "", when the page says it
    rows: list = field(default_factory=list)
    left: list = field(default_factory=list)     # (words, why it is no row)
    wrong: list = field(default_factory=list)    # (words, what is wrong): page and post contradict each other
    same: list = field(default_factory=list)     # (words, volume, Row): a second name of that row's post, in this volume
    trouble: list = field(default_factory=list)  # what is missing from an accepted list, or odd in it
    refuse: list = field(default_factory=list)   # reasons found before judge()
    links: dict = field(default_factory=dict)    # {post: its words}, every link to a post
    original: set = field(default_factory=set)   # runs of Japanese or Chinese letters in the head: the original title is one
    pages: list = field(default_factory=list)    # contents pages that were read
    length: int = 0                              # words of the page
    unasked: int = 0                             # posts whose titles are not known, see LIMIT
    own: dict = field(default_factory=dict)      # for post(): the names of a blog that has a domain of its own

    @property
    def posts(self) -> list:
        return [r for r in self.rows if r.kind == "post"]

    def key(self, u: str) -> str:
        return post(u, self.own)

    def take(self, other: "Contents") -> None:
        """What another page of the novel tells beside its rows."""
        for mine, theirs in ((self.wrong, other.wrong), (self.same, other.same), (self.left, other.left), (self.trouble, other.trouble),
                             (self.pages, other.pages)):
            mine += [x for x in theirs if x not in mine]
        self.unasked += other.unasked


# ---------------------------------------------------------------- 1. the page as lines

BLOCKS = set("p div li h1 h2 h3 h4 h5 h6 br tr ul ol table blockquote hr td th details summary dl dt dd center section".split())


BOX = re.compile(r"^(?:Popular|Featured)Post")  # the theme's boxes with other posts


def page(get, url: str) -> tuple:
    """(soup, the body of the post at this address, how many posts the page shows, what Blogger tells the page's own
    scripts about it); (None, None, 0, {}) without a body."""
    text = get(url)
    d = BeautifulSoup(text, "lxml") if text else None
    found: list = []
    for css in (".post-body", "[id^=post-body-]", "[itemprop~=articleBody]", ".entry-content", ".post-entry", ".post") if d else ():
        every = d.select(css)
        if found := [b for b in every if not any(p is e for p in b.parents for e in every)
                     and not str(b.get("id") or "").startswith("post-snippet-") and not b.find_parent(class_=BOX)]:
            break
    if not found:
        return None, None, 0, {}
    data = re.findall(r"'(pageType|postId|pageId|pageName|homepageUrl)': '([^']*)'", text)
    data = dict(reversed(data))  # each as it stands first
    shown = data.get("postId" if data.get("pageType") == "item" else "pageId")
    mine = [b for b in found if shown and b.get("id") == f"post-body-{shown}"]
    return d, (mine or found)[0], 1 if mine else len(found), data


def glued(a: str, b: str) -> bool:
    """Does a tag cut through a word or a number between these two texts, as in "<b>C</b>hapter 11<i>8</i>"?"""
    return bool(a and b and (a[-1].isalpha() and b[0].islower() or a[-1].isdigit() and b[0].isdigit()))


def said(node) -> str:
    """All text of a tag in one line."""
    out, new_line = "", False
    for x in node.descendants:
        if type(x) is NavigableString and x:
            out += ("" if not new_line and glued(out, x) else " ") + x
            new_line = False
        elif getattr(x, "name", None) in BLOCKS:
            new_line = True
    return " ".join(out.split())


def lines(body, base: str, key, numbers: dict, refuse: list) -> list:
    """The body as a person reads it: lists of [text, address or ""]; a picture is ["<img>", ""]. A table in no order
    adds to `refuse`."""
    out, before = [[]], ""

    def text_in(c, href):
        nonlocal before
        for n, t in enumerate(" ".join((x or "").split()) for x in SHORTCODE.split(c)):
            if n:
                out.append([])
            if not t:
                continue
            line = out[-1]
            if line and line[-1][1] == href and line[-1][0] != "<img>" and glued(before, c):
                line[-1][0] += t
            else:
                line.append([t, href])
        before = str(c) or before

    def walk(node, href):
        for c in node.children:
            if isinstance(c, NavigableString):
                if type(c) is NavigableString:  # not a comment
                    text_in(c, href)
                continue
            if c.name in ("script", "style"):
                continue
            if c.name in BLOCKS:
                out.append([])
            if c.name == "img":
                out[-1].append(["<img>", ""])
            to = address(c, base) or href if c.name == "a" else href
            cells = grid(c) if c.name == "table" else []
            how = table_order(cells, base, key, numbers)
            if how == "doubt":
                refuse.append("the chapters stand in a table, and neither its rows nor its columns give them in order")
            if how == "columns":
                for *_at, cell in sorted(cells, key=lambda x: x[:3]):
                    out.append([])
                    walk(cell, to)
            else:
                walk(c, to)
            if c.name in BLOCKS:
                out.append([])
    walk(body, "")
    return [x for x in out if x]


def grid(t) -> list:
    """The table's cells as (band, column, row, cell); a heading across the whole table begins a new band.
    [] when it has one column, or tables inside."""
    rows = [r for r in t.find_all("tr") if r.find_parent("table") is t]
    if t.find("table") or not any(len(r.find_all(["td", "th"], recursive=False)) > 1 for r in rows):
        return []
    out, taken, band = [], set(), 0
    for n, r in enumerate(rows):
        cells = r.find_all(["td", "th"], recursive=False)
        full = [c for c in cells if said(c) or c.find(["a", "img"])]
        if len(full) == 1 and said(full[0]) and not full[0].find("a", href=True) and (len(cells) == 1 or SECTION.search(said(full[0]))):
            out.append((band + 1, 0, n, full[0]))  # an empty cell beside "Part 2" does not make it a chapter's neighbour
            band += 2
            continue
        at = 0
        for c in cells:
            while (n, at) in taken:
                at += 1
            down, across = [int(c.get(k)) if str(c.get(k) or "").isdigit() else 1 for k in ("rowspan", "colspan")]
            taken |= {(n + i, at + j) for i in range(min(down, 500)) for j in range(min(across, 50))}
            out.append((band, at, n, c))
            at += max(across, 1)
    return out


def table_order(cells: list, base: str, key, numbers: dict) -> str:
    """rows | columns | doubt, by the numbers of the posts."""
    posts = {id(c): [k for a in c.find_all("a", href=True) if (k := key(address(a, base)))] for *_at, c in cells}
    if sum(map(len, posts.values())) < 3:
        return "rows"
    heads = Counter((b, r) for b, _col, r, c in cells if volume_line(said(c)) and not posts[id(c)])
    if max(heads.values(), default=0) > 1:
        return "columns"  # "Volume 1 | Volume 2" over their chapters

    def jumps(order):
        seq = [numbers[k] for *_at, c in sorted(cells, key=order) for k in dict.fromkeys(posts[id(c)]) if k in numbers]
        return back(seq), len(seq)
    (by_rows, n), (by_columns, _n) = jumps(lambda x: (x[0], x[2], x[1])), jumps(lambda x: x[:3])
    if not by_rows:
        return "rows"
    return "columns" if by_columns * 4 <= by_rows else "rows" if by_rows <= max(1, 0.05 * n) else "doubt"


def back(seq: list) -> int:
    """How often a run of (number, sub) goes back or stands still. Back to 0 or 1 is a new run."""
    return sum(b < a and b > 1 or a == b and (s == t or s.isdigit() and t.isdigit() and int(t) < int(s))
               for (a, s), (b, t) in zip(seq, seq[1:]))


class Line(NamedTuple):
    text: str
    links: list    # (words, address); neighbours with one target are one link
    picture: bool  # and nothing else
    prose: bool    # a sentence with links in it: "I will add links soon. Click here for some spoilers."


def opens(t: str) -> bool:
    """Does a line begin as a chapter's does, "Chapter 9 ...", "Intermission ..."?"""
    p, m = place(t), SPECIAL.search(t)
    return bool(p and p.start < 3 or m and m.start() < 3)


def pieces(line: list, key) -> Line:
    out: list = []
    for t, h in line:
        if t == "<img>":
            continue
        if h and out and out[-1][1] and (out[-1][1] == h or key(h) and key(h) == key(out[-1][1])):
            out[-1][0] += " " + t
        else:
            out.append([t, h])
    text, links = " ".join(t for t, _h in out), [x for x in out if x[1]]
    prose = bool(links) and sum(len(words(t)) for t, h in out if not h) >= 12 and not opens(text) and not volume_line(text)
    lead = " ".join(t for t, _h in out[:next((n for n, x in enumerate(out) if x[1]), 0)])
    if len(links) == 1 and len(text) < 160 and not prose and (not lead or place(lead) and not place(links[0][0])):
        links = [[text, links[0][1]]]  # "Chapter 7: " in front of the link, or the title behind it
    elif lead and len(lead) < 90 and (place(lead) or SPECIAL.search(lead)) and not volume_line(lead) and all(PART.match(t) for t, _h in links):
        links = [[f"{tidy(lead)} {t}", h] for t, h in links]  # "Chapter 2: The Title  Part 1 | Part 2"
    return Line(text, [(t.strip(), h) for t, h in links], not out, prose)


def columns(L: list, key, numbers: dict) -> list:
    """Columns made with spaces, "Chapter 1      Chapter 31" over "Chapter 2      Chapter 32", as one column after the
    other. Only where the numbers of the posts prove it; every other line stays where it is."""
    def only_links(x):
        return bool(x.links) and not x.prose and plain(x.text) == plain("".join(t for t, _h in x.links))
    out, i = [], 0
    while i < len(L):
        n = i
        while n < len(L) and (L[n].picture or only_links(L[n])):
            n += 1
        block = [x for x in L[i:n] if not x.picture]
        if sum(len(x.links) > 1 for x in block) > 2:
            by_rows = [link for x in block for link in x.links]
            by_columns = [x.links[c] for c in range(max(len(x.links) for x in block)) for x in block if c < len(x.links)]
            a, b = (back([numbers[k] for k in dict.fromkeys(key(h) for _t, h in order) if k in numbers]) for order in (by_rows, by_columns))
            if a > 1 and b * 4 <= a:
                out += [Line(t, [(t, h)], False, False) for t, h in by_columns]
                i = n
                continue
        out += L[i:max(n, i + 1)]
        i = max(n, i + 1)
    return out


# ---------------------------------------------------------------- 3. the novel's name in the titles

def cuts(t: str) -> set:
    """Where the novel's name may end in a title: in front of every word that names a volume or a chapter, and behind a
    sign when a number follows soon ("... Ten Days - Day 1"). Only without those: in front of the first number ("TISHW 26")."""
    at = {m.start() for x in (VOL, CHAPTER, SPECIAL) for m in x.finditer(t)} | ({0} if re.match(r"^\W*\d+\W", t) else set())
    at |= {m.end() for m in re.finditer(r"(?:(?<!\d)-|-(?!\d)|[\u2013\u2014:|\]\u00bb,])\s*", t) if SHAPE.match(t[m.end():])}  # not in "1-2"
    if v := VOL.search(t):  # "ID Volume 1 Chapter 3": the volume is no part of the name
        at = {n for n in at if n <= v.start() or not words(t[:v.start()]) and words(t[v.end():n])}
    if not at and (m := re.search(r"(?<=\w)\W+/?\d+(?!\w{2})", t)):
        at = {m.start()}
    return at


def shared(real: dict) -> tuple:
    """({post: the name in front of its number}, the name that most of them have). "" is a name, too: "Chapter 4: Sanc Adiet"."""
    options = {k: {" ".join(words(t[:n])) for n in cuts(t)} for k, t in real.items()}
    count = Counter(x for v in options.values() for x in v)
    best = {k: max(v, key=lambda x: (count[x], len(x))) for k, v in options.items() if v}
    most = Counter(best.values()).most_common(1)
    return best, most[0][0] if most and (most[0][1] > 1 or len(real) == 1) else ""


def without(t: str, name: str) -> str:
    """The title without the novel's name at its start."""
    n = len(name.split())
    return t[list(TOKEN.finditer(t))[n - 1].end():] if n and words(t)[:n] == name.split() else t


def ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def alike(a: str, b: str) -> bool:
    """Are these two names of one novel? The same beginning, nearly the same letters, or the first letters of the other's words."""
    if not a or not b or f"{a} ".startswith(f"{b} ") or f"{b} ".startswith(f"{a} ") or ratio(a, b) >= 0.75:
        return True
    a, b = sorted((a, b), key=len)
    first = iter("".join(x[0] for x in b.split()))
    return " " not in a and len(a) > 2 and " " in b and all(x in first for x in a)


def core(t: str) -> str:
    """A page's title in plain words, "Table of Contents" and the like aside."""
    return " ".join(words(_PAGE.sub(" ", t)))


# ---------------------------------------------------------------- 4. the rows

UNLISTED = "leads to a post that is not in the list: "  # in Contents.left, with the post behind it
NOT_SURE = "nothing says that it is a chapter"
A_CHAPTER = "this looks like a chapter, not like a list of chapters"
NO_LIST = "no list of chapters was found"


def is_text(length: int, rows: int, least: int) -> bool:
    """Is a page of so many words a text with a few links in it? No list that was met has 50 words a row, its synopsis
    included; `least` words are free."""
    return length > least + 100 * rows


def read(get, url: str, known: dict) -> Contents | None:
    """One page, by itself."""
    d, body, bodies, data = page(get, url)
    if body is None:
        return None
    text = said(body)
    c = Contents(url, page_title(d, data), pages=[url], length=len(text.split()))
    home = data.get("homepageUrl") or url
    if not blog(home):
        c.own = {x: parts(home).netloc for x in (host(home), blog(url)) if x}
    c.original = set(re.findall(r"[\u3040-\u30ff\u3400-\u9fff\u30fc\u3001]{5,}", text[:3000]))
    c.form = m[1].lower() if (m := re.search(r"\btype\s*:\s*(web|light)\b", text, re.I)) else ""
    every = [(address(a, url), said(a)) for a in body.find_all("a", href=True)]
    for u, t in every:
        if (k := c.key(u)) and k != c.key(url):
            c.links[k] = c.links.get(k) or t
    a_chapter = CHAPTER.search(c.title) and not RANGE.search(c.title) and not LIST_WORD.search(c.title)
    if bodies > 1:
        c.reason = "this address shows several posts, not one contents page"
    elif a_chapter or is_text(c.length, sum(bool(t) for _u, t in every), 800):
        c.reason = A_CHAPTER
    elif why := other_language(c, text):
        c.reason = f"the list is not in English: {why}"
    if c.reason:
        return c  # before any title is asked for
    found = titles(get, list(c.links), known)
    known.update(found)
    found = one_name(c, found)
    known.update(found)
    real = {k: SHORT.sub(lambda m: f"Volume {m[1]} Chapter {m[2]}" if m[1] else f"Chapter {m[3]}" if m[3] else f"Chapter {m[4]} Part {m[5]}", p.title)
            for k, p in found.items() if p.title}
    name_of, c.novel = shared(real)

    def same(a, b):
        return b and ratio(core(a), core(b)) > 0.9
    # "Dethmarch 4 Intermission 1": the number is the chapter's, not the name's, unless chapters have that name, too
    with_chapters, short = {name_of[k] for k, t in real.items() if k in name_of and CHAPTER.search(t)}, {}
    for k, t in real.items():
        name = name_of.get(k, c.novel)
        if not same(name, c.novel) and not same(name, c.title) or c.novel.startswith(name) and without(t, c.novel) != t:
            name = c.novel
        rest = without(t, name)
        if name != c.novel and name not in with_chapters and (m := SPECIAL.search(rest)) and not words(rest[:m.start()]):
            name = re.sub(r" \d+$", "", name)
        short[k] = without(t, name)
    # Of chapters only: how a contents page begins is a list of names. With "{" it is the page's style sheet.
    prose = " ".join(found[k].text for k, t in short.items() if (place(t) or SPECIAL.search(t)) and "{" not in found[k].text)
    if why := english(prose, 150):
        c.reason = f"the posts are not in English: {why}"
        return c
    sizes = [len(re.sub(r"&\w+;|end of chapter|(?:to be )?continued?", " ", found[k].text, flags=re.I).split()) for k, t in short.items() if CHAPTER.search(t)]
    if len(sizes) > 4 and any(sizes) and sum(n < 12 for n in sizes) > 0.9 * len(sizes):
        c.reason = "the posts have almost no text, so this is probably a comic"
        return c
    numbers = {k: (p.n, p.sub) for k, t in (c.links | short).items() if (p := place(t) or place(c.links[k]))}
    L = [pieces(x, c.key) for x in lines(body, url, c.key, numbers, c.refuse)]
    walk(c, columns(L, c.key, numbers), found, short)
    several(c, name_of, real)
    settle(c)
    apart(c, name_of)
    single(c)
    account(c, body)
    arrange(c)
    judge(c, real)
    if not any(r.vol for r in c.rows) and len(VOL.findall(c.title)) == 1 and not VOLUMES.search(c.title):
        for r in c.rows:  # "Vol 11 Chapters": a page for one volume
            r.vol = volume(c.title)
    return c


def page_title(d, data: dict) -> str:
    if "pageName" in data:
        return " ".join(re.sub(r"\\(?:x([0-9a-f]{2})|u([0-9a-f]{4}))", lambda m: chr(int(m[1] or m[2], 16)), data["pageName"]).split())
    og = d.select_one("meta[property='og:title']")
    return " ".join(((og.get("content") if og else "") or (said(d.title) if d.title else "")).split())


def one_name(c: Contents, found: dict) -> dict:
    """On a domain of its own, a blog's feed tells which blogspot.com name is the same blog. Learns it into c.own, and puts
    c.links and `found` under the one name."""
    for k, p in found.items():
        if home := c.own.get(host(p.url)):
            c.own.setdefault(host(f"https://{k}"), home)
    links, c.links = c.links, {}
    for k, t in links.items():
        k = c.key(f"https://{k}")
        c.links[k] = c.links.get(k) or t
    return {c.key(f"https://{k}"): p for k, p in found.items()}


def other_language(c: Contents, text: str) -> str:
    """Why a list is not in English, "" when it is or when it has too few words to tell."""
    why = english(text, 4)
    if why and why not in (SWAPPED, FEW):  # names and "Chapter 7" alone have no small words either
        return why
    if (m := LANGUAGE.search(c.title)) and not re.search(r"\benglish\b", c.title, re.I) and (
            len(re.findall(r"\b(?:the|and|of|is)\b", text.lower())) < 10):
        return f"its title says {m[0]}"
    return ""


def own_number(title: str, t: str) -> str:
    """"Kino's Journey I": the page's own title and a number are a volume's heading."""
    n = t[len(title):].strip() if title and t.lower().startswith(title.lower()) else ""
    return f"Volume {ROMAN.index(n) + 1}" if n in ROMAN else f"Volume {n}" if n.isdigit() else ""


def letters(t: str) -> str:
    """plain(), and "Dragon and Tree" is "Dragon & Tree"."""
    return plain(" ".join(w for w in words(t) if w != "and"))


def carries(chap: str, post_title: str) -> bool:
    """Is a chapter's own name in a post's title: "Chapter 1: Longevity" in "Longevity - Part 1"?"""
    name = letters(behind(chap, place(chap)) or chap.split(":", 1)[-1])
    return len(name) > 3 and name in letters(post_title)


def one_chapter(a: str, b: str) -> bool:
    """Do two names have the same number, or the same word without one ("Prologue")?"""
    x, y, m, n = place(a), place(b), SPECIAL.search(a), SPECIAL.search(b)
    return bool(m and n and m[0].lower() == n[0].lower() or x and y and (x.n, x.sub) == (y.n, y.sub))


def walk(c: Contents, L: list, found: dict, title: dict) -> None:
    """Lines to rows. title: {post: its title without the novel's name}"""
    key = c.key
    mine = [[(t, h) for t, h in x.links if key(h) and key(h) != key(c.url)] for x in L]

    def at(t, h):
        return place(title.get(key(h), "")) or place(t)

    def numbered(t, h):
        return bool(at(t, h) or volume(title.get(key(h), "")) or volume_line(t))

    def special(t, h=""):
        """A name without a number that is a chapter all the same."""
        m = SPECIAL.search(t)
        in_line = m and (h or len(t) < 60 or m.start() < 3 and len(t) <= 90 and t[-1] != ".")
        return bool(in_line or SPECIAL.search(title.get(key(h), "")))

    def below(i):
        return next((mine[n] for n in range(i + 1, len(L)) if not L[n].picture), [])
    places = [at(*x) for k in mine for x in k]
    # "Chapter 1-6" beside "Chapter 1-2" is the sixth part of the first chapter, and no range
    spans = [m.groups() for k in mine for t, _h in k if (m := RANGE.match(t)) and m[2].isdigit()]
    in_two = any(int(b) <= int(a) for a, b in spans) or len({a for a, _b in spans}) < len(spans)
    # By the page's own words, too: "250 - Goodbye" opens "Chapter 250", and "251 - Alone" has no link yet.
    counted = {w for w, n in Counter(p.word for p in places if p).items() if n > 2} | {"chapter"}
    on_page = {w for w, n in Counter(p.word for p in [place(t) for k in mine for t, _h in k] if p).items() if n > 2} | counted

    def below_number(i):
        return any((p := at(*x)) and p.word == "chapter" for x in below(i)[:1])

    def a_chapter(t, i):
        """Is a line without a link a chapter that is not translated? "Chapters: 124" is a count."""
        p = place(t)
        if p and p.word in ("part", "arc", "book", "season", "act") and below_number(i):
            return False  # "Part 3: Kagemitsu" above its chapters
        return bool(p and p.word in on_page and len(t) <= (160 if p.start < 3 else 90)
                    and not re.match(r"^\W*(?:chapters|volumes)\W*\d+\W*$", t, re.I) and len(re.findall(r"\bpart\b", t, re.I)) < 2)

    heads = {}
    for i, x in enumerate(L):
        counts = below(i) or mine[i] or VOLUME_LINE.match(x.text)
        if counts and len(mine[i]) < 2 and (v := volume_line(x.text) or own_number(c.title, x.text)):
            heads[i] = v
    # The list begins at its first number; higher up, when chapters that are not on this blog stand right above that; and at
    # the volume's heading over it. In front of that only what opens a book is a chapter: the links there lead to spoilers,
    # other volumes, the shop.
    # A list whose only translated row is its epilogue begins at that.
    first = next((i for is_row in (numbered, special) for i, k in enumerate(mine) if not L[i].prose and any(is_row(t, h) for t, h in k)), len(L))
    between = 0
    for i in range(first - 1, -1, -1) if first < len(L) else ():
        x = L[i]
        if x.picture or i in heads:
            continue
        if not mine[i] and opens(x.text) and not RANGE.match(x.text) and (a_chapter(x.text, i) or OPENING.match(x.text) and special(x.text)):
            first, between = i, 0
        else:
            between += 1
        if between > 3 or CONTENTS.match(x.text):
            break
    listed = [i for i, x in enumerate(L) if mine[i] or i >= first and a_chapter(x.text, i)]
    for i in list(heads):  # "Volume 2: ISBN ..." above half a page of text
        if sum(not L[n].picture for n in range(i, next((n for n in listed if n >= i), i))) >= 12:
            del heads[i]
    first = max([i for i in heads if i <= first], default=first)
    vol = section = chap = broken = ""
    rows_in = under = 0

    def add(t, h="", kind="post", odd=False):
        nonlocal rows_in
        k = key(h) if h else ""
        rows_in += 1
        own = title.get(k, "")
        says = own_volume(own) or (own_volume(t) if CHAPTER.search(t) and not volume(own) else "")
        there = found.get(k)
        if there and (there.title is None or len(there.text.split()) < MOVED_WORDS and MOVED.search(there.text)):
            kind, own, says = "gone", "", own_volume(t)
        c.rows.append(Row(tidy(t) or t, k, h, vol, section, kind, own, says, broken, odd=odd, under=under))

    for i, (text, links, picture, prose) in enumerate(L):
        if picture:  # one stands before every volume: what follows without a heading may be no longer the last one's
            if vol and rows_in and i + 1 < len(L) and mine[i + 1] and i + 1 not in heads:
                vol, broken, section, rows_in = "", vol, "Extras", 0
            continue
        if i in heads:
            vol, section, broken, chap, rows_in, under = heads[i], "", "", "", 0, under + 1
            rest = (VOLUME_LINE.match(text) or {"rest": ""})["rest"]
            if not links and (m := re.search(r"\b(?:act|arc|part)\b.*", rest, re.I)):
                section = m[0]
        for t, h in [(text, h) for _t, h in mine[i]] if i in heads else mine[i]:
            post_title = title.get(key(h), "")
            numberless = not place(t) and not place(post_title)
            if NAV.match(t) and numberless:
                c.left.append((t, "navigation"))
            elif LANGUAGE.search(t) and not place(t):
                c.left.append((t, "another language"))
            elif i < first and (prose or not OPENING.search(f"{t} {post_title}")):
                c.left.append((t, "before the list"))
            elif prose and numberless and not special(t, h):
                c.left.append((t, "in the text, not in the list"))
            elif RANGE.match(t) and not place(post_title) and not in_two:
                add(t, h, "range")
            else:
                part = chap and (PART_OF.match(t) or BARE.match(t)) and (not post_title or one_chapter(f"{chap}, {t}", post_title))
                if chap and not part and PART_OF.match(t) and carries(chap, found[key(h)].title or "" if key(h) in found else ""):
                    part, title[key(h)] = True, f"{chap}, {t}"  # "Longevity - Part 1" under "Chapter 1: Longevity"
                add(f"{chap}, {t}" if part else t, h, odd=not part and not numbered(t, h) and not special(t, h))
        for t, h in links:
            away = not key(h) and parts(h).scheme in ("http", "https") and not PICTURE.search(parts(h).path)
            if away and not re.search(r"amzn|amazon|imgur", h) and (
                    i in heads or (p := place(t)) and p.word in (counted if i < first or BARE.match(t) else on_page)
                    or i >= first and SPECIAL.search(t) and (special(t) or opens(t))):
                add(t, h, "elsewhere")
        if links or not text or i in heads:
            continue
        chap, after, short = "", below(i), len(text) <= 90
        if re.match(r"^\W*(?:web|light) novel\W*$", text, re.I):
            vol, broken, under = "", "", under + 1  # another edition begins
        if CONTENTS.match(text):
            continue
        over_parts = after and any(PART.match(t) or BARE.match(t) for t, _h in after) and all(PART_OF.match(t) or BARE.match(t) for t, _h in after)
        if over_parts and short and text[0] not in "([" and (place(text) or SPECIAL.search(text) or PREQUEL.match(text)):
            chap = tidy(text)
        elif a_chapter(text, i):
            heading = after and (RANGE.match(text) or (p := at(*after[0])) and p.n == place(text).n)  # of the link below
            if i >= first and not heading:
                add(text, kind="untranslated")
        elif i >= first and not after and text[-1] != ":" and short and special(text):
            add(text, kind="untranslated")
        elif short and after and (rows_in or not vol) and not (text[0] in "([" and text[-1] in ")]") and (  # "(Updated 20.05.24)"
                SECTION.match(text) or not re.search(r":\s*\w|@|advertisement", text, re.I)):  # "Part One", "Short Stories"
            vol, broken, section, rows_in = "", "" if re.search(r"\bvolume\b", text, re.I) else vol or broken, text, 0
            under += 1


# ---------------------------------------------------------------- 5. another novel's posts

def several(c: Contents, name_of: dict, real: dict) -> None:
    """Finds the posts that carry another novel's name. One novel may change its short name, but then the numbers go on."""
    rows = [r for r in c.rows if r.kind == "post" and name_of.get(r.to)]
    inside = [(o, n) for o in rows if (n := letters(behind(o.title, place(o.title))))]
    page_name, groups = core(c.title), []  # groups: [a name, its rows]
    for r in rows:
        x = " ".join(words(SPECIAL.sub(" ", _PAGE.sub(" ", name_of[r.to]))))
        if len(x) < 3 or PREQUEL.match(r.words) or any(letters(x) in n for o, n in inside if o is not r):
            continue  # "LN Illustrations Vol 1", or a chapter's name in front of its part
        g = next((g for g in groups if alike(x, g[0]) or page_name and alike(x, page_name) and alike(g[0], page_name)), None)
        if g:
            g[1].append(r)
        else:
            groups.append([x, [r]])
    listed = [(r, p) for r in c.rows if r.to in real and (p := place(r.title) or place(r.words)) and p.word == "chapter"]
    if not any(r.vol or r.said for r, _p in listed) and any(
            q.n < 2 < p.n and bool(name_of.get(a.to)) != bool(name_of.get(b.to)) for (a, p), (b, q) in zip(listed, listed[1:])):
        c.refuse.append("the chapters begin again at 1 where the posts' titles change, so this may be another novel")
    if len(groups) < 2:
        return
    of = {id(r): n for n, g in enumerate(groups) for r in g[1]}
    rows = [r for r in rows if id(r) in of]
    at = {id(r): (float((volume(real[r.to]) or "Volume 0")[7:]), p.n if (p := place(real[r.to]) or place(r.words)) else 0)
          for r in rows}
    pairs = [(at[id(a)], at[id(b)], of[id(a)] != of[id(b)]) for a, b in zip(rows, rows[1:])]
    if sum(a > b for a, b, _border in pairs) * 2 > len(pairs):
        pairs = [(b, a, border) for a, b, border in pairs]  # the newest stands first
    most = 2 if len(groups) * 2 > len(rows) else 4  # a name for each chapter: these have to be neighbours
    if all(a < b and (a[0] < b[0] or b[1] - a[1] < most) for a, b, border in pairs if border):
        for r in rows:  # "Rain - Chapter 1", "Snow - Chapter 2": the chapter's own name stands in front
            if not c.novel or not alike(name_of[r.to], c.novel):
                r.title = real[r.to]
        return

    def spelled(x, r):
        t = real[r.to]
        return t[:max((m.end() for n, m in enumerate(TOKEN.finditer(t), 1) if n <= len(x.split())), default=0)]
    main = max(groups, key=lambda g: len(g[1]))
    others = [g for g in groups if g is not main]
    n = sum(len(g[1]) for g in others)
    if n > max(2, 0.1 * len(rows)) or n * 3 > len(rows):
        c.novels, c.mixed = [spelled(x, g[0]) for x, g in groups], True
        c.refuse.append("this page lists chapters of several novels: " + listing(c.novels))
        return
    for r in [r for g in others for r in g[1]]:
        if SPECIAL.search(real[r.to]) and {w for w in words(real[r.to]) if len(w) > 3} & set(c.novel.split()):
            continue  # "Translator's Foreword - Red Moon: Part One"
        c.rows = [x for x in c.rows if x is not r]
        c.wrong.append((f"{r.vol} {r.words}".strip(), f"its link opens a post of another novel, \"{real[r.to]}\""))


def apart(c: Contents, name_of: dict) -> None:
    """Refuses a page where the same chapter of the same volume stands under two headings, as different posts: these are
    two novels. "Part Two" or "Side Stories" may count from 1 again, and so may a novel whose name is in both titles.
    Chapters without a volume are held against volume 1, where a second novel without volumes would begin."""
    seen: dict = {}
    twice = []
    for r in c.posts:
        if r.number is None:
            continue
        o = seen.setdefault((r.vol or "Volume 1", r.number), r)
        if o.under == r.under or o.to == r.to:
            continue
        x, y = name_of.get(o.to, ""), name_of.get(r.to, "")
        one = alike(x, y) if x and y else not x and not y and any(ANEW.search(z.section) for z in (o, r))
        if not one:
            twice.append((o, r))
    if len(twice) > 1 or any(r.number < 2 for _o, r in twice):
        o, r = twice[0]
        c.mixed = True
        c.novels = [o.section, r.section] if o.section and r.section else []
        c.refuse.append(f"chapter {r.number} stands on this page twice, for different posts (\"{o.title or o.words}\" and \"{r.title or r.words}\"), "
                        "so it may list several novels" + (f": {listing(c.novels)}" if c.novels else ""))


# ---------------------------------------------------------------- 6. name and number

def behind(t: str, at: Place | None) -> str:
    """The name behind the number: "The Colosseum" of "Chapter 4: The Colosseum"; "" when it has none."""
    x = t[at.end:].strip(" .,:|-\u2013\u2014~\u00bb") if at else ""
    for a, b in ("()", "[]"):
        x = x if a in x else x.strip(f"{b} ")
    return x if re.search(r"[^\W\d_]{2}", x) else ""


def settle(c: Contents) -> None:
    """Gives every row its volume, its number and its name."""
    posts = c.posts
    notes = Counter(m[1].lower() for r in c.rows if (m := NOTE.search(r.words)))
    for r in c.rows:  # "(edited)" behind most names says nothing about any of them
        if (m := NOTE.search(r.words)) and notes[m[1].lower()] > max(2, len(c.rows) / 2) and not MACHINE.search(m[1]):
            r.words = r.words[:m.start()] or r.words
    for r in posts:
        if (m := VOL.search(r.title)) and not words(r.title[:m.start()]):
            r.title = r.title[m.end():]  # "Volume 1, Chapter 4" without the volume
        r.title = re.sub(r"^[^\w(\[\"\u201c\u2018\u3010\u300c\u300e]+|[\s:|,\u00bb\u2013\u2014-]+$", "", r.title)
        if r.title[:1] == "(" and r.title[-1:] == ")" and r.title.count("(") == 1:
            r.title = r.title[1:-1]
    fill_volumes(c)
    tails = Counter(plain(behind(r.title, place(r.title))) for r in posts)
    common = {x for x, n in tails.items() if x and n > 2 and n * 2 > len(posts)}  # the novel's name behind the number, or "English"
    # How far the page's numbers are from the titles': a page may count on through all volumes while the posts begin again in each.
    far: dict = {}
    counts = set()

    def group(r, a, b):
        return r.said, r.vol, plain(r.title[:a.start]), b.word
    for r in posts:
        if (a := place(r.title)) and (b := place(r.words)):
            far.setdefault(group(r, a, b), []).append(b.n - a.n)
    for r in c.rows:
        a, b = place(r.title), place(r.words)
        if a and b:
            all_far = far[group(r, a, b)]
            steady, n = Counter(all_far).most_common(1)[0]
            one_kind = a.word == b.word or not a.word or not b.word  # not "Chapter 29" and "Filming (1)"
            steady = steady if one_kind and n > 2 and n * 2 > len(all_far) else 0
            other_part = a.n == b.n and a.sub != b.sub and a.sub.isdigit() and b.sub.isdigit()
            wrong = one_kind and (b.n - a.n != steady or other_part)
            in_address = re.findall(r"(?:^|[-_])(?:chapters?|chap|ch|episode|ep|c)-?0*(\d+)(?=[-_.]|$)", r.to.rsplit("/", 1)[-1])
            if steady and not wrong:
                counts.add(steady)
            if steady and not wrong or wrong and a.n != b.n and in_address and int(in_address[-1]) == b.n:
                r.at, r.name = b, r.words  # the page's count; or page and address against a slip in the title
                if wrong:
                    c.wrong.append((r.words, f"the title of its post says \"{r.title}\""))
                continue
            if wrong:
                c.wrong.append((r.words, f"its link opens \"{r.title}\""))
                b, r.slip = None, True
        r.at = a or b
        r.name = name_it(r, a, b, common)
    if counts:
        examples = ", ".join(map(str, sorted(map(abs, counts))[:5]))
        c.trouble.append(f"the page and the titles of the posts count differently, for example by {examples}; the page's numbers are used")
    for r in posts:
        same = [x.said == r.vol for x in posts if x.vol == r.vol and x.said]
        if r.said and r.vol and r.said != r.vol and sum(same) * 2 > len(same):
            c.wrong.append((f"{r.vol} {r.words}", f"its link opens \"{r.said} {r.title}\""))


def fill_volumes(c: Contents) -> None:
    """Volumes that the page's headings do not give. A picture or a plain line inside a volume has not ended it when the
    numbers go on behind it."""
    last, waiting = (None, None), []
    for r in c.rows:
        p = place(r.title) or place(r.words)
        r.vol = r.vol or r.said
        if r.vol or not r.after:
            waiting = []
        elif last[0] == r.after and (p and last[1] and (p.word, p.n - 1) == last[1][:2]
                                     or re.search(r"\b(?:epilog|afterword|postscript)", f"{r.title} {r.words}", re.I)):
            for x in [*waiting, r]:
                x.vol = r.after
            waiting = []
        elif p:
            last, waiting = (None, None), []  # its numbers do not go on: the volume is over
        else:
            waiting.append(r)
        if r.vol:
            last = r.vol, p or (last[1] if r.vol == last[0] else None)
    for a, r in zip(c.rows, c.rows[1:]):  # the epilogue of a volume that only the titles name
        if not r.vol and a.vol and a.section == r.section and (
                r.kind == "untranslated" or not (place(r.title) or place(r.words))):
            r.vol = a.vol


def name_it(r: Row, a: Place | None, b: Place | None, common: set) -> str:
    """The name of a row from its title and the page's words. a, b: the numbers in them; b None: the page's is wrong or missing."""
    t, w = r.title, r.words

    def joined(x, y):
        return f"{x.rstrip(' :.-')}{' ' if y[0] in '([' else ': '}{y}"
    if not t or BARE.match(t) and volume_line(w):  # "Book 1" for "Volume 1"
        return w
    if (m := re.match(r"^(\d+)(\W+)", t)) and SPECIAL.match(t[m.end():]) and SPECIAL.search(w) and (
            b.n == int(m[1]) if b else m[2].isspace()):
        return w  # "4 Intermission", and the page says "Chapter 4 Intermission"
    contradicted = b is None and place(w) is not None
    if a:
        own = behind(t, a)
        if contradicted or BARE.match(w):
            others = ""
        elif b and (b.word in (a.word, "") or not a.word):
            others = behind(w, b)
        else:
            others = re.sub(rf"^\W*0*{a.n}(?!\w)\W*", "", w)
        if (m := SPECIAL.search(others)) and SPECIAL.search(t):  # "Character Introduction 1" and "Character Introduction: The Humans"
            others = re.sub(r"^\W*(?:[IVX]+|\d+)(?!\w)", "", others[m.end():]).strip(" .:-\u2013\u2014\u30fb")
        note = t[a.end:].strip().startswith("(") or len(words(own)) < 2 and plain(own) not in plain(others)
        if plain(own) in common:
            own = ""
        elif others and (note and not alike(own.lower(), others.lower())
                         or re.search(rf"[a-z]{{2}}.*\W{re.escape(own)}\W*$", others, re.I)):
            own = ""  # "Chapter 61 Edited", "Chapter 69 (Re-Edit)": a note, and the page has the name. Or the page has more of it
        if not own and (m := re.search(r"\bpart\W*\w+\W*$", t, re.I)) and plain(others).endswith(plain(m[0])) and plain(others) != plain(m[0]):
            return w  # "Chapter 1 Part 2", and the page says "Chapter 1: The Wall, Part 2"
        if not own and others and a.start and b and not b.start:
            return w  # "Another Short Name - Chapter 37", and the page says "Chapter 37 - Watch the Road"
        t = t if own or not others and plain(behind(t, a)) not in common else t[:a.end]
        if not a.word and b and b.word and a.start == 0:  # "7- If They Met", and the page says "Chapter 7"
            return joined(w[:b.end], own or others) if own or others else w  # all of "Chapter 10-35-2"
        return t if own or not others or plain(others) in plain(t) else joined(t, others)
    if SPECIAL.search(t) or not b and not SPECIAL.search(w):
        if plain(t) in plain(w):
            return w  # "Epilogue" and "Epilogue: In the Forest"
        return t if b or contradicted or SPECIAL.search(w) or plain(w) in plain(t) or len(w) > 100 else f"{t}: {tidy(w)}"
    return joined(w, t) if b and not behind(w, b) and len(t) < 120 and not alike(" ".join(words(t)), " ".join(words(w))) else w


def single(c: Contents) -> None:
    """One row for one post. Of several names the one that the post's title confirms; the others are wrong links.
    Under several volumes the post stands in the last of them: in the first it would tell the story too early."""
    by: dict = {}
    for r in c.rows:
        if r.to and r.kind in ("post", "gone"):
            by.setdefault(r.to, []).append(r)
    order, drop = [r for r in c.rows if r.to], set()
    near = {id(r): [x.at.n for x in order[max(n - 1, 0):n + 2] if x is not r and x.at] for n, r in enumerate(order)}

    def right(r):
        a, b, both = place(r.title), place(r.words), BOTH.search(r.title)
        return not a or not b or (a.n, r.said or r.vol) == (b.n, r.vol or r.said) or both and int(both[1]) <= b.n <= int(both[2])
    for same in (x for x in by.values() if len(x) > 1):
        good = [r for r in same if right(r)] or same[:1]
        if len({r.vol for r in good}) > 1:
            keep = good[-1]
        else:
            keep = max(good, key=lambda r: sum(abs(n - r.at.n) < 2 for n in near[id(r)]) if r.at else 0)
        for r in same:
            if r is keep:
                continue
            drop.add(id(r))
            fits = any(r is x for x in good)
            if not fits and any(r.words == x for x, _why in c.wrong):
                continue  # settle() has told it
            if not fits:
                c.wrong.append((f"{r.vol} {r.words}".strip(), f"its link opens \"{label(keep)}\""))
            elif r.vol != keep.vol or plain(r.name) not in plain(keep.name) and plain(r.words) not in plain(keep.name):
                c.same.append((r.words, r.vol, keep))
                if r.vol == keep.vol and not keep.title:
                    keep.name += " / " + r.words  # two chapters in one post
    c.rows = [r for r in c.rows if id(r) not in drop]
    c.wrong = list(dict.fromkeys(c.wrong))
    # A plain mention of a chapter that has its link is no gap. The numbers run on through the volumes or begin again in each.
    linked = [r for r in c.rows if r.kind != "untranslated"]
    numbers = [(r.at.word, r.at.n, r.at.sub) for r in linked if r.at]
    run_on = len(numbers) == len(set(numbers))

    def spot(r, sub):
        return "" if run_on else r.vol, "chapter" if r.number is not None else r.at.word, r.at.n, sub
    have = {spot(r, s) for r in linked if r.at for s in (r.at.sub, "")} | {(r.vol, plain(r.name)) for r in linked}
    c.rows = [r for r in c.rows if r.kind != "untranslated" or (
        (r.vol, plain(r.name)) not in have and not (r.at and spot(r, r.at.sub) in have))]
    here = {spot(r, r.at.sub) for r in c.posts if r.at}  # other places with a chapter that the blog has: account() tells them
    c.rows = [r for r in c.rows if r.kind != "elsewhere" or not (r.at and spot(r, r.at.sub) in here)]


def account(c: Contents, body) -> None:
    """Every link of the body that is no row and not told yet gets its reason in `left`. Pictures are only counted."""
    told = {plain(x) for x, *_ in c.left + c.wrong + c.same}
    to, away, pictures = {r.to for r in c.rows if r.to}, {r.url for r in c.rows if r.kind == "elsewhere"}, 0
    for a in body.find_all("a", href=True):
        u, t = address(a, c.url), said(a)
        k = c.key(u)
        if a["href"].strip().startswith("#") or parts(u).scheme not in ("http", "https") or k and k in to or u in away or (
                k and k == c.key(c.url)):
            continue
        if not t and a.find("img") or PICTURE.search(parts(u).path) or re.search(r"(?:googleusercontent|bp\.blogspot)\.com$", host(u)):
            pictures += 1
        elif not t or not any(plain(t) in x for x in told):
            c.left.append((t or "a link without text", UNLISTED + k if k else
                           "leads to another page of a blog" if blog(u) or host(u) in c.own else f"leads to another site ({host(u)})"))
    if pictures:
        c.left.append((many(pictures, "linked picture"), "pictures"))


# ---------------------------------------------------------------- 7. the order

def arrange(c: Contents) -> None:
    """Turns a list round that has the newest on top; refuses one whose numbers jump back again and again."""
    for r in [r for r in c.rows if r.slip]:  # the names of two links are mixed up: the post goes where its own number belongs
        near = [x for x in c.rows if x is not r and (x.vol, x.section) == (r.vol, r.section) and x.at and x.at.word == r.at.word
                and x.kind in ("post", "gone")]
        seq = [x.at.n for x in near]
        if len(seq) > 2 and seq == sorted(seq):
            c.rows = [x for x in c.rows if x is not r]
            spot = next((n for n, x in enumerate(c.rows) if any(x is y for y in near) and (x.at.n, x.at.sub) > (r.at.n, r.at.sub)), None)
            c.rows.insert(next(n for n, x in enumerate(c.rows) if x is near[-1]) + 1 if spot is None else spot, r)
    blocks: list = []
    for r in c.rows:
        if not blocks or (blocks[-1][0].vol, blocks[-1][0].section) != (r.vol, r.section):
            blocks.append([])
        blocks[-1].append(r)

    def runs(block):
        by: dict = {}
        for r in block:
            if r.kind in ("post", "range", "gone") and r.at and not (r.at.sub and SPECIAL.search(r.name)):  # "Chapter 4 Intermission 1"
                by.setdefault(r.at.word, []).append((r.at.n, r.at.sub))
        return list(by.values())
    every = [s for x in blocks for s in runs(x)]
    steps = [(a[0], b[0]) for s in every for a, b in zip(s, s[1:])]
    falls, moves, jumps = sum(b < a for a, b in steps), sum(b != a for a, b in steps), sum(map(back, every))
    volumes = [float(x[0].vol[7:]) for x in blocks if x[0].vol]
    volumes = [v for n, v in enumerate(volumes) if not n or v != volumes[n - 1]]
    down = sum(b < a for a, b in zip(volumes, volumes[1:]))
    turned = falls > 1 and falls >= 0.9 * moves
    if turned:
        blocks = [x[::-1] for x in blocks]
        if len(blocks) > 1 and not volumes:
            firsts = [s[0][0][0] for x in blocks if (s := runs(x))]
            if any(b >= a for a, b in zip(firsts, firsts[1:])):
                c.refuse.append("the newest chapter stands first, and the order of the groups is not clear")
            blocks = blocks[::-1]
        c.trouble.append("the list had the newest chapter first, and was turned round")
    elif jumps > 2 and jumps > 0.1 * len(steps):
        c.refuse.append(f"the chapter numbers jump back or repeat {jumps} times, so the order is not clear")
    elif jumps:
        c.trouble.append(f"the chapter numbers go back or repeat at {many(jumps, 'place')}")
    if down and down == len(volumes) - 1:
        groups: dict = {}
        for x in blocks:
            if x[0].vol:
                groups.setdefault(x[0].vol, []).extend(x)
        blocks = [*list(groups.values())[::-1], *[x for x in blocks if not x[0].vol]]
        c.trouble.append("the list had the newest volume first, and was turned round")
    elif down > 1:
        c.refuse.append("the volumes are not in order")
    c.rows = [r for x in blocks for r in x]
    if turned and any(re.search(r"\bprolog", r.name, re.I) and any(x.at for x in c.rows[:n] if x.vol == r.vol) for n, r in enumerate(c.rows)):
        c.refuse.append("the newest chapter stands first, but the prologue does not stand last")


# ---------------------------------------------------------------- 8. is it what it should be?

def listing(some: list, most: int = 40) -> str:
    some = [x if len(x) < 100 else f"{x[:97]}..." for x in dict.fromkeys(some)]
    return "; ".join(some[:most]) + (f"; and {len(some) - most} more" if len(some) > most else "")


def judge(c: Contents, real: dict) -> None:
    """Sets kind and reason: "chapters", "novels", or the first of the reasons against it."""
    count = Counter(r.at.word for r in c.rows if r.at)
    for r in c.rows[-2:]:  # "Case 5" and "Case 7" behind the chapters of case 6
        r.odd = r.odd or r.kind == "post" and bool(r.at) and count[r.at.word] < 3 and max(count.values()) > 4 and (
            r.at.word not in ("chapter", "")) and not SPECIAL.search(f"{r.name} {r.words}")
    last = max((n for n, r in enumerate(c.rows) if not r.odd), default=-1)
    odd, rows = [r for r in c.rows if r.odd and r.kind == "post"], list(c.rows)
    for n, r in enumerate(rows):  # an odd row stays when its post has the novel's name, or when it stands inside a volume
        if not r.odd:
            continue
        has_name = r.title and c.novel and real[r.to] != r.title
        inside = not r.title and r.vol and 0 < n < last and rows[n - 1].vol == rows[n + 1].vol == r.vol
        if n > last or not has_name and not inside:
            c.rows = [x for x in c.rows if x is not r]
            c.left.append((r.words, NOT_SURE))
    whole = [r for r in c.posts if r.vol and not SPECIAL.search(f"{r.name} {r.title}") and not CHAPTER.search(r.title) and (
        volume_line(r.words) or not r.at and (r.said and not r.title or not r.title and volume(r.words)))]
    # "Chapter 1-1" in a list without volumes stands in volume 1
    parts_of = Counter(x.vol or x.at.sub and f"Volume {x.at.n}" for x in c.posts if x.at)
    for r in [r for r in whole if parts_of[r.vol] > 1]:
        c.rows = [x for x in c.rows if x is not r]
        c.left.append((r.words, f"a whole volume, whose chapters are in the list: {r.to}"))
    posts = [r for r in c.rows if r.kind in ("post", "range")]
    c.unasked = sum(r.to not in real for r in posts if r.kind == "post")
    gone, away = [[r for r in c.rows if r.kind == k] for k in ("gone", "elsewhere")]
    ones = {t: m[1].lower() for t in real.values() if (m := re.match(r"\W*(.{3,}?)\W+(?:[IVX]+)\W*$", t))}
    if any(re.match(r"\W*(?:prologue|epilogue)\b", t, re.I) for t in real.values()):  # "Han Xin I", "Han Xin II" between them
        often = Counter(ones.values())
        ones = {t for t, name in ones.items() if often[name] > 1}
    else:
        ones = set()
    other = [t for t in real.values() if t not in ones if not place(without(t, c.novel)) and not SPECIAL.search(t) and not volume(t)]
    twice = [x[2] for x, n in Counter((r.vol, r.section, r.name) for r in posts).items() if n > 1]
    places: dict = {}
    for r in posts:
        places.setdefault((r.vol, r.name), {})[r.section] = r
    again = [x for x in places.values() if len(x) > 1 and not all(SECTION.search(t) for t in x if t)]
    only_one = not any(r.vol or r.kind == "range" for r in posts) and not any(r.kind == "untranslated" for r in c.rows) and (
        c.length > 400 or min((r.at.n for r in posts if r.at), default=0) > 1)
    c.kind, c.reason = "", ""
    if c.refuse:
        c.kind, c.reason = "novels" if c.novels else "", c.refuse[0]
    elif len(other) > 2 and len(other) * 2 > len(real) and sum(bool(r.at) for r in posts) * 2 < len(real):
        c.kind, c.novels = "novels", other
        c.reason = "this page lists novels, not chapters: " + listing(other)
    elif len(gone) > len(posts):
        c.reason = f"{len(gone)} of the {len(gone) + len(posts)} posts that this page lists are no longer on the blog"
    elif not posts and away:
        c.reason = f"all links that are named like chapters ({len(away)}) lead to other sites: {', '.join(sorted({host(r.url) for r in away})[:3])}"
    elif not posts:
        c.reason = NO_LIST
    elif len(odd) * 4 > len(posts) + len(odd):
        c.reason = f"nothing says that these links are chapters: {listing([r.name for r in odd])}"
    elif len(c.wrong) + len(c.same) > max(5, 0.25 * len(posts)):
        example = c.wrong[0] if c.wrong else (c.same[0][0], f"the same post as \"{label(c.same[0][2])}\"")
        c.reason = f"page and posts contradict each other {len(c.wrong) + len(c.same)} times, for example: \"{example[0]}\", {example[1]}"
    elif c.unasked > UNKNOWN * len(posts):
        c.reason = f"the blog does not tell the titles of {c.unasked} of its {many(len(posts), 'post')}, so the list cannot be checked"
    elif len(twice) > 2:
        c.reason = f"{len(twice)} names stand on the page twice, for different posts: {listing(twice)}"
    elif len(again) > 2:
        c.kind, c.novels = "novels", list(dict.fromkeys(t for x in again for t in x if t))
        c.reason = "the same chapters stand under several headings, which may be novels: " + listing(c.novels)
    elif len(posts) < 3 and only_one:
        c.reason = A_CHAPTER
    else:
        c.kind = "chapters"


# ---------------------------------------------------------------- 9. other pages

def levels(get, c: Contents, known: dict) -> None:
    """Opens the first row that can be opened: does it have a list of its own? Not asked where the posts call themselves
    chapters, which spares every update check a request."""
    if sum(CHAPTER.search(x.title) is not None for x in c.posts) * 2 > len(c.posts):
        return
    home = c.key(c.url).split("/")[0]
    first = sorted(c.posts, key=lambda r: r.to.split("/")[0] != home)[:3]
    below = next((x for r in first if (x := read(get, f"https://{r.to}", known))), None)
    if c.posts and not below and all(volume_line(x.words) for x in c.posts):
        c.trouble.append("the rows are whole volumes, and the first ones could not be opened: each may be a text or a list of chapters")
    # More than a chapter that carries the list of its own novel, or that links to others in its foreword.
    a_list = below and sum(bool(x.at) for x in below.rows) >= 3 and not is_text(below.length, len(below.rows), 300) and (
        len({x.to for x in below.posts} & {x.to for x in c.posts}) * 2 < len(below.posts))
    bare = [x for x in c.posts if x.at and x.at.word == "" and x.title and not place(x.title) and not SPECIAL.search(x.title)]
    if a_list and not below.novels and (same_novel(c, below) or all(x.vol or x.said for x in c.posts)):
        c.kind = "volumes"
    elif a_list:
        c.kind, c.novels = "novels", [x.name for x in c.posts]
        c.reason = "the rows are contents pages of their own, and nothing says that they belong to one novel: " + listing(c.novels)
    elif len(bare) * 2 > len(c.posts) and (not below or below.length < 400):  # "1. Red Moon", "2. Glass Sea"
        c.kind, c.novels = "", [x.name for x in c.posts]
        c.reason = "the rows are only counted, and it is not clear whether they are chapters or novels: " + listing(c.novels)


def volumes(get, c: Contents, known: dict, seen) -> None:
    """Puts the chapters of each volume's page in the place of its row. What has no chapters is the volume's whole text,
    or told and left out."""
    rows, shelves = [], Counter(r.vol for r in c.rows)
    for r in c.rows:
        below = contents(get, f"https://{r.to}", known, {*seen, c.key(c.url)}) if r.kind == "post" else None
        if below and below.kind == "chapters":
            for x in below.rows:
                if shelves[r.vol] > 1 or not r.vol:
                    x.section = r.name or r.words
                x.vol = r.vol or x.vol
            rows += below.rows
            c.take(below)
        elif r.kind != "post" or below and (below.reason == A_CHAPTER or below.reason == NO_LIST and SPECIAL.search(r.name)):
            rows.append(r)
        elif below is None and get(f"https://{r.to}") is None:
            r.kind = "gone"
            rows.append(r)
        else:
            c.trouble.append(f"{r.words}: {below.reason if below else 'its page has no post that can be read'}")
    c.rows, c.kind = rows, "chapters"
    if not c.posts:
        c.kind, c.reason = "", "the page only leads to lists of volumes, and none of them could be read"


def leads(get, c: Contents, known: dict) -> None:
    """Names the novels of a page that has no chapters but leads to contents pages. Some are opened: a blog's "About" and "Links"
    look the same from here."""
    names_of = {}
    for k, words_there in c.links.items():
        title = known[k].title if k in known else ""
        name = title or words_there
        if title is not None and name and not any(NAV.match(x) or place(x) or SPECIAL.search(x) for x in (name, words_there)):
            names_of[k] = name
    opened = {k: read(get, f"https://{k}", known) for k in list(names_of)[:3]}
    if any(x and c.key(c.url) in x.links for x in opened.values() if x and x.kind == "chapters"):
        return  # a chapter whose list is one of them
    if any(x and x.kind == "chapters" for x in opened.values()):
        c.kind, c.novels = "novels", [n for k, n in names_of.items() if k not in opened or opened[k] and opened[k].kind == "chapters"]
        c.reason = "this page lists novels, not chapters: " + listing(c.novels)


def same_novel(a: Contents, b: Contents) -> bool:
    """The original title in Japanese, nearly all words of the name, or the same name in front of the posts' titles."""
    x, y = set(core(a.title).split()), set(core(b.title).split())
    return bool(a.original & b.original or a.novel and a.novel == b.novel) or len(x & y) >= 0.8 * min(len(x), len(y)) > 0


def between(rows: list, lo: int, hi: int) -> list:
    """The rows with these numbers, and those without one that stand with them: an interlude, the epilogue."""
    def inside(some):
        return next((lo <= r.number <= hi for r in some if r.number is not None), None)
    return [r for n, r in enumerate(rows) if (inside(rows[n:]) if (before := inside(rows[n::-1])) is None else before) is not False]


def follow(get, c: Contents, known: dict, seen) -> None:
    """Puts the rows of another contents page in the place of a row like "Chapters 51-63"."""
    seen, other, out = {*seen, c.key(c.url)}, {}, []
    numbers = {r.number for r in c.posts} - {None}
    for r in c.rows:
        if r.kind != "range":
            out.append(r)
            continue
        if r.to in seen:
            continue  # it points back to a page that is being read
        if r.to not in other:
            o = contents(get, f"https://{r.to}", known, seen)
            other[r.to] = o if o and o.kind == "chapters" and same_novel(c, o) else None
            if other[r.to]:
                c.take(o)
        if not other[r.to]:
            c.trouble.append(f"{r.words}: what it opens is no list of chapters of this novel that can be read")
            continue
        a, b = RANGE.match(r.words).groups()
        have = {x.to for x in [*c.rows, *out] if x.to}
        got = [x for x in between(other[r.to].rows, int(a), int(b) if b.isdigit() else 10 ** 6)
               if x.to not in have and x.number not in numbers]
        numbers |= {x.number for x in got if x.kind == "post"} - {None}
        out += got
    ours = set(map(id, c.rows))  # what one of the pages does not have yet may stand on the next one
    c.rows = out = [x for x in out if id(x) in ours or x.kind == "post" or x.number not in numbers]
    have = {x.to for x in out if x.to}
    c.left = [x for x in c.left if x[1] not in {UNLISTED + k for k in have}]
    for x in [x for o in other.values() if o for x in o.posts if x.to not in have]:
        c.left.append((label(x), "the list has a chapter of this number" if x.number in numbers else UNLISTED + x.to))
    if not c.posts:
        c.kind, c.reason = "", "the page only leads to other lists, and none of them could be read"


def contents(get, url: str, known: dict | None = None, seen=()) -> Contents | None:
    """The list of a contents page with everything that belongs to it; see the header. seen: the pages that lead here,
    which know already that its rows are chapters."""
    known = {} if known is None else known
    c = read(get, url, known)
    if c and not seen:
        if c.kind == "chapters":
            levels(get, c, known)
        elif c.reason == NO_LIST:
            leads(get, c, known)
    if c and c.kind == "volumes":
        volumes(get, c, known, seen)
    if c and c.kind == "chapters" and any(r.kind == "range" for r in c.rows):
        follow(get, c, known, seen)
    return c


# ---------------------------------------------------------------- what the app shows

def label(r: Row) -> str:
    return r.name if not r.vol or volume(r.name) == r.vol else f"{r.vol} {r.name}"


def names(rows: list) -> list:
    """The names of all rows. One that stands there twice takes its section in front, then a count."""
    count, out, used = Counter(map(label, rows)), [], set()
    for r in rows:
        n = label(r)
        if count[n] > 1 and r.section:
            n = f"{r.section.strip(' :')}: {n}"
        first, i = n, 2
        while n in used:
            n, i = f"{first} ({i})", i + 1
        used.add(n)
        out.append(n)
    return out
