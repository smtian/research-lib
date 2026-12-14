"""MCP tool-contract tests without an installed SDK or external API calls.

These exercise the actual mcp_server.py functions with a minimal registration stub.
They are *not* a substitute for the real SDK client test in test_mcp_server.py.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

from researchlib import app as facade
from researchlib.models import (
    Author,
    PaperRecord,
    RealtimeSearchResult,
    RelatedPaperList,
    RelatedPapersResult,
    SearchHit,
    TrackResult,
)
from researchlib.related import RelatedPapersService

MODULE_FILE = Path(__file__).resolve().parents[1] / "src/researchlib/mcp_server.py"
EXPECTED_TOOLS = {
    "search_papers",
    "get_papers",
    "get_related_papers",
    "track_venues",
    "track_preprints",
    "track_watchlist",
    "list_config",
}


@pytest.fixture
def server_module(monkeypatch):
    class FakeMCPServer:
        def __init__(self, *args, **kwargs):
            self.registered = {}
            self.description = kwargs.get("description")

        def tool(self):
            def register(func):
                self.registered[func.__name__] = func
                return func
            return register

        def run(self):
            raise AssertionError("no real stdio server must start in unit tests")

    mcp = types.ModuleType("mcp")
    mcp.__path__ = []
    server = types.ModuleType("mcp.server")
    server.__path__ = []
    mcpserver = types.ModuleType("mcp.server.mcpserver")
    mcpserver.MCPServer = FakeMCPServer
    monkeypatch.setitem(sys.modules, "mcp", mcp)
    monkeypatch.setitem(sys.modules, "mcp.server", server)
    monkeypatch.setitem(sys.modules, "mcp.server.mcpserver", mcpserver)

    spec = importlib.util.spec_from_file_location("researchlib._test_mcp_contract", MODULE_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def search_result():
    paper = PaperRecord(
        title="Microprotein coding potential study",
        year=2025,
        published_date="2025-08-12",
        authors=[Author(name="First Author"), Author(name="Other Author")],
        doi="10.1000/microprotein",
        abstract="This abstract is deliberately private to full output.",
        journal="Journal of Example Biology",
        source="pubmed",
        pmid="12345",
        citation_count=17,
        url="https://example.org/paper",
        query_ranks={"pubmed:q1": 1},
    )
    return RealtimeSearchResult(
        status="ok",
        query="microprotein",
        sources=["pubmed", "europe_pmc"],
        sort="relevance",
        returned=1,
        raw_candidates=3,
        unique_candidates=1,
        candidates_truncated=False,
        display_truncated=True,
        has_more=True,
        failures={},
        results=[SearchHit(
            paper=paper,
            sources=["pubmed", "europe_pmc"],
            source_ranks={"pubmed:q1": 1},
            score=3.1,
            keyword_score=1,
            bm25_score=2.1,
        )],
    )


@pytest.fixture
def track_result(search_result):
    return TrackResult(
        status="partial",
        source_type="preprints",
        window_start="2026-11-01",
        window_end="2026-11-12",
        returned=1,
        raw_candidates=2,
        unique_candidates=1,
        has_more=True,
        failures={"biorxiv": "rate limit"},
        results=[search_result.results[0].paper],
    )


def test_exact_tool_registration_contract(server_module):
    assert set(server_module.mcp.registered) == EXPECTED_TOOLS
    assert len(server_module.mcp.registered) == 7


def test_default_compact_search_excludes_abstract_and_nulls(server_module, search_result):
    compact = facade._search_payload(search_result, "compact")
    row = compact["results"][0]
    assert row["id"] == "10.1000/microprotein"
    assert row["title"] == "Microprotein coding potential study"
    assert row["first_author"] == "First Author"
    assert row["citation_count"] == 17
    assert row["abstract_available"] is True
    assert row["sources"] == ["pubmed", "europe_pmc"]
    assert row["score"] == 3.1
    assert all(v is not None for v in row.values())
    assert not set(row) & {"abstract", "authors", "paper", "raw", "field_sources", "source_ranks"}
    assert compact["status"] == "ok"
    assert compact["has_more"] is True
    assert "abstract is deliberately private" not in str(compact)


def test_full_search_keeps_nested_abstract_and_rank_components(server_module, search_result):
    full = facade._search_payload(search_result, "full")
    hit = full["results"][0]
    assert hit["paper"]["abstract"].startswith("This abstract")
    assert len(hit["paper"]["authors"]) == 2
    assert hit["keyword_score"] == 1
    assert hit["bm25_score"] == 2.1


def test_search_public_tool_routes_filters_sources_and_sort(server_module, search_result, monkeypatch):
    captured = {}

    def fake_search(self, query, **kwargs):
        captured.update(kwargs)
        captured["query"] = query
        return search_result

    monkeypatch.setattr(facade.SearchService, "search", fake_search)
    monkeypatch.setattr(facade, "_shared_http", lambda: object())
    response = server_module.search_papers(
        "microprotein",
        sources=["openalex", "pubmed"],
        mode="deep",
        sort="recent",
        limit=150,
        from_year=2020,
        to_year=2026,
        author="Jane Doe",
        include_preprints=False,
    )
    assert captured["query"] == "microprotein"
    assert captured["mode"] == "deep"
    assert captured["sort"] == "recent"
    assert captured["result_limit"] == 100
    assert captured["filters"].from_year == 2020
    assert captured["filters"].to_year == 2026
    assert captured["filters"].author == "Jane Doe"
    assert captured["filters"].include_preprints is False
    assert response["results"][0]["abstract_available"] is True
    assert "abstract" not in response["results"][0]


def test_search_rejects_bad_years_dates_and_sources(server_module):
    assert "from_year" in server_module.search_papers("microprotein", from_year=2025, to_year=2020)["error"]
    assert "from_date" in server_module.search_papers("microprotein", from_date="2026-12-10", to_date="2026-12-01")["error"]
    assert "unsupported search source" in server_module.search_papers("microprotein", sources=["bogus"])["error"]


def test_get_papers_routes_identifiers_and_output(server_module, monkeypatch):
    captured = {}

    def fake_fetch(self, identifiers, *, output="full"):
        captured["identifiers"] = identifiers
        captured["output"] = output
        return {"status": "not_found", "results": [], "invalid": [], "not_found": identifiers, "unresolved": [], "failures": {}, "complete": False}

    monkeypatch.setattr(facade.DetailsService, "fetch", fake_fetch)
    monkeypatch.setattr(facade, "_shared_http", lambda: object())
    result = server_module.get_papers(["pmid:12345", "openalex:W123"], output="compact")
    assert captured == {"identifiers": ["pmid:12345", "openalex:W123"], "output": "compact"}
    assert result["not_found"] == ["pmid:12345", "openalex:W123"]


def test_related_papers_compact_full_and_direction_routing(server_module, monkeypatch):
    captured = []
    paper = PaperRecord(
        title="Example citation",
        doi="10.1000/example",
        openalex_id="W1",
        source="openalex",
        citation_count=42,
        abstract="Evidence " * 1000,
        url="https://openalex.org/W1",
        authors=[Author(name="Author") for _ in range(30)],
        raw={"private": "raw payload"},
    )
    fixture = RelatedPapersResult(
        identifier="10.1000/example",
        doi="10.1000/example",
        openalex_id="W1",
        status="ok",
        direction="citations",
        sort="recent",
        limit=100,
        paper=paper,
        complete=True,
        references=None,
        citations=RelatedPaperList(results=[paper], total=1, returned=1, complete=True),
    )

    def fetch(self, identifier, **kwargs):
        captured.append((identifier, kwargs))
        return fixture

    monkeypatch.setattr(RelatedPapersService, "fetch", fetch)
    monkeypatch.setattr(facade, "_shared_http", lambda: object())
    compact = server_module.get_related_papers("10.1000/example", direction="citations", sort="recent", limit=150)
    full = server_module.get_related_papers("10.1000/example", direction="citations", sort="recent", output="full")
    assert captured[0][1]["direction"] == "citations"
    assert captured[0][1]["sort"] == "recent"
    assert compact["references"] is None
    assert compact["citations"]["results"][0]["citation_count"] == 42
    assert "abstract" not in compact["citations"]["results"][0]
    assert full["citations"]["results"][0]["abstract"] == paper.abstract
    assert len(json.dumps(compact)) < len(json.dumps(full)) / 3


def test_list_config_and_watchlist_validation(server_module):
    cfg = server_module.list_config()
    assert "venues" in cfg and "watchlists" in cfg and "search_providers" in cfg
    assert "venue_tags" not in cfg
    assert "arxiv" in cfg["search_providers"]
    assert "biorxiv" in cfg["preprint_sources"]
    err = server_module.track_watchlist("nonexistent-watchlist")
    assert "unknown watchlist" in err["error"]
