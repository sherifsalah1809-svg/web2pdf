"""Accessible, structure-preserving content extraction.

Turns raw page HTML into a `Document` made of ordered `Block`s (headings,
paragraphs, lists, tables, images, code, quotes), preserving reading order
and accessibility-relevant semantics (alt text, aria-label headings, logical
DOM order over CSS/visual order).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Union

from bs4 import BeautifulSoup, Tag

try:
    import trafilatura
    _HAS_TRAFILATURA = True
except Exception:  # pragma: no cover - optional dependency
    _HAS_TRAFILATURA = False

from .config import ExtractConfig

# ---------------------------------------------------------------------------
# Block types
# ---------------------------------------------------------------------------


@dataclass
class Heading:
    level: int
    text: str


@dataclass
class Paragraph:
    text: str


@dataclass
class ListBlock:
    ordered: bool
    items: List[str]


@dataclass
class TableBlock:
    headers: List[str]
    rows: List[List[str]]


@dataclass
class ImageBlock:
    alt: str
    src: str


@dataclass
class CodeBlock:
    text: str


@dataclass
class QuoteBlock:
    text: str


Block = Union[Heading, Paragraph, ListBlock, TableBlock, ImageBlock, CodeBlock, QuoteBlock]


@dataclass
class Document:
    url: str
    title: str
    lang: str
    blocks: List[Block] = field(default_factory=list)
    internal_links: List[str] = field(default_factory=list)
    word_count: int = 0
    extraction_method: str = "dom-heuristic"
    extraction_confidence: str = "normal"  # "normal" | "fallback"


# Tags that are never content: chrome, scripts, ads, hidden/decorative nodes.
_NOISE_TAGS = {
    "script", "style", "noscript", "nav", "header", "footer", "aside",
    "form", "svg", "iframe", "button", "template",
}
_NOISE_ROLE_VALUES = {"navigation", "banner", "contentinfo", "search", "complementary"}
_MAIN_CANDIDATE_SELECTORS = [
    "main", "[role=main]", "article", "#content", "#main", ".content",
    ".post", ".article", ".entry-content",
]

_WS_RE = re.compile(r"\s+")


def _clean_text(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _is_hidden(tag: Tag) -> bool:
    if tag.get("hidden") is not None:
        return True
    if tag.get("aria-hidden") == "true":
        return True
    style = (tag.get("style") or "").lower()
    if "display:none" in style.replace(" ", "") or "visibility:hidden" in style.replace(" ", ""):
        return True
    return False


def _strip_noise(soup: BeautifulSoup) -> None:
    for tag in soup.find_all(list(_NOISE_TAGS)):
        tag.decompose()
    for tag in soup.find_all(attrs={"role": True}):
        if tag.get("role") in _NOISE_ROLE_VALUES:
            tag.decompose()
    for tag in list(soup.find_all(True)):
        if tag.parent is None:
            continue
        if _is_hidden(tag):
            tag.decompose()


def _find_main_region(soup: BeautifulSoup) -> Tag:
    for selector in _MAIN_CANDIDATE_SELECTORS:
        found = soup.select_one(selector)
        if found is not None and len(found.get_text(strip=True)) > 80:
            return found
    return soup.body or soup


def _heading_level(tag: Tag) -> int:
    if tag.name and tag.name[0] == "h" and tag.name[1:].isdigit():
        return int(tag.name[1:])
    role = tag.get("role")
    if role == "heading":
        try:
            return int(tag.get("aria-level", 2))
        except (TypeError, ValueError):
            return 2
    return 2


def _accessible_name(tag: Tag) -> str:
    """Prefers aria-label (accessibility tree semantics) over visible text
    when present, matching how a screen reader would announce the element.
    """
    aria_label = tag.get("aria-label")
    if aria_label and aria_label.strip():
        return _clean_text(aria_label)
    return _clean_text(tag.get_text(" "))


def _walk_blocks(root: Tag, cfg: ExtractConfig) -> List[Block]:
    blocks: List[Block] = []
    seen_ids = set()

    for tag in root.find_all(
        ["h1", "h2", "h3", "h4", "h5", "h6", "p", "ul", "ol", "table",
         "pre", "blockquote", "img", "li"],
        recursive=True,
    ):
        tag_id = id(tag)
        if tag_id in seen_ids:
            continue
        # Skip list items / table cells handled as part of their parent block.
        if tag.name == "li" and tag.find_parent(["ul", "ol"]) is not None:
            continue

        if tag.name in ("h1", "h2", "h3", "h4", "h5", "h6") or tag.get("role") == "heading":
            text = _accessible_name(tag)
            if text:
                blocks.append(Heading(level=_heading_level(tag), text=text))

        elif tag.name == "p":
            text = _clean_text(tag.get_text(" "))
            if text:
                blocks.append(Paragraph(text=text))

        elif tag.name in ("ul", "ol"):
            items = [_clean_text(li.get_text(" ")) for li in tag.find_all("li", recursive=False)]
            items = [i for i in items if i]
            if items:
                blocks.append(ListBlock(ordered=(tag.name == "ol"), items=items))
            for li in tag.find_all("li"):
                seen_ids.add(id(li))

        elif tag.name == "table" and cfg.include_tables:
            headers = [
                _clean_text(th.get_text(" "))
                for th in tag.find_all("th")
            ]
            rows = []
            for tr in tag.find_all("tr"):
                cells = tr.find_all("td")
                if cells:
                    rows.append([_clean_text(td.get_text(" ")) for td in cells])
            if headers or rows:
                blocks.append(TableBlock(headers=headers, rows=rows))

        elif tag.name == "pre" and cfg.include_code_blocks:
            text = tag.get_text("\n")
            if text.strip():
                blocks.append(CodeBlock(text=text.strip("\n")))

        elif tag.name == "blockquote":
            text = _clean_text(tag.get_text(" "))
            if text:
                blocks.append(QuoteBlock(text=text))

        elif tag.name == "img" and cfg.include_images:
            alt = (tag.get("alt") or "").strip()
            src = tag.get("src") or ""
            if alt or src:
                blocks.append(ImageBlock(alt=alt or "(no description provided)", src=src))

    return blocks


def _word_count(blocks: List[Block]) -> int:
    total = 0
    for b in blocks:
        if isinstance(b, (Heading, Paragraph, QuoteBlock, CodeBlock)):
            total += len(b.text.split())
        elif isinstance(b, ListBlock):
            total += sum(len(i.split()) for i in b.items)
        elif isinstance(b, TableBlock):
            total += sum(len(c.split()) for row in b.rows for c in row)
    return total


def _fallback_trafilatura_blocks(html: str) -> Optional[List[Block]]:
    if not _HAS_TRAFILATURA:
        return None
    try:
        extracted = trafilatura.extract(html, include_tables=True, include_links=False)
    except Exception:
        return None
    if not extracted or len(extracted.split()) < 20:
        return None
    blocks: List[Block] = []
    for para in extracted.split("\n\n"):
        para = para.strip()
        if para:
            blocks.append(Paragraph(text=_clean_text(para)))
    return blocks


class ContentExtractor:
    def __init__(self, config: ExtractConfig):
        self.config = config

    def extract(self, url: str, html: str) -> Document:
        soup = BeautifulSoup(html, "lxml")
        title_tag = soup.find("title")
        title = _clean_text(title_tag.get_text()) if title_tag else url
        html_tag = soup.find("html")
        lang = (html_tag.get("lang") if html_tag else None) or "en"

        _strip_noise(soup)
        main_region = _find_main_region(soup)
        blocks = _walk_blocks(main_region, self.config)
        words = _word_count(blocks)
        method = "dom-heuristic"
        confidence = "normal"

        if words < self.config.min_confidence_words:
            # Low-confidence extraction: try trafilatura's statistical
            # readability model, then fall back to whole-body text.
            fallback = _fallback_trafilatura_blocks(html)
            if fallback and _word_count(fallback) > words:
                blocks = fallback
                words = _word_count(blocks)
                method = "trafilatura"
                confidence = "fallback"
            elif soup.body is not None:
                body_blocks = _walk_blocks(soup.body, self.config)
                if _word_count(body_blocks) > words:
                    blocks = body_blocks
                    words = _word_count(blocks)
                    method = "whole-body"
                    confidence = "fallback"

        return Document(
            url=url, title=title or url, lang=lang, blocks=blocks,
            word_count=words, extraction_method=method,
            extraction_confidence=confidence,
        )
