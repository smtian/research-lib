from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

import httpx

from ..http import HTTPClient
from ..models import Author, DiscoveryPage, PaperRecord, SearchFilters
from ..query import plain_query
from ..venues import normalize_issn
from .base import Provider
from .utils import clean_text, extract_arxiv_id, normalize_doi, parse_author_spec, provenance


class CrossrefProvider(Provider):
    name = "crossref"
    url = "https://api.crossref.org/works"

    def __init__(self, http: HTTPClient, per_page: int = 60):
        self.http, self.per_page = http, min(per_page, 1000)

    def _headers(self) -> dict[str, str]:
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
        rows = min(per_page or self.per_page, 1000)
        has_query = bool(query and query.strip())
        author_specs = [parse_author_spec(a) for a in filters.effective_authors]
        name_authors = [s.value for s in author_specs if s.kind == "name"]
        orcid_authors = [s.value for s in author_specs if s.kind == "orcid"]
        journal_names = [v for v in filters.effective_venues if v.casefold() != "arxiv"]
        # Crossref's query.author and query.container-title are soft relevance queries, not strict filters.
        # Combining them with sort=published floods page 1 with unrelated recent works sharing a surname/word.
        has_soft_filter = bool(name_authors or (journal_names and not filters.venue_issns))
        use_offset = (
            not has_soft_filter
            and (
                filters.sort == "recent"
                or (not has_query and filters.sort in {"relevance", "balanced"})
            )
        )
        params: dict[str, Any] = {
            "rows": rows,
            "select": "DOI,title,subtitle,author,published,published-print,published-online,container-title,type,abstract,URL,ISSN",
        }
        offset = int(cursor or 0) if use_offset else 0
        if use_offset:
            # Crossref rejects combining `cursor=*` with `sort=published`
            # (400 sort-criteria-incompatible-with-cursor); use offset pagination instead.
            params["offset"] = offset
            params["sort"] = "published"
            params["order"] = "desc"
        else:
            params["cursor"] = cursor or "*"
        if has_query:
            query_param = "query.title" if filters.scope == "title" else "query.bibliographic"
            params[query_param] = plain_query(query)
        if name_authors:
            params["query.author"] = " ".join(name_authors)
        if journal_names and not filters.venue_issns:
            params["query.container-title"] = " ".join(journal_names)
        clauses = []
        start_date = filters.start_date or (f"{filters.from_year}-01-01" if filters.from_year else None)
        end_date = filters.end_date or (f"{filters.to_year}-12-31" if filters.to_year else None)
        if start_date:
            clauses.append(f"from-pub-date:{start_date}")
        if end_date:
            clauses.append(f"until-pub-date:{end_date}")
        for orcid in orcid_authors:
            clauses.append(f"orcid:{orcid}")
        for issn in filters.venue_issns:
            clauses.append(f"issn:{issn}")
        if not filters.include_preprints:
            clauses.append("type:journal-article")
        if clauses:
            params["filter"] = ",".join(clauses)
        message = self.http.get(
            self.name, self.url, params=params, headers=self._headers(), min_interval=0.05
        ).json()["message"]
        items = message.get("items", [])
        records = [self._parse(item, i + 1) for i, item in enumerate(items)]
        if use_offset:
            total = message.get("total-results")
            next_offset = offset + len(records)
            has_more_offset = bool(records) and len(records) >= rows and next_offset < 10000
            if isinstance(total, int) and next_offset >= total:
                has_more_offset = False
            next_cursor = str(next_offset) if has_more_offset else None
        else:
            next_cursor = message.get("next-cursor")
        return DiscoveryPage(
            records=records,
            next_cursor=next_cursor,
            done=not records or not next_cursor or next_cursor == cursor,
            actual_query=query,
        )

    def enrich(self, identifiers: list[dict[str, str]]) -> list[PaperRecord]:
        records = []
        for ids in identifiers:
            if not ids.get("doi"):
                continue
            try:
                message = self.http.get(
                    self.name,
                    f"{self.url}/{quote(ids['doi'], safe='')}",
                    headers=self._headers(),
                    min_interval=0.05,
                ).json()["message"]
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    continue
                raise
            records.append(self._parse(message, None))
        return records

    def track_venue(
        self,
        issn: str | Sequence[str],
        start_date: str,
        end_date: str,
        *,
        cursor: str | None = None,
        from_index_date: str | None = None,
        rows: int | None = None,
        query: str | None = None,
        scope: str = "title_abstract",
        article_types: str = "articles",
    ) -> DiscoveryPage:
        raw_issns = [issn] if isinstance(issn, str) else list(issn)
        issns = list(dict.fromkeys(code.strip() for code in raw_issns if code and code.strip()))
        if not issns:
            raise ValueError("at least one ISSN is required")
        # Query /works with repeated issn: filters (OR semantics) instead of /journals/{issn}/works,
        # which 404s for valid online/print ISSNs a publisher did not register under /journals.
        clauses = [
            *(f"issn:{code}" for code in issns),
            f"from-pub-date:{start_date}",
            f"until-pub-date:{end_date}",
        ]
        if article_types == "articles":
            clauses.append("type:journal-article")
        if from_index_date:
            clauses.append(f"from-index-date:{from_index_date}")
        effective_rows = min(rows or self.per_page, 1000)
        offset = int(cursor or 0)
        # Crossref rejects combining `cursor=*` with `sort=published`
        # (400 sort-criteria-incompatible-with-cursor); use offset pagination instead.
        params: dict[str, Any] = {
            "rows": effective_rows,
            "offset": offset,
            "filter": ",".join(clauses),
            "sort": "published",
            "order": "desc",
            "select": "DOI,title,subtitle,author,published,published-print,published-online,container-title,type,abstract,URL,ISSN,indexed",
        }
        if query and query.strip():
            query_param = "query.title" if scope == "title" else "query.bibliographic"
            params[query_param] = plain_query(query)
        message = self.http.get(
            self.name, self.url, params=params, headers=self._headers(), min_interval=0.05
        ).json()["message"]
        items = message.get("items", [])
        records = [self._parse(item, index + 1) for index, item in enumerate(items)]
        total = message.get("total-results")
        next_offset = offset + len(records)
        has_more_offset = bool(records) and len(records) >= effective_rows and next_offset < 10000
        if isinstance(total, int) and next_offset >= total:
            has_more_offset = False
        next_cursor = str(next_offset) if has_more_offset else None
        actual = f"ISSN:{'|'.join(issns)} FILTER:{','.join(clauses)}"
        return DiscoveryPage(
            records=records,
            next_cursor=next_cursor,
            done=not records or not next_cursor or next_cursor == cursor,
            actual_query=actual,
        )

    @staticmethod
    def _published_date(item: dict[str, Any]) -> str | None:
        for key in ("published-online", "published-print", "published", "issued"):
            parts = (item.get(key) or {}).get("date-parts") or []
            if parts and parts[0]:
                return "-".join(
                    f"{int(part):0{4 if index == 0 else 2}d}" for index, part in enumerate(parts[0][:3])
                )
        return None

    @staticmethod
    def _date_year(item: dict[str, Any]) -> int | None:
        for key in ("published-print", "published-online", "published", "issued"):
            parts = item.get(key, {}).get("date-parts", [])
            if parts and parts[0]:
                return parts[0][0]
        return None

    @staticmethod
    def _compose_title(item: dict[str, Any]) -> str | None:
        titles = item.get("title") or []
        subtitles = item.get("subtitle") or []
        main = clean_text(titles[0]) if titles else None
        sub = clean_text(subtitles[0]) if subtitles else None
        if not main:
            return sub
        if not sub:
            return main
        if sub.casefold() in main.casefold():
            return main
        sep = " " if main[-1] in ":?!—–" else ": "
        return f"{main}{sep}{sub}"

    def _parse(self, item: dict[str, Any], rank: int | None) -> PaperRecord:
        authors = []
        for author in item.get("author") or []:
            name = author.get("name") or " ".join(filter(None, [author.get("given"), author.get("family")]))
            if name:
                authors.append(Author(name=name, orcid=author.get("ORCID")))
        title = self._compose_title(item)
        containers = item.get("container-title") or []
        journal = clean_text(containers[0]) if containers else None
        journal_issns = list(dict.fromkeys(
            norm
            for raw_issn in (item.get("ISSN") or [])
            if (norm := normalize_issn(str(raw_issn))) is not None
        ))
        abstract = clean_text(item.get("abstract"))
        doc_type = item.get("type")
        doi = normalize_doi(item.get("DOI"))
        arxiv_id = extract_arxiv_id(doi=doi, url=item.get("URL"))
        pub_status = "preprint" if doc_type == "posted-content" else ("published" if self._date_year(item) else None)
        return PaperRecord(
            title=title or "[untitled]",
            authors=authors,
            year=self._date_year(item),
            published_date=self._published_date(item),
            journal=journal,
            journal_issns=journal_issns,
            document_type=doc_type,
            doi=doi,
            arxiv_id=arxiv_id,
            abstract=abstract,
            abstract_source=self.name if abstract else None,
            url=item.get("URL"),
            publication_status=pub_status,
            source=self.name,
            source_rank=rank,
            field_sources=provenance(
                self.name,
                title=title,
                authors=authors,
                year=self._date_year(item),
                journal=journal,
                doi=item.get("DOI"),
                abstract=abstract,
            ),
            raw=item,
        )
