"""Gets sites past their checks BESIDE a running search, then searches them again.

A site that answers a search with a browser check is offered here. A worker earns
a pass for it (sites/cf_pass.py obtain(quiet=True): a hidden browser, or the pass
another job just saved) and calls the asker's `again`, which repeats that site's
search. The search itself never waits: it shows what it has, and the caller
(aio_search_cli.run_search_mode) goes on reading this feed and adds what arrives.

Knows nothing of comics, novels or results; the askers are
  * sites/search_orchestrator.py search_all (kind "comic"; grep check_feed), and
  * aio_search_cli.py _NovelSearch (kind "novel").
One site can be offered by both: the pass is earned once (obtain locks per host
and re-reads the store).

A site's life: queued -> passing -> searching -> found -> comparing -> gone. "found"
means `again` brought hits nobody has taken yet; the taker rates and merges them
("comparing"), then calls finish(). Every other ending goes straight to gone. The
states of the sites still in work are the Search tab's indicator (SearchTab.jsx
CheckProgress), so a new state needs its word in lib/searchUpdates.js STATE_WORDS.

"person": no hidden pass got through, but a person may pass the check with the app's
"Pass the check" button (cf_pass.person_may_pass), whose window is ANOTHER process
(aio-dl.py --pass-checks). The feed then only watches the pass store (look), and a new
pass puts the site back in the queue. Only for a caller that listens (`person`): the
Search tab's streamed search.

"paused" (kind "paused"): no check at all. The search left the site out because it did not
answer the last times, and the user may have it asked after all (wait_for_click). It is
"found" once its pause is gone; the taker asks it.

A link that shows a check has the kind "link" (aio_search_cli.py _past_its_check).
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import cf_pass, cf_state

QUEUED, PASSING, SEARCHING, FOUND, COMPARING = "queued", "passing", "searching", "found", "comparing"
PERSON, PAUSED = "person", "paused"
_ORDER = (QUEUED, PASSING, SEARCHING, FOUND, COMPARING, PERSON, PAUSED)
LISTENING = (PERSON, PAUSED)  # nothing is done until the user does something. Twin: aio_core/search.py _record

# How often the store is looked at for a pass a person may have earned (one stat).
LOOK_EVERY_S = 1.0

Key = Tuple[str, str]  # (kind, site name)


class CheckFeed:
    """Thread-safe. `hold`: whether hits that arrive after the results were grouped
    wait for the next update, which rates them; False for a caller that makes no
    updates (--auto-pick) and takes them unrated at the end instead. `person`: keep
    sites that wait for a person (module header)."""

    def __init__(self, on_status: Optional[Callable[[str], None]] = None, hold: bool = True,
                 person: bool = False) -> None:
        self.hold = hold
        self.person = person
        # Set by search_all: group and rate everything again, with what came in
        # since. The caller calls finish("comic") once it has shown that.
        self.regroup: Optional[Callable[[], list]] = None
        self._status = on_status or (lambda _msg: None)
        self._cond = threading.Condition()
        self._sites: Dict[Key, dict] = {}  # still in work
        self._offered: set = set()
        self._passes: Dict[Key, "cf_pass.Pass"] = {}  # the new passes of finished sites, for refuse()
        self._queue: List[Key] = []
        self._workers = 0
        self._version = 0
        self._seen = 0
        self._closed = False
        self._looked = False

    def offer(self, kind: str, site: str, label: str, pages: Sequence[str],
              again: Callable[[str], bool], gave_up: Optional[Callable[[], None]] = None,
              quiet: bool = True) -> bool:
        """`site` answered with a check on `pages` (its addresses, best first).
        `again(page)` runs on a worker thread once a pass for that page is saved:
        search the site again, keep the hits, say whether there were any. `gave_up()`
        runs instead when no pass was earned: the browser may have seen another reason
        than the check (cf_state). A site is taken once per kind: what a second check
        means is again()'s to report. quiet=False: straight to a person (a site whose
        own browser has just failed to clear the same check)."""
        key = (kind, site)
        with self._cond:
            if self._closed or key in self._offered or not pages:
                return False
            entry = {"site": site, "label": label, "state": QUEUED, "pages": list(pages), "again": again,
                     "gave_up": gave_up, "pass": None, "by_person": False}
            if not quiet:
                page = self._page_for_person(entry)
                if page is None:
                    return False
                entry.update(state=PERSON, pages=[page])
            self._offered.add(key)
            self._sites[key] = entry
            if quiet:
                self._enqueue(key)
            self._changed()
        return True

    def wait_for_click(self, kind: str, site: str, label: str, over: Callable[[], bool]) -> None:
        """Nothing stands before `site`; it is asked once over() says that the user wants it."""
        key = (kind, site)
        with self._cond:
            if self.person and not self._closed and key not in self._offered:
                self._offered.add(key)
                self._sites[key] = {"site": site, "label": label, "state": PAUSED, "pages": [], "over": over, "pass": None}
                self._changed()

    def _enqueue(self, key: Key) -> None:
        self._queue.append(key)
        if self._workers < cf_pass.QUIET_TABS:
            self._workers += 1
            threading.Thread(target=self._work, name="check-feed", daemon=True).start()

    def _page_for_person(self, entry: dict) -> Optional[str]:
        """The page to show a person, if one can help. Once per site: one that refuses
        the pass a person earned is not shown to them again."""
        if not self.person or entry["by_person"]:
            return None
        return next((p for p in entry["pages"] if cf_pass.person_may_pass(p)), None)

    def look(self) -> bool:
        """Has a person passed a check since, or ended a pause? Those sites are searched again; one that
        nobody can pass any more is let go. True when something changed."""
        changed = False
        with self._cond:
            if self._closed:
                return False
            for key, entry in list(self._sites.items()):
                if entry["state"] == PAUSED and entry["over"]():
                    entry["state"] = FOUND
                    changed = True
                if entry["state"] != PERSON:
                    continue
                if cf_pass.stored(entry["pages"][0]) is not None:
                    entry.update(state=QUEUED, by_person=True)
                    self._enqueue(key)
                elif not cf_pass.person_may_pass(entry["pages"][0]):
                    del self._sites[key]
                else:
                    continue
                changed = True
            if changed:
                self._looked = True
                self._changed()
        return changed

    def looked(self) -> bool:
        """Did look() change something since this was last asked? It is called from more
        than one place (aio_search_cli.py on_change, while an update runs)."""
        with self._cond:
            was, self._looked = self._looked, False
        return was

    def drop(self, waiting_for_person: bool) -> None:
        """Stop working on the sites that wait for the user, or on all the others
        that have brought nothing yet."""
        with self._cond:
            for key, entry in list(self._sites.items()):
                if (entry["state"] in LISTENING) if waiting_for_person else entry["state"] in (QUEUED, PASSING, SEARCHING):
                    del self._sites[key]
                    if key in self._queue:
                        self._queue.remove(key)
            self._changed()

    def pages_for_person(self) -> List[str]:
        with self._cond:
            return [e["pages"][0] for e in self._sites.values() if e["state"] == PERSON]

    def sites(self) -> List[dict]:
        """[{site, label, state}] still in work, one entry per site (the state
        furthest behind when it is asked for comics and novels)."""
        out: Dict[str, dict] = {}
        with self._cond:
            for entry in self._sites.values():
                row = {k: entry[k] for k in ("site", "label", "state")}
                had = out.get(entry["site"])
                if had is None or _ORDER.index(row["state"]) < _ORDER.index(had["state"]):
                    out[entry["site"]] = row
        return list(out.values())

    def take(self, kind: str) -> List[str]:
        """The sites of this kind with hits nobody has taken; now "comparing"."""
        with self._cond:
            keys = [k for k, e in self._sites.items() if k[0] == kind and e["state"] == FOUND]
            for k in keys:
                self._sites[k]["state"] = COMPARING
            if keys:
                self._changed()
        return [site for _kind, site in keys]

    def found(self, kind: str) -> bool:
        with self._cond:
            return any(k[0] == kind and e["state"] == FOUND for k, e in self._sites.items())

    def finish(self, kind: str) -> None:
        """What take() gave is in the results."""
        with self._cond:
            for k in [k for k, e in self._sites.items() if k[0] == kind and e["state"] == COMPARING]:
                entry = self._sites.pop(k)
                if entry["pass"] is not None:
                    self._passes[k] = entry["pass"]
                self._changed()

    def refuse(self, kind: str, site: str) -> None:
        """A finished site showed its check again all the same (a kind whose `again` only asks
        later): its new pass is worth nothing. Also after close(), and any number of times: a site
        can answer long after the search stopped waiting for it."""
        with self._cond:
            p = self._passes.get((kind, site))
            if p is None or not cf_state.pending_check(*p.hosts):  # another host's check
                return
            del self._passes[kind, site]
        self._refused(p)

    @staticmethod
    def _refused(p: "cf_pass.Pass") -> None:
        # Nobody else can tell that this pass was new: the session took it from the
        # store. Without this every search earns it, or asks for it, again.
        p.fresh = True
        cf_pass.note_refused(p, "the site does not accept its pass from this app")

    def wait(self, timeout: float) -> bool:
        """Until something changed since the last call, at most `timeout` seconds."""
        with self._cond:
            changed = self._cond.wait_for(lambda: self._version != self._seen, timeout)
            self._seen = self._version
            return changed

    def earning(self) -> bool:
        """Is any site not yet found or given up?"""
        with self._cond:
            return any(e["state"] in (QUEUED, PASSING, SEARCHING) for e in self._sites.values())

    def close(self) -> None:
        """Take nothing more and start nothing more. A pass in progress is the
        solver's to end (cf_pass._stop_solver at exit)."""
        with self._cond:
            self._closed = True
            self._queue.clear()

    # -- the workers --

    def _changed(self) -> None:
        self._version += 1
        self._cond.notify_all()

    def _set(self, key: Key, state: Optional[str]) -> None:
        with self._cond:
            if state is None:
                self._sites.pop(key, None)
            elif key in self._sites:
                self._sites[key]["state"] = state
            self._changed()

    def _work(self) -> None:
        while True:
            with self._cond:
                if not self._queue:
                    self._workers -= 1
                    return
                key = self._queue.pop(0)
                entry = self._sites[key]
            state = None
            try:
                state = self._one(key, entry)
            except Exception as exc:  # noqa: BLE001 - one site must not end the others
                self._status(f"[!] {entry['site']}: could not be searched again: {type(exc).__name__}: {exc}")
            self._set(key, state)

    def _one(self, key: Key, entry: dict) -> Optional[str]:
        """The state the site is in afterwards; None: gone."""
        self._set(key, PASSING)
        for page in entry["pages"]:
            p = cf_pass.obtain(page, quiet=True)
            if p is not None:
                new = p.fresh or entry["by_person"]
                entry["pass"] = p if new else None
                self._set(key, SEARCHING)
                # The pass is in every session born from here on.
                with cf_pass.no_quiet_pass():
                    found = bool(entry["again"](page))
                if not found and new and cf_state.pending_check(page):
                    self._refused(p)
                return FOUND if found else None
            why = cf_pass.last_failure(page)
            self._status(f"[!] {entry['site']}: the check on {page.split('/')[2]} was not passed ({why})")
            if cf_pass.needs_person(page):
                break  # its other addresses run the same check
        if entry["gave_up"] is not None:
            entry["gave_up"]()
        # A check still, and not what a browser may have met in its place.
        page = self._page_for_person(entry)
        if page is None or not cf_state.pending_check(page):
            return None
        self._status(f"[*] {entry['site']}: a person can pass its check")
        with self._cond:
            entry["pages"] = [page]
        return PERSON


def for_search(on_status: Optional[Callable[[str], None]] = None, hold: bool = True,
               person: bool = False) -> Optional[CheckFeed]:
    """A feed when this install can earn passes itself, else None (search_all then
    leaves checked sites out, as it says)."""
    return CheckFeed(on_status, hold, person) if cf_pass.can_earn_quietly() else None


def drain(feed: CheckFeed, on_change: Callable[[bool], Any], limit_s: float, gather_s: float = 3.0,
          person_s: float = 0.0) -> None:
    """Read `feed` until no site is left in work, or `limit_s` of waiting has passed
    (the time on_change takes does not count). What is found by then is handed over.
    on_change(found) is called after every change; found: there are hits to take,
    and either nothing else is on its way or the first has waited gather_s (sites
    that finish close together make one update, not several).

    Sites that wait for a person have a limit of their own, person_s since the last
    pass one of them got; it does not end while a window for one is open."""
    now = time.monotonic()
    end, listen_end = now + limit_s, now + person_s
    first: Optional[float] = None
    while True:
        now = time.monotonic()
        feed.look()
        if feed.looked():
            end, listen_end = max(end, now + limit_s), now + person_s
        rows = feed.sites()
        listening = any(r["state"] in LISTENING for r in rows)
        if listening and now >= listen_end:
            if any(cf_pass.being_passed(page) for page in feed.pages_for_person()):
                listen_end = now + 5.0
            else:
                feed.drop(waiting_for_person=True)
                continue
        if now >= end:
            if not listening:
                break
            if feed.earning():
                feed.drop(waiting_for_person=False)
                continue
        if not rows:
            return
        found = any(r["state"] == FOUND for r in rows)
        if not found:
            first = None
        elif first is None:
            first = time.monotonic()
        ready = found and (not feed.earning() or time.monotonic() - first >= gather_s)
        t0 = time.monotonic()
        on_change(ready)
        took = time.monotonic() - t0
        end, listen_end = end + took, listen_end + took
        if ready:
            first = None
            continue
        idle = LOOK_EVERY_S if listening else max(0.0, end - time.monotonic())
        feed.wait(min(idle, gather_s if found else 30.0))
    if any(r["state"] == FOUND for r in feed.sites()):
        on_change(True)
