// ============================================================
// takenOut — "Not this series": the search results that the user took out of a series' row, kept in
// settings.notThisSeries as [{kind: "novel" | "comic", site, url, title, query, work}].
//
// The engine keeps them out of the row in every later search (aio_search_cli.py _not_this_series; the
// file is aio_core/search.py write_not_this_series) and out of a download's other sources. Here is what
// is shown until then, by hooks/useTakenOut.js, novels/NovelResults.jsx and SearchTab.jsx.
// An entry holds for the series of the title database (`work`) and for the search it was made in.
// ============================================================

export const takenOutEntry = (kind, hit, query) =>
  ({ kind, site: hit.site, url: hit.url, title: hit.title, query, work: hit.work || "" });

// Two spellings of one query, near enough to the engine's comparison (comic_key, name_key): the page has
// to be the same one anyway.
const queryKey = (q) => String(q ?? "").normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "") || String(q ?? "");

// `removed`: the engine kept it out of its row because of an entry, maybe one of another search.
export function isTakenOut(entries, kind, hit, query) {
  return (Array.isArray(entries) ? entries : []).some((e) =>
    e?.kind === kind && e.site === hit.site && e.url === hit.url &&
    (!!hit.removed || (!!hit.work && e.work === hit.work) || queryKey(e.query) === queryKey(query)));
}

// The comic search's candidates with what was just taken out in rows of its own at the end, as the next
// search sends it (justNow: Put back undoes it on the spot). The same candidate object where nothing was. isOut({site, url, title, work}).
export function comicRows(candidates, isOut) {
  const rows = [], out = [];
  for (const c of candidates || []) {
    const gone = c.removed ? [] : c.sources.filter((s) => isOut({ ...s, work: c.work }));
    if (gone.length < c.sources.length) rows.push(gone.length ? { ...c, sources: c.sources.filter((s) => !gone.includes(s)) } : c);
    out.push(...gone.map((s) => ({ canonical_title: s.title, canonical_year: null, sources: [s], removed: true, justNow: true })));
  }
  return [...rows, ...out];
}
