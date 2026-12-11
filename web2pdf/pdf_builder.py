"""Renders a list of extracted Documents into a single formatted PDF."""
from __future__ import annotations

import html as html_escape_module
from datetime import datetime, timezone
from typing import List, Optional

from weasyprint import HTML

from .config import PdfConfig
from .extractor import (
    CodeBlock, Document, Heading, ImageBlock, ListBlock, Paragraph,
    QuoteBlock, TableBlock,
)

_AUTHOR_META = "Sherif Salah"


def _esc(text: str) -> str:
    return html_escape_module.escape(text, quote=True)


def _slugify_anchor(text: str, index: int) -> str:
    safe = "".join(c if c.isalnum() else "-" for c in text.lower())
    while "--" in safe:
        safe = safe.replace("--", "-")
    return f"sec-{index}-{safe.strip('-')[:60] or 'section'}"


_CSS = """
@page {
  size: %(page_size)s;
  margin: 2.2cm 2cm 2.4cm 2cm;
  @top-center {
    content: "%(site_name)s";
    font-size: 8pt;
    color: #666;
  }
  @bottom-left {
    content: "%(generated_label)s";
    font-size: 7.5pt;
    color: #999;
  }
  @bottom-right {
    content: "Page " counter(page) " of " counter(pages);
    font-size: 8pt;
    color: #666;
  }
}
@page cover {
  margin: 0;
  @top-center { content: none; }
  @bottom-right { content: none; }
  @bottom-left { content: none; }
}
html { font-size: %(base_font_size)spt; }
body {
  font-family: "DejaVu Sans", "Helvetica Neue", Arial, sans-serif;
  color: #1a1a1a;
  line-height: 1.5;
}
.cover {
  page: cover;
  height: 100vh;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: flex-start;
  padding: 3cm;
  background: linear-gradient(160deg, #0f2541 0%%, #173a63 60%%, #1f4e8c 100%%);
  color: #ffffff;
}
.cover h1 { font-size: 30pt; margin: 0 0 0.3cm 0; }
.cover .subtitle { font-size: 13pt; color: #cfe0f5; margin-bottom: 1.2cm; }
.cover .meta { font-size: 10pt; color: #a9c2e0; line-height: 1.9; }
.cover .meta b { color: #ffffff; }

h1.doc-title { font-size: 19pt; margin: 0 0 0.15cm 0; color: #0f2541; }
.source-url {
  font-size: 8.5pt; color: #5a6b80; word-break: break-all;
  margin-bottom: 0.5cm; border-bottom: 1px solid #e2e8f0; padding-bottom: 0.3cm;
}
.page-section { break-before: page; }
.page-section:first-of-type { break-before: auto; }

h2.block-heading-2 { font-size: 15pt; margin: 0.6cm 0 0.25cm 0; color: #16314f; }
h3.block-heading-3 { font-size: 13pt; margin: 0.5cm 0 0.2cm 0; color: #16314f; }
h4.block-heading-4, h5.block-heading-5, h6.block-heading-6 {
  font-size: 11.5pt; margin: 0.4cm 0 0.15cm 0; color: #16314f;
}
p.block-paragraph { margin: 0 0 0.3cm 0; text-align: justify; orphans: 3; widows: 3; }
blockquote.block-quote {
  margin: 0.3cm 0 0.3cm 0.4cm; padding-left: 0.4cm;
  border-left: 3px solid #9db6d6; color: #334; font-style: italic;
}
pre.block-code {
  background: #f3f5f8; border: 1px solid #e2e8f0; border-radius: 3px;
  padding: 0.3cm; font-family: "DejaVu Sans Mono", monospace; font-size: 8.5pt;
  white-space: pre-wrap; word-wrap: break-word; margin: 0.25cm 0;
}
ul.block-list, ol.block-list { margin: 0.1cm 0 0.3cm 0; padding-left: 0.7cm; }
ul.block-list li, ol.block-list li { margin-bottom: 0.08cm; }
table.block-table {
  width: 100%%; border-collapse: collapse; margin: 0.3cm 0; font-size: 9.5pt;
}
table.block-table th, table.block-table td {
  border: 1px solid #d7dee6; padding: 0.15cm 0.25cm; text-align: left;
}
table.block-table th { background: #eef2f7; }
.image-caption {
  font-size: 9pt; color: #555; background: #f6f8fa; border: 1px dashed #c7d2de;
  padding: 0.2cm 0.3cm; margin: 0.25cm 0; border-radius: 3px;
}
.extraction-note {
  font-size: 8pt; color: #a66a00; background: #fff7e6; border: 1px solid #ffe4a1;
  padding: 0.15cm 0.3cm; border-radius: 3px; margin-bottom: 0.3cm; display: inline-block;
}

.toc { break-after: page; }
.toc h1 { font-size: 18pt; color: #0f2541; margin-bottom: 0.4cm; }
.toc ol { list-style: none; padding: 0; margin: 0; }
.toc li { margin-bottom: 0.2cm; font-size: 10.5pt; }
.toc a { color: #16314f; text-decoration: none; }
.toc .toc-meta { color: #8a98a8; font-size: 8.5pt; }
a { color: #1a5fb4; }

.link-appendix { break-before: page; }
.link-appendix h2 { font-size: 13pt; color: #16314f; }
.link-appendix ul { font-size: 8.5pt; color: #445; padding-left: 0.6cm; word-break: break-all; }
"""


def _render_block(block) -> str:
    if isinstance(block, Heading):
        level = min(max(block.level, 2), 6)  # h1 reserved for page title
        return f'<h{level} class="block-heading-{level}">{_esc(block.text)}</h{level}>'
    if isinstance(block, Paragraph):
        return f'<p class="block-paragraph">{_esc(block.text)}</p>'
    if isinstance(block, ListBlock):
        tag = "ol" if block.ordered else "ul"
        items = "".join(f"<li>{_esc(i)}</li>" for i in block.items)
        return f'<{tag} class="block-list">{items}</{tag}>'
    if isinstance(block, TableBlock):
        head = ""
        if block.headers:
            head = "<thead><tr>" + "".join(f"<th>{_esc(h)}</th>" for h in block.headers) + "</tr></thead>"
        body_rows = "".join(
            "<tr>" + "".join(f"<td>{_esc(c)}</td>" for c in row) + "</tr>"
            for row in block.rows
        )
        return f'<table class="block-table">{head}<tbody>{body_rows}</tbody></table>'
    if isinstance(block, CodeBlock):
        return f'<pre class="block-code">{_esc(block.text)}</pre>'
    if isinstance(block, QuoteBlock):
        return f'<blockquote class="block-quote">{_esc(block.text)}</blockquote>'
    if isinstance(block, ImageBlock):
        return f'<div class="image-caption">[Image: {_esc(block.alt)}]</div>'
    return ""


def _render_document_section(doc: Document, anchor: str, cfg: PdfConfig) -> str:
    note = ""
    if doc.extraction_confidence == "fallback":
        note = (
            '<div class="extraction-note">Note: automatic extraction had low '
            f'confidence for this page; content was recovered via "{_esc(doc.extraction_method)}" '
            "fallback and may include extra boilerplate.</div>"
        )
    body = "".join(_render_block(b) for b in doc.blocks) or "<p><em>(No extractable text content found.)</em></p>"

    appendix = ""
    if cfg.include_link_appendix and doc.internal_links:
        items = "".join(f"<li>{_esc(l)}</li>" for l in doc.internal_links[:200])
        more = ""
        if len(doc.internal_links) > 200:
            more = f"<li><em>…and {len(doc.internal_links) - 200} more</em></li>"
        appendix = (
            '<div class="link-appendix"><h2>Internal links found on this page</h2>'
            f"<ul>{items}{more}</ul></div>"
        )

    return (
        f'<section class="page-section" id="{anchor}">'
        f'<h1 class="doc-title">{_esc(doc.title)}</h1>'
        f'<div class="source-url">Source: {_esc(doc.url)} &middot; {doc.word_count} words'
        f' &middot; extraction: {_esc(doc.extraction_method)}</div>'
        f'{note}{body}{appendix}'
        f'</section>'
    )


def _render_toc(entries: List[tuple]) -> str:
    items = "".join(
        f'<li><a href="#{anchor}">{_esc(title)}</a> '
        f'<span class="toc-meta">— {_esc(url)}</span></li>'
        for title, url, anchor in entries
    )
    return f'<div class="toc"><h1>Table of Contents</h1><ol>{items}</ol></div>'


def _render_cover(site_name: str, site_url: str, page_count: int, generated_at: str) -> str:
    return (
        '<div class="cover">'
        f'<h1>{_esc(site_name)}</h1>'
        f'<div class="subtitle">Accessible content archive — {_esc(site_url)}</div>'
        '<div class="meta">'
        f'<div><b>Generated:</b> {_esc(generated_at)}</div>'
        f'<div><b>Pages included:</b> {page_count}</div>'
        f'<div><b>Generated by:</b> Web2PDF — Author: {_AUTHOR_META}</div>'
        '</div></div>'
    )


class PdfBuilder:
    def __init__(self, config: PdfConfig):
        self.config = config

    def build_site_pdf(
        self,
        site_name: str,
        site_url: str,
        documents: List[Document],
        output_path: str,
    ) -> None:
        """Renders one PDF covering all `documents` for a single site."""
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        parts: List[str] = []

        if self.config.include_cover_page:
            parts.append(_render_cover(site_name, site_url, len(documents), generated_at))

        toc_entries = []
        sections = []
        for i, doc in enumerate(documents):
            anchor = _slugify_anchor(doc.title, i)
            toc_entries.append((doc.title, doc.url, anchor))
            sections.append(_render_document_section(doc, anchor, self.config))

        if self.config.include_toc:
            parts.append(_render_toc(toc_entries))

        parts.extend(sections)

        css = _CSS % {
            "page_size": self.config.page_size,
            "site_name": _esc(site_name),
            "generated_label": f"Generated {generated_at} \\2014 Web2PDF",
            "base_font_size": self.config.base_font_size_pt,
        }
        # WeasyPrint's @page content strings don't support literal em-dashes
        # cleanly via %-formatting with backslashes; use a plain hyphen instead.
        css = css.replace("\\2014", "-")

        doc_html = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<meta name='author' content='{_esc(_AUTHOR_META)}'>"
            f"<title>{_esc(site_name)}</title>"
            f"<style>{css}</style></head><body>{''.join(parts)}</body></html>"
        )

        # Render once, stamping Author/Title metadata on the document object
        # directly (rather than relying on write_pdf's metadata kwarg, which
        # varies across WeasyPrint versions).
        self._stamp_author(doc_html, site_url, output_path, site_name)

    @staticmethod
    def _stamp_author(doc_html: str, base_url: str, output_path: str, title: str) -> None:
        weasy_doc = HTML(string=doc_html, base_url=base_url).render()
        # WeasyPrint's DocumentMetadata exposes `authors` (a list), not
        # `author` — setting the singular silently does nothing.
        weasy_doc.metadata.authors = [_AUTHOR_META]
        weasy_doc.metadata.title = title
        weasy_doc.write_pdf(output_path)

    def build_combined_pdf(self, site_docs: List[tuple], output_path: str) -> None:
        """`site_docs` is a list of (site_name, site_url, list[Document])
        tuples; renders them all into a single combined PDF, one site's
        documents after another.
        """
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        parts: List[str] = []
        toc_entries = []
        idx = 0

        if self.config.include_cover_page:
            total_pages = sum(len(docs) for _, _, docs in site_docs)
            parts.append(_render_cover(
                "Web2PDF Batch Export",
                f"{len(site_docs)} site(s)",
                total_pages, generated_at,
            ))

        sections = []
        for site_name, site_url, docs in site_docs:
            sections.append(
                f'<section class="page-section"><h1 class="doc-title">{_esc(site_name)}</h1>'
                f'<div class="source-url">Site root: {_esc(site_url)} &middot; {len(docs)} pages</div></section>'
            )
            for doc in docs:
                anchor = _slugify_anchor(f"{site_name}-{doc.title}", idx)
                idx += 1
                toc_entries.append((f"{site_name}: {doc.title}", doc.url, anchor))
                sections.append(_render_document_section(doc, anchor, self.config))

        if self.config.include_toc:
            parts.append(_render_toc(toc_entries))
        parts.extend(sections)

        css = _CSS % {
            "page_size": self.config.page_size,
            "site_name": "Web2PDF Batch Export",
            "generated_label": f"Generated {generated_at} - Web2PDF",
            "base_font_size": self.config.base_font_size_pt,
        }
        doc_html = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<meta name='author' content='{_esc(_AUTHOR_META)}'>"
            "<title>Web2PDF Batch Export</title>"
            f"<style>{css}</style></head><body>{''.join(parts)}</body></html>"
        )
        self._stamp_author(doc_html, "https://localhost/", output_path, "Web2PDF Batch Export")
