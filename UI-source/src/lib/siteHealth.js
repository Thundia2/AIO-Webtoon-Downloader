// ============================================================
// Sites that were slow or down in this session's searches, by what they were asked for.
//
// The map is the core's (aio_core/search.py fold_site_health): a comic entry lives under the
// site's name, a novel one under "novel:<name>" (twin: NOVEL_KEY there), so a site's novels
// never speak against its comics. Disabling is by name and takes both.
//
// Readers: components/SearchTab.jsx (SlowSitesCallout), components/SettingsTab.jsx (Search
// Sources). Pure; no imports, so a test can load it with node (tests/test_site_health_js.py).
// ============================================================

const NOVEL_KEY = "novel:";

// Recommended for disabling: 2 strikes (seen slow in 2 searches), or down in the last one, which
// is worth 2 at once. One slow answer is no reason to speak up.
const RECOMMEND_STRIKES = 2;
// "Disable & re-search" has to leave this many sites to search.
const MIN_LEFT = 3;

/** {site, kind: "comic" | "novel"} of a key of the map. `site` is what gets disabled. */
export function siteOfKey(key) {
  return key.startsWith(NOVEL_KEY) ? { site: key.slice(NOVEL_KEY.length), kind: "novel" } : { site: key, kind: "comic" };
}

/** The entry of a site, its comics' first. */
export const healthOf = (health, site) => health?.[site] || health?.[NOVEL_KEY + site] || null;

/** The kinds that a search with this `searchKind` asked for. */
export const kindsOf = (searchKind) => (searchKind === "both" ? ["comic", "novel"] : [searchKind === "novels" ? "novel" : "comic"]);

/** [{key, site, kind, ...entry}] to offer for disabling above the results of a search for `kinds`,
 *  the most worth it first. disabled: names in lower case; dismissed: keys. Both are Sets. */
export function recommended(health, { kinds, disabled, dismissed }) {
  const down = (h) => (h.lastStatus === "down" ? 0 : 1);
  const took = (h) => h.lastFanoutS ?? h.lastProbeS ?? 0;
  return Object.entries(health || {})
    .filter(([key, h]) => h && !dismissed.has(key) && ((h.strikes || 0) >= RECOMMEND_STRIKES || h.lastStatus === "down"))
    .map(([key, h]) => ({ ...h, key, ...siteOfKey(key) }))
    .filter((h) => kinds.includes(h.kind) && !disabled.has(h.site.toLowerCase()))
    .sort((a, b) => down(a) - down(b) || (b.strikes || 0) - (a.strikes || 0) || took(b) - took(a));
}

/**
 * What speaks against disabling `chosen` (of recommended()): "few" when a kind of the shown search
 * would be left with too few sites, "unknown" when it does not say how many it had, else "".
 * counts: {comic, novel}, the sites that search could ask. capabilities: rows of
 * lib/siteCapabilities.js; a site without a row counts for every kind.
 */
export function disableProblem(chosen, { kinds, counts, capabilities }) {
  const has = (site, kind) => {
    const row = (capabilities || []).find((c) => c.name === site);
    return !row || !!(kind === "novel" ? row.novels : row.search);
  };
  const problems = kinds.map((kind) => {
    const gone = new Set(chosen.filter((h) => h.kind === kind || has(h.site, kind)).map((h) => h.site)).size;
    if (!gone) return "";
    if (!Number.isFinite(counts?.[kind])) return "unknown";
    return counts[kind] - gone < MIN_LEFT ? "few" : "";
  });
  return problems.find((p) => p === "few") || problems.find(Boolean) || "";
}
