// ============================================================
// useChecks — the state of the "Pass the check" window (lib/checks.js), shared by every
// component that offers the button: SearchTab, UpdatesCenter, the series page and the
// novel dialogs. One store for the app instead of props through all of them; it
// subscribes on first use and stays, so a pass made while another tab is open counts.
// Depends on window.electronAPI.getChecksState / onChecksProgress (aio_core/contract.py).
// ============================================================

import { useSyncExternalStore } from "react";
import { NO_CHECKS, newerChecks } from "@/lib/checks";

let state = NO_CHECKS;
let started = false;
const listeners = new Set();

function take(next) {
  const newer = newerChecks(state, next);
  if (newer === state) return;
  state = newer;
  for (const fn of [...listeners]) fn();
}

const read = () => Promise.resolve(window.electronAPI?.getChecksState?.()).then(take).catch(() => {});

function subscribe(fn) {
  listeners.add(fn);
  if (!started && window.electronAPI?.onChecksProgress) {
    started = true;
    window.electronAPI.onChecksProgress(take);
    window.electronAPI.onResync?.(read); // Android: events were dropped in the background
    read();
  }
  return () => listeners.delete(fn);
}

export const useChecks = () => useSyncExternalStore(subscribe, () => state);
