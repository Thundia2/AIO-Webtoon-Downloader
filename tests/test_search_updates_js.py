"""The two JavaScript ends of a search whose results grow, run under Node:

  * UI-source/src/lib/searchUpdates.js: which results the Search tab shows, and
    which sites it offers on the "answered" line;
  * UI-source/electron/core/engine-host.js: a record on stdout ("\\x1e" + JSON per
    line, aio_search_cli.py _Records) reaches the core at once, before the reply, and
    a search is "running" to Device Sync until one comes without more: "work".
Skipped without node.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def node(script, *args, kind="module"):
    r = subprocess.run(["node", f"--input-type={kind}", "-e", script, "--", *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_what_can_be_done_about_the_checks_of_a_search():
    """UI-source/src/lib/checks.js and searchUpdates.js atWork: a site that waits for the
    user is on the button's line, not on the one of sites the search still works on."""
    lib = ROOT / "UI-source" / "src" / "lib"
    out = node("""
const C = await import(%s), U = await import(%s);
const health = [
  { site: "manganato", display_name: "Manganato", status: "needs_check", page: "https://www.manganato.gg/search/x" },
  { site: "manhuaus", display_name: "ManhuaUS", status: "needs_check", page: "https://manhuaus.com/" },
  { site: "closed", display_name: "Closed", status: "needs_check" },
  { site: "slow", status: "slow" }];
const novelErrors = [
  { site: "manganato novels", label: "Manganato", kind: "check", page: "https://manganato.gg/n" },
  { site: "wn", label: "WN", kind: "check", page: "https://wn.test/" }, { site: "z", label: "Z", kind: "slow" }];
const waiting = [{ site: "manganato", label: "Manganato", state: "person" }, { site: "b", label: "B", state: "passing" }, { site: "p", label: "P", state: "paused" }];
const state = (...sites) => ({ epoch: "e", seq: 1, sites });
const at = (host, at, s = "passed") => ({ host, state: s, at, why: "" });
const left = (checks, w = waiting) => C.leftOutChecks({ health, novelErrors, waiting: w, checks, startedAt: 100 });
const names = (r) => ({ stuck: r.stuck, todo: r.todo.map((t) => t.name + (t.listening ? "+" : "")), again: r.again });
const out = {};
out.atWork = U.atWork(waiting).map((w) => w.site);
out.none = names(left(C.NO_CHECKS));
out.before = names(left(state(at("manhuaus.com", 99))));
out.passed = names(left(state(at("manganato.gg", 101), at("manhuaus.com", 101))));
out.ended = names(left(state(at("manganato.gg", 101)), []));
const s1 = { epoch: "a", seq: 5, sites: [] };
out.order = [{ epoch: "a", seq: 4, sites: [] }, { epoch: "a", seq: 6, sites: [] }, { epoch: "b", seq: 1, sites: [] }, null]
  .map((n) => C.newerChecks(s1, n) !== s1);
const st = state(at("a.test", 1, "open"), at("b.test", 1, "failed"), { ...at("c.test", 1, "failed"), why: "cancelled" });
const of = C.checksOf(st, ["https://a.test/x", "https://www.b.test", "https://c.test"]);
out.of = [of.open.map((s) => s.host), of.failed.map((s) => s.host)];
out.rest = of.rest;
out.again2 = C.againOptions({ multiSource: true, disabledSites: ["x"], collapseSplits: true, blogSearch: false, namesLookup: true, namesMaxAgeHours: 5 });
out.partly = C.leftOutChecks({ novelErrors: [{ site: "a", kind: "check", page: "https://a.test", answered: true }, { site: "b", kind: "check", answered: true }], checks: state(), startedAt: 100 });
out.pasted = C.leftOutChecks({ novelErrors: [{ site: "a", kind: "check", page: "https://a.test", pasted: true }], checks: state(), startedAt: 100 }).todo[0].answered;
const again = (at) => C.leftOutChecks({ novelErrors: [{ site: "a", kind: "check", page: "https://a.test", at }], checks: state({ host: "a.test", state: "passed", at: 200 }), startedAt: 100 });
out.checkedAgain = [names(again(300)), names(again(150))];
// A pass the site refused is not a check nobody can pass (sites/cf_pass.py pass_refused).
out.refused = C.leftOutChecks({ health: [{ site: "r", status: "needs_check", pass_refused: true }, { site: "s", status: "needs_check" }],
  novelErrors: [{ site: "n", kind: "check", pass_refused: true }], checks: state(), startedAt: 100 });
out.hosts = ["https://WWW.A.test:8080/x", "file:///a", "nonsense", undefined].map(C.hostOf);
const row = (page, more) => ({ state: "error", checkPage: page, ...more });
out.blocked = C.blockedSites([row("https://b.test/1"), row("https://a.test/1"), row("https://www.b.test/2"),
  row("https://a.test/3", { recheck: "queued" }), { state: "error" }, { state: "uptodate", volumesCheckPage: "https://b.test/v" }]).map((s) => [s.host, s.count]);
console.log(JSON.stringify(out));
""" % (json.dumps((lib / "checks.js").as_uri()), json.dumps((lib / "searchUpdates.js").as_uri())))
    assert out == {
        "atWork": ["b"],
        "none": {"stuck": ["Closed"], "todo": ["Manganato+", "ManhuaUS", "WN"], "again": []},
        "before": {"stuck": ["Closed"], "todo": ["Manganato+", "ManhuaUS", "WN"], "again": []},
        "passed": {"stuck": ["Closed"], "todo": ["WN"], "again": ["ManhuaUS"]},
        "ended": {"stuck": ["Closed"], "todo": ["ManhuaUS", "WN"], "again": ["Manganato"]},
        "order": [False, True, True, False],
        "of": [["a.test"], ["b.test"]],
        "hosts": ["a.test", "", "", ""],
        "rest": ["https://www.b.test", "https://c.test"], "again2": {"multiSource": True},
        "checkedAgain": [{"stuck": [], "todo": ["a"], "again": []}, {"stuck": [], "todo": [], "again": ["a"]}],
        "refused": {"stuck": ["s"], "refused": ["r", "n"], "todo": [], "again": []},
        "partly": {"stuck": [], "refused": [], "todo": [{"name": "a", "page": "https://a.test", "listening": False, "answered": True}], "again": []},
        "blocked": [["b.test", 3], ["a.test", 1]], "pasted": True,
    }


def test_what_is_a_link_to_the_screens_is_one_to_the_search():
    """UI-source/src/lib/links.js isLink and sites/series_link.py is_link, on every host of every site."""
    import sites
    from sites.series_link import is_link

    # Without a novel site that is not built: its row does not say that it takes whole hosts only.
    hosts = sorted({d for h in sites._REGISTERED_HANDLERS for d in h.domains if h.name != "lightnovelto"})
    texts = [f"{pre}{h}{end}" for h in hosts for pre, end in (("", "/series/x"), ("https://", "/x"), ("www.", ""), ("not", "/x"), ("", ".evil/x"), ("a.", "/x"))]
    texts += ["Dr.Stone", "Re:Zero", "One.Piece/x", "nowhere.example/x", "https://nowhere.example/x", "http://", "", "  https://a.test/x  ", "a https://a.test/x",
              "some-blog.blogspot.com/2020/01/a.html", "some-blog.blogspot.co.uk/x", "blogspot.com", "x.blogspot.evil/a", "HTTPS://A.TEST/x", "MangaDex.org/title/x"]
    script = """
import { readFileSync } from "node:fs";
const L = await import(%s);
const { sites, texts } = JSON.parse(readFileSync(0, "utf8"));
console.log(JSON.stringify([texts.map((t) => L.isLink(t, sites)), L.isLink("mangadex.org/x", []), L.isLink("https://a.test/x", undefined), L.withScheme(" mangadex.org/x ")]));
""" % json.dumps((ROOT / "UI-source" / "src" / "lib" / "links.js").as_uri())
    r = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps({"sites": sites.handler_capabilities(), "texts": texts}),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    got, unknown, without, whole = json.loads(r.stdout)
    assert {t: g for t, g in zip(texts, got) if g != is_link(t)} == {}
    assert (unknown, without, whole) == (False, True, "https://mangadex.org/x")


def test_every_reason_a_link_cannot_be_read_has_its_words():
    """The kinds of sites/series_link.py. "check" has a button, "changed" is what any other is taken for."""
    kinds = ["unknown_site", "no_series", "slow", "rate_limited", "blocked", "busy", "unsupported", "changed", "new"]
    said = node("""
const L = await import(%s);
console.log(JSON.stringify(%s.map((kind) => L.linkProblem({ kind, label: "Shop" }))));
""" % (json.dumps((ROOT / "UI-source" / "src" / "lib" / "links.js").as_uri()), json.dumps(kinds)))
    assert all("Shop" in s for s in said) and len(set(said)) == len(kinds) - 1
    text = (ROOT / "sites" / "series_link.py").read_text(encoding="utf-8")
    import re
    assert set(re.findall(r'_problem\("(\w+)"', text)) <= {*kinds, "check"}


def test_which_results_are_shown():
    module = (ROOT / "UI-source" / "src" / "lib" / "searchUpdates.js").as_uri()
    out = node("""
const U = await import(%s);
const src = (site, url = "u") => ({ site, url });
const res = (...s) => ({ candidates: [{ sources: s }], novels: [] });
const a = res(src("a")), a2 = res(src("a")), ab = res(src("b"), src("a"));
const empty = { candidates: [], novels: [] };
const out = {};
out.first = U.resultsToShow(null, a) === a;
out.gone = U.resultsToShow(a, null);
out.keepsWhatIsRead = U.resultsToShow(a, ab) === a;
out.noticesOnly = U.resultsToShow(a, a2) === a2;
const rated = res({ ...src("a"), img_quality_score: 0.9 });
out.keepsTheOldRatings = U.resultsToShow(a, rated) === a;
out.keepsTheOldOrder = U.resultsToShow(res(src("a"), src("b")), ab).candidates[0].sources[0].site;
out.keepsTheOldMap = U.resultsToShow(a, { ...a2, winner_chapter_map: {} }) === a;
out.fillsAnEmptyList = U.resultsToShow(empty, ab) === ab;
const part = { ...a, pending: ["comics"] };
out.addsToWhatIsUnfinished = [U.resultsToShow(part, ab) === ab, U.resultsToShow(ab, part) === ab];
const link = { title: "T" }, read = { candidates: [], link, pending: ["comics", "novels"] };
out.ofALink = [U.resultsToShow({ candidates: [], link: { error: {} } }, read) === read, U.resultsToShow(read, ab) === ab];
out.afterTheClick = U.resultsToShow(ab, ab) === ab;
out.newSites = U.newSites(a, ab);
out.newNovel = U.newSites(a, { ...a, novels: [{ site: "n", url: "x", label: "Novel Site" }] });
out.anotherSeries = U.newSites(a, res(src("a"), src("a", "other")));
const waiting = [{ site: "w", label: "Walled", state: "passing" }];
out.settled = U.settled([{ site: "w" }, { site: "x" }, { site: "wn", label: "Walled" }], waiting);
out.settledNothing = U.settled(undefined, undefined);
out.words = ["queued", "passing", "searching", "found", "comparing", "?"].map(U.stateWords);
console.log(JSON.stringify(out));
""" % json.dumps(module))
    assert out == {
        "first": True, "gone": None, "keepsWhatIsRead": True, "noticesOnly": True,
        "keepsTheOldRatings": True, "keepsTheOldOrder": "a", "keepsTheOldMap": True, "fillsAnEmptyList": True,
        "addsToWhatIsUnfinished": [True, True], "ofALink": [True, True],
        "afterTheClick": True, "newSites": ["b"], "newNovel": ["Novel Site"], "anotherSeries": ["a"],
        "settled": [{"site": "x"}], "settledNothing": [],
        "words": ["in line", "passing its check", "searching", "comparing pages", "comparing pages", "working"],
    }


def test_every_state_of_the_feed_has_its_word():
    from sites import check_feed

    text = (ROOT / "UI-source" / "src" / "lib" / "searchUpdates.js").read_text(encoding="utf-8")
    for state in set(check_feed._ORDER) - set(check_feed.LISTENING):  # those are on the lines with a button
        assert f"  {state}: " in text, state


def test_the_desktop_host_sends_records_at_once(tmp_path):
    engine = tmp_path / "engine.py"
    engine.write_text('''
import sys, time
out = sys.stdout
sys.stderr.write("before\\n"); sys.stderr.flush(); time.sleep(0.3)
out.write("\\x1e{\\"more\\": \\"work\\"}\\n"); out.flush(); time.sleep(0.2)
out.write("noise\\n\\x1e{\\"results\\": {\\"t\\": \\"\\\\u00e9"); out.flush(); time.sleep(0.2)  # split in two writes
out.write("\\"}}\\n"); out.flush(); time.sleep(1.0)
out.write("\\x1enot json\\n\\x1e[1]\\n\\x1e{\\"waiting\\": []}")  # the last without a newline
''', encoding="utf-8")
    out = node("""
const { EngineHost } = require(process.argv[1]);
const [, , python, script, dir] = process.argv;
const t0 = Date.now(), notes = [];
let host;
const core = { notify: (m, p) => notes.push([m, p.record ?? p.lines.map((l) => l.line), Date.now() - t0, host.hasLive("search-tab")]) };
host = new EngineHost({ core, getSpawnPaths: () => ({ pythonCmd: python, scriptPath: script, workingDir: dir }), extraEnv: {} });
(async () => {
  const run = (o) => host.hostMethods()["host.engine.exec"]({ kind: "search", owner: "search-tab", argv: [], ...o });
  const reply = await run({ opId: "a", stream: true });
  const end = Date.now() - t0, n = notes.length;
  const plain = await run({ opId: "b", stream: false });
  console.log(JSON.stringify({ notes: notes.slice(0, n), end, reply, plain: plain.stdout, after: notes.length - n }));
})();
""", ROOT / "UI-source" / "electron" / "core" / "engine-host.js", sys.executable, engine, tmp_path, kind="commonjs")
    notes = [(m, body) for m, body, _at, _live in out["notes"]]
    records = [n for n in out["notes"] if n[0] == "core.engine.record"]
    assert [r[1] for r in records] == [{"more": "work"}, {"results": {"t": "é"}}, {"waiting": []}]
    assert records.pop(0)[3] is True, "a search still at work does not count as running"
    assert notes.index(("core.engine.lines", ["before"])) < notes.index(("core.engine.record", {"results": {"t": "é"}}))
    assert out["end"] - records[0][2] > 700, "the first record waited for the end"
    assert records[0][3] is False, "a search on screen still counts as running"
    assert out["reply"]["stdout"].replace("\r", "").split("\n")[:3] == ["noise", "\x1enot json", "\x1e[1]"] and out["reply"]["exitCode"] == 0
    assert "\x1e{" in out["plain"] and out["after"] == 0  # not a stream op: untouched
