"""Answers from a file, for tests that run the whole program (AIO_NAMES_SOURCES=fixture:<file>):
{"search": {query: [work, ...]}, "related": {work id: [[label, work], ...]}, "delay_s": 0,
 "fail": "" | "failed" | "limited"}. A query not in it finds nothing. work: model.py Work's fields."""

from __future__ import annotations

import json
import time
from typing import Any, List, Tuple

from .. import http
from ..model import Work, from_json
from ..rate import Bucket


class Fixture:
    name = "fixture"
    search_bucket = related_bucket = Bucket("fixture", "all", 0.0, 1)

    def __init__(self, path: str) -> None:
        self._path = path

    def _load(self) -> Any:
        with open(self._path, "r", encoding="utf-8") as f:
            d = json.load(f)
        time.sleep(d.get("delay_s") or 0)
        if d.get("fail"):
            raise http.Limited(60) if d["fail"] == "limited" else http.Failed("the fixture says so")
        return d

    def search(self, query: str) -> List[Work]:
        return [_work(w) for w in (self._load().get("search") or {}).get(query) or []]

    def related(self, work: Work) -> List[Tuple[str, Work]]:
        return [(label, _work(w)) for label, w in (self._load().get("related") or {}).get(work.id) or []]


def _work(d: dict) -> Work:
    return from_json({"source": "fixture", **d})
