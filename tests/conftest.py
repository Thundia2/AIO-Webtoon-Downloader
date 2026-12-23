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


@pytest.fixture(autouse=True)
def _no_title_database(tmp_path_factory):
    """The same for a test that builds its own source, and its answers and request times stay out of
    the user's cache. A MonkeyPatch of its own for the reason _no_real_blog_cache gives."""
    from works import http, store

    def closed(method, url, **kw):
        raise AssertionError(f"a test asked {url}")
    root = str(tmp_path_factory.getbasetemp() / "names_cache")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(http, "send", closed)
        patch.setattr(store, "cache_root", lambda: root)
        yield


@pytest.fixture(autouse=True)
def _no_real_blog_cache(tmp_path_factory):
    """A test that searches for novels through main() would put its made-up answers into the
    user's own list of blogs (novels/sources/blogspot_live.py PATH), for a day.

    A MonkeyPatch of its own: the shared one, made here for every test, would be undone only after the
    tests' own fixtures, and those that look whether a test has cleaned up would see its patches."""
    from novels.sources import blogspot_live
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(blogspot_live, "PATH", str(tmp_path_factory.getbasetemp() / "novel_blogs" / "none.json"))
        yield
