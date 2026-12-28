"""UI-source/src/lib/siteHealth.js under Node: which slow or dead sites the Search tab offers to
disable, and what speaks against it. The keys are held against aio_core/search.py fold_site_health.
Skipped without node."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from aio_core import search as S

MODULE = (Path(__file__).resolve().parents[1] / "UI-source" / "src" / "lib" / "siteHealth.js").as_uri()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

CAPABILITIES = [{"name": "comics", "search": True, "novels": None}, {"name": "both", "search": True, "novels": "maybe"},
                {"name": "novels", "search": False, "novels": "only"}]


def js(expr, *args):
    code = f"const H = await import({json.dumps(MODULE)}); const a = {json.dumps(args)}; process.stdout.write(JSON.stringify({expr}));"
    r = subprocess.run(["node", "--input-type=module", "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def offered(health, kind, disabled=(), dismissed=()):
    return js("H.recommended(a[0], {kinds: H.kindsOf(a[1]), disabled: new Set(a[2]), dismissed: new Set(a[3])}).map((h) => [h.key, h.site, h.kind])",
              health, kind, list(disabled), list(dismissed))


def test_only_what_the_shown_search_asked_for_is_offered():
    health = S.fold_site_health({}, {"site_health": [
        {"site": "both", "status": "down"}, {"site": "both", "status": "down", "kind": "novel"}, {"site": "comics", "status": "slow"}]}, 1)
    comic, novel = ["both", "both", "comic"], ["novel:both", "both", "novel"]
    assert offered(health, "comics") == offered(health, None) == [comic], "slow once is no reason"
    assert offered(health, "novels") == [novel]
    assert offered(health, "both") == [comic, novel]
    assert offered(health, "both", disabled=["both"]) == [] and offered(health, "both", dismissed=["both"]) == [novel]


def test_the_order_is_down_then_strikes_then_the_slowest():
    health = {"slow": {"strikes": 2, "lastFanoutS": 12}, "slower": {"strikes": 2, "lastFanoutS": 30},
              "often": {"strikes": 4}, "down": {"strikes": 2, "lastStatus": "down"}}
    assert [x[0] for x in offered(health, "comics")] == ["down", "often", "slower", "slow"]


@pytest.mark.parametrize("sites, kind, counts, want", [
    (["comics"], "comics", {"comic": 4}, ""),
    (["comics"], "comics", {"comic": 3}, "few"),
    (["comics"], "comics", {}, "unknown"),
    (["comics"], "both", {"comic": 9}, ""),                     # it has no novels: their number does not matter
    (["both"], "both", {"comic": 9, "novel": 3}, "few"),        # disabling takes its novels too
    (["both"], "both", {"comic": 9}, "unknown"),
    (["novel:both"], "novels", {"novel": 9}, ""),
    (["novel:both", "both"], "both", {"comic": 4, "novel": 4}, ""),  # one site, counted once
    (["novel:novels"], "both", {"comic": 3, "novel": 9}, ""),   # and it has no comics
    (["new"], "both", {"comic": 9, "novel": 3}, "few"),         # not in the list of capabilities: counts everywhere
    ([], "comics", {}, ""),
])
def test_disabling_leaves_enough_sites_of_each_kind(sites, kind, counts, want):
    assert js("H.disableProblem(a[0].map((k) => ({key: k, ...H.siteOfKey(k)})), {kinds: H.kindsOf(a[1]), counts: a[2], capabilities: a[3]})",
              sites, kind, counts, CAPABILITIES) == want


def test_a_disabled_site_shows_the_entry_it_has():
    assert js('[H.healthOf({"novel:a": 1}, "a"), H.healthOf({"novel:a": 1, a: 2}, "a"), H.healthOf(undefined, "a")]') == [1, 2, None]
