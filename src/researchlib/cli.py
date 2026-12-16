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

MAIN_EPILOG = """\
[bold cyan]Detailed Command Usage & Examples[/bold cyan]

[bold]1. search[/bold] — Multi-source search (OpenAlex, Europe PMC, PubMed, Crossref, arXiv)
  Usage:   rlib search [QUERY] [OPTIONS]   (QUERY optional if -a/--author is set)
  Filters: -s/--sources LIST   --scope SCOPE   --from-year/--to-year
           --from-date/--to-date   -v/--venue LIST   --no-preprints
           -a/--author NAME|ORCID|A... (repeatable)
           --author-role any|first|last|corresponding   --author-match any|all
  Scope:   title_abstract (default) | title_abstract_keywords | title | all | semantic
  Ranking: --mode quick|deep   --sort relevance|recent|citations
  Output:  -n/--limit 1..100 (default 10)   --output compact|full
           --abstract          -f/--format text|markdown|bibtex|json
  Examples:
    rlib search "protein language model" -s openalex,arxiv --sort recent -n 15
    rlib search "small ORF" -v bioinformatics,nature-methods -f bibtex > refs.bib
    rlib search "microprotein" -a "Luis Pedro Coelho" --author-role last
    rlib search -a 0000-0002-9280-7885 --sort recent -n 10

[bold]2. get[/bold] — Fetch verified metadata & abstracts for 1-15 identifiers
  Usage:   rlib get <ID> [ID ...] [--output full|compact] [-f FORMAT]
  IDs:     DOI (10.1038/...), PMID (pmid:12345 / 12345),
           OpenAlex (W12345 / openalex:W12345), arXiv (2401.12345)
  Examples:
    rlib get 10.1038/s41586-024-01234-5 arxiv:2401.12345 pmid:12345678
    rlib get 10.1093/bioinformatics/btr275 -f bibtex

[bold]3. related[/bold] — References (outgoing) & citing works (incoming) via OpenAlex
  Usage:   rlib related <ID> [-d both|references|citations]
                             [--sort citations|recent] [--from-year YEAR]
                             [-n 1..100] [--abstract] [-f FORMAT]
  Examples:
    rlib related 10.1038/s41586-021-03819-2 -d citations --sort recent -n 20
    rlib related arxiv:2401.12345 -d references --from-year 2022 -f markdown

[bold]4. track venues[/bold] — Recent journal articles by journal name, slug, or ISSN
  Usage:   rlib track venues [-v NAME|SLUG|ISSN] [-q QUERY]
                             [--days N | --from-date/--to-date YYYY-MM-DD]
                             [--all-types] [-n 1..100 (default 20)] [-f FORMAT]
  Examples:
    rlib track venues -v "Nature,Science,Bioinformatics" --days 7
    rlib track venues -v "Nature Methods" -v "Cell Genomics" -q "protein"

[bold]5. track preprints[/bold] — Recent arXiv, bioRxiv, and medRxiv preprints
  Usage:   rlib track preprints [-q QUERY] [-s arxiv,biorxiv,medrxiv]
                                [-c/--category CAT] [--days N]
                                [--from-date/--to-date] [-n 20] [-f FORMAT]
  Examples:
    rlib track preprints -q "small ORF" -s arxiv,biorxiv --days 7
    rlib track preprints -c cs.LG,cs.AI -s arxiv --days 3

[bold]6. watch / track watchlist[/bold] — Watch custom journals or a watchlists.yml preset
  Usage:   rlib watch -v "Nature,Bioinformatics,Cell Genomics" [-q QUERY] [--days N]
           rlib watch <NAME> [-v OVERRIDE_VENUES] [--days N] [-n LIMIT] [-f FORMAT]
  Examples:
    rlib watch -v "Nature,Bioinformatics,Cell Genomics" --days 7
    rlib watch small-orfs --days 14
    rlib watch small-orfs -v "Nature,Science" -f markdown

[bold]7. venues / watchlists / doctor[/bold] — Inspect config & environment
  Usage:   rlib venues [-f text|json]
           rlib watchlists [-f text|json]
           rlib doctor [-f text|json]

[bold cyan]Config & Environment[/bold cyan]
  • Config lookup: RESEARCHLIB_CONFIG -> ./config/ -> ~/.config/researchlib/
  • Env keys (.env or ~/.config/researchlib/.env):
    OPENALEX_API_KEY, CONTACT_EMAIL, NCBI_API_KEY, RESEARCHLIB_NO_PROGRESS
  • Run `rlib <cmd> --help` (e.g. `rlib search --help`) for every option.
"""

TRACK_EPILOG = """\
[bold cyan]Examples[/bold cyan]
  rlib track venues -v "Nature,Science,Bioinformatics" --days 7
  rlib track venues -v "Nature Methods" -v "Cell Genomics" -q "protein design" --from-date 2026-12-01
  rlib track preprints -q "small ORF" -s arxiv,biorxiv --days 7
  rlib track preprints -c cs.LG -s arxiv --days 3
  rlib track watchlist small-orfs --days 14
"""

app = typer.Typer(
    no_args_is_help=True,
    rich_markup_mode="rich",
    help="Stateless real-time scientific literature search, citation exploration, and journal/preprint tracking.",
    epilog=MAIN_EPILOG,
)
track_app = typer.Typer(
    no_args_is_help=True,
    rich_markup_mode="rich",
    help="Track recent publications from journals (venues), preprints, or watchlists.",
    epilog=TRACK_EPILOG,
)
app.add_typer(track_app, name="track")


class Mode(str, Enum):
    quick = "quick"
    deep = "deep"


class SearchScope(str, Enum):
    title_abstract = "title_abstract"
    title_abstract_keywords = "title_abstract_keywords"
    title = "title"
    all = "all"
    semantic = "semantic"


class SortOrder(str, Enum):
    relevance = "relevance"
    recent = "recent"
    citations = "citations"


class AuthorRole(str, Enum):
    any = "any"
    first = "first"
    last = "last"
    corresponding = "corresponding"


class AuthorMatch(str, Enum):
    any = "any"
    all = "all"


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


def _split_authors(values: list[str] | None) -> list[str] | None:
    """Split repeatable --author options on ';' only (preserving commas in 'Last, First')."""
    if not values:
        return None
    items = [part.strip() for raw in values for part in raw.split(";") if part.strip()]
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


@app.command(
    epilog=(
        "[bold cyan]Examples[/bold cyan]\n"
        '  rlib search "protein language model" -s openalex,arxiv --sort recent --from-year 2025 -n 15\n'
        '  rlib search "small ORF" -v bioinformatics,nature-methods -f bibtex > refs.bib\n'
        '  rlib search "microprotein" -a "Luis Pedro Coelho" --author-role last\n'
        '  rlib search -a "Peer Bork" -a "Luis Pedro Coelho" --author-match all --sort recent\n'
        "  rlib search -a 0000-0002-9280-7885 --sort recent -n 10"
    )
)
def search(
    query: str | None = typer.Argument(
        None, help="Search query (Boolean AND/OR/NOT and quoted phrases; optional if -a/--author is set)."
    ),
    sources: list[str] | None = typer.Option(
        None, "--sources", "-s",
        help="Providers to query: openalex, europe_pmc, pubmed, crossref, arxiv (repeatable or comma-separated; default: all enabled).",
    ),
    scope: SearchScope = typer.Option(
        SearchScope.title_abstract, "--scope",
        help="Search field scope: title_abstract (default), title_abstract_keywords, title, all, or semantic.",
    ),
    mode: Mode = typer.Option(Mode.quick, help="Candidate budget mode: quick (fast) or deep (broader recall)."),
    sort: SortOrder | None = typer.Option(
        None, "--sort",
        help="Result ordering: relevance (default with query), recent (default for author-only), or citations.",
    ),
    limit: int = typer.Option(10, "--limit", "-n", help="Max results to display (clamped to 1-100)."),
    from_year: int | None = typer.Option(None, help="Start publication year (inclusive)."),
    to_year: int | None = typer.Option(None, help="End publication year (inclusive)."),
    from_date: str | None = typer.Option(None, help="Start publication date (YYYY-MM-DD, inclusive)."),
    to_date: str | None = typer.Option(None, help="End publication date (YYYY-MM-DD, inclusive)."),
    author: list[str] | None = typer.Option(
        None, "--author", "-a",
        help="Filter by author name, ORCID (0000-...), or OpenAlex ID (A...); repeatable or ';'-separated.",
    ),
    author_role: AuthorRole = typer.Option(
        AuthorRole.any, "--author-role",
        help="Author position filter: any (default), first, last, or corresponding.",
    ),
    author_match: AuthorMatch = typer.Option(
        AuthorMatch.any, "--author-match",
        help="Multi-author logic: any (OR, default) or all (AND, co-authored papers).",
    ),
    venue: list[str] | None = typer.Option(
        None, "--venue", "-v",
        help="Filter by journal slug (see `rlib venues`), name, or ISSN (repeatable or comma-separated).",
    ),
    no_preprints: bool = typer.Option(False, "--no-preprints", help="Exclude preprints (skips arXiv and preprint records)."),
    output: Output = typer.Option(Output.compact, help="Payload detail: compact (omits abstracts) or full."),
    abstract: bool = typer.Option(False, "--abstract", help="Print abstracts in text/markdown output (implies --output full)."),
    format: Format = typer.Option(Format.text, "--format", "-f", help="Output format: text, markdown, bibtex, or json."),
) -> None:
    """Search scholarly APIs by query, author (name/ORCID/OpenAlex ID), or both."""
    authors = _split_authors(author)
    if not (query and query.strip()) and not authors:
        raise typer.BadParameter("provide a search QUERY or at least one --author / -a filter")
    effective_output = Output.full if (abstract or format == Format.bibtex) else output
    label = f"Searching for '{query}'..." if query else f"Searching papers by {', '.join(authors or [])}..."
    with TerminalProgress(label) as progress:
        data = api.search_papers(
            query,
            sources=_split_csv(sources),
            scope=scope.value,
            mode=mode.value,
            sort=sort.value if sort is not None else None,
            limit=limit,
            from_year=from_year,
            to_year=to_year,
            from_date=from_date,
            to_date=to_date,
            author=authors,
            author_role=author_role.value,
            author_match=author_match.value,
            venue=_split_csv(venue),
            include_preprints=not no_preprints,
            output=effective_output.value,
            on_progress=progress.update if progress.enabled else None,
        )
    heading = f"Search: {query}" if query else f"Author: {', '.join(authors or [])}"
    _emit_list(
        data,
        format,
        heading=heading,
        show_abstract=abstract or output == Output.full,
    )


@app.command(
    "get",
    epilog=(
        "[bold cyan]Examples[/bold cyan]\n"
        "  rlib get 10.1038/s41586-024-01234-5 arxiv:2401.12345 pmid:12345678\n"
        "  rlib get 10.1093/bioinformatics/btr275 -f bibtex\n"
        "  rlib get W2123456789 --output compact -f json"
    ),
)
def get_papers(
    identifiers: list[str] = typer.Argument(
        ..., help="1-15 identifiers: DOI, PMID (pmid:... or digits), OpenAlex (W...), or arXiv ID (2401.12345 / arxiv:...)."
    ),
    output: Output = typer.Option(Output.full, help="Payload detail: full (with abstracts) or compact."),
    format: Format = typer.Option(Format.text, "--format", "-f", help="Output format: text, markdown, bibtex, or json."),
) -> None:
    """Fetch verified metadata and available abstracts for 1-15 identifiers."""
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


@app.command(
    "related",
    epilog=(
        "[bold cyan]Examples[/bold cyan]\n"
        "  rlib related 10.1038/s41586-021-03819-2 -d citations --sort recent --from-year 2025 -n 20\n"
        "  rlib related arxiv:2401.12345 -d references --sort citations -f markdown\n"
        "  rlib related pmid:21551138 -n 10"
    ),
)
def related_papers(
    identifier: str = typer.Argument(..., help="Target paper ID: DOI, OpenAlex ID (W...), PMID, or arXiv ID."),
    direction: RelatedDirection = typer.Option(
        RelatedDirection.both, "--direction", "-d",
        help="Citation direction: both, references (outgoing), or citations (incoming).",
    ),
    sort: RelatedSort = typer.Option(
        RelatedSort.citations,
        help="Ordering: citations (most cited first) or recent (newest first).",
    ),
    limit: int = typer.Option(10, "--limit", "-n", help="Max results per direction list (clamped to 1-100)."),
    from_year: int | None = typer.Option(None, help="Only include related papers published from this year onward."),
    output: Output = typer.Option(Output.compact, help="Payload detail: compact or full."),
    abstract: bool = typer.Option(False, "--abstract", help="Print abstracts in text/markdown output (implies --output full)."),
    format: Format = typer.Option(Format.text, "--format", "-f", help="Output format: text, markdown, bibtex, or json."),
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


@track_app.command(
    "venues",
    epilog=(
        "[bold cyan]Examples[/bold cyan]\n"
        '  rlib track venues -v "Nature,Science,Bioinformatics" --days 7\n'
        '  rlib track venues -v "Nature Methods" -v "Cell Genomics" -q "protein design" --from-date 2026-12-01\n'
        "  rlib track venues -v 1367-4811 --days 14 -n 30 -f markdown"
    ),
)
def track_venues_cmd(
    venue: list[str] | None = typer.Option(
        None, "--venue", "-v",
        help="Journal name(s), slug(s), alias(es), or ISSN(s) (repeatable/CSV; unknown names resolved via OpenAlex).",
    ),
    query: str | None = typer.Option(None, "--query", "-q", help="Optional keyword filter applied to tracked journals."),
    scope: SearchScope = typer.Option(
        SearchScope.title_abstract, "--scope",
        help="Search field scope for --query: title_abstract (default), title_abstract_keywords, title, all, or semantic.",
    ),
    days: int = typer.Option(7, help="Lookback window in days (ignored when both --from-date and --to-date are set)."),
    from_date: str | None = typer.Option(None, help="Explicit window start date (YYYY-MM-DD)."),
    to_date: str | None = typer.Option(None, help="Explicit window end date (YYYY-MM-DD)."),
    all_types: bool = typer.Option(False, "--all-types", help="Include editorials, corrections, and news (default: research articles only)."),
    limit: int = typer.Option(20, "--limit", "-n", help="Max results to display (clamped to 1-100)."),
    output: Output = typer.Option(Output.compact, help="Payload detail: compact or full."),
    abstract: bool = typer.Option(False, "--abstract", help="Print abstracts in text/markdown output (implies --output full)."),
    format: Format = typer.Option(Format.text, "--format", "-f", help="Output format: text, markdown, bibtex, or json."),
) -> None:
    """Track recent papers from any journal names, configured shortcuts, or raw ISSNs."""
    effective_output = Output.full if (abstract or format == Format.bibtex) else output
    with TerminalProgress("Tracking journals...") as progress:
        data = api.track_venues(
            days=days,
            venues=_split_csv(venue),
            query=query,
            scope=scope.value,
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


@track_app.command(
    "preprints",
    epilog=(
        "[bold cyan]Examples[/bold cyan]\n"
        '  rlib track preprints -q "small ORF" -s arxiv,biorxiv --days 7\n'
        "  rlib track preprints -c cs.LG,cs.AI -s arxiv --days 3 -n 25\n"
        "  rlib track preprints -s biorxiv -c bioinformatics --from-date 2026-12-01"
    ),
)
def track_preprints_cmd(
    query: str | None = typer.Option(None, "--query", "-q", help="Optional keyword or Boolean query."),
    scope: SearchScope = typer.Option(
        SearchScope.title_abstract, "--scope",
        help="Search field scope for --query: title_abstract (default), title_abstract_keywords, title, all, or semantic.",
    ),
    sources: list[str] | None = typer.Option(
        None, "--sources", "-s",
        help="Preprint servers: arxiv, biorxiv, medrxiv (repeatable or comma-separated; default: all three).",
    ),
    category: list[str] | None = typer.Option(
        None, "--category", "-c",
        help="arXiv category (e.g. cs.LG, q-bio.QM) or bioRxiv category (e.g. bioinformatics); repeatable/CSV.",
    ),
    days: int = typer.Option(7, help="Lookback window in days."),
    from_date: str | None = typer.Option(None, help="Explicit window start date (YYYY-MM-DD)."),
    to_date: str | None = typer.Option(None, help="Explicit window end date (YYYY-MM-DD)."),
    limit: int = typer.Option(20, "--limit", "-n", help="Max results to display (clamped to 1-100)."),
    output: Output = typer.Option(Output.compact, help="Payload detail: compact or full."),
    abstract: bool = typer.Option(False, "--abstract", help="Print abstracts in text/markdown output (implies --output full)."),
    format: Format = typer.Option(Format.text, "--format", "-f", help="Output format: text, markdown, bibtex, or json."),
) -> None:
    """Track recent preprints from arXiv, bioRxiv, and medRxiv."""
    effective_output = Output.full if (abstract or format == Format.bibtex) else output
    with TerminalProgress("Tracking preprints...") as progress:
        data = api.track_preprints(
            days=days,
            query=query,
            scope=scope.value,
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
    venues: list[str] | None,
    scope: SearchScope | None,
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
            venues=venues,
            scope=scope.value if scope is not None else None,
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


@track_app.command(
    "watchlist",
    epilog=(
        "[bold cyan]Examples[/bold cyan]\n"
        "  rlib track watchlist gmgc-resources\n"
        '  rlib track watchlist gmgc-resources --scope title_abstract_keywords --days 14\n'
        '  rlib track watchlist gmgc-resources -v "Nature,Science,Bioinformatics"'
    ),
)
def track_watchlist_cmd(
    name: str = typer.Argument(..., help="Watchlist slug from watchlists.yml (run `rlib watchlists` to list)."),
    venue: list[str] | None = typer.Option(
        None, "--venue", "-v",
        help="Override the watchlist's journals with custom journal name(s)/ISSN(s) (repeatable/CSV).",
    ),
    scope: SearchScope | None = typer.Option(
        None, "--scope",
        help="Override search scope: title_abstract (default), title_abstract_keywords, title, all, or semantic.",
    ),
    days: int | None = typer.Option(None, help="Override watchlist lookback window in days."),
    from_date: str | None = typer.Option(None, help="Explicit window start date (YYYY-MM-DD)."),
    to_date: str | None = typer.Option(None, help="Explicit window end date (YYYY-MM-DD)."),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Override max results (clamped to 1-100)."),
    output: Output = typer.Option(Output.compact, help="Payload detail: compact or full."),
    abstract: bool = typer.Option(False, "--abstract", help="Print abstracts in text/markdown output (implies --output full)."),
    format: Format = typer.Option(Format.text, "--format", "-f", help="Output format: text, markdown, bibtex, or json."),
) -> None:
    """Run a configured watchlist preset (optionally overriding its journal list or scope)."""
    _run_watchlist(name, _split_csv(venue), scope, days, from_date, to_date, limit, output, abstract, format)


@app.command(
    "watch",
    epilog=(
        "[bold cyan]Examples[/bold cyan]\n"
        '  rlib watch -v "Nature,Bioinformatics,Cell Genomics" --days 7\n'
        '  rlib watch -v "Nature Methods" -v "Genome Biology" -q "protein" --scope title\n'
        "  rlib watch gmgc-resources --days 30\n"
        '  rlib watch gmgc-resources --scope all -f markdown'
    ),
)
def watch_cmd(
    name: str | None = typer.Argument(
        None,
        help="Optional watchlist slug from watchlists.yml (omit when passing custom journals via -v/--venue).",
    ),
    venue: list[str] | None = typer.Option(
        None, "--venue", "-v",
        help="Custom journal name(s), slug(s), or ISSN(s) to watch (repeatable/CSV; overrides preset journals if NAME is given).",
    ),
    query: str | None = typer.Option(
        None, "--query", "-q",
        help="Optional keyword filter when watching custom journals without a watchlist name.",
    ),
    scope: SearchScope | None = typer.Option(
        None, "--scope",
        help="Search field scope: title_abstract (default), title_abstract_keywords, title, all, or semantic.",
    ),
    days: int | None = typer.Option(None, help="Lookback window in days (default: preset days or 7)."),
    from_date: str | None = typer.Option(None, help="Explicit window start date (YYYY-MM-DD)."),
    to_date: str | None = typer.Option(None, help="Explicit window end date (YYYY-MM-DD)."),
    all_types: bool = typer.Option(False, "--all-types", help="Include editorials/corrections when watching custom journals."),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Max results (clamped to 1-100; default: preset limit or 20)."),
    output: Output = typer.Option(Output.compact, help="Payload detail: compact or full."),
    abstract: bool = typer.Option(False, "--abstract", help="Print abstracts in text/markdown output (implies --output full)."),
    format: Format = typer.Option(Format.text, "--format", "-f", help="Output format: text, markdown, bibtex, or json."),
) -> None:
    """Watch custom journal names (-v/--venue) or run a watchlists.yml preset."""
    venue_list = _split_csv(venue)
    if name:
        _run_watchlist(name, venue_list, scope, days, from_date, to_date, limit, output, abstract, format)
        return
    if not venue_list:
        raise typer.BadParameter("provide a watchlist NAME (see `rlib watchlists`) or custom journals via --venue / -v")
    effective_output = Output.full if (abstract or format == Format.bibtex) else output
    with TerminalProgress("Tracking journals...") as progress:
        data = api.track_venues(
            days=days if days is not None else 7,
            venues=venue_list,
            query=query,
            scope=scope.value if scope is not None else None,
            from_date=from_date,
            to_date=to_date,
            article_types="all" if all_types else "articles",
            limit=limit if limit is not None else 20,
            output=effective_output.value,
            on_progress=progress.update if progress.enabled else None,
        )
    _emit_list(
        data,
        format,
        heading=f"Watched Journals ({data.get('window_start', '')}..{data.get('window_end', '')})",
        summary_prefix=f"venues {data.get('window_start', '')}..{data.get('window_end', '')} | ",
        show_abstract=abstract or output == Output.full,
    )


@app.command("venues")
def list_venues_cmd(
    format: SimpleFormat = typer.Option(SimpleFormat.text, "--format", "-f", help="Output format: text or json."),
) -> None:
    """List built-in journal shortcuts and verified ISSNs from venues.yml."""
    data = api.list_config("venues")
    if _show_json_or_error(data, format):
        return
    for slug, venue in data["venues"].items():
        _echo(f"{slug} | {venue['name']}", fg=typer.colors.CYAN, bold=True)
        aliases = venue.get("aliases") or []
        suffix = f" | aliases: {', '.join(aliases)}" if aliases else ""
        _echo(f"ISSN: {', '.join(venue['issns'])}{suffix}", indent="   ")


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
        if wl.get("venues"):
            parts.append(f"venues={', '.join(wl['venues'])}")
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
