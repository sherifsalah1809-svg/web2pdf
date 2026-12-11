# Web2PDF

Crawl one or more websites and render their accessible content into clean,
searchable, well-formatted PDF documents — with multi-URL batch export.

See **SPEC.md** for the full application specification (requirements,
architecture, data model, error handling).

## Install

```bash
pip install -r requirements.txt
# or, for a `web2pdf` console command:
pip install -e .
```

WeasyPrint (the PDF renderer) is pure-Python-installable via pip on this
project's tested environment; on some OSes it additionally needs system
packages for Pango/Cairo/GDK-Pixbuf (see the WeasyPrint docs) — if `pip
install weasyprint` succeeds and `python -c "import weasyprint"` doesn't
error, you're set.

## Run the web application (recommended)

Web2PDF ships as a browser app: a small Flask server with a one-page UI for
entering seed URLs, watching the crawl progress live, and downloading the
resulting PDF(s).

```bash
pip install -r requirements.txt
python webapp/app.py
```

Then open **http://127.0.0.1:5000** in a browser. From there you can:

- Add one or more seed URLs (with an optional label each) — batch export is
  just adding more rows.
- Set crawl depth, page limit, delay, subdomain inclusion, robots.txt
  handling, and include/exclude regex filters.
- Optionally combine every site into a single PDF instead of one per site.
- Watch per-site status (queued → running → ok/failed), page/word counts,
  and a live crawl log while the job runs.
- Download the generated PDF(s) and `summary.json` once it's done.

This is a local app: each job runs in a background thread inside the Flask
process, and output files are written under `webapp/jobs/<job-id>/` and
served back through the app. It's meant to be run on your own machine (or
an internal server you control) — there's no auth layer, so don't expose
port 5000 to the open internet as-is.

### Deploying it to a public URL

The repo includes a `Dockerfile` and `render.yaml` for deploying to
[Render](https://render.com) (or any Docker-based host — Fly.io, Railway,
a VPS, etc.):

1. On Render: **New +** → **Blueprint**, pick this repo. Render reads
   `render.yaml` and builds the `Dockerfile` automatically (free plan).
2. The container installs WeasyPrint's native dependencies (Pango, Cairo,
   GDK-Pixbuf) explicitly, since a plain Python buildpack won't have them.
3. It runs under `gunicorn` with **one worker** (`--workers 1`, multiple
   `--threads`) — job state lives in an in-memory store inside the
   process, so more than one worker would split jobs across stores that
   can't see each other. Fine for personal/small-team use; swap in Redis
   or a DB-backed job store first if you need to scale past one worker.
4. There's still no login on the API/UI — if the deployed URL is public,
   anyone with the link can submit crawl jobs. Add auth (e.g. a reverse
   proxy with basic auth, or an `X-API-Key` check in `webapp/app.py`)
   before sharing the link widely.

### REST API

The UI is a thin client over a small JSON API, usable directly (e.g. from
scripts or another frontend):

| Method & path | Purpose |
|---|---|
| `POST /api/jobs` | Submit a job: `{"sites":[{"url":"...","name":"..."}], "combine": false, "crawl": {"max_depth":2, "max_pages":30, ...}}` → `{"job_id": "..."}` |
| `GET /api/jobs/<id>` | Poll status: per-site progress, log tail, and (when `status` is `"done"`) the list of output `files` |
| `GET /api/jobs/<id>/files/<name>` | Download a generated PDF or `summary.json` |
| `GET /api/health` | Liveness check |

## Command-line interface

The same crawling/extraction/PDF pipeline is also available as a CLI —
handy for scripting or scheduled batch jobs without a browser.

```bash
# Single site, 2 levels of internal links, up to 50 pages
python -m web2pdf.cli --url https://example.com --max-depth 2 --max-pages 50 \
  --output-dir ./out

# Several sites in one run (batch export), one PDF per site
python -m web2pdf.cli \
  --url https://example.com \
  --url https://docs.example.org \
  --output-dir ./out

# Same, but everything combined into a single PDF
python -m web2pdf.cli --url https://example.com --url https://example.org --combine --output-dir ./out

# Config-file driven batch job (see jobs.example.yaml)
python -m web2pdf.cli --config jobs.example.yaml --output-dir ./out
```

Output: `out/<site-slug>.pdf` (or `out/combined.pdf`) plus `out/summary.json`
with per-site page counts, word counts, and any errors.

## Run the test suite

```bash
pip install pytest
python -m pytest tests/ -v
```

`tests/test_local.py` spins up the bundled `demo_site/` (a tiny 3-page
fictional company site with headings, lists, a table, a blockquote, an
image, and a broken internal link) on a local HTTP server and exercises the
full pipeline: URL normalization → crawling → extraction → PDF rendering —
no network access required.

## Project layout

```
web2pdf/
├── SPEC.md               # Full specification
├── README.md              # This file
├── requirements.txt / pyproject.toml
├── jobs.example.yaml       # Example batch-config job file (CLI)
├── demo_site/           # 3-page sample site used by the test suite
├── tests/test_local.py    # End-to-end + unit tests (pytest)
├── web2pdf/                 # Core library (crawl → extract → PDF)
│   ├── config.py          # CrawlConfig / ExtractConfig / PdfConfig / JobConfig
│   ├── urlutils.py          # Normalization, same-domain checks, robots.txt
│   ├── crawler.py            # BFS crawler, internal-link-only, robots-aware
│   ├── extractor.py            # Accessible structured content extraction
│   ├── pdf_builder.py            # WeasyPrint-based PDF rendering (TOC, cover, footers)
│   ├── batch.py          # Multi-site orchestration + summary.json
│   └── cli.py            # `web2pdf` command-line entry point
└── webapp/                  # Browser web application (built on the library above)
    ├── app.py              # Flask server: job store, REST API, background jobs
    ├── templates/index.html
    ├── static/style.css, static/app.js
    └── jobs/                 # Per-job output (created at runtime; gitignored)
```

## Notes & limitations

- No JavaScript execution: sites that render their content purely
  client-side (SPAs with no server-rendered HTML) will extract little or
  nothing. See SPEC.md §9 for a headless-browser extension path.
- Crawling is restricted to the seed URL's own domain (optionally including
  subdomains via `--include-subdomains`); it never follows external links.
- `robots.txt` is respected by default; pass `--no-robots` to disable that
  (use responsibly, on sites you're authorized to crawl).
