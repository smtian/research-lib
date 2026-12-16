"""Stateless application facade shared by MCP and CLI without SDK coupling."""
from __future__ import annotations

import atexit
import os
import re
from functools import lru_cache
from typing import Any, Literal

from .config import VALID_SEARCH_SCOPES, load_settings
from .details import DetailsService, compact_paper
from .http import HTTPClient
from .models import RealtimeSearchResult, RelatedPapersResult, SearchFilters, TrackResult
from .progress import ProgressCallback
from .providers.utils import parse_iso_date
from .related import RelatedPapersService
from .service import SearchService, build_registry
from .tracking import RealtimeTracker
from .venues import find_venue, load_venues
from .watchlists import load_watchlists


def _dump(value) -> dict[str, Any]:
    return value.model_dump(mode="json")


@lru_cache(maxsize=1)
def _shared_http() -> HTTPClient:
    """Bounded in-process TTL HTTP cache shared across calls until process exit."""
    http = HTTPClient(load_settings().http)
    atexit.register(http.close)
    return http


def _search_payload(result: RealtimeSearchResult, output: str) -> dict[str, Any]:
    data = _dump(result)
    if output == "compact":
        data["results"] = [
            compact_paper(hit.paper, extra={"score": hit.score, "sources": hit.sources})
            for hit in result.results
        ]
    return data


def _track_payload(result: TrackResult, output: str) -> dict[str, Any]:
    data = _dump(result)
    if output == "compact":
        data["results"] = [
            compact_paper(paper, extra={"sources": [paper.source]})
            for paper in result.results
        ]
    return data


def _related_payload(result: RelatedPapersResult, output: str) -> dict[str, Any]:
    data = _dump(result)
    if output == "compact":
        if result.paper is not None:
            data["paper"] = compact_paper(result.paper, extra={"sources": [result.paper.source]})
        for relation in ("references", "citations"):
            branch = getattr(result, relation)
            if branch is not None:
                data[relation]["results"] = [
                    compact_paper(paper, extra={"sources": [paper.source]})
                    for paper in branch.results
                ]
    return data


ScopeLiteral = Literal["title_abstract", "title_abstract_keywords", "title", "all", "semantic"]
AuthorRoleLiteral = Literal["any", "first", "last", "corresponding"]
AuthorMatchLiteral = Literal["any", "all"]


def _normalize_authors_arg(author: str | list[str] | None) -> list[str]:
    """Accept a single author string (including 'Last, First'), semicolon-separated list, or list[str]."""
    if author is None:
        return []
    raw_items = [author] if isinstance(author, str) else list(author)
    return [part.strip() for item in raw_items for part in item.split(";") if part.strip()]


def search_papers(
    query: str | None = None,
    *,
    sources: list[str] | None = None,
    scope: ScopeLiteral | None = None,
    mode: Literal["quick", "deep"] = "quick",
    sort: Literal["relevance", "recent", "citations"] | None = None,
    limit: int = 10,
    from_year: int | None = None,
    to_year: int | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    author: str | list[str] | None = None,
    author_role: AuthorRoleLiteral = "any",
    author_match: AuthorMatchLiteral = "any",
    venue: str | list[str] | None = None,
    include_preprints: bool = True,
    output: Literal["compact", "full"] = "compact",
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    clean_query = query.strip() if query else ""
    author_list = _normalize_authors_arg(author)
    if not clean_query and not author_list:
        return {"status": "invalid", "error": "provide a non-empty query or author filter"}
    if output not in {"compact", "full"}:
        return {"status": "invalid", "error": "output must be compact or full"}
    if scope is not None and scope not in VALID_SEARCH_SCOPES:
        return {"status": "invalid", "error": f"unsupported scope: {scope}; available: {', '.join(VALID_SEARCH_SCOPES)}"}
    if author_role not in {"any", "first", "last", "corresponding"}:
        return {"status": "invalid", "error": "author_role must be any, first, last, or corresponding"}
    if author_match not in {"any", "all"}:
        return {"status": "invalid", "error": "author_match must be any or all"}
    if from_year and to_year and from_year > to_year:
        return {"status": "invalid", "error": "from_year must be <= to_year"}
    try:
        parsed_start = parse_iso_date(from_date, field_name="from_date")
        parsed_end = parse_iso_date(to_date, field_name="to_date")
        if parsed_start and parsed_end and parsed_start > parsed_end:
            return {"status": "invalid", "error": "from_date must be <= to_date"}
        settings = load_settings()
        registry = build_registry(settings, _shared_http(), sources=sources)
    except ValueError as exc:
        return {"status": "invalid", "error": str(exc)}
    effective_scope = scope or settings.search.default_scope
    effective_sort = sort if sort is not None else ("recent" if not clean_query else "relevance")

    raw_venues: list[str] = []
    if isinstance(venue, str):
        raw_venues = [part.strip() for part in re.split(r",(?![^(]*\))", venue) if part.strip()]
    elif isinstance(venue, list):
        raw_venues = [
            part.strip()
            for item in venue
            for part in re.split(r",(?![^(]*\))", item)
            if part.strip()
        ]
    venue_names: list[str] = []
    venue_issns: list[str] = []
    all_have_issns = True
    if raw_venues:
        catalog = load_venues(settings.tracking.venues_file)
        for item in raw_venues:
            if item.casefold() == "arxiv":
                venue_names.append("arXiv")
                continue
            try:
                resolved = find_venue(catalog, item)
                venue_issns.extend(resolved.issns)
                if not resolved.slug.startswith("issn-"):
                    venue_names.append(resolved.name)
                else:
                    venue_names.append(item)
            except ValueError:
                all_have_issns = False
                venue_names.append(item)
    venue_names = list(dict.fromkeys(venue_names))
    venue_issns = list(dict.fromkeys(venue_issns)) if all_have_issns else []

    filters = SearchFilters(
        from_year=from_year,
        to_year=to_year,
        start_date=parsed_start.isoformat() if parsed_start else None,
        end_date=parsed_end.isoformat() if parsed_end else None,
        author=author_list[0] if len(author_list) == 1 else None,
        authors=author_list,
        author_role=author_role,
        author_match=author_match,
        venue=venue_names[0] if len(venue_names) == 1 else None,
        venues=venue_names,
        venue_issns=venue_issns,
        include_preprints=include_preprints,
        scope=effective_scope,
        sort=effective_sort,
    )
    try:
        progress_kw = {"on_progress": on_progress} if on_progress is not None else {}
        result = SearchService(registry, settings).search(
            clean_query or None,
            mode=mode,
            sort=effective_sort,
            result_limit=min(max(limit, 1), 100),
            filters=filters,
            **progress_kw,
        )
    except ValueError as exc:
        return {"status": "invalid", "error": str(exc)}
    return _search_payload(result, output)


def get_papers(
    identifiers: list[str],
    *,
    output: Literal["full", "compact"] = "full",
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    progress_kw = {"on_progress": on_progress} if on_progress is not None else {}
    return DetailsService(_shared_http()).fetch(identifiers, output=output, **progress_kw)


def get_related_papers(
    identifier: str,
    *,
    direction: Literal["both", "references", "citations"] = "both",
    sort: Literal["citations", "recent"] = "citations",
    limit: int = 10,
    from_year: int | None = None,
    output: Literal["compact", "full"] = "compact",
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    if output not in {"compact", "full"}:
        return {"status": "invalid", "error": "output must be compact or full"}
    progress_kw = {"on_progress": on_progress} if on_progress is not None else {}
    result = RelatedPapersService(_shared_http()).fetch(
        identifier,
        direction=direction,
        sort=sort,
        limit=limit,
        from_year=from_year,
        **progress_kw,
    )
    return _related_payload(result, output)


def track_venues(
    *,
    days: int = 7,
    venues: list[str] | None = None,
    query: str | None = None,
    scope: ScopeLiteral | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    article_types: Literal["articles", "all"] = "articles",
    limit: int = 20,
    output: Literal["compact", "full"] = "compact",
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    if output not in {"compact", "full"}:
        return {"status": "invalid", "error": "output must be compact or full"}
    settings = load_settings()
    progress_kw = {"on_progress": on_progress} if on_progress is not None else {}
    try:
        result = RealtimeTracker(_shared_http(), settings).track_venues(
            days=max(days, 1),
            venues=venues,
            query=query,
            scope=scope,
            from_date=from_date,
            to_date=to_date,
            article_types=article_types,
            limit=min(max(limit, 1), 100),
            **progress_kw,
        )
    except ValueError as exc:
        return {"status": "invalid", "error": str(exc)}
    return _track_payload(result, output)


def track_preprints(
    *,
    days: int = 7,
    query: str | None = None,
    scope: ScopeLiteral | None = None,
    sources: list[str] | None = None,
    categories: list[str] | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    limit: int = 20,
    output: Literal["compact", "full"] = "compact",
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    if output not in {"compact", "full"}:
        return {"status": "invalid", "error": "output must be compact or full"}
    settings = load_settings()
    progress_kw = {"on_progress": on_progress} if on_progress is not None else {}
    try:
        result = RealtimeTracker(_shared_http(), settings).track_preprints(
            days=max(days, 1),
            query=query,
            scope=scope,
            sources=sources,
            categories=categories,
            from_date=from_date,
            to_date=to_date,
            limit=min(max(limit, 1), 100),
            **progress_kw,
        )
    except ValueError as exc:
        return {"status": "invalid", "error": str(exc)}
    return _track_payload(result, output)


def track_watchlist(
    name: str,
    *,
    venues: list[str] | None = None,
    scope: ScopeLiteral | None = None,
    days: int | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    limit: int | None = None,
    output: Literal["compact", "full"] = "compact",
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    if output not in {"compact", "full"}:
        return {"status": "invalid", "error": "output must be compact or full"}
    settings = load_settings()
    progress_kw = {"on_progress": on_progress} if on_progress is not None else {}
    try:
        result = RealtimeTracker(_shared_http(), settings).track_watchlist(
            name,
            venues=venues,
            scope=scope,
            days=max(days, 1) if days is not None else None,
            from_date=from_date,
            to_date=to_date,
            limit=min(max(limit, 1), 100) if limit is not None else None,
            **progress_kw,
        )
    except ValueError as exc:
        return {"status": "invalid", "error": str(exc)}
    return _track_payload(result, output)


def list_config(
    section: Literal["all", "venues", "watchlists", "providers"] = "all",
) -> dict[str, Any]:
    if section not in {"all", "venues", "watchlists", "providers"}:
        return {"status": "invalid", "error": "section must be all, venues, watchlists, or providers"}
    settings = load_settings()
    payload: dict[str, Any] = {}
    if section in {"all", "venues"}:
        venues = {
            slug: venue
            for slug, venue in load_venues(settings.tracking.venues_file).items()
            if venue.enabled
        }
        payload["venues"] = {
            slug: {
                "name": v.name,
                "issns": v.issns,
                **({"aliases": v.aliases} if v.aliases else {}),
            }
            for slug, v in venues.items()
        }
    if section in {"all", "watchlists"}:
        watchlists = load_watchlists(settings.tracking.watchlists_file)
        payload["watchlists"] = {
            slug: wl.model_dump(mode="json", exclude_none=True)
            for slug, wl in watchlists.items()
        }
    if section in {"all", "providers"}:
        payload["search_providers"] = settings.enabled_providers()
        payload["preprint_sources"] = list(settings.tracking.default_preprint_sources)
    return payload


def doctor_info() -> dict[str, Any]:
    settings = load_settings()
    venues = [v for v in load_venues(settings.tracking.venues_file).values() if v.enabled]
    watchlists = load_watchlists(settings.tracking.watchlists_file)
    return {
        "mode": "stateless",
        "config_path": str(settings.config_path) if settings.config_path else None,
        "venues_file": str(settings.tracking.venues_file),
        "watchlists_file": str(settings.tracking.watchlists_file),
        "providers": settings.enabled_providers(),
        "preprint_sources": list(settings.tracking.default_preprint_sources),
        "venues": len(venues),
        "watchlists": len(watchlists),
        "env": {
            "CONTACT_EMAIL": bool(os.getenv("CONTACT_EMAIL")),
            "OPENALEX_API_KEY": bool(os.getenv("OPENALEX_API_KEY")),
            "NCBI_API_KEY": bool(os.getenv("NCBI_API_KEY")),
        },
    }
