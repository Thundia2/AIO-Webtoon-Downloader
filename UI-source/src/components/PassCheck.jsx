// ============================================================
// The "Pass the check" button for sites that want a person to prove they are one.
//
// A click opens ONE browser window with a tab per site (Android: the app's check window,
// one site after another): aio_core/checks.py. While it is open this shows that, with a
// way to close it, and the button only for sites that are not in it; afterwards what went
// wrong, with the button again.
//
// pages: what to open, from the engine (lib/checks.js header). onPassed: called once when
// the user passes one of them while this is on screen, for a view that has to ask again
// itself (the series page, novels). The search and the updates panel need none: the core
// goes on by itself.
// ============================================================

import React, { useEffect, useRef, useState } from "react";
import { Loader2, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/primitives";
import { useChecks } from "@/hooks/useChecks";
import { checksOf, passedAt } from "@/lib/checks";
import { cn } from "@/lib/utils";

export default function PassCheck({ pages, onPassed, className }) {
  const checks = useChecks();
  const [error, setError] = useState(null);
  const { open, failed, rest } = checksOf(checks, pages);

  const at = passedAt(checks, pages);
  const seen = useRef(at);
  const notify = useRef(onPassed);
  notify.current = onPassed;
  useEffect(() => {
    if (at <= seen.current) return;
    seen.current = at;
    notify.current?.();
  }, [at]);

  const start = async () => {
    setError(null);
    try {
      await window.electronAPI.passChecks(rest);
    } catch (e) {
      setError(e?.message || String(e));
    }
  };

  const waiting = open.length > 0 && (
      <div className="flex flex-wrap items-center gap-2 text-xs" aria-live="polite">
        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-primary" />
        <span className="min-w-0">
          {open.every((s) => s.state === "waiting")
            ? "Opening the window…"
            : `Waiting for you in the check window: ${open.map((s) => s.host).join(", ")}`}
        </span>
        <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs"
          title="Closes the check window"
          onClick={() => window.electronAPI.cancelChecks(open.map((s) => s.page)).catch(() => {})}>
          Cancel
        </Button>
      </div>
  );
  return (
    <div className={cn("space-y-1", className)}>
      {waiting}
      {rest.length > 0 && <Button type="button" variant="outline" size="sm" className="h-7 gap-1.5 text-xs" onClick={start}
        title="Opens the site in a browser window, where you pass its check. The pass is kept for later searches, update checks and downloads.">
        <ShieldCheck className="h-3.5 w-3.5" />
        {rest.length > 1 ? `Pass ${rest.length} checks` : waiting ? "Pass another check" : "Pass the check"}
      </Button>}
      {(error || failed.length > 0) && (
        <p className="text-[11px] text-muted-foreground" aria-live="polite">
          {error || failed.map((s) => `${s.host}: ${s.why || "the check was not passed"}`).join(" · ")}
        </p>
      )}
    </div>
  );
}
