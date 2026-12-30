# Configuration Guide

English · [中文](CONFIGURATION_ZH.md) · [CLI](CLI.md) · [MCP](MCP.md)

ResearchLib resolves configuration files in this order so `rlib` and `rlib-mcp` work from **any working directory**:

1. Explicit path / `RESEARCHLIB_CONFIG`
2. `./config/default.yaml`
3. `~/.config/researchlib/config.yaml` (or `default.yaml`)
4. Bundled package defaults (`config/default.yaml`)

Personal overrides (`watchlists.yml`, `venues.yml`, `config.yaml`, and `.env`) belong in **`~/.config/researchlib/`** (or `RESEARCHLIB_CONFIG_DIR`).

---

## API Keys & Environment Variables

Run `rlib setup` to save credentials to `~/.config/researchlib/.env` (`0600` permissions). Both `rlib` and `rlib-mcp` load this file automatically.

```dotenv
OPENALEX_API_KEY=                # free at https://openalex.org/settings/api
CONTACT_EMAIL=you@example.org    # enters Crossref Polite Pool (much faster)
NCBI_API_KEY=                    # free at https://account.ncbi.nlm.nih.gov/settings/
RESEARCHLIB_LANG=en              # CLI & interactive language: en or zh (set via `rlib lang`)
RESEARCHLIB_CONFIG=              # optional explicit config YAML path
RESEARCHLIB_CONFIG_DIR=~/.config/researchlib
RESEARCHLIB_NO_PROGRESS=         # set to 1 to disable interactive terminal spinner
```

**Never commit or share real API keys.**

### Non-interactive setup

`rlib setup` also accepts flags, so it can run without prompts in Dockerfiles, CI jobs, or dotfile bootstraps:

```bash
rlib setup --openalex-key "$OPENALEX_KEY" --email you@example.org --ncbi-key "$NCBI_KEY"
rlib setup --show                                    # print key status (set/unset) and exit
rlib setup --clear NCBI_API_KEY                      # remove one key
rlib setup --clear OPENALEX_API_KEY,CONTACT_EMAIL    # or several at once
```

Passing an empty value (for example `--openalex-key ""`) removes that key as well.

---

## Configuration Files

- **`default.yaml`**: HTTP retries/cache/budget, enabled search providers (`openalex`, `europe_pmc`, `pubmed`, `crossref`, `arxiv`), quick/deep candidate budgets, quick pagination/time-budget caps, and default preprint sources (`arxiv`, `biorxiv`, `medrxiv`).
- **`venues.yml`**: Fast local catalog of 22 default journals (plus 10 explicit-only entries) with verified ISSNs and aliases. Any journal name not listed here (e.g., `"Cell Genomics"`) is resolved automatically via OpenAlex `/sources`, or you can pass an ISSN directly. Optional `preference` (`0..1`) may be set per journal.
- **`watchlists.yml`**: Explicit one-click tracking presets listing `venues`, `preprint_sources`, `categories`, `query`, and `days`. Presets are never silently applied to `search_papers`.

### OpenAlex Credit Controls

OpenAlex enhancements (`rerank` in quick balanced mode, `deep_semantic` in deep mode, and batched `venue_metrics` via `/sources`) consume OpenAlex free-tier/API credits and can be toggled independently under `providers.openalex` in `default.yaml`. Legacy configs with `semantic_search: false` keep deep semantic disabled.

---

## Bundled Example Watchlists (`config/watchlists.yml`)

Run `rlib watchlists` (CLI) or `list_config("watchlists")` (MCP) to inspect active presets:

| Slug | Name | Default `days` | Sources |
| :--- | :--- |---:| :--- |
| `ai-agents` | AI Agents & LLM Reasoning | 7 | Nature, Science, Nature Communications + arXiv (`cs.AI`, `cs.CL`, `cs.LG`) |
| `computational-biology` | Computational Biology & Genomics | 14 | 7 genomics/bio journals + bioRxiv |
| `general-science` | Multidisciplinary Science Highlights | 7 | 6 major multidisciplinary journals |

To create or manage your own presets without hand-editing YAML, use `rlib watchlists add` (guided wizard in a terminal, or pass flags like `-v`, `-q`, `--preprints`, `--days`), `rlib watch -v ... --save <slug>`, or ask your AI assistant via the `manage_watchlist` MCP tool. ResearchLib writes atomically to `~/.config/researchlib/watchlists.yml` (seeding bundled examples on first write and asking before overwriting an existing slug). Validate any preset offline with:

```bash
rlib watch <slug> --preview
```
