// ============================================================
// CHAPTER COVERAGE MODEL
//
// One read of a search's `winner_chapter_map` (aio_search_cli.py, built only
// with --multi-source, for the winning series alone) into what the coverage
// views draw: the chapter axis, per-site presence + licensed sets, per-site
// counts and breakdown chips, and run/gap helpers for compact strips.
//
// Read by: components/ChapterCoverage.jsx (CoverageSummary, CoverageGrid),
// components/SearchChapterMap.jsx (Search tab panel) and, from coverage
// plan C3/C4, the Sync tab's Find sources sheet, which stores the same map
// per row (electron/sync/find-sources.js, grep chapterMap). Plan:
// sync-temp/plans/find-sources-coverage.md. Pure; no React.
//
// Map facts the model leans on (sites/chapter_merger.py):
//   - chapters[].sources lists the sites carrying each chapter; a site whose
//     list is EMPTY never appears there, only in merge_diagnostics
//     (skipped_reason "empty chapter list").
//   - a site whose numbering overlaps the anchor < 50 % merges only its
//     overlapping chapters (skipped_reason set): its chapters[] presence is
//     PARTIAL while total/effective count its whole list, so its "missing"
//     cells are not real gaps. `lowMatch` flags it.
//   - the anchor (role "anchor") is the site with the most chapters, not the
//     user's pick; compatibility is measured against it.
//   - `locked` ({site: [{chapter_num, kind}]}, absent when there are none) holds
//     what a site lists but cannot serve. It is apart from chapters[], so no
//     count includes it, and a locked chapter is not called missing. The grid
//     and the strips draw it, on an axis (`axis`) that also has the numbers no
//     site can serve yet.
//
// THE COUNT BOTH TABS SHOW (user call 2026-10-17, coverage plan User call 4):
// `main` = distinct main chapters (unique_main_chapters: distinct int()
// floors, so 34 and 34.5 are one), `extras` = what the merger's headline
// `effective_chapters` keeps above one entry per main chapter (side stories, and
// the 0.x opening chapters, which share floor 0).
// "282 +3" instead of the old "285 main / 286 entries": every site carrying
// the whole series reads the same main number, and only extras differ. The
// breakdown chips classify the site's RAW list, so a chip can differ from
// `extras` by an entry the aligner folded (weebcentral: "+4 side", extras 3).
// ============================================================

/**
 * One source's breakdown dict → ordered chip descriptors {key, count, sign,
 * label, color, tooltip, strikethrough?}. Buckets are SEMANTIC, not raw —
 * consensus_side_stories and safe_decimals merge into one "side" chip
 * because the user thinks of them as one thing ("extras kept"); the tooltip
 * preserves the confirmation-status distinction. Empty/zero buckets are
 * omitted so clean sources render no chips at all. Order is intentional:
 * kept content first (positive sign), suspicious in middle (?), dropped last
 * (− with strikethrough) — mirrors the "additive vs removed" mental model.
 * Classifier source: sites/chapter_merger.py:_classify_chapter_breakdown.
 */
export function buildBuckets(breakdown, collapseApplied) {
  if (!breakdown) return [];
  const sideConfirmed = breakdown.consensus_side_stories || 0;
  const sideSourceOnly = breakdown.safe_decimals || 0;
  const sideTotal = sideConfirmed + sideSourceOnly;
  const out = [];
  if (sideTotal > 0) {
    let tip;
    if (sideConfirmed === sideTotal) {
      tip = `${sideConfirmed} side stor${sideConfirmed === 1 ? "y" : "ies"} confirmed by peer sources (X.5-style sub-chapters). Kept as content.`;
    } else if (sideSourceOnly === sideTotal) {
      tip = `${sideSourceOnly} side stor${sideSourceOnly === 1 ? "y" : "ies"} this source carries alone (X.5 or higher). Kept — too risky to call duplicates.`;
    } else {
      tip = `${sideConfirmed} peer-confirmed + ${sideSourceOnly} source-only side stor${sideTotal === 1 ? "y" : "ies"}. All kept as content.`;
    }
    out.push({ key: "side", count: sideTotal, sign: "+", label: "side", color: "text-amber-400/80", tooltip: tip });
  }
  if (breakdown.prologue_count > 0) {
    out.push({
      key: "pro",
      count: breakdown.prologue_count,
      sign: "+",
      label: "pro",
      color: "text-cyan-400/80",
      tooltip: `${breakdown.prologue_count} opening entr${breakdown.prologue_count === 1 ? "y" : "ies"} numbered below 1 (0, 0.1, …). Always kept.`,
    });
  }
  if (breakdown.source_only_latest > 0) {
    out.push({
      key: "new",
      count: breakdown.source_only_latest,
      sign: "+",
      label: "new",
      color: "text-emerald-400/80",
      tooltip: `${breakdown.source_only_latest} chapter${breakdown.source_only_latest === 1 ? "" : "s"} past the peer-confirmed range (fresh release${breakdown.source_only_latest === 1 ? "" : "s"} other sources haven't caught up to). Kept.`,
    });
  }
  if (breakdown.source_only_orphans > 0) {
    out.push({
      key: "orph",
      count: breakdown.source_only_orphans,
      sign: "?",
      label: "orph",
      color: "text-orange-400/80",
      tooltip: `${breakdown.source_only_orphans} mid-range chapter${breakdown.source_only_orphans === 1 ? "" : "s"} peers don't have. Suspicious (possible re-released duplicates) but kept — could also be legit content.`,
    });
  }
  if (breakdown.merged_split_fragments > 0) {
    out.push({
      key: "merged",
      count: breakdown.merged_split_fragments,
      sign: "+",
      label: "merged",
      color: "text-sky-400/75",
      // Distinct from "drop": these are the extra rows of a no-integer
      // split-cluster (X.1/X.2/X.3 → one chapter). The download path
      // concatenates them into the parent — kept content, not duplicates.
      // Sits right before the drop chip so "+N merged −M drop" reads as
      // the two possible fates of fractional rows.
      tooltip: `${breakdown.merged_split_fragments} split-upload part${breakdown.merged_split_fragments === 1 ? "" : "s"} concatenated into their parent chapter (an X.1/X.2/X.3 cluster with no plain integer X — joined into one downloaded chapter). Kept, not dropped.`,
    });
  }
  if (breakdown.fragments_dropped > 0) {
    out.push({
      key: "drop",
      count: breakdown.fragments_dropped,
      sign: collapseApplied ? "−" : "·",
      label: collapseApplied ? "drop" : "frag",
      // Color tracks collapse state: bright rose when actually dropped,
      // muted rose when surfaced-but-not-dropped (collapse OFF). The
      // user immediately sees whether the count represents a real
      // download-time action or just an advisory tally.
      color: collapseApplied ? "text-rose-400/75" : "text-rose-400/40",
      strikethrough: collapseApplied,
      tooltip: collapseApplied
        ? `${breakdown.fragments_dropped} row${breakdown.fragments_dropped === 1 ? "" : "s"} dropped: pieces of a chapter this source also lists whole (X.1, X.2 beside X), and extra decimals of a chapter that fewer than two other lists carry. Turn Collapse split chapters off in Settings to keep them.`
        : `${breakdown.fragments_dropped} row${breakdown.fragments_dropped === 1 ? "" : "s"} that collapsing would drop: split pieces and unconfirmed extra decimals. Collapse split chapters is off, so they are kept in the download.`,
    });
  }
  return out;
}

const EMPTY_LIST = "empty chapter list";

// Why a chapter is locked, by kind. Kinds: sites/base.py LOCKED_KINDS.
const LOCKED_LABELS = {
  paid: "locked on the site",
  external: "on the publisher's own site",
  removed: "removed by the site",
  scheduled: "not out yet",
};

/** The words for one locked cell. */
export const lockedText = (kind) => LOCKED_LABELS[kind] || LOCKED_LABELS.paid;

// Distinct main chapters of a number list the way the merger counts them
// (_classify_main_chapters: Python int(), which truncates toward zero).
function distinctMain(nums) {
  const floors = new Set();
  for (const n of nums) floors.add(Math.trunc(n));
  return floors.size;
}

/**
 * winner_chapter_map → the coverage model, or null when there is no map
 * (absent, or no `chapters` array).
 *
 * {chapterNums, totalAligned, effectiveAligned, mainAligned, extrasAligned,
 *  collapseApplied, hasInflation, headlineDropped, anchorSite, sites}
 *   chapterNums: every aligned chapter number, ascending.
 *   axis: chapterNums plus the numbers that are only locked (the X axis).
 *   mainAligned / extrasAligned: the header's "282 main +10 extras" (the
 *     header comment's count rule over every aligned number).
 *   sites: alphabetical, every site in chapters[] OR merge_diagnostics:
 *     {site, present:Set, official:Set, locked:Map(number -> kind), ch, off, total, effective, main,
 *      extras, compatibility, buckets, role, lowMatch, empty, skippedReason}
 *     ch/off = present/official sizes; total/effective fall back the way the
 *     Search tab always did (diag total → ch; diag effective → total); main
 *     falls back to the distinct floors of `present`.
 *     A view that must match the Search tab's old list shows only sites with
 *     ch > 0 (empty-list sites were never drawn there).
 */
export function coverageModel(chapterMap) {
  if (!chapterMap || !Array.isArray(chapterMap.chapters)) return null;
  const presence = new Map();
  const officialAt = new Map();
  const numSet = new Set();
  const ensure = (site) => {
    if (!presence.has(site)) {
      presence.set(site, new Set());
      officialAt.set(site, new Set());
    }
  };
  for (const entry of chapterMap.chapters) {
    numSet.add(entry.chapter_num);
    for (const s of entry.sources || []) {
      ensure(s.site);
      presence.get(s.site).add(entry.chapter_num);
      if (s.is_official) officialAt.get(s.site).add(entry.chapter_num);
    }
  }
  const diags = chapterMap.merge_diagnostics || {};
  for (const site of Object.keys(diags)) ensure(site);
  const lockedAt = chapterMap.locked || {};
  const axisSet = new Set(numSet);
  for (const site of Object.keys(lockedAt)) {
    ensure(site);
    for (const l of lockedAt[site]) axisSet.add(l.chapter_num);
  }

  const totalAligned = chapterMap.total_chapters_aligned || chapterMap.chapters.length;
  const collapseApplied = !!chapterMap.collapse_splits_applied;
  const effectiveAligned = chapterMap.effective_chapters_aligned ?? totalAligned;
  let anchorSite = null;
  const sites = [...presence.keys()].sort().map((site) => {
    const present = presence.get(site);
    const official = officialAt.get(site);
    const diag = diags[site] || {};
    const total = diag.total_chapters ?? present.size;
    const skippedReason = diag.skipped_reason || null;
    const empty = skippedReason === EMPTY_LIST || (diag.total_chapters === 0 && present.size === 0);
    if (diag.role === "anchor") anchorSite = site;
    const effective = diag.effective_chapters ?? total;
    const main = diag.unique_main_chapters ?? distinctMain(present);
    return {
      site,
      present,
      official,
      locked: new Map((lockedAt[site] || []).map((l) => [l.chapter_num, l.kind])),
      ch: present.size,
      off: official.size,
      total,
      effective,
      main,
      extras: Math.max(0, effective - main),
      compatibility: diag.compatibility,
      buckets: buildBuckets(diag.breakdown, collapseApplied),
      role: diag.role || null,
      lowMatch: !!skippedReason && !empty,
      empty,
      skippedReason,
    };
  });
  const chapterNums = [...numSet].sort((a, b) => a - b);
  const mainAligned = distinctMain(chapterNums);
  return {
    chapterNums,
    axis: [...axisSet].sort((a, b) => a - b),
    totalAligned,
    effectiveAligned,
    mainAligned,
    extrasAligned: Math.max(0, effectiveAligned - mainAligned),
    collapseApplied,
    hasInflation: effectiveAligned !== totalAligned,
    // Aligned entries minus post-refinement effective: what collapse removed
    // (or, with collapse off, would remove) across the whole map.
    headlineDropped: Math.max(0, totalAligned - effectiveAligned),
    anchorSite,
    sites,
  };
}

/** The model's entry for `site`, or null. */
export function siteCoverage(model, site) {
  return (model && model.sites.find((s) => s.site === site)) || null;
}

/**
 * Index runs over model.axis for one site, for a strip drawn as
 * absolutely-positioned segments: [{from, to, official}] with from/to
 * inclusive indices, consecutive present chapters merged while their
 * licensed flag stays the same. Missing chapters are the space between runs.
 */
export function coverageRuns(model, site) {
  const out = [];
  if (!model || !site) return out;
  let cur = null;
  model.axis.forEach((n, i) => {
    if (!site.present.has(n)) {
      cur = null;
      return;
    }
    const official = site.official.has(n);
    if (cur && cur.official === official && cur.to === i - 1) cur.to = i;
    else out.push((cur = { from: i, to: i, official }));
  });
  return out;
}

/**
 * Index runs over model.axis where the site is MISSING: [{from, to}],
 * inclusive. A number the site has locked, or no site can serve, is not missing.
 * A strip draws these over its "present" fill with a minimum
 * width, because one missing chapter in 300 is under a pixel wide at strip
 * size and would vanish if gaps were only the space between present runs.
 */
export function coverageGaps(model, site) {
  const out = [];
  if (!model || !site) return out;
  const known = new Set(model.chapterNums);
  let cur = null;
  model.axis.forEach((n, i) => {
    if (site.present.has(n) || site.locked.has(n) || !known.has(n)) {
      cur = null;
      return;
    }
    if (cur && cur.to === i - 1) cur.to = i;
    else out.push((cur = { from: i, to: i }));
  });
  return out;
}

/** Index runs over model.axis that the site has locked: [{from, to}], inclusive. */
export function coverageLocked(model, site) {
  const out = [];
  if (!model || !site) return out;
  model.axis.forEach((n, i) => {
    if (!site.locked.has(n)) return;
    const last = out[out.length - 1];
    if (last && last.to === i - 1) last.to = i;
    else out.push({ from: i, to: i });
  });
  return out;
}

/**
 * One sentence for a site's coverage, the strip's aria-label and tooltip:
 * "285 of 295 chapters, missing 37, 60-61, 81 and 1 more" (no "missing"
 * part when nothing is), ", 5 locked" and ", 3 licensed" when any are.
 */
export function coverageLabel(model, site) {
  if (!model || !site) return "";
  const n = model.chapterNums.length;
  let out = `${site.ch} of ${n} chapter${n === 1 ? "" : "s"}`;
  const { labels, more } = gapLabels(model, site);
  if (labels.length) out += `, missing ${labels.join(", ")}${more ? ` and ${more} more` : ""}`;
  if (site.locked.size > 0) out += `, ${site.locked.size} locked`;
  if (site.off > 0) out += `, ${site.off} licensed`;
  return out;
}

/** The main + extras count's tooltip: "282 main chapters + 3 extras (side stories and opening chapters) · 286 entries listed". */
export function mainCountTitle(site) {
  if (!site) return "";
  let out = `${site.main} main chapter${site.main === 1 ? "" : "s"}`;
  if (site.extras > 0) out += ` + ${site.extras} extra${site.extras === 1 ? "" : "s"} (side stories and opening chapters kept beyond one entry per chapter)`;
  return `${out} · ${site.total} entr${site.total === 1 ? "y" : "ies"} listed`;
}

/**
 * The site's missing chapters as range labels ("37", "60-61"), at most `max`
 * of them, plus how many more ranges there are: {labels, more}. Consecutive
 * missing positions on the chapter axis form one range, so a missing 97 and
 * 97.5 read "97-97.5". A chapter the site has locked is not missing. Not meaningful for a lowMatch site (its presence is
 * partial by construction); callers show its match % instead.
 */
export function gapLabels(model, site, max = 3) {
  const ranges = [];
  if (!model || !site) return { labels: [], more: 0 };
  let start = null;
  let prev = null;
  for (const n of model.chapterNums) {
    if (site.present.has(n) || site.locked.has(n)) {
      if (start != null) ranges.push(start === prev ? String(start) : `${start}-${prev}`);
      start = null;
    } else if (start == null) start = n;
    prev = n;
  }
  if (start != null) ranges.push(start === prev ? String(start) : `${start}-${prev}`);
  return { labels: ranges.slice(0, max), more: Math.max(0, ranges.length - max) };
}

// ── novels ("Compare chapters": novels/coverage.py compare, which has the shape) ──

const things = (n, one, many = `${one}s`) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

// How a list's numbers differ from the scale's, in words, or null.
function countsNote(counts) {
  if (counts === "through") return "Counts through all books";
  if (counts === "by_book") return "Begins again at 1 in every book";
  const off = (counts || []).map(([, by]) => by);
  const far = off.reduce((a, b) => (Math.abs(b) > Math.abs(a) ? b : a), 0);
  if (!far) return null;
  return `Its numbers are ${off.length > 1 ? "up to " : ""}${Math.abs(far)} ${far > 0 ? "higher" : "lower"}`;
}

/**
 * The scales of a compared novel, each in the shape that the strips draw
 * (coverageModel's `axis`, `chapterNums` and `sites`, with labels like "12" or
 * "2:5" for numbers): [{kind, byBook, model, strips: [{site, name, url, ai, unplaced, notes: [{text, title?}]}]}].
 * unplaced: chapters it lists whose place is unknown, so that a gap of it may be none.
 * `site` is the model's; its name is `name`, made unique, since a site can have
 * two entries of one novel.
 */
export function novelScales(compared) {
  return (compared?.scales || []).map((s) => {
    const labels = (runs) => (runs || []).flatMap(([from, to]) => s.scale.slice(from, to + 1));
    const names = new Map();
    const strips = s.strips.map((x) => {
      const base = [x.label, x.edition].filter(Boolean).join(", ");
      names.set(base, (names.get(base) || 0) + 1);
      const name = names.get(base) > 1 ? `${base} (${names.get(base)})` : base;
      const present = new Set(labels(x.runs));
      const one = s.kind === "volumes" ? "volume" : "chapter";
      const more = (x.extras || 0) - (x.extra_names || []).length;
      const notes = [
        x.basis === "numbers" && { text: "Matched by number only", title: `Its ${one}s have no names in common with the others, so equal numbers are taken for equal ${one}s.` },
        x.basis === "some_names" && { text: "Matched by a few names", title: "Few of its chapter names are the same as on the other sites. The places in between are estimated." },
        x.basis === "in_chapters" && { text: "Lists chapters, not whole volumes", title: "The volumes are those its chapters belong to. A volume may not be complete." },
        countsNote(x.counts) && { text: countsNote(x.counts) },
        x.copy_of && { text: `Same list as ${x.copy_of}` },
        x.extras && { text: `+${things(x.extras, "extra")}`, title: [...(x.extra_names || []), ...(more > 0 ? [`and ${more} more`] : [])].join("\n") },
        x.twice && { text: `${things(x.twice, one)} listed twice` },
        x.unplaced && { text: `${things(x.unplaced, one)} not placed`, title: `The site has ${x.unplaced === 1 ? "it" : "them"}, but nothing says where on this line ${x.unplaced === 1 ? "it belongs" : "they belong"}.` },
      ].filter(Boolean);
      return {
        name, url: x.url, ai: !!x.ai, unplaced: x.unplaced || 0, notes,
        site: { site: name, present, official: new Set(), locked: new Map(labels(x.locked).map((l) => [l, "paid"])), ch: present.size, off: 0 },
      };
    });
    const known = new Set(strips.flatMap((x) => [...x.site.present]));
    return { kind: s.kind, byBook: !!s.by_book, strips, model: { axis: s.scale, chapterNums: s.scale.filter((l) => known.has(l)), sites: strips.map((x) => x.site) } };
  });
}

// Why a database shows nothing: its answer's status, or the note of an answer that has no
// place here (novels/reference.py beside, which has the shape).
const NO_ANSWER = {
  no_match: "could not be matched to this novel for certain", limited: "asks to wait",
  failed: "gave no answer", late: "gave no answer in time",
};
const NO_PLACE = {
  nothing: (r) => (r.source === "ranobedb" ? "lists no volume in English" : "lists no numbered chapter"),
  one_record: (r) => `has a single record for all its chapters (${r.note.text})`,
  no_chapters: () => "has chapters, but no source here lists any",
  by_volume: () => "begins again at 1 in every volume, the sources here don't",
  through: () => "counts through the whole story, the sources here begin again in every book",
  elsewhere: () => "numbers its chapters differently",
};

/**
 * What the databases know of a compared novel, for showing beside `scales` (novelScales of
 * the same answer) and never as one of their strips, which are counted and can be downloaded:
 * {onScale: [strip, ...] per scale, own: [{name, text, notes}], silent: [{text, title?}]}.
 * strip: {name, site, count, label, notes}, `site` in the shape the strips draw.
 */
export function novelReferences(compared, scales) {
  const onScale = scales.map(() => []);
  const own = [];
  const silent = [];
  for (const r of compared?.references || []) {
    const coming = r.coming?.length ? `Announced: ${r.coming.join(", ")}` : null;
    const about = [
      r.status === "stale" && { text: "From an older answer", title: r.detail },
      coming && { text: coming },
      r.extras && { text: `+${things(r.extras, "other book")}`, title: (r.extra_names || []).join("\n") },
    ].filter(Boolean);
    for (const c of r.columns || []) {
      const one = c.kind === "volumes" ? "volume" : "chapter";
      if (c.scale == null) {
        // A list of its own: no line of the sources takes it. For chapters r.note says why.
        const why = r.note && NO_PLACE[r.note.kind]?.(r);
        own.push({ name: r.label, text: `${things(c.count, one)}${one === "volume" ? " in English" : ""}: ${c.lists.join(", ")}${c.more_cut ? ` and ${c.more_cut} more` : ""}`,
          notes: [
            why && { text: `Not on a line: it ${why}` },
            c.lists.some((l) => l.includes(":")) && { text: one === "volume" ? "2:5 means part 2, volume 5" : "2:5 means volume 2, chapter 5" },
            ...about,
          ].filter(Boolean) });
        continue;
      }
      const labels = compared.scales[c.scale].scale;
      const present = new Set(c.runs.flatMap(([from, to]) => labels.slice(from, to + 1)));
      const site = { site: r.label, present, official: new Set(), locked: new Map(), ch: present.size, off: 0 };
      const { labels: gaps, more } = gapLabels(scales[c.scale].model, site, 6);
      const lacks = gaps.length ? `Not in it: ${gaps.join(", ")}${more ? ` and ${things(more, "more gap")}` : ""}` : null;
      onScale[c.scale].push({
        name: r.label, site, count: things(c.count, one),
        label: `${r.label}, for comparison: ${things(c.count, one)}${lacks ? `. ${lacks}` : ""}`,
        notes: [
          lacks && { text: lacks },
          c.more_count && { text: `Not on this line: ${c.more.join(", ")}${c.more_cut ? ` and ${c.more_cut} more` : ""}`, title: `${things(c.more_count, one)} it lists that ${c.more_count === 1 ? "has" : "have"} no place among those of the sources here.` },
          one === "chapter" && { text: "Matched by number only", title: "It gives no chapter names, so equal numbers are taken for equal chapters." },
          ...about,
        ].filter(Boolean),
      });
    }
    if (!r.columns?.length) {
      const why = r.note ? NO_PLACE[r.note.kind]?.(r) : NO_ANSWER[r.status];
      silent.push({ text: `${r.label} ${why || "gave an answer that is not understood"}${coming ? ` (${coming.toLowerCase()})` : ""}.`, title: r.detail });
    }
  }
  return { onScale, own, silent };
}

// Why a list is not in the comparison (aio_search_cli.py _unread, novels/search.py error).
const UNREAD = {
  check: "shows a browser check", rate_limited: "asks to wait", blocked: "refuses the app",
  slow: "no answer in time", busy: "its browser is in use", empty: "lists no chapters",
  unnumbered: "its chapters have no numbers",
};

/** Whether asking again could bring one of them, or a database that gave no answer. */
export const canReadAgain = (unread, references) =>
  (unread || []).some((u) => u.kind !== "empty" && u.kind !== "unnumbered") || (references || []).some((r) => ["limited", "failed", "late"].includes(r.status));

/** coverageLabel for a novel's strip: "2 of 5 volumes, missing or not placed 3-5". */
export function stripLabel(scale, strip) {
  const { site, unplaced } = strip;
  const { labels, more } = gapLabels(scale.model, site);
  let out = `${site.ch} of ${things(scale.model.chapterNums.length, scale.kind === "volumes" ? "volume" : "chapter")}`;
  if (labels.length) out += `, missing ${unplaced ? "or not placed " : ""}${labels.join(", ")}${more ? ` and ${more} more` : ""}`;
  return site.locked.size ? `${out}, ${site.locked.size} locked` : out;
}

/** "Not read: Novelzhen (no answer in time), Asura (lists no chapters)", or null. */
export function unreadText(unread) {
  return unread?.length ? `Not read: ${unread.map((u) => `${u.label || u.site} (${UNREAD[u.kind] || "answer not understood"})`).join(", ")}` : null;
}
