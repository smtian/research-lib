from __future__ import annotations

import html
import re
import unicodedata
from datetime import date
from typing import Any

from ..models import Author

DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.I)
ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(.+)$", re.I)
ARXIV_URL_RE = re.compile(r"^https?://(?:export\.)?arxiv\.org/(?:abs|pdf)/([^?#]+?)(?:\.pdf)?$", re.I)


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    doi = DOI_PREFIX_RE.sub("", value.strip()).strip().lower()
    doi = doi.rstrip(" .,;:)\"'")
    return doi if re.fullmatch(r"10\.\d{1,9}/\S+", doi, flags=re.I) else None


def normalize_pmid(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().rstrip("/")
    if not raw:
        return None
    raw = re.sub(r"^https?://pubmed\.ncbi\.nlm\.nih\.gov/", "", raw, flags=re.I)
    raw = re.sub(r"^pmid:\s*", "", raw, flags=re.I)
    return raw if raw.isdigit() else None


def normalize_pmcid(value: Any) -> str | None:
    """Normalize PMCID across URLs, bare digits (OpenAlex), and versioned IDs to 'PMC<digits>'."""
    if value is None:
        return None
    raw = str(value).strip().rstrip("/")
    if not raw:
        return None
    raw = raw.rsplit("/", 1)[-1]
    raw = re.sub(r"^pmcid:\s*", "", raw, flags=re.I)
    raw = re.sub(r"\.\d+$", "", raw)  # strip version suffix such as PMC12345.1
    match = re.fullmatch(r"(?:pmc)?(\d+)", raw, re.I)
    return f"PMC{match.group(1)}" if match else None


def normalize_openalex_id(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().rstrip("/")
    if not raw:
        return None
    raw = raw.rsplit("/", 1)[-1]
    raw = re.sub(r"^openalex:\s*", "", raw, flags=re.I)
    return raw.upper() if re.fullmatch(r"W\d+", raw, re.I) else None


def normalize_arxiv_id(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    url_match = ARXIV_URL_RE.match(raw)
    if url_match:
        raw = url_match.group(1)
    else:
        raw = re.sub(r"^arxiv:\s*", "", raw, flags=re.I)
        doi_match = ARXIV_DOI_RE.match(raw)
        if doi_match:
            raw = doi_match.group(1)
    raw = re.sub(r"v\d+$", "", raw, flags=re.I).strip().lower()
    if re.fullmatch(r"\d{4}\.\d{4,5}", raw) or re.fullmatch(r"[a-z\-]+(?:\.[a-z\-]+)?/\d{7}", raw):
        return raw
    return None


def extract_arxiv_id(*, doi: str | None = None, url: str | None = None) -> str | None:
    if doi:
        normalized_doi = normalize_doi(doi)
        if normalized_doi:
            match = ARXIV_DOI_RE.match(normalized_doi)
            if match:
                return normalize_arxiv_id(match.group(1))
    if url:
        match = ARXIV_URL_RE.match(url.strip())
        if match:
            return normalize_arxiv_id(match.group(1))
    return None


def author_surname(name: str | None) -> str:
    """Extract normalized ASCII-folded surname from 'First Last', 'Last, First', or 'Last AB'."""
    if not name or not name.strip():
        return ""
    cleaned = name.strip()
    if "," in cleaned:
        candidate = cleaned.split(",", 1)[0].strip()
    else:
        tokens = cleaned.split()
        if not tokens:
            return ""
        # Europe PMC / Medline style: "Samayoa JA" or "Samayoa J" (trailing uppercase initials).
        if len(tokens) >= 2 and re.fullmatch(r"[A-Z]{1,3}", tokens[-1]):
            candidate = tokens[-2]
        else:
            candidate = tokens[-1]
    ascii_folded = unicodedata.normalize("NFKD", candidate).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", ascii_folded.lower())


def classify_identifier(identifier: str) -> tuple[str, str] | None:
    """Classify a DOI, PMID, OpenAlex work ID, or arXiv ID."""
    value = identifier.strip()
    if not value:
        return None
    doi = normalize_doi(value)
    if doi:
        return "doi", doi
    pmid = normalize_pmid(value)
    if pmid and re.fullmatch(r"(?:https?://pubmed\.ncbi\.nlm\.nih\.gov/|pmid:\s*)?\d+/?", value, re.I):
        return "pmid", pmid
    openalex_id = normalize_openalex_id(value)
    if openalex_id and re.fullmatch(r"(?:https?://openalex\.org/|openalex:\s*)?W\d+/?", value, re.I):
        return "openalex", openalex_id
    match = re.fullmatch(r"(?:https?://(?:export\.)?arxiv\.org/abs/|arxiv:)([\w.\-/]+)", value, re.I)
    if match:
        return "arxiv", re.sub(r"v\d+$", "", match.group(1))
    match = re.fullmatch(r"(\d{4}\.\d{4,5})(?:v\d+)?", value, re.I)
    if match:
        return "arxiv", match.group(1)
    return None


def parse_iso_date(value: str | None, *, field_name: str = "date") -> date | None:
    if value is None:
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"invalid {field_name}: expected YYYY-MM-DD, got {value!r}") from exc


def clean_text(value: str | None) -> str | None:
    if not value:
        return None
    text = re.sub(r"<[^>]+>", " ", html.unescape(value))
    return re.sub(r"\s+", " ", text).strip() or None


def year_from(value: Any) -> int | None:
    match = re.search(r"(?:19|20)\d{2}", str(value or ""))
    return int(match.group()) if match else None


def author_names(values: list[Any] | None, *, key: str = "display_name") -> list[Author]:
    result = []
    for item in values or []:
        if isinstance(item, str):
            name, orcid = item, None
        else:
            name, orcid = item.get(key) or item.get("name"), item.get("orcid")
        if name:
            result.append(Author(name=name, orcid=orcid))
    return result


def provenance(source: str, **fields: Any) -> dict[str, str]:
    return {name: source for name, value in fields.items() if value not in (None, "", [])}
