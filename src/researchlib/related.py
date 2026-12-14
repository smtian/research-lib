"""Live citation neighborhoods via OpenAlex; supports arbitrary IDs, direction, and sorting."""
from __future__ import annotations

import re
from typing import Literal

import httpx

from .http import HTTPClient
from .models import PaperRecord, RelatedPaperList, RelatedPapersResult
from .progress import ProgressCallback, emit_progress
from .providers.openalex import OpenAlexProvider
from .providers.utils import classify_identifier


def _failure(exc: Exception) -> str:
    # HTTP exceptions can include request URLs containing API keys or contact data.
    if isinstance(exc, httpx.HTTPStatusError):
        return f"OpenAlex HTTP {exc.response.status_code}"
    return f"{type(exc).__name__}: OpenAlex request or response processing failed"


def _sort_related(papers: list[PaperRecord], sort: str) -> list[PaperRecord]:
    if sort == "recent":
        return sorted(
            papers,
            key=lambda p: (
                p.published_date or (f"{p.year:04d}" if p.year else ""),
                p.citation_count if p.citation_count is not None else -1,
            ),
            reverse=True,
        )
    return sorted(
        papers,
        key=lambda p: (
            -(p.citation_count if p.citation_count is not None else -1),
            p.openalex_id or "",
        ),
    )


class RelatedPapersService:
    def __init__(self, http: HTTPClient):
        self.provider = OpenAlexProvider(http)

    def fetch(
        self,
        identifier: str,
        *,
        direction: Literal["both", "references", "citations"] = "both",
        sort: Literal["citations", "recent"] = "citations",
        limit: int = 10,
        from_year: int | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> RelatedPapersResult:
        clamped_limit = min(max(limit, 1), 100)
        if direction not in {"both", "references", "citations"}:
            return RelatedPapersResult(
                identifier=identifier, status="invalid", direction=direction, sort=sort,
                limit=clamped_limit, error="direction must be both, references, or citations",
            )
        if sort not in {"citations", "recent"}:
            return RelatedPapersResult(
                identifier=identifier, status="invalid", direction=direction, sort=sort,
                limit=clamped_limit, error="sort must be citations or recent",
            )

        classified = classify_identifier(identifier)
        if not classified:
            return RelatedPapersResult(
                identifier=identifier, status="invalid", direction=direction, sort=sort,
                limit=clamped_limit,
                error="invalid identifier: provide a DOI, OpenAlex ID (W...), PMID, or arXiv ID",
            )
        scheme, value = classified
        result = RelatedPapersResult(
            identifier=value if scheme == "doi" else f"{scheme}:{value}",
            doi=value if scheme == "doi" else None,
            openalex_id=value if scheme == "openalex" else None,
            status="error",
            direction=direction,
            sort=sort,
            limit=clamped_limit,
        )

        try:
            emit_progress(on_progress, f"Resolving {result.identifier} via OpenAlex...")
            paper = self.provider.resolve_identifier(scheme, value)
            if paper is None:
                result.status = "not_found"
                return result
            if not re.fullmatch(r"W\d+", paper.openalex_id or ""):
                raise ValueError("OpenAlex returned an invalid work identifier")
            if scheme == "doi" and paper.doi != value:
                raise ValueError("OpenAlex returned a mismatched DOI")
            if scheme == "openalex" and paper.openalex_id != value:
                raise ValueError("OpenAlex returned a mismatched work identifier")
            result.paper = paper
            result.doi = paper.doi or result.doi
            result.openalex_id = paper.openalex_id
        except Exception as exc:
            result.status = "error"
            result.failures[f"openalex:{scheme}"] = _failure(exc)
            return result

        relations: tuple[Literal["references", "citations"], ...] = (
            ("references", "citations") if direction == "both" else (direction,)
        )
        branches: list[RelatedPaperList] = []

        for relation in relations:
            branch = RelatedPaperList()
            setattr(result, relation, branch)
            branches.append(branch)
            try:
                emit_progress(on_progress, f"Fetching {relation} via OpenAlex...")
                records, total = self.provider.related_works(
                    paper.openalex_id, relation, clamped_limit, sort=sort, from_year=from_year
                )
                branch.total = total
                branch.raw_candidates = len(records)
                unique: dict[str, PaperRecord] = {}
                for record in records:
                    if not re.fullmatch(r"W\d+", record.openalex_id or ""):
                        raise ValueError("OpenAlex returned an invalid work identifier")
                    previous = unique.get(record.openalex_id)
                    if previous is None or (
                        record.citation_count is not None and (
                            previous.citation_count is None or record.citation_count > previous.citation_count
                        )
                    ):
                        unique[record.openalex_id] = record
                ordered = _sort_related(list(unique.values()), sort)
                branch.unique_candidates = len(ordered)
                branch.results = ordered[:clamped_limit]
                branch.returned = len(branch.results)
                branch.display_truncated = total > clamped_limit or len(ordered) > clamped_limit
                branch.candidates_truncated = len(branch.results) < min(total, clamped_limit)
                if branch.candidates_truncated:
                    branch.failures["openalex"] = "OpenAlex returned fewer unique works than the requested top N"
                branch.complete = not branch.candidates_truncated
            except Exception as exc:
                branch.candidates_truncated = True
                branch.failures["openalex"] = _failure(exc)
            branch.has_more = branch.candidates_truncated or branch.display_truncated
            result.failures.update({f"openalex:{relation}": message for message in branch.failures.values()})

        result.complete = all(branch.complete for branch in branches)
        result.status = "ok" if result.complete else "partial"
        return result
