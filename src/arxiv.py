from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET

import cache
from client import ApiError, http_get

BASE_URL = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"
TTL = 7 * 24 * 3600
MIN_INTERVAL = 3.0

_last_request = 0.0


def _polite_wait() -> None:
    global _last_request
    elapsed = time.monotonic() - _last_request
    if elapsed < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - elapsed)


def _clean_id(arxiv_id: str) -> str:
    arxiv_id = arxiv_id.strip()
    arxiv_id = re.sub(r"^arxiv:", "", arxiv_id, flags=re.IGNORECASE)
    arxiv_id = arxiv_id.split("/")[-1]
    return re.sub(r"v\d+$", "", arxiv_id)


def _text(elem: ET.Element, tag: str) -> str | None:
    node = elem.find(ATOM + tag)
    return node.text.strip() if node is not None and node.text else None


def _parse_feed(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    papers: list[dict] = []
    for entry in root.findall(ATOM + "entry"):
        id_node = entry.find(ATOM + "id")
        raw_id = id_node.text if id_node is not None else None
        arxiv_id = _clean_id(raw_id or "")
        published = _text(entry, "published") or _text(entry, "updated") or ""
        authors = [
            a.find(ATOM + "name").text
            for a in entry.findall(ATOM + "author")
            if a.find(ATOM + "name") is not None and a.find(ATOM + "name").text
        ]
        doi = None
        if (d := entry.find(ARXIV_NS + "doi")) is not None and d.text:
            doi = d.text.lower()
        papers.append({
            "id": f"arXiv:{arxiv_id}",
            "arxiv_id": arxiv_id,
            "title": _text(entry, "title") or "(no title)",
            "year": int(published[:4]) if len(published) >= 4 else None,
            "venue": "arXiv",
            "authors": authors,
            "doi": doi,
            "abstract": _text(entry, "summary"),
            "comment": _text(entry, "comment"),
            "citation_count": None,
            "open_access_pdf": f"https://arxiv.org/pdf/{arxiv_id}",
            "source": "arxiv",
        })
    return papers


def _query(params: dict) -> list[dict]:
    """Query the arXiv API with caching, politeness delay, and stale fallback."""
    fresh, _ = cache.read_api(BASE_URL, params, TTL)
    if fresh is not None:
        return fresh

    _polite_wait()
    try:
        resp = http_get(BASE_URL, params=params, cache=True, ttl=TTL, max_retries=6)
    except ApiError:
        stale = cache.read_stale_api(BASE_URL, params)
        if stale is not None:
            return stale[0]
        raise
    papers = _parse_feed(resp.text)
    cache.write_api(BASE_URL, params, papers)
    return papers


def search(query: str, *, limit: int = 20) -> list[dict]:
    """Search arXiv by title/abstract/author keywords. Supports arXiv field syntax
    like 'ti:\"carbon intensity\" AND abs:forecast' (passed through verbatim)."""
    q = query.strip()
    if not re.match(r"^(all|ti|abs|au|cat|co|jr|id):", q):
        q = f'all:"{q}"'
    return _query({
        "search_query": q,
        "max_results": min(limit, 100),
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    })


def paper_by_id(arxiv_id: str) -> dict | None:
    papers = _query({"id_list": _clean_id(arxiv_id), "max_results": 1})
    return papers[0] if papers else None
