"""CLI glue for cross-site search mode.

Imported by aio-dl.py when --search is passed. Kept as a separate module so
the 4794-line main script doesn't grow unbounded with the search feature.

Owns:
  - building a fresh, handler-appropriate scraper for each search-capable
    handler (mirrors aio-dl.py's main() scraper creation around line 3211).
    Each handler gets its own scraper so headers set by configure_session
    don't collide across handlers (mangafire.py uses .update() which clobbers
    a shared session).
  - delegating to sites.search_orchestrator.search_all().
  - emitting JSON when --search is the only mode, OR returning the winner
    URL when --auto-pick is set.
  - the multi-source discovery result aio-dl.py consumes (alternatives dict,
    catalog, resume-cache sources), built in ONE place
    (build_alternatives_from_records) for all four entry points: direct-URL
    search, prefetched JSON, resume cache, and --search --auto-pick's own
    fetched lists (alternatives_from_search_state).

Cross-file:
  - sites/search_orchestrator.py — the actual ranking logic.
  - aio-dl.py:make_request — passed in so retries, cooldowns, and the
    cross-process coordinator integrate transparently.
  - aio-dl.py:_record_rate_limit — used by ProbeFailureCache.record_cooldown
    so a host that times out twice in 1h is suppressed via the same machinery
    that handles rate-limits, not a parallel system.
"""

from __future__ import annotations

import json
import sys

# Force UTF-8 on stdio before anything prints. When Electron spawns
# `aio-dl.py --search`, which imports this module (UI-source/electron/core/
# engine-host.js), stdio is a pipe, not a TTY,
# so Python falls back to locale.getpreferredencoding(False) → cp1252 on
# default Western Windows (ACP=1252). Log decoration uses → ─ — × ≥ which
# cp1252 can't encode, crashing the run with UnicodeEncodeError.
# errors='replace' keeps it crash-proof for any future char.
# Mirrors aio-dl.py top-of-file block. Grep: UnicodeEncodeError reconfigure
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
try:
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import threading
import time
import traceback
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any, Callable, List, Optional

import requests

from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import urlparse

from novels import pauses
from novels.sources.registry import label as novel_label
from sites import get_handler_by_name, get_handler_for_url, novel_sources, series_link
from sites.base import SiteBusyError, is_placeholder_chapter, locked_kind, readable_chapters
from sites.chapter_merger import _extract_chapter_num, align_chapter_lists, group_chapters_for_download
from sites.fetch_memo import FetchMemo
from sites import cf_pass as _cf_pass
from sites import cf_state, check_feed
from sites.http_session import create_http_session
from sites.series_link import alt_names as _primary_alt_names, comic_hit as _primary_hit
from sites.search_orchestrator import (
    same_page,
    release_own_browsers,
    CHAPTER_PROBE_MIN_SEED,
    DEFAULT_MIN_MATCH,
    DEFAULT_PER_SITE_TIMEOUT_S,
    ImageQualityCache,
    ProbeFailureCache,
    SEARCH_SLOW_FANOUT_S,
    SeriesCandidate,
    candidate_of_link,
    best_title_of,
    search_all,
    source_rank_key,
)


def parse_disable_sites(args) -> set:
    """Parse the --disable-sites comma list off `args` into a lowercased set of
    handler names. The user's opted-out (unreachable/slow) sites; fed to
    search_all(exclude_sites=) here and to aio-dl.py's multi-source alternatives
    guard-filter. Tolerant of None / blanks / stray whitespace. Matched against
    handler.name (the JSON 'site' field) everywhere."""
    raw = getattr(args, "disable_sites", None) or ""
    return {s.strip().lower() for s in raw.split(",") if s.strip()}


_RETRY_LEFT_S = 1.0  # less is not worth a second try


def _search_make_request_factory(timeout: float, attempts: int = 2):
    """Build a make_request specialized for search: fast-fail, light retries.

    The default aio-dl.py make_request retries up to 6× with exponential
    backoff capped at 45s per attempt — appropriate for chapter image
    downloads but a deadlock for cross-site search where one slow site
    can block the orchestrator for minutes. Search probes need <30s
    end-to-end across all sites; we do at most `attempts` quick tries per
    URL with a small fixed pause between, then propagate the exception so
    the orchestrator's probe-failure cache records the host.

    5xx responses are converted to exceptions here so the probe-failure
    cache catches dead sites returning CF 522 / 503. Without this, a
    handler would just see a response, parse zero results from the error
    page, and return [] — looking identical to "no match for query" and
    leaving the cache empty. 4xx-as-dead-host is per-handler since some 4xx
    codes are legit per-query.

    `left` (the novel search, novels/sources Net.left): says how many seconds remain for what
    the request belongs to. No try then waits longer than that, and there is no second one
    unless _RETRY_LEFT_S would remain for it.
    """
    pause_s = 0.5

    def _mr(url, scraper, headers=None, left=None):
        extra = {"headers": headers} if headers else {}
        last_exc: Optional[Exception] = None
        for i in range(attempts):
            wait_s = timeout if left is None else min(timeout, left())
            if wait_s <= 0:
                raise last_exc or TimeoutError("no time was left to ask")
            try:
                r = scraper.get(url, timeout=wait_s, **extra)
                if 500 <= r.status_code < 600:
                    raise requests.exceptions.HTTPError(
                        f"search probe got server error {r.status_code}",
                        response=r,
                    )
                return r
            except Exception as e:
                last_exc = e
                if i < attempts - 1 and (left is None or left() >= pause_s + _RETRY_LEFT_S):
                    time.sleep(pause_s)
                    continue
                break
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"search request failed without exception: {url}")

    return _mr


def _build_scraper(args: Any) -> Any:
    """The same session aio-dl.py main() builds (sites/http_session.py), plus
    the --cookies jar."""
    scraper = create_http_session()
    cookies = getattr(args, "cookies", "") or ""
    if cookies:
        try:
            scraper.cookies.update(
                dict(kv.split("=", 1) for kv in cookies.split(";") if "=" in kv)
            )
        except Exception:
            pass
    return scraper


def _scraper_factory_for(args: Any) -> Callable:
    """Return a callable: handler -> scraper. Each handler gets a fresh
    scraper so configure_session(headers) calls don't pollute each other."""
    def factory(handler) -> Any:
        s = _build_scraper(args)
        try:
            handler.configure_session(s, args)
        except Exception:
            # configure_session is best-effort; if it fails, the bare scraper
            # still works for most sites.
            pass
        return s

    return factory


def _list_language(args: Any) -> str:
    """The language of the chapter lists that _fetch_chapters_for_winner reads. A run that downloads lists
    its series in --language (aio-dl.py), so its alternatives are read in that one too; any other shows
    what was searched for. A search in "all" languages compares the lists of the default one."""
    wanted, own = getattr(args, "search_language", None), getattr(args, "language", None)
    shown = getattr(args, "compare_chapters", None) or (getattr(args, "search", None) and not getattr(args, "auto_pick", False))
    wanted = wanted if wanted != "all" else None
    return ((wanted or own) if shown else (own or wanted)) or "en"


def _list_memo(args: Any) -> FetchMemo:
    """With the user's --cookies a site may list what it locks for others: such lists are neither taken
    from the disk nor left there."""
    return FetchMemo(persist=not getattr(args, "cookies", None))


def _fetch_chapters_for_winner(
    candidate,
    args,
    make_request,
    *,
    parallelism: Optional[int] = None,
    on_status=None,
    fetch_memo=None,
    lists_only=False,
    deadline_s: Optional[float] = None,
):
    """Fetch chapter lists for each source of the winner SeriesCandidate in parallel.

    Returns a list of dicts in the same order as candidate.sources, each:
      {site, chapters, scraper, handler, context, url}
    Sources that fail to return chapters get an empty chapters list (not None)
    so the alignment step still gets a placeholder; their scraper/handler/context
    can still be populated for retry purposes.

    The richer return shape (vs the original tuple) is needed for Phase 4b:
    aio-dl.py main() needs the live scraper/context per source to populate the
    per-chapter fallback dict consumed by _process_chapter_strict.

    2026-07-12 perf changes:
      - ``parallelism=None`` (the new default) resolves to min(n_sources, 8)
        — was a hardcoded 4. Each source is ONE distinct host doing 1-2
        requests, so the wider burst is politeness-safe; at 4, ten alt
        sources took 3 sequential waves.
      - The list fetches use an internal bounded-retry shim (2 attempts ×
        30s, same _search_make_request_factory the search probes use)
        instead of the caller-supplied make_request — aio-dl.py's default
        retries 6× with 45s-capped backoff, so ONE dead alt could stall
        this phase for minutes. The passed ``make_request`` stays in the
        signature: public callers (aio-dl.py via find_alternatives /
        build_alternatives_*) still pass it, and the per-chapter DOWNLOAD
        path keeps using aio-dl's own make_request — only the list fetch
        here is bounded. Accepted trade-off: a transient-5xx alt that 6
        retries would have rescued contributes no fallback for this run.
      - ``fetch_memo`` (sites/fetch_memo.py): context + chapters + scraper
        come from the per-run memo when provided — for sources the probe
        phase already touched this is zero-network (the 2nd-3rd fetch of
        identical data before this change).

    For run_compare_mode, which downloads nothing: ``lists_only`` leaves out the
    series page of a source whose list the memo has (its record has no context),
    and what is not there after ``deadline_s`` is left out as well. A record without
    a list says in ``failed`` what was raised (TimeoutError: too late).
    """
    if on_status:
        on_status(f"[*] Fetching chapter lists from {len(candidate.sources)} sources...")
    _fetch_started = time.monotonic()

    language = _list_language(args)

    # Bounded-retry shim for the list fetches (see docstring). make_request
    # (the 6-retry one) is intentionally NOT used below.
    winner_mr = _search_make_request_factory(timeout=30.0, attempts=2)

    def _fetch_one(source) -> dict:
        handler = get_handler_by_name(source.site)
        if handler is None:
            return {
                "site": source.site, "url": source.url,
                "chapters": [], "scraper": None, "handler": None, "context": None,
            }

        def _build_configured() -> Any:
            s = _build_scraper(args)
            try:
                handler.configure_session(s, args)
            except Exception:
                pass
            return s

        if fetch_memo is not None:
            # Reuse the probe phase's scraper for this (site, url) — CF
            # clearance and cookies included; fresh build only on miss.
            scraper = fetch_memo.get_scraper(
                source.site, source.url, _build_configured,
            )
        else:
            scraper = _build_configured()
        try:
            if fetch_memo is not None:
                ctx = None if lists_only else fetch_memo.get_context(handler, source.url, scraper, winner_mr)
            else:
                ctx = handler.fetch_comic_context(source.url, scraper, winner_mr)
        except Exception as exc:
            if on_status:
                on_status(f"  {source.site}: fetch_comic_context failed ({type(exc).__name__})")
            return {
                "site": source.site, "url": source.url,
                "chapters": [], "scraper": scraper, "handler": handler, "context": None, "failed": exc,
            }
        try:
            if fetch_memo is not None:
                chapters = fetch_memo.get_chapters(
                    handler, source.url, language, scraper, winner_mr,
                )
            else:
                chapters = handler.get_chapters(ctx, scraper, language, winner_mr)
        except Exception as exc:
            if on_status:
                on_status(f"  {source.site}: get_chapters failed ({type(exc).__name__})")
            return {
                "site": source.site, "url": source.url,
                "chapters": [], "scraper": scraper, "handler": handler, "context": ctx, "failed": exc,
            }
        if not isinstance(chapters, list):
            chapters = []
        # An ALT source must never OFFER a chapter it can't serve. tapas emits
        # premium/wait-to-unlock episodes and MangaDex emits publisher link-outs
        # as placeholders — meaningful only on the PRIMARY (where --multi-source
        # fills them from peers). Acting as an alternative, such a site can't
        # deliver those pages, so drop them; otherwise the aligner would
        # advertise a placeholder as a "fallback" that always fails when tried
        # (or, for a MangaDex `pages: 1` link-out, "rescue" a chapter with the
        # EXTERNAL CHAPTER card). An empty list after this means the site has
        # nothing readable — the primary switch reads that via readable_sites.
        # Cross-file: sites/base.py is_placeholder_chapter.
        # What it lists but cannot serve goes beside the list, for the coverage map.
        listed, chapters = chapters, readable_chapters(chapters)
        return {
            "site": source.site, "url": source.url, "locked": _locked_numbers(listed, bool(getattr(args, "collapse_splits", False))),
            "chapters": chapters, "scraper": scraper, "handler": handler, "context": ctx,
            # Every row's number, the locked ones too: what this site says as a PEER of
            # another list under --collapse-splits (a chapter it lists but cannot serve
            # still exists). Reader: _evidence_numbers.
            "numbers": _row_numbers(listed),
        }

    # Per-source durations so the summary line can NAME what dominated the
    # phase (e.g. a comix browser chapter scrape that had no memo entry).
    fetch_times: list = []

    def _timed_fetch(source) -> dict:
        t0 = time.monotonic()
        try:
            # Alternatives' lists use saved check passes only: no hidden browser
            # while the download waits on discovery (sites/_cf_pass.py).
            with _cf_pass.no_quiet_pass():
                return _fetch_one(source)
        finally:
            fetch_times.append((source.site, time.monotonic() - t0))

    if parallelism is None:
        parallelism = min(len(candidate.sources), 8)
    workers = max(1, min(parallelism, len(candidate.sources)))
    def _none(src, exc) -> dict:
        return {"site": src.site, "url": src.url, "chapters": [],
                "scraper": None, "handler": None, "context": None, "failed": exc}

    # Daemon threads, not a pool: Python would wait for a pool's threads at its exit,
    # and with a deadline one of them may still sit in a request.
    queue, done = iter(list(enumerate(candidate.sources))), {}
    take = threading.Lock()
    end = None if deadline_s is None else _fetch_started + deadline_s

    def _work() -> None:
        while end is None or time.monotonic() < end:
            with take:
                idx, src = next(queue, (None, None))
            if src is None:
                return
            try:
                done[idx] = _timed_fetch(src)
            except Exception as exc:
                done[idx] = _none(src, exc)

    threads = [threading.Thread(target=_work, name=f"ms-chap-{n}", daemon=True) for n in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(None if end is None else max(0.0, end - time.monotonic()))
    there = dict(done)
    results = [there.get(n) or _none(src, TimeoutError("no answer in time")) for n, src in enumerate(candidate.sources)]
    if on_status:
        ok = sum(1 for r in results if r and r.get("chapters"))
        slowest = sorted(fetch_times, key=lambda kv: -kv[1])[:3]
        slow_str = (
            " (slowest: " + " · ".join(f"{n} {t:.1f}s" for n, t in slowest) + ")"
            if slowest else ""
        )
        on_status(
            f"[*] Chapter lists fetched: {ok}/{len(candidate.sources)} "
            f"sources in {time.monotonic() - _fetch_started:.1f}s{slow_str}"
        )
    return results


def _row_numbers(chapters: list) -> list:
    """The chapter number of every numbered row, ascending, each once."""
    return sorted({n for n in (_extract_chapter_num(c.get("chap")) for c in chapters or []) if n is not None})


def _evidence_numbers(source_records: list) -> dict:
    """{site: numbers} for align_chapter_lists' ``evidence_numbers``, from the records of
    _fetch_chapters_for_winner. A record made before "numbers" existed (a test stub) is left
    out: the aligner then reads that site's numbers off its chapter rows. Two records of one
    site are one list."""
    out: dict = {}
    for rec in source_records:
        if isinstance(rec.get("numbers"), list):
            out[rec["site"]] = sorted(set(out.get(rec["site"], ())) | set(rec["numbers"]))
    return out


def _locked_numbers(chapters: list, collapse_splits: bool = False) -> list:
    """[{chapter_num, kind}] for every number a site lists only as a placeholder,
    ascending, numbered as the chapter map numbers them (split parts collapsed or
    not). `kind` is a LOCKED_KINDS key (sites/base.py)."""
    def grouped(rows):
        return [(_extract_chapter_num(g.label), g.parts)
                for g in group_chapters_for_download(rows, collapse_splits=collapse_splits)]

    readable = {num for num, _ in grouped(readable_chapters(chapters))}
    kinds: dict = {}
    for num, parts in grouped(chapters):
        shut = next(filter(is_placeholder_chapter, parts), None)
        if shut is not None and num is not None and num not in readable:
            kinds.setdefault(num, locked_kind(shut))
    return [{"chapter_num": n, "kind": k} for n, k in sorted(kinds.items())]


# How long a chapter map waits for the reference sources: a person is looking at the search.
_REFERENCE_LIMIT_S = 20.0


def _reference_of(args: Any, title: str, source_records: list, make_request: Callable) -> Any:
    """What --chapter-reference's sources say about the series of a chapter map
    (sites/chapter_reference.py Reference), or None when they are not asked: named sources,
    --collapse-splits, English, and a list in which other lists could change a decision (read
    off every number a site lists, locked rows too, as a download asks). A search has no series
    folder, so the series is tied through the title look-up. A site the user disabled is not
    asked as a reference either. Never raises."""
    sources = tuple(getattr(args, "chapter_reference", ()) or ())
    language = getattr(args, "search_language", None) or getattr(args, "language", None) or "en"
    if not sources or not getattr(args, "collapse_splits", False) or str(language).lower() != "en":
        return None
    try:
        from sites import chapter_reference
        from sites.chapter_merger import asks_for_evidence
        def rows(rec: dict) -> list:
            listed = rec.get("numbers")
            return [{"chap": f"{n:g}"} for n in listed] if isinstance(listed, list) else rec.get("chapters") or []
        if not any(asks_for_evidence(rows(rec)) for rec in source_records):
            return None
        age = getattr(args, "chapter_reference_max_age_hours", None)
        return chapter_reference.load(
            sources, title=title, make_request=make_request, deadline_s=_REFERENCE_LIMIT_S, skip=parse_disable_sites(args),
            max_age_h=chapter_reference.DEFAULT_MAX_AGE_H if age is None else float(age))
    except Exception as e:
        print(f"[!] Chapter reference not asked: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def build_chapter_map(title: str, source_records: list, collapse_splits: bool, reference: Any = None) -> tuple:
    """(the JSON of a `winner_chapter_map`, the alignment behind it) for the records of
    _fetch_chapters_for_winner. Readers: UI-source/src/lib/chapterCoverage.js coverageModel (Search tab:
    the best match's panel and "Compare chapters"; Device Sync's Find sources).
    `reference`: _reference_of's answer. Its numbers are one more peer of every list here, minus
    the sources that are themselves among these sites; its notes ride in the JSON as `reference`."""
    # Alignment input is the older tuple shape; project the richer
    # records down for align_chapter_lists.
    # collapse_splits is the --collapse-splits flag (off by default). With it
    # each list is collapsed, with the other lists as its peers, before it is
    # aligned (sites/chapter_merger.py decide_floor), so the map and every
    # count are what a download with the flag saves. The UI reads
    # `collapse_splits_applied` to say which reading the counts are.
    alignment = align_chapter_lists(
        [(rec["site"], rec["chapters"]) for rec in source_records],
        collapse_splits=collapse_splits,
        evidence_numbers=_evidence_numbers(source_records),
        # Only a site whose list was read is a peer here, and only then is it left out of the reference.
        reference=reference.numbers(exclude={rec["site"] for rec in source_records if rec.get("numbers") or rec.get("chapters")}) if reference is not None else None,
    )
    # The headline "Y chapters aligned": the union of what each source keeps. Under
    # --collapse-splits the map already holds exactly that (each list was collapsed with
    # the others as its peers before it was aligned), so it is the map's size either way.
    # Collapsing the union a second time would drop a decimal one source rightly keeps.
    effective_aligned = len(alignment.chapter_map)
    chapter_map = {
        "canonical_title": title,
        "merge_diagnostics": alignment.merge_diagnostics,
        "collapse_splits_applied": alignment.collapse_splits_applied,
        **({"reference": reference.notes} if reference is not None else {}),
        "effective_chapters_aligned": effective_aligned,
        # consensus_set serialized as a sorted list — sets aren't
        # JSON-serializable. Consumers (downstream aio-dl.py via
        # --multi-source-prefetched, and the UI if it ever needs to
        # render which chapters are peer-confirmed) rebuild the set
        # via `set(consensus_set)`.
        "consensus_set": sorted(alignment.consensus_set),
        "consensus_max": alignment.consensus_max,
        "chapters": [
            {
                "chapter_num": entry.chapter_num,
                "chapter_label": entry.chapter_label,
                # Sources are already ranked official-first (chapter_merger
                # sorts by is_official within each entry). The 4-tuple
                # surfaces translation provenance to the JSON output so
                # UI / downstream consumers can render an "official" badge
                # or rank-by-publisher. Phase 4c (2026-05-07).
                "sources": [
                    {
                        "site": site,
                        "is_official": ch.get("is_official") is True,
                        "publisher": ch.get("publisher"),
                        "group_name": ch.get("group_name"),
                    }
                    for site, ch in entry.sources
                ],
            }
            for entry in alignment.chapter_map
        ],
        "total_chapters_aligned": len(alignment.chapter_map),
    }
    # Kept out of "chapters": every count and gap there is about chapters that
    # can be downloaded. Absent when no site has any. Reader:
    # UI-source/src/lib/chapterCoverage.js coverageModel.
    locked_by_site = {r["site"]: r["locked"] for r in source_records if r.get("locked")}
    if locked_by_site:
        chapter_map["locked"] = locked_by_site
    return chapter_map, alignment


# How long "Compare chapters" waits for the sites. What is there by then is shown.
_COMPARE_LIMIT_S = 75.0


def run_compare_mode(args: Any, make_request: Callable) -> None:
    """--compare-chapters FILE: which chapters each source of one search row has. FILE is
    {"kind": "comic" | "novel", "title", "language", "sources": [{"site", "url", and of a novel "label",
    "title", "lane"}]}, written by aio_core/search.py _compare. Prints one line of JSON:
    {"compare": {"kind", "unread": [{"site", "label", "kind", "message"}], and "map"
    (build_chapter_map, or null) or "scales" (novels/coverage.py compare) and, with
    --novel-reference, "references" (novels/reference.py beside)}}. Reads lists only, and
    those that are under 15 minutes old from the disk. Never opens a browser check."""
    with open(args.compare_chapters, "r", encoding="utf-8") as f:
        row = json.load(f)
    entries = [e for e in row["sources"] if isinstance(e.get("site"), str) and isinstance(e.get("url"), str)]
    if row["kind"] == "novel":
        out = _compare_novels(entries, args, str(row.get("title") or ""))
    else:
        args.search_language = row.get("language") or None
        records = _fetch_chapters_for_winner(
            SeriesCandidate(canonical_title=str(row.get("title") or ""), canonical_year=None,
                            sources=[SimpleNamespace(site=e["site"], url=e["url"]) for e in entries]),
            args, make_request, on_status=lambda m: print(m, file=sys.stderr), fetch_memo=_list_memo(args),
            lists_only=True, deadline_s=_COMPARE_LIMIT_S)
        there = [r for r in records if r["chapters"] or r.get("locked")]
        title = str(row.get("title") or "")
        chapter_map = build_chapter_map(title, there, bool(getattr(args, "collapse_splits", False)),
                                        _reference_of(args, title, there, make_request))[0] if there else None
        out = {"map": chapter_map, "unread": [_unread(r) for r in records if r not in there]}
        release_own_browsers()
    print(json.dumps({"compare": {"kind": row["kind"], **out}}, ensure_ascii=True), flush=True)


def _unread(record: dict) -> dict:
    """Why a comic site's list is not in the comparison, in the shape of novels/search.py error."""
    handler, why = get_handler_by_name(record["site"]), record.get("failed")
    behind = cf_state.unread(handler) if handler is not None and why is not None else None
    kind = ("empty" if why is None else "busy" if isinstance(why, SiteBusyError) else
            {cf_state.NEEDS_CHECK: "check", cf_state.RATE_LIMITED: "rate_limited", cf_state.REFUSED: "blocked"}[behind.kind]
            if behind and behind.kind in (cf_state.NEEDS_CHECK, cf_state.RATE_LIMITED, cf_state.REFUSED) else
            "slow" if isinstance(why, (TimeoutError, requests.Timeout, requests.ConnectionError)) else "changed")
    return {"site": record["site"], "label": getattr(handler, "display_name", None) or record["site"], "kind": kind,
            "message": f"{type(why).__name__}: {why}" if why else "no chapters listed"}


def _compare_novels(entries: list, args: Any, title: str = "") -> dict:
    """`title`: the row's, by which --novel-reference's databases are asked, once the scales are done."""
    from novels import coverage
    from novels.search import error
    from novels.sources import Net

    factory, request = _scraper_factory_for(args), _search_make_request_factory(timeout=20.0)
    wanted = {e["site"] for e in entries}

    def net(handler: Any) -> Any:
        scraper = factory(handler)
        return Net(lambda url, **kw: request(url, scraper, **kw), scraper)
    sources = {source.site: (source, lambda h=handler: net(h)) for handler, source in novel_sources() if source.site in wanted}
    lists, unread = coverage.read(entries, sources, _COMPARE_LIMIT_S, error)
    scales = coverage.compare(lists)
    shown = {(s["site"], s["url"]) for scale in scales for s in scale["strips"]}
    unread += [{"site": x.site, "label": x.label, "kind": "unnumbered" if x.rows else "empty",
                "message": "its chapters have no numbers" if x.rows else "no chapters listed"}
               for x in lists if (x.site, x.url) not in shown]
    out = {"scales": scales, "unread": unread}
    asked = tuple(getattr(args, "novel_reference", ()) or ())
    if asked:
        from novels.reference import references
        out["references"] = references(asked, title, scales)
    return out


def _readable_sites(source_records: list) -> list:
    """Sites from _fetch_chapters_for_winner records that can serve as a
    download primary: a context and a non-empty list (placeholders are
    already stripped there, so non-empty means readable chapters exist)."""
    return [
        r["site"] for r in source_records
        if r.get("chapters") and r.get("context") is not None and r.get("handler") is not None
    ]


def _catalog_from_records(source_records: list, primary_site: str) -> list:
    """The full readable chapter list of every usable alt site, for the
    multi-source rescue's alt catalog (aio-dl.py grep `_ms_catalog`;
    sites/rescue_pairing.py builds the ordered lists). The per-number
    alternatives dict keeps only the entries the aligner could pair by label,
    which is exactly what sites that number differently break; content-proven
    rescue needs every entry. Same records the dict is built from, so the live
    handler/scraper/context refs are shared, not copied. The primary's own site
    is left out, as in the dict."""
    return [
        {"site": r["site"], "url": r.get("url"), "chapters": list(r["chapters"]),
         "handler": r["handler"], "scraper": r.get("scraper"), "context": r["context"]}
        for r in source_records
        if r.get("site") != primary_site and r.get("chapters")
        and r.get("context") is not None and r.get("handler") is not None
        and r.get("scraper") is not None
    ]


def build_alternatives_from_records(
    source_records: list, alt_sources: list, primary_handler, primary_chapters, args, work: str = "",
) -> dict:
    """The discovery result every multi-source entry point returns, built from
    alt chapter lists already in hand: the per-number alternatives dict
    (aligned with the primary's REAL list as anchor), the consensus, the ranked
    sources for the resume cache and the primary switch, and the full catalog.

    `source_records` are _fetch_chapters_for_winner records; any for the
    primary's own site are left out. `alt_sources` are the ranked sources the
    records were fetched from (objects with .site / .url / .title / .cover),
    echoed as `resolved_sources`. Callers: find_alternatives_for_direct_url,
    build_alternatives_from_payload, alternatives_from_search_state.
    """
    primary_site = primary_handler.name
    records = [r for r in source_records if r.get("site") != primary_site]
    sources_with_chapters: list = [(primary_site, primary_chapters or [])]
    for rec in records:
        sources_with_chapters.append((rec["site"], rec["chapters"]))
    alignment = align_chapter_lists(
        sources_with_chapters,
        collapse_splits=bool(getattr(args, "collapse_splits", False)),
        evidence_numbers=_evidence_numbers(records),
    )

    records_by_site = {rec["site"]: rec for rec in records}
    alternatives_by_chap_num: dict = {}
    for entry in alignment.chapter_map:
        alts = []
        for site, ch_dict in entry.sources:
            if site == primary_site:
                continue
            rec = records_by_site.get(site)
            if not rec or not rec.get("context") or not rec.get("handler"):
                continue
            alts.append({
                "site": site,
                "url": rec["url"],
                "chapter": ch_dict,
                "scraper": rec["scraper"],
                "handler": rec["handler"],
                "context": rec["context"],
            })
        if alts:
            alternatives_by_chap_num[entry.chapter_num] = alts

    return {
        "alternatives_by_chap_num": alternatives_by_chap_num,
        # Whole-number agreement between the collapsed lists. Display only
        # (the breakdown's buckets); None = no overlap.
        "consensus_set": (
            alignment.consensus_set if alignment.consensus_set else None
        ),
        "consensus_max": alignment.consensus_max,
        # {site: every row's number} of the alternatives that listed anything:
        # the peers of the primary's list under --collapse-splits. aio-dl.py
        # builds its PeerEvidence from it (grep _peer_evidence) and reads the
        # ghost check's "does any other site list this number" off it.
        "peer_numbers": {
            site: numbers for site, numbers in alignment.peer_numbers.items()
            if site != primary_site
        },
        # (site, url, title, cover) of the ranked alternatives. aio-dl.py
        # persists these into run_params.json's `multi_source_cache` so a
        # resume rebuilds the alternatives via build_alternatives_from_payload
        # without a cross-site search (grep _build_multi_source_cache_payload).
        "resolved_sources": [
            {"site": s.site, "url": s.url,
             "title": getattr(s, "title", "") or "",
             "cover": getattr(s, "cover", None),
             **({"admitted": "database"} if getattr(s, "by_name", False) else {})}
            for s in alt_sources if s.site != primary_site
        ],
        # The series of the title database these belong to (Work.ref) or "": kept in the
        # resume cache, for what the user takes out of it later (_not_this_series).
        "work": work,
        # Sites whose fetched list had readable chapters, in fetch order. The
        # primary switch in aio-dl.py reads it (grep _pick_primary_switch).
        "readable_sites": _readable_sites(records),
        # Every alt site's full list, for the content-proven rescue.
        "catalog": _catalog_from_records(records, primary_site),
    }


def alternatives_from_search_state(state: dict, primary_handler, primary_chapters, args) -> dict:
    """The discovery result for a --search --multi-source --auto-pick run, from
    the chapter lists the search already fetched (take_latest_multi_source_state),
    so aio-dl.py gets the same alternatives, catalog and resume cache as a
    direct-URL run without a second search or a second round of list fetches.
    The primary is the handler main() actually resolved, not the search's
    alignment anchor; its site is dropped from the alternatives."""
    return build_alternatives_from_records(
        state.get("source_records") or [], state.get("sources") or [],
        primary_handler, primary_chapters, args, work=state.get("work") or "",
    )


class _NovelSearch:
    """The novel side of a search: every enabled site that has novels, and the look-up of the
    series' other names. Takes no part in the comic search's health or failure records. What the
    sites said is novels/search.py Search's; here are their sessions, and the feed that a site
    behind a check is offered to (run_search_mode _update asks it again)."""

    def __init__(self, query: str, args: Any, factory: Callable, request: Callable, timeout: float,
                 feed: Optional[check_feed.CheckFeed], names: Any, on_status: Optional[Callable[[str], None]] = None,
                 link: Optional[series_link.Link] = None) -> None:
        """names: _names_of(args). on_status: gets the lines of progress. link: the pasted one, read; a
        novel's goes into the results (novels/search.py Search `pasted`)."""
        self._status = on_status or (lambda _line: None)
        self.query, self.args, self.timeout, self.feed, self.names = query, args, timeout, feed, names
        self._factory, self._request = factory, request
        self._handlers: dict = {}  # novel site -> its handler
        self._checked: dict = {}   # novel site -> (the pages it last showed a check on, when: ms)
        self._behind: dict = {}    # novel site -> the kind of what stood behind its check
        self._search: Any = None
        self._hits: list = []
        self._names: dict = {}     # the same in every payload
        self._link = link if link and link.novel else None
        self._left_out = 0         # of _handlers, those that this search does not ask by itself
        self._struck: set = set()  # what this search has counted against a site already (novels/pauses.py)
        self._crashed: Optional[dict] = None  # an entry of novel_errors: the last round broke, not a site

    def _net(self, handler: Any) -> Any:
        """A session of its own: the passes are in those born after them."""
        from novels.sources import Net

        scraper = self._factory(handler)
        return Net(lambda url, **kw: self._request(url, scraper, **kw), scraper, timed=True)

    def run(self) -> None:
        """Never raises: it is a thread's whole work, and a search that broke must not look like one that
        found nothing. What the sites had answered is tried again by update()."""
        try:
            self._run()
        except Exception as e:  # noqa: BLE001 - whatever it is, it is said
            self._broke(e, "The novel search failed")

    def _broke(self, e: Exception, what: str) -> None:
        self._crashed = {"site": "", "label": "Novel search", "kind": "crashed", "message": f"{type(e).__name__}: {e}"}
        print(f"[!] {what}: {type(e).__name__}: {e}", file=sys.stderr)
        traceback.print_exception(type(e), e, e.__traceback__)

    def _run(self) -> None:
        from novels.search import Search, label

        names = self.names.ask(self.query, "novel") if self.names else None  # first, so that it runs while the sites are prepared
        off, sources, paused = parse_disable_sites(self.args), [], []
        link = self._link
        for handler, source in novel_sources():
            theirs = link is not None and source.site == link.novel.site
            if theirs or handler.name.lower() not in off:
                # Less than the search waits for a site: what it knows without asking must not be lost with it.
                source.live = max(0.0, min(8.0, self.timeout - 2.0)) if getattr(self.args, "blog_search", True) else 0.0
                self._handlers[source.site] = handler
                sources.append((source, self._net(handler)))
                if not theirs and pauses.paused(source.site):
                    paused.append(source.site)
        link_only = link is not None and link.novel.site.lower() in off
        self._left_out = len(paused) + link_only
        self._search = Search(self.query, sources, self.timeout, names, _not_this_series(self.query, self.args, "novel"), self._on_check,
                              lambda line: self._status(f"[*] Novels: {line}"), pasted=link.novel if link else None, mark=link.mark if link else "",
                              link_only=link_only, paused=paused, max_sites=_max_sites(self.args))
        for site in paused if self.feed is not None else ():
            self.feed.wait_for_click("paused", self._handlers[site].name, label(site), lambda site=site: not pauses.paused(site))
        try:
            self._hits = self._search.round()
        finally:  # update() may still bring the hits these belong to
            self._names = _names_payload(names.result(), "names") if names else {}
            self._remember()

    def _remember(self) -> None:
        """Count the sites that did not answer, for the next searches. Once per search, taken back when the
        answer comes after all. Not when no site answered: then it is the connection."""
        said = self._search.answers()
        if not any(kind == "" for kind, _took in said.values()):
            return
        for site, (kind, _took) in said.items():
            if kind == "":
                pauses.clear(site)
                self._struck.discard(site)
            elif kind == "slow" and site not in self._struck:
                pauses.failed(site)
                self._struck.add(site)

    def health(self) -> dict:
        """The sites' speed as the comics' `site_health` and `tested_sites` (aio_core/search.py
        fold_site_health keeps the kinds apart). A pasted link's site is in neither: nobody chose it for a
        search. What is no matter of speed is in novel_errors."""
        health, tested = [], []
        for site, (kind, took) in (self._search.answers() if self._search else {}).items():
            handler = self._handlers[site]
            if kind in ("", "slow"):
                tested.append(f"novel:{site}")
            if kind == "slow" or (kind == "" and took is not None and took >= SEARCH_SLOW_FANOUT_S):
                health.append({"site": site, "kind": "novel", "display_name": novel_label(site), "host": handler.domains[0], "status": "slow",
                               "reason": "late_fanout" if kind else "slow_fanout", "fanout_s": None if took is None else round(took, 1), "probe_s": None})
        return {"site_health": health, "tested_sites": tested}

    def _on_check(self, source: Any) -> None:
        # Now, not when all have answered: the comic search may pass the same
        # host meanwhile, and its page is off the record then.
        from novels.search import label

        site, handler = source.site, self._handlers[source.site]
        pages = [cf_state.check_page(h) for h in cf_state.pending_hosts(handler)]
        self._checked[site] = pages, int(time.time() * 1000)
        if self.feed is not None:
            self.feed.offer("novel", handler.name, label(site), pages,
                            lambda _page: True,  # asked again with the rest: update()
                            lambda: self._gave_up(site, handler),
                            quiet=not handler.OWN_BROWSER)
            self._refuse(site, handler)  # after a pass, maybe later than update() waited

    def _refuse(self, site: str, handler: Any) -> None:
        if self._search.refused(site):
            self.feed.refuse("novel", handler.name)

    def _gave_up(self, site: str, handler: Any) -> None:
        """The feed got no pass. Behind the check may be a refusal: payload() says that instead.
        On a thread of the feed, and maybe before run() is done."""
        unread = cf_state.unread(handler)
        self._behind[site] = {cf_state.RATE_LIMITED: "rate_limited", cf_state.REFUSED: "blocked"}.get(unread.kind if unread else "")

    def _errors(self) -> list:
        """With the page of each check a person may pass. Of those that it showed, not of those on
        record now: the comic side can have got an ordinary answer there since, and the button has to
        stay while the feed listens for it."""
        out = []
        for e in self._search.errors() if self._search else ():  # None: run() broke before it asked anyone
            behind = self._behind.get(e["site"]) if e["kind"] == "check" else None
            if behind and e.get("answered"):
                continue  # nothing to do about it, and its hits are there
            e = {**e, "kind": behind} if behind else e
            if e["kind"] == "check" and e["site"] in self._checked:
                pages, at = self._checked[e["site"]]
                page = next(filter(_cf_pass.person_may_pass, pages), "")
                # `at`: a pass from before it did not help (lib/checks.js leftOutChecks).
                e = {**e, "at": at, **({"page": page} if page else
                                       {"pass_refused": True} if _cf_pass.pass_refused(pages) else {})}
            if e["kind"] == "slow" and pauses.paused(e["site"]):
                e = {**e, "paused": True}  # the next search leaves it out
            out.append(e)
        return out + ([self._crashed] if self._crashed else [])

    def payload(self) -> dict:
        """novel_eligible_count: the sites it could ask, as the comics' eligible_count (lib/siteHealth.js)."""
        return {"novels": self._hits, "novel_errors": self._errors(), "novel_eligible_count": len(self._handlers) - self._left_out, **self._names}

    def update(self) -> None:
        """Ask the sites that got past their check or whose pause the user ended, and tell the feed when it is in. Takes in what
        came too late for the last round, too. Never raises: what was found before stays, and with
        --search-kind both the comics are printed after it."""
        names = [n for kind in ("novel", "paused") for n in self.feed.take(kind)] if self.feed is not None else []
        if self._search:
            self._remember()  # one may have answered since
        if not names and not (self._search and self._search.late()):
            return
        passed = {site: handler for site, handler in self._handlers.items() if handler.name in names}
        for site, handler in passed.items():
            # Off the record until they show a check again (search_orchestrator _search_passed).
            cf_state.note_passed(*cf_state.pending_hosts(handler))
            self._behind.pop(site, None)
        try:
            self._hits = self._search.round({site: self._net(handler) for site, handler in passed.items()})
            self._crashed = None  # it had everything the sites have said
            self._remember()
        except Exception as e:  # noqa: BLE001 - an answer that novels/search.py cannot read
            self._broke(e, "Later novel answers could not be added")
        if names:
            self.feed.finish("novel")
            self.feed.finish("paused")
            for site, handler in passed.items():  # after finish(): _on_check may have come before it
                self._refuse(site, handler)


def _max_sites(args: Any) -> Optional[int]:
    """--search-max-sites, None without one."""
    n = getattr(args, "search_max_sites", None)
    return max(1, int(n)) if n else None


def _names_of(args: Any, link: bool = False) -> Any:
    """The title look-up of --names-lookup (works/resolve.py Resolver, `ask(query, "comic" | "novel")`), or
    None. One for a whole search: both kinds are in one answer of the database.
    link: a pasted one is searched, which always asks (user decision 2026-12-28): the title is one
    site's, not what a person would type. A person waits for it, so it is no sweep."""
    if not link and not getattr(args, "names_lookup", False):
        return None
    from novels.titles import name_key
    from sites.search_join import comic_key
    from works.model import COMIC, NOVEL
    from works.resolve import Resolver

    hours = getattr(args, "names_max_age_hours", None)
    return Resolver({COMIC: comic_key, NOVEL: name_key}, max_age_h=24.0 if hours is None else max(0.0, hours),
                    sweep=bool(getattr(args, "names_sweep", False)) and not link)


def _names_payload(found: Any, key: str) -> dict:
    """`names` (of the novels) or `comic_names` in the JSON, only when a database knew the series: what
    the app shows of it, with the credit that MangaBaka's licence asks for (NamesCredit.jsx). When one could
    not be asked, only `<key>_failed` (electron/sync/find-sources.js); the reason is on stderr."""
    if not found.selected:
        failed = False
        for n in found.notes:
            if n["status"] in ("late", "limited", "failed"):
                failed = True
                print(f"[*] Other names could not be looked up{' at ' + n['source'] if n['source'] else ''}: {n.get('detail') or n['status']}", file=sys.stderr)
        return {f"{key}_failed": True} if failed else {}

    def about(w: Any) -> dict:
        return {"id": w.ref, "title": w.names[0] if w.names else "", "year": w.year, "url": w.url}
    return {key: {"works": [about(w) for w in found.works], "via": about(found.via) if found.via else None,
                  "sources": sorted({w.source for w in found.works})}}


def _not_this_series(query: str, args: Any, kind: str) -> Callable[[str], set]:
    """`removed` of novels/search.py Search and of search_all. An entry counts for its series of the database and for
    the query it was made under, so that it holds when a look-up fails or is switched off."""
    if kind == "novel":
        from novels.titles import name_key as key_of
    else:
        from sites.search_join import comic_key as key_of

    entries: list = []
    path = getattr(args, "not_this_series", None)
    if path:
        try:
            with open(path, "r", encoding="utf-8") as f:
                entries = [e for e in json.load(f) if isinstance(e, dict) and e.get("kind") == kind
                           and isinstance(e.get("site"), str) and isinstance(e.get("url"), str)]
        except (OSError, ValueError, TypeError) as e:
            print(f"[!] The list of results that are not of their series could not be read: {e}", file=sys.stderr)
    key = key_of(query)
    return lambda work: {(e["site"], e["url"]) for e in entries
                         if (e.get("work") == work if work else bool(key) and key_of(str(e.get("query") or "")) == key)}


def _shown(candidates: list) -> list:
    """The rows a download may be taken from: not what the user took out of its series."""
    return [c for c in candidates if not c.removed]


def _primary_of(anchor: Optional[str], diagnostics: dict, sources: list) -> Optional[str]:
    """The site that a --multi-source --auto-pick run downloads from: the anchor (the most chapters),
    unless only a name of the title database brought that one in while the query itself found
    another that has chapters."""
    by_name = {s.site for s in sources if s.by_name}
    found = [s.site for s in sources if not s.by_name and (diagnostics.get(s.site) or {}).get("unique_main_chapters")]
    if anchor not in by_name or not found:
        return anchor
    return max(found, key=lambda site: diagnostics[site]["unique_main_chapters"])  # the first of equals: the better source


def _with_page(entry: dict, handler: Any) -> dict:
    """A left-out site's entry, with `page` when a person may pass its check: what the
    app's "Pass the check" button opens (components/PassCheck.jsx). Asked for each
    payload, since a look at the check can change the answer."""
    hosts = cf_state.pending_hosts(handler) if handler is not None else []
    page = _cf_pass.page_for_person(hosts)
    if page:
        return {**entry, "page": page}
    # No button, and the reason is not the check (sites/cf_pass.py pass_refused).
    return {**entry, "pass_refused": True} if _cf_pass.pass_refused(hosts) else entry


def _read_link(text: str, args: Any, factory: Callable, request: Callable, memo: FetchMemo, wait_for_pass: bool) -> series_link.Link:
    """What a pasted link leads to. wait_for_pass: a check may be passed in a hidden browser right here,
    as in a download (--auto-pick); else it is an error, which _past_its_check takes on."""
    with nullcontext() if wait_for_pass else _cf_pass.no_quiet_pass():
        link = series_link.read(text, factory, request, memo)
    if link.error and link.error["kind"] == "check":
        link.error = {**_with_page(link.error, link.handler), "at": int(time.time() * 1000)}
    return link


def _past_its_check(link: series_link.Link, feed: check_feed.CheckFeed, records: Optional[_Records],
                    payload: Callable[[series_link.Link], dict], read: Callable[[], series_link.Link]) -> series_link.Link:
    """A link whose page is behind a browser check: gets past it as a site of a search does (a hidden
    browser, then the "Pass the check" button, for as long as a search would listen for it) and reads the
    link again. What comes back is the link to go on with, or the one that says why it cannot be read."""
    handler = link.handler
    pages = [cf_state.check_page(h) for h in cf_state.pending_hosts(handler)]
    if not feed.offer("link", handler.name, link.label, pages, lambda _page: True, quiet=not handler.OWN_BROWSER):
        return link

    def on_change(_found: bool) -> None:
        nonlocal link
        if feed.take("link"):
            cf_state.note_passed(*cf_state.pending_hosts(handler))
            link = read()
            feed.finish("link")
            if link.error and link.error["kind"] == "check":
                feed.refuse("link", handler.name)
        if records is not None:
            records.send(feed.sites(), payload(link), more="person" if link.error else "work")

    if records is not None:
        records.send(feed.sites(), payload(link), more="person")
    check_feed.drain(feed, on_change, _PASSES_LIMIT_S, person_s=_PERSON_LIMIT_S if records is not None else 0.0)
    if link.error and link.error["kind"] == "check":
        # Behind the check may be a refusal that only the browser met.
        found = series_link.recorded(handler, link.url)
        entry = {**{k: v for k, v in link.error.items() if k not in ("page", "pass_refused")}, **(found or {})}
        link.error = _with_page(entry, handler) if entry["kind"] == "check" else entry
    return link


# Cross-file: aio-dl.py EVENT_MARK (downloads' records). A search's records are
# {"results": <the --search-json payload>, "waiting": [{site, label, state}]};
# "results" is left out while it is the same as in the record before. Read by engine-host.js
# (grep EVENT_MARK) and aio_core/search.py _record.
_RECORD_MARK = "\x1e"

# How long a finished search goes on passing checks. Not a target: it ends with the
# last hidden pass (_cf_pass.QUIET_WAIT_S each, QUIET_TABS at once), this only ends
# one that hangs.
_PASSES_LIMIT_S = 300.0


# How long the Search tab's search listens for a person to pass a check, since the last
# one passed (user decision 2026-12-23). As long as the button's window stays open.
_PERSON_LIMIT_S = _cf_pass.BUTTON_WAIT_S


class _Records:
    """What a --search-stream run prints (read by aio_core/search.py _record): {waiting, results?, more?} per
    line. `results` is whole, and left out while nothing in it changed. `more`: "work" while the search
    itself goes on (`pending` in the results names the kinds that are not in them yet); absent when only the
    sites in `waiting` can still add something. Locked: the novels' thread sends while the comics are searched."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sent: dict = {}

    def send(self, waiting: list, results: Optional[dict] = None, more: str = "") -> None:
        """results=None: they are being changed; send the sites only."""
        with self._lock:
            record: dict = {"waiting": waiting, **({"more": more} if more else {})}
            if results is not None and results != self._sent.get("results"):
                record["results"] = results
            elif (waiting, more) == (self._sent.get("waiting"), self._sent.get("more")):
                return
            self._sent = {**self._sent, "more": more, **record}
            sys.stdout.write(_RECORD_MARK + json.dumps(record, ensure_ascii=True) + "\n")
            sys.stdout.flush()


def _finish_with_checks(feed: check_feed.CheckFeed, results: Callable[[], dict],
                        update: Callable[[], None], records: Optional[_Records]) -> None:
    """Print a finished search and what its feed still brings in. `results()` is
    the payload as it stands, `update()` takes what the feed found into it, and what
    a novel site answered after its time (called once more at the end for that).

    records (the Search tab, --search-stream): every state is a record, the first at
    once, the last with nothing waiting. None: one answer, when all are in: a
    caller that keeps the answer (Device Sync's Find sources) would never see the
    sites that came later (user decision 2026-12-23)."""
    def on_change(found: bool) -> None:
        if found and records is None:
            update()
        elif found:
            # Rating can take minutes, and the indicator goes on meanwhile.
            with ThreadPoolExecutor(max_workers=1) as pool:
                job = pool.submit(update)
                while not wait([job], timeout=0.5).done:
                    feed.look()  # a check passed meanwhile is searched beside it
                    records.send(feed.sites())
            job.result()
        if found:
            release_own_browsers()
        if records is not None:
            records.send(feed.sites(), results())

    if records is not None:
        records.send(feed.sites(), results())
    release_own_browsers()
    try:
        check_feed.drain(feed, on_change, _PASSES_LIMIT_S, person_s=_PERSON_LIMIT_S if records is not None else 0.0)
    finally:
        feed.close()
    update()
    if records is not None:
        records.send([], results())
    else:
        print(json.dumps(results(), ensure_ascii=False, indent=2))


def run_search_mode(
    args: Any,
    make_request: Callable,
    record_rate_limit: Optional[Callable[[str, float], None]] = None,
) -> Optional[str]:
    """Entry point called by aio-dl.py when args.search is set.

    Args:
      args: argparse Namespace (must include args.search; optional args.auto_pick,
            args.search_language, args.search_parallelism, etc.)
      make_request: aio-dl.py's make_request — kept in the signature for
            symmetry with the rest of the codebase, but NOT used directly
            for the search probes themselves. The aio-dl.py make_request
            retries 6× with exp-backoff capped at 45s — fine for chapter
            downloads, fatal for parallel search where one slow site
            could lock the orchestrator for minutes. We build a fast-fail
            request shim here instead. The probe-failure cache still hooks
            into _record_rate_limit (passed as record_rate_limit) so a
            host that times out twice is suppressed for 1h via the same
            cooldown machinery used by the download path.
      record_rate_limit: aio-dl.py's _record_rate_limit (host, delay) — used
            by the probe-failure cache to suppress dead hosts via existing
            rate-limit machinery.

    Returns:
      None if --auto-pick was not set (we printed JSON and the caller should
        exit cleanly).
      str URL of the winning candidate's top source if --auto-pick was set
        (caller should set args.comic_url and fall through to normal flow).

    Raises SystemExit on user-facing errors (no candidates with --auto-pick,
    empty query, etc.) so the message reaches stderr cleanly.
    """
    query = (getattr(args, "search", "") or "").strip()
    if not query:
        sys.exit("--search requires a non-empty title.")

    # Per-run fetch memo (sites/fetch_memo.py, 2026-07-12): shared by the
    # matched-page probe phase and the winner chapter fetch so each
    # (site, url)'s context + chapter list is fetched from the network at
    # most once per run.
    fetch_memo = _list_memo(args)

    language = getattr(args, "search_language", None) or getattr(args, "language", "en") or "en"
    parallelism = max(1, int(getattr(args, "search_parallelism", 6) or 6))
    timeout = float(getattr(args, "search_timeout", DEFAULT_PER_SITE_TIMEOUT_S) or DEFAULT_PER_SITE_TIMEOUT_S)
    min_match = float(getattr(args, "search_min_match", DEFAULT_MIN_MATCH) or DEFAULT_MIN_MATCH)
    auto_pick = bool(getattr(args, "auto_pick", False))
    json_output = bool(getattr(args, "search_json", False)) or not auto_pick

    cache = ProbeFailureCache(record_cooldown=record_rate_limit)
    img_cache = ImageQualityCache(language=language)
    factory = _scraper_factory_for(args)
    search_mr = _search_make_request_factory(timeout=timeout, attempts=2)

    # Status output always goes to stderr — JSON consumers reading stdout
    # are unaffected, but a user who pipes the JSON still sees progress in
    # their terminal.
    def _status(msg: str) -> None:
        # One write: the novel side's thread speaks at the same time, and print() writes the line's end apart.
        sys.stderr.write(f"{msg}\n")

    # Sites behind a check are passed beside the search (sites/check_feed.py). An
    # --auto-pick run goes on to download, so it takes what is back by the end and
    # waits for nothing.
    answers_json = json_output and not auto_pick
    stream = answers_json and bool(getattr(args, "search_stream", False))
    records = _Records() if stream else None
    feed = check_feed.for_search(_status, hold=answers_json, person=stream)

    kind = getattr(args, "search_kind", None) or "comics"

    # A pasted link is read first (sites/series_link.py). Its title is what the sites are asked for, and
    # its entry goes into the search of its own kind. A search for the other kind only shows it beside
    # that one's results (user decision 2026-12-28): `beside`.
    link: Optional[series_link.Link] = None
    beside: dict = {}

    def _bare(of: Optional[series_link.Link], **more: Any) -> dict:
        """The payload before anything was searched."""
        return {"query": of.title if of and not of.error else query, "language": language,
                **({"link": of.to_json()} if of else {}), "candidates": [], **more}

    if series_link.is_link(query):
        _status(f"[*] Reading your link: {query}")

        def _read() -> series_link.Link:
            return _read_link(query, args, factory, search_mr, fetch_memo, wait_for_pass=not answers_json)
        link = _read()
        if link.error and link.error["kind"] == "check" and feed is not None and answers_json:
            _status(f"[!] {link.label}: {link.error['message']}; passing it")
            link = _past_its_check(link, feed, records, _bare, _read)
        if link.error:
            if feed is not None:
                feed.close()
            release_own_browsers()
            _status(f"[!] {link.label}: {link.error['message']}")
            if not answers_json:
                sys.exit(f"The link could not be read. {link.label}: {link.error['message']}")
            if records is not None:
                records.send([], _bare(link))
            else:
                print(json.dumps(_bare(link), ensure_ascii=False, indent=2))
            return None
        if link.kind == "novel" and auto_pick:
            if feed is not None:
                feed.close()
            return link.url
        query = link.title
        _status(f"[*] Your link: '{query}' on {link.label}")
        if link.kind == "novel" and kind == "comics":
            from novels.search import card
            beside = {"novels": [card(link.novel)], "novel_errors": []}
        elif link.kind == "comic" and kind == "novels":
            beside = {"candidates": [candidate_of_link(link.comic).to_json()]}
        if records is not None:  # the title at once: the screen names it while the sites are asked
            records.send(feed.sites() if feed is not None else [],
                         _bare(link, pending=["comics", "novels"] if kind == "both" else [kind]), more="work")
    names = _names_of(args, link=link is not None)
    novels = None
    novel_thread = None
    comics_in = threading.Event()

    def _novel_work() -> None:
        """The novels' thread. In a streamed search for both kinds they are mostly done long before the
        comics, whose pages are compared: they are shown until then, with how the checks of their
        sites go. A site that passes its check meanwhile is asked again afterwards (_update)."""
        novels.run()
        while records is not None and kind == "both" and not comics_in.is_set():
            if feed is not None:
                feed.look()
            records.send(feed.sites() if feed is not None else [],
                         _bare(link, pending=["comics"], **novels.payload()), more="work")
            comics_in.wait(check_feed.LOOK_EVERY_S)

    if kind == "novels" or (kind == "both" and not auto_pick):  # --auto-pick takes a comic, and would not wait for them
        novels = _NovelSearch(query, args, factory, search_mr, timeout, feed, names, _status, link)
        novel_thread = threading.Thread(target=_novel_work, daemon=True)
        novel_thread.start()
    if kind == "novels":
        novel_thread.join()

        def _novel_results() -> dict:
            return {**_bare(link), **novels.payload(), **novels.health(), **beside}

        if feed is not None:
            _finish_with_checks(feed, _novel_results, novels.update, records)
        else:
            novels.update()
            print(json.dumps(_novel_results(), ensure_ascii=False, indent=2))
        return None

    # Search-health sink (2026-07-13): search_all fills this with per-site
    # slow/down verdicts + phase timings; surfaced in the JSON payload below so
    # the UI can recommend disabling chronically slow/down sites.
    diag: dict = {}
    comic_names = names.ask(query, "comic") if names else None
    if comic_names and getattr(args, "names_sweep", False) and link is None:
        # A sweep may wait minutes for its turn: before the sites are asked, or the time in which
        # they can be asked under the other names (_FANOUT_DEADLINE_S) would be over.
        comic_names.result()
    candidates = search_all(
        query,
        factory,
        search_mr,
        language=language,
        parallelism=parallelism,
        per_site_timeout_s=timeout,
        min_match=min_match,
        probe_failure_cache=cache,
        img_quality_cache=img_cache,
        seed_hits=[link.comic] if link and link.comic else None,
        # Search mode probes every eligible source (including the seed
        # source, when --search was given a URL) so the JSON output carries
        # comparable ratings. The SKIP_QUALITY_PROBE class-attr opt-out is
        # honored in search_orchestrator._probe_eligible (a generic hook - no
        # handler sets it today) - no plumbing here.
        on_status=_status,
        seeded_only=bool(getattr(args, "seeded_only", False)),
        probe_min_seed=quality_floor(args),
        # Probe scope (2026-07-12, user decision): --auto-pick only ever
        # reads candidates[0] → probing other candidates' sources is pure
        # waste (1). UI searches (JSON output) probe the top TWO candidates
        # ("titles can be slightly different" — keep the runner-up
        # comparable); candidates #3+ fall back to seed and carry
        # quality_basis="seed" so SearchSourceCard flags them. Candidate
        # ORDER is unaffected (pure title-match).
        probe_candidate_limit=(1 if auto_pick else 2),
        fetch_memo=fetch_memo,
        # Drop the user's disabled sites from the fan-out + probe entirely.
        exclude_sites=parse_disable_sites(args),
        diagnostics=diag,
        check_feed=feed,
        names=comic_names,
        removed=_not_this_series(query, args, "comic"),
        max_sites=_max_sites(args),
    )
    # The same in every payload, as search_all's own rows are: an answer comes in time or not at all.
    names_payload = _names_payload(comic_names.result(), "comic_names") if comic_names else {}

    multi_source = bool(getattr(args, "multi_source", False))

    # Multi-source: fetch chapter lists for the winner's sources and align
    # them, for the JSON chapter map and (--auto-pick) the primary choice; the
    # fetched lists are handed to aio-dl.py for the rescue (search_ms_state).
    # map_state: the last map and the sources it is of, plus the ones whose list
    # could not be read, which an update does not try again.
    map_state: dict = {"key": None, "map": None, "ms": None, "failed": set()}

    def _map_winner(candidates: list) -> None:
        """Make the map for candidates[0], unless it is of the same sources. An
        update can bring the winner a source or put another series first."""
        candidates = _shown(candidates)
        if not (multi_source and candidates):
            return
        winner = candidates[0]
        # Apply quality threshold to the WHOLE candidate's sources before
        # fetching chapter lists, so we don't waste time pre-fetching from
        # low-quality / foreign-language sites that would never be picked
        # as alternatives anyway.
        quality_min = quality_floor(args)
        # Keep top-ranked source even if it's below threshold (it's the
        # primary the user picks via --auto-pick); just filter the rest.
        eligible_alts = _filter_and_rank_alt_sources(
            winner.sources[1:],  # skip top
            primary_host="",  # no primary-host yet; --auto-pick uses winner.sources[0]
            quality_min=quality_min,
            primary_edition=getattr(winner.sources[0], "edition", None),
            rank_pool=winner.sources,
            link_too=True,
        )
        # The winner candidate is reduced to: top source + eligible alts.
        winner = SeriesCandidate(
            canonical_title=winner.canonical_title,
            canonical_year=winner.canonical_year,
            sources=[winner.sources[0]] + eligible_alts,
        )
        key = [(s.site, s.url) for s in winner.sources]
        if key == map_state["key"]:
            return
        map_state["key"] = key
        winner = SeriesCandidate(
            canonical_title=winner.canonical_title,
            canonical_year=winner.canonical_year,
            sources=[s for s in winner.sources if (s.site, s.url) not in map_state["failed"]],
        )
        map_state["map"] = map_state["ms"] = None
        if winner.sources:
            source_records = _fetch_chapters_for_winner(
                winner, args, make_request, on_status=_status,
                fetch_memo=fetch_memo,
            )
            _status(fetch_memo.stats_line())
            map_state["failed"].update(
                (r["site"], r["url"]) for r in source_records if not (r.get("chapters") or r.get("locked")))
            map_state["map"], alignment = build_chapter_map(
                winner.canonical_title, source_records, bool(getattr(args, "collapse_splits", False)),
                _reference_of(args, winner.canonical_title, source_records, make_request))
            # The alignment anchor (most chapters) becomes the download
            # primary below. The fetched records ride to aio-dl.py as they are
            # (live scraper/handler/context refs): main() builds the
            # alternatives, catalog and resume cache from them once it has
            # resolved the primary and fetched ITS list (grep
            # alternatives_from_search_state), the same as a direct-URL run.
            # Alternatives keyed here would be keyed on the anchor's list as
            # the search saw it, not on the list the download walks.
            map_state["ms"] = {
                "anchor_site": _primary_of(next(
                    (s for s, d in alignment.merge_diagnostics.items()
                     if d.get("role") == "anchor"),
                    None,
                ), alignment.merge_diagnostics, winner.sources),
                "source_records": source_records,
                # Ranked as the search ranked them (top source first); the
                # resume cache and the primary switch keep this order.
                "sources": list(winner.sources),
                "work": winner.work,
            }

    _map_winner(candidates)
    winner_chapter_map = map_state["map"]
    search_ms_state = map_state["ms"]  # handed to aio-dl.py main() via take_latest_multi_source_state

    def _results() -> dict:
        payload = {**_bare(link), "candidates": [c.to_json() for c in candidates], **names_payload, **beside}
        # Per-site slow/down verdicts (2026-07-13) — absent when every site was
        # healthy, so the UI shows no callout. eligible_count lets the UI's
        # "Disable & re-search" guard avoid emptying the roster.
        if diag.get("site_health"):
            payload["site_health"] = [
                _with_page(e, get_handler_by_name(e["site"])) if e["status"] == cf_state.NEEDS_CHECK else e
                for e in diag["site_health"]]
        if diag.get("eligible_count") is not None:
            payload["eligible_count"] = diag["eligible_count"]
        # tested_sites = the sites actually searched this run. The UI decays a
        # tracked site's strike only when it was tested-and-healthy (in here,
        # absent from site_health); an untested site is left alone. Emitted
        # whenever the search fanned out at all (search_orchestrator.py).
        if diag.get("tested_sites"):
            payload["tested_sites"] = diag["tested_sites"]
        if map_state["map"] is not None:
            payload["winner_chapter_map"] = map_state["map"]
        if novels is not None:
            payload.update(novels.payload())
            for key, rows in novels.health().items():
                payload[key] = [*payload.get(key, ()), *rows]
        return payload

    def _update() -> None:
        nonlocal candidates
        if novels is not None:
            novels.update()
        if feed.found("comic"):
            candidates = feed.regroup()
            _map_winner(candidates)
            feed.finish("comic")

    if answers_json:
        comics_in.set()
        if novel_thread is not None:
            novel_thread.join()  # has deadlines of its own, whatever its sites do
        if feed is not None:
            _finish_with_checks(feed, _results, _update, records)
        else:
            if novels is not None:
                novels.update()
            print(json.dumps(_results(), ensure_ascii=False, indent=2))
        return None

    # --auto-pick path
    if feed is not None:
        feed.close()
    candidates = _shown(candidates)
    if not candidates:
        sys.exit(f"No candidates found for '{query}'.")
    winner = candidates[0]
    if not winner.sources:
        sys.exit(f"Top candidate '{winner.canonical_title}' has no sources.")
    # What only another name brought in is the last choice, as in _primary_of.
    top = winner.sources[0]
    if top.by_name:
        top = next((s for s in winner.sources if not s.by_name and s.basis != "unreachable" and s.actual_chapter_count != 0), top)

    # Multi-source informational output for --auto-pick path.
    if winner_chapter_map is not None:
        diags = winner_chapter_map.get("merge_diagnostics", {})
        total = winner_chapter_map.get("total_chapters_aligned", 0)
        print(
            f"[*] Multi-source alignment for '{winner.canonical_title}': "
            f"{total} chapters across {len(diags)} sources",
            file=sys.stderr,
        )
        # Show effective count (split-collapsed) alongside raw entries when
        # they diverge — flags inflated catalogs at a glance. Same data the
        # UI surfaces in SearchChapterMap.
        for site, info in diags.items():
            n = info.get("total_chapters", 0)
            eff = info.get("effective_chapters", n)
            comp = info.get("compatibility", 0)
            note = info.get("skipped_reason", "")
            count_str = (
                f"chapters={n:>4}"
                if eff == n
                else f"chapters={eff:>4} (raw {n})"
            )
            print(
                f"    {site:18s} {count_str} compat={comp:.0%} "
                + (f"({note})" if note else ""),
                file=sys.stderr,
            )

    # In multi-source mode, the alignment ANCHOR (source with most chapters)
    # is the better primary download source than winner.sources[0] (which
    # ranks by title-match+seed and may be DMCA-affected). Switch to the
    # anchor's URL so primary downloads have full coverage; alternatives
    # remain available for per-chapter fallback.
    primary_url = top.url
    primary_site = top.site
    if search_ms_state is not None:
        anchor_site = search_ms_state.get("anchor_site")
        if anchor_site:
            anchor_record = next(
                (r for r in search_ms_state["source_records"]
                 if r["site"] == anchor_site),
                None,
            )
            if anchor_record and anchor_record.get("url"):
                primary_url = anchor_record["url"]
                primary_site = anchor_site
            if primary_site != top.site:
                print(
                    f"[*] Multi-source: switching primary from '{top.site}' to "
                    f"'{primary_site}' (anchor with most chapters)",
                    file=sys.stderr,
                )

    print(
        f"[*] --auto-pick selected '{winner.canonical_title}' "
        f"from {primary_site} (match={top.title_match:.2f}, seed={top.seed_quality:.2f})",
        file=sys.stderr,
    )

    # Stash the fetched records on a module attribute so aio-dl.py main() can
    # pick them up after run_search_mode returns: live scrapers/handlers/
    # contexts can't ride the str return value.
    global _LATEST_MULTI_SOURCE_STATE
    _LATEST_MULTI_SOURCE_STATE = search_ms_state
    return primary_url


# Side-channel from run_search_mode to aio-dl.py main(): {"anchor_site",
# "source_records" (live refs), "sources" (ranked)}. Set on the --auto-pick
# path with --multi-source; main() takes it right after the call and turns it
# into alternatives once the primary is resolved (alternatives_from_search_state,
# aio-dl.py grep _ms_search_state). None when multi-source is off.
_LATEST_MULTI_SOURCE_STATE = None


def take_latest_multi_source_state():
    """One-shot getter: returns the multi-source state from the most recent
    run_search_mode call and clears it."""
    global _LATEST_MULTI_SOURCE_STATE
    val = _LATEST_MULTI_SOURCE_STATE
    _LATEST_MULTI_SOURCE_STATE = None
    return val


# Bases whose source served pages to the matched-page probe (sites/
# match_session.py). User decision 2026-10-18 ("all measured"): every such
# source is a fallback whatever its rating, ordered by quality; the seed floor
# only gates sources the probe never measured.
_SERVED_BASES = frozenset({"matched", "partial", "solo", "unmatched"})


def _edition_of(s) -> str:
    """'alternate' for a fan-colored / different edition, else 'original'
    (undecided counts as original). Mirror: editionOf in
    UI-source/src/lib/prefetchedAlts.js."""
    return "alternate" if getattr(s, "edition", None) == "alternate" else "original"


def quality_floor(args) -> float:
    """--multi-source-quality-min: the seed_quality a site needs to have its pages
    sampled by the search (search_all probe_min_seed) and, unmeasured, to serve as a
    fallback (_filter_and_rank_alt_sources). One value for both, so a site the user lets
    in is also measured."""
    value = getattr(args, "multi_source_quality_min", None)
    return CHAPTER_PROBE_MIN_SEED if value is None else float(value)


def _filter_and_rank_alt_sources(
    sources, *, primary_host: str = "", quality_min: float = 0.65,
    primary_edition: Optional[str] = None, rank_pool=None, link_too: bool = False,
) -> list:
    """Filter a winner candidate's sources down to the fallback list, in the
    search's own source order (search_orchestrator.source_rank_key). That
    order is chapter_merger's alignment input order, so it also breaks a
    chapter-coverage tie for the anchor in favour of the better copy (plan
    decision E) and orders the primary switch's targets.

    Kept:
      - every source that served pages to the matched-page probe (basis in
        _SERVED_BASES), whatever its rating (user decision "all measured");
      - an unmeasured source (pending / seed) when seed_quality >= quality_min:
        unknown-quality extras default to 0.50 and are mostly foreign-language
        (raise or lower with --multi-source-quality-min).
    Dropped: the primary's host, SKIP_MULTI_SOURCE handlers, `unreachable`
    sources (every page fetch failed), and sources of another edition than
    the primary's (decision: a colored copy never fills a B&W download, nor the
    reverse; primary_edition None = original).

    link_too: the source of a pasted link is kept whatever its seed_quality (the
    search's chapter map; user decision 2026-12-28).

    rank_pool: the whole candidate's sources, when `sources` is a slice of it,
    so the title band is measured from the candidate's best title match.
    """
    want = "alternate" if primary_edition == "alternate" else "original"
    eligible = []
    for s in sources:
        if primary_host and urlparse(s.url).netloc.lower() == primary_host:
            continue
        # Generic opt-out for a handler whose chapter-list fetch is far more
        # expensive than its peers'; NO handler sets it today (comix used
        # to). Same check in build_alternatives_from_payload.
        handler = get_handler_by_name(s.site)
        if handler is not None and getattr(handler, "SKIP_MULTI_SOURCE", False):
            continue
        basis = getattr(s, "basis", None)
        if basis == "unreachable" or _edition_of(s) != want:
            continue
        if basis in _SERVED_BASES or s.seed_quality >= quality_min or (link_too and getattr(s, "pasted", False)):
            eligible.append(s)
    best = best_title_of(list(rank_pool) if rank_pool is not None else list(sources))
    eligible.sort(key=lambda s: source_rank_key(s, best))
    return eligible


def find_alternatives_for_direct_url(
    primary_url: str,
    primary_handler,
    primary_context,
    primary_chapters,
    args,
    make_request,
    record_rate_limit=None,
    on_status=None,
):
    """Build a `_multi_source_alternatives`-shaped dict for a direct-URL
    invocation (no --search). Same data shape as the search-driven path
    produces; aio-dl.py's _process_chapter_strict reads it identically.

    Flow:
      1. Determine the series title from the primary's already-fetched
         context (fetch_comic_context; for MangaFire this is now a plain
         JSON API call — no browser fallback needed).
      2. Run the search orchestrator using that title — finds candidates
         across all search-capable handlers.
      3. Take the top candidate's sources, drop any whose host matches
         primary's URL (avoid querying primary as its own alternative).
      4. Pre-fetch chapter lists for the alternatives in parallel.
      5. Run alignment with primary's chapters as anchor (since primary
         is what the user picked — its chapter set is canonical for the
         download).
      6. Return a dict with alternatives_by_chap_num AND the consensus_set
         from alignment so the download path can refine its collapse rules
         with cross-source duplicate detection (2026-05-27).

    Return shape:
      {
        "alternatives_by_chap_num": Dict[float, List[alt]],
        "consensus_set": Set[float] | None,    # None when single source / no overlap
        "consensus_max": float | None,
      }
    Returns {"alternatives_by_chap_num": {}, ...} when search yields nothing,
    when no alternatives have chapters, or on any failure. The user's direct-
    URL download still proceeds; multi-source just provides no fallback in
    that case.
    """
    _empty_result = {
        "alternatives_by_chap_num": {},
        "consensus_set": None,
        "consensus_max": None,
        "resolved_sources": [],
        "readable_sites": [],
    }
    # Step 1: title.
    title = (
        getattr(primary_context, "title", None)
        or (primary_context.comic.get("title") if getattr(primary_context, "comic", None) else None)
        or ""
    )
    title = (title or "").strip()
    # (MangaFire's fetch_comic_context now returns a real title from JSON — the
    # old Playwright "Unknown Title" CF-block fallback was removed with the 2026
    # REST-API rewrite.)
    if not title:
        if on_status:
            on_status("[!] Multi-source: couldn't determine title from URL; skipping alternatives discovery")
        return _empty_result

    if on_status:
        on_status(f"[*] Multi-source: searching for alternatives to '{title}'...")

    # Step 2: search.
    timeout = float(getattr(args, "search_timeout", DEFAULT_PER_SITE_TIMEOUT_S) or DEFAULT_PER_SITE_TIMEOUT_S)
    parallelism = max(1, int(getattr(args, "search_parallelism", 6) or 6))
    min_match = float(getattr(args, "search_min_match", DEFAULT_MIN_MATCH) or DEFAULT_MIN_MATCH)
    language = (
        getattr(args, "search_language", None)
        or getattr(args, "language", "en")
        or "en"
    )

    cache = ProbeFailureCache(record_cooldown=record_rate_limit)
    img_cache = ImageQualityCache(language=language)
    factory = _scraper_factory_for(args)
    search_mr = _search_make_request_factory(timeout=timeout, attempts=2)
    # Per-run fetch memo (sites/fetch_memo.py): probe → winner-fetch reuse,
    # same as run_search_mode. Scoped to this discovery call.
    fetch_memo = _list_memo(args)

    # Checked sites that get through before this ends take part; it waits for none.
    feed = check_feed.for_search(on_status, hold=False)
    names = _names_of(args)
    names = names.ask(title, "comic") if names else None
    removed = _not_this_series(title, args, "comic")
    candidates = _shown(search_all(
        title,
        factory,
        search_mr,
        language=language,
        parallelism=parallelism,
        per_site_timeout_s=timeout,
        min_match=min_match,
        probe_failure_cache=cache,
        img_quality_cache=img_cache,
        # Direct-URL --multi-source: the primary is committed (we download
        # from primary_url regardless) but still probed, not skipped: its
        # pages are what the alternatives are compared with, and its edition
        # decides which alternatives qualify (_filter_and_rank_alt_sources).
        on_status=on_status,
        seeded_only=bool(getattr(args, "seeded_only", False)),
        probe_min_seed=quality_floor(args),
        # Only candidates[0] is consumed below (`home` makes it the primary's row
        # when rows are series) — probing the sub-series
        # candidates' sources would be pure waste on the download-start
        # path (2026-07-12 perf change; ranking unaffected — candidate
        # order is pure title-match).
        probe_candidate_limit=1,
        fetch_memo=fetch_memo,
        # Don't fan out to the user's disabled sites when discovering
        # alternatives; aio-dl.py also guard-filters the assembled dict to catch
        # prefetched/cached alts that predate the disable.
        exclude_sites=parse_disable_sites(args),
        max_sites=_max_sites(args),
        # The primary page's own other names (the handler's alt_names, read off
        # the series page this download already fetched — never AniList
        # synonyms, which aren't written back into ctx.comic). Same role as a
        # pasted link's alt_titles in run_search_mode: sites that list the series
        # only under another name get searched AND scored by it. Without this,
        # a MangaFire "Monster Tale" download found no alternative on the
        # sites that list it as "Bakemonogatari". See search_all title_variants.
        title_variants=_primary_alt_names(primary_context),
        check_feed=feed,
        names=names,
        removed=removed,
        home=_primary_hit(primary_url, primary_handler, title, primary_context),
    ))
    if feed is not None:
        feed.close()
    works = names.result().works if names is not None else ()
    if any(same_page(url, primary_url) for w in ("", *(w.ref for w in works)) for _site, url in removed(w)):
        if on_status:
            on_status("[!] Multi-source: you marked this as another series than what the other sites have under this name; no alternatives")
        return _empty_result
    if not candidates:
        if on_status:
            on_status("[!] Multi-source: no search candidates found; no alternatives available")
        return _empty_result

    # Step 3: pick the top candidate, drop sources on the same host as primary,
    # and filter out unknown-quality (default seed=0.50) sources that are
    # mostly foreign-language Madara extras. The user's --multi-source-quality-min
    # flag overrides the default 0.65 threshold.
    primary_host = ""
    try:
        primary_host = urlparse(primary_url).netloc.lower()
    except Exception:
        pass

    quality_min = quality_floor(args)
    winner = candidates[0]  # with a look-up the row of the primary: alone in it when its series is unclear
    primary_entry = next(
        (s for s in winner.sources
         if primary_host and urlparse(s.url).netloc.lower() == primary_host),
        None,
    )
    alt_sources = _filter_and_rank_alt_sources(
        winner.sources,
        primary_host=primary_host,
        quality_min=quality_min,
        primary_edition=getattr(primary_entry, "edition", None),
    )
    if not alt_sources:
        if on_status:
            on_status(
                f"[!] Multi-source: no eligible alternatives for '{title}' "
                f"(quality_min={quality_min:.2f}; lower with "
                f"--multi-source-quality-min if you want broader fallback)"
            )
        return _empty_result

    # Step 4: pre-fetch chapter lists from alternatives.
    # Build a synthetic candidate exposing just the alt sources to reuse
    # _fetch_chapters_for_winner without modification.
    alt_candidate = SeriesCandidate(
        canonical_title=winner.canonical_title,
        canonical_year=winner.canonical_year,
        sources=alt_sources,
    )
    source_records = _fetch_chapters_for_winner(
        alt_candidate, args, make_request, on_status=on_status,
        fetch_memo=fetch_memo,
    )
    if on_status:
        on_status(fetch_memo.stats_line())

    # Steps 5-6: align with the primary as anchor (the user picked this URL, so
    # its chapter set is canonical for the download) and build the result.
    return build_alternatives_from_records(
        source_records, alt_sources, primary_handler, primary_chapters, args, work=winner.work,
    )


def build_alternatives_from_prefetched(
    prefetched_path: str,
    primary_handler,
    primary_context,
    primary_chapters,
    args,
    make_request,
    on_status=None,
):
    """Skip-the-search version of find_alternatives_for_direct_url.

    Used when the UI already ran a multi-source search and just wants to
    download from one of the surfaced sources. The Search tab writes a JSON
    file with the candidate's primary + alternatives URLs; we read it,
    fetch chapter lists from the alternatives in parallel (the only
    network step we still need), align with the user's primary chapters,
    and return the same alternatives_by_chap_num dict shape that
    find_alternatives_for_direct_url produces. Caller (aio-dl.py main()
    around the multi_source block) consumes it identically.

    Why a side-channel JSON file instead of CLI args?
      - The alts list can have ~10 (site, url) pairs; CLI quoting on
        Windows makes that brittle, especially across spawn boundaries.
      - File is a small JSON in ~/.aio-dl/cache/, deleted when the run
        exits (aio_core/queue.py, grep discard_prefetched). Same place ImageQualityCache
        and ProbeFailureCache snapshots live.

    Failure modes — all yield the empty-result dict so multi-source quietly
    degrades to single-source rather than blocking the download:
      - File missing / unreadable
      - Malformed JSON (no `alternatives` key, etc.)
      - Every alt's handler is unknown (renamed sites, etc.)
      - Every alt's chapter-list fetch throws

    Return shape — same as find_alternatives_for_direct_url (2026-05-27):
      {
        "alternatives_by_chap_num": Dict[float, List[alt]],
        "consensus_set": Set[float] | None,
        "consensus_max": float | None,
      }

    Cross-file:
      - Path passed via aio-dl.py's --multi-source-prefetched flag
        (argparse). aio-dl.py main() branches on it.
      - JSON is written by aio_core/resumable.py write_prefetched (called
        from aio_core/downloads.py) before spawn when SearchSourceCard's
        handleDownload sees prefetchedAlts in args.
    """
    import json as _json
    import os as _os

    _empty_result = {
        "alternatives_by_chap_num": {},
        "consensus_set": None,
        "consensus_max": None,
        "resolved_sources": [],
        "readable_sites": [],
    }

    if not prefetched_path or not _os.path.exists(prefetched_path):
        if on_status:
            on_status(
                f"[!] Multi-source: prefetched alts file missing ({prefetched_path}); "
                f"skipping discovery"
            )
        return _empty_result

    try:
        with open(prefetched_path, "r", encoding="utf-8") as f:
            payload = _json.load(f)
    except (OSError, _json.JSONDecodeError) as exc:
        if on_status:
            on_status(
                f"[!] Multi-source: failed to read prefetched alts: "
                f"{type(exc).__name__}: {exc}"
            )
        return _empty_result

    return build_alternatives_from_payload(
        payload,
        primary_handler=primary_handler,
        primary_context=primary_context,
        primary_chapters=primary_chapters,
        args=args,
        make_request=make_request,
        on_status=on_status,
    )


def build_alternatives_from_payload(
    payload,
    primary_handler,
    primary_context,
    primary_chapters,
    args,
    make_request,
    on_status=None,
):
    """Shared core of the prefetched / resume-cache multi-source path.

    Takes an ALREADY-PARSED payload dict — the same shape the UI's
    --multi-source-prefetched file uses AND the shape aio-dl.py persists into
    run_params.json's `multi_source_cache` for resume:
        {"title": str, "year": int|None, "work"?: str,
         "alternatives": [{"site", "url", "title"?, "cover"?, "admitted"?}, ...]}
    Fetches each alternative's chapter list in parallel, aligns against the
    user's primary chapters, and returns the alternatives_by_chap_num dict
    shape find_alternatives_for_direct_url produces — WITHOUT the expensive
    cross-site title search. build_alternatives_from_prefetched reads a file
    then delegates here; aio-dl.py's resume path passes the persisted cache
    dict straight in (grep _read_multi_source_resume_cache in aio-dl.py).

    `resolved_sources` in the return echoes the (site, url, title, cover) of
    the alternatives that survived filtering, so the caller can re-persist a
    cleaned resume cache.
    """
    _empty_result = {
        "alternatives_by_chap_num": {},
        "consensus_set": None,
        "consensus_max": None,
        "resolved_sources": [],
        "readable_sites": [],
    }

    if not isinstance(payload, dict):
        if on_status:
            on_status(
                "[!] Multi-source: prefetched payload was not a JSON object; "
                "skipping discovery"
            )
        return _empty_result

    alternatives = payload.get("alternatives") or []
    if not isinstance(alternatives, list) or not alternatives:
        if on_status:
            on_status(
                f"[!] Multi-source: prefetched payload had no alternatives; "
                f"skipping discovery"
            )
        return _empty_result

    title = (payload.get("title") or "").strip() or "<prefetched>"
    work = payload["work"] if isinstance(payload.get("work"), str) else ""
    # The user may have taken a source out since this was found.
    removed = _not_this_series(title, args, "comic")
    out = removed("") | (removed(work) if work else set())
    here = getattr(args, "comic_url", None)
    if isinstance(here, str) and any(same_page(url, here) for _site, url in out):
        alternatives = []
    alternatives = [a for a in alternatives if (a.get("site"), a.get("url")) not in out]
    if on_status:
        on_status(
            f"[*] Multi-source: using {len(alternatives)} prefetched alternative "
            f"source(s) for '{title}' (skipping cross-site search)"
        )

    # Build a synthetic SeriesCandidate from the JSON. We don't have full
    # SourceEntry data (no measured img_quality_score, no title_match score)
    # but _fetch_chapters_for_winner only reads .site and .url, so the
    # other fields can be defaulted. The caller isn't using the candidate
    # for ranking — just for the parallel chapter-list fetch.
    from sites.search_orchestrator import SourceEntry

    # SKIP_MULTI_SOURCE filter: mirrors _filter_and_rank_alt_sources's check
    # (see ~line 761). Required at THIS entry point too because the prefetched
    # JSON path bypasses _filter_and_rank_alt_sources entirely — that filter
    # only runs on the direct-URL multi-source path
    # (find_alternatives_for_direct_url, above). The flag is a generic opt-out
    # for a handler whose chapter-list + per-chapter image fetch is far more
    # expensive than its peers; a flagged site would otherwise be queued for a
    # chapter-list fetch here and dragged into per-chapter fallback. NO handler
    # sets it today (comix used to, but it's now a full multi-source
    # participant — see sites/comix.py); kept so both entry points stay
    # consistent if a future handler needs it.
    # Cross-file: _filter_and_rank_alt_sources in this file does the same
    # check; both filters must agree for SKIP_MULTI_SOURCE to be honored
    # consistently across the direct-URL and prefetched-JSON paths.
    alt_sources = []
    skipped_skip_multi: list = []
    for alt in alternatives:
        site = (alt.get("site") or "").strip()
        url = (alt.get("url") or "").strip()
        if not site or not url:
            continue
        handler_for_alt = get_handler_by_name(site)
        if handler_for_alt is not None and getattr(
            handler_for_alt, "SKIP_MULTI_SOURCE", False,
        ):
            skipped_skip_multi.append(site)
            continue
        alt_sources.append(
            SourceEntry(
                site=site,
                url=url,
                title=alt.get("title") or "",
                cover=alt.get("cover"),
                # Defaults that make _fetch_chapters_for_winner work — none
                # of these are read during chapter-list fetching.
                title_match=1.0,
                seed_quality=0.0,
                composite_score=1.0,
                by_name=alt.get("admitted") == "database",
            )
        )

    if skipped_skip_multi and on_status:
        on_status(
            f"[*] Multi-source: dropping {len(skipped_skip_multi)} prefetched "
            f"alternative(s) marked SKIP_MULTI_SOURCE: "
            f"{', '.join(sorted(set(skipped_skip_multi)))}"
        )

    if not alt_sources:
        if on_status:
            on_status(
                "[!] Multi-source: prefetched alternatives had no usable (site, url) "
                "entries; skipping discovery"
            )
        return _empty_result

    alt_candidate = SeriesCandidate(
        canonical_title=title,
        canonical_year=payload.get("year"),
        sources=alt_sources,
    )

    # Per-run fetch memo: nothing repeats WITHIN this call (no probe phase
    # on the prefetched/resume path — chapter lists are fetched exactly
    # once), but it dedupes any (site, url) that appears twice in the
    # payload and keeps this entry point on the same code path as the
    # search-driven ones.
    fetch_memo = _list_memo(args)
    source_records = _fetch_chapters_for_winner(
        alt_candidate, args, make_request, on_status=on_status,
        fetch_memo=fetch_memo,
    )

    # Same result as find_alternatives_for_direct_url — primary is the anchor
    # (user picked this URL). resolved_sources echoes the sources that survived
    # the SKIP_MULTI_SOURCE / validity filter, so aio-dl.py re-persists a
    # cleaned resume cache.
    return build_alternatives_from_records(
        source_records, alt_sources, primary_handler, primary_chapters, args, work=work,
    )


__all__ = [
    "run_search_mode",
    "take_latest_multi_source_state",
    "find_alternatives_for_direct_url",
    "build_alternatives_from_prefetched",
    "build_alternatives_from_payload",
    "build_alternatives_from_records",
    "alternatives_from_search_state",
]
