// "Not this series" for a list of search results: lib/takenOut.js with the saving. One for the whole
// result (SearchTab.jsx SearchResults): novels and comics are in one saved list.
import { useEffect, useRef } from "react";
import { isTakenOut, takenOutEntry } from "@/lib/takenOut";

// entries: settings.notThisSeries; save(entries) stores the whole list.
export function useTakenOut(entries, save, query) {
  // The prop follows when the save is through; a second press may come before that.
  const now = useRef([]);
  useEffect(() => { now.current = Array.isArray(entries) ? entries : []; }, [entries]);
  const put = (next) => { now.current = next; save(next); };
  return {
    entries,
    isOut: (kind, hit) => isTakenOut(entries, kind, hit, query),
    takeOut: (kind, hit) => put([...now.current, takenOutEntry(kind, hit, query)]),
    putBack: (hit) => put(now.current.filter((e) => !(e?.site === hit.site && e?.url === hit.url))),
  };
}
