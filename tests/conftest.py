"""Shared pytest fixtures + sys.path bootstrap.

Adds the project root to sys.path so `from sites.chapter_merger import ...`
works when running pytest from the project root. We can't rely on the
package being installed via pip — the project ships as a single-file
script (`aio-dl.py`) plus the `sites/` package in-place.
"""

from __future__ import annotations

import os
import sys

import pytest

# Project root = parent of this tests/ directory.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

pytest.register_assert_rewrite("tests.novel_site_contract")  # not a test_*.py, so its asserts would explain nothing

# No test may launch a browser. Every mangafire.to API read runs inside a
# Chromium page (sites/mangafire_vrf.py), so ANY test that calls a MangaFire
# handler method would otherwise boot a real browser and hit the network —
# silently passing on a dev machine and failing in CI, where no browser binary
# is installed. Tests that need reads to succeed fake the browser worker
# (`mangafire_vrf._call`: tests/test_mangafire_vrf.py's `reader` fixture,
# tests/test_mangafire_volumes.py) or the single-read entry point
# (`mangafire_vrf.api_get`: the MangaFire cases in tests/test_komikku_metadata.py).
os.environ["AIO_MANGAFIRE_NO_SIGNER"] = "1"

# No test may ask a title database (works/), not even one that runs the engine as a process.
os.environ["AIO_NAMES_SOURCES"] = "none"
# Same rule for the check-pass browser (sites/cf_pass.py), and a pass store of the
# tests' own: the real one is the user's, read by every session the tests build
# (sites/http_session.py loads it at session birth). Set before any `sites`
# import, because http_session reads the store's folder for its User-Agent at
# import. tests/test_cf_pass.py removes the no-browser switch where it fakes the
# browser.
import tempfile as _tempfile

_CF_PASS_DIR = _tempfile.mkdtemp(prefix="aio-test-cf-pass-")
os.environ["AIO_CF_PASS_STORE"] = os.path.join(_CF_PASS_DIR, "cf-passes.json")
os.environ["AIO_CF_PASS_NO_BROWSER"] = "1"


@pytest.fixture(autouse=True)
def _no_interactive_solve_leak():
    """Every test starts with the Cloudflare-solve permission off, as a fresh
    desktop process does. aio-dl.py main() grants it for the rest of its context
    with no undo (sites/crawlee_utils.allow_interactive_solving_for_this_run),
    which is safe in the shipped hosts (every engine job is its own process, on
    desktop and Android) but leaked across tests here: after any in-process
    main() test, tests/test_mangafire_vrf.py's background-op and permission
    tests read the grant and failed only in a full-suite run. reset() restores
    the value from before the test, whatever the test set after it."""
    from sites.crawlee_utils import _INTERACTIVE_SOLVE
    token = _INTERACTIVE_SOLVE.set(False)
    try:
        yield
    finally:
        _INTERACTIVE_SOLVE.reset(token)


@pytest.fixture(autouse=True)
def _no_site_check_leak():
    """Every test starts with no Cloudflare check on record. sites/cf_state.py is
    process-wide, which is per job in the app; here a check recorded by one
    test made a later in-process --list-chapters report it."""
    from sites import cf_state
    cf_state.reset()
    yield
    cf_state.reset()


@pytest.fixture(scope="session", autouse=True)
def _no_real_novel_caches(tmp_path_factory):
    """What novel searches and title look-ups keep on disk is the user's: which sites are left out
    (novels/pauses.py), the lists of the known blogs (novels/sources/blogspot_live.py PATH), and
    works/store.py's answers and request times. A test's made-up answers must not get in there.

    Once for the whole run and never undone. Per test, a thread that a test leaves behind would see the
    real paths for the moment between two tests, and wrote there. A test's own monkeypatch goes back
    to these."""
    from novels import pauses
    from novels.sources import blogspot_live
    from works import http, store

    def closed(method, url, **kw):
        raise AssertionError(f"a test asked {url}")
    base = tmp_path_factory.getbasetemp()
    http.send = closed
    store.cache_root = lambda: str(base / "names_cache")
    blogspot_live.PATH = str(base / "novel_blogs" / "none.json")
    pauses._path = lambda: str(base / "novel_pauses.json")


@pytest.fixture(autouse=True)
def _no_novel_pauses(_no_real_novel_caches):
    """Every test starts with no novel site left out."""
    from novels import pauses
    try:
        os.remove(pauses._path())
    except OSError:
        pass


@pytest.fixture(autouse=True)
def _no_check_pass_leak():
    """Every test starts with an empty pass store and cf_pass's per-process state
    reset: quiet passes off (aio-dl.py main() turns them on for the rest of the
    process, like the interactive grant above), no failure memo."""
    from sites import cf_pass

    def _clear():
        cf_pass.reset_for_tests()
        try:
            os.remove(cf_pass.store_path())
        except OSError:
            pass

    _clear()
    yield
    _clear()
