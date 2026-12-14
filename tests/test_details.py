"""On-demand metadata lookup and per-identifier failure attribution; zero network calls."""
from __future__ import annotations

import httpx

from researchlib.config import HTTPSettings
from researchlib.details import DetailsService
from researchlib.http import HTTPClient
from researchlib.models import PaperRecord
from researchlib.providers.arxiv import ArxivProvider
from researchlib.providers.crossref import CrossrefProvider
from researchlib.providers.europe_pmc import EuropePMCProvider
from researchlib.providers.openalex import OpenAlexProvider
from researchlib.providers.pubmed import PubMedProvider


def _offline_client():
    def forbid_request(req):
        raise AssertionError(f"unexpected network request to {req.url}")
    return HTTPClient(HTTPSettings(), transport=httpx.MockTransport(forbid_request))


def test_details_empty_or_too_many_identifiers():
    client = _offline_client()
    try:
        service = DetailsService(client)
        assert "1 to 15" in service.fetch([])["error"]
        assert "1 to 15" in service.fetch(["pmid:1"] * 16)["error"]
    finally:
        client.close()


def test_details_doi_queries_openalex_europe_pmc_and_crossref(monkeypatch):
    doi = "10.1000/merge"

    def openalex(self, ids):
        assert ids == [{"doi": doi}]
        return [PaperRecord(title="Small proteins", doi=doi, openalex_id="W10", citation_count=42, source="openalex")]

    def europe(self, ids):
        assert ids == [{"doi": doi}]
        return [PaperRecord(title="Small proteins", doi=doi, source="europe_pmc", abstract="Observed translation evidence")]

    def crossref(self, ids):
        assert ids == [{"doi": doi}]
        return [PaperRecord(title="Small proteins", doi=doi, source="crossref", journal="Example Journal")]

    monkeypatch.setattr(OpenAlexProvider, "enrich", openalex)
    monkeypatch.setattr(EuropePMCProvider, "enrich", europe)
    monkeypatch.setattr(CrossrefProvider, "enrich", crossref)
    client = _offline_client()
    try:
        original = "https://doi.org/10.1000/MERGE"
        result = DetailsService(client).fetch([original])
        assert result["status"] == "ok" and result["complete"] is True
        assert result["invalid"] == [] and result["not_found"] == [] and result["unresolved"] == []
        assert result["failures"] == {}
        paper = result["results"][0]
        assert paper["requested_id"] == original
        assert paper["verified"] is True
        assert paper["sources"] == ["crossref", "europe_pmc", "openalex"]
        assert paper["record"]["abstract"] == "Observed translation evidence"
        assert paper["record"]["citation_count"] == 42
        assert paper["record"]["doi"] == doi
    finally:
        client.close()


def test_details_invalid_ids_are_reported_not_guessed():
    client = _offline_client()
    try:
        result = DetailsService(client).fetch(["arbitrary words", "garbage"])
        assert result["status"] == "invalid"
        assert result["invalid"] == ["arbitrary words", "garbage"]
        assert result["results"] == [] and result["complete"] is False
    finally:
        client.close()


def test_details_per_id_failure_attribution(monkeypatch):
    """A failure on arXiv must not misclassify an unrelated missing PMID as unresolved."""
    monkeypatch.setattr(PubMedProvider, "enrich", lambda self, ids: [])

    def fail_arxiv(self, ids):
        raise RuntimeError("arxiv timeout")

    monkeypatch.setattr(ArxivProvider, "enrich", fail_arxiv)
    client = _offline_client()
    try:
        result = DetailsService(client).fetch(["pmid:999999", "2401.12345"])
        assert result["not_found"] == ["pmid:999999"]
        assert result["unresolved"] == ["2401.12345"]
        assert "arxiv:2401.12345" in result["failures"]
        assert result["complete"] is False
    finally:
        client.close()


def test_details_compact_output_omits_abstract_and_nulls(monkeypatch):
    monkeypatch.setattr(
        PubMedProvider,
        "enrich",
        lambda self, ids: [PaperRecord(title="Compact test", pmid="42", abstract="Secret body", source="pubmed")],
    )
    client = _offline_client()
    try:
        result = DetailsService(client).fetch(["pmid:42"], output="compact")
        rec = result["results"][0]["record"]
        assert rec["abstract_available"] is True
        assert "abstract" not in rec
        assert all(v is not None for v in rec.values())
    finally:
        client.close()
