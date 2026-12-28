// ============================================================
// The comparisons of the search on screen ("Compare chapters",
// components/ChapterCompare.jsx). They live outside React so that a row keeps
// its answer, or goes on waiting for it, while another tab is shown. Nothing
// is stored beyond the window: the lists themselves are on disk for 15 minutes
// (works/store.py CHAPTER_LISTS), so asking again is cheap.
//
// An entry: {id, searchedAt, kind, urls, reference, options, open, state: "running" | "done" |
// "failed", compare?, error?}. A row has no name of its own, and its sources
// change while the search goes on (a site gets past its check, the user takes
// one out). So an entry belongs to the row that has at least half of the
// sources it was asked for (entryOf), and says when that row has others by now
// (`changed`).
//
// row.reference: the databases a novel's comparison also asks (referenceOf), ""
// for none. With one there is something to compare for a single source too.
// row.options: the settings a comic's comparison is read under (comicOptionsOf);
// an answer under other ones is `changed`.
//
// API = {run(id, row), stop(id)}: electronAPI compareChapters and
// cancelCompare; passed in, so that Node can test this file.
// ============================================================

let entries = [];
let ids = 0;
const listeners = new Set();

// old null: add; next null: remove. Entries are never changed in place (useSyncExternalStore).
const put = (old, next) => {
  entries = [...entries.filter((e) => e !== old), ...(next ? [next] : [])];
  listeners.forEach((f) => f());
};

export const subscribe = (f) => {
  listeners.add(f);
  return () => listeners.delete(f);
};

const shared = (entry, row) => row.sources.filter((s) => entry.urls.includes(s.url)).length;

/** settings.novelReference as a comma list; the core sends its own (aio_core/reference.py novel_flags). */
export const referenceOf = (setting) => ["mangaupdates", "ranobedb"].filter((s) => setting?.[s] === true).join(",");

/** settings.collapseSplits and, under it, settings.chapterReference: what the core sends with a comic's
 * comparison (aio_core/reference.py chapter_options), as one text to tell an older answer by. */
export const comicOptionsOf = (settings) => (settings?.collapseSplits === true
  ? `collapse ${["mangaupdates", "atsumaru", "mangadex"].filter((s) => settings.chapterReference?.[s] === true).join(",")}` : "");

export const comparable = (row) => row.sources.length >= (row.reference ? 1 : 2);

export function entryOf(row, searchedAt) {
  if (!comparable(row)) return null;
  // Half of an entry's sources can be in two rows at once (a row of two, one taken out, both
  // comparable with a reference on): then it is the row's that has the first of them.
  const holds = (e) => 2 * shared(e, row) > e.urls.length || (2 * shared(e, row) === e.urls.length && row.sources.some((s) => s.url === e.urls[0]));
  const mine = entries.filter((e) => e.searchedAt === searchedAt && e.kind === row.kind && holds(e));
  return mine.sort((a, b) => shared(b, row) - shared(a, row))[0] || null;
}

/** The row has a source that was not asked for, or lost one that was; or the settings it was read under are others by now. */
export const changed = (entry, row) =>
  shared(entry, row) !== entry.urls.length || row.sources.length !== entry.urls.length
  || (row.reference || "") !== entry.reference || (row.options || "") !== entry.options;

/** Open the row's comparison, asking for it if there is none; or close it, which ends one that still runs. */
export function toggle(row, searchedAt, api) {
  const now = entryOf(row, searchedAt);
  if (!now) return ask(row, searchedAt, api);
  if (now.state === "done") return put(now, { ...now, open: !now.open });
  if (now.state === "running") api.stop(now.id);
  return put(now, null);
}

/** Ask, in place of what the row has. */
export function ask(row, searchedAt, api) {
  // The rows of an older search are gone, and the core has ended their comparisons.
  entries = entries.filter((e) => e.searchedAt === searchedAt);
  const old = entryOf(row, searchedAt);
  if (old?.state === "running") api.stop(old.id);
  const id = `c${++ids}`;
  const mine = { id, searchedAt, kind: row.kind, urls: row.sources.map((s) => s.url), reference: row.reference || "", options: row.options || "", open: true, state: "running" };
  put(old, mine);
  // Closed, or asked again, meanwhile: the answer is nobody's.
  const end = (more) => entries.includes(mine) && put(mine, more && { ...mine, ...more });
  Promise.resolve()
    .then(() => api.run(id, row))
    .then(
      (r) => end(r?.compare ? { state: "done", compare: r.compare } : r?.cancelled ? null : { state: "failed", error: r?.error || "No answer" }),
      (e) => end({ state: "failed", error: e?.message || String(e) }),
    );
}
