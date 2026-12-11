"""End-to-end tests against the bundled demo_site/, served locally.

Run with: pytest tests/test_local.py -v
"""
import os
import socket
import sys
import threading
import time
from contextlib import closing
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web2pdf.config import CrawlConfig, ExtractConfig, PdfConfig
from web2pdf.crawler import Crawler
from web2pdf.extractor import ContentExtractor
from web2pdf.pdf_builder import PdfBuilder
from web2pdf.urlutils import is_internal, normalize_url, site_slug

DEMO_SITE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "demo_site")


def _free_port() -> int:
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def demo_server():
    port = _free_port()

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=DEMO_SITE_DIR, **kwargs)

        def log_message(self, fmt, *args):
            pass  # keep test output quiet

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.2)
    base_url = f"http://127.0.0.1:{port}/"
    yield base_url
    server.shutdown()


# --------------------------------------------------------------------------
# urlutils
# --------------------------------------------------------------------------

def test_normalize_url_strips_fragment_and_trailing_slash():
    assert normalize_url("https://Example.com/path/#frag") == "https://example.com/path"


def test_normalize_url_sorts_query_params():
    a = normalize_url("https://example.com/x?b=2&a=1")
    b = normalize_url("https://example.com/x?a=1&b=2")
    assert a == b


def test_is_internal_same_domain():
    assert is_internal("https://example.com/a", "https://example.com/", include_subdomains=False)
    assert not is_internal("https://other.com/a", "https://example.com/", include_subdomains=False)


def test_is_internal_subdomains():
    assert is_internal("https://blog.example.com/a", "https://example.com/", include_subdomains=True)
    assert not is_internal("https://blog.example.com/a", "https://example.com/", include_subdomains=False)


def test_site_slug_is_filesystem_safe():
    slug = site_slug("https://example.com/some path?x=1")
    assert all(c.isalnum() or c in "-_." for c in slug)


# --------------------------------------------------------------------------
# crawler
# --------------------------------------------------------------------------

def test_crawler_finds_all_internal_pages(demo_server):
    cfg = CrawlConfig(max_depth=2, max_pages=20, delay_seconds=0.01, respect_robots=False)
    crawler = Crawler(demo_server, cfg)
    pages = crawler.crawl()

    ok_urls = {p.url for p in pages if p.ok}
    assert any(u.rstrip("/") == demo_server.rstrip("/") for u in ok_urls)
    assert any(u.endswith("products.html") for u in ok_urls)
    assert any(u.endswith("about.html") for u in ok_urls)

    failed = [p for p in pages if not p.ok]
    assert any("careers.html" in p.url and "404" in (p.error or "") for p in failed)


def test_crawler_respects_max_pages(demo_server):
    cfg = CrawlConfig(max_depth=5, max_pages=1, delay_seconds=0.01, respect_robots=False)
    crawler = Crawler(demo_server, cfg)
    pages = crawler.crawl()
    assert len(pages) == 1


def test_crawler_link_map(demo_server):
    cfg = CrawlConfig(max_depth=1, max_pages=20, delay_seconds=0.01, respect_robots=False)
    crawler = Crawler(demo_server, cfg)
    pages, link_map = crawler.crawl_with_link_map()
    home = next(p for p in pages if p.ok and p.url.rstrip("/") == demo_server.rstrip("/"))
    links = link_map.get(home.final_url, [])
    assert any("products.html" in l for l in links)
    assert any("about.html" in l for l in links)


# --------------------------------------------------------------------------
# extractor
# --------------------------------------------------------------------------

def test_extractor_pulls_structured_blocks(demo_server):
    cfg = CrawlConfig(max_depth=0, max_pages=1, respect_robots=False)
    crawler = Crawler(demo_server, cfg)
    pages = crawler.crawl()
    page = pages[0]
    assert page.ok

    extractor = ContentExtractor(ExtractConfig())
    doc = extractor.extract(page.url, page.html)

    assert doc.title  # <title> captured
    assert doc.word_count > 20
    from web2pdf.extractor import Heading, ImageBlock, ListBlock
    assert any(isinstance(b, Heading) for b in doc.blocks)
    assert any(isinstance(b, ListBlock) for b in doc.blocks)
    assert any(isinstance(b, ImageBlock) for b in doc.blocks)
    # Nav/footer chrome must not leak into extracted blocks.
    joined = " ".join(getattr(b, "text", "") for b in doc.blocks if hasattr(b, "text"))
    assert "All rights reserved" not in joined


def test_extractor_handles_table_and_quote(demo_server):
    cfg = CrawlConfig(max_depth=0, max_pages=1, respect_robots=False)
    crawler = Crawler(demo_server + "products.html", cfg)
    pages = crawler.crawl()
    page = pages[0]
    assert page.ok

    doc = ContentExtractor(ExtractConfig()).extract(page.url, page.html)
    from web2pdf.extractor import TableBlock, QuoteBlock
    tables = [b for b in doc.blocks if isinstance(b, TableBlock)]
    quotes = [b for b in doc.blocks if isinstance(b, QuoteBlock)]
    assert tables and tables[0].headers
    assert quotes and "dock-to-stock" in quotes[0].text


# --------------------------------------------------------------------------
# pdf_builder (full pipeline)
# --------------------------------------------------------------------------

def test_full_pipeline_produces_valid_pdf(tmp_path, demo_server):
    cfg = CrawlConfig(max_depth=2, max_pages=20, delay_seconds=0.01, respect_robots=False)
    crawler = Crawler(demo_server, cfg)
    pages, link_map = crawler.crawl_with_link_map()

    extractor = ContentExtractor(ExtractConfig())
    documents = []
    for page in pages:
        if not page.ok:
            continue
        doc = extractor.extract(page.final_url, page.html)
        doc.internal_links = link_map.get(page.final_url, [])
        documents.append(doc)

    assert len(documents) == 3

    out_path = tmp_path / "acme.pdf"
    PdfBuilder(PdfConfig()).build_site_pdf("Acme Robotics", demo_server, documents, str(out_path))

    assert out_path.exists()
    assert out_path.stat().st_size > 5000
    # PDF magic header
    with open(out_path, "rb") as f:
        assert f.read(5) == b"%PDF-"
