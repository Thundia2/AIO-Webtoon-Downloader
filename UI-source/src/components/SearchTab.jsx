// ============================================================
// SEARCH TAB
//
// Cross-site search over the seeded handler set. Wraps:
//   - search bar + "go" button
//   - inline filters (multi-source, seeded-only, language)
//   - advanced collapsible (timeout, parallelism, min-match)
//   - live stderr feed during search
//   - results: candidate list, each with source cards
//   - chapter coverage map (multi-source only)
//   - a pasted link: searched by its series' title (sites/series_link.py); LinkLine names it,
//     LinkProblem says why it could not be read, its own entry has the badge "Your link"
//   - novels: their own rows above the comics (payload `novels`,
//     novels/NovelResults.jsx), each card opening novels/NovelDialog.jsx. What is searched is the Comics | Novels | Both
//     switch (searchOpts.searchKind; aio_core/search.py --search-kind)
//
// Result cards push downloads into the existing queue via the
// onStartDownload callback as a "search" queue recipe
// (lib/queueRecipe.js), so a waiting item picks up Settings saved
// before it starts. The Queue tab handles them like any other item.
// ============================================================

import React, { useState, useMemo, useEffect, useRef } from "react";
import {
  Button, Input, Label, Switch, Slider, Select, SectionHeader, Collapsible, Badge,
  Checkbox, SegmentedControl,
} from "@/components/ui/primitives";
import {
  Search,
  X,
  Loader2,
  Sparkles,
  Play,
  RotateCw,
  Trash2,
  Download,
  SlidersHorizontal,
  Gauge,
  AlertTriangle,
  ArrowRight,
  Info,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { LANGUAGES, QUALITY_FLOOR_HELP } from "@/lib/constants";
import { searchDialogInitial } from "@/lib/downloadArgs";
import { applyEdits } from "@/lib/downloadForm";
import { useSiteCapabilities, volumesSupportedForUrl } from "@/lib/siteCapabilities";
import { novelLink, rowsOf } from "@/lib/novel";
import { atWork, newSites, resultsToShow, settled, stateWords } from "@/lib/searchUpdates";
import { againOptions, leftOutChecks } from "@/lib/checks";
import { isLink, linkProblem, withScheme } from "@/lib/links";
import { disableProblem, kindsOf, recommended } from "@/lib/siteHealth";
import { useChecks } from "@/hooks/useChecks";
import PassCheck from "./PassCheck";
import ItemKindSwitch from "./ItemKindSwitch";
import NovelDialog from "./novels/NovelDialog";
import NovelResults from "./novels/NovelResults";
import NamesCredit from "./NamesCredit";
import SearchSourceCard from "./SearchSourceCard";
import { isLocalFileUrl } from "@/lib/fileUrl";
import SearchChapterMap from "./SearchChapterMap";
import { CompareButton, ComparePanel } from "./ChapterCompare";
import { comicOptionsOf } from "@/lib/compareStore";
import { useTakenOut } from "@/hooks/useTakenOut";
import { comicRows } from "@/lib/takenOut";
import FindBanner from "./sync/FindBanner";
import { useBackHandler } from "@/hooks/useBackHandler";

// Normalize URLs for matching: strip trailing slash, lowercase scheme+host,
// drop query string + fragment. Helps when the user pastes a URL with
// slightly different formatting than what was saved in run_meta.json
// (trailing slash being the most common drift). `whole` keeps both: on some
// novel sites they alone name the series (novelarchive.st/novel?id=…).
function normalizeUrl(u, whole) {
  if (!u) return "";
  try {
    const p = new URL(u);
    return `${p.protocol}//${p.host.toLowerCase()}${p.pathname.replace(/\/+$/, "")}${whole ? p.search + p.hash : ""}`;
  } catch {
    return u.replace(/\/+$/, "").toLowerCase();
  }
}

// LANGUAGES moved to @/lib/constants (shared with DownloadTab + SettingsTab).

// Defaults match aio-dl.py argparse defaults.
//
// `collapseSplits` lived here historically (Phase 3) but moved to top-level
// settings.collapseSplits in 2026-05-08 because the same toggle now affects
// download behavior, not just search-display diagnostics. SearchTab's inline
// toggle below reads/writes settings.collapseSplits directly via
// onSaveSettings, and the core merges it under the tab's opts (aio_core/search.py tab_options).
const DEFAULT_OPTS = {
  searchKind: "comics",     // "comics" | "novels" | "both"; remembered (user decision 2026-12-18)
  searchLanguage: "en",
  seededOnly: true,         // user-facing default ON: faster, cleaner results
  multiSource: false,       // user opts in for the chapter-fallback feature
  multiSourceQualityMin: 0.65,
  searchTimeout: 20,
  searchMinMatch: 0.55,
  searchParallelism: 6,
};

const SEARCH_KINDS = [
  { value: "comics", label: "Comics" },
  { value: "novels", label: "Novels" },
  { value: "both", label: "Both" },
];

const DOWNLOAD_FORMATS = [
  { value: "pdf", label: "PDF" },
  { value: "epub", label: "EPUB" },
  { value: "cbz", label: "CBZ" },
  { value: "none", label: "None" },
];

// ── Slow/down-site recommendation (2026-07-13); which sites: lib/siteHealth.js ──
// Visual full-scale for the per-row latency bar (NOT correctness — just where
// the bar reads as "maxed"). Tuned to the Python soft deadlines so a fan-out
// near the 60 s barrier fills the bar. Cross-file: search_orchestrator.py
// _FANOUT_DEADLINE_S (60) and BaseSiteHandler.PROBE_SOURCE_BUDGET_S (120).
const FANOUT_BUDGET_S = 60;
const PROBE_BUDGET_S = 120;

// Map one rolling-health entry to its callout row presentation: a status label,
// a human latency/reason detail, and the latency-bar fill %. A `down` site maxes
// the bar in red (worse than any slow site); a `slow` site fills proportionally
// to whichever phase dragged. Kept module-level (pure) so it's not rebuilt per render.
//
// Reason vocabulary since the 2026-07-13 reachability refinement (Python side:
// search_orchestrator.py _refine_with_reachability): `unreachable` is the one
// true DOWN bucket (the emit-time liveness GET couldn't reach any host);
// `search_error` is a SLOW verdict — the host is reachable but its search
// endpoint flaked this run (mangakatana's class: fine for downloads), so it
// only crosses the recommend bar after 2 such runs, never instantly.
function healthRowView(h) {
  const down = h.lastStatus === "down";
  const reason = h.lastReason;
  if (down) {
    let detail;
    if (reason === "unreachable") detail = "unreachable";
    else if (reason === "blocked") detail = "blocked · repeated failures";
    else if (reason === "refused") detail = "refuses access";
    else if (reason === "probe_stuck") detail = "probe hung";
    else if (reason === "late_fanout") detail = "timed out";
    else detail = h.lastFanoutS != null ? `error · ${h.lastFanoutS.toFixed(1)}s` : "unreachable";
    return { down, statusLabel: "down", detail, barPct: 100 };
  }
  let detail, barPct;
  if (reason === "search_error") {
    // Reachable host, its search endpoint flaked — not slow, not dead. Show the
    // fail latency (how long it churned before erroring) and size the bar by it.
    const s = h.lastFanoutS != null ? h.lastFanoutS : 0;
    detail = h.lastFanoutS != null ? `search error · ${s.toFixed(1)}s` : "search error";
    barPct = Math.min(100, Math.max(8, (s / FANOUT_BUDGET_S) * 100));
  } else if (reason === "slow_probe" && h.lastProbeS != null) {
    detail = `probe ${h.lastProbeS.toFixed(1)}s`;
    barPct = Math.min(100, Math.max(8, (h.lastProbeS / PROBE_BUDGET_S) * 100));
  } else {
    const s = h.lastFanoutS != null ? h.lastFanoutS : 0;
    detail = `fan-out ${s.toFixed(1)}s`;
    barPct = Math.min(100, Math.max(8, (s / FANOUT_BUDGET_S) * 100));
  }
  return { down, statusLabel: "slow", detail, barPct };
}

export default function SearchTab({
  searchState,
  searchLogs,
  runSearch,
  cancelSearch,
  clearSearchLogs,
  onStartDownload,
  settings,
  onSaveSettings,
  resumable = [],
  onResumeDownload,
  searchSiteHealth = {},
  onManageSources,
  // Device Sync single find (UI pass U4-6): App's request {token, query,
  // folder, targetName, searched, error} or null. The tab runs the search
  // itself (with its own options) once per token, then reports it with
  // onFindSearched(token) so a remount doesn't search again; the banner's
  // ✕ calls onDismissFind. App links any download started meanwhile.
  findFor = null,
  onFindSearched,
  onDismissFind,
}) {
  const [query, setQuery] = useState(() => (findFor ? findFor.query : searchState?.query || ""));
  // The session lives in the core (aio_core/search.py): after a reload or a
  // tab switch the last search's results come back, so its query fills an
  // empty box once it is known.
  useEffect(() => {
    if (searchState?.query) setQuery((q) => q || searchState.query);
  }, [searchState?.query]);
  const [downloadDialog, setDownloadDialog] = useState(null);
  const [novelHit, setNovelHit] = useState(null); // the novel result whose dialog is open
  // Session-only "don't recommend these again" set for the SlowSitesCallout.
  // Persists nothing — a chronically-bad site re-surfaces next session, which
  // is the intended nudge. Cleared implicitly on app restart (fresh state).
  const [dismissedSites, setDismissedSites] = useState(() => new Set());
  // Lazy-initialize from persisted settings.searchOpts (saved by previous
  // sessions). Falls back to DEFAULT_OPTS for first run + any partial state.
  // Spread merge means we pick up new fields gracefully if DEFAULT_OPTS is
  // extended later without breaking older saved state.
  const [opts, setOpts] = useState(() => ({
    ...DEFAULT_OPTS,
    ...(settings?.searchOpts || {}),
  }));
  const inputRef = useRef(null);
  const logFeedRef = useRef(null);

  // When the parent's settings prop loads asynchronously from disk, sync
  // the form state once so user toggles persisted from the previous session
  // appear correctly. Only runs when settings.searchOpts changes (which is
  // typically once on app startup, after the settings load).
  useEffect(() => {
    if (settings?.searchOpts) {
      setOpts((prev) => ({ ...DEFAULT_OPTS, ...prev, ...settings.searchOpts }));
    }
  }, [settings?.searchOpts]);

  // Wrap setOpts to also persist. Settings.json writes go through the app
  // core and a temp+rename on disk — cheap individually, but rapid changes
  // (text inputs in advanced options, slider drags) used to hit one write
  // per character. Debounce so the user-perceived behavior is unchanged
  // (state updates immediately) while disk I/O coalesces to a single
  // write per ~350ms idle window. Switches and sliders trigger persist
  // through the same path; their input rate is naturally bounded so the
  // debounce doesn't materially delay them.
  //
  // pendingOptsRef holds the most recent opts pending a write so the
  // unmount cleanup can flush it synchronously — without this, a tab
  // switch mid-typing would drop the user's last few characters from
  // settings.json (debounced timer cleared but never fired).
  const persistTimerRef = useRef(null);
  const pendingOptsRef = useRef(null);
  const set = (key, value) =>
    setOpts((prev) => {
      const next = { ...prev, [key]: value };
      pendingOptsRef.current = next;
      if (persistTimerRef.current) clearTimeout(persistTimerRef.current);
      persistTimerRef.current = setTimeout(() => {
        onSaveSettings?.({ searchOpts: next });
        persistTimerRef.current = null;
        pendingOptsRef.current = null;
      }, 350);
      return next;
    });

  // Flush pending opts on unmount so a tab switch mid-typing doesn't
  // drop the user's last few characters from settings.json.
  useEffect(() => {
    return () => {
      if (persistTimerRef.current) {
        clearTimeout(persistTimerRef.current);
        persistTimerRef.current = null;
        if (pendingOptsRef.current) {
          onSaveSettings?.({ searchOpts: pendingOptsRef.current });
          pendingOptsRef.current = null;
        }
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // A Device Sync find links a comic folder, so it never searches novels.
  const kind = findFor ? "comics" : opts.searchKind;
  const isRunning = searchState?.status === "running";
  // Results can be there before the search has finished, and stay when it is cancelled or breaks
  // (`pending` in them: the kinds that are missing).
  const finished = searchState?.status === "done";
  const hasResults = !!searchState?.results;

  // What is on screen, which is not always the newest: lib/searchUpdates.js. A new
  // search has no results at first, which clears it.
  const latest = hasResults ? searchState.results : null;
  const waiting = atWork(searchState?.waiting);
  const checks = useChecks();
  const [held, setHeld] = useState(null);
  const shown = useMemo(() => resultsToShow(held, latest), [held, latest]);
  useEffect(() => {
    if (shown !== held) setHeld(shown);
  }, [shown, held]);
  const arrived = shown === latest ? null : newSites(shown, latest);

  // Single find: prefill once per request, and run the find's own search
  // once nothing else is running. A search already running is left to
  // finish (it may be the user's), and the request stays un-searched until
  // its own search starts: App links a download to the device folder only
  // after that (review R13), so results of the OTHER search can't be linked.
  // Two refs on purpose: `prefilled` fires as soon as the request arrives,
  // `ranFor` only when its search starts (possibly a later run, after the
  // running search ends). `ranFor` is what stops React StrictMode's second
  // effect run, whose closure still sees the request un-searched, from
  // starting the same search twice.
  const findToken = findFor && !findFor.searched ? findFor.token : null;
  const prefilled = useRef(null);
  const ranFor = useRef(null);
  useEffect(() => {
    if (findToken == null) return;
    if (prefilled.current !== findToken) {
      prefilled.current = findToken;
      setQuery(findFor.query);
    }
    if (isRunning || ranFor.current === findToken) return;
    ranFor.current = findToken;
    runSearch(findFor.query, { ...opts, searchKind: "comics" });
    onFindSearched?.(findToken);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [findToken, isRunning]);

  // Auto-focus on mount so users can type immediately when they switch tabs. Not on a
  // touch screen: there it brings up the keyboard, over the results.
  useEffect(() => {
    if (!window.matchMedia("(pointer: coarse)").matches) inputRef.current?.focus();
  }, []);

  // Auto-scroll the live log feed during search to keep the latest line
  // visible. Only scrolls while running — once results land, the log
  // moves out of focus and we don't fight the user.
  useEffect(() => {
    if (isRunning && logFeedRef.current) {
      logFeedRef.current.scrollTop = logFeedRef.current.scrollHeight;
    }
  }, [searchLogs.length, isRunning]);

  const handleSubmit = (e) => {
    e?.preventDefault();
    const q = query.trim();
    if (!q || isRunning) return;
    runSearch(q, { ...opts, searchKind: kind });
  };

  const handleClear = () => {
    setQuery("");
    inputRef.current?.focus();
  };

  const openDownloadDialog = (url, args = {}, context = {}) => {
    setDownloadDialog({
      url,
      args,
      source: context.source,
      candidate: context.candidate,
    });
  };

  const closeDownloadDialog = () => setDownloadDialog(null);

  // Queues a "search" recipe (lib/queueRecipe.js): the result's own args plus
  // the dialog's edits. The args are built when the download starts, by
  // aio_core/recipe.py (confirm_search_args) over the settings at that moment.
  const confirmSearchDownload = (dialogEdits) => {
    if (!downloadDialog) return;
    const recipe = {
      kind: "search",
      input: {
        searchArgs: downloadDialog.args || {},
        dialogEdits: dialogEdits || {},
        extraArgs: {},
      },
    };
    onStartDownload?.(downloadDialog.url, { recipe });
    setDownloadDialog(null);
  };

  // Resume detection: if the user's query is a URL, check whether the
  // local tmp_<hid>/ folder cache has a partial download for that URL.
  // Surfaces a banner above the results (or instead of running search)
  // so the user can pick up where they left off — answers user feedback
  // 2026-05-07 "passed a link from MF into search, didn't pick up from
  // where it left off". Matches by normalized URL (strip trailing slash,
  // lowercase host) so tiny formatting drift doesn't miss the cache.
  const sites = useSiteCapabilities();
  const matchedResumable = useMemo(() => {
    if (!isLink(query, sites) || !Array.isArray(resumable) || resumable.length === 0) {
      return null;
    }
    const q = withScheme(query);
    const whole = ["only", "path"].includes(novelLink(q, sites));  // never for a comic
    const target = normalizeUrl(q, whole);
    return (
      resumable.find((r) => r.url && normalizeUrl(r.url, whole) === target) || null
    );
  }, [query, resumable, sites]);

  // For each source in each candidate, pre-compute whether THIS site has
  // any official-tagged chapters in the winner_chapter_map. Done once
  // per result render so the source card just receives a string|null.
  // Without this lookup, every card would walk the full chapter map
  // (O(chapters * sources) per render) — way too much work for 1200ch
  // series like One Piece.
  const officialBySite = useMemo(() => {
    const map = {};
    const cm = shown?.winner_chapter_map;
    if (!cm?.chapters) return map;
    for (const entry of cm.chapters) {
      for (const s of entry.sources || []) {
        if (s.is_official && !map[s.site]) {
          map[s.site] = s.publisher || s.group_name || "Official";
        }
      }
    }
    return map;
  }, [shown]);

  // Set of currently-disabled handler names (durable setting). A disabled site
  // is already excluded from the fan-out, so it must never be re-recommended.
  const disabledSet = useMemo(
    () => new Set((Array.isArray(settings?.disabledSites) ? settings.disabledSites : [])
      .map((s) => String(s).toLowerCase())),
    [settings?.disabledSites],
  );

  // The callout speaks of the search whose results are on screen, not of what the switch says now.
  // A pasted link that could not be read asked no other site.
  const linkOnly = !!latest?.link?.error;
  const searchedKinds = useMemo(
    () => (linkOnly ? [] : kindsOf(searchState?.opts?.searchKind)),
    [linkOnly, searchState?.opts?.searchKind],
  );
  const recommendedSites = useMemo(
    () => recommended(searchSiteHealth, { kinds: searchedKinds, disabled: disabledSet, dismissed: dismissedSites }),
    [searchSiteHealth, searchedKinds, disabledSet, dismissedSites],
  );

  // Add the chosen sites to the durable disabled list, then re-run the SAME
  // search — now faster, since the fan-out skips them. The merged list is
  // passed explicitly in opts (not just saved) so the re-search doesn't race
  // the async settings write (see hooks/useSearch.js runSearch's disabledSites note).
  const handleDisableAndReSearch = (siteNames) => {
    if (!siteNames?.length) return;
    const cur = Array.isArray(settings?.disabledSites) ? settings.disabledSites : [];
    const merged = Array.from(new Set([...cur, ...siteNames]));
    onSaveSettings?.({ disabledSites: merged });
    // The shown search's options, like onSearchAgain: the switch may stand elsewhere by now.
    runSearch(searchState.query, { ...againOptions(searchState.opts || {}), disabledSites: merged });
  };

  // Dismiss = stop recommending the CURRENTLY-listed sites this session. A
  // different site going bad later still surfaces a fresh callout.
  const handleDismissCallout = () => {
    setDismissedSites((prev) => {
      const next = new Set(prev);
      for (const s of recommendedSites) next.add(s.key);
      return next;
    });
  };

  // The log of the search. Below the first results once there are some: the rest comes in there, and
  // nothing above moves when the log goes.
  const logFeed = (isRunning || (searchLogs.length > 0 && !finished)) && (
    <div className="rounded-lg border bg-card/50 overflow-hidden animate-slide-up">
      <div className="flex items-center justify-between px-3 py-1.5 border-b bg-muted/30">
        <div className="flex items-center gap-2">
          {isRunning && <Loader2 className="w-3.5 h-3.5 animate-spin text-primary" />}
          <span className="text-xs font-medium">
            {isRunning ? "Searching…" : "Search log"}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[10px] text-muted-foreground tabular-nums">
            {searchLogs.length} lines
          </span>
          {/* Clear log feed. Disabled while a search is running so
              the user doesn't accidentally wipe progress mid-flight
              — the runSearch effect clears these on its own when a
              new query starts, so this button is for explicitly
              discarding the prior search's tail. */}
          {!isRunning && searchLogs.length > 0 && clearSearchLogs && (
            <Button
              variant="ghost"
              size="sm"
              onClick={clearSearchLogs}
              className="h-5 px-1.5 text-[10px] gap-1"
              title="Clear search log"
            >
              <Trash2 className="w-3 h-3" />
              Clear
            </Button>
          )}
        </div>
      </div>
      <div
        ref={logFeedRef}
        className="font-mono text-[10px] leading-relaxed px-3 py-1.5 max-h-32 overflow-y-auto bg-background"
      >
        {searchLogs
          .filter((entry) =>
            // Verbose toggle (settings.verboseAlways) hides dimmed verbose
            // lines from the panel — same rule as LogPanel.jsx so the user
            // gets a consistent experience across both log surfaces.
            settings?.verboseAlways !== false || entry.level !== "verbose"
          )
          .map((entry, i) => (
            <div
              key={i}
              className={cn(
                "whitespace-pre-wrap break-all",
                entry.level === "error" && "text-red-500",
                entry.level === "warning" && "text-yellow-500",
                entry.level === "success" && "text-green-500",
                entry.level === "info" && "text-muted-foreground",
              )}
            >
              {entry.line}
            </div>
          ))}
      </div>
    </div>
  );

  // What there is to say about the sites. In a search for both kinds it stands between the novels and
  // the comics: the novels are on screen first, and nothing may push them down when the comics join.
  const noticesInside = searchState?.opts?.searchKind === "both" && shown?.novels?.length > 0;
  const comicNotices = (
    <>
      {/* ── Slow/down-site advisory — slides in above the results. Gated on
          finished results so it never competes with the running search, and
          on a non-empty recommendation set (strikes ≥ threshold / down, minus
          disabled + dismissed). `key` remounts it — resetting the per-site
          checkboxes to all-checked — whenever the recommended set changes. */}
      {finished && hasResults && recommendedSites.length > 0 && (
        <SlowSitesCallout
          key={recommendedSites.map((s) => s.key).join(",")}
          sites={recommendedSites}
          roster={{
            kinds: searchedKinds,
            counts: { comic: latest.eligible_count, novel: latest.novel_eligible_count },
            capabilities: sites,
          }}
          onDisable={handleDisableAndReSearch}
          onDismiss={handleDismissCallout}
          onManageSources={onManageSources}
        />
      )}

      {/* ── Sites left out for a reason that is not the site's health ── */}
      {hasResults && <SkippedSitesNotice health={settled(latest.site_health, waiting)} />}
    </>
  );

  return (
    <div className="flex flex-col h-full">
      {/* Scrollable content area */}
      <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4">
        <FindBanner findFor={findFor} onDismiss={onDismissFind} />
        {/* ── Search bar ── */}
        <form onSubmit={handleSubmit}>
          <div className="flex items-start justify-between gap-3">
          <Label htmlFor="search-query" className="text-sm font-semibold">
            {/* Hand-kept: the curated count = keys of sites/quality_seed.json that
                are also registered handlers (a listed key with no handler isn't
                searched, so it doesn't count). Update when that file changes. */}
            {kind === "novels"
              ? "Find a light novel or web novel"
              : `Find a ${kind === "both" ? "comic or novel" : "manga"} across ${opts.seededOnly ? "29" : "280+"} sites`}
          </Label>
          {!findFor && (
            <SegmentedControl
              aria-label="What to search for"
              options={SEARCH_KINDS}
              value={kind}
              onChange={(v) => set("searchKind", v)}
              disabled={isRunning}
              className="shrink-0"
            />
          )}
          </div>
          <p className="text-xs text-muted-foreground mt-0.5 mb-2">
            {kind === "novels"
              ? "Searches the sites that have novels. Among the sources of one novel, AI translations come last."
              : "Cross-site search ranks results by title match, measured chapter quality, and DMCA detection."}
          </p>
          <div className="relative flex gap-2">
            <div className="relative flex-1">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground pointer-events-none" />
              <Input
                ref={inputRef}
                id="search-query"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") handleClear();
                }}
                placeholder='e.g. "Frieren", "One Piece", or the link of a series'
                disabled={isRunning}
                className="pl-9 pr-9 h-10 text-sm"
              />
              {query && !isRunning && (
                <button
                  type="button"
                  onClick={handleClear}
                  aria-label="Clear search"
                  className="touch-hit absolute right-2 top-1/2 -translate-y-1/2 p-1 text-muted-foreground hover:text-foreground rounded transition-colors"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            {isRunning ? (
              <Button
                type="button"
                variant="destructive"
                onClick={cancelSearch}
                className="h-10 px-5 gap-1.5"
              >
                <X className="w-4 h-4" />
                Cancel
              </Button>
            ) : (
              <Button
                type="submit"
                disabled={!query.trim()}
                className="h-10 px-5 gap-1.5"
              >
                <Search className="w-4 h-4" />
                Search
              </Button>
            )}
          </div>
        </form>

        {/* ── Resume banner — only when query is a URL with cached progress ── */}
        {matchedResumable && (
          <div className="flex items-center justify-between gap-4 rounded-lg border border-primary/40 bg-primary/5 px-4 py-3 animate-slide-up">
            <div className="flex items-start gap-3 min-w-0">
              <RotateCw className="w-4 h-4 mt-0.5 text-primary shrink-0" />
              <div className="min-w-0 flex-1">
                <div className="text-sm font-semibold truncate">
                  Resume partial download
                </div>
                <p className="text-xs text-muted-foreground mt-0.5 truncate">
                  {matchedResumable.title || matchedResumable.hid} —{" "}
                  <span className="font-mono tabular-nums">
                    {matchedResumable.cachedChapters}
                  </span>{" "}
                  {(matchedResumable.kind === "volume" || (matchedResumable.kind === "novel" && rowsOf(matchedResumable) === "volumes"))
                    ? "volume" : "chapter"}{matchedResumable.cachedChapters === 1 ? "" : "s"}{" "}
                  already cached. Skip the search and pick up where you left off.
                </p>
              </div>
            </div>
            <Button
              size="sm"
              variant="default"
              className="gap-1.5 shrink-0"
              onClick={() => {
                // Pass format + epubLayout from the matched resumable so the
                // resumed run uses the original output format. Without these,
                // useDownloader.resumeDownload would forward `format: undefined`
                // and the core's resume (aio_core/argv.py build_resume_argv →
                // resume_format) would have to re-read the tmp folder's meta
                // files, ending at PDF when they lack it (run_params.json
                // deliberately omits format — see aio-dl.py:get_behavior_params).
                // matchedResumable populates `.format` from run_meta.json which
                // DOES carry the original --format value.
                onResumeDownload?.({
                  url: matchedResumable.url,
                  tmpDir: matchedResumable.tmpDir,
                  format: matchedResumable.format,
                  epubLayout: matchedResumable.epubLayout || undefined,
                  // Name + cached count for the queued resume card.
                  title: matchedResumable.title || matchedResumable.params?.title,
                  cachedChapters: matchedResumable.cachedChapters,
                });
              }}
            >
              <Play className="w-3.5 h-3.5" />
              Resume
            </Button>
          </div>
        )}

        {/* ── Inline filters ── (about comic sites only, like the block below) */}
        {kind !== "novels" && (
        <div className="grid grid-cols-2 gap-3 rounded-lg border bg-card/50 p-3">
          <div className="flex items-center justify-between gap-3">
            <Label htmlFor="opt-language" className="text-xs font-medium">
              Language
            </Label>
            <Select
              id="opt-language"
              value={opts.searchLanguage}
              onChange={(e) => set("searchLanguage", e.target.value)}
              disabled={isRunning}
              className="w-32 h-8 text-xs"
            >
              {LANGUAGES.map((l) => (
                <option key={l.value} value={l.value}>{l.label}</option>
              ))}
            </Select>
          </div>

          <div className="flex items-center justify-between gap-3">
            <div>
              <Label htmlFor="opt-seeded" className="text-xs font-medium block">
                Curated sites only
              </Label>
              <p className="text-[10px] text-muted-foreground mt-0.5">
                ~3× faster, skips long-tail aggregators
              </p>
            </div>
            <Switch
              id="opt-seeded"
              checked={opts.seededOnly}
              onCheckedChange={(v) => set("seededOnly", v)}
              disabled={isRunning}
            />
          </div>

          <div className="flex items-center justify-between gap-3">
            <div>
              <Label htmlFor="opt-multi" className="text-xs font-medium block">
                Multi-source
              </Label>
              <p className="text-[10px] text-muted-foreground mt-0.5">
                Per-chapter fallback when primary fails
              </p>
            </div>
            <Switch
              id="opt-multi"
              checked={opts.multiSource}
              onCheckedChange={(v) => set("multiSource", v)}
              disabled={isRunning}
            />
          </div>

          {/* Collapse split chapters — global setting (settings.collapseSplits),
              moved out of opts in 2026-05-08 because it now affects download
              behavior too. Settings → Search mirrors this same toggle
              (SettingsTab renderSearch); the global state stays in sync
              regardless of which surface the user changes it from. Always visible (not
              gated on multi-source) since downloads are affected too.
              2026-05-27: flipped to OPT-IN — checked = strictly true.
              `=== true` (not `!== false`) so undefined/null defaults to OFF;
              old users who set it true stay opted in. */}
          <div className="flex items-center justify-between gap-3">
            <div>
              <Label htmlFor="opt-collapse-splits" className="text-xs font-medium block">
                Collapse split chapters
              </Label>
              <p className="text-[10px] text-muted-foreground mt-0.5">
                Merge X.1/X.2/X.3 splits into one chapter and drop the pieces
                of a chapter that is also listed whole. Extra decimals other
                lists carry are kept. Chapters below 1 are never touched.
                Default off — opt in if aggregators inflate your chapter counts.
              </p>
            </div>
            <Switch
              id="opt-collapse-splits"
              checked={settings?.collapseSplits === true}
              onCheckedChange={(v) => onSaveSettings?.({ collapseSplits: v })}
              disabled={isRunning}
            />
          </div>

          {/* Quality floor. Shown with Multi-source off too: it decides which sites
              any search samples and rates (aio_search_cli.py quality_floor). */}
          <div className="col-span-2">
            <div className="flex items-center justify-between gap-3 mb-1.5">
              <Label htmlFor="opt-quality-min" className="text-xs font-medium">
                Site quality floor
              </Label>
              <span className="font-mono text-xs tabular-nums text-muted-foreground">
                {opts.multiSourceQualityMin.toFixed(2)}
              </span>
            </div>
            <Slider
              id="opt-quality-min"
              min={0.3}
              max={0.95}
              step={0.05}
              value={opts.multiSourceQualityMin}
              onValueChange={(v) => set("multiSourceQualityMin", v)}
              disabled={isRunning}
            />
            <p className="text-[10px] text-muted-foreground mt-1">
              {QUALITY_FLOOR_HELP}
            </p>
          </div>
        </div>

        )}

        {/* settings.blogSearch, absent = on: aio_core/search.py _blogs. The same switch is in Settings,
            Light Novels. Kept apart from the comics' filters: it is the only one that novels have. */}
        {kind !== "comics" && (
          <div className="flex items-center justify-between gap-3 rounded-lg border bg-card/50 p-3">
            <div>
              <Label htmlFor="opt-blog-search" className="text-xs font-medium block">
                Check blogs for new novels
              </Label>
              <p className="text-[10px] text-muted-foreground mt-0.5">
                Asks the known Blogspot blogs at most once a day. Off: only the blog novels built into the app.
              </p>
            </div>
            <Switch
              id="opt-blog-search"
              checked={settings?.blogSearch !== false}
              onCheckedChange={(v) => onSaveSettings?.({ blogSearch: v })}
              disabled={isRunning}
            />
          </div>
        )}

        {/* ── Advanced (collapsed). The timeout holds for novels too; the other two are the comics'. ── */}
        <Collapsible title="Advanced search options">
          <div className="space-y-3 pt-2">
            <div className="flex items-center justify-between gap-3">
              <div>
                <Label htmlFor="opt-timeout" className="text-xs font-medium">
                  Per-site timeout
                </Label>
                <p className="text-[10px] text-muted-foreground">
                  Slow sites self-select out after this. Default 20s.
                </p>
              </div>
              <Input
                id="opt-timeout"
                type="number"
                min={5}
                max={60}
                step={1}
                value={opts.searchTimeout}
                onChange={(e) => set("searchTimeout", parseInt(e.target.value, 10) || 20)}
                disabled={isRunning}
                className="w-20 h-8 text-xs"
              />
            </div>
            {kind !== "novels" && (
            <>
            <div className="flex items-center justify-between gap-3">
              <div>
                <Label htmlFor="opt-minmatch" className="text-xs font-medium">
                  Min title-match
                </Label>
                <p className="text-[10px] text-muted-foreground">
                  Drop hits below this similarity. Default 0.55.
                </p>
              </div>
              <Input
                id="opt-minmatch"
                type="number"
                min={0.3}
                max={1.0}
                step={0.05}
                value={opts.searchMinMatch}
                onChange={(e) => set("searchMinMatch", parseFloat(e.target.value) || 0.55)}
                disabled={isRunning}
                className="w-20 h-8 text-xs font-mono"
              />
            </div>
            <div className="flex items-center justify-between gap-3">
              <div>
                <Label htmlFor="opt-parallel" className="text-xs font-medium">
                  Parallel sites
                </Label>
                <p className="text-[10px] text-muted-foreground">
                  How many sites to query at once. Default 6.
                </p>
              </div>
              <Input
                id="opt-parallel"
                type="number"
                min={1}
                max={16}
                step={1}
                value={opts.searchParallelism}
                onChange={(e) => set("searchParallelism", parseInt(e.target.value, 10) || 6)}
                disabled={isRunning}
                className="w-20 h-8 text-xs"
              />
            </div>
            </>
            )}
          </div>
        </Collapsible>

        {!hasResults && logFeed}

        {/* ── Error state ── */}
        {searchState?.status === "error" && (
          <div className="rounded-lg border border-destructive/40 bg-destructive/5 px-4 py-3 animate-slide-up">
            <div className="text-sm font-medium text-destructive">Search failed</div>
            <p className="text-xs text-muted-foreground mt-0.5">{searchState.error}</p>
          </div>
        )}

        {latest?.link && !latest.link.error && <LinkLine link={latest.link} running={isRunning} />}
        {latest?.link?.error && (
          <LinkProblem
            link={latest.link}
            waiting={searchState.waiting}
            checks={checks}
            startedAt={searchState.startedAt}
            running={isRunning}
            onSearchAgain={() => runSearch(searchState.query, againOptions(searchState.opts))}
          />
        )}

        {!noticesInside && comicNotices}
        {hasResults && (
          <LeftOutChecks
            {...leftOutChecks({
              health: settled(latest.site_health, waiting),
              novelErrors: settled(latest.novel_errors, waiting),
              waiting: searchState.waiting,
              checks,
              startedAt: searchState.startedAt,
            })}
            running={isRunning}
            onSearchAgain={() => runSearch(searchState.query, againOptions(searchState.opts))}
          />
        )}
        {/* While the search runs, its Cancel button is the one that stops this. */}
        {hasResults && !latest.link?.error && waiting.length > 0 && <CheckProgress waiting={waiting} onStop={isRunning ? undefined : cancelSearch} />}
        {arrived && <ArrivedLine sites={arrived} onShow={() => setHeld(latest)} />}

        {/* ── Results ── */}
        {hasResults && !shown.link?.error && (
          <SearchResults
            results={shown}
            status={searchState.status}
            notices={noticesInside ? comicNotices : null}
            novelErrors={settled(latest.novel_errors, waiting)}
            waiting={waiting}
            paused={(searchState.waiting || []).filter((w) => w.state === "paused").map((w) => w.site)}
            opts={searchState.opts}
            searchedAt={searchState.startedAt}
            officialBySite={officialBySite}
            onQueue={openDownloadDialog}
            onNovel={setNovelHit}
            takenOut={settings?.notThisSeries}
            novelReference={settings?.novelReference} compareOptions={comicOptionsOf(settings)}
            onTakenOut={(entries) => onSaveSettings?.({ notThisSeries: entries })}
          />
        )}
        {hasResults && logFeed}
      </div>
      {novelHit && (
        <NovelDialog
          key={novelHit.url}
          url={novelHit.url}
          title={novelHit.title}
          settings={settings}
          onClose={() => setNovelHit(null)}
          onQueue={(url, recipe) => {
            onStartDownload?.(url, { recipe });
            setNovelHit(null);
          }}
          onStartNow={() => {
            // As the New tab would: it may be a comic after all (NovelDialog.jsx).
            onStartDownload?.(novelHit.url, { recipe: { kind: "newTab", input: { formEdits: {}, urlCount: 1 } } });
            setNovelHit(null);
          }}
        />
      )}
      {downloadDialog && (
        <SearchDownloadOptionsDialog
          pending={downloadDialog}
          settings={settings}
          onClose={closeDownloadDialog}
          onConfirm={confirmSearchDownload}
        />
      )}
    </div>
  );
}

// The series a pasted link leads to: what the other sites are asked for.
function LinkLine({ link, running }) {
  return (
    <p className="break-words text-xs text-muted-foreground" aria-live="polite">
      Your link leads to <span className="font-medium text-foreground">{link.title}</span> on {link.label}.
      {running && " Looking for it on the other sites."}
    </p>
  );
}

// A pasted link that could not be read. Behind a browser check the search waits for a while, and
// goes on once the check is passed (aio_search_cli.py _past_its_check).
function LinkProblem({ link, waiting, checks, startedAt, running, onSearchAgain }) {
  const name = link.label || link.site;
  if (link.error.kind !== "check") return <SkippedLine title={link.error.message}>{linkProblem(link.error)}</SkippedLine>;
  if (atWork(waiting).length > 0) {
    return <SkippedLine title={link.error.message}>{name} shows a browser check. Getting past it, then your link is read.</SkippedLine>;
  }
  const { todo, again, refused } = leftOutChecks({ novelErrors: [link.error], waiting, checks, startedAt });
  return (
    <SkippedLine title={link.error.message}>
      {todo.length > 0 && (
        <>
          {name} shows a browser check, so your link can't be read yet.{" "}
          {todo[0].listening ? "Pass it yourself and the search goes on." : "Pass it yourself, then search again."}
          <PassCheck className="mt-2" pages={[todo[0].page]} />
        </>
      )}
      {again.length > 0 && !running && (
        <>
          You passed the check of {name}. This search had already ended.
          <span className="mt-2 block">
            <Button type="button" variant="outline" size="sm" className="h-7 gap-1.5 text-xs" onClick={onSearchAgain}>
              <Search className="h-3.5 w-3.5" /> Search again
            </Button>
          </span>
        </>
      )}
      {todo.length === 0 && (again.length === 0 || running) && (refused.length > 0
        ? `The browser check of ${name} was passed, but the site still refused this app. Search by the title instead.`
        : again.length > 0
          ? "Reading your link."
          : `${name} shows a browser check that this app cannot get past. Search by the title instead.`)}
    </SkippedLine>
  );
}

// Novel sites that the search did not ask because they had not answered the last ones (novels/pauses.py).
// The button ends that: a search that still listens (`listening`, sites) adds what they have, else the
// next one asks them. The shape of LeftOutChecks (user decision 2026-12-28).
function PausedSites({ errors, listening }) {
  const [asked, setAsked] = useState(() => new Set());
  const [error, setError] = useState(null);
  const ask = async (e) => {
    setError(null);
    try {
      await window.electronAPI.askNovelSite(e.site);
      setAsked((prev) => new Set(prev).add(e.site));
    } catch (err) {
      setError(err?.message || String(err));
    }
  };
  const left = errors.filter((e) => !asked.has(e.site));
  const later = errors.filter((e) => asked.has(e.site));
  return (
    <>
      {left.length > 0 && (
        <SkippedLine title={left.map((e) => e.label).join(", ")}>
          Not asked for novels: {shortList(left.map((e) => e.label))}. {left.length === 1 ? "It" : "They"} did not answer the last searches, so{" "}
          {left.length === 1 ? "it is" : "they are"} left out for up to an hour.
          <span className="mt-2 flex flex-wrap gap-2">
            {left.map((e) => (
              <Button key={e.site} type="button" variant="outline" size="sm" className="h-7 gap-1.5 text-xs" onClick={() => ask(e)}
                title={listening.includes(e.site) ? "Asks the site now and adds what it has" : "Asks the site in the next search"}>
                <RotateCw className="h-3.5 w-3.5" /> {listening.includes(e.site) ? `Ask ${e.label} now` : `Ask ${e.label} next time`}
              </Button>
            ))}
          </span>
          {error && <span className="mt-1 block text-[11px] text-muted-foreground" aria-live="polite">{error}</span>}
        </SkippedLine>
      )}
      {later.length > 0 && (
        <SkippedLine>
          {shortList(later.map((e) => e.label))}: {later.every((e) => listening.includes(e.site)) ? "about to be asked." : "asked in your next search."}
        </SkippedLine>
      )}
    </>
  );
}

// ────────────────────────────────────────────────────────────
// SKIPPED-SITES NOTICE
//
// One info line per reason a site was left out of this search: another AIO
// process had its browser (site_health status "busy" — today only mangafire;
// grep SiteBusyError in sites/base.py), or it could not be read (sites/cf_state.py):
// it is rate limited or refused access (a check, "needs_check": LeftOutChecks below).
// Apart from SlowSitesCallout: these are not the site's health, so no strike and no
// "disable" offer (aio_core/search.py NOTICE_STATUSES). Only "refused" is in both.
// Renders nothing when no site was left out.
// ────────────────────────────────────────────────────────────
const RATE_LIMITED_LINE = (names) => `Left out ${names}: rate limited by the site. Try again later.`;
const REFUSED_LINE = (names) => `Left out ${names}: access refused, so nothing could be searched there.`;

function SkippedSitesNotice({ health }) {
  const named = (status) =>
    (Array.isArray(health) ? health : [])
      .filter((h) => h?.status === status)
      .map((h) => h.display_name || h.site);
  const busy = named("busy");
  const limited = named("rate_limited");
  const refused = named("refused");
  return (
    <>
      {busy.length > 0 && (
        <SkippedLine>
          Skipped {busy.join(", ")}: its browser was in use by another download or update check.
          Search again once that finishes to include it.
        </SkippedLine>
      )}
      {limited.length > 0 && (
        <SkippedLine title={limited.join(", ")}>{RATE_LIMITED_LINE(shortList(limited))}</SkippedLine>
      )}
      {refused.length > 0 && (
        <SkippedLine title={refused.join(", ")}>{REFUSED_LINE(shortList(refused))}</SkippedLine>
      )}
    </>
  );
}

// Sites behind a browser check, comics and novels together (lib/checks.js leftOutChecks).
// While the search listens (10 minutes after its last pass), a passed site joins the results
// by itself; after that the pass is kept and the user searches again (user decision 2026-12-23).
function LeftOutChecks({ stuck, refused, todo, again, running, onSearchAgain }) {
  const names = todo.map((t) => t.name);
  const joins = todo.every((t) => t.listening);
  return (
    <>
      {todo.length > 0 && (
        <SkippedLine title={names.join(", ")}>
          {todo.some((t) => t.answered) ? "Not fully searched: " : "Left out "}{shortList(names)}: showing a browser check.{" "}
          {joins ? "Pass it yourself and the results are added here." : "Pass it yourself, then search again."}
          <PassCheck className="mt-2" pages={todo.map((t) => t.page)} />
        </SkippedLine>
      )}
      {again.length > 0 && !running && (
        <SkippedLine title={again.join(", ")}>
          You passed the check of {shortList(again)}. This search had already ended.
          <span className="mt-2 block">
            <Button type="button" variant="outline" size="sm" className="h-7 gap-1.5 text-xs" onClick={onSearchAgain}>
              <Search className="h-3.5 w-3.5" /> Search again
            </Button>
          </span>
        </SkippedLine>
      )}
      {refused.length > 0 && (
        <SkippedLine title={refused.join(", ")}>
          Left out {shortList(refused)}: the browser check was passed, but the site still refused this app.
          It is tried again in a few hours.
        </SkippedLine>
      )}
      {stuck.length > 0 && (
        <SkippedLine title={stuck.join(", ")}>
          Left out {shortList(stuck)}: showing a browser check that this app cannot get past.
        </SkippedLine>
      )}
    </>
  );
}

// The sites the finished search is still getting past a check, or asking after all (PausedSites), each with where it
// is (sites/check_feed.py; user decision 2026-12-23). They join the results through
// ArrivedLine. Stop (not without onStop) ends that and keeps the results.
function CheckProgress({ waiting, onStop }) {
  const rows = waiting.slice(0, 6);
  return (
    <div className="flex items-start gap-2 rounded-lg border border-border bg-muted/40 px-3 py-2 text-xs animate-slide-up">
      <Loader2 className="w-3.5 h-3.5 mt-0.5 shrink-0 animate-spin text-primary" />
      <div className="min-w-0 flex-1 space-y-1.5">
        <p aria-live="polite">
          Still working on {waiting.length} site{waiting.length === 1 ? "" : "s"}
        </p>
        <ul className="flex flex-wrap gap-x-4 gap-y-1">
          {rows.map((w) => (
            <li key={w.site} className="min-w-0 break-words">
              <span className="font-medium">{w.label || w.site}</span>{" "}
              <span className="text-muted-foreground">{stateWords(w.state)}</span>
            </li>
          ))}
          {waiting.length > rows.length && (
            <li className="text-muted-foreground" title={waiting.slice(rows.length).map((w) => w.label || w.site).join(", ")}>
              and {waiting.length - rows.length} more
            </li>
          )}
        </ul>
      </div>
      {onStop && (
        <Button type="button" variant="ghost" size="sm" className="-my-1 h-7 px-2 text-xs" onClick={onStop}>
          Stop
        </Button>
      )}
    </div>
  );
}

// `sites` is empty when the newer results only rate or order the same ones anew.
function ArrivedLine({ sites, onShow }) {
  return (
    <div className="flex items-center gap-2 rounded-lg border border-info/25 bg-info/10 px-3 py-2 text-xs text-info-fg animate-slide-up" title={sites.join(", ")}>
      <Info className="w-3.5 h-3.5 shrink-0" />
      <span className="min-w-0 flex-1 break-words" aria-live="polite">
        {sites.length === 0
          ? "The ratings have been updated."
          : sites.length === 1
            ? `${sites[0]} answered.`
            : `${sites.length} more sites answered.`}
      </span>
      <Button type="button" variant="outline" size="sm" className="-my-1 h-7 px-2 text-xs" onClick={onShow}>
        {sites.length === 1 ? "Show it" : "Show them"}
      </Button>
    </div>
  );
}

// One search can meet dozens of checks; the full list is in the line's tooltip and the log.
function shortList(names, max = 4) {
  return names.length <= max + 1
    ? names.join(", ")
    : `${names.slice(0, max).join(", ")} and ${names.length - max} more sites`;
}

function SkippedLine({ children, title }) {
  return (
    <div title={title} className="flex items-start gap-2 rounded-lg border border-info/25 bg-info/10 px-3 py-2 text-xs text-info-fg animate-slide-up">
      <Info className="w-3.5 h-3.5 mt-0.5 shrink-0" />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

// ────────────────────────────────────────────────────────────
// SLOW-SITES CALLOUT ("pop-up")
//
// Non-blocking inline advisory that slides in above the results when sites were
// slow or unreachable this search. Instrument-panel styling WITHIN the app's
// language: the amber "governed / heads-up" accent (same convention as
// SettingsTab's ManagedBanner), a 3px left accent bar (echoing the App rail +
// Settings nav active indicators), per-site checkboxes, a status pill, and the
// memorable detail — a diagnostic latency bar that turns raw seconds into an
// at-a-glance "this one's dragging" read (full red for down, proportional amber
// for slow). Recommend-only: nothing changes until the user acts.
//
// Props: sites (lib/siteHealth.js recommended), roster (disableProblem's second argument: a
// kind must keep enough sites), onDisable(names[]), onDismiss(), onManageSources().
// SearchTab remounts this via `key` when the recommended set changes, so the
// per-site checkboxes always start all-checked for a fresh callout.
// ────────────────────────────────────────────────────────────
function SlowSitesCallout({ sites, roster, onDisable, onDismiss, onManageSources }) {
  const [checked, setChecked] = useState(() => new Set(sites.map((s) => s.key)));
  // Disabling is by site: one that is slow with its novels takes its comics along (user decision 2026-12-28).
  const both = (h) => h.kind === "novel" && !!(roster.capabilities || []).find((c) => c.name === h.site)?.search;
  // Fill the latency bars from 0 → target on mount for a "gauge settling" read.
  const [mounted, setMounted] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setMounted(true), 30);
    return () => clearTimeout(t);
  }, []);

  const toggle = (key) =>
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const chosen = sites.filter((s) => checked.has(s.key));
  const checkedNames = [...new Set(chosen.map((s) => s.site))]; // a site can be listed for both kinds
  const downCount = sites.filter((s) => s.lastStatus === "down").length;

  // Disabling the checked sites must leave a workable set of each kind.
  const problem = disableProblem(chosen, roster);
  const canDisable = checkedNames.length > 0 && !problem;

  const siteCount = new Set(sites.map((s) => s.site)).size;
  const headline =
    siteCount === 1
      ? "1 site is slowing your searches"
      : `${siteCount} sites are slowing your searches`;

  return (
    <div className="relative overflow-hidden rounded-lg border border-amber-500/30 bg-amber-500/[0.07] animate-slide-up">
      {/* 3px left accent bar — the one distinctive structural touch. */}
      <span aria-hidden="true" className="absolute left-0 top-0 bottom-0 w-[3px] bg-amber-500" />

      <div className="pl-4 pr-3 py-3">
        {/* Header */}
        <div className="flex items-start gap-2.5">
          <span className="mt-0.5 flex items-center justify-center w-7 h-7 rounded-md bg-amber-500/15 text-amber-600 dark:text-amber-400 shrink-0">
            <Gauge className="w-4 h-4" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="text-sm font-semibold text-amber-800 dark:text-amber-200">
              {headline}
            </div>
            <p className="text-[11px] text-amber-700/80 dark:text-amber-300/70 mt-0.5 leading-snug">
              {downCount > 0
                ? "They were unreachable or dragged the probe. Disable them to search faster."
                : "They dragged the search probe. Disable them to search faster."}
            </p>
          </div>
          <button
            type="button"
            onClick={onDismiss}
            aria-label="Dismiss"
            className="touch-hit shrink-0 p-1 rounded text-amber-700/60 hover:text-amber-800 hover:bg-amber-500/10 dark:text-amber-300/50 dark:hover:text-amber-200 transition-colors"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>

        {/* Per-site rows — staggered reveal, matching the results stagger. */}
        <div className="mt-2.5 space-y-0.5">
          {sites.map((h, i) => {
            const view = healthRowView(h);
            const isChecked = checked.has(h.key);
            return (
              <div
                key={h.key}
                className="flex items-center gap-2.5 rounded-md px-1.5 py-1.5 hover:bg-amber-500/[0.06] transition-colors animate-slide-up"
                style={{ animationDelay: `${Math.min(i * 40, 240)}ms` }}
              >
                <Checkbox
                  checked={isChecked}
                  onCheckedChange={() => toggle(h.key)}
                  className={cn(
                    "border-amber-500/60",
                    isChecked && "bg-amber-500 border-amber-500 text-white",
                  )}
                />
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs font-medium truncate">
                      {h.displayName || h.site}{h.kind === "novel" && " (novels)"}
                    </span>
                    <Badge
                      variant={view.down ? "destructive" : "warning"}
                      className="text-[9px] px-1.5 py-0 leading-tight shrink-0"
                    >
                      {view.statusLabel}
                    </Badge>
                    <span className="ml-auto shrink-0 font-mono text-[10px] tabular-nums text-muted-foreground">
                      {view.detail}
                    </span>
                  </div>
                  {both(h) && (
                    <p className="text-[10px] leading-snug text-muted-foreground">Disabling it leaves out its comics too.</p>
                  )}
                  {/* Diagnostic latency bar. */}
                  <div className="mt-1 h-1 rounded-full bg-muted/60 overflow-hidden">
                    <div
                      className={cn(
                        "h-full rounded-full transition-all duration-500 ease-out",
                        view.down ? "bg-red-500" : "bg-amber-500",
                      )}
                      style={{ width: mounted ? `${view.barPct}%` : "0%" }}
                    />
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Empty-roster warning */}
        {problem && (
          <div className="mt-2 flex items-center gap-1.5 text-[10px] text-amber-700 dark:text-amber-300">
            <AlertTriangle className="w-3 h-3 shrink-0" />
            <span>
              {problem === "few"
                ? "That would leave too few sites to search — uncheck a few."
                : "This search does not say how many sites would be left. You can still disable sites in Settings."}
            </span>
          </div>
        )}

        {/* Footer actions */}
        <div className="mt-3 flex items-center gap-2">
          <Button
            size="sm"
            onClick={() => onDisable?.(checkedNames)}
            disabled={!canDisable}
            className="gap-1.5 bg-amber-600 text-white hover:bg-amber-600/90"
          >
            <RotateCw className="w-3.5 h-3.5" />
            Disable &amp; re-search
          </Button>
          <Button size="sm" variant="ghost" onClick={onDismiss} className="text-muted-foreground">
            Dismiss
          </Button>
          {onManageSources && (
            <button
              type="button"
              onClick={onManageSources}
              className="ml-auto inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground transition-colors"
            >
              Manage in Settings
              <ArrowRight className="w-3 h-3" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

// "Download settings" before a search result is queued. Same sparse-edits
// model as the New tab (lib/downloadForm.js header): the dialog keeps only the
// fields the user changed, shows them over searchDialogInitial(settings), and
// hands back just those edits. The queued "search" recipe pins exactly those
// and follows Settings for every other field until the download starts
// (lib/queueRecipe.js). A Settings save while the dialog is open updates the
// unedited fields and leaves the edited ones alone.
//
// CHAPTERS | VOLUMES. When the clicked source's URL is on a site with native
// volumes (MangaFire; lib/siteCapabilities.js), the range field's label
// becomes an ItemKindSwitch (placement chosen by the user 2026-11-06: on the
// field it relabels). Only the clicked source counts, never another source of
// the same result. Volume mode greys out what aio-dl.py forces or ignores for
// volumes (grep "[Volumes] Forcing"): Group, Multi-source, and Keep chapters /
// No final file (shown ticked, since every volume is its own file).
// aio_core/recipe.py search_dialog_args turns it into the args.
function SearchDownloadOptionsDialog({ pending, settings, onClose, onConfirm }) {
  const initial = searchDialogInitial(settings, pending?.args?.multiSource);
  const [edits, setEdits] = useState({});
  const form = { ...initial, ...edits };

  // `volumeMode` is what the job will do: Komikku on means chapters, whatever
  // the switch says (same rule as DownloadTab.jsx volumeMode).
  const sites = useSiteCapabilities();
  const volumesOffered = volumesSupportedForUrl(pending?.url, sites);
  const volumeMode = volumesOffered && !!form.downloadVolumes && !form.komikku;

  // Mounted only while open; Escape / Android Back close it (lib/backStack.js).
  useBackHandler(true, onClose);

  // A value equal to what the dialog shows unedited drops the edit (it then
  // follows Settings again); the side-effect writes go through the same rule.
  const set = (key, value) => {
    setEdits((prev) =>
      applyEdits(
        prev,
        {
          [key]: value,
          ...(key === "format" && value === "none" ? { keepImages: true } : {}),
          ...(key === "keepChapters" && !value ? { noFinalFile: false } : {}),
        },
        initial
      )
    );
  };

  // Hands back the EDITS only; confirmSearchDownload wraps them in a recipe.
  // downloadVolumes rides only when volume mode is actually in effect, so a
  // switch left on Volumes before Komikku was turned on queues chapters.
  const submit = (event) => {
    event?.preventDefault();
    const { downloadVolumes: _dv, ...rest } = edits;
    onConfirm?.(volumeMode ? { ...rest, downloadVolumes: true } : rest);
  };

  const title =
    pending?.source?.title ||
    pending?.candidate?.canonical_title ||
    pending?.source?.site ||
    "Search result";

  return (
    // Sized off the viewport rather than a fixed max-w-lg so it grows with the
    // window: width tracks 60vw between 32rem and 64rem, height caps at 90vh
    // with only the body scrolling (header/footer stay put). The field grid
    // below goes 2→4 columns at lg so the extra width is used, not padded.
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-background/70 backdrop-blur-sm p-4">
      <form
        onSubmit={submit}
        className="flex w-full max-w-[clamp(32rem,60vw,64rem)] max-h-[90vh] flex-col rounded-lg border bg-card shadow-xl animate-slide-up"
      >
        <div className="flex shrink-0 items-center justify-between gap-3 border-b px-4 py-3">
          <div className="flex items-center gap-2 min-w-0">
            <SlidersHorizontal className="w-4 h-4 text-primary shrink-0" />
            <div className="min-w-0">
              <div className="text-sm font-semibold truncate">Download settings</div>
              <div className="text-[11px] text-muted-foreground truncate">
                {pending?.source?.site || "source"} · {title}
              </div>
            </div>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={onClose}
            className="h-8 w-8 shrink-0"
            title="Close"
          >
            <X className="w-4 h-4" />
          </Button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3 space-y-4">
          <div>
            <Label className="text-xs">Format</Label>
            <div className="grid grid-cols-4 gap-2 mt-1">
              {DOWNLOAD_FORMATS.map((format) => (
                <button
                  key={format.value}
                  type="button"
                  onClick={() => set("format", format.value)}
                  className={cn(
                    "h-8 rounded-md border text-xs font-semibold transition-colors",
                    form.format === format.value
                      ? "border-primary bg-primary/10 text-primary"
                      : "border-border hover:border-primary/40 hover:bg-accent/40"
                  )}
                >
                  {format.label}
                </button>
              ))}
            </div>

            {/* Same per-job Komikku toggle as DownloadTab.jsx (grep
                "Komikku-compatible output"); defaults to settings.defaults.komikku
                via searchDialogInitial. --komikku forces CBZ on the Python side,
                so the format buttons above are ignored while it's on. */}
            <div
              className={cn(
                "flex items-center justify-between gap-3 mt-2 rounded-md border p-3 transition-colors",
                form.komikku ? "border-primary/50 bg-primary/5" : "border-border bg-background"
              )}
            >
              <div className="flex-1">
                <Label htmlFor="search-komikku" className="text-xs cursor-pointer">
                  Komikku-compatible output
                </Label>
                <p className="text-[10px] text-muted-foreground mt-0.5 leading-snug">
                  {form.komikku ? (
                    <>
                      Overrides format → <span className="font-mono">CBZ</span>. Writes
                      per-chapter CBZs with their own{" "}
                      <span className="font-mono">ComicInfo.xml</span>, plus{" "}
                      <span className="font-mono">cover.jpg</span> +{" "}
                      <span className="font-mono">details.json</span> at the
                      series-folder root.
                    </>
                  ) : (
                    <>
                      Enable for Mihon/Tachiyomi/Komikku readers. Each chapter
                      becomes its own CBZ with per-chapter metadata, plus
                      series-level cover.jpg + details.json. Forces format=CBZ.
                    </>
                  )}
                </p>
              </div>
              <Switch
                id="search-komikku"
                checked={!!form.komikku}
                onCheckedChange={(value) => set("komikku", value)}
              />
            </div>
          </div>

          {form.format === "epub" && (
            <div className="grid grid-cols-2 gap-2 animate-slide-up">
              {[
                ["vertical", "Vertical"],
                ["page", "Page"],
              ].map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => set("epubLayout", value)}
                  className={cn(
                    "h-8 rounded-md border text-xs font-medium transition-colors",
                    form.epubLayout === value
                      ? "border-primary bg-primary/10 text-primary"
                      : "border-border hover:border-primary/40 hover:bg-accent/40"
                  )}
                >
                  {label}
                </button>
              ))}
            </div>
          )}

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <div>
              {volumesOffered ? (
                <ItemKindSwitch
                  compact
                  volumes={volumeMode}
                  disabled={!!form.komikku}
                  onChange={(v) => set("downloadVolumes", v)}
                />
              ) : (
                <Label htmlFor="search-download-chapters" className="text-xs">
                  Chapters
                </Label>
              )}
              <Input
                id="search-download-chapters"
                aria-label={volumeMode ? "Volume range" : "Chapter range"}
                value={form.chapters}
                onChange={(e) => set("chapters", e.target.value)}
                onFocus={(e) => {
                  if (e.target.value === "all") e.target.select();
                }}
                placeholder={volumeMode ? "all, 1-5, 8" : "all, 1-20, 44"}
                className="mt-1 h-8 text-xs font-mono"
              />
            </div>
            <div>
              <Label htmlFor="search-download-language" className="text-xs">
                Language
              </Label>
              <Select
                id="search-download-language"
                value={form.language}
                onChange={(e) => set("language", e.target.value)}
                className="mt-1 h-8 text-xs"
              >
                {LANGUAGES.map((language) => (
                  <option key={language.value} value={language.value}>
                    {language.label}
                  </option>
                ))}
              </Select>
            </div>
            <div className={cn(volumeMode && "opacity-40")}>
              <Label htmlFor="search-download-group" className="text-xs">
                Group
              </Label>
              <Input
                id="search-download-group"
                value={form.group}
                onChange={(e) => set("group", e.target.value)}
                placeholder="optional"
                disabled={volumeMode}
                className="mt-1 h-8 text-xs"
              />
            </div>
            <div>
              <div className="flex items-center justify-between mb-1">
                <Label htmlFor="search-download-quality" className="text-xs">
                  Quality
                </Label>
                <Badge variant="secondary" className="font-mono text-[10px]">
                  {form.quality}
                </Badge>
              </div>
              <Slider
                id="search-download-quality"
                value={form.quality}
                onValueChange={(value) => set("quality", value)}
                min={1}
                max={100}
              />
            </div>
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <div className={cn("flex items-center gap-2", volumeMode && "opacity-40")}>
              <Checkbox
                id="search-keep-chapters"
                checked={volumeMode || form.keepChapters}
                onCheckedChange={(value) => set("keepChapters", value)}
                disabled={volumeMode}
              />
              <Label htmlFor="search-keep-chapters" className="text-xs cursor-pointer">
                Keep chapters
              </Label>
            </div>
            <div className="flex items-center gap-2">
              <Checkbox
                id="search-keep-images"
                checked={form.keepImages}
                onCheckedChange={(value) => set("keepImages", value)}
              />
              <Label htmlFor="search-keep-images" className="text-xs cursor-pointer">
                Keep images
              </Label>
            </div>
            <div className={cn("flex items-center gap-2", volumeMode && "opacity-40")}>
              <Checkbox
                id="search-no-final-file"
                checked={volumeMode || form.noFinalFile}
                onCheckedChange={(value) => set("noFinalFile", value)}
                disabled={volumeMode || !form.keepChapters}
              />
              <Label
                htmlFor="search-no-final-file"
                className={cn("text-xs cursor-pointer", !volumeMode && !form.keepChapters && "opacity-40")}
              >
                No final file
              </Label>
            </div>
            <div className={cn("flex items-center gap-2", volumeMode && "opacity-40")}>
              <Switch
                id="search-multi-source-download"
                checked={!volumeMode && form.multiSource}
                onCheckedChange={(value) => set("multiSource", value)}
                disabled={volumeMode}
              />
              <Label
                htmlFor="search-multi-source-download"
                className="text-xs cursor-pointer"
              >
                Multi-source
              </Label>
            </div>
          </div>

          {volumesOffered && (form.komikku || volumeMode) && (
            <p className="text-[11px] leading-snug text-muted-foreground animate-slide-up">
              {form.komikku ? (
                <span className="text-yellow-500 dark:text-yellow-400">
                  Volumes are unavailable with Komikku output, which is per chapter.
                  Turn Komikku off to download volumes.
                </span>
              ) : (
                <>
                  One file per volume (<span className="font-mono">Title Vol.01</span>) in
                  the series folder, next to any chapters. Group and multi-source
                  don't apply to volumes.
                </>
              )}
            </p>
          )}
        </div>

        <div className="flex shrink-0 items-center justify-end gap-2 border-t px-4 py-3">
          <Button type="button" variant="outline" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" size="sm" className="gap-1.5">
            <Download className="w-3.5 h-3.5" />
            Queue
          </Button>
        </div>
      </form>
    </div>
  );
}

// ────────────────────────────────────────────────────────────
// Results renderer — the JSON payload from `aio-dl.py --search`.
// Split out so SearchTab stays readable.
// ────────────────────────────────────────────────────────────

// What to say of the sites that gave no answer about novels, by novels/search.py error().
// Kind "check" is LeftOutChecks', "paused" PausedSites'. "crashed" is no site but the search itself (aio_search_cli.py
// _NovelSearch._broke), and may stand beside novels that were found before.
const NOVEL_ERRORS = {
  crashed: () => "The novel search ran into an error, so novels may be missing here. Search again to retry.",
  slow: (names) => `No answer about novels from ${names}. Search again to include what is missing.`,
  // Two more of "slow": `paused` on the entry (the next search will not ask it), and `pasted`.
  pausing: (names) => `No answer about novels from ${names}, as in the search before. Left out of searches for the next hour.`,
  pasted: (names) => `${names} showed the entry of your link, but did not answer the search by title.`,
  rate_limited: RATE_LIMITED_LINE,
  blocked: REFUSED_LINE,
  changed: (names) => `Left out ${names}: the answer was not understood. The site may have changed.`,
  unsupported: (names) => `Novels from ${names} can't be downloaded yet.`,
};

const novelErrorKind = (e) => (e.pasted && e.kind !== "check" ? "pasted" : e.kind === "slow" && e.paused ? "pausing" : e.kind);

// Instead of the comics while they are to come, or when the search ended without them.
const PENDING_WORDS = {
  running: "Still searching for comics. They are added below.",
  cancelled: "The search was cancelled before the comics were in. Search again to get them.",
};
function ComicsPending({ status }) {
  return (
    <p className="flex items-center gap-2 text-xs text-muted-foreground" aria-live="polite">
      {status === "running" && <Loader2 className="w-3.5 h-3.5 shrink-0 animate-spin text-primary" />}
      {PENDING_WORDS[status] || "The search ended before the comics were in. Search again to get them."}
    </p>
  );
}

function SearchResults({ results, status, notices, novelErrors, waiting, paused, opts, searchedAt, officialBySite, onQueue, onNovel, takenOut, onTakenOut, novelReference, compareOptions }) {
  const taken = useTakenOut(takenOut, onTakenOut, results?.query);
  const candidates = comicRows(results?.candidates, (s) => taken.isOut("comic", s));
  const novels = results?.novels || [];
  const comicsSearched = (opts?.searchKind || "comics") !== "novels";
  // A site that did not answer is said, or "no novel" would read as a fact.
  const silent = novelErrors.length > 0 && Object.entries(NOVEL_ERRORS).map(([kind, text]) => {
    const those = novelErrors.filter((e) => novelErrorKind(e) === kind);
    return those.length > 0 && (
      <SkippedLine key={kind} title={those.map((e) => `${e.label}: ${e.message}`).join("\n")}>
        {text(shortList(those.map((e) => e.label)))}
      </SkippedLine>
    );
  }).concat(<PausedSites key="paused" errors={novelErrors.filter((e) => e.kind === "paused")} listening={paused} />);
  const crashed = novelErrors.some((e) => e.kind === "crashed");
  const link = results?.link;
  const pending = !!results?.pending?.includes("comics");
  // Said beside the comics; when there are none either, the lines below say it.
  const noNovels = !!results?.novels && novels.length === 0 && !crashed;

  // Only the link has been read (LinkLine says it): no kind is in.
  if (results?.pending?.length && !results.novels) {
    return status === "running" ? null : <p className="text-xs text-muted-foreground">The search ended before any site's answer was in. Search again.</p>;
  }

  if (!pending && candidates.length === 0 && novels.length === 0) {
    // No advice yet: a new search would end the one that may be about to find it.
    if (waiting.length > 0) {
      return (
        <div className="space-y-3">
          {silent}
          <p className="py-12 text-center text-sm font-medium animate-slide-up">
            Nothing yet for "{results.query}". Still trying {shortList(waiting.map((w) => w.label || w.site))}.
          </p>
        </div>
      );
    }
    return (
      <div className="space-y-3">
      {silent}
      <div className="flex flex-col items-center justify-center py-12 text-center animate-slide-up">
        <Sparkles className="w-12 h-12 text-muted-foreground/40 mb-3" />
        <p className="text-sm font-medium">
          {crashed ? `The search for "${results.query}" did not finish` : `No results for "${results.query}"`}
        </p>
        <p className="text-xs text-muted-foreground mt-1 max-w-md">
          {crashed
            ? "Nothing here says that there is no such novel."
            : comicsSearched
            ? `Try a shorter query, switch language, or turn off "Curated sites only" to widen the search to the long-tail aggregators.`
            : "Try a shorter query or another of the novel's titles."}
        </p>
      </div>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {silent}
      {novels.length > 0 && (
        <NovelResults
          novels={novels} names={results.names} query={results.query} linked={!!link}
          taken={taken} onOpen={onNovel}
          language={opts?.searchLanguage} searchedAt={searchedAt} reference={novelReference}
        />
      )}

      {noNovels && <p className="break-words text-sm font-medium">No novels {waiting.length > 0 ? "yet " : ""}for "{results.query}"</p>}
      {pending && <ComicsPending status={status} />}
      {notices}

      {/* Header — count + chapter map (multi-source only) */}
      {!comicsSearched && candidates.length > 0 && <p className="text-sm font-semibold">The comic of your link</p>}
      {comicsSearched && !pending && (
      <div className="flex items-center justify-between">
        <div>
          <span className="text-sm font-semibold">
            {candidates.length} {novels.length > 0 ? "comic" : "result"}{candidates.length !== 1 && "s"}
          </span>
          <span className="text-xs text-muted-foreground ml-2">
            for "{results.query}"{link && " · from your link"}
          </span>
        </div>
      </div>
      )}

      {results.winner_chapter_map && (
        <>
          <SearchChapterMap chapterMap={results.winner_chapter_map} />
          {candidates[0] !== results.candidates?.[0] && (
            <p className="text-[10px] text-muted-foreground">Still counts what you took out of the first row. The next search leaves it out.</p>
          )}
        </>
      )}

      {/* Candidate list */}
      <div className="space-y-6">
        {candidates.map((candidate, ci) => {
          const compared = {
            kind: "comic", title: candidate.canonical_title, language: opts?.searchLanguage || "en",
            sources: candidate.sources.map((s) => ({ site: s.site, url: s.url })), options: compareOptions,
          };
          const one = { ...candidate.sources[0], removed: candidate.removed };
          const back = !!candidate.removed && !taken.isOut("comic", one);
          return (
          <div
            key={`${candidate.canonical_title}-${ci}`}
            className="space-y-2 animate-slide-up"
            style={{ animationDelay: `${Math.min(ci * 50, 400)}ms` }}
          >
            {/* Candidate header */}
            <div className="flex items-baseline gap-2">
              <h3 className="text-sm font-semibold truncate">
                {candidate.canonical_title}
              </h3>
              {candidate.canonical_year && (
                <span className="text-xs text-muted-foreground tabular-nums">
                  · {candidate.canonical_year}
                </span>
              )}
              <span className="text-[10px] text-muted-foreground">
                · {candidate.sources.length} source{candidate.sources.length !== 1 && "s"}
              </span>
              {candidate.unclear && <Badge variant="secondary" className="shrink-0 text-[10px]" title="Several series have this name, and nothing here says which one this is">Same name, series unclear</Badge>}
              {candidate.removed && <Badge variant="secondary" className="shrink-0 text-[10px]">{back ? "Back in its series from the next search" : "Taken out by you"}</Badge>}
              <CompareButton row={compared} searchedAt={searchedAt} />
            </div>

            {/* Sources — horizontal scroll-snap row for compact density.
                The cards are 160px wide; on a 1280px window we fit ~7
                without scrolling, ~5 on a 960px window. */}
            <div className="flex gap-2.5 overflow-x-auto pb-2 -mx-1 px-1 snap-x">
              {candidate.sources.map((source, si) => (
                <div key={`${source.site} ${source.url}`} className="snap-start">
                  <SearchSourceCard
                    source={source}
                    officialPublisher={officialBySite[source.site] || null}
                    /* A download that looks for other sources itself would find those of
                       the series this one may not be. */
                    multiSourceUsed={!!opts?.multiSource && !candidate.unclear && !candidate.removed}
                    onTakeOut={candidate.sources.length > 1 && !source.pasted ? (s) => taken.takeOut("comic", { ...s, work: candidate.work }) : undefined}
                    onPutBack={candidate.removed && !back ? taken.putBack : undefined}
                    /* covers saved on this machine first: those are sure to load */
                    otherCovers={candidate.sources
                      .filter((s) => s.url !== source.url && s.cover)
                      .map((s) => s.cover)
                      .sort((a, b) => isLocalFileUrl(b) - isLocalFileUrl(a))}
                    /* Fix B (2026-05-07): pass the full candidate so the card
                       can build a prefetched-alts payload. Without this each
                       card only knows its own source and would still trigger
                       a 291-site re-search inside aio-dl.py. */
                    candidate={candidate}
                    onQueue={onQueue}
                    index={si}
                  />
                </div>
              ))}
            </div>
            <ComparePanel row={compared} searchedAt={searchedAt} />
          </div>
          );
        })}
      </div>
      <NamesCredit names={results.comic_names} />
    </div>
  );
}
