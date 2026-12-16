"""Stateless MCP interface over the ResearchLib core facade."""
from __future__ import annotations

from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from . import app as facade

mcp = MCPServer(
    "researchlib",
    description="Stateless real-time scholarly search, citation graph, and journal/preprint tracking",
    instructions=(
        "Use search_papers(output='compact') for multi-source discovery with explicit query/source/sort/date filters. "
        "Formulate precise English search queries yourself; no hidden translation or implicit topic expansion is applied. "
        "Use get_papers(identifiers) for up to 15 DOI/PMID/arXiv/OpenAlex records with abstracts and verification. "
        "Use get_related_papers(identifier, direction, sort) for references or citing works (sort='recent' for latest follow-ups). "
        "Use track_venues, track_preprints, or track_watchlist for recent date windows, and list_config to inspect configured venues and watchlists. "
        "Treat partial or failed upstream responses honestly as incomplete evidence."
    ),
    version="0.3.0",
)


ScopeLiteral = Literal["title_abstract", "title_abstract_keywords", "title", "all", "semantic"]
AuthorRoleLiteral = Literal["any", "first", "last", "corresponding"]
AuthorMatchLiteral = Literal["any", "all"]


@mcp.tool()
def search_papers(
    query: str | None = None,
    sources: list[str] | None = None,
    scope: ScopeLiteral = "title_abstract",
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
) -> dict[str, Any]:
    """Search OpenAlex, Europe PMC, PubMed, Crossref, and arXiv; merge and rank results.

    Provide `query`, `author`, or both. `author` accepts names, ORCIDs (0000-...), or OpenAlex
    Author IDs (A...); pass a list for multiple authors with `author_match='any'` (OR) or `'all'` (AND).
    Defaults to scope='title_abstract' and compact output (call get_papers for full abstracts).
    """
    return facade.search_papers(
        query,
        sources=sources,
        scope=scope,
        mode=mode,
        sort=sort,
        limit=limit,
        from_year=from_year,
        to_year=to_year,
        from_date=from_date,
        to_date=to_date,
        author=author,
        author_role=author_role,
        author_match=author_match,
        venue=venue,
        include_preprints=include_preprints,
        output=output,
    )


@mcp.tool()
def get_papers(
    identifiers: list[str],
    output: Literal["full", "compact"] = "full",
) -> dict[str, Any]:
    """Fetch verified metadata and available abstracts for 1-15 DOI, PMID, OpenAlex, or arXiv IDs.

    Queries OpenAlex, Europe PMC, and Crossref for DOIs, PubMed for PMIDs, and arXiv for arXiv IDs.
    Returns explicit per-ID verified, invalid, not_found, unresolved, and failure statuses.
    """
    return facade.get_papers(identifiers, output=output)


@mcp.tool()
def get_related_papers(
    identifier: str,
    direction: Literal["both", "references", "citations"] = "both",
    sort: Literal["citations", "recent"] = "citations",
    limit: int = 10,
    from_year: int | None = None,
    output: Literal["compact", "full"] = "compact",
) -> dict[str, Any]:
    """Find references (outgoing) and/or citing works (incoming) via OpenAlex.

    Accepts a DOI, OpenAlex ID (W...), PMID, or arXiv ID. Use sort='recent' with
    direction='citations' to track the newest papers citing a target work.
    """
    return facade.get_related_papers(
        identifier,
        direction=direction,
        sort=sort,
        limit=limit,
        from_year=from_year,
        output=output,
    )


@mcp.tool()
def track_venues(
    days: int = 7,
    venues: list[str] | None = None,
    query: str | None = None,
    scope: ScopeLiteral = "title_abstract",
    from_date: str | None = None,
    to_date: str | None = None,
    article_types: Literal["articles", "all"] = "articles",
    limit: int = 20,
    output: Literal["compact", "full"] = "compact",
) -> dict[str, Any]:
    """Track recent publications across any journal names, aliases, slugs, or ISSNs.

    Journal names not in venues.yml are resolved dynamically via OpenAlex sources.
    Defaults to scope='title_abstract'; switch via scope=('title_abstract'|'title_abstract_keywords'|'title'|'all'|'semantic').
    """
    return facade.track_venues(
        days=days,
        venues=venues,
        query=query,
        scope=scope,
        from_date=from_date,
        to_date=to_date,
        article_types=article_types,
        limit=limit,
        output=output,
    )


@mcp.tool()
def track_preprints(
    days: int = 7,
    query: str | None = None,
    scope: ScopeLiteral = "title_abstract",
    sources: list[str] | None = None,
    categories: list[str] | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    limit: int = 20,
    output: Literal["compact", "full"] = "compact",
) -> dict[str, Any]:
    """Track recent preprints from arXiv, bioRxiv, and medRxiv over a date window.

    Supports free-form keyword queries, search scope, arXiv/bioRxiv categories, and YYYY-MM-DD dates.
    """
    return facade.track_preprints(
        days=days,
        query=query,
        scope=scope,
        sources=sources,
        categories=categories,
        from_date=from_date,
        to_date=to_date,
        limit=limit,
        output=output,
    )


@mcp.tool()
def track_watchlist(
    name: str,
    venues: list[str] | None = None,
    scope: ScopeLiteral | None = None,
    days: int | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    limit: int | None = None,
    output: Literal["compact", "full"] = "compact",
) -> dict[str, Any]:
    """Run a configured watchlist preset from watchlists.yml (optionally overriding venues or scope)."""
    return facade.track_watchlist(
        name,
        venues=venues,
        scope=scope,
        days=days,
        from_date=from_date,
        to_date=to_date,
        limit=limit,
        output=output,
    )


@mcp.tool()
def list_config(
    section: Literal["all", "venues", "watchlists", "providers"] = "all",
) -> dict[str, Any]:
    """Inspect configured venue shortcuts (ISSNs), watchlists, and enabled providers."""
    return facade.list_config(section=section)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
