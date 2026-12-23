from __future__ import annotations

from requests.adapters import HTTPAdapter

from .mangathemesia import MangaThemesiaSiteHandler


class RizzFablesSiteHandler(MangaThemesiaSiteHandler):
    """Custom MangaThemesia handler that avoids Cloudscraper TLS failures."""

    def __init__(self) -> None:
        super().__init__(
            name="rizzfables",
            display_name="RizzFables",
            base_url="https://rizzfables.com",
            domains=("rizzfables.com", "www.rizzfables.com"),
            use_playwright=False,
        )

    def configure_session(self, scraper, args) -> None:
        """cloudscraper's own TLS adapter cannot reach rizzfables.com, so this
        site's URLs get a plain requests adapter, mounted on the SAME session.

        The session object itself must stay: its hooks record checks
        (sites/cf_state.py) and pass them (sites/cf_pass.py), and its cookies
        carry saved passes. This handler used to swap in a private
        requests.Session's get/post/request, which dropped all three.
        """
        plain = HTTPAdapter()
        for domain in self.domains:
            scraper.mount(f"https://{domain}", plain)
        scraper.headers.update({"Referer": f"{self.base_url}/"})
        scraper.verify = True


__all__ = ["RizzFablesSiteHandler"]
