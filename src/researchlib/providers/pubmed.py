from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from typing import Any

from ..http import HTTPClient
from ..models import Author, DiscoveryPage, PaperRecord, SearchFilters
from ..query import pubmed_query
from .base import Provider
from .utils import normalize_doi, normalize_pmcid, normalize_pmid, parse_author_spec, provenance, year_from


_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _parse_month(value: str | None) -> int | None:
    if not value:
        return None
    cleaned = value.strip()
    if cleaned.isdigit():
        num = int(cleaned)
        return num if 1 <= num <= 12 else None
    return _MONTHS.get(cleaned[:3].lower())


class PubMedProvider(Provider):
    name = "pubmed"
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

    def __init__(self, http: HTTPClient, per_page: int = 50):
        self.http, self.per_page = http, min(per_page, 200)

    def _common(self) -> dict[str, str]:
        values = {"tool": "researchlib", "email": os.getenv("CONTACT_EMAIL", "")}
        key = os.getenv("NCBI_API_KEY")
        if key:
            values["api_key"] = key
        return values

    def _interval(self) -> float:
        return 0.1 if os.getenv("NCBI_API_KEY") else 0.34

    def discover(
        self,
        query: str,
        filters: SearchFilters,
        cursor: str | None = None,
        *,
        per_page: int | None = None,
    ) -> DiscoveryPage:
        field = "Title" if filters.scope == "title" else ("Title/Abstract" if filters.scope == "title_abstract" else None)
        terms: list[str] = []
        if query and query.strip():
            terms.append(pubmed_query(query, field=field))
        terms.extend(f'"{mesh}"[MeSH Terms]' for mesh in filters.mesh)
        author_clauses: list[str] = []
        for raw_author in filters.effective_authors:
            spec = parse_author_spec(raw_author)
            if spec.kind == "openalex":
                continue
            if spec.kind == "orcid":
                author_clauses.append(f'"{spec.value}"[auid]')
            elif filters.author_role == "first":
                if spec.initials:
                    author_clauses.append(f'("{spec.value}"[1AU] OR "{spec.surname} {spec.initials}"[1AU])')
                else:
                    author_clauses.append(f'"{spec.value}"[1AU]')
            elif filters.author_role == "last":
                if spec.initials:
                    author_clauses.append(f'("{spec.value}"[LASTAU] OR "{spec.surname} {spec.initials}"[LASTAU])')
                else:
                    author_clauses.append(f'"{spec.value}"[LASTAU]')
            elif spec.initials:
                author_clauses.append(f'("{spec.value}"[FAU] OR "{spec.surname} {spec.initials}"[AU])')
            else:
                author_clauses.append(f'"{spec.value}"[AU]')
        if author_clauses:
            joiner = " AND " if filters.author_match == "all" else " OR "
            terms.append(joiner.join(author_clauses))
        journal_names = [v for v in filters.effective_venues if v.casefold() != "arxiv"]
        if len(journal_names) == 1:
            terms.append(f'"{journal_names[0]}"[Journal]')
        elif len(journal_names) > 1:
            terms.append(" OR ".join(f'"{v}"[Journal]' for v in journal_names))
        actual = " AND ".join(f"({term})" for term in terms)
        retmax = min(per_page or self.per_page, 200)
        params: dict[str, Any] = {
            **self._common(),
            "db": "pubmed",
            "term": actual,
            "retmode": "json",
            "sort": "pub_date" if filters.sort == "recent" else "relevance",
            "retmax": retmax,
            "retstart": int(cursor or 0),
        }
        start_date = filters.start_date or (f"{filters.from_year}-01-01" if filters.from_year else None)
        end_date = filters.end_date or (f"{filters.to_year}-12-31" if filters.to_year else None)
        if start_date or end_date:
            params.update({"datetype": "pdat", "mindate": start_date, "maxdate": end_date})
        search = self.http.get(
            self.name, f"{self.base}/esearch.fcgi", params=params, min_interval=self._interval()
        ).json()["esearchresult"]
        ids = search.get("idlist", [])
        records = []
        if ids:
            fetch_params = {**self._common(), "db": "pubmed", "id": ",".join(ids), "retmode": "xml"}
            response = self.http.get(
                self.name, f"{self.base}/efetch.fcgi", params=fetch_params, min_interval=self._interval()
            )
            records = self._parse_xml(response.content, int(cursor or 0))
        offset = int(cursor or 0) + len(ids)
        count = int(search.get("count", 0))
        next_cursor = str(offset) if offset < count and ids else None
        return DiscoveryPage(
            records=records,
            next_cursor=next_cursor,
            done=next_cursor is None,
            actual_query=actual,
            request_count=2 if ids else 1,
        )

    def enrich(self, identifiers: list[dict[str, str]]) -> list[PaperRecord]:
        ids = [item["pmid"] for item in identifiers if item.get("pmid")]
        if not ids:
            return []
        params = {**self._common(), "db": "pubmed", "id": ",".join(ids), "retmode": "xml"}
        response = self.http.get(
            self.name, f"{self.base}/efetch.fcgi", params=params, min_interval=self._interval()
        )
        return self._parse_xml(response.content, 0)

    @staticmethod
    def _text(element: ET.Element | None) -> str | None:
        if element is None:
            return None
        value = "".join(element.itertext()).strip()
        return value or None

    def _parse_xml(self, content: bytes, offset: int) -> list[PaperRecord]:
        root = ET.fromstring(content)
        records = []
        for index, article in enumerate(root.findall("PubmedArticle"), start=1):
            citation = article.find("MedlineCitation")
            node = citation.find("Article") if citation is not None else None
            if node is None:
                continue
            pmid = normalize_pmid(self._text(citation.find("PMID")))
            identifiers: dict[str, str | None] = {}
            # Only read the article's own PubmedData/ArticleIdList; never descend into
            # PubmedData/ReferenceList where cited papers have their own ArticleIdList.
            for aid in article.findall("PubmedData/ArticleIdList/ArticleId"):
                id_type = aid.attrib.get("IdType", "").lower()
                if id_type and id_type not in identifiers:
                    identifiers[id_type] = self._text(aid)
            if not identifiers.get("doi"):
                eloc = node.find("ELocationID[@EIdType='doi']")
                if eloc is not None:
                    identifiers["doi"] = self._text(eloc)
            abstract_parts = []
            for part in node.findall("Abstract/AbstractText"):
                text = self._text(part)
                if text:
                    label = part.attrib.get("Label")
                    abstract_parts.append(f"{label}: {text}" if label else text)
            author_values = []
            for author in node.findall("AuthorList/Author"):
                collective = self._text(author.find("CollectiveName"))
                name = collective or " ".join(
                    filter(None, [self._text(author.find("ForeName")), self._text(author.find("LastName"))])
                )
                orcid_node = author.find("Identifier[@Source='ORCID']")
                if name:
                    author_values.append(Author(name=name, orcid=self._text(orcid_node)))
            journal = self._text(node.find("Journal/Title"))
            date_node = node.find("Journal/JournalIssue/PubDate")
            year = year_from(
                (self._text(date_node.find("Year")) if date_node is not None else None)
                or (self._text(date_node.find("MedlineDate")) if date_node is not None else None)
            )
            month_num = _parse_month(self._text(date_node.find("Month")) if date_node is not None else None)
            day = self._text(date_node.find("Day")) if date_node is not None else None
            published_date = f"{year:04d}" if year else None
            if published_date and month_num is not None:
                published_date += f"-{month_num:02d}"
                if day and day.isdigit():
                    published_date += f"-{int(day):02d}"
            pub_types = [self._text(p) for p in node.findall("PublicationTypeList/PublicationType")]
            abstract = "\n".join(abstract_parts) or None
            records.append(PaperRecord(
                title=self._text(node.find("ArticleTitle")) or "[untitled]",
                authors=author_values,
                year=year,
                published_date=published_date,
                journal=journal,
                document_type=next((x for x in pub_types if x), None),
                doi=normalize_doi(identifiers.get("doi")),
                pmid=pmid,
                pmcid=normalize_pmcid(identifiers.get("pmc")),
                abstract=abstract,
                abstract_source=self.name if abstract else None,
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else None,
                publication_status="published",
                source=self.name,
                source_rank=offset + index,
                field_sources=provenance(
                    self.name,
                    title=self._text(node.find("ArticleTitle")),
                    authors=author_values,
                    year=year,
                    journal=journal,
                    doi=identifiers.get("doi"),
                    pmid=pmid,
                    pmcid=identifiers.get("pmc"),
                    abstract=abstract,
                ),
                raw={"identifiers": identifiers},
            ))
        return records
