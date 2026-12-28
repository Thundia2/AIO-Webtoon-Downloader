"""Chapter-list alignment across multiple sources.

Given chapter lists from N different sources for the same series, build a
unified chapter map: chapter_number → list of (source_name, chapter_entry)
sorted by source quality. This uses
*strict label matching* — chapter numbers extracted via regex, sources only
merge into the same map when their chapter-number sets agree closely enough
to be confident the merge is correct.

What this does NOT do (yet):
  - phash verification of actual chapter content (Phase 4b). Without phash,
    we can be fooled by chapter renumbering / season-restart series where
    "Ch 47" on source A is genuinely a different work than "Ch 47" on
    source B. Strict label-match catches the easy cases (cleanly-numbered
    licensed series mirrored across aggregators); phash is needed to catch
    the edge cases.
  - Translation between volume-numbered and absolute-numbered editions
    (e.g., One Piece's "Vol 100 Ch 1003" vs "Ch 1003" from another site).
    Sources that use different numbering schemes will NOT align here; they'll
    each appear as single-source-only entries in the map.

This module also owns the --collapse-splits rules: what happens to the rows a
site lists under one whole number (X, X.1, X.5 ...). They are in one function,
decide_floor (the rules are written out above it), and PeerEvidence is what
other lists of the series say about a decimal.

Cross-file:
  - aio_search_cli.py: build_chapter_map and build_alternatives_from_records
    call align_chapter_lists with the lists a search or a discovery fetched.
  - aio-dl.py: group_chapters_for_download / collapse_chapters for the
    download and for --list-chapters (grep _peer_evidence, _collapsed_listing).
  - UI-source/src/lib/chapterCoverage.js reads merge_diagnostics.
Depends on: item_kinds (numbers below 1), sites/base.py (placeholders).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Set, Tuple

from item_kinds import is_below_first_chapter

from .base import is_placeholder_chapter


# Compiled once. Matches the FIRST decimal-or-integer chapter number in a
# label string. Intentionally not anchored — chapter labels in the wild
# include "Ch 47", "Chapter 47", "047", "Ch.47.5", etc. We just want the
# first numeric token that can act as a chapter ordinal.
_CHAPTER_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")

# A label that is nothing but a negative number. Only then is "-" a sign: in
# "Ch-47" it is a separator.
_NEGATIVE_NUM_RE = re.compile(r"-\d+(?:\.\d+)?")


# ── The --collapse-splits rules ─────────────────────────────────────────────
#
# One place decides what happens to the rows a site lists under one whole
# number X (X, X.1, X.5 ...): decide_floor. Its three readers are
# group_chapters_for_download (what is downloaded), _classify_main_chapters
# (the headline count) and _classify_chapter_breakdown (the UI's chips), so the
# counts shown and the chapters saved cannot drift apart.
#
# The rules, per whole number X >= 1 on the list being collapsed ("the source"):
#   Step 1, the run. Decimals X.1, X.2, X.3 ... from .1 up with no gap, at least
#     two of them, are one chapter cut into upload pieces. So are X.01, X.02 ...
#     from .01 (the number X.1 is that sequence's tenth member: X.09, X.1, X.11).
#       - no X listed: the pieces are merged into one chapter X.
#       - X listed: the pieces are dropped; one is kept when >= 2 peers list it.
#       - X listed but locked, every piece readable: the pieces are the only
#         readable copy, so they are merged as X and the locked row is dropped.
#   Step 2, the other decimals, with X listed or merged:
#       - exactly one: kept, always.
#       - two or more: the keeper is X.5 when listed, else the highest; any
#         other is kept only when >= 2 peers list it. A keeper that is X.1-X.4
#         is dropped when peer data exists and no peer lists it.
#       - X listed, no X.1, and X.2, X.3 ... running without a gap: every one
#         is kept. The shape cannot tell whether X is the whole chapter or its
#         first piece (measured both ways), so nothing is lost.
#   No X and no run: every decimal is kept under its own number.
#   Numbers below 1 never get here (item_kinds.is_below_first_chapter).
#
# Number classes are exact: 8.15 is not "tenth 1", so {8, 8.1, 8.15} has no run.
# Two rows with one value (a site's "8.1" and "8.10"): the first listed wins.
#
# Peers are OTHER lists of the same series (PeerEvidence). They mainly KEEP
# decimals; the one drop they arm is the low keeper's. A peer's decimal that is
# part of that peer's own run does not count: it is the same cut, not a second
# opinion (without this rule one library site would confirm hundreds of pieces).
#
# Plan and measurements: sync-temp/plans/collapse-rules-reference-peers.md.

_EPS = 1e-6

# Why decide_floor dropped a row. UNCONFIRMED_KEEPER is the only drop a list
# read WITHOUT peers would not make, so it is the only one the downloader
# records for the update check (aio-dl.py, grep chapters_skipped_by_peers).
DUPLICATE = "duplicate"
RUN_PIECE = "run_piece"
NOT_KEEPER = "not_keeper"
UNCONFIRMED_KEEPER = "unconfirmed_keeper"
REPLACED_BY_PIECES = "replaced_by_pieces"

# (chapter number, the caller's payload, is a placeholder). The payload is a
# chapter dict for the download path and None for the counting readers.
Entry = Tuple[float, Any, bool]


def _key(num: float) -> float:
    """One spelling of a chapter number for set membership (absorbs float drift)."""
    return round(float(num), 6)


def _piece_index(num: float, floor: int, scale: int) -> Optional[int]:
    """k when ``num`` is exactly ``floor + k/scale`` with 1 <= k < scale, else None.
    scale 10 reads tenths (8.3 -> 3), scale 100 hundredths (8.03 -> 3, 8.1 -> 10)."""
    x = (num - floor) * scale
    k = int(round(x))
    return k if 1 <= k < scale and abs(x - k) < _EPS * scale else None


def _run_keys(decimals: Iterable[float], floor: int) -> Set[float]:
    """The decimals of one floor that are upload pieces by shape: a sequence
    from .1 (or from .01) with no gap and at least two members. Both sequences
    are looked for over all the decimals, so X.1 can close the hundredths
    sequence (X.09, X.10) and open the tenths one."""
    out: Set[float] = set()
    decimals = list(decimals)
    for scale in (10, 100):
        at: Dict[int, float] = {}
        for v in decimals:
            k = _piece_index(v, floor, scale)
            if k is not None:
                at.setdefault(k, _key(v))
        n = 0
        while n + 1 in at:
            n += 1
        if n >= 2:
            out.update(at[k] for k in range(1, n + 1))
    return out


def decimal_evidence(numbers: Iterable[float]) -> FrozenSet[float]:
    """What one list says about decimals, as a peer: its decimals from 1 up,
    minus the pieces of its own runs (see the header: the same cut is not a
    second opinion)."""
    by_floor: Dict[int, List[float]] = {}
    for n in numbers:
        if n is None or n != n or is_below_first_chapter(n) or n == int(n):
            continue
        by_floor.setdefault(int(n), []).append(n)
    out: Set[float] = set()
    for floor, decimals in by_floor.items():
        run = _run_keys(decimals, floor)
        out.update(k for k in map(_key, decimals) if k not in run)
    return frozenset(out)


@dataclass(frozen=True)
class PeerEvidence:
    """The other lists of a series, as evidence about the source's decimals.

    ``site_decimals``: per OTHER site whose list was read and is not empty, its
    decimal_evidence (possibly empty: a site that lists no decimal is still a
    peer, and its silence is what arms the low keeper's drop).
    ``reference``: the same for the chapter-number reference sources together
    (MangaUpdates and the like; one peer however many answered), None when none
    was asked or none answered. It overrules nothing: it weighs 2 only when it
    is the only peer present, so that alone it can keep a decimal.

    Built by align_chapter_lists (per site, for the search's chapter map) and by
    aio-dl.py (for the download; grep _peer_evidence).
    """
    site_decimals: Mapping[str, FrozenSet[float]] = field(default_factory=dict)
    reference: Optional[FrozenSet[float]] = None

    @classmethod
    def from_lists(
        cls,
        lists: Mapping[str, Iterable[float]],
        *,
        exclude: Iterable[str] = (),
        reference: Optional[Iterable[float]] = None,
    ) -> "PeerEvidence":
        """``lists``: every row's number per site (locked rows included: a
        chapter a site lists but cannot serve still exists). ``exclude``: the
        source itself. Empty lists are no peers."""
        skip = set(exclude)
        sites = {}
        for site, numbers in lists.items():
            numbers = [n for n in numbers if n is not None]
            if site not in skip and numbers:
                sites[site] = decimal_evidence(numbers)
        return cls(sites, None if reference is None else decimal_evidence(reference))

    def weight(self, num: float) -> int:
        """How many peers list ``num``."""
        k = _key(num)
        w = sum(1 for decimals in self.site_decimals.values() if k in decimals)
        if self.reference is not None and k in self.reference:
            w += 1 if self.site_decimals else 2
        return w

    def known(self) -> bool:
        """Is there any peer data at all?"""
        return bool(self.site_decimals) or self.reference is not None


@dataclass
class FloorDecision:
    """decide_floor's answer for one whole number. Every input entry is in
    exactly one of ``whole`` / ``merged`` / ``kept`` / ``dropped``."""
    floor: int
    whole: Optional[Entry] = None          # X itself, kept as chapter X
    merged: List[Entry] = field(default_factory=list)   # pieces that together are chapter X
    kept: List[Entry] = field(default_factory=list)     # decimals kept under their own number
    dropped: List[Tuple[Entry, str]] = field(default_factory=list)  # (entry, reason constant)

    @property
    def has_main(self) -> bool:
        return self.whole is not None or bool(self.merged)


def decide_floor(floor: int, entries: Iterable[Entry], peers: Optional[PeerEvidence] = None) -> FloorDecision:
    """Apply the rules in this section's header to the rows of one whole number
    (``int(value) == floor`` for every entry, floor >= 1). ``peers`` None is a
    list read alone. ``merged`` and ``kept`` come back in ascending order."""
    d = FloorDecision(floor=floor)
    unique: Dict[float, Entry] = {}
    for e in sorted(entries, key=lambda e: e[0]):  # stable: of two rows with one value the first listed wins
        if _key(e[0]) in unique:
            d.dropped.append((e, DUPLICATE))
        else:
            unique[_key(e[0])] = e
    whole = unique.pop(_key(floor), None)
    decimals = list(unique.values())
    run_keys = _run_keys((e[0] for e in decimals), floor)
    run = [e for e in decimals if _key(e[0]) in run_keys]
    others = [e for e in decimals if _key(e[0]) not in run_keys]
    weight = peers.weight if peers is not None else (lambda _num: 0)
    known = peers is not None and peers.known()

    if whole is None and not run:
        d.kept = others
        return d
    if whole is None:
        d.merged = run
    elif run and whole[2] and not any(e[2] for e in run):
        d.merged = run
        d.dropped.append((whole, REPLACED_BY_PIECES))
    else:
        d.whole = whole
        for e in run:
            if weight(e[0]) >= 2:
                d.kept.append(e)
            else:
                d.dropped.append((e, RUN_PIECE))
        tenths = {_piece_index(e[0], floor, 10): e for e in others}
        if not run and 2 in tenths and 3 in tenths:
            # X, X.2, X.3 ... with no X.1: every row kept (see the header).
            k = 2
            while k in tenths:
                d.kept.append(tenths[k])
                others.remove(tenths[k])
                k += 1

    if len(others) <= 1:
        d.kept.extend(others)
    else:
        five = next((e for e in others if _piece_index(e[0], floor, 10) == 5), None)
        keeper = five if five is not None else others[-1]
        for e in others:
            if e is keeper:
                low = five is None and _piece_index(e[0], floor, 10) in (1, 2, 3, 4)
                if low and known and weight(e[0]) == 0:
                    d.dropped.append((e, UNCONFIRMED_KEEPER))
                else:
                    d.kept.append(e)
            elif weight(e[0]) >= 2:
                d.kept.append(e)
            else:
                d.dropped.append((e, NOT_KEEPER))
    d.kept.sort(key=lambda e: e[0])
    return d


@dataclass
class ChapterMapEntry:
    """One row of the aligned chapter map: a single chapter number + the list
    of sources that have it.

    `sources` is a list of (site_name, chapter_dict). chapter_dict is the
    handler's native chapter representation (the same dict shape returned by
    handler.get_chapters), so callers can pass it back to handler.get_chapter_images
    without further transformation.
    """
    chapter_num: float
    chapter_label: str  # human-readable label from the first source that had this chapter
    sources: List[Tuple[str, Dict]] = field(default_factory=list)

    def has_site(self, site: str) -> bool:
        return any(s[0] == site for s in self.sources)


@dataclass
class AlignmentResult:
    """Outcome of aligning chapter lists across multiple sources.

    `chapter_map` is the aligned data — each chapter number paired with every
    source that has it. Caller decides per-chapter which source to download
    from based on its own ranking.

    `unmergeable_sources` is the list of sources whose chapter-number sets
    diverged too much from the anchor to merge confidently — they appear in
    the map ONLY for chapters that overlap with the anchor's chapter set.
    Per-source notes about why each source diverged (what fraction of chapters
    overlapped) are in `merge_diagnostics` for the JSON output.

    `collapse_splits_applied`: whether the lists were collapsed before they
    were aligned (--collapse-splits). When they were, `chapter_map` holds what
    each source's download keeps (see `_collapse_source_for_alignment`); when
    not, every numbered row.

    `consensus_set` is the set of chapter numbers that >= 2 sources have in
    `chapter_map`. It sorts whole numbers into the breakdown's buckets
    (`_classify_chapter_breakdown`). It does NOT decide which decimals the
    collapse keeps: that is `PeerEvidence`, built from the raw lists.
    Empty when only one source contributed.

    `consensus_max` is the highest chapter number in `consensus_set`, or
    None when consensus is empty. Used to distinguish "source-only latest"
    (legitimate fresh chapters above the peer-confirmed range) from
    "source-only orphan" (suspicious mid-range chapters peers don't have).

    `peer_numbers`: per site with a non-empty list, every row's number
    (ascending), the raw material of `PeerEvidence.from_lists`. aio-dl.py builds
    the download's evidence from it (grep _peer_evidence).
    """
    chapter_map: List[ChapterMapEntry]
    merge_diagnostics: Dict[str, Dict] = field(default_factory=dict)
    collapse_splits_applied: bool = True
    consensus_set: Set[float] = field(default_factory=set)
    consensus_max: Optional[float] = None
    peer_numbers: Dict[str, List[float]] = field(default_factory=dict)


@dataclass
class ChapterBreakdown:
    """Per-source classification of a chapter list using cross-source consensus
    as ground truth. Computed by ``_classify_chapter_breakdown``; surfaced in
    ``merge_diagnostics[site]['breakdown']`` regardless of collapse state.

    Buckets are MUTUALLY EXCLUSIVE — every chapter falls into exactly one.
    Sum of all fields == count of chapters in this source's get_chapters
    output (including unparseable). The UI renders these as separate sub-
    labels alongside the main count so users can see where the "X main" /
    "Y entries" gap comes from.

    Bucket semantics (the routing is in _classify_chapter_breakdown; the
    decimal rules are decide_floor's):
      consensus_main           — a chapter X >= 1 (listed, or merged from pieces) that >= 2 sources have; every X when there is no consensus
      source_only_latest       — a chapter X above consensus_max that only this source has (a fresh release)
      source_only_orphans      — a chapter X within the consensus range that only this source has (kept, flagged)
      consensus_side_stories   — a kept decimal another list also has
      safe_decimals            — a kept decimal only this source has
      prologue_count           — a number below 1 (grep is_below_first_chapter; always kept)
      merged_split_fragments   — the further pieces of a run merged into chapter X ({X.1, X.2, X.3} with no X: one chapter, two here). Kept content.
      fragments_dropped        — a row the collapse drops: a run's piece beside its whole chapter, a decimal that is not the keeper, an unconfirmed low keeper, a second row of one number
      unparseable_passthrough  — a label without a number (oneshots, omakes by name)

    It exists beside _classify_main_chapters' single count so the UI can say
    where the gap between "X main" and "Y entries" comes from. Both read
    decide_floor, as the download does, so the three always agree.

    Cross-file: UI-source/src/lib/chapterCoverage.js buildBuckets turns
    ``breakdown`` into chips. aio_search_cli.py serializes the dataclass
    via dataclasses.asdict() into the winner_chapter_map JSON.
    """
    # MAIN — counted toward the "X main" headline
    consensus_main: int = 0
    source_only_latest: int = 0
    # EXTRAS — kept as content, shown in a separate UI sub-label
    consensus_side_stories: int = 0
    safe_decimals: int = 0
    prologue_count: int = 0
    # MERGED — the further pieces of a run that became one chapter. Kept content.
    merged_split_fragments: int = 0
    # SUSPICIOUS — kept but flagged
    source_only_orphans: int = 0
    # DROPPED when collapse is on (an advisory tally when it is off)
    fragments_dropped: int = 0
    # PASSTHROUGH — non-numeric labels (oneshots, omakes by name only)
    unparseable_passthrough: int = 0


def _floors(numbers: Iterable[float]) -> Dict[int, List[float]]:
    """Numbers from 1 up, by whole number."""
    by_floor: Dict[int, List[float]] = {}
    for n in numbers:
        if not is_below_first_chapter(n):
            by_floor.setdefault(int(n), []).append(n)
    return by_floor


def _classify_main_chapters(
    numbers,
    *,
    collapse_splits: bool = True,
    peers: Optional[PeerEvidence] = None,
) -> Tuple[int, int]:
    """(unique_main_chapters, effective_chapters) of one list's chapter numbers.

    ``unique_main_chapters``: distinct int() values, however each is cut up.
    The UI's "X main".
    ``effective_chapters``: how many chapters a download of this list saves.
    With ``collapse_splits`` it is what decide_floor keeps per whole number
    (see the rules above it), with ``peers`` as the download would have them;
    without, ``len(numbers)``. Numbers below 1 each count once and never
    collapse (grep is_below_first_chapter); together they are one main chapter.

    Examples (collapse on, no peers):
      {1, 2, 3}             -> (3, 3)
      {1.1, 1.2, 1.3, 1.4}  -> (1, 1)   pieces merged into chapter 1
      {1, 1.1, 1.2, 1.3}    -> (1, 1)   pieces dropped beside the whole
      {4, 4.5}              -> (1, 2)   a lone decimal is always kept
      {8, 8.1, 8.5}         -> (1, 2)   8.5 is the keeper; 8.1 needs two peers
      {1.5, 1.6}            -> (1, 2)   no chapter 1 and no run: both kept

    Readers: align_chapter_lists (merge_diagnostics) and, through it,
    UI-source/src/lib/chapterCoverage.js.
    """
    if not numbers:
        return 0, 0
    unique_main = len({int(n) for n in numbers})
    if not collapse_splits:
        return unique_main, len(numbers)
    effective = sum(1 for n in numbers if is_below_first_chapter(n))
    for floor, group in _floors(numbers).items():
        d = decide_floor(floor, [(n, None, False) for n in group], peers)
        effective += (1 if d.has_main else 0) + len(d.kept)
    return unique_main, effective


def _classify_chapter_breakdown(
    chapters: List[Dict],
    consensus_set: Optional[Set[float]],
    consensus_max: Optional[float],
    collapse_splits: bool = True,
    peers: Optional[PeerEvidence] = None,
) -> ChapterBreakdown:
    """Route each chapter dict of one list into exactly one ChapterBreakdown bucket.

    Decimals follow decide_floor with the same ``peers`` the download would
    have, so the chips say what a download of this list does:
      - the chapter X of a whole number (listed, or merged from pieces) goes to
        consensus_main / source_only_latest / source_only_orphans by
        ``consensus_set`` (whole-number agreement between the collapsed lists);
      - the further pieces of a merged run -> merged_split_fragments;
      - a kept decimal -> consensus_side_stories when another list has it
        (``consensus_set`` or a peer), else safe_decimals;
      - a dropped row -> fragments_dropped.
    With ``collapse_splits`` False nothing is merged or dropped by the download:
    pieces of a would-be merge are counted as kept decimals, and
    fragments_dropped is the advisory "would be dropped" tally the UI shows
    muted (chapterCoverage.js buildBuckets).

    ``consensus_set`` empty or None: every whole number is consensus_main (there
    is nothing to call it an orphan against).
    """
    bd = ChapterBreakdown()
    has_consensus = bool(consensus_set)

    def _bucket_main(value: float) -> None:
        if not has_consensus or value in consensus_set:
            bd.consensus_main += 1
        elif consensus_max is not None and value > consensus_max:
            bd.source_only_latest += 1
        else:
            bd.source_only_orphans += 1

    def _bucket_decimal(num: float) -> None:
        confirmed = (has_consensus and num in consensus_set) or (peers is not None and peers.weight(num) >= 1)
        if confirmed:
            bd.consensus_side_stories += 1
        else:
            bd.safe_decimals += 1

    by_floor: Dict[int, List[Entry]] = {}
    for ch in chapters:
        num = _extract_chapter_num(ch.get("chap"))
        if num is None:
            bd.unparseable_passthrough += 1
        elif is_below_first_chapter(num):
            bd.prologue_count += 1
        else:
            by_floor.setdefault(int(num), []).append((num, ch, False))

    for floor, entries in by_floor.items():
        d = decide_floor(floor, entries, peers)
        if d.whole is not None:
            _bucket_main(float(floor))
        if d.merged and collapse_splits:
            _bucket_main(float(floor))
            bd.merged_split_fragments += len(d.merged) - 1
        elif d.merged:
            for num, _ch, _locked in d.merged:
                _bucket_decimal(num)
        for num, _ch, _locked in d.kept:
            _bucket_decimal(num)
        bd.fragments_dropped += len(d.dropped)
    return bd


def _extract_chapter_num(label) -> Optional[float]:
    """Return the first numeric token in a chapter label as a float, or None.

    Handles:
      - "Chapter 47" → 47.0
      - "Ch 47.5" → 47.5
      - "047" → 47.0
      - "-1" → -1.0 (a bare negative number only; "Ch-47" → 47.0)
      - "Vol 5 Ch 47" → 5.0 (NOT 47.0 — we take the FIRST token; this is a
        known limitation that biases volume-numbered series to use volume as
        chapter ordinal. Strict label-match treats this as expected behavior:
        sources that differ on volume-vs-absolute will simply not align, and
        the user gets independent per-source listings).
      - non-numeric labels (oneshot, omake, side-story-1.5) → None for
        non-numeric, .5 chapters → 0.5
      - None / empty → None
    """
    if label is None:
        return None
    if isinstance(label, (int, float)):
        try:
            return float(label)
        except (ValueError, TypeError):
            return None
    s = str(label).strip()
    if not s:
        return None
    if _NEGATIVE_NUM_RE.fullmatch(s):
        return float(s)
    m = _CHAPTER_NUM_RE.search(s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


# Threshold for declaring a source "compatible" with the anchor for merge
# purposes. If the fraction of source's chapters that have a numeric match in
# the anchor's chapter-number set is below this, we consider the source's
# numbering system incompatible (e.g., season-restart series where source B
# numbers from 1 again while source A continues from 60+) and don't merge it
# beyond the overlapping range.
DEFAULT_COMPATIBILITY_THRESHOLD = 0.5


def align_chapter_lists(
    sources_with_chapters: List[Tuple[str, List[Dict]]],
    *,
    compatibility_threshold: float = DEFAULT_COMPATIBILITY_THRESHOLD,
    collapse_splits: bool = True,
    evidence_numbers: Optional[Mapping[str, Iterable[float]]] = None,
    reference: Optional[Iterable[float]] = None,
) -> AlignmentResult:
    """Align chapter lists across multiple sources via strict label-match.

    Args:
      sources_with_chapters: list of (site_name, chapter_dicts) tuples.
        chapter_dicts is whatever handler.get_chapters returns — typically
        a list of dicts with at least a 'chap' key (chapter label/number).
        Source order is the orchestrator's quality ranking (best first), but
        we pick the anchor as the source with the MOST chapters since the
        top-ranked source can be incomplete (DMCA-affected MangaDex with 1
        chapter, or get_chapters parse failures returning 0 entries). When
        ``collapse_splits=True``, "most chapters" means most post-collapse
        groups (so a 290-raw-row source dominated by sequential splits
        doesn't outrank a 119-row source with cleanly numbered integers
        covering the same canonical chapters).
      compatibility_threshold: minimum fraction of source's chapters that
        must overlap with the anchor's chapter-number set for a full merge.
        Sources below this threshold are partially merged (they appear in
        the map ONLY for chapter numbers that match anchor entries).
        Measured against post-collapse groups when ``collapse_splits=True``.
      collapse_splits: when True (default), each source's list is collapsed
        (``_collapse_source_for_alignment``) BEFORE the map is built, with the
        other sources as its peers, so the map holds what each source's
        download keeps: a run {X.1, X.2, X.3} on one source meets a plain X on
        another at X, and its ``sources`` entry is the synthesized dict with
        ``_merged_parts``, which ``_process_chapter_impl`` iterates.
        When False, the keys are every source's raw chapter numbers.

        Diagnostics (``total_chapters``, ``breakdown``) are ALWAYS computed
        from the raw per-source lists, so the UI's "total entries" vs
        "effective chapters" gap stays visible.
      evidence_numbers: per site, every row's number INCLUDING the rows the
        site lists but cannot serve, where the caller has them (the chapter
        lists handed in are often readable rows only: aio_search_cli records).
        A site not named here gives the numbers of its ``chapter_dicts``.
        They are the peers' side of the collapse rules (``PeerEvidence``).
      reference: the chapter numbers of the reference sources together, or
        None (``PeerEvidence.reference``).

    Returns:
      AlignmentResult with chapter_map (list of ChapterMapEntry sorted by
      chapter_num ascending), merge_diagnostics per source, and a
      `collapse_splits_applied` field reflecting the input flag.

    The anchor source's chapter set is the canonical chapter list. Other
    sources contribute to existing entries when their chapter numbers match.
    Numbers present only in the anchor → single-source entries.
    Numbers present only in non-anchor sources → orphan entries (only added
    if the source's overall compatibility is above threshold).

    """
    if not sources_with_chapters:
        return AlignmentResult(
            chapter_map=[],
            merge_diagnostics={},
            collapse_splits_applied=collapse_splits,
            consensus_set=set(),
            consensus_max=None,
        )

    # Three views per source:
    #   per_source_raw_nums  raw {number: chapter dict}, first row of a number
    #     wins. Diagnostics only (total_chapters, breakdown), so the UI's
    #     entries-vs-chapters gap stays visible whatever collapse_splits is.
    #   peer_numbers         every row's number, for the peers' evidence.
    #   per_source_groups    what is aligned: with collapse_splits each list as
    #     its own download keeps it (peers included), else the raw view.
    per_source_raw_nums: Dict[str, Dict[float, Dict]] = {}
    peer_numbers: Dict[str, List[float]] = {}
    for site_name, chapters in sources_with_chapters:
        raw_nums: Dict[float, Dict] = {}
        for ch in (chapters or []):
            num = _extract_chapter_num(ch.get("chap"))
            if num is None:
                continue
            if num in raw_nums:
                continue
            raw_nums[num] = ch
        per_source_raw_nums[site_name] = raw_nums
        given = (evidence_numbers or {}).get(site_name)
        listed = {n for n in (given if given is not None else raw_nums) if n is not None}
        if listed:  # two lists of one site are one peer
            peer_numbers[site_name] = sorted(listed | set(peer_numbers.get(site_name, ())))

    def _peers_of(site: str) -> PeerEvidence:
        return PeerEvidence.from_lists(peer_numbers, exclude=(site,), reference=reference)

    per_source_groups: Dict[str, Dict[float, Dict]] = {}
    for site_name, chapters in sources_with_chapters:
        if collapse_splits:
            group_nums: Dict[float, Dict] = {}
            for ch in _collapse_source_for_alignment(chapters or [], _peers_of(site_name)):
                num = _extract_chapter_num(ch.get("chap"))
                if num is None or num in group_nums:
                    continue
                group_nums[num] = ch
            per_source_groups[site_name] = group_nums
        else:
            per_source_groups[site_name] = per_source_raw_nums[site_name]

    # Pick anchor by largest GROUP set (post-collapse when collapse=True;
    # raw otherwise — same as per_source_groups in that case). Breaks ties
    # by orchestrator order (lower index = higher quality rank). A source
    # returning 0 chapters (handler parse failure, DMCA hollowing) cannot
    # be a useful anchor.
    def _anchor_priority(idx_and_pair):
        idx, (site, _) = idx_and_pair
        return (-len(per_source_groups.get(site, {})), idx)

    indexed = list(enumerate(sources_with_chapters))
    indexed.sort(key=_anchor_priority)
    anchor_idx, (anchor_site, _) = indexed[0]

    # Reorder so anchor is first; the rest stay in original orchestrator order.
    reordered = [sources_with_chapters[anchor_idx]] + [
        sources_with_chapters[i] for i in range(len(sources_with_chapters)) if i != anchor_idx
    ]
    sources_with_chapters = reordered
    anchor_site, _ = sources_with_chapters[0]

    # Seed anchor_index from the anchor's GROUP map. When collapse_splits=True
    # and the anchor has a merged run, ch here is the synthesized
    # {chap=label, _merged_parts=[…]} dict so downstream alt selection feeds
    # _process_chapter_impl's _merged_parts iterator with the right shape.
    anchor_index: Dict[float, ChapterMapEntry] = {}
    for num, ch in per_source_groups[anchor_site].items():
        label = str(ch.get("chap") or "").strip() or f"{num:g}"
        anchor_index[num] = ChapterMapEntry(
            chapter_num=num,
            chapter_label=label,
            sources=[(anchor_site, ch)],
        )

    # Track per-source overlap / compatibility / skipped_reason now;
    # _classify_main_chapters + breakdown computation is deferred until
    # AFTER consensus is known so the diagnostic counts incorporate it.
    # Overlap + compatibility are measured against per_source_groups (the
    # alignment view) — denominator is collapsed groups when collapse=True,
    # matching the merge decision's granularity.
    per_source_meta: Dict[str, Dict] = {
        anchor_site: {
            "overlap": len(anchor_index),
            "compatibility": 1.0,
            "role": "anchor",
            "skipped_reason": None,
        }
    }

    # Process remaining sources: compute overlap, merge into anchor_index.
    for site_name, _chapters in sources_with_chapters[1:]:
        source_groups = per_source_groups[site_name]
        if not source_groups:
            per_source_meta[site_name] = {
                "overlap": 0,
                "compatibility": 0.0,
                "role": "alternative",
                "skipped_reason": "empty chapter list",
            }
            continue

        overlap = len([n for n in source_groups if n in anchor_index])
        compatibility = overlap / len(source_groups)
        merge_orphans = compatibility >= compatibility_threshold
        per_source_meta[site_name] = {
            "overlap": overlap,
            "compatibility": compatibility,
            "role": "alternative",
            "skipped_reason": (
                None if merge_orphans else (
                    f"compatibility {compatibility:.0%} below "
                    f"{compatibility_threshold:.0%} threshold; only "
                    "overlapping chapters merged"
                )
            ),
        }

        # Always merge overlapping chapters — definitionally a safe match
        # per number. Non-overlapping chapters are added as orphan entries
        # ONLY if compatibility is above threshold, signaling the source
        # uses the same numbering scheme.
        for num, ch in source_groups.items():
            if num in anchor_index:
                anchor_index[num].sources.append((site_name, ch))
            elif merge_orphans:
                label = str(ch.get("chap") or "").strip() or f"{num:g}"
                anchor_index[num] = ChapterMapEntry(
                    chapter_num=num,
                    chapter_label=label,
                    sources=[(site_name, ch)],
                )

    # Consensus: the numbers >= 2 sources have in the map. With collapse_splits
    # the map holds collapsed lists, so a merged run counts at its chapter X.
    # It sorts whole numbers into the breakdown's buckets; which decimals are
    # kept is PeerEvidence's business, not this set's.
    source_counts: Dict[float, int] = {}
    for entry in anchor_index.values():
        source_counts[entry.chapter_num] = len(entry.sources)
    consensus_set: Set[float] = {n for n, c in source_counts.items() if c >= 2}
    consensus_max: Optional[float] = max(consensus_set) if consensus_set else None

    # Per-source diagnostics, from the RAW list with the source's own peers:
    # the same decide_floor answers its download gets.
    diagnostics: Dict[str, Dict] = {}
    for site_name, meta in per_source_meta.items():
        raw_nums = per_source_raw_nums[site_name]
        unique_main, effective = _classify_main_chapters(
            list(raw_nums.keys()),
            collapse_splits=collapse_splits,
            peers=_peers_of(site_name),
        )
        breakdown = _classify_chapter_breakdown(
            list(raw_nums.values()),
            consensus_set=consensus_set,
            consensus_max=consensus_max,
            collapse_splits=collapse_splits,
            peers=_peers_of(site_name),
        )
        diag: Dict = {
            "role": meta["role"],
            "total_chapters": len(raw_nums),
            "unique_main_chapters": unique_main,
            "effective_chapters": effective,
            "matched_with_anchor": meta["overlap"],
            "compatibility": round(meta["compatibility"], 3),
            "breakdown": asdict(breakdown),
            "consensus_threshold_sources": 2,
        }
        if meta["skipped_reason"]:
            diag["skipped_reason"] = meta["skipped_reason"]
        diagnostics[site_name] = diag

    # Within each chapter row, prefer official-tagged sources. Stable sort
    # preserves the orchestrator's quality ranking for ties (both within
    # the official group and within the non-official group). `is_official`
    # is a chapter-dict field populated by handlers that match against
    # sites/official_publishers.json (currently mangadex.py via
    # _publishers.lookup_publisher; other handlers leave the field unset
    # and naturally fall to the non-official bucket). Catches the
    # licensed-but-DMCA-hollowed case where the few chapters MangaDex
    # retains are the official MangaPlus translation — they should rank
    # above fan scans of the same chapter number even when MangaDex's
    # measured img_quality is lower than the fan source's.
    for entry in anchor_index.values():
        entry.sources.sort(
            key=lambda s: 0 if (s[1].get("is_official") is True) else 1
        )

    # Sort the map by chapter number ascending.
    chapter_map = sorted(anchor_index.values(), key=lambda e: e.chapter_num)
    return AlignmentResult(
        chapter_map=chapter_map,
        merge_diagnostics=diagnostics,
        collapse_splits_applied=collapse_splits,
        consensus_set=consensus_set,
        consensus_max=consensus_max,
        peer_numbers=peer_numbers,
    )


@dataclass
class ChapterGroup:
    """A unit for the download loop: one row of the list (``parts`` has one
    chapter dict), or a run of upload pieces merged into one chapter (label =
    the whole number, ``parts`` = the pieces in order, whose pages are
    concatenated).

    Built by collapse_chapters. The download loop treats ``len(parts) == 1``
    as an ordinary chapter saved under ``label``.
    """
    label: str
    parts: List[Dict] = field(default_factory=list)


def _format_chapter_label(num: float) -> str:
    """Render a chapter number for human-readable output. Integer-valued
    floats lose their decimal (1.0 → "1"); fractional values render as
    decimals (1.5 → "1.5"). Trailing zeros stripped.
    """
    if num == int(num):
        return str(int(num))
    s = f"{num:.10f}".rstrip("0").rstrip(".")
    return s


@dataclass
class Collapsed:
    """collapse_chapters' answer: the download groups in order, and every row
    the rules dropped as (chapter dict, the row's label, reason constant)."""
    groups: List[ChapterGroup] = field(default_factory=list)
    dropped: List[Tuple[Dict, str, str]] = field(default_factory=list)


def collapse_chapters(chapters: List[Dict], peers: Optional[PeerEvidence] = None) -> Collapsed:
    """One list under --collapse-splits: decide_floor per whole number (the
    rules are in the header above it), as download groups.

    Order: numbers below 1 (each its own group under the handler's own label,
    so "0.1" and "0.10" stay two; item_kinds.is_below_first_chapter), then per
    whole number the chapter X and its kept decimals ascending, then the rows
    without a number, unchanged, so they are never silently lost.

    Labels: chapter X is ``str(X)``, also when it is merged from pieces; a kept
    decimal is its number (_format_chapter_label). A decimal is never labelled
    with the whole number: the temp folder ``ch_<label>`` would then be taken
    for a real chapter X on resume.

    A group with several parts is a merged run: the caller concatenates the
    parts' pages in order (aio-dl.py, grep _merged_parts).
    """
    out = Collapsed()
    by_floor: Dict[int, List[Entry]] = {}
    below_first: List[Tuple[float, Dict]] = []
    unparseable: List[Dict] = []
    for ch in chapters:
        num = _extract_chapter_num(ch.get("chap"))
        if num is None:
            unparseable.append(ch)
        elif is_below_first_chapter(num):
            below_first.append((num, ch))
        else:
            by_floor.setdefault(int(num), []).append((num, ch, is_placeholder_chapter(ch)))

    for num, ch in sorted(below_first, key=lambda x: x[0]):
        chap = ch["chap"]
        out.groups.append(ChapterGroup(
            label=chap if isinstance(chap, str) else _format_chapter_label(num), parts=[ch]))

    for floor in sorted(by_floor):
        d = decide_floor(floor, by_floor[floor], peers)
        if d.merged:
            out.groups.append(ChapterGroup(label=str(floor), parts=[e[1] for e in d.merged]))
        elif d.whole is not None:
            out.groups.append(ChapterGroup(label=str(floor), parts=[d.whole[1]]))
        for num, ch, _locked in d.kept:
            out.groups.append(ChapterGroup(label=_format_chapter_label(num), parts=[ch]))
        for (num, ch, _locked), reason in d.dropped:
            out.dropped.append((ch, _format_chapter_label(num), reason))

    for ch in unparseable:
        out.groups.append(ChapterGroup(label=str(ch.get("chap") or "?"), parts=[ch]))
    return out


def asks_for_evidence(chapters: List[Dict]) -> bool:
    """Could other lists change what the rules do with this one? True when a list read
    alone drops a run piece or a decimal that is not the keeper: two peers would keep it
    (and where there is such a decimal there is the keeper peers may drop). A third of a
    library's series asked (measured 2026-12). Reader: sites/chapter_reference.py's
    callers, which ask the reference sources only then."""
    return any(why in (RUN_PIECE, NOT_KEEPER) for _ch, _label, why in collapse_chapters(chapters).dropped)


def group_chapters_for_download(
    chapters: List[Dict],
    *,
    collapse_splits: bool = True,
    peers: Optional[PeerEvidence] = None,
) -> List[ChapterGroup]:
    """The groups the download loop works through. With ``collapse_splits``
    they are collapse_chapters' (which see); without, one group per row under
    its own label, nothing merged or dropped, ``peers`` unused.

    Callers: aio-dl.py's chapter selection and --list-chapters
    (_collapsed_listing), aio_search_cli._locked_numbers,
    _collapse_source_for_alignment below. A caller that needs to know what was
    dropped and why calls collapse_chapters itself.
    """
    if not chapters:
        return []
    if not collapse_splits:
        return [
            ChapterGroup(label=str(ch.get("chap") or ""), parts=[ch])
            for ch in chapters
        ]
    return collapse_chapters(chapters, peers).groups


def _collapse_source_for_alignment(chapters: List[Dict], peers: Optional[PeerEvidence] = None) -> List[Dict]:
    """One source's list as the download would work through it, for
    align_chapter_lists under ``collapse_splits``: sources then match at the
    chapter the reader sees, so a site that lists chapter 29 as {29.1, 29.2,
    29.3} meets a site that lists a plain 29.

    ``peers`` is the evidence that source's own download would have (the other
    lists' raw decimals), so the aligned map holds exactly what each source
    keeps: a decimal kept because two peers list it is in the map, and so has
    alternatives.

    Each dict is a shape the download already handles: a single row unchanged
    (``chap`` set to the group label where they differ), or for a merged run
    ``{**parts[0], "chap": label, "_merged_parts": parts}``, the same synthesis
    aio-dl.py makes for the primary (grep _merged_parts), which
    _process_chapter_impl iterates part by part.
    """
    if not chapters:
        return []
    collapsed: List[Dict] = []
    for group in group_chapters_for_download(chapters, collapse_splits=True, peers=peers):
        if len(group.parts) == 1:
            ch = group.parts[0]
            if str(ch.get("chap")) != group.label:
                ch = {**ch, "chap": group.label}
            collapsed.append(ch)
        else:
            collapsed.append({
                **group.parts[0],
                "chap": group.label,
                "_merged_parts": group.parts,
            })
    return collapsed


__all__ = [
    "ChapterMapEntry",
    "AlignmentResult",
    "ChapterBreakdown",
    "align_chapter_lists",
    "DEFAULT_COMPATIBILITY_THRESHOLD",
    "ChapterGroup",
    "Collapsed",
    "FloorDecision",
    "PeerEvidence",
    "collapse_chapters",
    "asks_for_evidence",
    "decide_floor",
    "decimal_evidence",
    "group_chapters_for_download",
]
