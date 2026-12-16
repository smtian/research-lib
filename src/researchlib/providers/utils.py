from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

from ..models import Author

DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.I)
ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(.+)$", re.I)
ARXIV_URL_RE = re.compile(r"^https?://(?:export\.)?arxiv\.org/(?:abs|pdf)/([^?#]+?)(?:\.pdf)?$", re.I)
ORCID_RE = re.compile(r"^(?:https?://orcid\.org/|orcid:\s*)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])/?$", re.I)
OPENALEX_AUTHOR_RE = re.compile(r"^(?:https?://openalex\.org/|openalex:\s*)?(A\d+)/?$", re.I)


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


def normalize_orcid(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    match = ORCID_RE.fullmatch(raw)
    return match.group(1).upper() if match else None


def normalize_openalex_author_id(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    match = OPENALEX_AUTHOR_RE.fullmatch(raw)
    return match.group(1).upper() if match else None


def _ascii_fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


@dataclass(frozen=True)
class AuthorSpec:
    raw: str
    kind: str  # "orcid" | "openalex" | "name"
    value: str
    surname: str = ""
    given_tokens: tuple[str, ...] = ()
    initials: str = ""


def _parse_name_parts(name: str) -> tuple[str, tuple[str, ...], str]:
    """Parse 'First Middle Last', 'Last, First Middle', or 'Last FM' into (surname, given_tokens, initials)."""
    folded = _ascii_fold(name).strip()
    if not folded:
        return "", (), ""
    if "," in folded:
        left, right = folded.split(",", 1)
        surname_raw = left.strip()
        given_raw = right.strip()
        given_words = [w.lower() for w in re.findall(r"[A-Za-z]+", given_raw)]
    else:
        tokens = [t for t in folded.split() if t]
        if len(tokens) == 1:
            surname_raw = tokens[0]
            given_words = []
        elif len(tokens) >= 2 and re.fullmatch(r"[A-Z]{1,3}", tokens[-1]):
            # Europe PMC / Medline style: "Coelho LP" or "Samayoa JA"
            surname_raw = tokens[-2]
            given_words = list(tokens[-1].lower())
        else:
            surname_raw = tokens[-1]
            given_words = [w.lower() for w in re.findall(r"[A-Za-z]+", " ".join(tokens[:-1]))]
    surname = re.sub(r"[^a-z0-9]", "", surname_raw.lower())
    initials = "".join(w[0] for w in given_words if w)
    return surname, tuple(given_words), initials


def parse_author_spec(raw: str) -> AuthorSpec:
    cleaned = " ".join(raw.strip().split())
    orcid = normalize_orcid(cleaned)
    if orcid:
        return AuthorSpec(raw=cleaned, kind="orcid", value=orcid)
    oa_id = normalize_openalex_author_id(cleaned)
    if oa_id:
        return AuthorSpec(raw=cleaned, kind="openalex", value=oa_id)
    surname, given_tokens, initials = _parse_name_parts(cleaned)
    return AuthorSpec(
        raw=cleaned,
        kind="name",
        value=_ascii_fold(cleaned),
        surname=surname,
        given_tokens=given_tokens,
        initials=initials,
    )


def author_name_matches(candidate_name: str, spec: AuthorSpec) -> bool:
    """Match an author name tolerating initials, middle names, accents, and 'Last, First' order."""
    if spec.kind != "name" or not spec.surname:
        return False
    cand_surname, cand_given, cand_initials = _parse_name_parts(candidate_name)
    if not cand_surname:
        return False
    # Support exact surname match or hyphenated/compound tail match (e.g. "Fuente-Nunez" vs "Nunez").
    cand_folded = re.sub(r"[^a-z0-9]", "", _ascii_fold(candidate_name).lower())
    if cand_surname != spec.surname and not (len(spec.surname) >= 4 and cand_surname.endswith(spec.surname)):
        if not (len(spec.surname) >= 5 and spec.surname in cand_folded and not spec.given_tokens):
            return False
    if not spec.given_tokens:
        return True
    if not cand_given:
        return True
    # First given token / initial must be compatible.
    q_first = spec.given_tokens[0]
    c_first = cand_given[0]
    if q_first[0] != c_first[0]:
        return False
    if len(q_first) > 1 and len(c_first) > 1 and not (c_first.startswith(q_first) or q_first.startswith(c_first)):
        return False
    # If both have a second given token/initial, ensure no contradiction.
    if len(spec.given_tokens) >= 2 and len(cand_given) >= 2:
        q_second, c_second = spec.given_tokens[1], cand_given[1]
        if q_second[0] != c_second[0]:
            return False
    return True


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
            name, orcid, is_corr = item, None, False
        else:
            name = item.get(key) or item.get("name")
            orcid = normalize_orcid(item.get("orcid")) or item.get("orcid")
            is_corr = bool(item.get("is_corresponding", False))
        if name:
            result.append(Author(name=name, orcid=orcid, is_corresponding=is_corr))
    return result


def provenance(source: str, **fields: Any) -> dict[str, str]:
    return {name: source for name, value in fields.items() if value not in (None, "", [])}
