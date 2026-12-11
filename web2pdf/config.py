"""Configuration dataclasses for Web2PDF."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class CrawlConfig:
    """Controls how a single seed site is crawled."""

    max_depth: int = 2
    max_pages: int = 50
    include_subdomains: bool = False
    delay_seconds: float = 0.5
    max_concurrency: int = 4
    respect_robots: bool = True
    user_agent: str = "Web2PDF/1.0 (+https://sherifsalah.com/web2pdf; accessible-archiver)"
    timeout: float = 15.0
    retries: int = 2
    url_include_regex: Optional[str] = None
    url_exclude_regex: Optional[str] = None

    def compiled_include(self) -> Optional[re.Pattern]:
        return re.compile(self.url_include_regex) if self.url_include_regex else None

    def compiled_exclude(self) -> Optional[re.Pattern]:
        return re.compile(self.url_exclude_regex) if self.url_exclude_regex else None


@dataclass
class ExtractConfig:
    """Controls content extraction behavior."""

    min_confidence_words: int = 40
    """Below this extracted word count, fall back to whole-body extraction."""
    include_images: bool = True
    include_tables: bool = True
    include_code_blocks: bool = True


@dataclass
class PdfConfig:
    """Controls PDF rendering."""

    page_size: str = "A4"
    include_toc: bool = True
    include_link_appendix: bool = True
    include_cover_page: bool = True
    combine_sites_into_one_pdf: bool = False
    base_font_size_pt: int = 11


@dataclass
class SiteJob:
    """One seed site to crawl + render."""

    url: str
    name: Optional[str] = None
    crawl: Optional[CrawlConfig] = None  # per-site override; falls back to job default


@dataclass
class JobConfig:
    """Top-level batch job: many sites, shared defaults."""

    sites: List[SiteJob] = field(default_factory=list)
    crawl: CrawlConfig = field(default_factory=CrawlConfig)
    extract: ExtractConfig = field(default_factory=ExtractConfig)
    pdf: PdfConfig = field(default_factory=PdfConfig)
    output_dir: str = "./out"

    def crawl_config_for(self, site: SiteJob) -> CrawlConfig:
        return site.crawl if site.crawl is not None else self.crawl
