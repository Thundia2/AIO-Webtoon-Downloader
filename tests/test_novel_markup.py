"""How a site's markup becomes blocks (novels/markup.py): careless paragraphs, line breaks,
scene breaks, what is dropped."""
from __future__ import annotations

import pytest

from novels import text as T
from novels.markup import footnotes, html_blocks, html_text, is_break, line_blocks


def texts(html, **kw):
    blocks = html_blocks(html, **kw)
    assert T.canon(blocks) == blocks
    return [b[2] for b in blocks]


@pytest.mark.parametrize("html,want", [
    ("<p>One<p>Two<p>Three", ["One", "Two", "Three"]),
    ("<div>Loose<p>One</p>more<p></p></div>tail", ["Loose", "One", "more", "tail"]),
    ("One<br /><br />Two<br/>Three", ["One", "Two", "Three"]),
    ("<p>One<br>still one<br> <br>\n<br/>Two</p>", ["One\nstill one", "Two"]),
    ("<p>One</p><br><p>Two</p><br><br>", ["One", "Two"]),
    ("<p>a wrapped\nline</p><p>&nbsp;</p><p>\n</p>", ["a wrapped line"]),
    ("<p>One</p><script>var a='<br>x<br>'</script><style>p{}</style><p>Two</p>", ["One", "Two"]),
    ("<p>One<template>a<hr>b</template> two</p>", ["One", "two"]),
    ("<p>&lt;Name&gt; said</p>", ["<Name> said"])])
def test_where_a_paragraph_ends(html, want):
    assert texts(html) == want


def test_emphasis_goes_on_over_the_end_of_a_paragraph():
    assert html_blocks("<p>One <i>two<br><br>three</i> four</p>") == [
        ["p", "", "One two", [[4, 7, "i"]]], ["p", "", "three four", [[0, 5, "i"]]]]
    assert html_blocks("<h3>Title</h3><p><img src='a.jpg' alt='A'></p>") == [["h", "", "Title", []], ["img", "a.jpg", "A", ""]]


def test_boxes_that_are_not_the_chapters_are_dropped():
    html = "<div id='frame'>ad</div><p>One<p>Two</p><div class='ads x'>ad <p>more</p></div><br><br>Three &lt;3"
    assert texts(html, drop=".ads, #frame") == ["One", "Two", "Three <3"]


@pytest.mark.parametrize("html,want", [
    ("<p>a</p><hr><p>b</p>", ["", "break", ""]), ("<hr><p>a</p><hr/><hr><br><p>b</p><hr>", ["", "break", ""]),
    ("<p>a</p><hr><p>***</p><hr><p>b</p>", ["", "break", ""]), ("<p>a<hr>b</p>", ["", "break", ""]),
    ("<p>* * *</p><p>a</p>", ["break", ""])])
def test_a_rule_is_a_scene_break_only_between_two_scenes(html, want):
    assert [b[1] for b in html_blocks(html)] == want


@pytest.mark.parametrize("line,want", [(x, True) for x in (
    "***", "* * *", "*", "\uff0a\uff0a\uff0a", "\u2666\u2002\u2666\u2002\u2666", "\u203b\u3000\u203b", "\u25b3\u25bc\u25b3\u25bc\u25b3", "---", "\u2015\u2015\u2015\u2015", "- - - -", "~~~", "***\xa0")]
    + [(x, False) for x in ("", "...", "\u2026\u2026", "?", "!?", ".", "-", "\u201c\u2014\u2014\u201d", "[\u2015\u2015\u2015]", "* a *", "4", "-.......")])
def test_lines_of_ornaments(line, want):
    assert is_break(line) is want


def test_plain_lines_are_no_markup():
    assert line_blocks("One\n\n<Star> &amp; co\r\n \n* * *\nTwo") == [
        ["p", "", "One", []], ["p", "", "<Star> &amp; co", []], ["p", "break", "* * *", []], ["p", "", "Two", []]]


def test_a_synopsis():
    assert html_text("<p>One <em>two</em></p>\n<p>3 &amp; 4<br>5</p>") == "One two\n\n3 & 4\n5" and html_text("Plain") == "Plain" and html_text("") == ""


def test_a_sites_notes_become_numbered_paragraphs_at_the_end():
    html = ('<p>He said "nice."<sup class="r"><a href="#fn-7">7</a></sup> Then <a href="#top">up</a> he <a href="#n2">*</a>left.</p><p>End.</p>'
            '<section><ol><li id="fn-7"><p><em>One</em> kind.</p><p>More of it.<a href="#r7">\u21a9</a></p></li></ol></section>'
            '<p><a id="n2"></a>Two.</p><p>Credits</p>')
    assert html_blocks(footnotes(html)) == [
        ["p", "", 'He said "nice."[1] Then up he [2]left.', []], ["p", "", "End.", []], ["p", "", "Credits", []],
        ["p", "footnote", "[1] One kind.", [[4, 7, "i"]]], ["p", "footnote", "More of it.", []], ["p", "footnote", "[2] Two.", []]]
    plain = "<p>A <a href='#x'>link</a> and [1] &lt;tag&gt;</p>"
    assert html_blocks(footnotes(plain)) == html_blocks(plain)


def test_two_calls_for_one_note():
    blocks = html_blocks(footnotes('<p>a<a href="#n">1</a></p><p>b<a href="#n">1</a></p><p id="n">Note</p>'))
    assert [b[2] for b in blocks] == ["a[1]", "b[1]", "[1] Note"]


def test_styles_that_stand_in_place_of_tags():
    blocks = html_blocks('<p><span style="font-weight: 400;">plain</span> <span style="Font-Style: italic; font-weight: bold;">both</span> end</p>'
                         '<b style="font-weight:normal"><p>no <i>i</i></p></b><p style="font-weight:700">all<br style="font-style:italic">of it</p>')
    assert blocks == [["p", "", "plain both end", [[6, 10, "b"], [6, 10, "i"]]], ["p", "", "no i", [[3, 4, "i"]]], ["p", "", "all\nof it", [[0, 9, "b"]]]]
    assert [b[1] for b in html_blocks("<p>a</p><p>\u30fc\u30fc\u30fc\u30fc</p><p>\u30fc\u30fc!</p>")] == ["", "break", ""]


@pytest.mark.parametrize("html,want", [
    ("<p>In <ruby><i>Heisei 14</i><rt>2002 AD</rt></ruby>!</p>", "In Heisei 14 (2002 AD)!"),
    ("<p><ruby>\u6f22<rp>(</rp><rt>kan</rt><rp>)</rp>\u5b57<rt>ji</ruby> x</p>", "\u6f22(kan)\u5b57(ji) x"),  # brackets of its own, tags left open
    ("<p><ruby>word<rt> </rt></ruby> x</p>", "word x"), ("<p><ruby>word<rt></p>x", "word|x"), ("<p><ruby>word<rt>said</p><p>x</p>", "word (said)|x")])
def test_the_reading_above_a_word_stands_behind_it(html, want):
    assert "|".join(b[2] for b in html_blocks(html)) == want


def test_a_table_keeps_its_columns():
    html = ("<p>Look:</p><table><tr><th rowspan='2'>Stats</th><td><p>HP</p></td><td>35/35<br>(green)</td></tr>"
            "<tr><td><h3>MP</h3></td><td><i>1</i></td></tr><tr><td colspan='2'>Wide</td><td>z</td></tr><tr><td>Titles: None</td></tr></table><p>End</p>")
    blocks = html_blocks(html)
    assert blocks == T.canon(blocks) == [
        ["p", "", "Look:", []], ["p", "tablerow", "Stats\tHP\t35/35\n(green)", [[0, 5, "b"]]],
        ["p", "tablerow", "\tMP\t1", [[1, 3, "b"], [4, 5, "i"]]], ["p", "tablerow", "Wide\t\tz", []],
        ["p", "tablerow", "Titles: None", []], ["p", "", "End", []]]
    page = T.render(blocks)[0]
    assert page.count("<table") == page.count("</table>") == 1 and '<td colspan="3">Titles: None</td>' in page
    assert T.read(page)[0][0][1] == blocks
    # A converter that wraps cells in paragraphs changes nothing, one that loses the class only the look.
    assert T.read(page.replace("<td>HP</td>", '<td class="calibre3"><p>HP</p></td>'))[0][0][1] == blocks
    assert T.same_text(T.digest(T.read(page.replace(' class="tablerow"', ""))[0][0][1]), T.digest(blocks))


@pytest.mark.parametrize("table", [
    "<table><tr><td>One</td></tr><tr><td>Two</td></tr></table>",  # one column
    "<table><tr><td>One</td><td>Two</td></tr></table>",           # one row
    "<table><tr><td>" + "word " * 100 + "</td><td>Two</td></tr><tr><td>a</td><td>b</td></tr></table>",
    "<table><tr><td><img src='a.jpg'></td><td>x</td></tr><tr><td>Caption</td><td>y</td></tr></table>"])
def test_a_table_that_is_only_the_pages_frame_is_paragraphs(table):
    assert not any(b[0] == "p" and b[1] for b in html_blocks(table))
