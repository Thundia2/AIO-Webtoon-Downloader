"""Tests for sites/chapter_merger.py: the --collapse-splits rules (decide_floor
and its three readers), the peers' evidence, and the alignment of several
sites' lists.

Cross-file: group_chapters_for_download / collapse_chapters are consumed by
aio-dl.py main() between chapter selection and the download loop; a merged
run's synthesized dict (`_merged_parts`) feeds _process_chapter_impl's
part-by-part fetch.
"""

from __future__ import annotations

import random
from dataclasses import asdict

import pytest

from sites.chapter_merger import (
    DUPLICATE,
    NOT_KEEPER,
    REPLACED_BY_PIECES,
    RUN_PIECE,
    UNCONFIRMED_KEEPER,
    AlignmentResult,
    ChapterBreakdown,
    PeerEvidence,
    _classify_chapter_breakdown,
    _classify_main_chapters,
    _collapse_source_for_alignment,
    _format_chapter_label,
    _extract_chapter_num,
    align_chapter_lists,
    collapse_chapters,
    decimal_evidence,
    group_chapters_for_download,
)


def _ch(label):
    """Make a minimal chapter dict with just a `chap` field. The merger
    operates on `chap` only; other fields are passed through opaquely."""
    return {"chap": label}


# ────────────────────────────────────────────────────────────────────────
# _format_chapter_label
# ────────────────────────────────────────────────────────────────────────

def test_format_chapter_label_strips_trailing_zero_for_integer():
    assert _format_chapter_label(1.0) == "1"


def test_format_chapter_label_keeps_decimal_for_partial():
    assert _format_chapter_label(1.5) == "1.5"


def test_format_chapter_label_strips_trailing_zeros():
    # 1.50 → "1.5" (rstrip "0" then rstrip "."); 1.0 → "1"
    assert _format_chapter_label(1.50) == "1.5"
    assert _format_chapter_label(2.10) == "2.1"


# ────────────────────────────────────────────────────────────────────────
# _extract_chapter_num
# ────────────────────────────────────────────────────────────────────────

def test_extract_chapter_num_simple():
    assert _extract_chapter_num("Chapter 47") == 47.0


def test_extract_chapter_num_decimal():
    assert _extract_chapter_num("Ch 47.5") == 47.5


def test_extract_chapter_num_padded():
    assert _extract_chapter_num("047") == 47.0


def test_extract_chapter_num_takes_first_token():
    # Documented limitation: "Vol 5 Ch 47" → 5.0 (first numeric token).
    assert _extract_chapter_num("Vol 5 Ch 47") == 5.0


def test_extract_chapter_num_unparseable_returns_none():
    assert _extract_chapter_num("oneshot") is None
    assert _extract_chapter_num("") is None
    assert _extract_chapter_num(None) is None


def test_extract_chapter_num_passes_numeric_input():
    assert _extract_chapter_num(3) == 3.0
    assert _extract_chapter_num(3.5) == 3.5


# ────────────────────────────────────────────────────────────────────────
# The collapse rules (decide_floor), through group_chapters_for_download.
# One table per situation; the rules themselves are written out above
# decide_floor in sites/chapter_merger.py.
# ────────────────────────────────────────────────────────────────────────

def _peers(reference=None, **lists):
    """PeerEvidence from {site: labels}; `reference`: the reference sources' labels."""
    return PeerEvidence.from_lists(
        {site: [float(x) for x in labels] for site, labels in lists.items()},
        reference=None if reference is None else [float(x) for x in reference],
    )


def _groups(labels, peers=None):
    """[(label, number of parts)] of a list given as labels."""
    return [(g.label, len(g.parts)) for g in group_chapters_for_download([_ch(x) for x in labels], peers=peers)]


def _single(*labels):
    return [(x, 1) for x in labels]


_HUNDREDTHS = [f"{n / 100:.2f}" for n in range(1, 10)]     # ".01" .. ".09" as "0.01" ..
_FATE_12 = ["12", *(f"12{h[1:]}" for h in _HUNDREDTHS), *(f"12.{k}" for k in range(1, 10))]
_HIBI_75 = ["75", *(f"75{h[1:]}" for h in _HUNDREDTHS), "75.1", "75.11", "75.12", "75.13",
            *(f"75.{k}" for k in range(2, 10))]


@pytest.mark.parametrize("labels, want", [
    # the whole number alone, and with one decimal: both kept, whatever the decimal
    (["1"], _single("1")),
    (["1", "1.5"], _single("1", "1.5")),
    (["52", "52.1"], _single("52", "52.1")),
    # a run beside its whole chapter: the pieces go
    (["1", "1.1", "1.2", "1.3"], _single("1")),
    (["3", "3.01", "3.02"], _single("3")),
    # a run without its whole chapter: one chapter, the pieces in order
    (["1.1", "1.2", "1.3", "1.4"], [("1", 4)]),
    (["1.3", "1.1", "1.2"], [("1", 3)]),
    (["3.01", "3.02", "3.03"], [("3", 3)]),
    # two or more other decimals: X.5 is the keeper, else the highest
    (["8", "8.1", "8.5"], _single("8", "8.5")),
    (["1", "1.1", "1.3", "1.7"], _single("1", "1.7")),
    (["1", "1.5", "1.7"], _single("1", "1.5")),
    (["1", "1.7", "1.9"], _single("1", "1.9")),
    (["1", "1.2", "1.4"], _single("1", "1.4")),
    # a run, then other decimals: the run is settled first
    (["8", "8.1", "8.2", "8.5"], _single("8", "8.5")),
    (["8.1", "8.2", "8.5"], [("8", 2), ("8.5", 1)]),
    (["8.1", "8.2", "8.3", "8.5", "8.7"], [("8", 3), ("8.5", 1)]),
    (["8.1", "8.2", "8.7", "8.9"], [("8", 2), ("8.9", 1)]),
    # X, X.2, X.3 ... with no X.1: X may be the first piece or the whole chapter, so every row stays
    (["1", "1.2", "1.3"], _single("1", "1.2", "1.3")),
    (["1", "1.2", "1.3", "1.4", "1.6", "1.8"], _single("1", "1.2", "1.3", "1.4", "1.8")),
    # no whole number and no run: every decimal under its own number
    (["2.5"], _single("2.5")),
    (["1.5", "1.6"], _single("1.5", "1.6")),
    (["1.2", "1.3"], _single("1.2", "1.3")),
    (["8.1", "8.5"], _single("8.1", "8.5")),
    # number classes are exact: 8.15 is not a tenth, so there is no run here
    (["8", "8.1", "8.15"], _single("8", "8.15")),
    # two upload sets of one chapter on one site (measured: MangaFire)
    (_FATE_12, _single("12")),
    (_HIBI_75, _single("75")),
])
def test_rules_for_a_list_read_alone(labels, want):
    assert _groups(labels) == want


def test_a_merged_run_keeps_the_part_dicts():
    parts = [
        {"chap": "1.1", "url": "https://a/ch/1.1", "hid": "p1"},
        {"chap": "1.2", "url": "https://a/ch/1.2", "hid": "p2"},
    ]
    groups = group_chapters_for_download(parts)
    assert [g.label for g in groups] == ["1"]
    assert groups[0].parts == parts  # same objects, same order


def test_a_decimal_is_never_labelled_with_the_whole_number():
    """{1.5, 1.6} saved as "1" would share the temp folder ch_1 with a real
    chapter 1 on resume."""
    assert [g.label for g in group_chapters_for_download([_ch("1.5"), _ch("1.6")])] == ["1.5", "1.6"]


def test_of_two_rows_with_one_number_the_first_listed_wins():
    """A site's "8.1" and "8.10" are one number: no tenth-piece reading (user decision)."""
    rows = [{"chap": "8.10", "url": "b"}, {"chap": "8"}, {"chap": "8.1", "url": "a"}]
    out = collapse_chapters(rows)
    assert [(g.label, g.parts[0].get("url")) for g in out.groups] == [("8", None), ("8.1", "b")]
    assert [(ch["url"], label, why) for ch, label, why in out.dropped] == [("a", "8.1", DUPLICATE)]


def test_collapse_disabled_passes_through():
    chapters = [_ch("1.1"), _ch("1.2"), _ch("1.3")]
    groups = group_chapters_for_download(chapters, collapse_splits=False, peers=_peers(a=["1"]))
    assert [g.label for g in groups] == ["1.1", "1.2", "1.3"]
    assert all(len(g.parts) == 1 for g in groups)


def test_unparseable_chapters_pass_through():
    groups = group_chapters_for_download([_ch("Oneshot"), _ch("1"), _ch("Omake")])
    assert [g.label for g in groups] == ["1", "Oneshot", "Omake"]


def test_empty_chapter_list():
    assert group_chapters_for_download([]) == []
    assert collapse_chapters([]).groups == []


def test_every_drop_says_why():
    out = collapse_chapters([_ch(x) for x in ["1", "1.1", "1.2", "2", "2.1", "2.5", "3", "3.2", "3.4"]],
                            _peers(a=["1", "2", "3"]))
    assert [g.label for g in out.groups] == ["1", "2", "2.5", "3"]
    assert [(label, why) for _ch_, label, why in out.dropped] == [
        ("1.1", RUN_PIECE), ("1.2", RUN_PIECE), ("2.1", NOT_KEEPER), ("3.2", NOT_KEEPER), ("3.4", UNCONFIRMED_KEEPER)]


# ── peers ──

def test_a_lone_decimal_is_kept_even_when_every_peer_lacks_it():
    """The old rules dropped Shangri-La Frontier's 52.1 here. User decision: X + one
    decimal is always kept, though it brings lone upload pieces back."""
    assert _groups(["52", "52.1"], _peers(a=["52"], b=["52"], c=["52"])) == _single("52", "52.1")


@pytest.mark.parametrize("peers, kept", [
    (None, False),
    (_peers(a=["8", "8.1", "8.5"]), False),                                    # one peer is not two
    (_peers(a=["8", "8.1", "8.5"], b=["8", "8.1"]), True),
    (_peers(a=["8", "8.1", "8.2"], b=["8.1", "8.2", "8.3"], c=["8"]), False),  # the peers' own runs: the same cut
    (_peers(a=["8", "8.1", "8.2"], b=["8", "8.1"], c=["8", "8.1", "8.9"]), True),
])
def test_a_run_piece_beside_its_chapter_is_kept_when_two_peers_list_it(peers, kept):
    assert _groups(["8", "8.1", "8.2"], peers) == _single(*(["8", "8.1"] if kept else ["8"]))


@pytest.mark.parametrize("peers, kept", [
    (None, False),
    (_peers(a=["8", "8.1", "8.5"]), False),
    (_peers(a=["8", "8.1", "8.5"], b=["8", "8.1"]), True),
])
def test_a_decimal_that_is_not_the_keeper_is_kept_when_two_peers_list_it(peers, kept):
    assert _groups(["8", "8.1", "8.5"], peers) == _single(*(["8", "8.1", "8.5"] if kept else ["8", "8.5"]))


@pytest.mark.parametrize("peers, kept", [
    (None, True),                                   # read alone: nothing to doubt it with
    (PeerEvidence(), True),                         # no list was read
    (_peers(a=[]), True),                           # an empty list is no peer
    (_peers(a=["8"]), False),                       # peer data exists and none lists it
    (_peers(a=["8"], b=["8", "8.4"]), True),        # one listing is enough for the keeper
    (_peers(reference=["8"]), False),               # a reference with a hole arms the drop too
    (_peers(reference=["8", "8.4"]), True),
])
def test_a_low_keeper_is_dropped_only_when_peers_exist_and_none_lists_it(peers, kept):
    assert _groups(["8", "8.2", "8.4"], peers) == _single(*(["8", "8.4"] if kept else ["8"]))


def test_a_keeper_from_point_five_up_is_never_dropped():
    silent = _peers(a=["8"], b=["8"])
    assert _groups(["8", "8.1", "8.6"], silent) == _single("8", "8.6")
    assert _groups(["8", "8.1", "8.5"], silent) == _single("8", "8.5")


@pytest.mark.parametrize("peers, weight", [
    (_peers(reference=["8", "8.1"]), 2),                               # alone it counts as two
    (_peers(reference=["8", "8.1"], a=["8"]), 1),                      # beside a site it is one peer
    (_peers(reference=["8", "8.1"], a=["8", "8.1"]), 2),
    (_peers(reference=["8", "8.1"], a=["8", "8.1"], b=["8", "8.1"]), 3),
    (_peers(reference=["8", "8.1", "8.2"]), 0),                        # its own run does not count
    (_peers(reference=["8"]), 0),
    (_peers(a=["8", "8.1"]), 1),
])
def test_the_reference_is_one_peer_and_two_when_alone(peers, weight):
    assert peers.weight(8.1) == weight
    assert _groups(["8", "8.1", "8.5"], peers) == _single(*(["8", "8.1", "8.5"] if weight >= 2 else ["8", "8.5"]))


def test_peer_evidence_leaves_out_the_source_and_empty_lists():
    lists = {"source": [8.0, 8.1], "a": [8.0, 8.1], "b": [], "c": [None]}
    peers = PeerEvidence.from_lists(lists, exclude=("source",))
    assert set(peers.site_decimals) == {"a"}
    assert peers.known() and peers.weight(8.1) == 1
    assert not PeerEvidence.from_lists({"b": []}).known()
    assert PeerEvidence.from_lists({}, reference=[]).known()   # a reference that answered with nothing is data


def test_decimal_evidence_is_a_list_without_its_own_runs():
    numbers = [0.1, 0.2, 1, 1.1, 1.2, 2, 2.1, 2.5, 3.01, 3.02, 4.5, 5.2, 5.3]
    assert decimal_evidence(numbers) == {2.1, 2.5, 4.5, 5.2, 5.3}


# ── placeholders ──

def _locked(label):
    return {"chap": label, "_locked": True}


def test_a_locked_chapter_is_replaced_by_its_readable_pieces():
    """One group's chapter was taken down, another uploaded it in parts."""
    out = collapse_chapters([_locked("2"), _ch("2.1"), _ch("2.2")])
    assert [(g.label, [p["chap"] for p in g.parts]) for g in out.groups] == [("2", ["2.1", "2.2"])]
    assert [(label, why) for _c, label, why in out.dropped] == [("2", REPLACED_BY_PIECES)]


def test_a_locked_chapter_stays_when_a_piece_is_locked_too():
    out = collapse_chapters([_locked("2"), _ch("2.1"), _locked("2.2")])
    assert [(g.label, [p["chap"] for p in g.parts]) for g in out.groups] == [("2", ["2"])]


# ── one decision, three readers ──

def test_the_counts_and_the_breakdown_say_what_the_download_does():
    """Random lists with random peers: the headline count is the number of groups, and
    every row is in exactly one bucket of the breakdown."""
    rng = random.Random(20261225)
    pool = [f"{x}{d}" for x in range(1, 7) for d in ("", ".01", ".02", ".1", ".2", ".3", ".4", ".5", ".7", ".15")]
    for _ in range(400):
        labels = rng.sample(pool, rng.randint(1, 25))
        peers = rng.choice([None, _peers(**{s: rng.sample(pool, rng.randint(0, 20)) for s in "abc"[:rng.randint(1, 3)]}),
                            _peers(reference=rng.sample(pool, 12))])
        chapters = [_ch(x) for x in labels]
        out = collapse_chapters(chapters, peers)
        assert sum(len(g.parts) for g in out.groups) + len(out.dropped) == len(chapters)
        _main, effective = _classify_main_chapters([float(x) for x in labels], peers=peers)
        assert effective == len(out.groups), labels
        bd = _classify_chapter_breakdown(chapters, consensus_set=None, consensus_max=None, peers=peers)
        assert sum(asdict(bd).values()) == len(chapters)
        assert bd.fragments_dropped == len(out.dropped)
        assert bd.merged_split_fragments == sum(len(g.parts) - 1 for g in out.groups)


def test_classify_main_chapters_counts():
    assert _classify_main_chapters([1.0, 2.0, 3.0]) == (3, 3)
    assert _classify_main_chapters([1.1, 1.2, 1.3, 1.4]) == (1, 1)
    assert _classify_main_chapters([1.0, 1.1, 1.2, 1.3]) == (1, 1)
    assert _classify_main_chapters([4.0, 4.5]) == (1, 2)
    assert _classify_main_chapters([8.0, 8.1, 8.5]) == (1, 2)
    assert _classify_main_chapters([8.0, 8.1, 8.5], peers=_peers(a=["8", "8.1"], b=["8", "8.1"])) == (1, 3)
    assert _classify_main_chapters([1.5, 1.6]) == (1, 2)
    assert _classify_main_chapters([1.1, 1.2, 1.3, 1.4], collapse_splits=False) == (1, 4)
    assert _classify_main_chapters([]) == (0, 0)


# ────────────────────────────────────────────────────────────────────────
# _classify_chapter_breakdown
# ────────────────────────────────────────────────────────────────────────

def test_breakdown_empty_input():
    bd = _classify_chapter_breakdown([], consensus_set=set(), consensus_max=None)
    assert isinstance(bd, ChapterBreakdown)
    assert all(v == 0 for v in asdict(bd).values())


def test_breakdown_routes_each_bucket_correctly():
    """Synthetic dataset hitting every bucket exactly once (consensus_main twice)."""
    chapters = [
        _ch("0"),         # prologue_count
        _ch("1"),         # consensus_main
        _ch("2"),         # consensus_main
        _ch("3"),         # source_only_orphans (in range but not in consensus)
        _ch("3.1"),       # fragments_dropped (not the keeper of 3, no peers list it)
        _ch("3.5"),       # safe_decimals (kept, this source alone)
        _ch("4.5"),       # consensus_side_stories (another list has it)
        _ch("6.1"),       # the chapter 6 of a merged run: source_only_latest (> consensus_max)
        _ch("6.2"),       # merged_split_fragments
        _ch("Oneshot"),   # unparseable_passthrough
    ]
    bd = _classify_chapter_breakdown(chapters, consensus_set={1.0, 2.0, 4.5}, consensus_max=4.5)
    assert asdict(bd) == {
        "consensus_main": 2, "source_only_latest": 1, "consensus_side_stories": 1, "safe_decimals": 1,
        "prologue_count": 1, "merged_split_fragments": 1, "source_only_orphans": 1, "fragments_dropped": 1,
        "unparseable_passthrough": 1,
    }


def test_breakdown_without_consensus_still_counts_what_the_rules_drop():
    """A list read alone: every whole number is main; 2.1 is not the keeper of {2, 2.1, 2.5}."""
    bd = _classify_chapter_breakdown(
        [_ch("1"), _ch("2"), _ch("2.1"), _ch("2.5"), _ch("3"), _ch("3.1")], consensus_set=set(), consensus_max=None)
    assert (bd.consensus_main, bd.safe_decimals, bd.fragments_dropped, bd.source_only_orphans) == (3, 2, 1, 0)


def test_breakdown_a_decimal_a_peer_lists_is_confirmed():
    chapters = [_ch("2"), _ch("2.5")]
    assert _classify_chapter_breakdown(chapters, None, None).safe_decimals == 1
    assert _classify_chapter_breakdown(chapters, None, None, peers=_peers(a=["2", "2.5"])).consensus_side_stories == 1


def test_breakdown_merged_run_is_merged_not_dropped():
    """{29.1, 29.2, 29.3} is ONE downloaded chapter 29: counted once where 29 belongs,
    its other two pieces as merged. Reporting them dropped would tell the user content
    was lost."""
    bd = _classify_chapter_breakdown(
        [_ch("29.1"), _ch("29.2"), _ch("29.3")], consensus_set={29.0}, consensus_max=29.0)
    assert (bd.consensus_main, bd.merged_split_fragments, bd.fragments_dropped) == (1, 2, 0)
    bd = _classify_chapter_breakdown(
        [_ch("29.1"), _ch("29.2"), _ch("29.3")], consensus_set={10.0}, consensus_max=10.0)
    assert (bd.source_only_latest, bd.merged_split_fragments, bd.fragments_dropped) == (1, 2, 0)
    assert sum(asdict(bd).values()) == 3


def test_breakdown_run_beside_its_chapter_is_dropped():
    bd = _classify_chapter_breakdown(
        [_ch("8"), _ch("8.1"), _ch("8.2"), _ch("8.3")], consensus_set={8.0}, consensus_max=8.0)
    assert (bd.consensus_main, bd.fragments_dropped, bd.merged_split_fragments) == (1, 3, 0)


def test_breakdown_collapse_off_merges_nothing():
    """With collapse off the download saves 29.1/29.2/29.3 as three chapters, so the
    breakdown must not claim a merge."""
    bd = _classify_chapter_breakdown(
        [_ch("29.1"), _ch("29.2"), _ch("29.3")],
        consensus_set={29.1, 29.2, 29.3}, consensus_max=29.3, collapse_splits=False)
    assert (bd.merged_split_fragments, bd.consensus_side_stories, bd.fragments_dropped) == (0, 3, 0)


def _shangri_la_frontier():
    """MangaFire's list of Shangri-La Frontier as the user supplied it (305 rows)."""
    dot_one = [5, 15, 35, 45, 52, 55, 65, 75, 85, 95, 105, 115, 125, 135, 145, 155, 165, 175, 185, 195, 205, 215]
    dot_five = [5, 15, 25, 35, 45, 55, 65, 95, 105, 115, 125, 135, 145, 155, 195, 205]
    chapters = ([_ch(str(n)) for n in range(0, 267)] + [_ch(f"{n}.1") for n in dot_one]
                + [_ch(f"{n}.5") for n in dot_five])
    assert len(chapters) == 305
    return chapters, len(set(dot_one) & set(dot_five)), len(set(dot_one) - set(dot_five))


def test_shangri_la_frontier_dataset():
    """Five peers list the whole numbers only. Of the 22 X.1 rows, the 15 beside an X.5 are
    dropped (X.5 is the keeper) and the 7 lone ones stay: 290 chapters, where the rules
    before 2026-12 saved 283."""
    chapters, beside_a_five, lone = _shangri_la_frontier()
    assert (beside_a_five, lone) == (15, 7)
    whole = [str(n) for n in range(1, 267)]
    peers = _peers(a=whole, b=whole, c=whole, d=whole, e=whole)

    groups = group_chapters_for_download(chapters, peers=peers)
    assert len(groups) == 290
    assert sum(1 for g in groups if g.label.endswith(".5")) == 16
    assert sorted(g.label for g in groups if g.label.endswith(".1")) == sorted(
        ["52.1", "75.1", "85.1", "165.1", "175.1", "185.1", "215.1"])

    bd = _classify_chapter_breakdown(
        chapters, consensus_set={float(n) for n in range(1, 267)}, consensus_max=266.0, peers=peers)
    assert asdict(bd) == {
        "consensus_main": 266, "source_only_latest": 0, "consensus_side_stories": 0, "safe_decimals": 23,
        "prologue_count": 1, "merged_split_fragments": 0, "source_only_orphans": 0, "fragments_dropped": 15,
        "unparseable_passthrough": 0,
    }


# ────────────────────────────────────────────────────────────────────────
# align_chapter_lists: consensus_set, breakdown, peers
# ────────────────────────────────────────────────────────────────────────

def test_align_exposes_consensus_set():
    """align_chapter_lists must populate consensus_set and consensus_max
    on the AlignmentResult. Two sources with overlapping chapter numbers
    yields a consensus = the overlap."""
    a = [_ch("1"), _ch("2"), _ch("3")]
    b = [_ch("1"), _ch("2"), _ch("4")]
    result = align_chapter_lists([("a", a), ("b", b)])
    assert isinstance(result, AlignmentResult)
    # 1.0 and 2.0 are in both → consensus. 3 and 4 are source-only → not.
    assert result.consensus_set == {1.0, 2.0}
    assert result.consensus_max == 2.0


def test_align_consensus_empty_for_single_source():
    """Single source → no peer → empty consensus, None max. Critical for
    direct-URL flows to fall through to the pre-refinement behavior."""
    result = align_chapter_lists([("a", [_ch("1"), _ch("2"), _ch("2.1")])])
    assert result.consensus_set == set()
    assert result.consensus_max is None


def test_align_includes_breakdown_in_diagnostics():
    """Each merge_diagnostics entry must carry a 'breakdown' dict that
    sums to the source's total_chapters. SearchChapterMap.jsx reads
    these fields to render the bucket chips."""
    a = [_ch("1"), _ch("2"), _ch("3")]
    b = [_ch("1"), _ch("2"), _ch("4"), _ch("4.1")]
    result = align_chapter_lists([("a", a), ("b", b)])
    for site in ("a", "b"):
        diag = result.merge_diagnostics[site]
        assert "breakdown" in diag
        bd = diag["breakdown"]
        # Sum of buckets equals total_chapters (excluding unparseable
        # which is also a bucket).
        total = sum(bd.values())
        assert total == diag["total_chapters"]


def test_align_a_lone_decimal_only_one_source_has_is_kept():
    """a has {3, 3.1}, b only {3}: X + one decimal is always kept, so a's breakdown
    shows it as a decimal a carries alone, not as dropped."""
    result = align_chapter_lists([("a", [_ch("3"), _ch("3.1")]), ("b", [_ch("3")])])
    bd_a = result.merge_diagnostics["a"]["breakdown"]
    assert (bd_a["consensus_main"], bd_a["safe_decimals"], bd_a["fragments_dropped"]) == (1, 1, 0)
    assert [e.chapter_num for e in result.chapter_map] == [3.0, 3.1]


_KAGURABACHI_8 = ["8", "8.1", "8.5"]


def test_align_collapses_each_list_with_the_other_lists_as_its_peers():
    """Three sites list {8, 8.1, 8.5}. Read alone each would drop 8.1; each has two
    peers that list it, so every download keeps it, and the map says so: 8.1 has
    sources, so it has alternatives (aio_search_cli.build_alternatives_from_records)."""
    three = [(site, [_ch(x) for x in _KAGURABACHI_8]) for site in "abc"]
    result = align_chapter_lists(three, collapse_splits=True)
    assert [e.chapter_num for e in result.chapter_map] == [8.0, 8.1, 8.5]
    assert {s for s, _ in result.chapter_map[1].sources} == {"a", "b", "c"}
    assert all(d["effective_chapters"] == 3 and d["breakdown"]["fragments_dropped"] == 0
               for d in result.merge_diagnostics.values())

    two = align_chapter_lists(three[:2], collapse_splits=True)   # one peer each is not two
    assert [e.chapter_num for e in two.chapter_map] == [8.0, 8.5]
    assert all(d["effective_chapters"] == 2 and d["breakdown"]["fragments_dropped"] == 1
               for d in two.merge_diagnostics.values())


def test_align_peers_count_rows_a_site_lists_but_cannot_serve():
    """The lists handed in hold readable rows only (aio_search_cli records); what a site
    lists is in `evidence_numbers`. b and c list 8.1 and 8.5 as locked rows."""
    lists = [("a", [_ch(x) for x in _KAGURABACHI_8]), ("b", [_ch("8")]), ("c", [_ch("8")])]
    alone = align_chapter_lists(lists, collapse_splits=True)
    assert [e.chapter_num for e in alone.chapter_map] == [8.0, 8.5]
    listed = {"b": [8.0, 8.1, 8.5], "c": [8.0, 8.1, 8.5]}
    result = align_chapter_lists(lists, collapse_splits=True, evidence_numbers=listed)
    assert [e.chapter_num for e in result.chapter_map] == [8.0, 8.1, 8.5]
    assert result.peer_numbers == {"a": [8.0, 8.1, 8.5], **listed}


def test_align_peer_numbers_leave_out_empty_lists():
    result = align_chapter_lists([("a", [_ch("1"), _ch("1.5")]), ("b", []), ("c", [_ch("Oneshot")])])
    assert result.peer_numbers == {"a": [1.0, 1.5]}


def test_align_the_reference_is_a_peer_of_every_list():
    lists = [("a", [_ch(x) for x in _KAGURABACHI_8])]
    assert [e.chapter_num for e in align_chapter_lists(lists).chapter_map] == [8.0, 8.5]
    assert [e.chapter_num for e in align_chapter_lists(lists, reference=[8.0, 8.1]).chapter_map] == [8.0, 8.1, 8.5]


# ────────────────────────────────────────────────────────────────────────
# _collapse_source_for_alignment  (2026-05-29)
#
# Used by align_chapter_lists when collapse_splits=True, so sources match at
# the chapter a download saves rather than at each row's raw number. Each test
# checks the shape mirrors what aio-dl.py (grep _merged_parts) makes for the
# primary's download list: same labels, same _merged_parts on a merged run.
# ────────────────────────────────────────────────────────────────────────


def test_collapse_helper_rule_5_synthesizes_merged_parts():
    """A run with no whole chapter (X.1, X.2, X.3 and no X): output is a
    single synthesized dict with chap=floor label and _merged_parts holding
    the original part dicts in ascending order. This is the shape
    _process_chapter_impl iterates when an alt is picked for a primary's
    merged chapter (the angel-next-door ch 29 case)."""
    parts = [_ch("29.2"), _ch("29.1"), _ch("29.3")]  # unsorted input
    out = _collapse_source_for_alignment(parts)
    assert len(out) == 1
    assert out[0]["chap"] == "29"
    mp = out[0].get("_merged_parts")
    assert mp is not None
    assert [p["chap"] for p in mp] == ["29.1", "29.2", "29.3"]


def test_collapse_helper_rule_1_passthrough():
    """A whole number alone: chapter dict passes through
    with chap unchanged; no _merged_parts."""
    out = _collapse_source_for_alignment([_ch("29")])
    assert len(out) == 1
    assert out[0]["chap"] == "29"
    assert "_merged_parts" not in out[0]


def test_collapse_helper_rule_4_singleton_partial_keeps_label():
    """A lone decimal with no whole chapter (29.5): keeps the decimal
    label, no _merged_parts. Aligns with peer sources that also have a
    standalone 29.5 — not with a peer's integer 29."""
    out = _collapse_source_for_alignment([_ch("29.5")])
    assert len(out) == 1
    assert out[0]["chap"] == "29.5"
    assert "_merged_parts" not in out[0]


def test_collapse_helper_uses_the_peers_it_is_given():
    rows = [_ch(x) for x in _KAGURABACHI_8]
    assert [c["chap"] for c in _collapse_source_for_alignment(rows)] == ["8", "8.5"]
    peers = _peers(a=_KAGURABACHI_8, b=_KAGURABACHI_8)
    assert [c["chap"] for c in _collapse_source_for_alignment(rows, peers)] == _KAGURABACHI_8


def test_collapse_helper_rule_3a_drops_decimals():
    """A run beside its whole chapter: only the whole chapter survives
    — decimals are treated as upload fragments of the integer chapter.
    The post-collapse view should be a single dict at the integer."""
    out = _collapse_source_for_alignment(
        [_ch("1"), _ch("1.1"), _ch("1.2"), _ch("1.3")],
    )
    assert len(out) == 1
    assert out[0]["chap"] == "1"
    assert "_merged_parts" not in out[0]


def test_collapse_helper_empty_input():
    assert _collapse_source_for_alignment([]) == []


def test_collapse_helper_preserves_non_chap_fields():
    """The synthesized dict of a merged run carries forward the original
    fields from parts[0] (url, hid, etc.) — handlers downstream depend on
    these to fetch images."""
    parts = [
        {"chap": "1.1", "url": "https://x/1.1", "hid": "abc"},
        {"chap": "1.2", "url": "https://x/1.2", "hid": "def"},
    ]
    out = _collapse_source_for_alignment(parts)
    assert len(out) == 1
    # parts[0] (after sort) is the 1.1 dict
    assert out[0]["url"] == "https://x/1.1"
    assert out[0]["hid"] == "abc"
    # And _merged_parts holds the originals untouched.
    assert out[0]["_merged_parts"][0] is parts[0] or out[0]["_merged_parts"][0]["chap"] == "1.1"


# ────────────────────────────────────────────────────────────────────────
# Collapse-aware align_chapter_lists  (2026-05-29)
#
# The chapter_map's keys depend on collapse_splits when True. This is the
# fix for the bug where mangafire's {29.1, 29.2, 29.3} cluster never
# matched peers' integer 29 (or peers' identical run) at the
# strict-wrapper's chap_float=29.0 lookup. See _collapse_source_for_alignment
# in sites/chapter_merger.py.
# ────────────────────────────────────────────────────────────────────────


def test_align_collapse_rule_5_both_sides_match_at_floor():
    """Same-shape case: both sources emit chapter 29 as {29.1, 29.2, 29.3}
    with no integer 29. With collapse_splits=True, alignment keys them at
    the floor (29.0) so the strict-wrapper's lookup finds the alt; without
    the fix it would key at 29.1/29.2/29.3 separately and the wrapper's
    chap_float=29.0 lookup would miss."""
    primary = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    alt = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    result = align_chapter_lists(
        [("primary", primary), ("alt", alt)],
        collapse_splits=True,
    )
    nums = sorted(e.chapter_num for e in result.chapter_map)
    assert nums == [29.0]
    entry = result.chapter_map[0]
    assert entry.chapter_label == "29"
    sites = {s for s, _ in entry.sources}
    assert sites == {"primary", "alt"}
    # Alt's stored chapter dict carries _merged_parts so a downstream
    # alt-fetch via _process_chapter_impl iterates the parts.
    for site, ch_dict in entry.sources:
        assert ch_dict.get("chap") == "29"
        assert [p["chap"] for p in ch_dict["_merged_parts"]] == [
            "29.1", "29.2", "29.3",
        ]


def test_align_collapse_rule_5_cross_shape_matches_integer_peer():
    """Cross-shape case (the canonical reason for the fix): primary emits
    chapter 29 as the run {29.1, 29.2, 29.3}; alt emits integer 29.
    Both must align at floor 29.0 so the strict-wrapper finds the alt.
    Primary's stored dict carries _merged_parts (for primary-side
    download); alt's stored dict is the integer (no _merged_parts)."""
    primary = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    alt = [_ch("29")]
    result = align_chapter_lists(
        [("primary", primary), ("alt", alt)],
        collapse_splits=True,
    )
    nums = sorted(e.chapter_num for e in result.chapter_map)
    assert nums == [29.0]
    entry = result.chapter_map[0]
    sites = {s for s, _ in entry.sources}
    assert sites == {"primary", "alt"}
    # Primary's stored dict has the synthesized merged-parts shape;
    # alt's stored dict is the raw integer (no _merged_parts).
    for site, ch_dict in entry.sources:
        assert ch_dict.get("chap") == "29"
        if site == "primary":
            assert "_merged_parts" in ch_dict
            assert [p["chap"] for p in ch_dict["_merged_parts"]] == [
                "29.1", "29.2", "29.3",
            ]
        else:
            assert "_merged_parts" not in ch_dict


def test_align_collapse_off_preserves_raw_keying():
    """When collapse_splits=False, the chapter_map keys are the raw
    per-source chapter numbers — same as pre-fix behavior. The run
    on the primary stays as three separate entries; alt's
    integer 29 lands at 29.0 IFF its compatibility with the anchor
    passes the merge-orphans threshold. Here primary is anchor (3 vs 1
    entries) and alt has 0 overlap with primary's {29.1, 29.2, 29.3},
    so compatibility=0 and alt's 29.0 is NOT added as orphan. This is
    the canonical pre-fix shape that motivated collapse-aware alignment."""
    primary = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    alt = [_ch("29")]
    result = align_chapter_lists(
        [("primary", primary), ("alt", alt)],
        collapse_splits=False,
    )
    nums = sorted(e.chapter_num for e in result.chapter_map)
    # Only the primary's raw entries — alt's 29.0 dropped by compatibility
    # threshold. The whole point of the collapse-aware fix is that with
    # collapse_splits=True these collapse to a single 29.0 entry that
    # picks up the alt naturally (see test_align_collapse_rule_5_*).
    assert nums == [29.1, 29.2, 29.3]
    by_num = {e.chapter_num: e for e in result.chapter_map}
    assert {s for s, _ in by_num[29.1].sources} == {"primary"}
    assert {s for s, _ in by_num[29.2].sources} == {"primary"}
    assert {s for s, _ in by_num[29.3].sources} == {"primary"}


def test_align_collapse_off_with_high_compatibility_keeps_alt_orphan():
    """When collapse_splits=False AND the alt's overall overlap with the
    anchor is high enough (≥50%), an integer-29 alt CAN appear as an
    orphan at 29.0 even though mangafire's split shape didn't match.
    This is the historical 'mangafire as anchor, atsumaru's overlap on
    integer chapters carries' shape — but the strict-wrapper lookup at
    chap_float=29.0 (post-merged-group label) still misses because the
    primary's per-source-nums view doesn't have 29.0 either. That bug
    is exactly what collapse_splits=True now fixes."""
    primary = [_ch(str(n)) for n in range(1, 29)] + [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    alt = [_ch(str(n)) for n in range(1, 30)]  # integers 1..29
    result = align_chapter_lists(
        [("primary", primary), ("alt", alt)],
        collapse_splits=False,
    )
    nums = sorted(e.chapter_num for e in result.chapter_map)
    # 29.0 IS in the map (alt orphan, compatibility ~96%).
    assert 29.0 in nums
    assert 29.1 in nums
    assert 29.2 in nums
    assert 29.3 in nums
    by_num = {e.chapter_num: e for e in result.chapter_map}
    assert {s for s, _ in by_num[29.0].sources} == {"alt"}
    assert {s for s, _ in by_num[29.1].sources} == {"primary"}


def test_align_collapse_anchor_pick_uses_collapsed_counts():
    """Anchor pick uses post-collapse group counts so a source with many
    raw split entries doesn't outrank a source with fewer entries but
    more user-facing chapters. Source A has 5 raw entries collapsing to
    2 groups; source B has 3 raw entries that are 3 distinct chapters.
    Anchor should be B (3 collapsed groups > 2)."""
    a = [_ch("1.1"), _ch("1.2"), _ch("1.3"), _ch("2.1"), _ch("2.2")]
    b = [_ch("1"), _ch("2"), _ch("3")]
    result = align_chapter_lists(
        [("a", a), ("b", b)],
        collapse_splits=True,
    )
    # b becomes anchor because it has 3 groups vs a's 2.
    anchor_site = next(
        site for site, d in result.merge_diagnostics.items()
        if d.get("role") == "anchor"
    )
    assert anchor_site == "b"


def test_align_collapse_diagnostics_use_raw_counts():
    """total_chapters and breakdown remain raw-counted regardless of
    collapse_splits, so the UI's "X entries vs Y main" gap stays visible.
    Source A has 5 raw entries that collapse to 2 groups — total_chapters
    must still be 5, and the breakdown must still sum to 5."""
    a = [_ch("1.1"), _ch("1.2"), _ch("1.3"), _ch("2.1"), _ch("2.2")]
    b = [_ch("1"), _ch("2")]
    result = align_chapter_lists(
        [("a", a), ("b", b)],
        collapse_splits=True,
    )
    diag_a = result.merge_diagnostics["a"]
    assert diag_a["total_chapters"] == 5
    # Breakdown should sum to total (every raw chapter lands in exactly
    # one bucket).
    bd = diag_a["breakdown"]
    assert sum(bd.values()) == 5


def test_align_collapse_orphan_path_uses_collapsed_keys():
    """Source B is anchor; source A's collapsed cluster {1.1, 1.2, 1.3} →
    floor 1 should land in anchor_index via the orphan path (because A
    has high compatibility with B for the other chapters), keyed at 1.0
    not 1.1/1.2/1.3. Critical for the case where primary doesn't have
    chapter X but an alt does as a run — the alt's run
    contributes to the chapter_map at the floor."""
    a = [_ch("1.1"), _ch("1.2"), _ch("1.3"), _ch("2"), _ch("3")]
    b = [_ch("2"), _ch("3"), _ch("4"), _ch("5")]
    result = align_chapter_lists(
        [("a", a), ("b", b)],
        collapse_splits=True,
    )
    nums = sorted(e.chapter_num for e in result.chapter_map)
    # b is anchor (4 groups vs a's 3). a's 1 → orphan at floor.
    # Expected: 1, 2, 3, 4, 5 — five floors, no fractional splits.
    assert nums == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_align_collapse_consensus_set_uses_collapsed_floors():
    """consensus_set is keyed at collapsed floors when collapse_splits=True.
    For the canonical case ({29.1, .2, .3} on both sources), consensus is
    {29.0}, not {29.1, 29.2, 29.3}: it sorts whole numbers into the
    breakdown's buckets. Which decimals are kept is PeerEvidence's business."""
    primary = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    alt = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    result = align_chapter_lists(
        [("primary", primary), ("alt", alt)],
        collapse_splits=True,
    )
    assert result.consensus_set == {29.0}
    assert result.consensus_max == 29.0


def test_align_collapse_rule5_breakdown_not_reported_as_dropped():
    """End-to-end regression (2026-05-29 review, Codex P2 'avoid marking
    merged split parts as dropped'): cross-shape case — primary emits
    chapter 29 as {29.1, 29.2, 29.3}, alt emits integer 29. The parts collapse
    to one downloaded chapter 29 (peer-confirmed at floor 29.0), so primary's
    diagnostics must show ONE main chapter + two merged split parts, never
    three dropped fragments. Pre-fix the collapsed consensus_set ({29.0}) made
    each raw .k miss consensus and inflate fragments_dropped, which
    SearchChapterMap renders to the user as lost content."""
    primary = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    alt = [_ch("29")]
    result = align_chapter_lists(
        [("primary", primary), ("alt", alt)],
        collapse_splits=True,
    )
    bd = result.merge_diagnostics["primary"]["breakdown"]
    assert bd["fragments_dropped"] == 0
    assert bd["merged_split_fragments"] == 2
    assert bd["consensus_main"] == 1   # floor 29 confirmed by alt's integer
    # total_chapters stays raw (3) and the breakdown still sums to it.
    assert result.merge_diagnostics["primary"]["total_chapters"] == 3
    assert sum(bd.values()) == 3


def test_align_collapse_off_breakdown_has_no_merged_bucket():
    """Complementary guard (2026-05-29 review, Codex P2 'keep split
    diagnostics raw when collapse is off'): with collapse_splits=False the
    chapter_map keeps 29.1/29.2/29.3 as three separate entries (passthrough
    download) and consensus_set is keyed at the raw parts. The per-source
    breakdown must therefore classify them per-entry — merged_split_fragments
    stays 0 — so the UI never claims a concatenation the download didn't do."""
    primary = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    alt = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    result = align_chapter_lists(
        [("primary", primary), ("alt", alt)],
        collapse_splits=False,
    )
    bd = result.merge_diagnostics["primary"]["breakdown"]
    assert bd["merged_split_fragments"] == 0
    assert bd["consensus_side_stories"] == 3   # raw parts peer-confirmed
    assert bd["fragments_dropped"] == 0
    assert sum(bd.values()) == 3


def test_align_collapse_alts_payload_shape_for_strict_wrapper():
    """End-to-end shape check: when collapse_splits=True and primary has
    a run with no whole chapter while an alt has the same run, the per-chapter
    alternatives_by_chap_num shape (as built by find_alternatives_for_direct_url
    and build_alternatives_from_prefetched) keys at the floor and stores
    the alt's synthesized merged-parts dict.

    This test mirrors what those callers do — iterating chapter_map
    entries, filtering out the primary, and packaging the alt's stored
    chapter dict. _process_chapter_strict's lookup at chap_float=floor
    should now find this entry."""
    primary = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    alt = [_ch("29.1"), _ch("29.2"), _ch("29.3")]
    result = align_chapter_lists(
        [("primary", primary), ("alt", alt)],
        collapse_splits=True,
    )
    alts_by_floor = {}
    for entry in result.chapter_map:
        alts = [
            {"site": site, "chapter": ch_dict}
            for site, ch_dict in entry.sources
            if site != "primary"
        ]
        if alts:
            alts_by_floor[entry.chapter_num] = alts
    # Strict wrapper looks up chap_float=29.0 (from synthesized
    # primary group label "29"). Pre-fix would miss; post-fix hits.
    assert 29.0 in alts_by_floor
    alts_29 = alts_by_floor[29.0]
    assert len(alts_29) == 1
    assert alts_29[0]["site"] == "alt"
    # Alt's chapter dict has _merged_parts so _process_chapter_impl
    # iterates the parts using the swapped-in alt handler.
    assert [p["chap"] for p in alts_29[0]["chapter"]["_merged_parts"]] == [
        "29.1", "29.2", "29.3",
    ]


# ────────────────────────────────────────────────────────────────────────
# Chapters numbered below 1 (item_kinds.is_below_first_chapter): opening
# chapters, never upload fragments, so collapse leaves every one alone. The
# three shapes are Berserk's as each site numbers them (the MangaKatana handler
# now renumbers its own to MangaPill's; the raw form stays as the hard case).
# ────────────────────────────────────────────────────────────────────────

_KATANA = [f"0.{n}" for n in range(1, 17)]                     # 0.1-0.9, 0.10-0.16
_PILL = [f"{n / 100:g}" for n in range(1, 17)]                 # 0.01-0.16, "0.1" for 10
_FIRE = ["0", *_PILL, *(f"0.{n}" for n in range(2, 10))]       # both sets, overlapping
_SPLIT_ZERO = ["0.1", "0.2", "0.3"]
_BELOW_ONE_SHAPES = pytest.mark.parametrize(
    "labels", [_KATANA, _PILL, _FIRE, _SPLIT_ZERO, ["0", "0.1"], ["-1", "-0.5", "0"]],
    ids=["mangakatana", "mangapill", "mangafire", "split-zero", "zero-and-part", "negative"],
)
# No peers; peers with only "chapter 0" (what used to drop the parts); peers that
# list one part.
_PEERS = pytest.mark.parametrize(
    "peers", [None, _peers(a=["0", "1", "2"], b=["0", "1", "2"]), _peers(a=["0.1", "1", "2"])],
    ids=["alone", "silent-peers", "peer-with-a-part"])


@_BELOW_ONE_SHAPES
@_PEERS
def test_below_one_every_entry_is_its_own_group(labels, peers):
    groups = group_chapters_for_download(
        [_ch(x) for x in [*labels, "1", "2"]], peers=peers)
    assert all(len(g.parts) == 1 and g.label == g.parts[0]["chap"] for g in groups)
    assert sorted(g.label for g in groups) == sorted([*labels, "1", "2"])
    nums = [float(g.label) for g in groups]
    assert nums == sorted(nums)


@_BELOW_ONE_SHAPES
@_PEERS
def test_below_one_counts_match_the_groups(labels, peers):
    # Chapters from 1 up bring a kept lone decimal (2.1), a merge (3.x), a drop (5.1) and a side story.
    chapters = [_ch(x) for x in [*labels, "1", "2", "2.1", "3.1", "3.2", "4", "4.5", "5", "5.1", "5.5"]]
    groups = group_chapters_for_download(chapters, peers=peers)
    numbers = [_extract_chapter_num(c["chap"]) for c in chapters]
    main, effective = _classify_main_chapters(numbers, peers=peers)
    assert effective == len(groups)
    assert main == len({int(n) for n in numbers})

    bd = _classify_chapter_breakdown(chapters, consensus_set=None, consensus_max=None, peers=peers)
    assert bd.prologue_count == len(labels)
    assert (bd.fragments_dropped, bd.merged_split_fragments) == (1, 1)
    assert sum(asdict(bd).values()) == len(chapters)
    assert len(chapters) - bd.fragments_dropped - bd.merged_split_fragments == len(groups)


def test_below_one_float_labels_are_formatted():
    groups = group_chapters_for_download([_ch(0.0), _ch(0.1), _ch(0.16)])
    assert [g.label for g in groups] == ["0", "0.1", "0.16"]


def test_below_one_leaves_the_rules_from_one_up_alone():
    labels = ["1", "1.1", "1.2", "2", "2.1", "3.1", "3.2", "4", "4.1", "4.5", "5.2", "5.3", "6.5", "7", "7.2", "7.4"]
    expected = [
        (None, ["1", "2", "2.1", "3", "4", "4.5", "5.2", "5.3", "6.5", "7", "7.4"]),
        (_peers(a=["2", "5"]), ["1", "2", "2.1", "3", "4", "4.5", "5.2", "5.3", "6.5", "7"]),
    ]
    for peers, want in expected:
        for opening in ([], _PILL):
            groups = group_chapters_for_download([_ch(x) for x in opening + labels], peers=peers)
            assert [g.label for g in groups] == opening + want


def test_below_one_aligns_by_number_across_sources():
    a = [_ch(x) for x in [*_PILL, "1", "2"]]
    b = [_ch(x) for x in ["0.01", "0.02", "1", "2"]]
    result = align_chapter_lists([("a", a), ("b", b)], collapse_splits=True)
    assert len(result.chapter_map) == 18
    assert result.consensus_set == {0.01, 0.02, 1.0, 2.0}
    assert result.merge_diagnostics["a"]["effective_chapters"] == 18
    assert result.merge_diagnostics["a"]["breakdown"]["fragments_dropped"] == 0


def test_extract_chapter_num_negative_only_for_a_bare_number():
    assert _extract_chapter_num("-1") == -1.0
    assert _extract_chapter_num("Ch-47") == 47.0
