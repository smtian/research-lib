from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET

from ..http import HTTPClient
from ..models import Author, DiscoveryPage, PaperRecord, SearchFilters
from ..query import arxiv_query
from .base import Provider
from .utils import clean_text, normalize_doi, parse_author_spec, provenance, year_from

ATOM = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


class ArxivProvider(Provider):
    name = "arxiv"
    url = "https://export.arxiv.org/api/query"

    def __init__(self, http: HTTPClient, page_size: int = 60, min_interval: float = 3.0):
        self.http = http
        self.page_size = min(max(page_size, 1), 2000)
        self.min_interval = max(min_interval, 3.0)

    @staticmethod
    def _headers() -> dict[str, str]:
        email = os.getenv("CONTACT_EMAIL")
        agent = "researchlib/0.4"
        if email:
            agent += f" (mailto:{email})"
        return {"User-Agent": agent}

    def discover(
        self,
        query: str,
        filters: SearchFilters,
        cursor: str | None = None,
        *,
        per_page: int | None = None,
    ) -> DiscoveryPage:
        clauses: list[str] = []
        has_query = bool(query and query.strip())
        if has_query:
            compiled = arxiv_query(query, field="ti" if filters.scope == "title" else "all")
            if compiled:
                clauses.append(f"({compiled})")
        if filters.category:
            cats = [c.strip() for c in filters.category.split(",") if c.strip()]
            if len(cats) == 1:
                clauses.append(f"cat:{cats[0]}")
            elif cats:
                clauses.append("(" + " OR ".join(f"cat:{c}" for c in cats) + ")")
        author_clauses = [
            f'au:"{spec.value}"'
            for raw_author in filters.effective_authors
            if (spec := parse_author_spec(raw_author)).kind == "name"
        ]
        if len(author_clauses) == 1:
            clauses.append(author_clauses[0])
        elif len(author_clauses) > 1:
            joiner = " AND " if filters.author_match == "all" else " OR "
            clauses.append("(" + joiner.join(author_clauses) + ")")
        start_date = filters.start_date or (f"{filters.from_year}-01-01" if filters.from_year else None)
        end_date = filters.end_date or (f"{filters.to_year}-12-31" if filters.to_year else None)
        if start_date or end_date:
            start = (start_date or "1900-01-01").replace("-", "") + "0000"
            end = (end_date or "2999-12-31").replace("-", "") + "2359"
            clauses.append(f"submittedDate:[{start} TO {end}]")
        actual = " AND ".join(clauses) if clauses else "all:*"
        start_index = int(cursor or 0)
        max_results = min(max(per_page or self.page_size, 1), 2000)
        sort_by = (
            "submittedDate"
            if (
                filters.sort == "recent"
                or filters.start_date
                or filters.end_date
                or (not has_query and filters.sort in {"relevance", "balanced"})
            )
            else "relevance"
        )
        response = self.http.get(
            self.name,
            self.url,
            params={
                "search_query": actual,
                "start": start_index,
                "max_results": max_results,
                "sortBy": sort_by,
                "sortOrder": "descending",
            },
            headers=self._headers(),
            min_interval=self.min_interval,
        )
        records = self._parse(response.content, start_index)
        next_cursor = str(start_index + len(records)) if len(records) == max_results else None
        return DiscoveryPage(records=records, next_cursor=next_cursor, done=next_cursor is None, actual_query=actual)

    def enrich(self, identifiers: list[dict[str, str]]) -> list[PaperRecord]:
        ids = [item["arxiv"] for item in identifiers if item.get("arxiv")]
        if not ids:
            return []
        response = self.http.get(
            self.name,
            self.url,
            params={"id_list": ",".join(ids), "max_results": len(ids)},
            headers=self._headers(),
            min_interval=self.min_interval,
        )
        return self._parse(response.content, 0)

    def _parse(self, content: bytes, offset: int) -> list[PaperRecord]:
        root = ET.fromstring(content)
        records = []
        for rank, entry in enumerate(root.findall("atom:entry", ATOM), start=offset + 1):
            identifier_url = (entry.findtext("atom:id", default="", namespaces=ATOM)).strip()
            identifier = identifier_url.rsplit("/", 1)[-1]
            match = re.match(r"(.+?)(?:v(\d+))?$", identifier)
            arxiv_id = match.group(1) if match else identifier
            version = match.group(2) if match and match.group(2) else "1"
            title = clean_text(entry.findtext("atom:title", namespaces=ATOM)) or "[untitled]"
            abstract = clean_text(entry.findtext("atom:summary", namespaces=ATOM))
            published = entry.findtext("atom:published", namespaces=ATOM)
            updated = entry.findtext("atom:updated", namespaces=ATOM)
            doi = normalize_doi(entry.findtext("arxiv:doi", namespaces=ATOM))
            authors = [
                Author(name=name)
                for author in entry.findall("atom:author", ATOM)
                if (name := clean_text(author.findtext("atom:name", namespaces=ATOM)))
            ]
            records.append(PaperRecord(
                title=title,
                authors=authors,
                year=year_from(published),
                published_date=published[:10] if published else None,
                journal="arXiv",
                document_type="preprint",
                doi=None,
                arxiv_id=arxiv_id,
                abstract=abstract,
                abstract_source=self.name if abstract else None,
                url=identifier_url or None,
                publication_status="preprint",
                source=self.name,
                source_rank=rank,
                preprint_version=version,
                published_doi=doi,
                field_sources=provenance(
                    self.name,
                    title=title,
                    authors=authors,
                    year=published,
                    arxiv_id=arxiv_id,
                    abstract=abstract,
                ),
                raw={"version": version, "published": published, "updated": updated},
            ))
        return records
