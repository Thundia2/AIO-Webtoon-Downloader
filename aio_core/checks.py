"""The "Pass the check" button: one browser window (a tab per site) in which the user
passes the browser checks that searches and update checks could not get past.

The window is one engine op, `aio-dl.py --pass-checks <page>...` (sites/cf_pass.py
ask_person); on Android the app shows its own check window, one site after another.
It prints a record {page, passed, why} as each site ends. A pass is saved on disk for
every later job, so nothing has to be handed on here. Who acts on one:
  * a search that still listens finds it in the store by itself (sites/check_feed.py
    look); one that ended is offered as "Search again" (components/PassCheck.jsx);
  * blocked rows of the last update sweep are checked again: on_passed ->
    updates.py check_passed;
  * the series page and the novel dialogs repeat their own check (PassCheck.jsx onPassed).

State, whole on every `checks.progress` event and for core.checks.state:
  {epoch, seq, sites: [{host, page, state, why, at}]}
  state: waiting (for an engine place) | open (in the window) | passed | failed; at: ms.
epoch names this core process: after a core restart the window is gone, and a state
with a new epoch replaces the old one whatever its seq (hooks/useChecks.js).

Which checks get a button is not decided here: they carry a `page` when a pass can help
(sites/cf_pass.py page_for_person).

Read by: aio_core/service.py. Depends on: engine.py. Tests: tests/test_aio_core_checks.py.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from .engine import Engine, Op, failure_text

LANE = "checks"
# Only ends a window that hangs: each site has its own limit (cf_pass BUTTON_WAIT_S,
# 10 min, after waiting as long for another job's window), and Android shows them one
# after another.
SITE_TIMEOUT_MS = 21 * 60_000


def host_of(url: Any) -> str:
    """The host a pass is for: twin of sites/cf_state.py _host and lib/checks.js hostOf.
    "" for anything but an http(s) address."""
    try:
        parts = urlsplit(url) if isinstance(url, str) else None
        host = (parts.hostname or "").lower() if parts and parts.scheme in ("http", "https") else ""
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


class Checks:
    def __init__(self, engine: Engine, notify: Callable[[str, Any], None],
                 now_ms: Callable[[], int] = lambda: int(time.time() * 1000)):
        self._engine = engine
        self._notify = notify
        self._now = now_ms
        self._lock = threading.RLock()  # calls, the engine's callbacks
        self._epoch = uuid.uuid4().hex
        self._seq = 0
        self._sites: dict[str, dict] = {}  # host -> its entry
        self._ops: dict[str, dict] = {}  # live op -> {page: host}
        self.on_passed: list[Callable[[str], None]] = []  # (host), on the engine's thread: be quick

    def methods(self) -> dict[str, Callable[[dict], Any]]:
        return {"core.checks.pass": self._pass, "core.checks.cancel": self._cancel,
                "core.checks.state": lambda p: self.snapshot()}

    def snapshot(self) -> dict:
        with self._lock:
            return {"epoch": self._epoch, "seq": self._seq, "sites": [dict(s) for s in self._sites.values()]}

    def adopted(self, _host_session: str) -> None:
        """The host (re)connected: say what this core knows, which after a restart is nothing."""
        self._emit()

    def _emit(self) -> None:
        with self._lock:
            self._seq += 1
            self._notify("checks.progress", self.snapshot())

    def _pass(self, p: dict) -> dict:
        """Open the window for these pages. A site whose check is already open is not
        opened twice; two pages of one site are one check."""
        pages = p.get("pages")
        by_host: dict[str, str] = {}
        for u in pages if isinstance(pages, list) else []:
            by_host.setdefault(host_of(u), u)
        by_host.pop("", None)
        if not by_host:
            raise ValueError("pages must be a list of http(s) addresses")
        with self._lock:
            new = {h: by_host[h] for h in by_host
                   if self._sites.get(h, {}).get("state") not in ("waiting", "open")}
            if not new:
                return {"ok": True, "opened": 0}
            op = Op(op_id=self._engine.new_id("checks"), lane=LANE, kind="checks", owner=LANE,
                    argv=["--pass-checks", *new.values()], stream=True, timeout_ms=SITE_TIMEOUT_MS * len(new))
            self._ops[op.op_id] = {page: host for host, page in new.items()}
            for host, page in new.items():
                self._set(host, "waiting", page=page)
            op.on_start = lambda: self._started(op.op_id)
            op.on_record = lambda record: self._record(op.op_id, record)
            op.on_done = lambda reply: self._done(op.op_id, reply)
            self._emit()
        self._engine.submit(op)
        return {"ok": True, "opened": len(new)}

    def _set(self, host: str, state: str, why: str = "", page: Optional[str] = None) -> None:
        self._sites[host] = {"host": host, "page": page or self._sites[host]["page"], "state": state,
                             "why": why, "at": self._now()}

    def _started(self, op_id: str) -> None:
        with self._lock:
            for host in self._ops[op_id].values():
                self._set(host, "open")
            self._emit()

    def _record(self, op_id: str, record: dict) -> None:
        with self._lock:
            host = self._ops.get(op_id, {}).pop(record.get("page"), None)
            if host is None:
                return
            passed = record.get("passed") is True
            self._set(host, "passed" if passed else "failed", "" if passed else str(record.get("why") or ""))
            self._emit()
        if passed:
            for hook in self.on_passed:
                hook(host)

    def _done(self, op_id: str, reply: dict) -> None:
        """The window is gone: whatever said nothing was not passed."""
        with self._lock:
            left = list((self._ops.pop(op_id, None) or {}).values())
            if not left:
                return
            why = "cancelled" if reply.get("cancelled") else failure_text(reply, "The browser window").splitlines()[-1]
            for host in left:
                self._set(host, "failed", why)
            self._emit()

    def _cancel(self, p: dict) -> dict:
        """Close the windows these pages are in (with the other tabs in them), or all."""
        hosts = {host_of(u) for u in p.get("pages") or []}
        with self._lock:
            ops = [op_id for op_id, sites in self._ops.items() if not hosts or hosts & set(sites.values())]
        for op_id in ops:
            self._engine.cancel(op_id)
        return {"ok": True}
