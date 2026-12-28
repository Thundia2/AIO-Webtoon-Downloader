// ============================================================
// "Compare chapters" of one search row (user decisions 8 and 10,
// sync-temp/plans/search-other-names.md): which chapters each of its sources
// has. The button goes into the row's header, the panel under it; both find
// the entry by the row (lib/compareStore.js).
//
// Comics: the counts and the grid of the best match's "Chapter coverage" panel
// (SearchChapterMap.jsx), here for any row and without "Multi-source".
// Novels: a line per source on a common scale, volumes and chapters apart
// (novels/coverage.py). Sites number the chapters of a novel differently, so
// how a source was placed, and what could not be, is said in words beside it;
// not only in tooltips, which a touch screen does not show.
// Under a scale's sources, apart from them, stands what the databases of
// settings.novelReference list of it (References): to look at only. It is in
// no count, and no download can come from it.
//
// row: {kind: "comic" | "novel", title, language, sources: [{site, url, and of
// a novel label, title, lane}], reference (lib/compareStore.js referenceOf)}. searchedAt: when the search began.
// ============================================================

import React, { useMemo, useSyncExternalStore } from "react";
import { ListTree, Loader2 } from "lucide-react";
import { Badge, Button } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";
import { canReadAgain, coverageModel, gapLabels, novelReferences, novelScales, stripLabel, unreadText } from "@/lib/chapterCoverage";
import { ask, changed, comparable, entryOf, subscribe, toggle } from "@/lib/compareStore";
import { CoverageGrid, CoverageHeadline, CoverageSummary, LOCKED_CELL } from "@/components/ChapterCoverage";
import CoverageStrip from "@/components/sync/CoverageStrip";
import { ReferenceCredit } from "@/components/NamesCredit";

const sourceCount = (n) => `${n} source${n === 1 ? "" : "s"}`;

const API = {
  run: (id, row) => window.electronAPI.compareChapters(id, row),
  stop: (id) => window.electronAPI.cancelCompare(id),
};

export function CompareButton({ row, searchedAt, className }) {
  const entry = useSyncExternalStore(subscribe, () => entryOf(row, searchedAt));
  if (!comparable(row)) return null;
  return (
    <Button
      type="button"
      size="sm"
      variant="ghost"
      className={cn("h-6 shrink-0 gap-1 px-1.5 text-[11px] text-muted-foreground", className)}
      aria-expanded={!!entry?.open}
      aria-controls={entry?.open ? `compare-${entry.id}` : undefined}
      aria-label={`Compare the chapters of ${row.title} on ${sourceCount(row.sources.length)}`}
      onClick={() => toggle(row, searchedAt, API)}
    >
      <ListTree className="h-3 w-3" /> {entry?.open ? "Hide chapters" : "Compare chapters"}
    </Button>
  );
}

export function ComparePanel({ row, searchedAt }) {
  const entry = useSyncExternalStore(subscribe, () => entryOf(row, searchedAt));
  if (!entry?.open) return null;
  const other = changed(entry, row);
  const again = (
    <Button type="button" size="sm" variant="outline" className="h-6 shrink-0 text-[11px]" onClick={() => ask(row, searchedAt, API)}>
      {entry.state === "failed" ? "Try again" : "Compare again"}
    </Button>
  );
  return (
    <section id={`compare-${entry.id}`} aria-label={`Chapters of ${row.title}`} aria-busy={entry.state === "running"} className="space-y-3 rounded-lg border bg-card/50 px-3 py-3 sm:px-4">
      {entry.state === "running" && (
        <p role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" /> Reading the chapter lists of {sourceCount(entry.urls.length)}…
        </p>
      )}
      {entry.state === "failed" && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <p role="alert" className="min-w-0 break-words text-muted-foreground">The chapters could not be compared. {entry.error}</p>
          {again}
        </div>
      )}
      {entry.state === "done" && <Compared compare={entry.compare} />}
      {entry.state === "done" && (other || canReadAgain(entry.compare.unread, entry.compare.references || entry.compare.map?.reference)) && (
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
          {other && <span>The sources of this row, or the settings it was read under, have changed since.</span>}
          {again}
        </div>
      )}
    </section>
  );
}

function Compared({ compare }) {
  const missing = unreadText(compare.unread);
  return (
    <>
      {compare.kind === "novel" ? <Novel compare={compare} /> : <Comic map={compare.map} />}
      {missing && <p className="break-words text-[11px] text-muted-foreground" title={compare.unread.map((u) => `${u.label || u.site}: ${u.message}`).join("\n")}>{missing}</p>}
    </>
  );
}

function Comic({ map }) {
  const model = useMemo(() => coverageModel(map), [map]);
  // A site that numbers its chapters differently (lowMatch) would show as full of gaps that are none.
  const [sites, apart] = useMemo(() => {
    const all = model ? model.sites.filter((s) => !s.empty) : [];
    return [all.filter((s) => !s.lowMatch && (s.ch > 0 || s.locked.size > 0)), all.filter((s) => s.lowMatch)];
  }, [model]);
  if (!sites.length) return null;
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs font-medium">Chapters <CoverageHeadline model={model} /></div>
      <CoverageSummary model={model} sites={sites} />
      <CoverageGrid model={model} sites={sites} />
      {apart.length > 0 && (
        <p className="mt-2 break-words text-[11px] text-muted-foreground">
          Numbered differently, so not lined up: {apart.map((s) => `${s.site} (${s.main.toLocaleString("en-US")} chapters)`).join(", ")}
        </p>
      )}
      <ReferenceCredit notes={map.reference} />
    </div>
  );
}

function Novel({ compare }) {
  const scales = useMemo(() => novelScales(compare), [compare]);
  const references = useMemo(() => novelReferences(compare, scales), [compare, scales]);
  const chapters = scales.filter((s) => s.kind === "chapters");
  const apart = chapters.length > 1;
  const anyLocked = scales.some((s) => s.strips.some((x) => x.site.locked.size > 0));
  return (
    <>
      {scales.map((s, i) => (
        <div key={i} className="space-y-2">
          <h4 className="text-xs font-medium">
            {s.kind === "volumes" ? "Volumes" : "Chapters"}
            {apart && s.kind === "chapters" && <span className="font-normal text-muted-foreground"> · group {chapters.indexOf(s) + 1} of {chapters.length}</span>}
          </h4>
          {s.strips.map((x) => <Strip key={`${x.name} ${x.url}`} strip={x} scale={s} />)}
          <References strips={references.onScale[i]} model={s.model} />
          {s.byBook && <ByBook label={s.model.axis.find((l) => l.includes(":"))} one={s.kind === "volumes" ? "volume" : "chapter"} />}
        </div>
      ))}
      {apart && <p className="text-[11px] text-muted-foreground">The groups count their chapters differently, and their chapter names don't say how, so they can't be compared with each other.</p>}
      {scales.length > 0 && (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-muted-foreground" aria-hidden="true">
          <Key mark="bg-primary/60">has it</Key>
          <Key mark="border bg-muted">missing</Key>
          {anyLocked && <Key mark={LOCKED_CELL}>locked</Key>}
        </p>
      )}
      <References own={references.own} silent={references.silent} />
      {/* Once for the panel: References is drawn under every scale. */}
      <ReferenceCredit notes={compare.references} />
    </>
  );
}

// "2:5 means book 2, chapter 5". A scale by book may begin with labels of no book ("1", "2", "2:1").
function ByBook({ label, one }) {
  if (!label) return null;
  const [book, number] = label.split(":");
  return <p className="text-[10px] text-muted-foreground">{label} means book {book}, {one} {number}.</p>;
}

// What the databases list: on a scale (strips), as lists of their own, and in words why one
// shows nothing. novelReferences has the shapes.
function References({ strips = [], own = [], silent = [], model }) {
  if (!strips.length && !own.length && !silent.length) return null;
  return (
    <div role="group" aria-label="References, for comparison only" className="space-y-1.5 border-l-2 border-dashed pl-2.5">
      <p className="text-[10px] text-muted-foreground">For comparison only, not a source to download from</p>
      {strips.map((x) => (
        <div key={x.name} className="space-y-0.5">
          <Named name={x.name}>{x.count}</Named>
          <CoverageStrip model={model} site={x.site} label={x.label} className="opacity-60" />
          <Notes notes={x.notes} />
        </div>
      ))}
      {own.map((x) => (
        <div key={x.name} className="space-y-0.5">
          <Named name={x.name}>{x.text}</Named>
          <Notes notes={x.notes} />
        </div>
      ))}
      <Notes notes={silent} />
    </div>
  );
}

function Named({ name, children }) {
  return (
    <p className="flex flex-wrap items-baseline gap-x-2 text-[11px]">
      <span className="min-w-0 break-words font-medium">{name}</span>
      <span className="min-w-0 break-words tabular-nums text-muted-foreground">{children}</span>
    </p>
  );
}

function Notes({ notes }) {
  if (!notes.length) return null;
  return (
    <p className="flex flex-wrap gap-x-2 text-[10px] text-muted-foreground">
      {notes.map((n) => <span key={n.text} title={n.title} className={cn(n.title && "underline decoration-dotted underline-offset-2")}>{n.text}</span>)}
    </p>
  );
}

function Key({ mark, children }) {
  return <span className="inline-flex items-center gap-1"><span className={cn("inline-block h-2 w-3 rounded-[2px]", mark)} />{children}</span>;
}

function Strip({ strip, scale }) {
  const { site, name, ai, notes } = strip;
  const { labels, more } = gapLabels(scale.model, site, 6);
  const of = scale.model.chapterNums.length;
  return (
    <div className="space-y-0.5">
      <div className="flex flex-wrap items-baseline gap-x-2 text-[11px]">
        <span className="min-w-0 break-words font-medium">{name}</span>
        {ai && <Badge variant="secondary" className="text-[9px]">AI</Badge>}
        <span className="tabular-nums text-muted-foreground">
          {site.ch === of ? `all ${of.toLocaleString("en-US")}` : `${site.ch.toLocaleString("en-US")} of ${of.toLocaleString("en-US")}`}
          {site.locked.size > 0 && ` · ${site.locked.size.toLocaleString("en-US")} locked`}
        </span>
      </div>
      <CoverageStrip model={scale.model} site={site} label={stripLabel(scale, strip)} />
      {labels.length > 0 && <p className="break-words text-[10px] text-muted-foreground">{strip.unplaced ? "Missing or not placed:" : "Missing"} {labels.join(", ")}{more > 0 && ` and ${more} more gap${more === 1 ? "" : "s"}`}</p>}
      <Notes notes={notes} />
    </div>
  );
}
