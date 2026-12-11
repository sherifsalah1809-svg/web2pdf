"""Orchestrates crawling + extraction + PDF generation across one or more
seed sites (batch export), writing a JSON summary report.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Callable, List, Optional

from .config import JobConfig, SiteJob
from .crawler import Crawler
from .extractor import ContentExtractor, Document
from .pdf_builder import PdfBuilder
from .urlutils import site_slug

logger = logging.getLogger("web2pdf.batch")


@dataclass
class SiteResult:
    url: str
    name: str
    pages_crawled: int = 0
    pages_failed: int = 0
    words_extracted: int = 0
    pdf: Optional[str] = None
    duration_s: float = 0.0
    errors: List[str] = field(default_factory=list)
    status: str = "pending"  # pending | ok | failed


@dataclass
class BatchSummary:
    generated_at: str
    sites: List[SiteResult]

    def to_json(self) -> str:
        return json.dumps(
            {"generated_at": self.generated_at, "sites": [asdict(s) for s in self.sites]},
            indent=2,
        )


ProgressCallback = Callable[[str, str], None]  # (site_url, message) -> None


class BatchRunner:
    def __init__(self, job: JobConfig, progress: Optional[ProgressCallback] = None):
        self.job = job
        self.progress = progress or (lambda site, msg: None)

    def _report(self, site_url: str, msg: str) -> None:
        logger.info("[%s] %s", site_url, msg)
        self.progress(site_url, msg)

    def _crawl_and_extract(self, site: SiteJob) -> tuple[List[Document], SiteResult]:
        crawl_cfg = self.job.crawl_config_for(site)
        extractor = ContentExtractor(self.job.extract)
        crawler = Crawler(site.url, crawl_cfg)
        name = site.name or site.url

        result = SiteResult(url=site.url, name=name)
        start = time.monotonic()

        def on_page(page):
            if page.ok:
                self._report(site.url, f"fetched {page.url} (depth {page.depth})")
            else:
                self._report(site.url, f"skipped/failed {page.url}: {page.error}")

        pages, link_map = crawler.crawl_with_link_map()
        for p in pages:
            if p.ok:
                result.pages_crawled += 1
            else:
                result.pages_failed += 1
                result.errors.append(f"{p.url}: {p.error}")

        documents: List[Document] = []
        for page in pages:
            if not page.ok:
                continue
            try:
                doc = extractor.extract(page.final_url or page.url, page.html)
                doc.internal_links = link_map.get(page.final_url or page.url, [])
                documents.append(doc)
                result.words_extracted += doc.word_count
            except Exception as exc:  # defensive: one bad page shouldn't kill the run
                result.pages_failed += 1
                result.errors.append(f"{page.url}: extraction error: {exc}")

        result.duration_s = round(time.monotonic() - start, 2)
        result.status = "ok" if documents else "failed"
        return documents, result

    def run(self) -> BatchSummary:
        os.makedirs(self.job.output_dir, exist_ok=True)
        pdf_builder = PdfBuilder(self.job.pdf)

        all_results: List[SiteResult] = []
        combined_payload: List[tuple] = []  # (name, url, docs) for --combine mode

        for site in self.job.sites:
            self._report(site.url, "starting crawl")
            try:
                documents, result = self._crawl_and_extract(site)
            except Exception as exc:
                result = SiteResult(url=site.url, name=site.name or site.url, status="failed")
                result.errors.append(f"fatal: {exc}")
                all_results.append(result)
                self._report(site.url, f"FAILED: {exc}")
                continue

            if documents:
                if self.job.pdf.combine_sites_into_one_pdf:
                    combined_payload.append((site.name or site.url, site.url, documents))
                else:
                    slug = site_slug(site.url)
                    out_path = os.path.join(self.job.output_dir, f"{slug}.pdf")
                    pdf_builder.build_site_pdf(site.name or site.url, site.url, documents, out_path)
                    result.pdf = os.path.basename(out_path)
                self._report(site.url, f"done: {result.pages_crawled} pages, {result.words_extracted} words")
            else:
                self._report(site.url, "no pages successfully extracted")

            all_results.append(result)

        if self.job.pdf.combine_sites_into_one_pdf and combined_payload:
            out_path = os.path.join(self.job.output_dir, "combined.pdf")
            pdf_builder.build_combined_pdf(combined_payload, out_path)
            for result in all_results:
                if result.status == "ok":
                    result.pdf = "combined.pdf"

        summary = BatchSummary(
            generated_at=datetime.now(timezone.utc).isoformat(),
            sites=all_results,
        )
        with open(os.path.join(self.job.output_dir, "summary.json"), "w", encoding="utf-8") as f:
            f.write(summary.to_json())
        return summary
