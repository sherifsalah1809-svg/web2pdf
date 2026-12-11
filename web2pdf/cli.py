"""Command-line entry point for Web2PDF."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import List, Optional

from .batch import BatchRunner
from .config import CrawlConfig, ExtractConfig, JobConfig, PdfConfig, SiteJob


def _load_yaml_or_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    try:
        import yaml  # optional dependency; only needed for --config
        return yaml.safe_load(text)
    except ImportError:
        return json.loads(text)


def _build_job_from_config_file(path: str, output_dir_override: Optional[str]) -> JobConfig:
    raw = _load_yaml_or_json(path)
    crawl_raw = raw.get("crawl", {})
    base_crawl = CrawlConfig(**crawl_raw)

    sites: List[SiteJob] = []
    for s in raw.get("sites", []):
        site_crawl = None
        if any(k in s for k in CrawlConfig.__dataclass_fields__.keys()):
            overrides = {k: v for k, v in s.items() if k in CrawlConfig.__dataclass_fields__}
            merged = {**base_crawl.__dict__, **overrides}
            site_crawl = CrawlConfig(**merged)
        sites.append(SiteJob(url=s["url"], name=s.get("name"), crawl=site_crawl))

    extract_raw = raw.get("extract", {})
    pdf_raw = raw.get("pdf", {})

    return JobConfig(
        sites=sites,
        crawl=base_crawl,
        extract=ExtractConfig(**extract_raw),
        pdf=PdfConfig(**pdf_raw),
        output_dir=output_dir_override or raw.get("output_dir", "./out"),
    )


def _build_job_from_cli_args(args: argparse.Namespace) -> JobConfig:
    crawl = CrawlConfig(
        max_depth=args.max_depth,
        max_pages=args.max_pages,
        include_subdomains=args.include_subdomains,
        delay_seconds=args.delay,
        max_concurrency=args.concurrency,
        respect_robots=not args.no_robots,
        url_include_regex=args.include,
        url_exclude_regex=args.exclude,
    )
    pdf = PdfConfig(combine_sites_into_one_pdf=args.combine)
    sites = [SiteJob(url=u) for u in args.url]
    return JobConfig(sites=sites, crawl=crawl, extract=ExtractConfig(), pdf=pdf,
                      output_dir=args.output_dir)


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="web2pdf",
        description="Crawl one or more websites and render their accessible "
                    "content into formatted PDF documents.",
    )
    p.add_argument("--url", action="append", default=[],
                    help="Seed URL to crawl (repeatable: --url A --url B).")
    p.add_argument("--config", help="Path to a YAML/JSON batch config file (see SPEC.md).")
    p.add_argument("--output-dir", default="./out", help="Directory to write PDFs + summary.json.")
    p.add_argument("--max-depth", type=int, default=2, help="Max link-following depth from seed URL.")
    p.add_argument("--max-pages", type=int, default=50, help="Max pages to crawl per site.")
    p.add_argument("--delay", type=float, default=0.5, help="Polite delay between requests (seconds).")
    p.add_argument("--concurrency", type=int, default=4, help="Reserved for future concurrent fetching.")
    p.add_argument("--include-subdomains", action="store_true",
                    help="Treat subdomains of the seed domain as internal too.")
    p.add_argument("--no-robots", action="store_true", help="Ignore robots.txt (off by default: robots.txt is respected).")
    p.add_argument("--include", help="Regex: only crawl URLs matching this pattern.")
    p.add_argument("--exclude", help="Regex: never crawl URLs matching this pattern.")
    p.add_argument("--combine", action="store_true",
                    help="Write a single combined.pdf for all sites instead of one PDF per site.")
    p.add_argument("-v", "--verbose", action="store_true", help="Verbose (INFO-level) logging.")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if not args.config and not args.url:
        parser.error("Provide at least one --url, or --config <file>.")

    if args.config:
        job = _build_job_from_config_file(args.config, args.output_dir if args.output_dir != "./out" else None)
    else:
        job = _build_job_from_cli_args(args)

    def progress(site_url: str, message: str) -> None:
        print(f"[{site_url}] {message}")

    runner = BatchRunner(job, progress=progress)
    summary = runner.run()

    print("\n=== Web2PDF summary ===")
    any_failed = False
    for s in summary.sites:
        status_label = "OK" if s.status == "ok" else "FAILED"
        if s.status != "ok":
            any_failed = True
        print(f"  [{status_label}] {s.name}: {s.pages_crawled} pages, "
              f"{s.words_extracted} words -> {s.pdf or '(no PDF)'} ({s.duration_s}s)")
        for err in s.errors[:5]:
            print(f"      ! {err}")
        if len(s.errors) > 5:
            print(f"      ! ...and {len(s.errors) - 5} more errors")
    print(f"\nWrote summary.json and PDFs to: {job.output_dir}")

    return 1 if any_failed else 0


if __name__ == "__main__":
    sys.exit(main())
