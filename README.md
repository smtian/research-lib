# ResearchLib — Real-time Literature Search & Tracking MCP Server and CLI

ResearchLib is a **stateless** Python **MCP server (stdio)** and **CLI** for scientific literature discovery, citation-graph exploration, and journal/preprint tracking. It queries scholarly APIs on demand, conservatively merges duplicate records across providers, ranks results locally, and retrieves abstracts when requested.

**Stateless by design:** it does not maintain a database, vector store, Zotero library, saved search history, or downloaded PDFs/full text. Only a bounded, short-lived **in-process memory cache** is used (cleared on exit). `config/` contains user-maintained journal (`venues.yml`) and tracking preset (`watchlists.yml`) definitions—never stored paper libraries.

## Coverage & design principles

| Feature | Implementation / qualification |
|---|---|
| Live multi-source search | **OpenAlex, Europe PMC, PubMed, Crossref, arXiv** (all enabled by default; filterable per call via `sources`) |
| Faithful queries | Runs caller-supplied queries directly (Boolean `AND`/`OR`/`NOT` and quoted phrases); **no hidden translation or implicit topic expansion** |
| Journal tracking | Batched **OpenAlex** multi-ISSN queries (sorted newest-first, with abstracts and optional keyword filtering) + **Crossref** newest-first supplement/fallback |
| Preprint tracking | **arXiv, bioRxiv, medRxiv** (all enabled by default); full-window keyword search for bioRxiv/medRxiv via Europe PMC with direct bioRxiv/medRxiv API fallback |
| Watchlists | Explicit one-click presets in `config/watchlists.yml` combining journal tags/venues, preprint sources, categories, and queries—never silently applied to `search_papers` |
| Deduplication | Conservative transitive DOI / `published_doi` / PMID / PMCID / OpenAlex / arXiv matching; preserves citation counts and links preprints with published journal versions |
| Search ranking & sorting | Default `sort="relevance"` uses deterministic lexical + BM25 + rank fusion (citations never implicitly boost relevance); explicit `sort="recent"` and `sort="citations"` supported |
| Metadata & abstracts | On-demand via `get_papers` (1–15 IDs); DOI lookups merge **OpenAlex + Europe PMC + Crossref** with per-ID failure attribution |
| Citation neighborhoods | `get_related_papers` via OpenAlex for any DOI, OpenAlex ID, PMID, or arXiv ID; selectable `direction` (`both\|references\|citations`) and `sort` (`citations\|recent`) |
| Errors & coverage | Unified `status` (`ok\|partial\|error\|not_found\|invalid`), `has_more`, and per-source `failures`; coverage is **not** guaranteed exhaustive |

For reproducible systematic reviews, independently verify source records, DOI links, metadata, and coverage. Relevance scores are relative ordering signals, not calibrated probabilities or scientific quality scores.

## Installation

Python **3.11+** (Linux, macOS, etc.):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
```

Optional environment variables (put in `./.env`, `~/.config/researchlib/.env`, or your MCP host config):

```dotenv
CONTACT_EMAIL=you@example.org
OPENALEX_API_KEY=
NCBI_API_KEY=
RESEARCHLIB_CONFIG=
RESEARCHLIB_CONFIG_DIR=~/.config/researchlib
```

**Never commit or share real API keys.** An OpenAlex key is recommended for cursor-based paging and higher rate limits; `NCBI_API_KEY` raises PubMed throughput.

## Configuration & discovery

ResearchLib resolves config files in this order so the CLI works from **any working directory**:

1. Explicit path / `RESEARCHLIB_CONFIG`
2. `./config/default.yaml`
3. `~/.config/researchlib/config.yaml` (or `default.yaml`)
4. Repository/package `config/default.yaml`

- `config/default.yaml`: HTTP retries/cache/budget, enabled search providers (`openalex`, `europe_pmc`, `pubmed`, `crossref`, `arxiv`), search candidate budgets, and default preprint sources (`arxiv`, `biorxiv`, `medrxiv`).
- `config/venues.yml`: tracked journals with ISSNs, aliases, and `tags` (e.g., `bioinformatics`, `genomics`, `methods`, `medicine`). Ad-hoc valid ISSNs can also be passed directly to `track_venues` without editing the file.
- `config/watchlists.yml`: explicit one-click tracking presets combining `venues`, `venue_tags`, `preprint_sources`, `categories`, `query`, and default `days`.

To opt into OpenAlex semantic search in `mode="deep"`, set `semantic_search: true` under `providers.openalex` in `config/default.yaml`.

## MCP server setup

Launch via stdio from an MCP client:

```bash
researchlib-mcp
```

Example MCP host config:

```json
{
  "mcpServers": {
    "researchlib": {
      "command": "/absolute/path/to/.venv/bin/researchlib-mcp",
      "env": {
        "CONTACT_EMAIL": "you@example.org"
      }
    }
  }
}
```

### Seven MCP tools (v0.3.0)

| Tool | Key Arguments | Purpose |
|---|---|---|
| `search_papers` | `query`, `sources`, `mode="quick"\|"deep"`, `sort="relevance"\|"recent"\|"citations"`, `limit=10`, `from_year`, `to_year`, `from_date`, `to_date`, `author`, `venue`, `include_preprints=True`, `output="compact"\|"full"` | Faithful multi-source literature search; compact by default (null fields omitted) |
| `get_papers` | `identifiers: list[str]` (1–15), `output="full"\|"compact"` | Verified metadata and available abstracts for DOI, PMID, OpenAlex, or arXiv IDs (replaces legacy `get_paper_details` + `lookup_doi`) |
| `get_related_papers` | `identifier`, `direction="both"\|"references"\|"citations"`, `sort="citations"\|"recent"`, `limit=10`, `from_year`, `output="compact"\|"full"` | Outgoing references and/or incoming citing works via OpenAlex for any supported ID |
| `track_venues` | `days=7`, `venues`, `tag`, `query`, `from_date`, `to_date`, `article_types="articles"\|"all"`, `limit=20`, `output="compact"\|"full"` | Recent journal articles by venue slug/alias/ISSN or tag, with optional keyword filter |
| `track_preprints` | `days=7`, `query`, `sources`, `categories`, `from_date`, `to_date`, `limit=20`, `output="compact"\|"full"` | Recent arXiv, bioRxiv, and medRxiv preprints by free query and/or category |
| `track_watchlist` | `name`, `days`, `from_date`, `to_date`, `limit`, `output="compact"\|"full"` | One-click execution of a configured preset in `watchlists.yml` (venues + preprints merged) |
| `list_config` | `section="all"\|"venues"\|"watchlists"\|"providers"` | Inspect configured journals (with ISSNs/tags), watchlists, and enabled providers |

Accepted identifier formats for `get_papers` and `get_related_papers`:
- DOI: `10.1038/s41586-024-01234-5`, `doi:...`, or `https://doi.org/...`
- PMID: `pmid:12345678` or bare numeric `12345678`
- OpenAlex: `openalex:W123456789`, `W123456789`, or `https://openalex.org/W123456789`
- arXiv: `arxiv:2401.12345`, bare `2401.12345`, or `https://arxiv.org/abs/2401.12345`

### Recommended low-token LLM workflow

1. Call `search_papers(query=..., output="compact", limit=10..20)`. Formulate precise English queries directly; narrow by `sources`, `sort`, `from_year`/`from_date`, `author`, or `venue` as needed.
2. Inspect `status`, `failures`, `has_more`, and compact cards (which include `id`, `title`, `first_author`, `journal`, `published_date`, `citation_count`, `url`, `abstract_available`, `sources`, and omit null fields).
3. Call `get_papers(identifiers=[...])` on 5–15 selected IDs to fetch full abstracts and verify DOIs across OpenAlex, Europe PMC, and Crossref.
4. Use `get_related_papers(identifier, direction="citations", sort="recent", from_year=2025)` to follow recent papers citing a foundational work, or `direction="references", sort="citations"` to find key prior works.
5. For routine monitoring, call `list_config("watchlists")` and `track_watchlist("small-orfs")` (or `track_venues` / `track_preprints`).

## CLI

The CLI sits directly on top of the core application facade (independent of the MCP SDK) and supports **`--format text|markdown|bibtex|json`**. When running interactively in a terminal, networked commands display a live spinner with per-source progress and elapsed time on `stderr` (cleared automatically before results print, never polluting `stdout` pipes; disable with `RESEARCHLIB_NO_PROGRESS=1`):

```bash
# Search
researchlib search "protein language model" --sources openalex,arxiv --sort recent --from-year 2025 -n 15
researchlib search "microprotein ribosome profiling" --abstract
researchlib search "small ORF" --venue bioinformatics,nature-methods --format bibtex > refs.bib

# Fetch metadata & abstracts (1-15 IDs)
researchlib get 10.1038/s41586-024-01234-5 arxiv:2401.12345 pmid:12345678

# Citation graph (references / citing works, sorted by citations or recent)
researchlib related 10.1038/s41586-021-03819-2 --direction citations --sort recent --from-year 2025 -n 20
researchlib related arxiv:2401.12345 --direction references --format markdown

# Track journals, preprints, or one-click watchlists
researchlib track venues --tag bioinformatics --days 7
researchlib track venues --venue nature,science --query "protein design" --from-date 2026-12-01
researchlib track preprints --query "small ORF" --sources arxiv,biorxiv --days 7
researchlib track preprints --category cs.LG --sources arxiv --days 3
researchlib track watchlist small-orfs --days 14
researchlib watch bioinfo-journals --format markdown

# Inspect configuration & diagnostics
researchlib venues --tag bioinformatics
researchlib watchlists
researchlib doctor
```

### CLI command & option reference

Run `researchlib --help` or `researchlib <command> --help` at any time for inline help.

#### Common options (shared across search / related / track / watch)

| Option | Short | Default | Description |
|---|---|---|---|
| `--limit INT` | `-n` | `10` (`20` for tracking) | Maximum number of results to display (clamped to `1–100`) |
| `--format` | `-f` | `text` | Output format: `text`, `markdown`, `bibtex`, or `json` (`venues`/`watchlists`/`doctor` support `text\|json`) |
| `--output` | — | `compact` (`full` for `get`) | Record detail level: `compact` (omits abstracts & null fields) or `full` (complete metadata & abstracts) |
| `--abstract` | — | `false` | Print abstracts in `text` / `markdown` output (automatically implies `--output full`) |

#### Per-command arguments and options

| Command | Positional args | Specific options |
|---|---|---|
| `researchlib search <query>` | `query` (Boolean `AND`/`OR`/`NOT` and quoted phrases) | `-s, --sources` (comma-separated or repeatable: `openalex`, `europe_pmc`, `pubmed`, `crossref`, `arxiv`); `--mode quick\|deep` (default `quick`); `--sort relevance\|recent\|citations` (default `relevance`); `--from-year`, `--to-year`; `--from-date`, `--to-date` (`YYYY-MM-DD`); `--author`; `-v, --venue` (slug, name, or ISSN; repeatable or comma-separated); `--no-preprints` |
| `researchlib get <id>...` | 1–15 IDs (DOI, PMID, OpenAlex `W...`, arXiv) | `--output full\|compact` (default `full`); `-f, --format text\|markdown\|bibtex\|json` |
| `researchlib related <id>` | `identifier` (DOI, OpenAlex `W...`, PMID, or arXiv) | `-d, --direction both\|references\|citations` (default `both`); `--sort citations\|recent` (default `citations`); `--from-year`; `-n, --limit` (per list, default `10`) |
| `researchlib track venues` | — | `-v, --venue` (slug, alias, or raw ISSN; comma-separated or repeatable); `-t, --tag` (tag from `venues.yml`); `-q, --query` (keyword filter); `--days` (default `7`); `--from-date`, `--to-date`; `--all-types` (include editorials/corrections instead of research articles only); `-n, --limit` (default `20`) |
| `researchlib track preprints` | — | `-q, --query` (keyword filter); `-s, --sources` (`arxiv`, `biorxiv`, `medrxiv`; default all three); `-c, --category` (arXiv/bioRxiv category; repeatable/CSV); `--days` (default `7`); `--from-date`, `--to-date`; `-n, --limit` (default `20`) |
| `researchlib track watchlist <name>` / `researchlib watch <name>` | `name` (watchlist slug from `watchlists.yml`) | `--days` (override preset window); `--from-date`, `--to-date`; `-n, --limit` (override preset limit) |
| `researchlib venues` | — | `-t, --tag` (filter displayed journals by tag); `-f, --format text\|json` |
| `researchlib watchlists` | — | `-f, --format text\|json` |
| `researchlib doctor` | — | `-f, --format text\|json` (shows resolved config paths, enabled providers, env key presence) |

## Testing

```bash
python -m pytest -q                             # full suite (MCP SDK tests skip only if mcp is absent)
python -m pytest -q tests/test_mcp_contract_offline.py
python -m pytest -q tests/test_mcp_server.py     # exercises official MCP Python SDK + stdio entrypoint
```
