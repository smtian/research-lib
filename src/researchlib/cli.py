"""Human-friendly and scriptable CLI built directly over the core facade."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import textwrap
from enum import Enum
from typing import Any

import typer

from . import app as api
from .formatting import format_bibtex, format_markdown
from .progress import TerminalProgress

app = typer.Typer(no_args_is_help=True, help="Stateless real-time scientific literature search and tracking")
track_app = typer.Typer(no_args_is_help=True, help="Track recent publications from journals, preprints, or watchlists")
app.add_typer(track_app, name="track")


class Mode(str, Enum):
    quick = "quick"
    deep = "deep"


class SortOrder(str, Enum):
    relevance = "relevance"
    recent = "recent"
    citations = "citations"


class RelatedDirection(str, Enum):
    both = "both"
    references = "references"
    citations = "citations"


class RelatedSort(str, Enum):
    citations = "citations"
    recent = "recent"


class Output(str, Enum):
    compact = "compact"
    full = "full"


class Format(str, Enum):
    text = "text"
    markdown = "markdown"
    bibtex = "bibtex"
    json = "json"


class SimpleFormat(str, Enum):
    text = "text"
    json = "json"


def _split_csv(values: list[str] | None) -> list[str] | None:
    if not values:
        return None
    items = [part.strip() for raw in values for part in re.split(r",(?![^(]*\))", raw) if part.strip()]
    return items or None


def _show_json_or_error(data: dict[str, Any], fmt: Format | SimpleFormat) -> bool:
    if fmt.value == "json":
        typer.echo(json.dumps(data, ensure_ascii=False))
        return True
    if data.get("error"):
        raise typer.BadParameter(str(data["error"]))
    return False


def _echo(text: str, *, fg: str | None = None, bold: bool = False, indent: str = "") -> None:
    """Wrap plain text before styling; never emit ANSI to redirected stdout."""
    width = max(20, shutil.get_terminal_size(fallback=(100, 24)).columns)
    for line in str(text).splitlines() or [""]:
        wrapped = textwrap.fill(
            line,
            width=width,
            initial_indent=indent,
            subsequent_indent=indent,
            break_long_words=False,
            break_on_hyphens=False,
        )
        typer.secho(
            wrapped,
            fg=fg,
            bold=bold,
            color=sys.stdout.isatty() and "NO_COLOR" not in os.environ,
        )


def _summary(data: dict[str, Any], prefix: str = "") -> None:
    failures = data.get("failures") or {}
    has_more = data.get("has_more", False)
    status = data.get("status", "ok")
    fg = typer.colors.RED if status == "error" else (typer.colors.YELLOW if (failures or has_more) else typer.colors.GREEN)
    _echo(
        f"{prefix}status={status} | returned={data.get('returned', len(data.get('results', [])))} | "
        f"unique={data.get('unique_candidates', 0)} | raw={data.get('raw_candidates', 0)} | "
        f"has_more={'yes' if has_more else 'no'} | failures={len(failures)}",
        fg=fg,
    )
    _echo("-" * min(shutil.get_terminal_size(fallback=(100, 24)).columns, 72), fg=typer.colors.BRIGHT_BLACK)
    for source, message in failures.items():
        _echo(f"Warning [{source}]: {message}", fg=typer.colors.YELLOW, indent="  ")


def _author_line(paper: dict[str, Any]) -> str | None:
    authors = paper.get("authors")
    if isinstance(authors, list) and authors:
        names = [a["name"] if isinstance(a, dict) else str(a) for a in authors if a]
        if len(names) <= 3:
            return ", ".join(names)
        return f"{names[0]} et al. ({len(names)} authors)"
    return paper.get("first_author")


def _paper(
    paper: dict[str, Any],
    number: int,
    *,
    sources: list[str] | None = None,
    score: float | None = None,
    abstract: bool = False,
) -> None:
    _echo(f"{number}. {paper.get('title') or '[untitled]'}", fg=typer.colors.CYAN, bold=True)
    meta_parts = []
    author = _author_line(paper)
    if author:
        meta_parts.append(author)
    if paper.get("journal"):
        meta_parts.append(paper["journal"])
    when = paper.get("published_date") or (str(paper["year"]) if paper.get("year") else "-")
    meta_parts.append(when)
    if paper.get("citation_count") is not None:
        meta_parts.append(f"citations: {paper['citation_count']}")
    _echo(" · ".join(meta_parts), indent="   ")

    ids = []
    if paper.get("doi"):
        ids.append(f"DOI: {paper['doi']}")
    if paper.get("arxiv_id"):
        ids.append(f"arXiv: {paper['arxiv_id']}")
    if paper.get("pmid"):
        ids.append(f"PMID: {paper['pmid']}")
    if paper.get("openalex_id"):
        ids.append(f"OpenAlex: {paper['openalex_id']}")
    if ids:
        _echo(" | ".join(ids), indent="   ")

    url = paper.get("url") or paper.get("oa_url")
    if url:
        _echo(f"URL: {url}", indent="   ")

    origins = sources if sources is not None else (paper.get("sources") or ([paper["source"]] if paper.get("source") else []))
    tail = f"Sources: {', '.join(origins)}" if origins else ""
    if score is not None:
        tail += f"{' | ' if tail else ''}score: {score:.4f}"
    if tail:
        _echo(tail, indent="   ")

    if abstract:
        if paper.get("abstract"):
            _echo("Abstract:", fg=typer.colors.BRIGHT_BLACK, indent="   ")
            _echo(paper["abstract"], indent="   ")
        else:
            _echo("Abstract: [unavailable]", fg=typer.colors.BRIGHT_BLACK, indent="   ")
    typer.echo()


def _emit_list(
    data: dict[str, Any],
    fmt: Format,
    *,
    heading: str | None = None,
    summary_prefix: str = "",
    show_abstract: bool = False,
) -> None:
    if _show_json_or_error(data, fmt):
        return
    results = data.get("results", [])
    if fmt == Format.markdown:
        typer.echo(format_markdown(results, heading=heading, include_abstract=show_abstract))
        return
    if fmt == Format.bibtex:
        typer.echo(format_bibtex(results))
        return
    _summary(data, prefix=summary_prefix)
    for number, item in enumerate(results, 1):
        paper = item.get("paper", item)
        _paper(
            paper,
            number,
            sources=item.get("sources"),
            score=item.get("score"),
            abstract=show_abstract,
        )


@app.command()
def search(
    query: str = typer.Argument(..., help="Search query (supports Boolean AND/OR/NOT and quoted phrases)"),
    sources: list[str] | None = typer.Option(None, "--sources", "-s", help="Filter providers (repeatable or comma-separated)"),
    mode: Mode = typer.Option(Mode.quick, help="quick or deep"),
    sort: SortOrder = typer.Option(SortOrder.relevance, help="relevance, recent, or citations"),
    limit: int = typer.Option(10, "--limit", "-n", help="Max results (1-100)"),
    from_year: int | None = typer.Option(None, help="Start publication year"),
    to_year: int | None = typer.Option(None, help="End publication year"),
    from_date: str | None = typer.Option(None, help="Start publication date (YYYY-MM-DD)"),
    to_date: str | None = typer.Option(None, help="End publication date (YYYY-MM-DD)"),
    author: str | None = typer.Option(None, help="Filter by author name"),
    venue: list[str] | None = typer.Option(None, "--venue", "-v", help="Filter by journal slug, name, or ISSN (repeatable/CSV)"),
    no_preprints: bool = typer.Option(False, "--no-preprints", help="Exclude preprints"),
    output: Output = typer.Option(Output.compact, help="compact or full"),
    abstract: bool = typer.Option(False, "--abstract", help="Show abstracts in text/markdown output (implies full)"),
    format: Format = typer.Option(Format.text, "--format", "-f", help="text, markdown, bibtex, or json"),
) -> None:
    """Search scholarly APIs and return ranked, deduplicated papers."""
    effective_output = Output.full if (abstract or format == Format.bibtex) else output
    with TerminalProgress(f"Searching for '{query}'...") as progress:
        data = api.search_papers(
            query,
            sources=_split_csv(sources),
            mode=mode.value,
            sort=sort.value,
            limit=limit,
            from_year=from_year,
            to_year=to_year,
            from_date=from_date,
            to_date=to_date,
            author=author,
            venue=_split_csv(venue),
            include_preprints=not no_preprints,
            output=effective_output.value,
            on_progress=progress.update if progress.enabled else None,
        )
    _emit_list(
        data,
        format,
        heading=f"Search: {query}",
        show_abstract=abstract or output == Output.full,
    )


@app.command("get")
def get_papers(
    identifiers: list[str] = typer.Argument(..., help="1-15 DOI, PMID, OpenAlex (W...), or arXiv identifiers"),
    output: Output = typer.Option(Output.full, help="full or compact"),
    format: Format = typer.Option(Format.text, "--format", "-f", help="text, markdown, bibtex, or json"),
) -> None:
    """Fetch verified metadata and available abstracts by identifier."""
    with TerminalProgress(f"Fetching {len(identifiers)} identifier(s)...") as progress:
        data = api.get_papers(
            identifiers,
            output=output.value,
            on_progress=progress.update if progress.enabled else None,
        )
    if _show_json_or_error(data, format):
        return
    items = data.get("results", [])
    if format == Format.markdown:
        typer.echo(format_markdown(items, heading="Paper Details", include_abstract=output == Output.full))
        return
    if format == Format.bibtex:
        typer.echo(format_bibtex(items))
        return
    for number, item in enumerate(items, 1):
        _paper(item["record"], number, sources=item.get("sources"), abstract=output == Output.full)
    for key in ("invalid", "not_found", "unresolved", "failures"):
        if data.get(key):
            _echo(
                f"{key}: {data[key]}",
                fg=typer.colors.RED if key in {"invalid", "failures"} else typer.colors.YELLOW,
            )


@app.command("related")
def related_papers(
    identifier: str = typer.Argument(..., help="DOI, OpenAlex ID (W...), PMID, or arXiv ID"),
    direction: RelatedDirection = typer.Option(RelatedDirection.both, "--direction", "-d", help="both, references, or citations"),
    sort: RelatedSort = typer.Option(RelatedSort.citations, help="citations or recent"),
    limit: int = typer.Option(10, "--limit", "-n", help="Max results per list (1-100)"),
    from_year: int | None = typer.Option(None, help="Only include related papers from this year onward"),
    output: Output = typer.Option(Output.compact, help="compact or full"),
    abstract: bool = typer.Option(False, "--abstract", help="Show abstracts (implies full)"),
    format: Format = typer.Option(Format.text, "--format", "-f", help="text, markdown, bibtex, or json"),
) -> None:
    """Find outgoing references and/or incoming citing papers via OpenAlex."""
    effective_output = Output.full if (abstract or format == Format.bibtex) else output
    with TerminalProgress(f"Fetching related papers for {identifier}...") as progress:
        data = api.get_related_papers(
            identifier,
            direction=direction.value,
            sort=sort.value,
            limit=limit,
            from_year=from_year,
            output=effective_output.value,
            on_progress=progress.update if progress.enabled else None,
        )
    if _show_json_or_error(data, format):
        return
    if format in {Format.markdown, Format.bibtex}:
        combined = []
        for relation in ("references", "citations"):
            branch = data.get(relation)
            if branch:
                combined.extend(branch.get("results", []))
        if format == Format.markdown:
            typer.echo(format_markdown(combined, heading=f"Related: {data['identifier']}", include_abstract=abstract or output == Output.full))
        else:
            typer.echo(format_bibtex(combined))
        return

    status = data["status"]
    _echo(
        f"ID: {data['identifier']} | status={status} | sort={data['sort']} | failures={len(data['failures'])}",
        fg=(
            typer.colors.RED if status in {"error", "invalid"}
            else typer.colors.GREEN if status == "ok"
            else typer.colors.YELLOW
        ),
    )
    if data.get("paper"):
        _echo(f"Target: {data['paper'].get('title')}", fg=typer.colors.CYAN, bold=True)
        typer.echo()
    for relation in ("references", "citations"):
        branch = data.get(relation)
        if branch is None:
            continue
        _echo(
            f"{relation}: total={branch['total']} | returned={branch['returned']} | "
            f"has_more={'yes' if branch['has_more'] else 'no'} | complete={branch['complete']}",
            fg=typer.colors.CYAN,
            bold=True,
        )
        for number, paper in enumerate(branch["results"], 1):
            _paper(paper, number, abstract=abstract or output == Output.full)
    for source, message in data["failures"].items():
        _echo(f"Warning [{source}]: {message}", fg=typer.colors.YELLOW, indent="  ")


@track_app.command("venues")
def track_venues_cmd(
    venue: list[str] | None = typer.Option(None, "--venue", "-v", help="Venue slug, alias, or ISSN (repeatable/CSV)"),
    tag: str | None = typer.Option(None, "--tag", "-t", help="Filter configured venues by tag (e.g. bioinformatics)"),
    query: str | None = typer.Option(None, "--query", "-q", help="Optional keyword filter"),
    days: int = typer.Option(7, help="Lookback window in days"),
    from_date: str | None = typer.Option(None, help="Window start (YYYY-MM-DD)"),
    to_date: str | None = typer.Option(None, help="Window end (YYYY-MM-DD)"),
    all_types: bool = typer.Option(False, "--all-types", help="Include editorials, corrections, and other non-article items"),
    limit: int = typer.Option(20, "--limit", "-n", help="Max results (1-100)"),
    output: Output = typer.Option(Output.compact),
    abstract: bool = typer.Option(False, "--abstract", help="Show abstracts (implies full)"),
    format: Format = typer.Option(Format.text, "--format", "-f"),
) -> None:
    """Track recent papers from configured journals, tags, or raw ISSNs."""
    effective_output = Output.full if (abstract or format == Format.bibtex) else output
    with TerminalProgress("Tracking journals...") as progress:
        data = api.track_venues(
            days=days,
            venues=_split_csv(venue),
            tag=tag,
            query=query,
            from_date=from_date,
            to_date=to_date,
            article_types="all" if all_types else "articles",
            limit=limit,
            output=effective_output.value,
            on_progress=progress.update if progress.enabled else None,
        )
    _emit_list(
        data,
        format,
        heading=f"Tracked Venues ({data.get('window_start', '')}..{data.get('window_end', '')})",
        summary_prefix=f"venues {data.get('window_start', '')}..{data.get('window_end', '')} | ",
        show_abstract=abstract or output == Output.full,
    )


@track_app.command("preprints")
def track_preprints_cmd(
    query: str | None = typer.Option(None, "--query", "-q", help="Optional keyword query"),
    sources: list[str] | None = typer.Option(None, "--sources", "-s", help="arxiv, biorxiv, medrxiv (repeatable/CSV)"),
    category: list[str] | None = typer.Option(None, "--category", "-c", help="arXiv or bioRxiv category (repeatable/CSV)"),
    days: int = typer.Option(7, help="Lookback window in days"),
    from_date: str | None = typer.Option(None, help="Window start (YYYY-MM-DD)"),
    to_date: str | None = typer.Option(None, help="Window end (YYYY-MM-DD)"),
    limit: int = typer.Option(20, "--limit", "-n", help="Max results (1-100)"),
    output: Output = typer.Option(Output.compact),
    abstract: bool = typer.Option(False, "--abstract", help="Show abstracts (implies full)"),
    format: Format = typer.Option(Format.text, "--format", "-f"),
) -> None:
    """Track recent preprints from arXiv, bioRxiv, and medRxiv."""
    effective_output = Output.full if (abstract or format == Format.bibtex) else output
    with TerminalProgress("Tracking preprints...") as progress:
        data = api.track_preprints(
            days=days,
            query=query,
            sources=_split_csv(sources),
            categories=_split_csv(category),
            from_date=from_date,
            to_date=to_date,
            limit=limit,
            output=effective_output.value,
            on_progress=progress.update if progress.enabled else None,
        )
    _emit_list(
        data,
        format,
        heading=f"Tracked Preprints ({data.get('window_start', '')}..{data.get('window_end', '')})",
        summary_prefix=f"preprints {data.get('window_start', '')}..{data.get('window_end', '')} | ",
        show_abstract=abstract or output == Output.full,
    )


def _run_watchlist(
    name: str,
    days: int | None,
    from_date: str | None,
    to_date: str | None,
    limit: int | None,
    output: Output,
    abstract: bool,
    fmt: Format,
) -> None:
    effective_output = Output.full if (abstract or fmt == Format.bibtex) else output
    with TerminalProgress(f"Running watchlist '{name}'...") as progress:
        data = api.track_watchlist(
            name,
            days=days,
            from_date=from_date,
            to_date=to_date,
            limit=limit,
            output=effective_output.value,
            on_progress=progress.update if progress.enabled else None,
        )
    _emit_list(
        data,
        fmt,
        heading=f"Watchlist: {name} ({data.get('window_start', '')}..{data.get('window_end', '')})",
        summary_prefix=f"watchlist={name} {data.get('window_start', '')}..{data.get('window_end', '')} | ",
        show_abstract=abstract or output == Output.full,
    )


@track_app.command("watchlist")
def track_watchlist_cmd(
    name: str = typer.Argument(..., help="Watchlist slug from watchlists.yml"),
    days: int | None = typer.Option(None, help="Override watchlist lookback window in days"),
    from_date: str | None = typer.Option(None, help="Window start (YYYY-MM-DD)"),
    to_date: str | None = typer.Option(None, help="Window end (YYYY-MM-DD)"),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Override max results (1-100)"),
    output: Output = typer.Option(Output.compact),
    abstract: bool = typer.Option(False, "--abstract", help="Show abstracts (implies full)"),
    format: Format = typer.Option(Format.text, "--format", "-f"),
) -> None:
    """Run a configured watchlist preset (venues and/or preprints)."""
    _run_watchlist(name, days, from_date, to_date, limit, output, abstract, format)


@app.command("watch")
def watch_cmd(
    name: str = typer.Argument(..., help="Watchlist slug from watchlists.yml"),
    days: int | None = typer.Option(None, help="Override watchlist lookback window in days"),
    from_date: str | None = typer.Option(None, help="Window start (YYYY-MM-DD)"),
    to_date: str | None = typer.Option(None, help="Window end (YYYY-MM-DD)"),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Override max results (1-100)"),
    output: Output = typer.Option(Output.compact),
    abstract: bool = typer.Option(False, "--abstract", help="Show abstracts (implies full)"),
    format: Format = typer.Option(Format.text, "--format", "-f"),
) -> None:
    """Shortcut for `track watchlist <name>`."""
    _run_watchlist(name, days, from_date, to_date, limit, output, abstract, format)


@app.command("venues")
def list_venues_cmd(
    tag: str | None = typer.Option(None, "--tag", "-t", help="Filter venues by tag"),
    format: SimpleFormat = typer.Option(SimpleFormat.text, "--format", "-f"),
) -> None:
    """List enabled tracked journals, ISSNs, and tags."""
    data = api.list_config("venues")
    if tag:
        needle = tag.strip().casefold()
        data["venues"] = {
            slug: v for slug, v in data["venues"].items()
            if any(t.casefold() == needle for t in v.get("tags", []))
        }
    if _show_json_or_error(data, format):
        return
    for slug, venue in data["venues"].items():
        _echo(f"{slug} | {venue['name']}", fg=typer.colors.CYAN, bold=True)
        tags_str = ", ".join(venue.get("tags", []))
        _echo(f"ISSN: {', '.join(venue['issns'])}" + (f" | tags: {tags_str}" if tags_str else ""), indent="   ")


@app.command("watchlists")
def list_watchlists_cmd(
    format: SimpleFormat = typer.Option(SimpleFormat.text, "--format", "-f"),
) -> None:
    """List configured tracking watchlists from watchlists.yml."""
    data = api.list_config("watchlists")
    if _show_json_or_error(data, format):
        return
    for slug, wl in data["watchlists"].items():
        _echo(f"{slug} | {wl['name']}", fg=typer.colors.CYAN, bold=True)
        if wl.get("description"):
            _echo(wl["description"], indent="   ")
        parts = [f"days={wl.get('days', 7)}"]
        if wl.get("venue_tags"):
            parts.append(f"venue_tags={','.join(wl['venue_tags'])}")
        if wl.get("venues"):
            parts.append(f"venues={','.join(wl['venues'])}")
        if wl.get("preprint_sources"):
            parts.append(f"preprints={','.join(wl['preprint_sources'])}")
        if wl.get("categories"):
            parts.append(f"categories={','.join(wl['categories'])}")
        _echo(" | ".join(parts), indent="   ")
        if wl.get("query"):
            _echo(f"query: {wl['query']}", fg=typer.colors.BRIGHT_BLACK, indent="   ")


@app.command("doctor")
def doctor_cmd(
    format: SimpleFormat = typer.Option(SimpleFormat.text, "--format", "-f"),
) -> None:
    """Check resolved configuration, enabled providers, and environment keys."""
    data = api.doctor_info()
    if _show_json_or_error(data, format):
        return
    _echo(
        f"mode={data['mode']} | providers={','.join(data['providers'])} | "
        f"preprints={','.join(data['preprint_sources'])} | "
        f"venues={data['venues']} | watchlists={data['watchlists']}",
        fg=typer.colors.GREEN,
    )
    _echo(f"config: {data['config_path'] or '(defaults)'}", indent="  ")
    _echo(f"venues_file: {data['venues_file']}", indent="  ")
    _echo(f"watchlists_file: {data['watchlists_file']}", indent="  ")
    env_summary = ", ".join(f"{k}={'set' if v else 'unset'}" for k, v in data["env"].items())
    _echo(f"env: {env_summary}", indent="  ")
