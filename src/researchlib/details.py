"""On-demand metadata and abstract retrieval with per-identifier failure attribution."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .http import HTTPClient
from .merge import merge_records
from .models import PaperRecord
from .progress import ProgressCallback, emit_progress
from .providers.arxiv import ArxivProvider
from .providers.crossref import CrossrefProvider
from .providers.europe_pmc import EuropePMCProvider
from .providers.openalex import OpenAlexProvider
from .providers.pubmed import PubMedProvider
from .providers.utils import classify_identifier


def compact_paper(paper: PaperRecord, *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a token-efficient paper summary, omitting null fields."""
    primary_id = (
        paper.doi
        or (f"pmid:{paper.pmid}" if paper.pmid else None)
        or (f"arxiv:{paper.arxiv_id}" if paper.arxiv_id else None)
        or (f"openalex:{paper.openalex_id}" if paper.openalex_id else None)
    )
    payload: dict[str, Any] = {
        "id": primary_id,
        "title": paper.title,
        "year": paper.year,
        "published_date": paper.published_date,
        "first_author": paper.authors[0].name if paper.authors else None,
        "journal": paper.journal,
        "citation_count": paper.citation_count,
        "doi": paper.doi,
        "pmid": paper.pmid,
        "arxiv_id": paper.arxiv_id,
        "openalex_id": paper.openalex_id,
        "url": paper.url or paper.oa_url,
        "oa_url": paper.oa_url if paper.oa_url and paper.oa_url != paper.url else None,
        "abstract_available": bool(paper.abstract),
        "publication_status": paper.publication_status,
        "published_doi": paper.published_doi,
    }
    if extra:
        payload.update(extra)
    return {k: v for k, v in payload.items() if v is not None}


class DetailsService:
    def __init__(self, http: HTTPClient):
        self.http = http

    @staticmethod
    def classify(identifier: str) -> tuple[str, str] | None:
        return classify_identifier(identifier)

    def fetch(
        self,
        identifiers: list[str],
        *,
        max_items: int = 15,
        output: str = "full",
        on_progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        if not 1 <= len(identifiers) <= max_items:
            return {"status": "invalid", "error": f"provide 1 to {max_items} identifiers"}
        if output not in {"full", "compact"}:
            return {"status": "invalid", "error": "output must be full or compact"}

        unique = list(dict.fromkeys(value.strip() for value in identifiers if value.strip()))
        if not unique:
            return {"status": "invalid", "error": f"provide 1 to {max_items} non-empty identifiers"}

        invalid: list[str] = []
        valid: dict[str, tuple[str, str]] = {}
        seen_normalized: set[tuple[str, str]] = set()
        for value in unique:
            parsed = self.classify(value)
            if parsed is None:
                invalid.append(value)
            elif parsed not in seen_normalized:
                seen_normalized.add(parsed)
                valid[value] = parsed

        if not valid:
            return {
                "status": "invalid",
                "results": [],
                "invalid": invalid,
                "not_found": [],
                "unresolved": [],
                "failures": {},
                "complete": False,
            }

        records: list[PaperRecord] = []
        failures: dict[str, str] = {}
        failed_for_id: dict[str, list[str]] = {orig: [] for orig in valid}

        # Each job records which requested IDs depend on it so failures are attributed per ID.
        jobs: list[tuple[str, str, Any, list[dict[str, str]], list[str]]] = []
        pmid_originals = [orig for orig, (scheme, _) in valid.items() if scheme == "pmid"]
        if pmid_originals:
            pmid_payload = [{"pmid": valid[orig][1]} for orig in pmid_originals]
            jobs.append(("pubmed", "batch", PubMedProvider(self.http).enrich, pmid_payload, pmid_originals))

        for original, (scheme, ident) in valid.items():
            data = [{scheme: ident}]
            if scheme == "doi":
                jobs.append(("openalex", original, OpenAlexProvider(self.http, 1).enrich, data, [original]))
                jobs.append(("europe_pmc", original, EuropePMCProvider(self.http, 1).enrich, data, [original]))
                jobs.append(("crossref", original, CrossrefProvider(self.http, 1).enrich, data, [original]))
            elif scheme == "openalex":
                jobs.append(("openalex", original, OpenAlexProvider(self.http, 1).enrich, data, [original]))
            elif scheme == "arxiv":
                jobs.append(("arxiv", original, ArxivProvider(self.http).enrich, data, [original]))

        total_jobs = len(jobs)
        emit_progress(on_progress, f"Fetching {len(valid)} identifier(s) ({total_jobs} lookup(s))...")
        completed = 0
        with ThreadPoolExecutor(max_workers=min(8, len(jobs) or 1)) as executor:
            futures = {
                executor.submit(callback, payload): (source, key, affected_ids)
                for source, key, callback, payload, affected_ids in jobs
            }
            for future in as_completed(futures):
                source, key, affected_ids = futures[future]
                completed += 1
                try:
                    records.extend(future.result())
                    emit_progress(on_progress, f"Fetching metadata ({completed}/{total_jobs}): {source}")
                except Exception as exc:
                    err_key = f"{source}:{key}"
                    failures[err_key] = f"{type(exc).__name__}: {str(exc)[:200]}"
                    for affected in affected_ids:
                        failed_for_id[affected].append(err_key)
                    emit_progress(on_progress, f"Fetching metadata ({completed}/{total_jobs}): {source} (failed)")

        results_out: list[dict[str, Any]] = []
        not_found: list[str] = []
        unresolved: list[str] = []

        for original, (scheme, value) in valid.items():
            attr = "arxiv_id" if scheme == "arxiv" else "openalex_id" if scheme == "openalex" else scheme
            matched = [
                record for record in records
                if getattr(record, attr) == value
                or (scheme == "doi" and record.published_doi == value)
            ]
            if not matched:
                if failed_for_id[original]:
                    unresolved.append(original)
                else:
                    not_found.append(original)
                continue
            groups = merge_records(matched)
            best = max(groups, key=lambda group: (bool(group.paper.abstract), len(group.sources)))
            record_data = (
                compact_paper(best.paper)
                if output == "compact"
                else best.paper.model_dump(mode="json", exclude={"query_ranks"})
            )
            results_out.append({
                "requested_id": original,
                "verified": True,
                "sources": sorted(best.sources),
                "record": record_data,
            })

        complete = not invalid and not not_found and not unresolved and not failures
        if complete:
            status = "ok"
        elif not results_out and not invalid and not failures and not_found:
            status = "not_found"
        elif not results_out and failures:
            status = "error"
        else:
            status = "partial"

        return {
            "status": status,
            "returned": len(results_out),
            "results": results_out,
            "invalid": invalid,
            "not_found": not_found,
            "unresolved": unresolved,
            "failures": failures,
            "complete": complete,
        }
