"""CLI parity, decoupled from MCP SDK, with mocked services; zero live API calls."""
import json
import sys
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from researchlib import app as facade
from researchlib import cli
from researchlib.models import (
    Author,
    PaperRecord,
    RealtimeSearchResult,
    RelatedPaperList,
    RelatedPapersResult,
    SearchHit,
    TrackResult,
)

runner = CliRunner()

CASES = [
    (
        "search_papers",
        ["search", "protein language model"],
        dict(
            query="protein language model",
            sources=None,
            scope="title_abstract",
            mode="quick",
            sort=None,
            limit=10,
            from_year=None,
            to_year=None,
            from_date=None,
            to_date=None,
            author=None,
            author_role="any",
            author_match="any",
            venue=None,
            include_preprints=True,
            output="compact",
        ),
    ),
    (
        "search_papers",
        [
            "search", "protein", "-s", "openalex,arxiv", "--scope", "title", "--mode", "deep", "--sort", "recent",
            "--from-year", "2020", "--to-year", "2026", "-a", "Coelho, Luis Pedro", "-a", "Peer Bork",
            "--author-role", "last", "--author-match", "all", "--venue", "nature,bioinformatics",
            "--no-preprints", "-n", "25", "--output", "full",
        ],
        dict(
            query="protein",
            sources=["openalex", "arxiv"],
            scope="title",
            mode="deep",
            sort="recent",
            limit=25,
            from_year=2020,
            to_year=2026,
            from_date=None,
            to_date=None,
            author=["Coelho, Luis Pedro", "Peer Bork"],
            author_role="last",
            author_match="all",
            venue=["nature", "bioinformatics"],
            include_preprints=False,
            output="full",
        ),
    ),
    (
        "search_papers",
        ["search", "-a", "0000-0002-9280-7885", "-n", "5"],
        dict(
            query=None,
            sources=None,
            scope="title_abstract",
            mode="quick",
            sort=None,
            limit=5,
            from_year=None,
            to_year=None,
            from_date=None,
            to_date=None,
            author=["0000-0002-9280-7885"],
            author_role="any",
            author_match="any",
            venue=None,
            include_preprints=True,
            output="compact",
        ),
    ),
    (
        "get_papers",
        ["get", "10.1000/fixture", "pmid:42"],
        dict(identifiers=["10.1000/fixture", "pmid:42"], output="full"),
    ),
    (
        "get_related_papers",
        ["related", "10.1000/fixture", "-d", "citations", "--sort", "recent", "-n", "5", "--from-year", "2024"],
        dict(
            identifier="10.1000/fixture",
            direction="citations",
            sort="recent",
            limit=5,
            from_year=2024,
            output="compact",
        ),
    ),
    (
        "track_venues",
        ["track", "venues", "-v", "Nature,Bioinformatics", "-q", "protein", "--scope", "all", "--days", "14", "-n", "15"],
        dict(
            days=14,
            venues=["Nature", "Bioinformatics"],
            query="protein",
            scope="all",
            from_date=None,
            to_date=None,
            article_types="articles",
            limit=15,
            output="compact",
        ),
    ),
    (
        "track_preprints",
        ["track", "preprints", "-q", "small ORF", "-s", "arxiv,biorxiv", "-c", "q-bio.QM", "--days", "7"],
        dict(
            days=7,
            query="small ORF",
            scope="title_abstract",
            sources=["arxiv", "biorxiv"],
            categories=["q-bio.QM"],
            from_date=None,
            to_date=None,
            limit=20,
            output="compact",
        ),
    ),
    (
        "track_watchlist",
        ["track", "watchlist", "small-orfs", "-v", "Nature,Science", "--scope", "title_abstract_keywords", "--days", "14", "-n", "15"],
        dict(name="small-orfs", venues=["Nature", "Science"], scope="title_abstract_keywords", days=14, from_date=None, to_date=None, limit=15, output="compact"),
    ),
    (
        "track_watchlist",
        ["watch", "small-orfs"],
        dict(name="small-orfs", venues=None, scope=None, days=None, from_date=None, to_date=None, limit=None, output="compact"),
    ),
    (
        "track_venues",
        ["watch", "-v", "Nature,Bioinformatics,Cell Genomics", "-q", "microprotein", "--scope", "title", "--days", "10", "-n", "12"],
        dict(
            days=10,
            venues=["Nature", "Bioinformatics", "Cell Genomics"],
            query="microprotein",
            scope="title",
            from_date=None,
            to_date=None,
            article_types="articles",
            limit=12,
            output="compact",
        ),
    ),
]


@pytest.fixture
def mock_services(monkeypatch):
    monkeypatch.setattr(facade, "_shared_http", lambda: object())
    paper = PaperRecord(
        title="Fixture microprotein paper",
        authors=[Author(name="Alice Smith"), Author(name="Bob Jones")],
        doi="10.1000/fixture",
        year=2025,
        published_date="2025-10-12",
        journal="Bioinformatics",
        url="https://doi.org/10.1000/fixture",
        source="openalex",
        abstract="Observed translation evidence across samples.",
        citation_count=12,
    )
    search = RealtimeSearchResult(
        status="ok",
        query="protein",
        sources=["openalex"],
        sort="relevance",
        returned=1,
        raw_candidates=1,
        unique_candidates=1,
        results=[SearchHit(
            paper=paper,
            sources=["openalex"],
            source_ranks={"openalex": 1},
            score=1.5,
            keyword_score=1,
            bm25_score=0.5,
        )],
    )
    track = TrackResult(
        status="ok",
        source_type="venues",
        window_start="2026-11-01",
        window_end="2026-11-07",
        returned=1,
        raw_candidates=1,
        unique_candidates=1,
        results=[paper],
    )
    related = RelatedPapersResult(
        identifier=paper.doi,
        doi=paper.doi,
        openalex_id="W1",
        status="ok",
        direction="citations",
        sort="recent",
        limit=10,
        paper=paper,
        complete=True,
        references=None,
        citations=RelatedPaperList(total=1, returned=1, complete=True, results=[paper]),
    )
    monkeypatch.setattr(facade.SearchService, "search", lambda *a, **kw: search)
    monkeypatch.setattr(facade.RealtimeTracker, "track_venues", lambda *a, **kw: track)
    monkeypatch.setattr(facade.RealtimeTracker, "track_preprints", lambda *a, **kw: track)
    monkeypatch.setattr(facade.RealtimeTracker, "track_watchlist", lambda *a, **kw: track)
    monkeypatch.setattr(facade.RelatedPapersService, "fetch", lambda *a, **kw: related)
    monkeypatch.setattr(
        facade.DetailsService,
        "fetch",
        lambda *a, **kw: {
            "status": "ok",
            "returned": 1,
            "results": [{
                "requested_id": paper.doi,
                "verified": True,
                "sources": ["openalex"],
                "record": paper.model_dump(mode="json"),
            }],
            "invalid": [],
            "not_found": [],
            "unresolved": [],
            "failures": {},
            "complete": True,
        },
    )


def test_cli_does_not_import_mcp_server():
    assert "researchlib.mcp_server" not in cli.__dict__


@pytest.mark.parametrize("name,args,kwargs", CASES)
def test_json_matches_facade_serialization_and_parameters(mock_services, name, args, kwargs):
    fn = getattr(facade, name)
    expected = fn(**kwargs)
    with patch.object(cli.api, name, wraps=fn) as called:
        result = runner.invoke(cli.app, [*args, "--format", "json"], color=True)
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == expected
        assert "\x1b[" not in result.stdout
        called.assert_called_once()


@pytest.mark.parametrize("name,args,kwargs", CASES)
def test_human_markdown_and_bibtex_outputs(mock_services, name, args, kwargs):
    for fmt in ("text", "markdown", "bibtex"):
        result = runner.invoke(cli.app, [*args, "--format", fmt], color=True)
        assert result.exit_code == 0, (fmt, result.output)
        assert result.stdout.strip()
        assert "\x1b[" not in result.stdout
        if fmt == "bibtex":
            assert "@" in result.stdout and "title =" in result.stdout
        elif fmt == "markdown":
            assert "Fixture microprotein paper" in result.stdout


def test_text_output_displays_author_journal_date_url_and_abstract(mock_services):
    result = runner.invoke(cli.app, ["search", "microprotein", "--abstract"])
    assert result.exit_code == 0
    assert "Alice Smith" in result.stdout
    assert "Bioinformatics" in result.stdout
    assert "2025-10-12" in result.stdout
    assert "https://doi.org/10.1000/fixture" in result.stdout
    assert "Observed translation evidence" in result.stdout


def test_venues_watchlists_and_doctor_commands():
    from researchlib.config import load_settings
    from researchlib.watchlists import load_watchlists

    venues = runner.invoke(cli.app, ["venues"])
    assert venues.exit_code == 0 and "bioinformatics" in venues.stdout
    configured_wls = load_watchlists(load_settings().tracking.watchlists_file)
    first_slug = next(iter(configured_wls))
    watchlists = runner.invoke(cli.app, ["watchlists"])
    assert watchlists.exit_code == 0 and first_slug in watchlists.stdout
    watch_no_args = runner.invoke(cli.app, ["watch"])
    assert watch_no_args.exit_code != 0
    doctor = runner.invoke(cli.app, ["doctor", "--format", "json"])
    assert doctor.exit_code == 0
    data = json.loads(doctor.stdout)
    assert data["mode"] == "stateless"
    assert "arxiv" in data["providers"]
    assert "biorxiv" in data["preprint_sources"]
    assert data["venues"] == 22 and data["watchlists"] == len(configured_wls)


@pytest.mark.parametrize("tty,no_color,expected_color", [
    (True, False, True),
    (False, False, False),
    (True, True, False),
])
def test_tty_color_and_no_color_environment(monkeypatch, capsys, tty, no_color, expected_color):
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: tty)
    monkeypatch.delenv("NO_COLOR", raising=False)
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    cli._echo("Readable status", fg="green", bold=True)
    output = capsys.readouterr().out
    assert ("\x1b[" in output) == expected_color
    assert "Readable status" in output


def test_terminal_progress_renders_to_tty_stderr_and_clears(monkeypatch):
    import io

    from researchlib.progress import TerminalProgress

    class FakeTTY(io.StringIO):
        encoding = "utf-8"

        def isatty(self):
            return True

    monkeypatch.delenv("RESEARCHLIB_NO_PROGRESS", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    fake_time = [10.0]
    buf = FakeTTY()
    with TerminalProgress("Searching 5 sources...", stream=buf, interval=0.5, monotonic=lambda: fake_time[0]) as prog:
        assert prog.enabled is True
        fake_time[0] = 11.2
        prog.update("Searching (1/5): openalex (20)")
    rendered = buf.getvalue()
    assert "Searching 5 sources..." in rendered
    assert "Searching (1/5): openalex (20) (1.2s)" in rendered
    assert rendered.endswith("\r")


def test_terminal_progress_reads_stderr_width_when_stdout_redirected(monkeypatch):
    import io
    import os

    from researchlib.progress import TerminalProgress, _display_width

    class FakeStderrTTY(io.StringIO):
        encoding = "utf-8"

        def isatty(self):
            return True

        def fileno(self):
            return 2

    def fake_get_terminal_size(fd=1):
        if fd == 2:
            return os.terminal_size((74, 24))
        raise OSError("stdout is redirected to a file")

    monkeypatch.delenv("RESEARCHLIB_NO_PROGRESS", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(os, "get_terminal_size", fake_get_terminal_size)

    buf = FakeStderrTTY()
    long_msg = "Running watchlist 'amp-training-bias' (venues, 2021-06-25..2026-12-15)..."
    with TerminalProgress(long_msg, stream=buf, interval=0.5, monotonic=lambda: 0.0) as prog:
        prog.update("搜索中文微蛋白文献 " * 10)
    frames = [seg.rstrip() for seg in buf.getvalue().split("\r") if seg.strip()]
    assert frames
    # Every rendered frame must fit strictly within stderr width - 1 (73 cols) to prevent line wrap!
    assert all(_display_width(frame) <= 73 for frame in frames)
    assert "(0.0s)" in frames[0]


def test_terminal_progress_disabled_for_non_tty_and_env_override(monkeypatch):
    import io

    from researchlib.progress import TerminalProgress

    non_tty = io.StringIO()
    with TerminalProgress("Searching...", stream=non_tty) as prog:
        assert prog.enabled is False
        prog.update("ignored")
    assert non_tty.getvalue() == ""

    class FakeTTY(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setenv("RESEARCHLIB_NO_PROGRESS", "1")
    tty = FakeTTY()
    with TerminalProgress("Searching...", stream=tty) as prog:
        assert prog.enabled is False
    assert tty.getvalue() == ""


def test_search_service_emits_provider_progress_events():
    from researchlib.config import Settings
    from researchlib.models import DiscoveryPage
    from researchlib.providers.base import Provider, ProviderRegistry
    from researchlib.service import SearchService

    class QuickProvider(Provider):
        name = "mock"
        per_page = 10

        def discover(self, query, filters, cursor=None, *, per_page=None):
            return DiscoveryPage(records=[PaperRecord(title="Hit", source="mock")], done=True, actual_query=query)

        def enrich(self, identifiers):
            return []

    events = []
    registry = ProviderRegistry()
    registry.register(QuickProvider())
    SearchService(registry, Settings()).search("hit", on_progress=events.append)
    assert any("Searching 1 source" in msg for msg in events)
    assert any("mock (1)" in msg for msg in events)
    assert any("Merging & ranking" in msg for msg in events)
