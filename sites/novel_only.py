"""The handler of a site that has novels and no comics, one per such row of
novels/sources/registry.py (built in sites/__init__.py).

It refuses every link as a comic without a request, which makes aio-dl.py main() ask
`novel_source`. It must not define `search`: that alone would put the site into the
comic search and the multi-source fallback (sites/__init__.py
iter_search_capable_handlers).
"""
from __future__ import annotations

from novels.sources.registry import Site, site_of

from .base import BaseSiteHandler, NovelNotSupportedError
from .hardening import configure_throttling


class NovelOnlySiteHandler(BaseSiteHandler):
    def __init__(self, site: Site) -> None:
        super().__init__()
        self._site = site
        self.name, self.display_name = site.name, site.label
        self.domains = tuple(h for host in site.hosts for h in (host, f"www.{host}"))
        # One address for a handler of many blogs: only the Referer of pictures, which Google's hosts ignore.
        self.base_url = f"https://{'www.blogger.com' if site.blogs else site.hosts[0]}"

    def matches(self, url: str) -> bool:
        return site_of(url) is self._site  # not by substring: other sites' names contain these

    def configure_session(self, scraper, args) -> None:
        scraper.headers.setdefault("Referer", f"{self.base_url}/")
        # A pause between requests only. Repeating is make_request's: the long waits of
        # this function's own retries would outlast a search.
        # The ends of hosts: with its dot, so that no other site's name fits.
        blogs = (f".{self._site.blogs}.com",) if self._site.blogs else ()
        configure_throttling(scraper, domains=(*self._site.hosts, *blogs), gaps={"default": 1.0, "image": 0.3}, jitter=0.3, max_retries=1,
                             per_host=bool(blogs))

    def fetch_comic_context(self, url, scraper, make_request):
        raise NovelNotSupportedError("This link")

    def novel_source(self):
        return self._site.source()
