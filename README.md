# ResearchLib — Real-time Literature Search & Tracking MCP Server and CLI

ResearchLib is a **stateless** Python **MCP server (stdio)** and **CLI** for scientific literature discovery, citation-graph exploration, and journal/preprint tracking. It queries scholarly APIs on demand, conservatively merges duplicate records across providers, ranks results locally, and retrieves abstracts when requested.

**Stateless by design:** it does not maintain a database, vector store, Zotero library, saved search history, or downloaded PDFs/full text. Only a bounded, short-lived **in-process memory cache** is used (cleared on exit). `config/` contains user-maintained journal (`venues.yml`) and tracking preset (`watchlists.yml`) definitions—never stored paper libraries.

## Coverage & design principles

| Feature | Implementation / qualification |
|---|---|
| Live multi-source search | **OpenAlex, Europe PMC, PubMed, Crossref, arXiv** (all enabled by default; filterable per call via `sources`) |
| Faithful queries | Runs caller-supplied queries directly (Boolean `AND`/`OR`/`NOT` and quoted phrases); **no hidden translation or implicit topic expansion** |
| Journal tracking | Batched **OpenAlex** multi-ISSN queries (sorted newest-first, with abstracts and optional keyword filtering) + **Crossref** newest-first supplement/fallback; accepts any journal name (resolved via `venues.yml` or OpenAlex `/sources`) or ISSN |
| Preprint tracking | **arXiv, bioRxiv, medRxiv** (all enabled by default); full-window keyword search for bioRxiv/medRxiv via Europe PMC with direct bioRxiv/medRxiv API fallback |
| Watchlists | Explicit one-click presets in `config/watchlists.yml` directly listing `venues` (journal names), `preprint_sources`, `categories`, and `query`—never silently applied to `search_papers` |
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
- `config/venues.yml`: optional fast local catalog of common journal names, aliases, and verified ISSNs. Any journal name not listed here (e.g. `"Cell Genomics"`) is resolved automatically via OpenAlex `/sources`, or you can pass an ISSN directly.
- `config/watchlists.yml`: explicit one-click tracking presets listing `venues` (journal names), `preprint_sources`, `categories`, `query`, and default `days`.

To opt into OpenAlex semantic search in `mode="deep"`, set `semantic_search: true` under `providers.openalex` in `config/default.yaml`.

### Configured watchlists (`config/watchlists.yml`)

Run `rlib watchlists` (CLI) or `list_config("watchlists")` (MCP) to inspect the active presets and their journal lists:

| Slug | Name | Default `days` | Venues |
|---|---|---:|---:|
| `gmgc-resources` | Microbial Gene Catalogues & Resources | 30 | 14 |
| `gmgc-gene-families` | Gene Families, Sequence Clustering & Annotation | 30 | 14 |
| `gmgc-functional-ecology` | Global Microbial Gene Family Ecology | 30 | 13 |
| `amp-discovery` | Antimicrobial Peptide Discovery & Resources | 30 | 13 |
| `amp-prediction` | Antimicrobial Peptide Prediction & Evaluation | 30 | 14 |
| `smorf-prediction` | Small ORF Prediction & Gene Finding | 30 | 15 |
| `smorf-evidence` | Small Protein Discovery & Translation Evidence | 30 | 15 |
| `amp-training-bias` | AMP Training Data Bias & Real-world Generalization | 2000 | 22 |

## MCP server setup

Launch via stdio from an MCP client:

```bash
rlib-mcp
```

Example MCP host config:

```json
{
  "mcpServers": {
    "researchlib": {
      "command": "/absolute/path/to/.venv/bin/rlib-mcp",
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
| `search_papers` | `query` (optional if `author` set), `sources`, `scope="title_abstract"\|"title_abstract_keywords"\|"title"\|"all"\|"semantic"`, `mode="quick"\|"deep"`, `sort="relevance"\|"recent"\|"citations"`, `limit=10`, `from_year`, `to_year`, `from_date`, `to_date`, `author` (name/ORCID/OpenAlex `A...`, single or list), `author_role="any"\|"first"\|"last"\|"corresponding"`, `author_match="any"\|"all"`, `venue`, `include_preprints=True`, `output="compact"\|"full"` | Faithful multi-source literature search by query, author, or both; defaults to title+abstract scope and compact output |
| `get_papers` | `identifiers: list[str]` (1–15), `output="full"\|"compact"` | Verified metadata and available abstracts for DOI, PMID, OpenAlex, or arXiv IDs (replaces legacy `get_paper_details` + `lookup_doi`) |
| `get_related_papers` | `identifier`, `direction="both"\|"references"\|"citations"`, `sort="citations"\|"recent"`, `limit=10`, `from_year`, `output="compact"\|"full"` | Outgoing references and/or incoming citing works via OpenAlex for any supported ID |
| `track_venues` | `days=7`, `venues`, `query`, `scope="title_abstract"`, `from_date`, `to_date`, `article_types="articles"\|"all"`, `limit=20`, `output="compact"\|"full"` | Recent journal articles by any journal name(s), alias(es), slug(s), or ISSN(s), with optional keyword filter |
| `track_preprints` | `days=7`, `query`, `scope="title_abstract"`, `sources`, `categories`, `from_date`, `to_date`, `limit=20`, `output="compact"\|"full"` | Recent arXiv, bioRxiv, and medRxiv preprints by free query and/or category |
| `track_watchlist` | `name`, `venues`, `scope`, `days`, `from_date`, `to_date`, `limit`, `output="compact"\|"full"` | One-click execution of a configured preset in `watchlists.yml` (optionally overriding `venues` or `scope`) |
| `list_config` | `section="all"\|"venues"\|"watchlists"\|"providers"` | Inspect configured venue shortcuts (ISSNs), watchlists, and enabled providers |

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
5. For routine monitoring, call `list_config("watchlists")` and `track_watchlist("smorf-prediction")` (or another slug from `config/watchlists.yml`, e.g. `gmgc-resources`, `amp-discovery`, `amp-training-bias`, or `track_venues` / `track_preprints`).

## CLI

The CLI sits directly on top of the core application facade (independent of the MCP SDK) and supports **`--format text|markdown|bibtex|json`**. When running interactively in a terminal, networked commands display a live spinner with per-source progress and elapsed time on `stderr` (cleared automatically before results print, never polluting `stdout` pipes; disable with `RESEARCHLIB_NO_PROGRESS=1`):

### CLI examples by workflow

#### 1. Multi-source search (`rlib search`)

```bash
# Basic search (space-separated terms use implicit AND; defaults to title+abstract scope)
rlib search "protein language model"
rlib search "protein AND language AND model"      # Explicit AND (same semantics, order-independent)
rlib search '"protein language model"'            # Exact contiguous phrase (outer single quotes + inner double quotes)

# Boolean query (AND / OR / NOT, parentheses, exact phrases)
rlib search '("small ORF" OR smORF OR microprotein) AND bacteria NOT "lung cancer"'

# Select specific sources, sort order, year/date range, and result limit (-n / --limit)
rlib search "protein language model" -s openalex,arxiv --sort recent --from-year 2025 -n 15
rlib search "microbiome gene catalog" --sort citations --from-year 2020 --to-year 2026 -n 20
rlib search "antimicrobial peptide" --from-date 2026-01-01 --to-date 2026-06-30

# Switch search scope: title_abstract (default), title_abstract_keywords, title, all (fulltext), semantic
rlib search "microprotein" --scope title
rlib search "MMseqs2" --scope title_abstract_keywords
rlib search "MGnify" --scope all -s openalex
rlib search "small protein translation evidence" --scope semantic -s openalex

# Deep mode (larger candidate budget) and excluding preprints
rlib search "coding potential prediction" --mode deep --no-preprints -n 30

# Filter by single or multiple journals (slugs, full names, or ISSNs)
rlib search "small ORF" -v bioinformatics,nature-methods
rlib search "microbiome" -v "Nature" -v "Cell Host & Microbe" -v 0305-1048

# Print abstracts and export to Markdown, BibTeX, or JSON
rlib search "microprotein ribosome profiling" --abstract -n 5
rlib search "small ORF" -v bioinformatics,nature-methods -f bibtex > refs.bib
rlib search "antimicrobial peptide" -f markdown > summary.md
rlib search "MGnify" -s openalex,pubmed -f json | jq '.results[].doi'
```

#### 2. Author & author + keyword search (`rlib search -a`)

```bash
# Author + keyword joint search (tolerates initials, middle names, accents, and "Last, First")
rlib search "microprotein OR smORF" -a "Luis Pedro Coelho"
rlib search "antimicrobial peptide" -a "César de la Fuente-Núñez"

# Author-only search (QUERY is optional; automatically defaults to --sort recent)
rlib search -a "Peer Bork" -n 15

# Disambiguate by ORCID (skips arXiv automatically) or OpenAlex Author ID (queries OpenAlex directly)
rlib search "microbiome" -a 0000-0002-9280-7885
rlib search -a 0000-0002-9280-7885 --sort recent -n 20
rlib search -a A5023888391 --sort citations -n 10

# Filter by author role: first, last, or corresponding (filters out middle-author consortium papers)
rlib search "gene catalog" -a "Peer Bork" --author-role last
rlib search "small ORF" -a "Luis Pedro Coelho" --author-role corresponding

# Multiple authors: OR (default: any of these authors) vs AND (--author-match all: co-authored papers)
rlib search "microprotein" -a "Luis Pedro Coelho" -a "Ami Bhatt"
rlib search -a "Peer Bork" -a "Luis Pedro Coelho" --author-match all --sort recent
```

#### 3. Fetch full metadata, abstracts & DOI verification (`rlib get`)

```bash
# Batch lookup (1-15 mixed DOI, arXiv, PMID, OpenAlex IDs) with full abstracts
rlib get 10.1038/s41586-024-01234-5 arxiv:2401.12345 pmid:31696235 W2984894304

# Export verified BibTeX / Markdown or compact JSON
rlib get 10.1093/bioinformatics/btr275 -f bibtex
rlib get 10.1093/nar/gkz1035 --output compact -f json
```

#### 4. Citation network exploration (`rlib related`)

```bash
# Both outgoing references and incoming citations (sorted by citation count)
rlib related 10.1093/nar/gkz1035 -n 10

# Track newest follow-up papers citing a foundational work
rlib related 10.1038/s41586-021-03819-2 -d citations --sort recent --from-year 2025 -n 20

# Inspect key prior references from any supported ID (DOI, arXiv, PMID, OpenAlex)
rlib related arxiv:2401.12345 -d references --sort citations -f markdown
rlib related pmid:31696235 -d citations --sort recent --abstract
```

#### 5. Track custom journals, preprints & watchlists (`rlib watch` / `rlib track`)

```bash
# Watch custom journal list directly (any journal name not in venues.yml is auto-resolved via OpenAlex)
rlib watch -v "Nature,Bioinformatics,Cell Genomics" --days 7
rlib watch -v "Nature Methods" -v "Cell Host & Microbe" -q "protein design" --days 14
rlib watch -v "Nature,Science" -q "microprotein" --scope title --from-date 2026-12-01 --to-date 2026-12-15

# Run a watchlist preset from config/watchlists.yml (with optional overrides)
rlib watch gmgc-resources --days 30
rlib watch smorf-prediction --scope title_abstract_keywords --days 14
rlib watch amp-discovery -v "Nature,Science" -f markdown
rlib watch amp-training-bias -n 50 -f bibtex > amp-training-bias.bib
rlib track watchlist gmgc-resources --abstract

# Track venues via `track venues` (supports --all-types to include editorials/corrections)
rlib track venues -v "Nature,Science" -q "protein design" --from-date 2026-12-01 --all-types
rlib track venues -v 1367-4811 --days 14 -n 30

# Track preprints from arXiv, bioRxiv, medRxiv by keyword, category, and scope
rlib track preprints -q "small ORF" -s arxiv,biorxiv --days 7
rlib track preprints -c cs.LG,cs.AI -s arxiv --days 3 -n 25
rlib track preprints -s biorxiv -c bioinformatics --days 7 --scope title
```

#### 6. Inspect configuration, diagnostics & shell tips

```bash
rlib venues                    # List built-in journal shortcuts & verified ISSNs
rlib watchlists                # List configured watchlists from watchlists.yml
rlib doctor                    # Check resolved config paths, enabled providers & env keys
rlib doctor -f json

# Disable stderr spinner or ANSI colors in scripts/logs
RESEARCHLIB_NO_PROGRESS=1 rlib search "microprotein"
NO_COLOR=1 rlib watch gmgc-resources
```

### CLI command & option reference

Run `rlib --help` or `rlib <command> --help` at any time for inline help.

#### Common options (shared across search / related / track / watch)

| Option | Short | Default | Description |
|---|---|---|---|
| `--limit INT` | `-n` | `10` (`20` for tracking) | Maximum number of results to display (clamped to `1–100`) |
| `--format` | `-f` | `text` | Output format: `text`, `markdown`, `bibtex`, or `json` (`venues`/`watchlists`/`doctor` support `text\|json`) |
| `--output` | — | `compact` (`full` for `get`) | Record detail level: `compact` (omits abstracts & null fields) or `full` (complete metadata & abstracts) |
| `--abstract` | — | `false` | Print abstracts in `text` / `markdown` output (automatically implies `--output full`) |
| `--scope` | — | `title_abstract` | Search field scope (`search` / `track` / `watch`): `title_abstract` (title+abstract), `title_abstract_keywords`, `title`, `all` (includes fulltext on OpenAlex), or `semantic` |

#### Per-command arguments and options

| Command | Positional args | Specific options |
|---|---|---|
| `rlib search [query]` | optional `query` (Boolean `AND`/`OR`/`NOT` and quoted phrases; optional if `-a` is set) | `-s, --sources` (`openalex`, `europe_pmc`, `pubmed`, `crossref`, `arxiv`; CSV/repeatable); `--scope`; `--mode quick\|deep` (default `quick`); `--sort relevance\|recent\|citations` (default `relevance` with query, `recent` for author-only); `--from-year`, `--to-year`; `--from-date`, `--to-date` (`YYYY-MM-DD`); `-a, --author` (name, ORCID `0000-...`, or OpenAlex `A...`; repeatable or `;`-separated); `--author-role any\|first\|last\|corresponding`; `--author-match any\|all`; `-v, --venue` (slug, name, or ISSN; repeatable/CSV); `--no-preprints` |
| `rlib get <id>...` | 1–15 IDs (DOI, PMID, OpenAlex `W...`, arXiv) | `--output full\|compact` (default `full`); `-f, --format text\|markdown\|bibtex\|json` |
| `rlib related <id>` | `identifier` (DOI, OpenAlex `W...`, PMID, or arXiv) | `-d, --direction both\|references\|citations` (default `both`); `--sort citations\|recent` (default `citations`); `--from-year`; `-n, --limit` (per list, default `10`) |
| `rlib track venues` | — | `-v, --venue` (any journal name, slug, alias, or ISSN; repeatable/CSV; unknown names auto-resolved via OpenAlex); `-q, --query` (keyword filter); `--scope`; `--days` (default `7`); `--from-date`, `--to-date`; `--all-types` (include editorials/corrections instead of research articles only); `-n, --limit` (default `20`) |
| `rlib track preprints` | — | `-q, --query` (keyword filter); `--scope`; `-s, --sources` (`arxiv`, `biorxiv`, `medrxiv`; default all three); `-c, --category` (arXiv/bioRxiv category; repeatable/CSV); `--days` (default `7`); `--from-date`, `--to-date`; `-n, --limit` (default `20`) |
| `rlib watch [name]` / `rlib track watchlist <name>` | optional `name` (watchlist slug from `watchlists.yml`; omit when passing `-v`) | `-v, --venue` (custom journal names/ISSNs; overrides preset journals if `name` is given); `-q, --query` (keyword filter when watching custom journals); `--scope`; `--days`; `--from-date`, `--to-date`; `--all-types`; `-n, --limit` |
| `rlib venues` | — | `-f, --format text\|json` |
| `rlib watchlists` | — | `-f, --format text\|json` |
| `rlib doctor` | — | `-f, --format text\|json` (shows resolved config paths, enabled providers, env key presence) |

## Testing

```bash
python -m pytest -q                             # full suite (MCP SDK tests skip only if mcp is absent)
python -m pytest -q tests/test_mcp_contract_offline.py
python -m pytest -q tests/test_mcp_server.py     # exercises official MCP Python SDK + stdio entrypoint
```
