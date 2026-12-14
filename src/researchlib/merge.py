"""Conservative, transitive identifier-based deduplication."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .models import PaperRecord
from .providers.utils import (
    ARXIV_DOI_RE,
    author_surname,
    extract_arxiv_id,
    normalize_arxiv_id,
    normalize_doi,
    normalize_openalex_id,
    normalize_pmcid,
    normalize_pmid,
)

ABSTRACT_AUTHORITY = {
    "pubmed": 100, "europe_pmc": 95, "openalex": 65,
    "crossref": 50, "arxiv": 45, "biorxiv": 45, "medrxiv": 45,
}
IDENTIFIERS = ("doi", "pmid", "pmcid", "arxiv_id", "openalex_id")


def normalize_title(title: str) -> str:
    value = unicodedata.normalize("NFKD", title).casefold()
    return " ".join(re.findall(r"[\w]+", value))


def _is_arxiv_doi(doi: str | None) -> bool:
    return bool(doi and ARXIV_DOI_RE.match(doi))


def _normalize_record_ids(record: PaperRecord) -> None:
    record.doi = normalize_doi(record.doi)
    record.published_doi = normalize_doi(record.published_doi)
    record.pmid = normalize_pmid(record.pmid)
    record.pmcid = normalize_pmcid(record.pmcid)
    record.openalex_id = normalize_openalex_id(record.openalex_id)
    record.arxiv_id = (
        normalize_arxiv_id(record.arxiv_id)
        or extract_arxiv_id(doi=record.doi, url=record.url)
    )


@dataclass
class MergedRecord:
    paper: PaperRecord
    sources: list[str] = field(default_factory=list)
    source_ranks: dict[str, int] = field(default_factory=dict)
    query_ranks: dict[str, int] = field(default_factory=dict)


def _identifier_keys(record: PaperRecord) -> list[str]:
    keys: list[str] = []
    for field_name in IDENTIFIERS:
        value = getattr(record, field_name)
        if value:
            keys.append(f"{field_name}:{str(value).strip().casefold()}")
    # Link preprint records with their published journal record via published_doi.
    if record.published_doi:
        pub_key = f"doi:{record.published_doi}"
        if pub_key not in keys:
            keys.append(pub_key)
    # Link arXiv records with OpenAlex/Crossref DataCite DOIs (10.48550/arxiv.<id>).
    if record.arxiv_id:
        arxiv_doi_key = f"doi:10.48550/arxiv.{record.arxiv_id.casefold()}"
        if arxiv_doi_key not in keys:
            keys.append(arxiv_doi_key)
    # Conservative title + first-author surname + year fallback (still guarded by _compatible).
    title = normalize_title(record.title)
    surname = author_surname(record.authors[0].name) if record.authors else ""
    if len(title) >= 20 and surname and record.year:
        keys.append(f"fallback:{title}|{surname}|{record.year}")
    elif not keys and len(title) >= 15 and surname and record.year:
        keys.append(f"fallback:{title}|{surname}|{record.year}")
    return keys


def _abstract_score(record: PaperRecord) -> float:
    if not record.abstract:
        return -1
    source = record.abstract_source or record.source
    return ABSTRACT_AUTHORITY.get(source, 0) + min(len(record.abstract) / 1000, 5)


def _compatible(left: dict[str, set[str]], right: dict[str, set[str]]) -> bool:
    """Refuse a link when both groups have contradictory strong IDs."""
    for scheme in IDENTIFIERS:
        a, b = left.get(scheme, set()), right.get(scheme, set())
        if a and b and a.isdisjoint(b):
            return False
    return True


def merge_records(records: list[PaperRecord]) -> list[MergedRecord]:
    if not records:
        return []
    copies = [record.model_copy(deep=True) for record in records]
    for record in copies:
        _normalize_record_ids(record)

    parent = list(range(len(copies)))
    keys_for: list[dict[str, set[str]]] = []
    for record in copies:
        identifiers: dict[str, set[str]] = {}
        for key in _identifier_keys(record):
            scheme, value = key.split(":", 1)
            identifiers.setdefault(scheme, set()).add(value)
        keys_for.append(identifiers)

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> bool:
        a, b = find(i), find(j)
        if a == b:
            return True
        if not _compatible(keys_for[a], keys_for[b]):
            return False
        parent[b] = a
        for scheme, values in keys_for[b].items():
            keys_for[a].setdefault(scheme, set()).update(values)
        return True

    indexed: dict[str, list[int]] = {}
    for i, record in enumerate(copies):
        for key in _identifier_keys(record):
            for previous in indexed.get(key, []):
                union(i, previous)
            indexed.setdefault(key, []).append(i)

    grouped: dict[int, MergedRecord] = {}
    for i, record in enumerate(copies):
        root = find(i)
        if root not in grouped:
            grouped[root] = MergedRecord(paper=record)
        else:
            _merge_into(grouped[root].paper, record)
        target = grouped[root]
        if record.source not in target.sources:
            target.sources.append(record.source)
        rank = record.source_rank if record.source_rank is not None else 1
        target.source_ranks[record.source] = min(target.source_ranks.get(record.source, rank), rank)
        for query_key, query_rank in record.query_ranks.items():
            target.query_ranks[query_key] = min(target.query_ranks.get(query_key, query_rank), query_rank)
    return list(grouped.values())


def _author_richness(authors) -> tuple[int, int]:
    return (len(authors), sum(len(a.name) for a in authors))


def _merge_into(current: PaperRecord, incoming: PaperRecord) -> None:
    # Promote a preprint record when merged with its published journal version.
    if current.publication_status == "preprint" and incoming.publication_status == "published":
        current.publication_status = "published"
        current.field_sources["publication_status"] = incoming.source
        if incoming.journal and incoming.journal.casefold() not in {"arxiv", "biorxiv", "medrxiv"}:
            current.journal = incoming.journal
            current.field_sources["journal"] = incoming.source
        if incoming.doi and not _is_arxiv_doi(incoming.doi):
            current.doi = incoming.doi
            current.field_sources["doi"] = incoming.source
        if incoming.document_type and incoming.document_type != "preprint":
            current.document_type = incoming.document_type
            current.field_sources["document_type"] = incoming.source

    # Prefer publisher DOI over synthetic arXiv DataCite DOI when both exist.
    if _is_arxiv_doi(current.doi) and incoming.doi and not _is_arxiv_doi(incoming.doi):
        current.doi = incoming.doi
        current.field_sources["doi"] = incoming.source

    # Prefer cleaner title without PubMed's trailing period when normalized titles match.
    if (
        current.title.endswith(".")
        and incoming.title
        and not incoming.title.endswith(".")
        and normalize_title(current.title) == normalize_title(incoming.title)
    ):
        current.title = incoming.title
        current.field_sources["title"] = incoming.source

    # Prefer clean journal name over PubMed parenthetical disambiguator, e.g. "Bioinformatics (Oxford, England)".
    if (
        current.journal
        and incoming.journal
        and current.journal.endswith(")")
        and not incoming.journal.endswith(")")
        and current.journal.casefold().startswith(incoming.journal.casefold() + " (")
    ):
        current.journal = incoming.journal
        current.field_sources["journal"] = incoming.source

    for name in (
        "year", "published_date", "journal", "document_type", "doi", "pmid", "pmcid",
        "arxiv_id", "openalex_id", "url", "oa_url", "publication_status",
        "preprint_version", "published_doi",
    ):
        if getattr(current, name) is None and getattr(incoming, name) is not None:
            setattr(current, name, getattr(incoming, name))
            current.field_sources[name] = incoming.source

    if incoming.citation_count is not None and (
        current.citation_count is None or incoming.citation_count > current.citation_count
    ):
        current.citation_count = incoming.citation_count
        current.field_sources["citation_count"] = incoming.source

    if _author_richness(incoming.authors) > _author_richness(current.authors):
        current.authors = incoming.authors
        current.field_sources["authors"] = incoming.source

    if _abstract_score(incoming) > _abstract_score(current):
        current.abstract = incoming.abstract
        current.abstract_source = incoming.abstract_source or incoming.source
        current.field_sources["abstract"] = incoming.abstract_source or incoming.source
