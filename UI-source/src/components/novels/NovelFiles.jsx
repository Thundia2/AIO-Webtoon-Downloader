// ============================================================
// How a novel is cut into EPUB files: {group, split, keep} (novels/job.py layout).
// Controlled; used for the app-wide setting (SettingsTab), a new novel
// (NovelDialog) and "Change files" of a saved one (NovelUpdates).
// `rows`: lib/novel.js rowsOf of the novel; absent for the setting, which is for all. Whole
// volumes leave no choice, each is one book. Chapters that lie in volumes are joined by
// volume, or stay single.
// ============================================================

import React from "react";
import { Checkbox, Input, Label, Select } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";
import { filesFor, splitFrom, splitShown } from "@/lib/novel";

const GROUPS = [
  { value: "book", label: "One book that grows", desc: "New chapters are added to the same EPUB." },
  { value: "split", label: "Several books", desc: "A new EPUB starts after a number of chapters or a size." },
  { value: "chapter", label: "One book per chapter", desc: "For readers that show a folder of chapters." },
];

const BY_VOLUME = [
  { value: "volume", label: "One book per volume", desc: "New chapters are added to the EPUB of their volume." },
  GROUPS[2],
];

export default function NovelFiles({ value: given, rows = "chapters", onChange, idPrefix = "novel" }) {
  if (rows === "volumes") {
    return <p className="text-xs text-muted-foreground">One book per volume.</p>;
  }
  const value = filesFor(given, rows);
  const groups = rows === "within" ? BY_VOLUME : GROUPS;
  const split = value.split || ["ch", 100];
  const set = (patch) => {
    const next = { ...value, ...patch };
    onChange({
      group: next.group,
      split: next.group === "split" ? next.split || ["ch", 100] : null,
      keep: next.group !== "chapter" && !!next.keep,
    });
  };
  return (
    <div className="space-y-2">
      <div role="radiogroup" aria-label="Files" className={cn("grid grid-cols-1 gap-2", rows === "within" ? "sm:grid-cols-2" : "sm:grid-cols-3")}>
        {groups.map((g) => {
          const on = value.group === g.value;
          return (
            <button
              key={g.value}
              type="button"
              role="radio"
              aria-checked={on}
              onClick={() => set({ group: g.value })}
              className={cn(
                "rounded-md border p-2.5 text-left transition-colors",
                on ? "border-primary bg-primary/10" : "border-border hover:border-primary/40 hover:bg-accent/40"
              )}
            >
              <span className={cn("block text-xs font-semibold", on && "text-primary")}>{g.label}</span>
              <span className="mt-0.5 block text-[10px] leading-snug text-muted-foreground">{g.desc}</span>
            </button>
          );
        })}
      </div>
      {value.group === "split" && (
        <div className="flex items-center gap-2">
          <Label htmlFor={`${idPrefix}-split`} className="text-xs">New book every</Label>
          <Input
            id={`${idPrefix}-split`}
            type="number"
            min={1}
            value={splitShown(split)}
            onChange={(e) => set({ split: splitFrom(split[0], e.target.value) })}
            className="h-8 w-20 text-xs"
          />
          <Select
            aria-label="Split by"
            value={split[0]}
            onChange={(e) => set({ split: splitFrom(e.target.value, e.target.value === "size" ? 5 : 100) })}
            className="h-8 w-28 text-xs"
          >
            <option value="ch">chapters</option>
            <option value="size">MB</option>
          </Select>
        </div>
      )}
      {value.group !== "chapter" && (
        <div className="flex items-center gap-2">
          <Checkbox id={`${idPrefix}-keep`} checked={!!value.keep} onCheckedChange={(v) => set({ keep: !!v })} />
          <Label htmlFor={`${idPrefix}-keep`} className="cursor-pointer text-xs">Also save every chapter as its own file</Label>
        </div>
      )}
    </div>
  );
}
