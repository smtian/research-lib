# ResearchLib CLI 命令手册

[English](CLI.md) · 中文 · [MCP 指南](MCP_ZH.md) · [配置指南](CONFIGURATION_ZH.md)

`rlib` 命令行工具直接构建在核心应用接口之上（不依赖 MCP SDK），支持 **`--format text|markdown|bibtex|json`** 输出格式。在交互式终端中，联网命令会在 `stderr` 显示实时分源进度条（输出结果前自动清除；可通过 `RESEARCHLIB_NO_PROGRESS=1` 关闭）。

## 交互模式与语言选择

在终端中直接运行 `rlib`（或 `rlib interactive`）即可进入引导式交互菜单：

```bash
rlib              # 在终端中自动启动交互模式（管道/重定向时打印帮助）
rlib interactive  # 显式启动交互模式
```

- **首次进入自动选语言**：如果尚未设置 `RESEARCHLIB_LANG`，进入交互模式时会先显示 `Select language / 选择语言:`，支持 **English** 与 **中文 (简体)**，选择后自动保存到 `~/.config/researchlib/.env`。
- **随时切换语言**：在交互主菜单中选择 `Language / 语言` 即可即时切换并保存；也可以在命令行直接使用 `rlib lang` 或全局 `--lang` 参数：

```bash
rlib lang                    # 查看当前默认语言与配置位置
rlib lang zh                 # 将默认语言设为简体中文
rlib lang en                 # 将默认语言设为英文
rlib --lang zh search "CRISPR" -n 5   # 仅本次运行临时使用中文输出
rlib -L en search "CRISPR" -n 5       # 仅本次运行临时使用英文输出
```

> 说明：命令名和参数名（如 `search`、`--days`、`--venue`）保持英文不变；机器可读格式（`-f json`、`-f bibtex`、`-f markdown`）与 MCP 工具 schema 不受显示语言影响。

在交互模式中，你可以按关键词或作者检索论文、运行或创建 `watchlists.yml` 追踪清单、追踪期刊与预印本、按编号勾选查看摘要、探索引文网络、配置 API 密钥（`rlib setup`），并直接复制终端打印的等效 `CLI: rlib ...` 命令用于脚本复用。

---

## 1. 多源检索（`rlib search`）

加上 `--explain` 可打印标题命中词、各数据源排名、关键词/BM25 分数与当前排序说明。

```bash
# 基础检索（空格分隔默认隐式 AND；默认检索范围为 title+abstract）
rlib search "protein language model"
rlib search '"protein language model"'          # 精确连续短语匹配

# 布尔检索式（支持 AND / OR / NOT、括号与引号短语）
rlib search '("small ORF" OR smORF OR microprotein) AND bacteria NOT "lung cancer"'

# 指定数据源、排序方式、年份/日期范围与返回上限（-n / --limit，最高 100）
rlib search "protein language model" -s openalex,arxiv --sort recent --from-year 2025 -n 15
rlib search "microbiome gene catalog" --sort citations --from-year 2020 --to-year 2026 -n 20
rlib search "antimicrobial peptide" --from-date 2026-01-01 --to-date 2026-06-30

# 检索字段范围：title_abstract（默认）、title_abstract_keywords、title、all、semantic
rlib search "microprotein" --scope title
rlib search "MMseqs2" --scope title_abstract_keywords
rlib search "MGnify" --scope all -s openalex
rlib search "small protein translation evidence" --scope semantic -s openalex

# 深度模式（更大候选池）与预印本控制
rlib search "coding potential prediction" --mode deep --no-preprints -n 30
rlib search "world models" --preprint-policy unrestricted

# 按期刊筛选（支持简称 slug、完整期刊名或 ISSN）
rlib search "small ORF" -v bioinformatics,nature-methods
rlib search "microbiome" -v "Nature" -v "Cell Host & Microbe" -v 0305-1048

# 打印摘要并导出为 BibTeX、Markdown 或 JSON
rlib search "microprotein ribosome profiling" --abstract -n 5
rlib search "small ORF" -v bioinformatics,nature-methods -f bibtex > refs.bib
rlib search "antimicrobial peptide" -f markdown > summary.md
rlib search "MGnify" -s openalex,pubmed -f json | jq '.results[].doi'
```

## 2. 作者检索与联合检索（`rlib search -a`）

```bash
# 作者 + 关键词检索（兼容缩写、中间名、重音符号及 "Last, First" 写法）
rlib search "microbial genes" -a "Luis Pedro Coelho"
rlib search "antimicrobial peptide" -a "César de la Fuente-Núñez"

# 仅按作者检索（QUERY 可省略；自动默认 --sort recent）
rlib search -a "Peer Bork" -n 15

# 使用 ORCID（自动跳过 arXiv）或 OpenAlex 作者 ID（直查 OpenAlex）精准消歧
rlib search "microbiome" -a 0000-0002-9280-7885
rlib search -a A5023888391 --sort citations -n 10

# 按作者位次筛选：first（第一作者）、last（末位作者）、corresponding（通讯作者）
rlib search "gene catalog" -a "Peer Bork" --author-role last
rlib search "small ORF" -a "Luis Pedro Coelho" --author-role corresponding

# 多位作者逻辑：默认 OR（任一命中），或 --author-match all（共同署名/合著）
rlib search "microprotein" -a "Luis Pedro Coelho" -a "Ami Bhatt"
rlib search -a "Peer Bork" -a "Luis Pedro Coelho" --author-match all --sort recent
```

## 3. 获取完整元数据与摘要（`rlib get`）

```bash
# 批量查询（1-15 个混合 DOI、arXiv、PMID、OpenAlex ID）
rlib get 10.1038/s41586-021-04233-4 arxiv:2401.12345 pmid:31696235 W2984894304

# 导出经核验的 BibTeX、Markdown 或精简 JSON
rlib get 10.1093/bioinformatics/btr275 -f bibtex
rlib get 10.1093/nar/gkz1035 --output compact -f json
```

## 4. 引文网络探索（`rlib related`）

```bash
# 同时查看参考文献（outgoing）和施引论文（incoming）
rlib related 10.1093/nar/gkz1035 -n 10

# 查看近期引用某篇经典论文的最新后续工作
rlib related 10.1038/s41586-021-03819-2 -d citations --sort recent --from-year 2025 -n 20

# 从任意支持的 ID 查看该论文引用的关键前人工作
rlib related arxiv:2401.12345 -d references --sort citations -f markdown
```

## 5. 追踪期刊、预印本与追踪清单（`rlib watch` / `rlib track`）

```bash
# 追踪自定义期刊（venues.yml 中未收录的期刊名会自动通过 OpenAlex 解析）
rlib watch -v "Nature,Bioinformatics,Cell Genomics" --days 7
rlib watch -v "Nature Methods" -v "Genome Biology" -q "protein design" --days 14

# 运行同时将自定义期刊追踪直接保存为可复用追踪清单
rlib watch -v "Nature,Science" -q "CRISPR" --days 7 --save my-crispr

# 离线校验并预览追踪清单配置
rlib watch ai-agents --preview
rlib track watchlist computational-biology --days 14 --preview -f json

# 运行已有追踪清单（支持临时覆盖期刊、天数、范围等）
rlib watch ai-agents --days 7
rlib watch computational-biology -v "Nature,Science" -f markdown

# 使用 --all-types（包含社论/勘误）或直接按 ISSN 追踪期刊
rlib track venues -v "Nature,Science" -q "protein design" --from-date 2026-12-01 --all-types
rlib track venues -v 1367-4811 --days 14 -n 30

# 追踪 arXiv、bioRxiv 与 medRxiv 预印本
rlib track preprints -q "small ORF" -s arxiv,biorxiv --days 7
rlib track preprints -c cs.LG,cs.AI -s arxiv --days 3 -n 25
```

## 6. MCP 连接、API 密钥与环境诊断

```bash
rlib setup                       # 交互式配置 API 密钥与邮箱（写入 ~/.config/researchlib/.env）
rlib setup --show                # 查看密钥状态（不会明文打印密钥）
rlib setup --openalex-key KEY --email you@example.org --ncbi-key KEY  # 非交互式配置（Docker / CI）
rlib setup --clear NCBI_API_KEY  # 删除一个或多个密钥（逗号分隔）
rlib lang [en|zh]                # 查看或切换默认显示语言
rlib mcp install                 # 交互式勾选已检测到的 AI 客户端
rlib mcp install claude-code     # 连接 Claude Code
rlib mcp install codex           # 连接 Codex
rlib mcp install agy             # 连接 Antigravity
rlib mcp install cursor          # 连接 Cursor
rlib mcp install claude-desktop  # 连接 Claude Desktop
rlib mcp install --all --dry-run # 预览所有已检测客户端的配置变更
rlib mcp config [client]         # 打印 JSON/TOML 配置片段而不写入文件
rlib mcp prompt                  # 打印一段可粘贴给任意 AI 助手的自动安装提示词
rlib mcp status                  # 检查各 AI 客户端的连接状态
rlib mcp uninstall <client>      # 从指定客户端移除 ResearchLib MCP
rlib doctor                      # 检查配置路径、数据源、密钥与 MCP 状态
rlib venues                      # 列出内置期刊目录与 ISSN
rlib watchlists                  # 列出当前生效的追踪清单
rlib watchlists add              # 启动引导式交互创建向导
rlib watchlists add my-topic -v "Nature,Bioinformatics" -q "CRISPR" --preprints biorxiv --days 14
rlib watchlists show my-topic    # 查看单个追踪清单详情
rlib watchlists remove my-topic  # 删除追踪清单
rlib watchlists path             # 显示当前生效与可写的 watchlists.yml 路径
```

## 安装、更新与卸载

```sh
# 从 GitHub main 安装或更新（Linux / macOS，无需 sudo）
curl -fsSL https://senmao.org/rlib.py | python3 -

# Windows（PowerShell，无需管理员权限）
curl.exe -fsSL https://senmao.org/rlib.py | py -

# 自维护命令
rlib --version
rlib update
rlib uninstall          # 移除托管安装，保留 ~/.config/researchlib
rlib uninstall --purge  # 同时提示删除 ~/.config/researchlib
```

### 本地源码开发

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
./scripts/check --strict
```
