"""Stateless Markdown and BibTeX formatters for CLI output."""
from __future__ import annotations

import re
from typing import Any

from .providers.utils import author_surname


def _author_display(paper: dict[str, Any]) -> str | None:
    authors = paper.get("authors")
    if isinstance(authors, list) and authors:
        names = [a["name"] if isinstance(a, dict) else str(a) for a in authors if a]
        if len(names) == 1:
            return names[0]
        if len(names) == 2:
            return f"{names[0]} & {names[1]}"
        return f"{names[0]} et al."
    return paper.get("first_author")


def _first_author_name(paper: dict[str, Any]) -> str | None:
    authors = paper.get("authors")
    if isinstance(authors, list) and authors:
        first = authors[0]
        return first["name"] if isinstance(first, dict) else str(first)
    return paper.get("first_author")


def _identifier_parts(paper: dict[str, Any]) -> list[str]:
    parts = []
    if paper.get("doi"):
        parts.append(f"DOI: {paper['doi']}")
    if paper.get("arxiv_id"):
        parts.append(f"arXiv: {paper['arxiv_id']}")
    if paper.get("pmid"):
        parts.append(f"PMID: {paper['pmid']}")
    if paper.get("openalex_id"):
        parts.append(f"OpenAlex: {paper['openalex_id']}")
    return parts


def format_markdown(
    papers: list[dict[str, Any]],
    *,
    heading: str | None = None,
    include_abstract: bool = False,
) -> str:
    lines: list[str] = []
    if heading:
        lines.append(f"## {heading}")
        lines.append("")
    for index, item in enumerate(papers, 1):
        paper = item.get("paper") or item.get("record") or item
        title = paper.get("title") or "[untitled]"
        url = paper.get("url") or paper.get("oa_url")
        title_md = f"[{title}]({url})" if url else title
        lines.append(f"{index}. **{title_md}**")
        meta = []
        author = _author_display(paper)
        if author:
            meta.append(author)
        if paper.get("journal"):
            meta.append(f"*{paper['journal']}*")
        when = paper.get("published_date") or (str(paper["year"]) if paper.get("year") else None)
        if when:
            meta.append(when)
        if paper.get("citation_count") is not None:
            meta.append(f"citations: {paper['citation_count']}")
        if item.get("score") is not None:
            meta.append(f"score: {item['score']:.4f}")
        if meta:
            lines.append(f"   - {' · '.join(meta)}")
        ids = _identifier_parts(paper)
        if ids:
            lines.append(f"   - {' | '.join(ids)}")
        if include_abstract and paper.get("abstract"):
            lines.append(f"   - Abstract: {paper['abstract']}")
    return "\n".join(lines)


def _bib_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("&", "\\&")
        .replace("%", "\\%")
    )


def _bib_title(title: str) -> str:
    cleaned = title.strip()
    if cleaned.endswith(".") and not cleaned.endswith("..."):
        cleaned = cleaned[:-1].rstrip()
    return _bib_escape(cleaned or "[untitled]")


def _citekey(paper: dict[str, Any], used: set[str]) -> str:
    surname = author_surname(_first_author_name(paper)) or "paper"
    year = str(paper.get("year") or "nd")
    words = [
        w.lower()
        for w in re.findall(r"[a-zA-Z]{3,}", paper.get("title") or "")
        if w.lower() not in {"the", "and", "for", "with", "from", "using"}
    ]
    slug = words[0] if words else "work"
    base = f"{surname}{year}{slug}"
    key = base
    suffix = 2
    while key in used:
        key = f"{base}{suffix}"
        suffix += 1
    used.add(key)
    return key


def format_bibtex(papers: list[dict[str, Any]]) -> str:
    used: set[str] = set()
    entries: list[str] = []
    for item in papers:
        paper = item.get("paper") or item.get("record") or item
        is_preprint = paper.get("publication_status") == "preprint" or paper.get("document_type") == "preprint"
        entry_type = "misc" if is_preprint else "article"
        key = _citekey(paper, used)
        fields: list[tuple[str, str]] = []
        authors = paper.get("authors")
        if isinstance(authors, list) and authors:
            names = [a["name"] if isinstance(a, dict) else str(a) for a in authors if a]
            fields.append(("author", " and ".join(names)))
        elif paper.get("first_author"):
            fields.append(("author", str(paper["first_author"])))
        fields.append(("title", f"{{{_bib_title(paper.get('title') or '[untitled]')}}}"))
        if paper.get("journal") and not is_preprint:
            fields.append(("journal", _bib_escape(paper["journal"])))
        if paper.get("year"):
            fields.append(("year", str(paper["year"])))
        if paper.get("doi"):
            fields.append(("doi", paper["doi"]))
        if paper.get("arxiv_id"):
            fields.append(("eprint", paper["arxiv_id"]))
            fields.append(("archivePrefix", "arXiv"))
        url = paper.get("url") or paper.get("oa_url")
        if url:
            fields.append(("url", url))
        body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
        entries.append(f"@{entry_type}{{{key},\n{body}\n}}")
    return "\n\n".join(entries)
