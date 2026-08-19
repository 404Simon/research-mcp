from __future__ import annotations

import json
import re
import time

import cache
from client import ApiError, http_get

BASE_URL = "https://dblp.org/search/publ/api"
TTL = 24 * 3600

# Common venue aliases -> DBLP stream keys. Agents can also pass a stream key
# directly (e.g. "conf/eenergy"); unknown names pass through verbatim.
STREAM_ALIASES = {
    "e-energy": "conf/eenergy",
    "eenergy": "conf/eenergy",
    "e-énergie": "conf/eenergy",
    "sigcomm": "conf/sigcomm",
    "sigmetrics": "conf/sigmetrics",
    "imc": "conf/imc",
    "osdi": "conf/osdi",
    "sosp": "conf/sosp",
    "vldb": "conf/vldb",
    "icml": "conf/icml",
    "neurips": "conf/nips",
    "aaai": "conf/aaai",
}

_STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "using", "toward",
    "towards", "into", "based", "their", "them", "have", "has", "are", "was",
    "were", "more", "most", "over", "under", "about", "its", "our", "you",
    "your", "not", "but", "can", "will", "paper", "approach", "method",
    "system", "via", "per",
}

MAX_PAGE = 100  # DBLP caps responses at 100 hits regardless of `h`
MAX_TOTAL = 2000
MIN_INTERVAL = 3.0  # DBLP resets connections on rapid sequential requests

_last_request = 0.0


def _polite_wait() -> None:
    global _last_request
    elapsed = time.monotonic() - _last_request
    if elapsed < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - elapsed)


def _stream_key(venue: str) -> str:
    v = venue.strip().lower()
    if v in STREAM_ALIASES:
        return STREAM_ALIASES[v]
    return venue.strip()


def _authors(info: dict) -> list[str]:
    a = info.get("authors", {}).get("author")
    if a is None:
        return []
    if isinstance(a, dict):
        a = [a]
    return [x.get("text", "") for x in a if isinstance(x, dict) and x.get("text")]


def _normalize(info: dict) -> dict:
    return {
        "id": info.get("key"),
        "title": info.get("title"),
        "year": int(info["year"]) if str(info.get("year", "")).isdigit() else None,
        "venue": info.get("venue"),
        "authors": _authors(info),
        "doi": (info.get("doi") or "").lower() or None,
        "url": info.get("ee"),
        "abstract": None,
        "citation_count": None,
        "open_access_pdf": None,
        "source": "dblp",
    }


def _tokens(text: str | None) -> list[str]:
    return [
        w
        for w in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(w) >= 3 and w not in _STOPWORDS
    ]


def _score(query: str, info: dict) -> int:
    qt = _tokens(query)
    if not qt:
        return 1
    title = _tokens(info.get("title", ""))
    if not title:
        return 0
    return sum(1 for w in qt if w in title)


def _fetch(stream_key: str | None, year: int | None, collect: int) -> list[dict]:
    """Fetch a venue stream from DBLP, paginating past the 100-hit cap. The assembled
    corpus is cached as a whole, so re-surveys are instant. Individual pages use a
    3s politeness delay (DBLP resets connections on rapid sequential requests);
    failing pages degrade gracefully and the partial corpus is still cached."""
    corpus_key = f"{stream_key}|{year or 'all'}"
    cached = cache.read_custom("dblp-corpus", corpus_key, TTL)
    if cached is not None:
        return cached[0]

    q = f"stream:{stream_key}:" if stream_key else "venue:"
    if year:
        q += f" year:{year}"
    papers: list[dict] = []
    seen: set[str] = set()
    first = 0
    while True:
        params = {"q": q, "format": "json", "h": MAX_PAGE, "f": first}
        fresh, _ = cache.read_api(BASE_URL, params, TTL)
        if fresh is None:
            _polite_wait()
            try:
                resp = http_get(BASE_URL, params=params, cache=True, ttl=TTL, max_retries=6)
            except ApiError:
                # DBLP is connection-flaky; return what we already have.
                break
            text = resp.text
        else:
            text = fresh if isinstance(fresh, str) else json.dumps(fresh)
        hits = json.loads(text).get("result", {}).get("hits", {})
        total = int(hits.get("@total") or 0)
        batch = []
        for h in hits.get("hit", []):
            p = _normalize(h["info"])
            if p["id"] not in seen:
                seen.add(p["id"])
                batch.append(p)
        papers.extend(batch)
        first += MAX_PAGE
        if len(batch) < MAX_PAGE or first >= min(total, MAX_TOTAL) or len(papers) >= collect:
            break

    if papers:
        cache.write_custom("dblp-corpus", corpus_key, papers)
    elif year is not None:
        # Year-filtered DBLP fetch came back empty (throttled); derive it from the
        # cached full corpus instead.
        all_cached = cache.read_custom("dblp-corpus", f"{stream_key}|all", TTL)
        if all_cached is not None:
            papers = [p for p in all_cached[0] if p.get("year") == year]
            if papers:
                cache.write_custom("dblp-corpus", corpus_key, papers)
    return papers


def _rank(papers: list[dict], query: str | None, limit: int) -> list[dict]:
    if not query:
        return papers[:limit]
    scored = [(_score(query, p), p) for p in papers]
    scored = [x for x in scored if x[0] > 0]
    scored.sort(key=lambda x: (-x[0], -(x[1].get("year") or 0)))
    return [p for _, p in scored[:limit]]


def search(
    query: str,
    *,
    venue: str | None = None,
    year: int | None = None,
    limit: int = 20,
) -> list[dict]:
    """Search DBLP, optionally scoped to a venue stream and/or year. With a venue,
    the full stream is fetched (paginated, page-cached) and titles are ranked by
    keyword overlap with `query` — DBLP's own keyword matching is strict AND and
    misses multi-word queries."""
    if venue:
        papers = _fetch(_stream_key(venue), year, MAX_TOTAL if query else limit)
        return _rank(papers, query, limit)
    resp = http_get(
        BASE_URL,
        params={"q": query, "format": "json", "h": min(limit, MAX_PAGE)},
        ttl=TTL,
    )
    hits = resp.json().get("result", {}).get("hits", {})
    return [_normalize(h["info"]) for h in hits.get("hit", [])][:limit]


def venue_proceedings(
    venue: str,
    *,
    year: int | None = None,
    query: str | None = None,
    limit: int = 20,
) -> tuple[list[dict], str]:
    """List papers in a venue's proceedings via DBLP. Returns (papers, stream_key).
    With `query`, the full stream is fetched and ranked by title-keyword overlap;
    without it, only `limit` papers are returned. All pages are cached."""
    key = _stream_key(venue)
    papers = _fetch(key, year, MAX_TOTAL if query else limit)
    return _rank(papers, query, limit), key
