"""URL normalization, same-domain checks, and robots.txt handling."""
from __future__ import annotations

import urllib.robotparser as robotparser
from typing import Dict, Optional
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse, parse_qsl, urlencode


def normalize_url(url: str, base: Optional[str] = None) -> str:
    """Resolve relative URLs and normalize for de-duplication.

    - Resolves against `base` if given.
    - Strips fragments (#...).
    - Strips a trailing slash from the path (except root "/").
    - Sorts query parameters so equivalent URLs dedupe.
    - Lower-cases scheme and host.
    """
    if base:
        url = urljoin(base, url)
    url, _frag = urldefrag(url)
    parsed = urlparse(url)

    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()

    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")

    query_pairs = sorted(parse_qsl(parsed.query, keep_blank_values=True))
    query = urlencode(query_pairs)

    return urlunparse((scheme, netloc, path, parsed.params, query, ""))


def registrable_domain(netloc: str) -> str:
    """Best-effort "registrable domain" without an external PSL dependency.

    Takes the last two labels (example.com from www.example.com), which is
    correct for the overwhelming majority of real-world domains. Sites on
    multi-part public suffixes (e.g. co.uk) will be treated as slightly
    broader than strictly correct — acceptable for a same-site crawl filter.
    """
    host = netloc.split(":")[0]
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    return ".".join(parts[-2:])


def is_internal(url: str, seed_url: str, include_subdomains: bool) -> bool:
    """Is `url` on the same site as `seed_url`?"""
    target = urlparse(url)
    seed = urlparse(seed_url)
    if target.scheme not in ("http", "https"):
        return False
    if include_subdomains:
        return registrable_domain(target.netloc) == registrable_domain(seed.netloc)
    return target.netloc.lower() == seed.netloc.lower()


def site_slug(url: str) -> str:
    """Filesystem-safe slug for a site, used as the output PDF filename stem."""
    parsed = urlparse(url)
    host = parsed.netloc.replace(":", "_")
    path = parsed.path.strip("/").replace("/", "-")
    slug = host if not path else f"{host}-{path}"
    safe = "".join(c if (c.isalnum() or c in "-_.") else "-" for c in slug)
    while "--" in safe:
        safe = safe.replace("--", "-")
    return safe.strip("-") or "site"


class RobotsCache:
    """Caches one urllib.robotparser.RobotFileParser per domain."""

    def __init__(self, user_agent: str, timeout: float = 10.0):
        self.user_agent = user_agent
        self.timeout = timeout
        self._cache: Dict[str, robotparser.RobotFileParser] = {}

    def _get(self, url: str) -> robotparser.RobotFileParser:
        parsed = urlparse(url)
        key = f"{parsed.scheme}://{parsed.netloc}"
        if key not in self._cache:
            rp = robotparser.RobotFileParser()
            rp.set_url(urljoin(key, "/robots.txt"))
            try:
                rp.read()
            except Exception:
                # If robots.txt can't be fetched/parsed, default to allow —
                # matches common crawler behavior (absence != disallow).
                rp.parse([])
            self._cache[key] = rp
        return self._cache[key]

    def allowed(self, url: str) -> bool:
        try:
            return self._get(url).can_fetch(self.user_agent, url)
        except Exception:
            return True
