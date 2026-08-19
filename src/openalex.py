from __future__ import annotations

import re

import arxiv
from client import http_get

BASE_URL = "https://api.openalex.org/works"
PAGE_SIZE = 200

ARXIV_ID_RE = re.compile(r"^\d{4}\.\d{4,5}(v\d+)?$", re.IGNORECASE)


def _normalize_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    return doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/").lower()


def abstract_from_inverted_index(inverted: dict | None) -> str | None:
    if not inverted:
        return None
    positions: list[tuple[int, str]] = []
    for word, idxs in inverted.items():
        for idx in idxs:
            positions.append((idx, word))
    positions.sort()
    return " ".join(word for _, word in positions)


def _authors(work: dict) -> list[str]:
    return [
        a["author"]["display_name"]
        for a in work.get("authorships", [])
        if a.get("author", {}).get("display_name")
    ]


def _venue(work: dict) -> str | None:
    loc = work.get("primary_location") or {}
    source = loc.get("source") or {}
    return source.get("display_name")


def _oa_pdf(work: dict) -> str | None:
    loc = work.get("best_oa_location") or {}
    return loc.get("pdf_url") or loc.get("landing_page_url")


def normalize(work: dict) -> dict:
    return {
        "id": work.get("id"),
        "title": work.get("display_name"),
        "year": work.get("publication_year"),
        "venue": _venue(work),
        "authors": _authors(work),
        "doi": _normalize_doi(work.get("doi")),
        "abstract": abstract_from_inverted_index(work.get("abstract_inverted_index")),
        "citation_count": work.get("cited_by_count"),
        "open_access_pdf": _oa_pdf(work),
        "source": "openalex",
    }


def _filters(
    venue: str | None,
    year_start: int | None,
    year_end: int | None,
) -> str | None:
    parts: list[str] = []
    if venue:
        parts.append(f"primary_location.source.display_name.search:{venue}")
    if year_start or year_end:
        if year_start and year_end:
            parts.append(f"publication_year:{year_start}-{year_end}")
        elif year_start:
            parts.append(f"publication_year:>{year_start - 1}")
        elif year_end:
            parts.append(f"publication_year:<{year_end + 1}")
    return ",".join(parts) if parts else None


def search_papers(
    query: str,
    *,
    venue: str | None = None,
    year_start: int | None = None,
    year_end: int | None = None,
    limit: int = 20,
) -> list[dict]:
    params: dict = {"search": query, "per-page": min(limit, PAGE_SIZE)}
    filters = _filters(venue, year_start, year_end)
    if filters:
        params["filter"] = filters
    resp = http_get(BASE_URL, params=params)
    return [normalize(w) for w in resp.json().get("results", [])][:limit]


def paper_by_doi(doi: str) -> dict | None:
    try:
        resp = http_get(f"{BASE_URL}/doi:{_normalize_doi(doi)}")
    except Exception:
        return None
    return normalize(resp.json())


def _resolve(doi_or_id: str) -> str:
    s = doi_or_id.strip()
    if s.startswith("W") and len(s) > 5:
        return s
    if ARXIV_ID_RE.match(s) or s.lower().startswith("arxiv:"):
        paper = arxiv.paper_by_id(re.sub(r"^arxiv:", "", s, flags=re.IGNORECASE))
        if paper and paper.get("doi"):
            s = paper["doi"]
        elif paper:
            raise ValueError(
                f"arXiv paper {s} has no DOI, so its citations are not on OpenAlex"
            )
        else:
            raise ValueError(f"arXiv paper '{doi_or_id}' not found")
    work = paper_by_doi(s)
    if work is None:
        raise ValueError(f"Paper '{doi_or_id}' not found on OpenAlex")
    return work["id"].split("/")[-1]


def get_citations(doi_or_id: str, limit: int = 20) -> list[dict]:
    work_id = _resolve(doi_or_id)
    resp = http_get(
        BASE_URL,
        params={
            "filter": f"cites:{work_id}",
            "per-page": min(limit, PAGE_SIZE),
            "sort": "cited_by_count:desc",
        },
    )
    return [normalize(w) for w in resp.json().get("results", [])][:limit]


def get_references(doi_or_id: str, limit: int = 20) -> list[dict]:
    work_id = _resolve(doi_or_id)
    resp = http_get(
        BASE_URL,
        params={
            "filter": f"cites:{work_id}",
            "per-page": 1,
            "select": "id,referenced_works",
        },
    )
    results = resp.json().get("results", [])
    if not results:
        return []
    ref_ids = results[0].get("referenced_works") or []
    out: list[dict] = []
    for chunk in (ref_ids[i : i + 50] for i in range(0, len(ref_ids), 50)):
        resp = http_get(
            BASE_URL,
            params={
                "filter": "openalex_id:" + "|".join(chunk),
                "per-page": 50,
            },
        )
        out.extend(normalize(w) for w in resp.json().get("results", []))
        if len(out) >= limit:
            break
    return out[:limit]


def resolve_oa_pdf(doi: str) -> str | None:
    work = paper_by_doi(doi)
    if work is None:
        return None
    return work.get("open_access_pdf")
