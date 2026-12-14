"""Live journal, preprint, and watchlist date-window tracking."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone

from .config import DEFAULT_PREPRINT_SOURCES, VALID_SEARCH_SCOPES, Settings
from .http import HTTPClient
from .merge import merge_records
from .models import PaperRecord, SearchFilters, TrackResult
from .progress import ProgressCallback, emit_progress
from .providers.arxiv import ArxivProvider
from .providers.biorxiv import BioRxivProvider
from .providers.crossref import CrossrefProvider
from .providers.europe_pmc import EuropePMCProvider
from .providers.openalex import OpenAlexProvider
from .providers.utils import parse_iso_date
from .query import matches_boolean_query
from .venues import Venue, find_venue, load_venues
from .watchlists import load_watchlists

SUPPORTED_PREPRINT_SOURCES = set(DEFAULT_PREPRINT_SOURCES)


def resolve_date_window(
    *,
    days: int = 7,
    from_date: str | None = None,
    to_date: str | None = None,
    today: date | None = None,
) -> tuple[str, str]:
    ref_today = today or datetime.now(timezone.utc).date()
    parsed_start = parse_iso_date(from_date, field_name="from_date")
    parsed_end = parse_iso_date(to_date, field_name="to_date")
    end = parsed_end or ref_today
    start = parsed_start or (end - timedelta(days=max(days - 1, 0)))
    if start > end:
        raise ValueError("from_date must be <= to_date")
    return start.isoformat(), end.isoformat()


def _matches_query_locally(record: PaperRecord, query: str, *, title_only: bool = False) -> bool:
    """Evaluate a Boolean query locally when an upstream endpoint lacks Boolean search."""
    haystack = record.title if title_only else f"{record.title} {record.abstract or ''}"
    return matches_boolean_query(haystack, query)


def _sort_newest(papers: list[PaperRecord]) -> list[PaperRecord]:
    return sorted(
        papers,
        key=lambda paper: (paper.published_date or f"{paper.year or 0:04d}", paper.title.casefold()),
        reverse=True,
    )


class RealtimeTracker:
    def __init__(self, http: HTTPClient, settings: Settings):
        self.http, self.settings = http, settings
        self.venues = load_venues(settings.tracking.venues_file)
        self.watchlists = load_watchlists(settings.tracking.watchlists_file)

    def _resolve_requested_venues(
        self,
        venues: list[str] | None,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> list[Venue]:
        if not venues:
            return [item for item in self.venues.values() if item.enabled]
        selected: dict[str, Venue] = {}
        openalex: OpenAlexProvider | None = None
        for raw in venues:
            name = raw.strip()
            if not name:
                continue
            try:
                resolved = find_venue(self.venues, name)
            except ValueError:
                emit_progress(on_progress, f"Resolving journal '{name}' via OpenAlex...")
                if openalex is None:
                    openalex = OpenAlexProvider(self.http)
                try:
                    resolved = openalex.resolve_venue(name)
                except Exception as exc:
                    raise ValueError(
                        f"could not resolve journal {name!r} via OpenAlex ({type(exc).__name__}); "
                        "pass a configured venue name or ISSN"
                    ) from exc
                if resolved is None:
                    raise ValueError(
                        f"unknown journal: {name!r} (not found in venues.yml or OpenAlex sources; you can also pass an ISSN)"
                    )
            selected[resolved.slug] = resolved
        return list(selected.values())

    def track_venues(
        self,
        *,
        days: int = 7,
        venues: list[str] | None = None,
        query: str | None = None,
        scope: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        article_types: str = "articles",
        limit: int = 20,
        today: date | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> TrackResult:
        if article_types not in {"articles", "all"}:
            raise ValueError("article_types must be articles or all")
        effective_scope = scope or self.settings.search.default_scope
        if effective_scope not in VALID_SEARCH_SCOPES:
            raise ValueError(f"unsupported scope: {effective_scope}; available: {', '.join(VALID_SEARCH_SCOPES)}")
        start, end = resolve_date_window(days=days, from_date=from_date, to_date=to_date, today=today)
        selected = self._resolve_requested_venues(venues, on_progress=on_progress)
        if not selected:
            raise ValueError("no enabled venues matched the requested filters")

        clamped_limit = min(max(limit, 1), 100)
        issns = list(dict.fromkeys(issn for item in selected for issn in item.issns))
        records: list[PaperRecord] = []
        failures: dict[str, str] = {}
        has_more = False

        # Batch via OpenAlex (supports up to 50 pipe-separated ISSNs, Boolean search, and newest-first sort).
        openalex_ok = False
        openalex = OpenAlexProvider(self.http)
        chunk_size = 50
        emit_progress(on_progress, f"Tracking {len(selected)} venue(s) via OpenAlex ({start}..{end})...")
        for idx in range(0, len(issns), chunk_size):
            chunk = issns[idx : idx + chunk_size]
            try:
                found, total = openalex.track_venues(
                    chunk,
                    start,
                    end,
                    query=query,
                    scope=effective_scope,
                    article_types=article_types,
                    limit=min(max(clamped_limit * 2, 40), 100),
                )
                records.extend(found)
                openalex_ok = True
                if total > len(found):
                    has_more = True
                emit_progress(on_progress, f"OpenAlex returned {len(records)} candidate(s)...")
            except Exception as exc:
                failures[f"openalex:batch{idx // chunk_size + 1}"] = f"{type(exc).__name__}: {str(exc)[:240]}"
                emit_progress(on_progress, "OpenAlex failed; falling back to Crossref...")

        # Supplement with Crossref when tracking a focused set of venues (freshest DOI registrations)
        # or as a fallback whenever OpenAlex fails.
        if len(selected) <= 5 or not openalex_ok:
            cr_jobs = [
                (item, issn)
                for item in selected
                for issn in (item.issns if len(selected) <= 2 else [item.issn_online or item.issn_print])
                if issn
            ]
            per_job_quota = min(max(clamped_limit, 25), 100)
            emit_progress(on_progress, f"Checking Crossref updates ({len(cr_jobs)} ISSN(s))...")
            cr_done = 0
            with ThreadPoolExecutor(max_workers=min(len(cr_jobs), 8) or 1) as executor:
                futures = {
                    executor.submit(
                        self._crossref_venue_job,
                        item,
                        issn,
                        start,
                        end,
                        per_job_quota,
                        query=query,
                        scope=effective_scope,
                        article_types=article_types,
                    ): (item, issn)
                    for item, issn in cr_jobs
                }
                for future in as_completed(futures):
                    item, issn = futures[future]
                    key = f"crossref:{item.slug}:{issn}"
                    cr_done += 1
                    try:
                        found, more = future.result()
                        records.extend(found)
                        has_more = has_more or more
                    except Exception as exc:
                        failures[key] = f"{type(exc).__name__}: {str(exc)[:240]}"
                    emit_progress(on_progress, f"Crossref ({cr_done}/{len(cr_jobs)}): {item.slug}")

        merged = merge_records(records)
        papers = _sort_newest([item.paper for item in merged])
        shown = papers[:clamped_limit]
        has_more = has_more or len(papers) > clamped_limit
        status = "error" if (failures and not shown) else ("partial" if failures else "ok")
        return TrackResult(
            status=status,
            source_type="venues",
            window_start=start,
            window_end=end,
            query=query,
            returned=len(shown),
            raw_candidates=len(records),
            unique_candidates=len(merged),
            has_more=has_more,
            failures=failures,
            results=shown,
        )

    def _crossref_venue_job(
        self,
        venue: Venue,
        issn: str,
        start: str,
        end: str,
        quota: int,
        *,
        query: str | None = None,
        scope: str = "title_abstract",
        article_types: str = "articles",
    ) -> tuple[list[PaperRecord], bool]:
        rows = min(venue.fetch.rows, quota)
        provider = CrossrefProvider(self.http, rows)
        records: list[PaperRecord] = []
        cursor = None
        for _ in range(min(venue.fetch.max_pages, self.settings.tracking.max_pages_per_source)):
            page = provider.track_venue(
                issn,
                start,
                end,
                cursor=cursor,
                rows=rows,
                query=query,
                scope=scope,
                article_types=article_types,
            )
            records.extend(page.records[: max(0, quota - len(records))])
            if len(records) >= quota:
                return records, bool(page.next_cursor or not page.done)
            if page.done or not page.next_cursor:
                return records, False
            cursor = page.next_cursor
        return records, bool(cursor)

    def track_preprints(
        self,
        *,
        days: int = 7,
        query: str | None = None,
        scope: str | None = None,
        sources: list[str] | None = None,
        categories: list[str] | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int = 20,
        today: date | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> TrackResult:
        effective_scope = scope or self.settings.search.default_scope
        if effective_scope not in VALID_SEARCH_SCOPES:
            raise ValueError(f"unsupported scope: {effective_scope}; available: {', '.join(VALID_SEARCH_SCOPES)}")
        start, end = resolve_date_window(days=days, from_date=from_date, to_date=to_date, today=today)
        requested = list(
            dict.fromkeys(
                s.strip().lower()
                for s in (sources or self.settings.tracking.default_preprint_sources)
                if s.strip()
            )
        )
        invalid = set(requested) - SUPPORTED_PREPRINT_SOURCES
        if invalid:
            raise ValueError(
                f"unsupported preprint source(s): {', '.join(sorted(invalid))}; "
                f"available: {', '.join(DEFAULT_PREPRINT_SOURCES)}"
            )
        clamped_limit = min(max(limit, 1), 100)
        cat_list = [c.strip() for c in (categories or []) if c.strip()]
        per_source_quota = min(max(clamped_limit, 25), 100)

        records: list[PaperRecord] = []
        failures: dict[str, str] = {}
        has_more = False
        emit_progress(on_progress, f"Tracking preprints ({', '.join(requested)}, {start}..{end})...")
        done = 0
        with ThreadPoolExecutor(max_workers=len(requested) or 1) as executor:
            futures = {}
            for source in requested:
                if source == "arxiv":
                    futures[
                        executor.submit(self._arxiv_job, query, cat_list, start, end, per_source_quota, effective_scope)
                    ] = source
                else:
                    futures[
                        executor.submit(self._rxiv_job, source, query, cat_list, start, end, per_source_quota, effective_scope)
                    ] = source
            for future in as_completed(futures):
                source = futures[future]
                done += 1
                try:
                    found, more = future.result()
                    records.extend(found)
                    has_more = has_more or more
                    emit_progress(on_progress, f"Preprints ({done}/{len(requested)}): {source} ({len(found)})")
                except Exception as exc:
                    failures[source] = f"{type(exc).__name__}: {str(exc)[:240]}"
                    emit_progress(on_progress, f"Preprints ({done}/{len(requested)}): {source} (failed)")

        merged = merge_records(records)
        papers = _sort_newest([item.paper for item in merged])
        shown = papers[:clamped_limit]
        has_more = has_more or len(papers) > clamped_limit
        status = "error" if (failures and not shown) else ("partial" if failures else "ok")
        return TrackResult(
            status=status,
            source_type="preprints",
            window_start=start,
            window_end=end,
            query=query,
            returned=len(shown),
            raw_candidates=len(records),
            unique_candidates=len(merged),
            has_more=has_more,
            failures=failures,
            results=shown,
        )

    def _arxiv_job(
        self,
        query: str | None,
        categories: list[str],
        start: str,
        end: str,
        quota: int,
        scope: str = "title_abstract",
    ) -> tuple[list[PaperRecord], bool]:
        page_size = min(self.settings.tracking.arxiv_page_size, quota)
        provider = ArxivProvider(self.http, page_size, self.settings.tracking.arxiv_min_interval)
        filters = SearchFilters(
            start_date=start,
            end_date=end,
            category=",".join(categories) if categories else None,
            scope=scope,
            sort="recent",
        )
        records: list[PaperRecord] = []
        cursor = None
        for _ in range(self.settings.tracking.max_pages_per_source):
            page = provider.discover(query or "", filters, cursor, per_page=page_size)
            records.extend(page.records[: max(0, quota - len(records))])
            if len(records) >= quota:
                return records, bool(page.next_cursor or not page.done)
            if page.done or not page.next_cursor:
                return records, False
            cursor = page.next_cursor
        return records, bool(cursor)

    def _rxiv_job(
        self,
        source: str,
        query: str | None,
        categories: list[str],
        start: str,
        end: str,
        quota: int,
        scope: str = "title_abstract",
    ) -> tuple[list[PaperRecord], bool]:
        # When a keyword query is given (and no bioRxiv-specific category filter), use Europe PMC
        # for full-window server-side search so recent preprints are not missed by pagination caps.
        if query and query.strip() and not categories:
            try:
                page = EuropePMCProvider(self.http).track_preprints(
                    source, start, end, query=query, scope=scope, limit=quota
                )
                return page.records[:quota], not page.done
            except Exception:
                # Fall back to direct bioRxiv/medRxiv date-window scan below.
                pass

        provider = BioRxivProvider(self.http, source, self.settings.tracking.preprint_page_size)
        filters = SearchFilters(
            start_date=start,
            end_date=end,
            category=categories[0] if categories else None,
        )
        records: list[PaperRecord] = []
        cursor = None
        for _ in range(self.settings.tracking.max_pages_per_source):
            page = provider.discover("", filters, cursor)
            for record in page.records:
                if query and query.strip() and not _matches_query_locally(record, query, title_only=(scope == "title")):
                    continue
                records.append(record)
                if len(records) >= quota:
                    return records, bool(page.next_cursor or not page.done)
            if page.done or not page.next_cursor:
                return records, False
            cursor = page.next_cursor
        return records, bool(cursor)

    def track_watchlist(
        self,
        name: str,
        *,
        venues: list[str] | None = None,
        scope: str | None = None,
        days: int | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int | None = None,
        today: date | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> TrackResult:
        slug = name.strip()
        if slug not in self.watchlists:
            available = ", ".join(sorted(self.watchlists)) or "(none)"
            raise ValueError(f"unknown watchlist: {name}; available: {available}")
        wl = self.watchlists[slug]
        effective_scope = scope or wl.scope or self.settings.search.default_scope
        if effective_scope not in VALID_SEARCH_SCOPES:
            raise ValueError(f"unsupported scope: {effective_scope}; available: {', '.join(VALID_SEARCH_SCOPES)}")
        effective_days = days if days is not None else wl.days
        effective_limit = min(max(limit if limit is not None else (wl.limit or 20), 1), 100)
        effective_venues = venues if venues is not None else (wl.venues or None)
        start, end = resolve_date_window(
            days=effective_days, from_date=from_date, to_date=to_date, today=today
        )

        jobs = []
        if effective_venues:
            jobs.append((
                "venues",
                lambda: self.track_venues(
                    days=effective_days,
                    venues=effective_venues,
                    query=wl.query,
                    scope=effective_scope,
                    from_date=start,
                    to_date=end,
                    limit=effective_limit,
                    today=today,
                ),
            ))
        if wl.tracks_preprints:
            jobs.append((
                "preprints",
                lambda: self.track_preprints(
                    days=effective_days,
                    query=wl.query,
                    scope=effective_scope,
                    sources=wl.preprint_sources or None,
                    categories=wl.categories or None,
                    from_date=start,
                    to_date=end,
                    limit=effective_limit,
                    today=today,
                ),
            ))
        if not jobs:
            # A query-only watchlist defaults to tracking default preprint sources.
            jobs.append((
                "preprints",
                lambda: self.track_preprints(
                    days=effective_days,
                    query=wl.query,
                    scope=effective_scope,
                    from_date=start,
                    to_date=end,
                    limit=effective_limit,
                    today=today,
                ),
            ))

        records: list[PaperRecord] = []
        failures: dict[str, str] = {}
        has_more = False
        raw_count = 0
        labels = [label for label, _ in jobs]
        emit_progress(on_progress, f"Running watchlist '{slug}' ({' + '.join(labels)}, {start}..{end})...")
        done = 0

        with ThreadPoolExecutor(max_workers=len(jobs)) as executor:
            futures = {executor.submit(fn): label for label, fn in jobs}
            for future in as_completed(futures):
                label = futures[future]
                done += 1
                try:
                    sub = future.result()
                    records.extend(sub.results)
                    raw_count += sub.raw_candidates
                    has_more = has_more or sub.has_more
                    for k, v in sub.failures.items():
                        failures[f"{label}:{k}"] = v
                    emit_progress(on_progress, f"Watchlist '{slug}' ({done}/{len(jobs)}): {label} ({len(sub.results)})")
                except Exception as exc:
                    failures[label] = f"{type(exc).__name__}: {str(exc)[:240]}"
                    emit_progress(on_progress, f"Watchlist '{slug}' ({done}/{len(jobs)}): {label} (failed)")

        merged = merge_records(records)
        papers = _sort_newest([item.paper for item in merged])
        shown = papers[:effective_limit]
        has_more = has_more or len(papers) > effective_limit
        status = "error" if (failures and not shown) else ("partial" if failures else "ok")
        return TrackResult(
            status=status,
            source_type="watchlist",
            window_start=start,
            window_end=end,
            watchlist=slug,
            query=wl.query,
            returned=len(shown),
            raw_candidates=raw_count,
            unique_candidates=len(merged),
            has_more=has_more,
            failures=failures,
            results=shown,
        )
