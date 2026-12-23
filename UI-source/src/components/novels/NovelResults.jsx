// ============================================================
// The novels of a search (SearchTab): one row per story, its sites side by side, as the
// comics' candidates are. The order is the engine's and stays as it is (novels/search.py
// _arrange); the rows are lib/novel.js novelRows. Rows whose titles do not fit the search
// wait in a closed list at the end.
//
// props: novels (the payload's hits, not empty), names (the payload's, when a title database
// knew the series), query, linked (the query is a link to this one novel), takenOut
// (settings.notThisSeries), onTakenOut(entries), onOpen(hit), language and searchedAt (the
// search's, for ChapterCompare)
// ============================================================

import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { Badge, Button } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";
import { isTakenOut, notThisSeries, novelRows, sourcesText, textNote } from "@/lib/novel";
import { CompareButton, ComparePanel } from "@/components/ChapterCompare";
import NovelCard from "./NovelCard";

export default function NovelResults({ novels, names, query, linked, takenOut, onTakenOut, onOpen, language, searchedAt }) {
  const { main, loose } = useMemo(() => novelRows(novels, (h) => isTakenOut(takenOut, h, query)), [novels, takenOut, query]);
  // The prop follows when the save is through; a second press may come before that.
  const entries = useRef([]);
  useEffect(() => { entries.current = Array.isArray(takenOut) ? takenOut : []; }, [takenOut]);
  const save = (next) => { entries.current = next; onTakenOut(next); };
  const change = linked ? {} : {
    // The engine's "removed" is of the search; what was put back since counts from the next.
    isOut: (h) => isTakenOut(takenOut, h, query),
    onTakeOut: (h) => save([...entries.current, notThisSeries(h, query)]),
    onPutBack: (h) => save(entries.current.filter((e) => !(e?.site === h.site && e?.url === h.url))),
  };
  const compare = { language, searchedAt };
  const labels = useMemo(() => Object.fromEntries(novels.map((h) => [h.site, h.label || h.site])), [novels]);
  const work = names?.works?.[0];
  // Kept when the same search sends its novels again; another search unmounts this.
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <section className="space-y-4 animate-slide-up" aria-label="Novels">
      <div className="break-words">
        <span className="text-sm font-semibold">{main.length ? `${main.length} novel${main.length === 1 ? "" : "s"}` : "No close match"}</span>
        <span className="ml-2 text-xs text-muted-foreground">{linked ? "from your link" : `for "${query}"`}</span>
      </div>
      <Rows rows={main} labels={labels} onOpen={onOpen} compare={compare} {...change} />
      {loose.length > 0 && (
        <div className="space-y-4">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="-ml-2 gap-1.5 px-2 text-xs text-muted-foreground"
            aria-expanded={open}
            aria-controls={id}
            onClick={() => setOpen(!open)}
          >
            <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", !open && "-rotate-90")} />
            Looser matches ({loose.length})
          </Button>
          <div id={id} hidden={!open}>{open && <Rows rows={loose} labels={labels} onOpen={onOpen} compare={compare} {...change} />}</div>
        </div>
      )}
      {/* The credit is a condition of MangaBaka's licence (CC BY-NC-SA). */}
      {work && (
        <p className="text-[10px] text-muted-foreground">
          Other names{names.via ? `, through "${names.via.title}",` : ""} from{" "}
          <a href={work.url} target="_blank" rel="noopener noreferrer" className="underline decoration-dotted underline-offset-2 hover:text-foreground">
            {names.sources.map((s) => ({ mangabaka: "MangaBaka (CC BY-NC-SA)", anilist: "AniList" }[s] || s)).join(", ")}
          </a>
        </p>
      )}
    </section>
  );
}

const LANES = { ln: "Light novel", wn: "Web novel" };

function Rows({ rows, labels, onOpen, compare, isOut = () => true, onTakeOut, onPutBack }) {
  return (
    <div className="space-y-6">
      {rows.map((r, i) => {
        const first = (key) => r.hits.find((h) => (Array.isArray(h[key]) ? h[key].length : h[key]))?.[key];
        const facts = [sourcesText(r.hits), first("authors")?.join(", "), first("year")].filter(Boolean).join(" · ");
        const compared = {
          kind: "novel", title: r.title, language: compare.language || "en",
          sources: r.hits.map((h) => ({ site: h.site, url: h.url, label: h.label || h.site, title: h.title, lane: h.lane || "" })),
        };
        const back = r.hits[0].removed && !isOut(r.hits[0]);
        return (
          <article key={`${r.hits[0].site} ${r.hits[0].url} ${i}`} className="space-y-2" aria-label={r.title}>
            <div>
              <h3 className="line-clamp-2 break-words text-sm font-semibold leading-snug" title={r.title}>{r.title}</h3>
              <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground">
                <span className="min-w-0 break-words">{facts}</span>
                {r.light && <Badge variant="token-info" className="text-[10px]" title={r.whole ? "The site lists whole volumes; each becomes a book of its own" : "The site lists chapters by volume; each volume becomes a book that grows"}>Light novel</Badge>}
                {r.hits[0].unclear && <Badge variant="secondary" className="text-[10px]" title="Several series have this name, and nothing here says which one this is">Same name, series unclear</Badge>}
                {r.hits[0].removed && <Badge variant="secondary" className="text-[10px]">{back ? "Back in its series from the next search" : "Taken out by you"}</Badge>}
                <CompareButton row={compared} searchedAt={compare.searchedAt} />
              </p>
            </div>
            <div className="-mx-1 flex snap-x scroll-px-1 gap-2.5 overflow-x-auto px-1 pb-2">
              {/* A site can send one entry twice: the place makes the key unique. */}
              {r.hits.map((h, n) => (
                <div key={`${h.site} ${h.url} ${n}`} className="shrink-0 snap-start">
                  <NovelCard
                    hit={h}
                    suggested={!!h.suggested && r.hits.length > 1}
                    otherCovers={r.hits.filter((x) => x !== h).map((x) => x.cover)}
                    text={textNote(h.textcheck, (s) => labels[s] || s)}
                    lane={r.mixed ? LANES[h.lane] : undefined}
                    onOpen={onOpen}
                    onTakeOut={r.hits.length > 1 ? onTakeOut : undefined}
                    onPutBack={h.removed && !back ? onPutBack : undefined}
                  />
                </div>
              ))}
            </div>
            <ComparePanel row={compared} searchedAt={compare.searchedAt} />
          </article>
        );
      })}
    </div>
  );
}
