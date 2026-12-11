"""Web2PDF — browser-based web application.

A small Flask app that wraps the web2pdf crawling/extraction/PDF pipeline
behind a REST API and a single-page browser UI:

  - POST /api/jobs            submit a new crawl+export job (one or more
                                seed URLs, crawl options)
  - GET  /api/jobs/<id>        poll job status: per-site progress, logs,
                                word/page counts, and (once finished) the
                                list of downloadable output files
  - GET  /api/jobs/<id>/files/<name>   download a generated PDF / summary.json
  - GET  /                    the browser UI (templates/index.html)

Run with:
    python webapp/app.py
then open http://127.0.0.1:5000 in a browser.

Each job runs in a background thread so the UI can poll progress without
blocking; job state lives in memory (JobStore) and output files live on
disk under webapp/jobs/<job_id>/.
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional

from flask import Flask, jsonify, request, send_from_directory, abort

# Make the sibling `web2pdf` package importable when running this file
# directly (python webapp/app.py) without installing the project.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web2pdf.batch import BatchRunner  # noqa: E402
from web2pdf.config import CrawlConfig, ExtractConfig, JobConfig, PdfConfig, SiteJob  # noqa: E402

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
JOBS_DIR = os.path.join(BASE_DIR, "jobs")
os.makedirs(JOBS_DIR, exist_ok=True)

MAX_SITES_PER_JOB = 10
MAX_PAGES_CAP = 200
MAX_DEPTH_CAP = 5

app = Flask(__name__, static_folder="static", template_folder="templates")


# ---------------------------------------------------------------------------
# In-memory job store
# ---------------------------------------------------------------------------

@dataclass
class SiteProgress:
    url: str
    name: str
    status: str = "queued"  # queued | running | ok | failed
    pages_crawled: int = 0
    pages_failed: int = 0
    words_extracted: int = 0
    pdf: Optional[str] = None
    errors: List[str] = field(default_factory=list)


@dataclass
class Job:
    id: str
    created_at: str
    status: str = "queued"  # queued | running | done | error
    sites: List[SiteProgress] = field(default_factory=list)
    log: List[str] = field(default_factory=list)
    output_dir: str = ""
    files: List[str] = field(default_factory=list)
    error: Optional[str] = None
    combine: bool = False

    def to_public_dict(self) -> dict:
        d = asdict(self)
        d.pop("output_dir", None)
        # Keep the log bounded in API responses; the full log is still kept
        # server-side.
        d["log"] = self.log[-200:]
        return d


class JobStore:
    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: Dict[str, Job] = {}

    def create(self, combine: bool) -> Job:
        job_id = uuid.uuid4().hex[:12]
        job = Job(id=job_id, created_at=datetime.now(timezone.utc).isoformat(), combine=combine)
        with self._lock:
            self._jobs[job_id] = job
        return job

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def mutate(self, job_id: str, fn) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                fn(job)


store = JobStore()


# ---------------------------------------------------------------------------
# Request validation helpers
# ---------------------------------------------------------------------------

_URL_RE = re.compile(r"^https?://", re.IGNORECASE)


def _validate_and_build_job_config(payload: dict) -> JobConfig:
    raw_sites = payload.get("sites") or []
    if not isinstance(raw_sites, list) or not raw_sites:
        raise ValueError("Provide at least one site (a seed URL).")
    if len(raw_sites) > MAX_SITES_PER_JOB:
        raise ValueError(f"Too many sites in one job (max {MAX_SITES_PER_JOB}).")

    crawl_opts = payload.get("crawl") or {}
    max_depth = int(crawl_opts.get("max_depth", 2))
    max_pages = int(crawl_opts.get("max_pages", 30))
    delay = float(crawl_opts.get("delay_seconds", 0.5))
    include_subdomains = bool(crawl_opts.get("include_subdomains", False))
    respect_robots = bool(crawl_opts.get("respect_robots", True))
    include_regex = (crawl_opts.get("url_include_regex") or "").strip() or None
    exclude_regex = (crawl_opts.get("url_exclude_regex") or "").strip() or None

    if not (0 <= max_depth <= MAX_DEPTH_CAP):
        raise ValueError(f"max_depth must be between 0 and {MAX_DEPTH_CAP}.")
    if not (1 <= max_pages <= MAX_PAGES_CAP):
        raise ValueError(f"max_pages must be between 1 and {MAX_PAGES_CAP}.")
    if not (0.0 <= delay <= 10.0):
        raise ValueError("delay_seconds must be between 0 and 10.")
    for pattern in (include_regex, exclude_regex):
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"Invalid regex {pattern!r}: {exc}")

    base_crawl = CrawlConfig(
        max_depth=max_depth, max_pages=max_pages, delay_seconds=delay,
        include_subdomains=include_subdomains, respect_robots=respect_robots,
        url_include_regex=include_regex, url_exclude_regex=exclude_regex,
    )

    sites: List[SiteJob] = []
    for raw in raw_sites:
        url = (raw.get("url") or "").strip()
        if not url:
            raise ValueError("Every site needs a URL.")
        if not _URL_RE.match(url):
            raise ValueError(f"URL must start with http:// or https://: {url!r}")
        name = (raw.get("name") or "").strip() or None
        sites.append(SiteJob(url=url, name=name))

    pdf_cfg = PdfConfig(combine_sites_into_one_pdf=bool(payload.get("combine", False)))
    return JobConfig(sites=sites, crawl=base_crawl, extract=ExtractConfig(), pdf=pdf_cfg)


# ---------------------------------------------------------------------------
# Background job execution
# ---------------------------------------------------------------------------

def _run_job(job_id: str, job_config: JobConfig) -> None:
    def set_status(status: str) -> None:
        store.mutate(job_id, lambda j: setattr(j, "status", status))

    set_status("running")
    store.mutate(job_id, lambda j: j.sites.extend(
        SiteProgress(url=s.url, name=s.name or s.url, status="queued")
        for s in job_config.sites
    ))

    def progress(site_url: str, message: str) -> None:
        def apply(j: Job) -> None:
            j.log.append(f"[{site_url}] {message}")
            for sp in j.sites:
                if sp.url == site_url and sp.status == "queued":
                    sp.status = "running"
        store.mutate(job_id, apply)

    output_dir = os.path.join(JOBS_DIR, job_id)
    job_config.output_dir = output_dir
    store.mutate(job_id, lambda j: setattr(j, "output_dir", output_dir))

    try:
        runner = BatchRunner(job_config, progress=progress)
        summary = runner.run()
    except Exception as exc:  # defensive: surface any unexpected failure to the UI
        store.mutate(job_id, lambda j: (setattr(j, "status", "error"), setattr(j, "error", str(exc))))
        return

    def finalize(j: Job) -> None:
        by_url = {s.url: s for s in summary.sites}
        for sp in j.sites:
            result = by_url.get(sp.url)
            if result is None:
                continue
            sp.status = result.status
            sp.pages_crawled = result.pages_crawled
            sp.pages_failed = result.pages_failed
            sp.words_extracted = result.words_extracted
            sp.pdf = result.pdf
            sp.errors = result.errors
        try:
            j.files = sorted(
                f for f in os.listdir(output_dir)
                if f.endswith(".pdf") or f == "summary.json"
            )
        except FileNotFoundError:
            j.files = []
        j.status = "done"

    store.mutate(job_id, finalize)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/")
def index():
    from flask import render_template
    return render_template("index.html")


@app.post("/api/jobs")
def create_job():
    payload = request.get_json(silent=True) or {}
    try:
        job_config = _validate_and_build_job_config(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    job = store.create(combine=job_config.pdf.combine_sites_into_one_pdf)
    thread = threading.Thread(target=_run_job, args=(job.id, job_config), daemon=True)
    thread.start()
    return jsonify({"job_id": job.id}), 202


@app.get("/api/jobs/<job_id>")
def get_job(job_id: str):
    job = store.get(job_id)
    if job is None:
        abort(404)
    return jsonify(job.to_public_dict())


@app.get("/api/jobs/<job_id>/files/<path:filename>")
def download_job_file(job_id: str, filename: str):
    job = store.get(job_id)
    if job is None:
        abort(404)
    directory = os.path.join(JOBS_DIR, job_id)
    # send_from_directory safely rejects path traversal (".." etc.) on its own.
    if filename not in job.files:
        abort(404)
    return send_from_directory(directory, filename, as_attachment=True)


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "time": datetime.now(timezone.utc).isoformat()})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"Web2PDF web app running: http://127.0.0.1:{port}")
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
