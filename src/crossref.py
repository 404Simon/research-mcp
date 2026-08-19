from __future__ import annotations

import re

from client import http_get
import openalex

BASE_URL = "https://api.crossref.org/works"


def _citekey(paper: dict) -> str:
    surname = ""
    if paper.get("authors"):
        surname = re.sub(r"[^A-Za-z0-9]", "", paper["authors"][0].split()[-1])
    year = str(paper.get("year") or "")
    if surname and year:
        return f"{surname}{year}"
    if paper.get("doi"):
        return re.sub(r"[^A-Za-z0-9]+", "", paper["doi"]).lower()[:30]
    return "paper"


def _escape(value: str) -> str:
    return value.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def bibtex_from_paper(paper: dict) -> str:
    fields: list[str] = []
    fields.append(f"  title = {{{_escape(paper['title'] or '(no title)')}}},")
    if paper.get("authors"):
        fields.append(f"  author = {{{' and '.join(paper['authors'])}}},")
    if paper.get("venue"):
        fields.append(f"  journal = {{{_escape(paper['venue'])}}},")
    if paper.get("year"):
        fields.append(f"  year = {{{paper['year']}}},")
    if paper.get("doi"):
        fields.append(f"  doi = {{{paper['doi']}}},")
    if paper.get("open_access_pdf"):
        fields.append(f"  url = {{{paper['open_access_pdf']}}},")
    entry_type = "inproceedings" if paper.get("source") == "openalex" else "misc"
    return f"@{entry_type}{{{_citekey(paper)},\n" + "\n".join(fields) + "\n}"


def get_bibtex(doi: str) -> str:
    """BibTeX via Crossref transform, falling back to local generation from OpenAlex metadata."""
    doi = doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/").lower()
    try:
        resp = http_get(f"{BASE_URL}/{doi}/transform/application/x-bibtex")
        text = resp.text.strip()
        if text and text.startswith("@"):
            return text
    except Exception:
        pass

    paper = openalex.paper_by_doi(doi)
    if paper is None:
        raise ValueError(f"Could not resolve DOI '{doi}' on Crossref or OpenAlex")
    return bibtex_from_paper(paper)
