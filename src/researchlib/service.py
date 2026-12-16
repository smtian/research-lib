"""Multi-source live search with provider isolation and explicit coverage status."""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from .config import DEFAULT_PROVIDERS, VALID_SEARCH_SCOPES, ProviderSettings, Settings
from .http import HTTPClient
from .merge import merge_records
from .models import PaperRecord, RealtimeSearchResult, SearchFilters
from .progress import ProgressCallback, emit_progress
from .providers import CrossrefProvider, EuropePMCProvider, OpenAlexProvider, ProviderRegistry, PubMedProvider
from .providers.arxiv import ArxivProvider
from .providers.utils import AuthorSpec, author_name_matches, normalize_orcid, parse_author_spec
from .query import plain_variants
from .ranking import rank_records, sort_hits

SUPPORTED_SEARCH_SOURCES = set(DEFAULT_PROVIDERS)


def build_registry(
    settings: Settings,
    http: HTTPClient,
    *,
    sources: list[str] | None = None,
) -> ProviderRegistry:
    registry = ProviderRegistry()
    constructors = {
        "openalex": lambda cfg: OpenAlexProvider(http, cfg.per_page, cfg.semantic_search),
        "europe_pmc": lambda cfg: EuropePMCProvider(http, cfg.per_page),
        "pubmed": lambda cfg: PubMedProvider(http, cfg.per_page),
        "crossref": lambda cfg: CrossrefProvider(http, cfg.per_page),
        "arxiv": lambda cfg: ArxivProvider(http, min(cfg.per_page, 100), settings.tracking.arxiv_min_interval),
    }
    if sources is not None:
        normalized = list(dict.fromkeys(s.strip().lower() for s in sources if s.strip()))
        invalid = set(normalized) - SUPPORTED_SEARCH_SOURCES
        if invalid:
            raise ValueError(
                f"unsupported search source(s): {', '.join(sorted(invalid))}; "
                f"available: {', '.join(DEFAULT_PROVIDERS)}"
            )
        selected = normalized
    else:
        selected = [
            name for name in DEFAULT_PROVIDERS
            if settings.providers.get(name, ProviderSettings(enabled=True)).enabled
        ]
    for name in selected:
        config = settings.providers.get(name, ProviderSettings(enabled=True))
        registry.register(constructors[name](config))
    return registry


@dataclass
class ProviderResult:
    records: list[PaperRecord] = field(default_factory=list)
    failures: dict[str, str] = field(default_factory=dict)
    truncated: bool = False


def _author_matches_record(record: PaperRecord, spec: AuthorSpec, *, role: str = "any") -> bool:
    if not record.authors:
        return True
    if role == "first":
        pool = record.authors[:1]
    elif role == "last":
        pool = record.authors[-1:]
    elif role == "corresponding":
        corresponding = [a for a in record.authors if a.is_corresponding]
        pool = corresponding or record.authors[-1:]
    else:
        pool = record.authors

    if spec.kind == "orcid":
        pool_orcids = [norm for a in pool if (norm := normalize_orcid(a.orcid))]
        if pool_orcids:
            return spec.value in pool_orcids
        # Some providers omit ORCIDs in returned author lists even when filtering by ORCID upstream.
        return role == "any"
    if spec.kind == "openalex":
        # OpenAlex filtered upstream by authorships.author.id.
        return True
    return any(author_name_matches(a.name, spec) for a in pool)


def _matches_filters(record: PaperRecord, filters: SearchFilters) -> bool:
    if filters.from_year or filters.to_year:
        if record.year is None:
            return False
        if filters.from_year and record.year < filters.from_year:
            return False
        if filters.to_year and record.year > filters.to_year:
            return False
    if filters.start_date or filters.end_date:
        rec_date = record.published_date or (f"{record.year:04d}-01-01" if record.year else None)
        if not rec_date:
            return False
        if filters.start_date and len(rec_date) >= 10 and rec_date[:10] < filters.start_date:
            return False
        if filters.end_date and len(rec_date) >= 10 and rec_date[:10] > filters.end_date:
            return False
        if filters.start_date and len(rec_date) < 10 and rec_date[:4] < filters.start_date[:4]:
            return False
        if filters.end_date and len(rec_date) < 10 and rec_date[:4] > filters.end_date[:4]:
            return False
    if not filters.include_preprints:
        if record.publication_status == "preprint" or record.document_type == "preprint":
            return False
    if filters.effective_authors:
        specs = [parse_author_spec(a) for a in filters.effective_authors]
        checks = [_author_matches_record(record, spec, role=filters.author_role) for spec in specs]
        if filters.author_match == "all":
            if not all(checks):
                return False
        elif not any(checks):
            return False
    if filters.effective_venues and not filters.venue_issns and record.source in {"openalex", "crossref"}:
        if not record.journal:
            return False
        journal_cf = record.journal.casefold()
        wanted = [v.strip().casefold() for v in filters.effective_venues if v.strip().casefold() != "arxiv"]
        if wanted and not any(journal_cf == w or journal_cf.startswith(w + " (") or w in journal_cf for w in wanted):
            return False
    return True


class SearchService:
    def __init__(self, registry: ProviderRegistry, settings: Settings):
        self.registry, self.settings = registry, settings

    def search(
        self,
        query: str | list[str] | None,
        *,
        mode: str = "quick",
        sort: str = "relevance",
        result_limit: int = 10,
        candidate_limit: int | None = None,
        filters: SearchFilters | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> RealtimeSearchResult:
        if mode not in {"quick", "deep"}:
            raise ValueError("mode must be quick or deep")
        if sort not in {"relevance", "recent", "citations"}:
            raise ValueError("sort must be relevance, recent, or citations")
        raw_queries = [] if query is None else ([query] if isinstance(query, str) else list(query))
        queries = list(dict.fromkeys(q.strip() for q in raw_queries if q.strip()))
        filters = (filters or SearchFilters()).model_copy(update={"sort": sort})
        if not queries and not filters.effective_authors:
            raise ValueError("a non-empty query or author filter is required")
        if filters.scope not in VALID_SEARCH_SCOPES:
            raise ValueError(f"unsupported scope: {filters.scope}; available: {', '.join(VALID_SEARCH_SCOPES)}")
        if filters.author_role not in {"any", "first", "last", "corresponding"}:
            raise ValueError("author_role must be any, first, last, or corresponding")
        if filters.author_match not in {"any", "all"}:
            raise ValueError("author_match must be any or all")
        if filters.from_year and filters.to_year and filters.from_year > filters.to_year:
            raise ValueError("from_year must be <= to_year")
        if filters.start_date and filters.end_date and filters.start_date > filters.end_date:
            raise ValueError("from_date must be <= to_date")
        target = candidate_limit if candidate_limit is not None else (
            self.settings.search.quick_candidate_limit if mode == "quick"
            else self.settings.search.deep_candidate_limit
        )
        if target < 1:
            raise ValueError("candidate_limit must be positive")
        limit = min(max(result_limit, 1), 100)
        providers = self.registry.enabled()
        if not filters.include_preprints:
            providers = [p for p in providers if p.name != "arxiv"]
        if filters.effective_venues and not any(v.strip().casefold() == "arxiv" for v in filters.effective_venues):
            providers = [p for p in providers if p.name != "arxiv"]
        if filters.effective_authors:
            author_specs = [parse_author_spec(a) for a in filters.effective_authors]
            if all(s.kind == "openalex" for s in author_specs):
                providers = [p for p in providers if p.name == "openalex"]
            elif all(s.kind in {"orcid", "openalex"} for s in author_specs):
                providers = [p for p in providers if p.name != "arxiv"]
        quota = max(1, math.ceil(target / max(len(providers), 1)))
        collected: list[PaperRecord] = []
        failures: dict[str, str] = {}
        if not providers:
            failures["configuration"] = "no enabled search providers for the requested filters"
        candidate_truncated = False
        total_providers = len(providers)
        if providers:
            emit_progress(
                on_progress,
                f"Searching {total_providers} source(s) ({', '.join(p.name for p in providers)})...",
            )
        completed = 0
        effective_queries = queries or [""]
        with ThreadPoolExecutor(max_workers=min(len(providers), 8) or 1) as executor:
            futures = {
                executor.submit(self._fetch_provider, provider, effective_queries, quota, filters, mode): provider.name
                for provider in providers
            }
            for future in as_completed(futures):
                name = futures[future]
                completed += 1
                try:
                    found = future.result()
                    collected.extend(found.records)
                    failures.update(found.failures)
                    candidate_truncated = candidate_truncated or found.truncated
                    note = f"{name} ({len(found.records)})" if not found.failures else f"{name} (partial)"
                except Exception as exc:
                    failures[name] = f"{type(exc).__name__}: {str(exc)[:240]}"
                    note = f"{name} (failed)"
                emit_progress(on_progress, f"Searching ({completed}/{total_providers}): {note}")
        emit_progress(on_progress, f"Merging & ranking {len(collected)} candidate(s)...")
        merged = merge_records(collected)
        ranked = sort_hits(rank_records(merged, queries), sort=sort)
        display_truncated = len(ranked) > limit
        shown = ranked[:limit]
        if failures and not shown:
            status = "error"
        elif failures:
            status = "partial"
        else:
            status = "ok"
        return RealtimeSearchResult(
            status=status,
            query=queries[0] if len(queries) == 1 else (" | ".join(queries) if queries else ""),
            sources=[p.name for p in providers],
            scope=filters.scope,
            sort=sort,
            returned=len(shown),
            raw_candidates=len(collected),
            unique_candidates=len(merged),
            has_more=candidate_truncated or display_truncated,
            candidates_truncated=candidate_truncated,
            display_truncated=display_truncated,
            failures=failures,
            results=shown,
        )

    def _fetch_provider(
        self, provider, queries: list[str], quota: int, filters: SearchFilters, mode: str = "quick",
    ) -> ProviderResult:
        result = ProviderResult()
        semantic_enabled = (
            bool(queries and queries[0])
            and mode == "deep"
            and provider.name == "openalex"
            and getattr(provider, "semantic_search", False)
            and filters.scope != "semantic"
        )
        semantic_quota = min(50, max(1, quota // 4)) if semantic_enabled else 0
        normal_quota = max(1, quota - semantic_quota)
        provider_queries: list[tuple[str, str]] = []
        for query_index, query in enumerate(queries):
            if provider.name == "crossref" and query:
                variants = plain_variants(query, max_variants=3 if mode == "quick" else 6)
                provider_queries.extend((f"q{query_index + 1}v{i + 1}", variant) for i, variant in enumerate(variants))
            else:
                provider_queries.append((f"q{query_index + 1}", query))
        query_quota = max(1, math.ceil(normal_quota / max(len(provider_queries), 1)))
        for query_key, query in provider_queries:
            self._fetch_query(provider, query, query_key, query_quota, filters, result)
        if semantic_enabled:
            semantic_filters = filters.model_copy(update={"semantic": True})
            self._fetch_query(provider, queries[0], "semantic:q1", semantic_quota, semantic_filters, result)
        return result

    def _fetch_query(
        self, provider, query: str, query_key: str, quota: int,
        filters: SearchFilters, result: ProviderResult,
    ) -> None:
        cursor = None
        examined = 0
        accepted = 0
        base_page_size = getattr(provider, "per_page", getattr(provider, "page_size", 50))
        page_size = min(base_page_size, quota)
        try:
            for _ in range(self.settings.search.max_pages_per_query):
                try:
                    page = provider.discover(query, filters, cursor, per_page=page_size)
                except TypeError:
                    page = provider.discover(query, filters, cursor)
                examined_before_page = examined
                for record in page.records:
                    examined += 1
                    if not _matches_filters(record, filters):
                        continue
                    accepted += 1
                    record.source_rank = examined
                    record.query_ranks[f"{provider.name}:{query_key}"] = examined
                    result.records.append(record)
                    if accepted >= quota:
                        break
                if accepted >= quota:
                    if page.next_cursor or len(page.records) > examined - examined_before_page:
                        result.truncated = True
                    if not page.done:
                        result.truncated = True
                    break
                if page.done or not page.next_cursor:
                    break
                cursor = page.next_cursor
            else:
                if cursor:
                    result.truncated = True
        except Exception as exc:
            result.failures[f"{provider.name}:{query_key}"] = f"{type(exc).__name__}: {str(exc)[:240]}"
