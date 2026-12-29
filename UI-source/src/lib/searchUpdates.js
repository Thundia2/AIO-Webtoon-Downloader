// ============================================================
// Results that grow after they are shown (SearchTab).
//
// A finished search can go on getting sites past their browser check and send its
// whole results again with them (aio_core/search.py `waiting`, sites/check_feed.py).
// A list somebody is reading is not changed under them: SearchTab keeps the results
// it shows until a click, and offers the newer ones on a line (user decision
// 2026-12-23): also when no site is new but ratings or the order changed, since cards
// would move under the pointer. What only corrects notices comes in at once. So does all
// that follows results with `pending`, the kinds a running search has still to bring
// (aio_search_cli.py _novel_work): the comics go below the novels that are shown, and a pasted
// link's title comes before any of them.
//
// Pure; no imports, so a test can load it with node.
// ============================================================

const isEmpty = (r) => !r?.candidates?.length && !r?.novels?.length;

/** The sites `next` has an entry of that `shown` lacks, each once, by name. */
export function newSites(shown, next) {
  const entries = (r) => [...(r?.candidates || []).flatMap((c) => c.sources || []), ...(r?.novels || [])];
  const known = new Set(entries(shown).map((e) => `${e.site} ${e.url}`));
  return [...new Set(entries(next).filter((e) => !known.has(`${e.site} ${e.url}`)).map((e) => e.label || e.site))];
}

// What the list on screen is made of; the rest of the results is notices.
const listOf = (r) => JSON.stringify([r.candidates || [], r.novels || [], r.winner_chapter_map || null]);

/** Which results to show: `latest`, unless that would change a list already read. */
export function resultsToShow(shown, latest) {
  if (!latest || !shown || shown === latest || isEmpty(shown) || shown.pending?.length) return latest || null;
  return listOf(shown) === listOf(latest) ? latest : shown;
}

// The states of sites/check_feed.py, in the words of the indicator.
const STATE_WORDS = {
  queued: "in line",
  passing: "passing its check",
  searching: "searching",
  found: "comparing pages",
  comparing: "comparing pages",
};
export const stateWords = (state) => STATE_WORDS[state] || "working";

/** The sites the search itself is still at work on. In state "person" it only listens
 *  for a check the user may pass (lib/checks.js leftOutChecks), in "paused" for a click that has the
 *  site asked after all (SearchTab.jsx PausedSites): those are left out, for now. */
export const atWork = (waiting) => (waiting || []).filter((w) => w.state !== "person" && w.state !== "paused");

/** The notices of sites no longer in work (`waiting`: atWork's): one still in work is not left out. */
export function settled(list, waiting) {
  const busy = new Set((waiting || []).flatMap((w) => [w.site, w.label]));
  return (Array.isArray(list) ? list : []).filter((e) => !busy.has(e?.site) && !busy.has(e?.label));
}
