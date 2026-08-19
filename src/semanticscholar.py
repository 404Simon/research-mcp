from __future__ import annotations

import os
import re

from client import ApiError, RequestFailed, http_get

BASE_URL = "https://api.semanticscholar.org/graph/v1"
FIELDS = (
    "title,year,venue,publicationVenue,authors,abstract,externalIds,"
    "openAccessPdf,citationCount,tldr"
)
API_KEY = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
MAX_RETRIES = 3
ARXIV_ID_RE = re.compile(r"^\d{4}\.\d{4,5}(v\d+)?$", re.IGNORECASE)


def _s2_paper_id(paper_id: str) -> str:
    """Normalize a bare arXiv ID or corpus ID to a Semantic Scholar paper ID."""
    s = paper_id.strip()
    if s.lower().startswith(("arxiv:", "doi:", "corpusid:", "acl:", "mag:", "pmid:")):
        return s
    if ARXIV_ID_RE.match(s):
        return f"ARXIV:{s}"
    if s.isdigit():
        return f"CorpusId:{s}"
    return s


def normalize(paper: dict) -> dict:
    authors = [a.get("name") for a in paper.get("authors", []) if a.get("name")]
    pdf = (paper.get("openAccessPdf") or {}).get("url")
    venue = paper.get("venue") or (paper.get("publicationVenue") or {}).get("name")
    tldr = (paper.get("tldr") or {}).get("text")
    return {
        "id": paper.get("paperId"),
        "title": paper.get("title"),
        "year": paper.get("year"),
        "venue": venue,
        "authors": authors,
        "doi": (paper.get("externalIds") or {}).get("DOI"),
        "abstract": paper.get("abstract"),
        "citation_count": paper.get("citationCount"),
        "open_access_pdf": pdf,
        "tldr": tldr,
        "source": "semanticscholar",
    }


def search_papers(
    query: str,
    *,
    venue: str | None = None,
    year_start: int | None = None,
    year_end: int | None = None,
    limit: int = 20,
) -> list[dict]:
    params: dict = {"query": query, "limit": min(limit, 100), "fields": FIELDS}
    if venue:
        params["venue"] = venue
    if year_start and year_end:
        params["year"] = f"{year_start}-{year_end}"
    elif year_start:
        params["year"] = f"{year_start}-"
    elif year_end:
        params["year"] = f"-{year_end}"
    resp = http_get(f"{BASE_URL}/paper/search", params=params, api_key=API_KEY, max_retries=MAX_RETRIES)
    return [normalize(p) for p in resp.json().get("data", [])]


def paper_by_doi(doi: str) -> dict | None:
    doi = doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/").lower()
    try:
        resp = http_get(
            f"{BASE_URL}/paper/DOI:{doi}",
            params={"fields": FIELDS},
            api_key=API_KEY,
            max_retries=MAX_RETRIES,
        )
    except (ApiError, RequestFailed):
        return None
    return normalize(resp.json())


def _neighbors(paper_id: str, endpoint: str, key: str, limit: int) -> list[dict]:
    resp = http_get(
        f"{BASE_URL}/paper/{_s2_paper_id(paper_id)}/{endpoint}",
        params={"fields": FIELDS, "limit": min(limit, 100)},
        api_key=API_KEY,
        max_retries=MAX_RETRIES,
    )
    return [
        normalize(entry[key])
        for entry in resp.json().get("data", [])
        if entry.get(key)
    ]


def get_citations(paper_id: str, limit: int = 20) -> list[dict]:
    return _neighbors(paper_id, "citations", "citingPaper", limit)


def get_references(paper_id: str, limit: int = 20) -> list[dict]:
    return _neighbors(paper_id, "references", "citedPaper", limit)
