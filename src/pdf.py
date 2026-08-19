from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pymupdf

import cache
from client import http_get_bytes

PDF_CACHE_DIR = Path(
    os.environ.get("RESEARCH_MCP_CACHE_DIR", Path.home() / ".cache" / "research-mcp")
).expanduser() / "pdf"


def _cache_path(url: str) -> Path:
    return PDF_CACHE_DIR / f"{hashlib.sha256(url.encode()).hexdigest()[:20]}.pdf"


def _looks_like_pdf(content: bytes) -> bool:
    return content.lstrip().startswith(b"%PDF")


def download_pdf(url: str, *, cache: bool = True) -> Path:
    """Download a PDF, validate it, and store it in the local cache. Returns the cached path."""
    cached = _cache_path(url)
    if cached.exists():
        return cached

    content = http_get_bytes(url)
    if not _looks_like_pdf(content):
        raise ValueError(f"URL '{url}' did not return a PDF (got {len(content)} bytes)")

    if cache:
        PDF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(content)
        return cached

    tmp = cache.CACHE_DIR / f"{cached.stem}.tmp.pdf"
    cache.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp.write_bytes(content)
    return tmp


def extract_text(pdf_path: Path, *, max_chars: int = 50000) -> tuple[str, int]:
    """Extract text from a PDF with PyMuPDF. Returns (text, page_count)."""
    with pymupdf.open(str(pdf_path)) as doc:
        pages = len(doc)
        text = "\n\n".join(page.get_text("text", sort=True) for page in doc)
    text = text.strip()
    if max_chars and len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0] + "\n[... truncated]"
    return text, pages


def read_paper_text(
    pdf_url: str,
    *,
    max_chars: int = 50000,
    cache: bool = True,
) -> dict:
    """Download and extract full text from an open-access PDF URL."""
    path = download_pdf(pdf_url, cache=cache)
    text, pages = extract_text(path, max_chars=max_chars)
    return {
        "text": text,
        "pages": pages,
        "source_url": pdf_url,
        "cached_path": str(path) if cache else None,
    }
