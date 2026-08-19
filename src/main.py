import re

from fastmcp import FastMCP

import arxiv
import crossref
import dblp
import openalex
import pdf as pdf_mod
import semanticscholar

INSTRUCTIONS = """\
This server gives read-only access to academic paper databases (Semantic Scholar, \
OpenAlex, arXiv, Crossref) so you can search for papers, inspect metadata, follow \
citations, generate BibTeX, and read full texts of open-access papers.

Recommended workflow when the user asks you to research a topic:
1. Start broad: `search_papers(query, source="auto")` with keywords, optionally
   filtered by `venue` (e.g. "e-Energy", "VLDB") and `year_start`/`year_end`.
   Venue-scoped queries are routed through DBLP automatically.
2. Survey a whole venue / conference program with `venue_proceedings(venue, year)`
   (e.g. "e-Energy", 2024-2026) to see what gets accepted; add `query="carbon"` to
   filter proceedings by topic. This is the right tool for "does my paper fit here".
3. For a SPECIFIC paper the user names (exact title, paper name, "CarbonX",
   "EnsembleCI", etc.), keyword search often misses it. Instead:
   - `search_papers(query, source="arxiv")` with the exact name — best for recent
     preprints. arXiv field syntax is passed through, e.g.
     'ti:"carbon intensity" AND abs:forecast'.
   - Or call `paper_details` / `read_paper_full_text` directly with an arXiv ID
     like "2408.03506" or a DOI like "10.1109/tpwrs.2018.2823641".
4. Read `paper_details` output (abstract, authors, year, TLDR, open-access PDF
   link) to decide whether a paper is relevant before reading its full text.
5. `read_paper_full_text` to actually read a paper: pass a DOI, an arXiv ID, or a
   direct PDF URL. It downloads and extracts up to `max_chars` (default 50000);
   raise `max_chars` or pass a section if you need more.
6. Expand a seed paper with `get_citation_graph(paper_id, direction)`:
   `direction="citing"` for papers that cite it (forward snowballing),
   `direction="referenced"` for its bibliography (backward snowballing).
7. `get_bibtex(doi)` whenever the user needs a LaTeX citation.

Notes:
- `source="auto"` (default) tries Semantic Scholar first, then falls back to
  OpenAlex. Reliable but keyword search can miss specific recent papers — use
  `source="arxiv"` for those.
- arXiv's API is rate-limited: the first arXiv call for a new query can take
  30-60s (backoff); repeated queries are served from disk cache instantly.
- Every API response and PDF is cached under ~/.cache/research-mcp/, so repeating
  a query you already made is cheap — do not avoid re-querying.
- `paper_details` and `read_paper_full_text` accept DOI, arXiv ID, or arXiv abs URL.
- No API key is required; results always note which source was actually used.
"""

mcp = FastMCP("Research", instructions=INSTRUCTIONS)

ARXIV_ID_RE = re.compile(r"^\d{4}\.\d{4,5}(v\d+)?$", re.IGNORECASE)


def _fallback(exc: Exception) -> str:
    return f"(Semantic Scholar unavailable — used OpenAlex instead: {type(exc).__name__})"


def _clean_arxiv(value: str) -> str:
    value = value.strip()
    value = re.sub(r"^arxiv:", "", value, flags=re.IGNORECASE)
    value = value.split("/")[-1]
    return re.sub(r"v\d+$", "", value, flags=re.IGNORECASE)


def _looks_like_arxiv(value: str) -> bool:
    v = value.strip().lower()
    if ARXIV_ID_RE.match(v):
        return True
    if v.startswith("arxiv:"):
        return True
    return "arxiv.org/abs/" in v


def _search_source(query: str, **kw) -> tuple[list[dict], str | None]:
    source = kw.pop("source", "auto")
    venue = kw.get("venue")
    year_start = kw.get("year_start")
    year_end = kw.get("year_end")
    limit = kw.get("limit", 20)

    if source == "arxiv":
        return arxiv.search(query, limit=limit), None
    if source == "dblp":
        return dblp.search(
            query,
            venue=venue,
            year=year_start if year_start == year_end else None,
            limit=limit,
        ), None

    if source in ("semanticscholar", "auto"):
        try:
            return semanticscholar.search_papers(query, **kw), None
        except Exception as exc:
            if source == "semanticscholar":
                raise
            note = _fallback(exc)
    else:
        note = None

    # OpenAlex has no usable venue filter, so venue-scoped queries go through DBLP.
    if venue:
        papers = dblp.search(query, venue=venue, limit=limit)
        routed = "venue search routed through DBLP (title-keyword match)"
        note = f"{note} ({routed})" if note else f"({routed})"
        return papers, note
    return openalex.search_papers(query, **kw), note


@mcp.tool
def search_papers(
    query: str,
    venue: str | None = None,
    year_start: int | None = None,
    year_end: int | None = None,
    limit: int = 20,
    source: str = "auto",
) -> dict:
    """Search academic papers by keyword. Returns structured results: title, year, venue,
    authors, DOI, abstract, citation count, and an open-access PDF link when available.

    source:
      - "auto" (default): Semantic Scholar first, automatic OpenAlex fallback.
      - "semanticscholar" / "openalex": force one engine.
      - "arxiv": search the arXiv preprint API directly — best for finding specific
        recent papers by exact name. Supports arXiv field syntax in query, e.g.
        'ti:"carbon intensity" AND abs:forecast'.
      - "dblp": search DBLP publications (supports `venue`).

    Optionally filter by venue (e.g. "e-Energy"). Venue-scoped queries are routed
    through DBLP automatically, because OpenAlex has no usable venue filter. All
    results are cached on disk, so repeat searches are instant even if an API
    rate-limits.
    """
    papers, note = _search_source(
        query,
        venue=venue,
        year_start=year_start,
        year_end=year_end,
        limit=limit,
        source=source,
    )
    return {"results": papers, "note": note, "count": len(papers), "source_used": papers[0]["source"] if papers else source}


@mcp.tool
def paper_details(doi_or_id: str) -> str:
    """Get full metadata for a paper. Pass a DOI (e.g. "10.1109/tpwrs.2018.2823641"),
    an arXiv ID (e.g. "2407.19074", "arXiv:2407.19074", or an arxiv.org/abs/... URL),
    or an OpenAlex ID (W...). Semantic Scholar first, OpenAlex/Crossref fallback:
    title, authors, venue, year, abstract, TLDR, citation count, DOI, and open-access PDF.
    """
    arg = doi_or_id.strip()
    if _looks_like_arxiv(arg):
        paper = arxiv.paper_by_id(_clean_arxiv(arg))
        if paper is None:
            return f"arXiv paper '{arg}' not found."
        lines = [
            f"Title: {paper['title']}",
            f"Source: arxiv",
            f"arXiv ID: {paper['arxiv_id']}",
        ]
        if paper.get("authors"):
            lines.append(f"Authors: {', '.join(paper['authors'])}")
        if paper.get("year"):
            lines.append(f"Year: {paper['year']}")
        if paper.get("doi"):
            lines.append(f"DOI: {paper['doi']}")
        if paper.get("comment"):
            lines.append(f"Comment: {paper['comment']}")
        if paper.get("abstract"):
            lines.append(f"\nAbstract:\n{paper['abstract']}")
        lines.append(f"\nOpen-access PDF: {paper['open_access_pdf']}")
        return "\n".join(lines)

    doi = arg.removeprefix("https://doi.org/").removeprefix("http://doi.org/")
    try:
        paper = semanticscholar.paper_by_doi(doi)
        source = "semanticscholar"
    except Exception:
        paper = None
        source = None
    if paper is None:
        paper = openalex.paper_by_doi(doi)
        source = "openalex"
    if paper is None:
        return f"Paper with DOI '{doi}' not found on Semantic Scholar or OpenAlex."

    lines = [f"Title: {paper.get('title') or '(no title)'}", f"Source: {source}"]
    if paper.get("authors"):
        lines.append(f"Authors: {', '.join(paper['authors'])}")
    if paper.get("venue"):
        lines.append(f"Venue: {paper['venue']}")
    if paper.get("year"):
        lines.append(f"Year: {paper['year']}")
    if paper.get("doi"):
        lines.append(f"DOI: {paper['doi']}")
    if paper.get("citation_count") is not None:
        lines.append(f"Citations: {paper['citation_count']}")
    if paper.get("tldr"):
        lines.append(f"TLDR: {paper['tldr']}")
    if paper.get("abstract"):
        lines.append(f"\nAbstract:\n{paper['abstract']}")
    if paper.get("open_access_pdf"):
        lines.append(f"\nOpen-access PDF: {paper['open_access_pdf']}")
    return "\n".join(lines)


@mcp.tool
def get_citation_graph(
    paper_id: str,
    direction: str = "citing",
    limit: int = 20,
) -> dict:
    """Follow a paper's citation graph. paper_id is a DOI, an OpenAlex ID (W...),
    or a Semantic Scholar paper ID. direction: "citing" (papers that cite this paper,
    forward search) or "referenced" (papers this paper cites, backward search).
    Returns structured results plus the data source used. Results are cached.
    """
    direction = direction.lower()
    if direction not in ("citing", "referenced"):
        return {
            "error": "direction must be 'citing' or 'referenced'",
            "results": [],
            "count": 0,
            "source": None,
        }

    def try_s2() -> list[dict]:
        if direction == "citing":
            return semanticscholar.get_citations(paper_id, limit)
        return semanticscholar.get_references(paper_id, limit)

    def try_openalex() -> list[dict]:
        if direction == "citing":
            return openalex.get_citations(paper_id, limit)
        return openalex.get_references(paper_id, limit)

    try:
        results, source = try_s2(), "semanticscholar"
    except Exception as exc:
        try:
            results, source = try_openalex(), f"openalex {_fallback(exc)}"
        except Exception as exc2:
            return {
                "error": str(exc2),
                "results": [],
                "count": 0,
                "source": None,
            }

    return {
        "paper_id": paper_id,
        "direction": direction,
        "results": results,
        "count": len(results),
        "source": source,
    }


@mcp.tool
def venue_proceedings(
    venue: str,
    year: int | None = None,
    query: str | None = None,
    limit: int = 20,
) -> dict:
    """List papers published in a venue's proceedings (via DBLP) — for surveying what
    a conference like ACM e-Energy actually accepts. Returns title, year, authors, DOI.

    venue: a venue name (e.g. "e-Energy") or a DBLP stream key (e.g. "conf/eenergy").
    year: optional single year to filter proceedings (e.g. 2024).
    query: optional keyword to only return papers matching a topic (e.g. "carbon").
    Results are cached, so re-surveys are instant.
    """
    papers, stream = dblp.venue_proceedings(
        venue, year=year, query=query, limit=limit
    )
    return {
        "venue": venue,
        "dblp_stream": stream,
        "year": year,
        "results": papers,
        "count": len(papers),
    }


@mcp.tool
def get_bibtex(doi: str) -> str:
    """Generate a BibTeX citation entry for a paper by DOI via Crossref
    (falls back to local generation from OpenAlex metadata). Result is cached.
    """
    try:
        return crossref.get_bibtex(doi)
    except Exception as exc:
        return f"Could not generate BibTeX for '{doi}': {exc}"


def _candidate_pdfs(doi: str) -> list[tuple[str, str]]:
    candidates: list[tuple[str, str]] = []
    pdf_url = openalex.resolve_oa_pdf(doi)
    if pdf_url:
        candidates.append(("openalex", pdf_url))
    try:
        paper = semanticscholar.paper_by_doi(doi)
    except Exception:
        paper = None
    if paper and paper.get("open_access_pdf"):
        candidates.append(("semanticscholar", paper["open_access_pdf"]))
    return candidates


@mcp.tool
def read_paper_full_text(
    doi_or_pdf_url: str,
    max_chars: int = 50000,
    cache: bool = True,
) -> dict:
    """Read the full text of a paper. Pass a DOI, an arXiv ID (e.g. "2407.19074"),
    or a direct PDF URL. Resolves the open-access PDF automatically, downloads it
    (cached locally under ~/.cache/research-mcp/pdf/ by default), extracts the text
    with PyMuPDF, and returns up to max_chars characters.

    Use paper_details or search_papers to find a paper's open_access_pdf first;
    pass that URL directly if DOI resolution finds no open-access copy.
    """
    arg = doi_or_pdf_url.strip()
    lower = arg.lower()
    if _looks_like_arxiv(arg):
        arxiv_id = _clean_arxiv(arg)
        candidates = [("arxiv", f"https://arxiv.org/pdf/{arxiv_id}")]
        display = f"arXiv:{arxiv_id}"
    elif lower.startswith(("http://", "https://")):
        candidates = [("provided", arg)]
        display = arg
    else:
        doi = arg.removeprefix("https://doi.org/").removeprefix("http://doi.org/")
        candidates = _candidate_pdfs(doi)
        display = doi

    if not candidates:
        return {
            "error": (
                f"No open-access PDF found for '{display}'. The paper may be paywalled. "
                f"Search for an open-access copy or pass a direct PDF URL."
            ),
            "text": None,
        }

    errors = []
    for source, url in candidates:
        try:
            result = pdf_mod.read_paper_text(url, max_chars=max_chars, cache=cache)
            result["doi_or_url"] = display
            result["source"] = source
            return result
        except Exception as exc:
            errors.append(f"{source}: {exc}")

    return {
        "error": f"Could not download/extract PDF for '{display}'. " + " | ".join(errors),
        "text": None,
    }


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
