"""Coverage for sites/fuzzy_match — the rapidfuzz seam, and the Android port's
riskiest correctness claim.

WHY THIS EXISTS: rapidfuzz ships a compiled `*_cpp` backend and a pure-Python
`*_py` backend and picks whichever is importable. Desktop gets C++ from a PyPI
wheel; Android has no Chaquopy wheel and runs the pure-Python one. Every
threshold in this project is a specific number tuned against rapidfuzz's
scorers (WRatio >= 75 admission gate, token_set_ratio >= 85 author match,
_TITLE_BAND_DELTA = 8), so if the two backends disagree the phone silently
matches a different series than the desktop -- and the failure mode is a wrong
cover and wrong tags, never an exception.

THE CONTRACT these tests hold: after fuzzy_match's normalization, the desktop's
compiled backend and the phone's pure-Python backend give the same score. Two
pairings matter, and they are tested separately:

  1. SAME VERSION, both backends of the installed rapidfuzz -- the original
     equivalence argument, and an exhaustive codepoint sweep.
  2. DESKTOP vs THE REAL ANDROID WHEEL -- the installed compiled backend
     against android/wheels/rapidfuzz-*-py3-none-any.whl, run in a subprocess.
     This is the pairing users actually see. requirements.txt leaves rapidfuzz
     unpinned and UI-source/electron/setup.js never upgrades it, so a desktop
     runs whatever version it first installed, while the wheel stays where it
     was vendored.

The RAW (un-normalized) divergence is a per-version fact, not part of the
contract: rapidfuzz has been closing it upstream (see
_SEPARATOR_DIVERGENCE_BY_VERSION). Tests assert the measured fact for the
installed version and fail when it WIDENS. They also fail when a version newer
than the table behaves differently, so the table gets a new row instead of the
change going unnoticed.

Every test needs BOTH backends importable to compare them, so all of them skip
on a machine with only one (which includes Android itself -- run these on
desktop).

Cross-file: sites/fuzzy_match.py (the module), sites/search_orchestrator.py
:_best_title_match and sites/external_metadata.py:_score_candidate_detail /
:_author_match_score (the three call sites), android/wheels/ (the pure-Python
wheel this makes safe to ship).
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

from sites import fuzzy_match

# Both backends must be importable side by side to compare them at all.
fuzz_cpp = pytest.importorskip(
    "rapidfuzz.fuzz_cpp", reason="needs the compiled rapidfuzz backend to compare against"
)
fuzz_py = pytest.importorskip("rapidfuzz.fuzz_py")
utils_cpp = pytest.importorskip("rapidfuzz.utils_cpp")
utils_py = pytest.importorskip("rapidfuzz.utils_py")

import rapidfuzz  # noqa: E402  (after the skips: only meaningful when both backends exist)


# Which codepoints the compiled and pure-Python backends OF THE SAME VERSION
# disagree on as separators, as (first version, codepoints). Each row holds
# until the next row's version. Measured by the exhaustive sweep below on
# Python 3.13 (the version CI and the Android build use). Versions older than
# 3.14.5 were never measured; the first row is assumed for them.
#
#   3.14.5, 3.14.6  `_` (Python `\W` treats it as a word char), U+0085 and
#                   U+00A0 (Python `str.split()` splits on them, C++ split on
#                   ASCII whitespace only)
#   3.14.7          the Python default_process drops `_` the way C++ does
#   4.0.0, 4.0.1    the C++ tokenizer splits on Unicode whitespace too
#
# _MATCH_SEPARATORS must still cover the union of the rows: a desktop keeps the
# rapidfuzz it first installed, so a 3.x desktop paired with a phone is still a
# live pairing (test_every_mapped_separator_is_a_measured_divergence).
_SEPARATOR_DIVERGENCE_BY_VERSION = (
    ((0, 0, 0), ("_", "\x85", "\xa0")),
    ((3, 14, 7), ("\x85", "\xa0")),
    ((4, 0, 0), ()),
)


def _version_tuple(text):
    """"4.0.1" -> (4, 0, 1); pre-release tails are ignored."""
    return tuple(int(m) for m in re.findall(r"\d+", text)[:3])


def _expected_same_version_separators():
    installed = _version_tuple(rapidfuzz.__version__)
    expected = ()
    for first, chars in _SEPARATOR_DIVERGENCE_BY_VERSION:
        if installed >= first:
            expected = chars
    return expected


# The codepoints that can be separators at all: the sweep's own definition.
def _is_separator_candidate(ch):
    return ch == "_" or ch.isspace() or unicodedata.category(ch) in ("Zs", "Zl", "Zp", "Cc")


# Real strings from the matcher's documented failure cases (the AniList
# matcher, sites/external_metadata.py) plus the shapes that historically
# broke it: all-caps, subtitle prefixes, romanization drift, CJK/Hangul.
TITLES = [
    "Frieren", "Sousou no Frieren", "Frieren: Beyond Journey's End",
    "Solo Leveling", "Solo Leveling: Ragnarok", "나 혼자만 레벨업",
    "Fly Me to the Moon", "Tonikaku Kawaii", "Fairy Tail", "FAIRY TAIL",
    "unOrdinary", "Unordinary Life", "Kanojo Iro no Kanojo", "Eleceed",
    "FULL METAL ALCHEMIST", "Full Metal Alchemist", "Hagane no Renkinjutsushi",
    "Toaru Kagaku no Railgun", "One-Punch Man", "ワンパンマン",
    "The Beginning After the End", "İblis Keser", "Kaguya-sama: Love is War",
    "[Oneshot] Some Doujin (Fairy Tail) [English]", "", "   ", "-", "A",
]

AUTHORS = [
    "Hata Kenjirou", "Kenjirou Hata", "MASHIMA Hiro", "Hiro Mashima",
    "ZHENA", "Hye-Jin Kim", "Jeho Son", "Jae-Ho Son", "Redice Studio",
    "uru-chan", "Great H", "Roots", "Key (Company)", "Unknown", "n/a", "",
    "ONE", "Murata Yuusuke", "藤本タツキ",
]


def _random_pairs(n, seed=20260812):
    """Adversarial sweep over the general string space, not just plausible
    titles. Seeded so a failure is reproducible from the test name alone."""
    rng = random.Random(seed)
    alphabet = (
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        " .,:;!?-–—'\"()[]/\\&#@+*~_"
        "àéîõüçñßØæ" "の一二人日本語漫画少年女神" "가나다라마바사아자차"
        "\t\n\r\x0b\x0c \u00a0\u0085\u3000\u2009\u202f"
    )
    out = []
    for _ in range(n):
        out.append((
            "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40))),
            "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40))),
        ))
    return out


def _corpus_pairs():
    pairs = [(a, b) for a in TITLES for b in TITLES]
    pairs += [(a, b) for a in AUTHORS for b in AUTHORS]
    pairs += [(a, b) for a in TITLES for b in AUTHORS]
    return pairs


def _has_unicode_skew(s):
    """True when `s` carries a codepoint the two backends classify differently
    for reasons normalization cannot fix (see fuzzy_match's header, cause 2).

    Derived from the installed rapidfuzz rather than hardcoded, so this keeps
    partitioning correctly after an upgrade. The corpus deliberately contains
    one such string -- the real library's Turkish "Iblis Keser" -- and the
    agreement tests must exclude it rather than pretend normalization fixes
    skew; the cost of that skew is pinned by its own tests below.
    """
    for ch in s:
        if ch in fuzzy_match._MATCH_SEPARATORS:
            continue
        probe = "a" + ch + "b"
        if utils_cpp.default_process(probe) != utils_py.default_process(probe):
            return True
    return False


def _both_agree(a, b):
    """(cpp, py) for all three scorer shapes the project uses, as one tuple."""
    return (
        (fuzz_cpp.WRatio(a, b),
         fuzz_py.WRatio(a, b)),
        (fuzz_cpp.WRatio(a, b, processor=utils_cpp.default_process),
         fuzz_py.WRatio(a, b, processor=utils_py.default_process)),
        (fuzz_cpp.token_set_ratio(a, b, processor=utils_cpp.default_process),
         fuzz_py.token_set_ratio(a, b, processor=utils_py.default_process)),
        (utils_cpp.default_process(a),
         utils_py.default_process(a)),
    )


# --- The normalizer itself -------------------------------------------------

def test_normalizer_maps_exactly_the_three_separators():
    assert fuzzy_match._MATCH_SEPARATORS == ("_", "\u0085", "\u00a0")
    for ch in fuzzy_match._MATCH_SEPARATORS:
        assert fuzzy_match.normalize_for_match(f"a{ch}b") == "a b"


def test_normalizer_is_length_preserving_and_never_collapses_runs():
    """Collapsing whitespace runs would change scores for the common
    double-space case, which both backends already agree on. The normalizer
    must be a one-for-one translation and nothing more."""
    assert fuzzy_match.normalize_for_match("a  b") == "a  b"
    assert fuzzy_match.normalize_for_match("  a  ") == "  a  "
    assert fuzzy_match.normalize_for_match("a__b") == "a  b"
    for s in TITLES + AUTHORS:
        assert len(fuzzy_match.normalize_for_match(s)) == len(s)


def test_normalizer_leaves_ordinary_titles_byte_identical():
    """The whole desktop-safety argument: a string with none of the three
    characters is returned unchanged, so it scores exactly as it always did."""
    for s in TITLES + AUTHORS:
        if not any(c in s for c in fuzzy_match._MATCH_SEPARATORS):
            assert fuzzy_match.normalize_for_match(s) == s


def test_unicode_spaces_that_already_agree_are_left_alone():
    """Deliberately NOT 'every Unicode space' -- U+3000 and friends behave
    identically in both backends, and mapping them would be a gratuitous
    desktop scoring change."""
    for ch in "\u3000\u2000\u2009\u202f\u205f\u1680\u2028\u2029":
        assert fuzzy_match.normalize_for_match(f"a{ch}b") == f"a{ch}b"


def test_normalize_handles_none_and_non_strings():
    assert fuzzy_match.normalize_for_match(None) == ""
    assert fuzzy_match.normalize_for_match("") == ""
    assert fuzzy_match.normalize_for_match(0) == ""
    assert fuzzy_match.normalize_for_match(12) == "12"


# --- The equivalence claim -------------------------------------------------

def test_backends_agree_on_the_real_corpus_after_normalization():
    compared = 0
    for a, b in _corpus_pairs():
        if _has_unicode_skew(a) or _has_unicode_skew(b):
            continue
        na, nb = fuzzy_match.normalize_for_match(a), fuzzy_match.normalize_for_match(b)
        for cpp, py in _both_agree(na, nb):
            assert cpp == py, f"{a!r} vs {b!r}"
        compared += 1
    # Guards against the exclusion silently swallowing the whole corpus.
    assert compared > 1500, compared


def test_backends_agree_on_random_pairs_after_normalization():
    compared = 0
    for a, b in _random_pairs(3000):
        if _has_unicode_skew(a) or _has_unicode_skew(b):
            continue
        na, nb = fuzzy_match.normalize_for_match(a), fuzzy_match.normalize_for_match(b)
        for cpp, py in _both_agree(na, nb):
            assert cpp == py, f"{a!r} vs {b!r}"
        compared += 1
    assert compared > 2500, compared


def test_same_version_raw_divergence_matches_the_version_table():
    """Un-normalized, the installed version's two backends disagree exactly
    when the version table says they have a separator divergence. The random
    alphabet carries all three separators, so a non-empty row must show up and
    an empty row must show nothing. A disagreement the table does not predict
    is a new kind of divergence; read it before adding a row.

    Whether the normalizer is still needed is NOT decided here: that depends
    on the Android pairing, see test_normalization_is_load_bearing_for_android.
    """
    raw_disagreements = 0
    for a, b in _random_pairs(3000):
        for cpp, py in _both_agree(a, b):
            if cpp != py:
                raw_disagreements += 1
    expected = _expected_same_version_separators()
    assert (raw_disagreements > 0) == bool(expected), (
        f"rapidfuzz {rapidfuzz.__version__}: {raw_disagreements} raw disagreements, "
        f"version table expects separators {[hex(ord(c)) for c in expected]}"
    )


def test_underscore_agrees_after_normalization():
    """rapidfuzz 3.14.7 made the Python backend drop `_` like C++ does; the
    Android wheel (android/wheels/) is older and keeps it, so `_` stays mapped."""
    assert utils_cpp.default_process("a_b") == "a b"
    assert utils_py.default_process("a_b") in ("a_b", "a b")
    assert utils_py.default_process(fuzzy_match.normalize_for_match("a_b")) == "a b"


def test_nbsp_splits_tokens_on_both_backends_after_normalization():
    """`&nbsp;` in a scraped title must act as a word break everywhere. The
    Python backend splits on it in every measured version; the C++ one only
    from 4.0.0, which is the raw fact checked against the version table."""
    raw_cpp = fuzz_cpp.token_sort_ratio("a\u00a0b", "b a")
    raw_py = fuzz_py.token_sort_ratio("a\u00a0b", "b a")
    assert raw_py == 100.0
    assert (raw_cpp != raw_py) == ("\u00a0" in _expected_same_version_separators())
    a, b = fuzzy_match.normalize_for_match("a\u00a0b"), fuzzy_match.normalize_for_match("b a")
    assert fuzz_cpp.token_sort_ratio(a, b) == fuzz_py.token_sort_ratio(a, b) == 100.0


# --- The residue we are knowingly accepting --------------------------------

# Characters added to Unicode after rapidfuzz 3.x's bundled C++ tables were built
# (4.x's tables are newer than Python 3.13's, so these agree there).
# Normalization cannot fix these -- a CJK ideograph is not a separator -- so the
# test pins the COST instead. U+0130 is the one that occurs in the real library
# ("Iblis Keser"); the rest are representative of the 5536-codepoint set.
_SKEW_SAMPLES = ["İ", "ࡰ", "鿽", "Ꟁ", "Ⱟ", "\U00010570"]

# Measured worst case is 4.35 points (U+0130 against an ASCII spelling of the
# same title). The bound is deliberately far below the smallest gate margin
# that matters, so a rapidfuzz/Unicode bump that makes the skew genuinely
# dangerous trips this rather than shipping quietly.
_MAX_SKEW_POINTS = 8.0


def test_unicode_skew_stays_within_the_documented_bound():
    worst = 0.0
    for ch in _SKEW_SAMPLES:
        for base in ("Solo Leveling", "Frieren", "Fairy Tail"):
            for other in (base, base + ch, base.upper()):
                a = fuzzy_match.normalize_for_match(base + ch)
                b = fuzzy_match.normalize_for_match(other)
                worst = max(
                    worst,
                    abs(fuzz_cpp.WRatio(a, b, processor=utils_cpp.default_process)
                        - fuzz_py.WRatio(a, b, processor=utils_py.default_process)),
                )
    assert worst <= _MAX_SKEW_POINTS, f"unicode skew widened to {worst:.2f} points"


def test_the_real_librarys_turkish_title_still_clears_the_admission_gate():
    """The only divergent codepoint present in 130 real series. Both backends
    must stay well clear of the 75 gate, which is what makes the skew
    acceptable rather than merely small."""
    for scorer_cpp, scorer_py in (
        (lambda a, b: fuzz_cpp.WRatio(a, b, processor=utils_cpp.default_process),
         lambda a, b: fuzz_py.WRatio(a, b, processor=utils_py.default_process)),
    ):
        a = fuzzy_match.normalize_for_match("İblis Keser")
        b = fuzzy_match.normalize_for_match("Iblis Keser")
        assert scorer_cpp(a, b) >= 90.0
        assert scorer_py(a, b) >= 90.0


# --- The wrappers actually normalize ---------------------------------------

def test_wrappers_route_through_the_normalizer():
    """A call site that used rapidfuzz directly would silently skip
    normalization; these assert the wrappers do not."""
    assert fuzzy_match.wratio("Solo\u00a0Leveling", "Solo Leveling") == \
        fuzzy_match.wratio("Solo Leveling", "Solo Leveling")
    assert fuzzy_match.processed_wratio("Kaguya_sama", "Kaguya sama") == \
        fuzzy_match.processed_wratio("Kaguya sama", "Kaguya sama")
    assert fuzzy_match.processed_token_set_ratio("Hata_Kenjirou", "Kenjirou Hata") == 100.0


def test_wrappers_return_plain_floats():
    """aio-dl.py compares these against int thresholds and json-serializes
    them; a numpy scalar or Decimal leaking through would only show up at the
    JSON boundary."""
    for value in (
        fuzzy_match.wratio("a", "b"),
        fuzzy_match.processed_wratio("a", "b"),
        fuzzy_match.processed_token_set_ratio("a", "b"),
    ):
        assert type(value) is float


def test_backend_reporter_names_the_compiled_backend_on_desktop():
    assert fuzzy_match.rapidfuzz_backend() == "cpp"


# --- The exhaustive proof --------------------------------------------------

def test_exhaustive_codepoint_sweep_finds_no_new_separator_divergence():
    """The real guarantee behind _MATCH_SEPARATORS: sweep every one of the
    1,114,112 codepoints and assert the set of SEPARATOR disagreements is
    exactly the installed version's row in _SEPARATOR_DIVERGENCE_BY_VERSION,
    and that the normalizer maps all of it.

    This is the test that makes shipping the pure-Python wheel defensible, and
    at ~5s for the full sweep it runs by default rather than behind a marker.
    """
    separators = []
    for cp in range(0x110000):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        ch = chr(cp)
        probe = "a" + ch + "b"
        proc_differs = utils_cpp.default_process(probe) != utils_py.default_process(probe)
        tok_differs = (fuzz_cpp.token_sort_ratio("xx" + ch + "yy", "yy xx")
                       != fuzz_py.token_sort_ratio("xx" + ch + "yy", "yy xx"))
        if not (proc_differs or tok_differs):
            continue
        # Separator-like = the two backends disagree about whether this splits
        # tokens. Everything else is Unicode version skew (letters/digits one
        # side's tables know), which normalization must not touch.
        if _is_separator_candidate(ch):
            separators.append(ch)
    # The contract: whatever diverges, the normalizer maps it. This direction
    # can never be fixed by a newer rapidfuzz, only broken.
    assert set(separators) <= set(fuzzy_match._MATCH_SEPARATORS), (
        f"rapidfuzz {rapidfuzz.__version__} diverges on separators the normalizer "
        f"does not map: {[hex(ord(c)) for c in separators]}"
    )
    # The fact: the installed version behaves as the table says. Fails on a
    # version newer than the table that behaves differently; add a row.
    assert set(separators) == set(_expected_same_version_separators()), (
        f"rapidfuzz {rapidfuzz.__version__} separator divergence is "
        f"{[hex(ord(c)) for c in separators]}; add a row to _SEPARATOR_DIVERGENCE_BY_VERSION"
    )


def test_every_mapped_separator_is_a_measured_divergence():
    """Minimality: the normalizer maps nothing that no measured rapidfuzz
    version needs. Dropping a character means deciding that every desktop
    still on a version whose row lists it (3.x for U+0085/U+00A0) no longer
    matters -- a deliberate edit of this table, not an accident."""
    measured = set()
    for _first, chars in _SEPARATOR_DIVERGENCE_BY_VERSION:
        measured.update(chars)
    assert measured == set(fuzzy_match._MATCH_SEPARATORS)


# --- Desktop against the real Android wheel ---------------------------------
#
# The same-version tests above cannot see the pairing users actually get: the
# desktop's compiled backend at whatever version it installed, against the
# pure-Python backend at the version vendored in android/wheels/. Two versions
# of one package cannot share a process, so the wheel runs in a child
# interpreter (`-I -S`: no site-packages, so the desktop's rapidfuzz cannot
# shadow the zip) and returns its scores as JSON.

_ANDROID_WHEELS = Path(__file__).resolve().parents[1] / "android" / "wheels"

# Runs inside the child. Reads {"pairs": [[a, b], ...], "chars": [...]} on
# stdin; writes the three scorer shapes per pair (same order as _both_agree)
# and the per-character probes the sweep uses.
_ANDROID_CHILD = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import rapidfuzz
from rapidfuzz import fuzz_py as fz, utils_py as ut
req = json.load(sys.stdin)
scores = [[fz.WRatio(a, b),
           fz.WRatio(a, b, processor=ut.default_process),
           fz.token_set_ratio(a, b, processor=ut.default_process),
           ut.default_process(a)] for a, b in req["pairs"]]
probes = {c: [ut.default_process("a" + c + "b"),
              fz.token_sort_ratio("xx" + c + "yy", "yy xx")] for c in req["chars"]}
json.dump({"version": rapidfuzz.__version__, "file": fz.__file__,
           "scores": scores, "probes": probes}, sys.stdout)
"""


def _android_wheel():
    wheels = sorted(_ANDROID_WHEELS.glob("rapidfuzz-*-py3-none-any.whl"))
    if len(wheels) != 1:
        pytest.fail(
            f"expected exactly one pure-Python rapidfuzz wheel in {_ANDROID_WHEELS}, "
            f"found {[w.name for w in wheels]}; if Android moved to a compiled "
            "wheel, this section's premise changed -- rewrite it, do not delete it"
        )
    return wheels[0]


def _cpp_scores(a, b):
    return [fuzz_cpp.WRatio(a, b),
            fuzz_cpp.WRatio(a, b, processor=utils_cpp.default_process),
            fuzz_cpp.token_set_ratio(a, b, processor=utils_cpp.default_process),
            utils_cpp.default_process(a)]


def _cpp_probe(ch):
    return [utils_cpp.default_process("a" + ch + "b"),
            fuzz_cpp.token_sort_ratio("xx" + ch + "yy", "yy xx")]


_SKEW_BASES = ("Solo Leveling", "Frieren", "Fairy Tail")


def _skew_pairs():
    """The pairs test_unicode_skew_stays_within_the_documented_bound scores,
    normalized the same way."""
    out = []
    for ch in _SKEW_SAMPLES:
        for base in _SKEW_BASES:
            for other in (base, base + ch, base.upper()):
                out.append((fuzzy_match.normalize_for_match(base + ch),
                            fuzzy_match.normalize_for_match(other)))
    return out


@pytest.fixture(scope="module")
def android():
    """One child run scoring every input the tests below need.

    Returns {"version", "file", "raw", "norm", "skew"} (lists of score rows,
    parallel to "pairs"/"skew_pairs") plus "probes": {char: [default_process,
    token_sort_ratio]} for every character in the pairs and every separator
    candidate codepoint.
    """
    wheel = _android_wheel()
    pairs = _corpus_pairs() + _random_pairs(3000)
    norm = [(fuzzy_match.normalize_for_match(a), fuzzy_match.normalize_for_match(b))
            for a, b in pairs]
    skew = _skew_pairs()
    chars = {c for a, b in pairs for c in a + b}
    chars.update(c for a, b in skew for c in a + b)
    chars.update(chr(cp) for cp in range(0x110000)
                 if not 0xD800 <= cp <= 0xDFFF and _is_separator_candidate(chr(cp)))
    chars = sorted(chars)
    all_pairs = pairs + norm + skew
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-c", _ANDROID_CHILD, str(wheel)],
        input=json.dumps({"pairs": all_pairs, "chars": chars}),
        capture_output=True, text=True, encoding="utf-8", timeout=600,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    n = len(pairs)
    return {
        "version": out["version"], "file": out["file"], "wheel": wheel,
        "pairs": pairs, "raw": out["scores"][:n], "norm_pairs": norm,
        "norm": out["scores"][n:2 * n], "skew_pairs": skew, "skew": out["scores"][2 * n:],
        "probes": out["probes"],
    }


def _android_skew_chars(android):
    """Characters the desktop backend and the Android wheel classify
    differently for reasons normalization cannot fix (cause 2 in
    fuzzy_match's header), derived per pairing like _has_unicode_skew."""
    return {c for c, probe in android["probes"].items()
            if not _is_separator_candidate(c) and _cpp_probe(c) != probe}


def test_android_child_runs_the_vendored_pure_python_wheel(android):
    """Guards the harness: the child must have scored with the zip, not with
    a rapidfuzz it found elsewhere."""
    assert Path(android["file"]).name == "fuzz_py.py"
    assert str(android["wheel"]) in android["file"]
    assert android["wheel"].name.startswith(f"rapidfuzz-{android['version']}-")


def test_desktop_and_android_agree_after_normalization(android):
    """THE contract: the installed desktop backend and the shipped Android
    wheel give identical scores on normalized input, for every pair that does
    not carry a Unicode-skew character for this pairing."""
    skew = _android_skew_chars(android)
    compared = 0
    for (a, b), phone in zip(android["norm_pairs"], android["norm"]):
        if any(c in skew for c in a + b):
            continue
        assert _cpp_scores(a, b) == phone, (
            f"desktop rapidfuzz {rapidfuzz.__version__} vs Android "
            f"{android['version']}: {a!r} vs {b!r}"
        )
        compared += 1
    # Corpus (~1500 skew-free) + random (~2500 skew-free) under the oldest
    # pairing; guards the exclusion silently swallowing the inputs.
    assert compared > 4000, compared


def test_normalization_is_load_bearing_for_android(android):
    """Guards the guard, on the pairing that decides it: un-normalized, the
    desktop and the phone must still disagree, or the normalizer has become
    dead weight FOR THIS DESKTOP VERSION. Before deleting it, remember that
    older desktops keep their rapidfuzz (see _SEPARATOR_DIVERGENCE_BY_VERSION)
    and that a failure here usually means the Android wheel was upgraded."""
    disagreements = sum(
        1 for (a, b), phone in zip(android["pairs"], android["raw"])
        if _cpp_scores(a, b) != phone
    )
    assert disagreements > 0, (
        f"desktop rapidfuzz {rapidfuzz.__version__} and the Android wheel "
        f"{android['version']} agree without normalization"
    )


def test_separator_divergence_against_android_is_all_normalized(android):
    """The exhaustive separator sweep, across the pairing: every separator
    candidate the desktop and the phone disagree on is one the normalizer
    maps. Only the candidates are swept (the child is pure Python, so the full
    1.1M-codepoint range would cost about a minute); skew characters are
    covered by the bound test below."""
    diverging = sorted(
        c for c, probe in android["probes"].items()
        if _is_separator_candidate(c) and _cpp_probe(c) != probe
    )
    assert set(diverging) <= set(fuzzy_match._MATCH_SEPARATORS), (
        f"desktop rapidfuzz {rapidfuzz.__version__} vs Android {android['version']} "
        f"diverge on unmapped separators {[hex(ord(c)) for c in diverging]}"
    )


def test_unicode_skew_against_android_stays_within_the_documented_bound(android):
    worst = 0.0
    for (a, b), phone in zip(android["skew_pairs"], android["skew"]):
        worst = max(worst, abs(_cpp_scores(a, b)[1] - phone[1]))
    assert worst <= _MAX_SKEW_POINTS, f"desktop-vs-Android unicode skew widened to {worst:.2f} points"
