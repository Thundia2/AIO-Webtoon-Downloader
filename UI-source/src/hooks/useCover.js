// ============================================================
// useCover — the cover a search result card shows: its own, else the first of its
// siblings' that loads. The window fetches covers itself, without the passes of
// sites/cf_pass.py, so a site behind a browser check may refuse its own, and several
// of the siblings can be such sites too.
//
// others: the siblings' covers, best first. Returns {src, onError} for an <img>; src is
// null when none loads. Used by SearchSourceCard and novels/NovelCard.
// ============================================================

import { useEffect, useState } from "react";
import { coverUrl } from "@/lib/fileUrl";

export function useCover(own, others) {
  const covers = [...new Set([own, ...(others || [])].filter(Boolean))];
  const key = covers.join("\n");
  const [broken, setBroken] = useState(0); // how many of them did not load
  useEffect(() => setBroken(0), [key]);
  return { src: coverUrl(covers[broken]) || null, onError: () => setBroken((n) => n + 1) };
}
