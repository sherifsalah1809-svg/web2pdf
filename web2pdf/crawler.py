"""BFS crawler for a single seed site, following internal links only."""
from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable, List, Optional, Set

import requests
from bs4 import BeautifulSoup

from .config import CrawlConfig
from .urlutils import RobotsCache, is_internal, normalize_url

logger = logging.getLogger("web2pdf.crawler")


@dataclass
class CrawledPage:
    url: str
    final_url: str
    status_code: Optional[int]
    html: Optional[str]
    depth: int
    content_type: Optional[str] = None
    fetched_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.html is not None


class Crawler:
    """Crawls a single site starting from `seed_url`, breadth-first,
    following only internal links, up to `config.max_depth` /
    `config.max_pages`.
    """

    def __init__(self, seed_url: str, config: CrawlConfig):
        self.seed_url = normalize_url(seed_url)
        self.config = config
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": config.user_agent})
        self.robots = RobotsCache(config.user_agent, timeout=config.timeout)
        self._include_re = config.compiled_include()
        self._exclude_re = config.compiled_exclude()

    def _url_allowed_by_filters(self, url: str) -> bool:
        if self._exclude_re and self._exclude_re.search(url):
            return False
        if self._include_re and not self._include_re.search(url):
            return False
        return True

    @staticmethod
    def _decode_body(resp: "requests.Response", content_type: str) -> str:
        """Decodes the response body to text, correcting for a common
        pitfall: when a server sends `Content-Type: text/html` with no
        `charset` parameter, requests falls back to ISO-8859-1 per the old
        HTTP default (RFC 2616), which mangles any UTF-8 page (mojibake like
        em-dashes turning into "â"). We prefer, in order: an explicit
        charset in the header, a <meta charset> sniffed by BeautifulSoup's
        encoding detector, then chardet's best guess, then UTF-8.
        """
        raw = resp.content
        has_explicit_charset = "charset=" in content_type.lower()
        if has_explicit_charset and resp.encoding:
            try:
                return raw.decode(resp.encoding, errors="replace")
            except (LookupError, UnicodeDecodeError):
                pass
        try:
            from bs4 import UnicodeDammit
            dammit = UnicodeDammit(raw, is_html=True)
            if dammit.unicode_markup is not None:
                return dammit.unicode_markup
        except Exception:
            pass
        guess = resp.apparent_encoding or "utf-8"
        try:
            return raw.decode(guess, errors="replace")
        except (LookupError, UnicodeDecodeError):
            return raw.decode("utf-8", errors="replace")

    def _fetch(self, url: str) -> CrawledPage:
        attempt = 0
        last_error = None
        while attempt <= self.config.retries:
            try:
                resp = self.session.get(url, timeout=self.config.timeout, allow_redirects=True)
                content_type = resp.headers.get("Content-Type", "")
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.config.retries:
                    attempt += 1
                    time.sleep(min(2 ** attempt, 8))
                    continue
                if "text/html" not in content_type and resp.status_code == 200:
                    return CrawledPage(
                        url=url, final_url=resp.url, status_code=resp.status_code,
                        html=None, depth=-1, content_type=content_type,
                        error=f"skipped: non-HTML content-type ({content_type or 'unknown'})",
                    )
                if resp.status_code >= 400:
                    return CrawledPage(
                        url=url, final_url=resp.url, status_code=resp.status_code,
                        html=None, depth=-1, content_type=content_type,
                        error=f"HTTP {resp.status_code}",
                    )
                html_text = self._decode_body(resp, content_type)
                return CrawledPage(
                    url=url, final_url=resp.url, status_code=resp.status_code,
                    html=html_text, depth=-1, content_type=content_type,
                )
            except requests.RequestException as exc:
                last_error = str(exc)
                attempt += 1
                time.sleep(min(2 ** attempt, 8))
        return CrawledPage(url=url, final_url=url, status_code=None, html=None, depth=-1,
                            error=f"request failed: {last_error}")

    def _extract_links(self, html: str, page_url: str) -> List[str]:
        soup = BeautifulSoup(html, "lxml")
        links: List[str] = []
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
                continue
            try:
                abs_url = normalize_url(href, base=page_url)
            except Exception:
                continue
            links.append(abs_url)
        return links

    def crawl(self, on_page: Optional[Callable[[CrawledPage], None]] = None) -> List[CrawledPage]:
        """Runs the BFS crawl and returns every page visited (including
        failures, so callers can report them). `on_page` is called after
        each fetch for live progress reporting.
        """
        visited: Set[str] = set()
        queue: deque = deque([(self.seed_url, 0)])
        pages: List[CrawledPage] = []

        while queue and len(pages) < self.config.max_pages:
            url, depth = queue.popleft()
            if url in visited:
                continue
            visited.add(url)

            if self.config.respect_robots and not self.robots.allowed(url):
                page = CrawledPage(url=url, final_url=url, status_code=None, html=None,
                                    depth=depth, error="skipped: disallowed by robots.txt")
                pages.append(page)
                if on_page:
                    on_page(page)
                continue

            page = self._fetch(url)
            page.depth = depth
            pages.append(page)
            if on_page:
                on_page(page)

            if page.ok and depth < self.config.max_depth:
                for link in self._extract_links(page.html, page.final_url or url):
                    if link in visited:
                        continue
                    if not is_internal(link, self.seed_url, self.config.include_subdomains):
                        continue
                    if not self._url_allowed_by_filters(link):
                        continue
                    queue.append((link, depth + 1))

            if queue:
                time.sleep(self.config.delay_seconds)

        return pages

    def crawl_with_link_map(self):
        """Like `crawl()`, but also returns a dict of url -> [internal links
        found on that page], used for the per-page link appendix in the PDF.
        """
        link_map: dict = {}
        original_extract = self._extract_links

        def tracking_extract(html: str, page_url: str) -> List[str]:
            links = original_extract(html, page_url)
            internal = sorted(set(
                l for l in links
                if is_internal(l, self.seed_url, self.config.include_subdomains)
            ))
            link_map[page_url] = internal
            return links

        self._extract_links = tracking_extract  # type: ignore[method-assign]
        try:
            pages = self.crawl()
        finally:
            self._extract_links = original_extract  # type: ignore[method-assign]
        return pages, link_map
