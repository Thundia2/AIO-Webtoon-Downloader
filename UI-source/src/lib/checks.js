// ============================================================
// Browser checks the user passes with "Pass the check" (components/PassCheck.jsx).
//
// The state is the core's, whole on every event (aio_core/checks.py):
//   {epoch, seq, sites: [{host, page, state: waiting | open | passed | failed, why, at}]}
// A check that a person can pass carries its `page` (sites/cf_pass.py page_for_person):
// site_health and novel_errors entries of a search, `checkPage` on update rows. One
// without a page gets no button.
//
// Pure; no imports, so a test can load it with node.
// ============================================================

export const NO_CHECKS = { epoch: "", seq: 0, sites: [] };

/** The host a pass is for; twin of aio_core/checks.py host_of. */
export function hostOf(page) {
  try {
    const u = new URL(page);
    return /^https?:$/.test(u.protocol) ? u.hostname.toLowerCase().replace(/^www\./, "") : "";
  } catch {
    return "";
  }
}

/** The newer of two states; another epoch is another core process, whose word counts. */
export function newerChecks(shown, next) {
  if (!next || !Array.isArray(next.sites)) return shown;
  return next.epoch !== shown.epoch || next.seq > shown.seq ? next : shown;
}

/** How the checks of these pages stand: sites whose window is open (or about to be), how
 *  others last failed, and the pages a click would open. */
export function checksOf(state, pages) {
  const hosts = new Set((pages || []).map(hostOf));
  const mine = state.sites.filter((s) => hosts.has(s.host));
  return {
    open: mine.filter((s) => s.state === "open" || s.state === "waiting"),
    failed: mine.filter((s) => s.state === "failed" && s.why !== "cancelled"),
    rest: (pages || []).filter((p) => !mine.some((s) => s.host === hostOf(p) && (s.state === "open" || s.state === "waiting"))),
  };
}

/** When the user last passed the check of one of these pages, 0 for never. */
export function passedAt(state, pages) {
  const hosts = new Set((pages || []).map(hostOf));
  return Math.max(0, ...state.sites.filter((s) => s.state === "passed" && hosts.has(s.host)).map((s) => s.at || 0));
}

/**
 * The sites a finished search left out behind a check, by what can be done:
 *   stuck  names: this app cannot get past it
 *   refused names: the check was passed and the site refused the pass (`pass_refused`,
 *          sites/cf_pass.py); a person's pass would end the same way, so no button
 *   todo   [{name, page, listening, answered}]: the user can pass it; listening = the search
 *          then adds the site by itself (it is still in `waiting`, state "person"); answered =
 *          its results are here, but the check kept it from being asked for the series' other
 *          names (novels/search.py errors), or for its title where a pasted link's entry is shown
 *   again  names: passed since the search began, but it no longer listens
 * A site that searched for comics and novels is one site.
 */
export function leftOutChecks({ health, novelErrors, waiting, checks, startedAt }) {
  const entries = [
    ...(Array.isArray(health) ? health : []).filter((h) => h?.status === "needs_check")
      .map((h) => ({ site: h.site, name: h.display_name || h.site, page: h.page, refused: h.pass_refused === true })),
    ...(Array.isArray(novelErrors) ? novelErrors : []).filter((e) => e?.kind === "check" && (e.page || !e.answered))
      .map((e) => ({ site: e.site, name: e.label || e.site, page: e.page, answered: e.answered === true || e.pasted === true, at: e.at, refused: e.pass_refused === true })),
  ];
  const person = new Set((waiting || []).filter((w) => w.state === "person").flatMap((w) => [w.site, w.label]));
  const out = { stuck: [], refused: [], todo: [], again: [] };
  const seen = new Set();
  for (const e of [...entries.filter((x) => x.page), ...entries.filter((x) => !x.page)]) {
    const host = e.page ? hostOf(e.page) : "";
    if (seen.has(e.name) || (host && seen.has(host))) continue;
    seen.add(e.name).add(host || e.name);
    const listening = person.has(e.site) || person.has(e.name);
    const passed = !!host && passedAt(checks, [e.page]) > Math.max(startedAt || 0, e.at || 0); // at: it showed the check again since
    if (!host) (e.refused ? out.refused : out.stuck).push(e.name);
    else if (!passed) out.todo.push({ name: e.name, page: e.page, listening, answered: e.answered === true });
    else if (!listening) out.again.push(e.name); // listening: it is about to be searched
  }
  return out;
}

/** The options for "Search again": the ones that are Settings (aio_core/search.py
 *  tab_options) are left out, so the core takes what is saved there now. */
export function againOptions({ collapseSplits, chapterReference, chapterReferenceMaxAgeHours, disabledSites, blogSearch, namesLookup, namesMaxAgeHours, ...own }) {
  return own;
}

/** The check that kept an update row, or only its volumes, from being read. */
export const rowCheckPage = (row) => (row.recheck ? "" : row.checkPage || row.volumesCheckPage || "");

/** Blocked update rows by site, the most series first: [{host, page, count}]. Rows being
 *  checked again (aio_core/updates.py `recheck`) are on their way. */
export function blockedSites(rows) {
  const by = new Map();
  for (const row of rows) {
    const page = rowCheckPage(row);
    const host = hostOf(page);
    if (!host) continue;
    const had = by.get(host) || { host, page, count: 0 };
    by.set(host, { ...had, count: had.count + 1 });
  }
  return [...by.values()].sort((a, b) => b.count - a.count || a.host.localeCompare(b.host));
}
