import asyncio
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="Official MCP Python SDK is required for the real-client test")
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from researchlib import app as facade
from researchlib.mcp_server import mcp

EXPECTED_TOOLS = {
    "search_papers",
    "get_papers",
    "get_related_papers",
    "track_venues",
    "track_preprints",
    "track_watchlist",
    "list_config",
}


def test_mcp_tools_list_and_structured_call():
    async def run():
        async with Client(mcp) as client:
            listing = await client.list_tools()
            names = {tool.name for tool in listing.tools}
            assert names == EXPECTED_TOOLS
            cfg = await client.call_tool("list_config", {"section": "all"})
            assert "venues" in cfg.structured_content
            assert "watchlists" in cfg.structured_content
            invalid_id = await client.call_tool("get_papers", {"identifiers": ["not an id"]})
            assert invalid_id.structured_content["status"] == "invalid"
            bad_src = await client.call_tool("search_papers", {"query": "protein", "sources": ["bogus"]})
            assert "unsupported search source" in bad_src.structured_content["error"]
            related = await client.call_tool("get_related_papers", {"identifier": "not an id"})
            assert related.structured_content["status"] == "invalid"
            assert related.structured_content["complete"] is False
    asyncio.run(run())


def test_related_papers_real_sdk_mocked_openalex(monkeypatch, http_settings):
    import httpx
    from researchlib.http import HTTPClient

    def handler(req):
        if req.url.path != "/works":
            return httpx.Response(200, json={"id": "https://openalex.org/W1", "doi": "10.1000/fixture", "title": "SDK fixture"})
        return httpx.Response(200, json={"meta": {"count": 1}, "results": [{
            "id": "https://openalex.org/W2", "title": "Linked fixture", "cited_by_count": 17,
        }]})

    http = HTTPClient(http_settings, transport=httpx.MockTransport(handler), sleep=lambda _: None)
    monkeypatch.setattr(facade, "_shared_http", lambda: http)

    async def run():
        async with Client(mcp) as client:
            response = await client.call_tool("get_related_papers", {"identifier": "10.1000/fixture", "limit": 1})
            data = response.structured_content
            assert data["status"] == "ok" and data["complete"] is True
            assert data["references"]["results"][0]["citation_count"] == 17
            assert data["citations"]["results"][0]["sources"] == ["openalex"]
    try:
        asyncio.run(run())
    finally:
        http.close()


def test_console_entrypoint_stdio_all_seven_tools_without_external_apis():
    entrypoint = Path(sys.executable).parent / "researchlib-mcp"
    if not entrypoint.exists():
        pytest.skip("Installed researchlib-mcp entrypoint unavailable; stdio launch unverified")

    async def run():
        params = StdioServerParameters(
            command=str(entrypoint),
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        async with Client(params) as client:
            calls = {
                "search_papers": {"query": "protein", "sources": ["invalid-source"]},
                "get_papers": {"identifiers": ["invalid identifier"]},
                "get_related_papers": {"identifier": "invalid ID"},
                "track_venues": {"venues": ["invalid-venue"]},
                "track_preprints": {"sources": ["invalid-source"]},
                "track_watchlist": {"name": "invalid-watchlist"},
                "list_config": {},
            }
            listing = await client.list_tools()
            assert {tool.name for tool in listing.tools} == set(calls)
            for name, arguments in calls.items():
                response = await client.call_tool(name, arguments)
                assert not response.is_error, name
                assert response.structured_content, name
                if name == "get_related_papers":
                    assert response.structured_content["status"] == "invalid"
    asyncio.run(run())
