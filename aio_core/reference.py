"""The chapter-number reference settings, as options and as aio-dl.py flags.

Owns: reading settings.chapterReference ({mangaupdates, atsumaru, mangadex}: switches, all
off unless saved true), settings.chapterReferenceMaxAgeHours and settings.novelReference
({mangaupdates, ranobedb}), and the one spelling of their flags.

Readers (grep chapter_options / chapter_flags / novel_flags): recipe.py global_args and
argv.py build_cli_args (downloads), search.py (tab_options, sync_options, build_search_args,
_compare), updates.py -> library/update_check.py list_argv (the update check's listing).
Engine side: aio-dl.py --chapter-reference / --chapter-reference-max-age-hours /
--novel-reference; sites/chapter_reference.py (comics), novels/ (the novel comparison).

The comic sources are one more peer list for --collapse-splits and do nothing without it, so
their options exist only while settings.collapseSplits is on: a spawn line of a user who never
switched them on is what it was before. The novel sources are shown in "Compare chapters" of a
novel only; they are never part of a download, so nothing here reaches recipe.py with them.

The source names are the engine's (sites/chapter_reference.py SOURCES). aio_core imports no
engine module, so they are written again here; tests/test_aio_core_reference.py holds them equal.
"""

from __future__ import annotations

from typing import Any

from . import jsval

COMIC_SOURCES = ("mangaupdates", "atsumaru", "mangadex")
NOVEL_SOURCES = ("mangaupdates", "ranobedb")
DEFAULT_MAX_AGE_H = 168  # aio-dl.py's default: the flag is sent only for another value


def _on(switches: Any, known: tuple) -> str:
    """The switched-on sources as the flag's comma list, in the engine's order."""
    return ",".join(s for s in known if jsval.get(switches, s) is True)


def chapter_options(stored: Any) -> dict:
    """{} or {"chapterReference": "mangaupdates,mangadex", "chapterReferenceMaxAgeHours": n}
    for a comic download, search or listing run with these settings."""
    if jsval.get(stored, "collapseSplits") is not True:
        return {}
    named = _on(jsval.get(stored, "chapterReference"), COMIC_SOURCES)
    if not named:
        return {}
    hours = jsval.get(stored, "chapterReferenceMaxAgeHours")
    ok = isinstance(hours, (int, float)) and not isinstance(hours, bool) and hours >= 0
    return {"chapterReference": named, "chapterReferenceMaxAgeHours": hours if ok else DEFAULT_MAX_AGE_H}


def chapter_flags(opts: Any) -> list:
    """The flags of chapter_options' keys in an options dict (which may have come back from the
    renderer: only a non-empty text names sources). Callers send --collapse-splits themselves."""
    named = jsval.get(opts, "chapterReference")
    if jsval.get(opts, "collapseSplits") is not True or not isinstance(named, str) or not named:
        return []
    out = ["--chapter-reference", named]
    hours = jsval.get(opts, "chapterReferenceMaxAgeHours")
    if isinstance(hours, (int, float)) and not isinstance(hours, bool) and hours >= 0 and hours != DEFAULT_MAX_AGE_H:
        out += ["--chapter-reference-max-age-hours", f"{hours:g}"]
    return out


def novel_flags(stored: Any) -> list:
    """--novel-reference for "Compare chapters" of a novel row, or nothing."""
    named = _on(jsval.get(stored, "novelReference"), NOVEL_SOURCES)
    return ["--novel-reference", named] if named else []
