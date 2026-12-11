# Web2PDF — Application Specification

**Author:** Sherif Salah
**Version:** 1.0.0
**Date:** 2026-12-11

## 1. Purpose

Web2PDF is a command-line application that converts one or more websites into
clean, readable, accessible PDF documents. Given one or more seed URLs, it:

1. Crawls each seed site, following **internal links** up to a configurable
   depth/page budget.
2. Extracts the **main, accessible textual content** of every page it
   visits (headings, paragraphs, lists, tables, image alt text, link text),
   discarding navigation chrome, ads, and boilerplate.
3. Renders the extracted content into a single, well-formatted **PDF per
   site** (or one combined PDF), complete with a table of contents, page
   headers/footers, and source-URL attribution.
4. Supports **batch export**: many seed URLs/sites processed in one run,
   each producing its own output file, with a JSON summary report.

## 2. Non-goals

- Not a visual "print the page as it renders" tool (no screenshots /
  headless-browser rendering of CSS layouts) — it targets *readable content*,
  not pixel-perfect visual fidelity.
- Does not execute JavaScript. Sites that render content purely client-side
  will need a headless-browser front end (noted as a future extension in
  §9).
- Does not bypass paywalls, logins, robots.txt disallow rules, or CAPTCHAs.

## 3. Functional requirements

| ID | Requirement |
|----|-------------|
| FR1 | Accept one or more seed URLs (CLI args, `--urls-file`, or YAML/JSON config). |
| FR2 | Crawl internal links only (same registrable domain by default; optional subdomain inclusion). |
| FR3 | Respect `max_depth`, `max_pages`, `same_path_prefix`, and URL include/exclude regex filters. |
| FR4 | Respect `robots.txt` (toggle-able) and a configurable polite crawl delay + concurrency limit. |
| FR5 | De-duplicate URLs (normalize: strip fragments, trailing slash, sort query params, respect `rel=canonical`). |
| FR6 | Extract the main content region of each page using readability-style heuristics, falling back to full-body text if extraction confidence is low. |
| FR7 | Preserve document structure: heading levels (h1–h6), paragraphs, ordered/unordered lists, tables, blockquotes, code blocks, and image alt text. |
| FR8 | Preserve accessibility semantics: `alt` text rendered as `[Image: ...]` captions, ARIA `aria-label`/`role=heading` honored, logical reading order (DOM order) over visual/CSS order. |
| FR9 | Record every internal link found on a page (link map) and append a "Links found on this page" section, useful for audit/accessibility review. |
| FR10 | Generate one PDF per seed site: cover page, table of contents (linked), one section per crawled page, page headers with site name, footers with page number + source URL. |
| FR11 | Batch mode: process N seed sites in one invocation; write `<slug>.pdf` per site into an output directory, plus `summary.json` (pages crawled, words extracted, errors, timing). |
| FR12 | Configurable output: single combined PDF for all sites, or one PDF per site (default). |
| FR13 | Graceful error handling: network failures, non-HTML content, and extraction failures are logged per-URL and do not abort the whole run. |
| FR14 | CLI progress output (pages crawled / queued / failed) and a non-zero exit code if any seed site failed entirely. |

## 4. Non-functional requirements

- **Politeness**: default 1 concurrent request per domain, configurable delay (default 0.5s), custom User-Agent string identifying the tool.
- **Resilience**: retries with backoff on transient HTTP errors (429/5xx); timeouts on every network call.
- **Portability**: pure-Python dependency set that installs with `pip install -r requirements.txt` (no browser binaries required for the core text pipeline).
- **Accessibility of the *output***: PDF text is real selectable/searchable text (not rasterized images), with a tagged logical structure (headings, TOC) wherever the renderer supports it.
- **Determinism**: given the same HTML inputs, output is byte-stable aside from timestamps.

## 5. Architecture

```
web2pdf/
├── config.py        # dataclasses: CrawlConfig, ExtractConfig, PdfConfig, JobConfig
├── urlutils.py       # URL normalization, same-domain checks, robots.txt cache
├── crawler.py         # Crawler: BFS crawl of a single seed site -> list[CrawledPage]
├── extractor.py       # ContentExtractor: HTML -> structured Document (blocks)
├── pdf_builder.py      # PdfBuilder: list[Document] -> single PDF (site report)
├── batch.py       # BatchRunner: orchestrates multiple seed sites, writes summary.json
├── cli.py        # argparse CLI entry point ("web2pdf")
└── __init__.py
```

### 5.1 Data flow

```
seed URLs ──▶ Crawler (per site)
                 │  BFS queue, robots.txt, de-dup, same-domain filter
                 ▼
          list[CrawledPage{url, html, status, depth, fetched_at}]
                 │
                 ▼
         ContentExtractor (per page)
                 │  readability heuristic → structured Document
                 │  {title, blocks:[Heading|Paragraph|List|Table|Image|Code], links:[...]}
                 ▼
          list[Document]
                 │
                 ▼
            PdfBuilder (per site)
                 │  Jinja-free HTML template → WeasyPrint → PDF bytes
                 ▼
            <site-slug>.pdf
```

### 5.2 Key classes

- `CrawlConfig(max_depth, max_pages, include_subdomains, delay_seconds,
  max_concurrency, respect_robots, user_agent, timeout, url_include_regex,
  url_exclude_regex)`
- `CrawledPage(url, final_url, status_code, html, depth, content_type,
  fetched_at, error)`
- `Document(url, title, lang, blocks, internal_links, word_count,
  extraction_method, extraction_confidence)`
- `Block` variants: `Heading(level, text)`, `Paragraph(text)`,
  `ListBlock(ordered, items)`, `Table(headers, rows)`, `Image(alt, src)`,
  `CodeBlock(text)`, `Quote(text)`.
- `PdfConfig(page_size, include_toc, include_link_appendix,
  combine_sites_into_one_pdf, cover_page)`

## 6. CLI

```
web2pdf \
  --url https://example.com \
  --url https://example.org/docs \
  --max-depth 2 --max-pages 50 \
  --output-dir ./out \
  --delay 0.5 --concurrency 4 \
  --combine            # optional: one PDF for all sites instead of one-per-site
  --no-robots          # optional: ignore robots.txt (off by default)
  --include "/blog/.*"  --exclude "/tag/.*"
```

Or via a batch config file:

```
web2pdf --config jobs.yaml --output-dir ./out
```

```yaml
# jobs.yaml
crawl:
  max_depth: 2
  max_pages: 40
  delay_seconds: 0.5
sites:
  - url: https://example.com
    name: "Example Site"
  - url: https://docs.example.org
    name: "Example Docs"
    max_depth: 3
```

## 7. Output

- `out/<slug>.pdf` — one per site (default), or `out/combined.pdf` with `--combine`.
- `out/summary.json`:
  ```json
  {
    "generated_at": "2026-12-11T12:00:00Z",
    "sites": [
      {"url": "https://example.com", "pages_crawled": 12, "pages_failed": 0,
       "words_extracted": 8342, "pdf": "example-com.pdf", "duration_s": 4.2}
    ]
  }
  ```
- Each PDF contains: cover page (site name, URL, generation date, page count),
  linked table of contents, one section per page (H1 = page title, footer =
  source URL + page number), and an appendix of internal links discovered.

## 8. Error handling matrix

| Condition | Behavior |
|---|---|
| DNS/connection failure | Logged, page marked failed, crawl continues |
| HTTP 4xx/5xx | Logged with status code; 429/5xx retried with backoff, then marked failed |
| Non-HTML content-type | Skipped, logged as "skipped: non-HTML" |
| robots.txt disallow | Skipped, logged as "skipped: robots" |
| Extraction confidence very low | Falls back to whole-`<body>` text extraction; flagged in Document |
| Zero pages successfully crawled for a site | Site PDF not generated; recorded as failed in summary.json; exit code 1 |

## 9. Future extensions (out of scope for v1)

- Headless-browser crawling (Playwright) for JS-rendered SPAs.
- PDF/A output for long-term archival compliance.
- Incremental/resumable crawls with a local cache (ETag/Last-Modified).
- Sitemap.xml ingestion as an alternative seed source.
