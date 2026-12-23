"""The renderer's side of "Compare chapters" under Node: lib/chapterCoverage.js novelScales on what
novels/coverage.py really gives, and lib/compareStore.js. Skipped without node."""
from __future__ import annotations

import shutil

import pytest

from novels import coverage as C
from tests.test_novel_coverage import lst, named
from tests.test_search_updates_js import ROOT, node

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
LIB = ROOT / "UI-source" / "src" / "lib"


def js(name):
    import json
    return json.dumps((LIB / name).as_uri())


def test_scales_are_drawn_from_what_the_engine_sends():
    import json
    rows = named(lambda k: k)
    a, copy = lst("a", *rows), lst("a", *rows)
    copy.url += "2"
    b = lst("b", *named(lambda k: k - 1)[:30], "Side story: Rain", locked=(29,))
    d = lst("d", volumes=(1, 2))
    out = node("""
const M = await import(%s); const compare = %s;
console.log(JSON.stringify(M.novelScales(compare).map((s) => ({ kind: s.kind, axis: s.model.axis.length, strips: s.strips.map((x) => ({
  name: x.name, ch: x.site.ch, locked: [...x.site.locked.keys()], gaps: M.gapLabels(s.model, x.site), runs: M.coverageRuns(s.model, x.site),
  label: M.coverageLabel(s.model, x.site), notes: x.notes.map((n) => n.text) })) }))));
""" % (js("chapterCoverage.js"), json.dumps({"scales": C.compare([a, copy, b, d])})))
    assert [s["kind"] for s in out] == ["volumes", "chapters"]
    x, y, z = out[1]["strips"]
    assert (x["name"], y["name"], z["name"]) == ("A", "A (2)", "B") and x["notes"] == [] and y["notes"] == ["Same list as A"]
    assert z["ch"] == 29 and z["locked"] == ["30"] and z["gaps"] == {"labels": ["31-40"], "more": 0}
    assert z["notes"] == ["Its numbers are 1 lower", "+1 extra"] and z["label"] == "29 of 40 chapters, missing 31-40, 1 locked"


def test_words_for_what_was_not_read():
    out = node("""
const M = await import(%s);
console.log(JSON.stringify([M.unreadText([]), M.unreadText([{ site: "a", label: "A", kind: "check" }, { site: "b", kind: "new kind" }])]));
""" % js("chapterCoverage.js"))
    assert out == [None, "Not read: A (shows a browser check), b (answer not understood)"]


STORE = """
const S = await import(%s);
const calls = []; const ends = [];
const api = { run: (id, row) => { calls.push("run " + id); return new Promise((r, j) => ends.push({ r, j })); }, stop: (id) => calls.push("stop " + id) };
const row = (...urls) => ({ kind: "novel", sources: urls.map((url) => ({ url })) });
const tick = () => new Promise((r) => setTimeout(r, 0));
const out = {};
""" % js("compareStore.js")


def test_a_comparison_outlives_its_row_and_ends_when_closed():
    out = node(STORE + """
const a = row("u", "v"), e = (r = a, at = 1) => S.entryOf(r, at);
S.toggle(a, 1, api); await tick();
out.running = e().state;
S.toggle(a, 1, api); out.closed = e();
S.toggle(a, 1, api); await tick();
ends[0].r({ compare: "old" }); await tick();
out.lateAnswer = e().state;
ends[1].r({ compare: { kind: "novel" } }); await tick();
out.done = e().state;
S.toggle(a, 1, api); out.hidden = e().open;
S.toggle(a, 1, api); out.shown = e().open;
S.ask(a, 1, api); await tick(); out.again = e().state;
out.calls = calls.slice();
S.toggle(a, 2, api); await tick(); out.older = e(a, 1);
ends[3].r({ error: "Timed out" }); await tick(); out.failed = [e(a, 2).state, e(a, 2).error];
S.ask(a, 2, api); await tick(); ends[4].j(new Error("gone")); await tick(); out.rejected = e(a, 2).error;
S.ask(a, 2, api); await tick(); ends[5].r({ cancelled: true }); await tick(); out.cancelled = e(a, 2);
console.log(JSON.stringify(out));
""")
    assert out == {"running": "running", "closed": None, "lateAnswer": "running", "done": "done", "hidden": False, "shown": True, "again": "running",
                   "calls": ["run c1", "stop c1", "run c2", "run c3"], "older": None, "failed": ["failed", "Timed out"],
                   "rejected": "gone", "cancelled": None}


def test_a_row_that_gains_or_loses_a_source_keeps_its_comparison():
    out = node(STORE + """
S.toggle(row("u", "v"), 1, api); await tick();
const more = row("w", "v", "u"), is = (r) => S.entryOf(r, 1)?.id ?? null;
out.more = is(more); out.changed = [S.changed(S.entryOf(more, 1), more), S.changed(S.entryOf(more, 1), row("v", "u"))];
out.taken = is(row("u")); out.other = is(row("x", "y"));
S.ask(more, 1, api); await tick();
out.calls = calls.slice(); out.now = [is(more), is(row("u", "v", "w"))];
S.toggle(more, 1, api); out.closed = is(more); out.end = calls.at(-1);
console.log(JSON.stringify(out));
""")
    assert out == {"more": "c1", "changed": [True, False], "taken": None, "other": None, "calls": ["run c1", "stop c1", "run c2"],
                   "now": ["c2", "c2"], "closed": None, "end": "stop c2"}


def test_the_words_of_a_strip():
    out = node("""
const M = await import(%s);
const [s] = M.novelScales({ scales: [{ kind: "volumes", scale: ["1", "2", "3"], strips: [
  { label: "A", runs: [[0, 2]], locked: [] }, { label: "B", runs: [[0, 1]], locked: [], unplaced: 1 }] }] });
console.log(JSON.stringify([s.strips.map((x) => M.stripLabel(s, x)), M.canReadAgain([{ kind: "empty" }]), M.canReadAgain([{ kind: "check" }])]));
""" % js("chapterCoverage.js"))
    assert out == [["3 of 3 volumes", "2 of 3 volumes, missing or not placed 3"], False, True]
