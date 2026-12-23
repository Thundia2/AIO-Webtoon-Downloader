// ============================================================
// The comparisons of the search on screen ("Compare chapters",
// components/ChapterCompare.jsx). They live outside React so that a row keeps
// its answer, or goes on waiting for it, while another tab is shown. Nothing
// is stored beyond the window: the lists themselves are on disk for 15 minutes
// (works/store.py CHAPTER_LISTS), so asking again is cheap.
//
// An entry: {id, searchedAt, kind, urls, open, state: "running" | "done" |
// "failed", compare?, error?}. A row has no name of its own, and its sources
// change while the search goes on (a site gets past its check, the user takes
// one out). So an entry belongs to the row that has at least half of the
// sources it was asked for (entryOf), and says when that row has others by now
// (`changed`).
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

export function entryOf(row, searchedAt) {
  if (row.sources.length < 2) return null;
  const mine = entries.filter((e) => e.searchedAt === searchedAt && e.kind === row.kind && 2 * shared(e, row) >= e.urls.length);
  return mine.sort((a, b) => shared(b, row) - shared(a, row))[0] || null;
}

/** The row has a source that was not asked for, or lost one that was. */
export const changed = (entry, row) => shared(entry, row) !== entry.urls.length || row.sources.length !== entry.urls.length;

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
  const mine = { id, searchedAt, kind: row.kind, urls: row.sources.map((s) => s.url), open: true, state: "running" };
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
