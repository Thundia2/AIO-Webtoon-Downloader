"""The title databases, in the order they are asked. A new one is a class here and a line in
_SOURCES.

A source has `name`, `search_bucket`, `related_bucket`, and two methods, each one request:
  search(query) -> [Work], every kind mixed, in the database's order;
  related(work) -> [(label, Work)], its labels put into MangaBaka's words ("source",
                   "adaptation", "side_story"; resolve.py reads only these).
They raise http.Failed. Modules load only when named: a run without AniList never imports it.
"""

from __future__ import annotations

import os
import sys
from importlib import import_module
from typing import Any, List, Optional, Sequence

_SOURCES = {"mangabaka": "MangaBaka", "anilist": "AniList"}
DEFAULT = ("mangabaka", "anilist")


def configured(names: Optional[Sequence[str]] = None) -> List[Any]:
    """The sources to ask. AIO_NAMES_SOURCES wins over `names`: a comma list, "none", or
    "fixture:<file>" (tests). Development sessions leave AniList out with it."""
    env = os.environ.get("AIO_NAMES_SOURCES")
    if env and env.startswith("fixture:"):
        return [import_module(".fixture", __name__).Fixture(env[len("fixture:"):])]
    wanted = [n.strip().lower() for n in env.split(",")] if env else list(DEFAULT if names is None else names)
    out = []
    for name in wanted:
        if name in _SOURCES:
            out.append(getattr(import_module(f".{name}", __name__), _SOURCES[name])())
        elif name not in ("", "none"):
            print(f"[names] unknown source ignored: {name}", file=sys.stderr)
    return out
