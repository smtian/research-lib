# 配置指南

[English](CONFIGURATION.md) · 中文 · [CLI 手册](CLI_ZH.md) · [MCP 指南](MCP_ZH.md)

ResearchLib 按以下优先级查找配置文件，确保 `rlib` 和 `rlib-mcp` 在**任意工作目录**下都能正常工作：

1. 显式传入路径 / 环境变量 `RESEARCHLIB_CONFIG`
2. `./config/default.yaml`
3. `~/.config/researchlib/config.yaml`（或 `default.yaml`）
4. 安装包内置默认配置（`config/default.yaml`）

个人自定义配置（`watchlists.yml`、`venues.yml`、`config.yaml` 与 `.env`）统一存放在 **`~/.config/researchlib/`**（或 `RESEARCHLIB_CONFIG_DIR` 指定的目录）。

---

## API 密钥与环境变量

运行 `rlib setup` 可将密钥保存到 `~/.config/researchlib/.env`（权限 `0600`），`rlib` 与 `rlib-mcp` 都会自动加载。

```dotenv
OPENALEX_API_KEY=                # 免费申请：https://openalex.org/settings/api
CONTACT_EMAIL=you@example.org    # 进入 Crossref Polite Pool（显著提速）
NCBI_API_KEY=                    # 免费申请：https://account.ncbi.nlm.nih.gov/settings/
RESEARCHLIB_LANG=zh              # CLI 与交互界面语言：en 或 zh（可用 `rlib lang` 设置）
RESEARCHLIB_CONFIG=              # 可选：显式指定主配置 YAML 路径
RESEARCHLIB_CONFIG_DIR=~/.config/researchlib
RESEARCHLIB_NO_PROGRESS=         # 设为 1 可禁用终端实时进度条
```

**切勿提交或泄露真实的 API 密钥。**

### 非交互式配置

`rlib setup` 也支持通过参数直接传入，无需任何提示，适合在 Dockerfile、CI 任务或 dotfiles 初始化脚本中使用：

```bash
rlib setup --openalex-key "$OPENALEX_KEY" --email you@example.org --ncbi-key "$NCBI_KEY"
rlib setup --show                                    # 打印密钥状态（已设置/未设置）后退出
rlib setup --clear NCBI_API_KEY                      # 删除单个密钥
rlib setup --clear OPENALEX_API_KEY,CONTACT_EMAIL    # 或用逗号分隔一次删除多个
```

传入空值（例如 `--openalex-key ""`）同样会删除对应的密钥。

---

## 配置文件说明

- **`default.yaml`**：配置 HTTP 重试/缓存/请求预算、启用的检索数据源（`openalex`、`europe_pmc`、`pubmed`、`crossref`、`arxiv`）、quick/deep 候选池上限、quick 翻页与时间预算，以及默认预印本来源（`arxiv`、`biorxiv`、`medrxiv`）。
- **`venues.yml`**：内置 22 本常用期刊（另含 10 本显式指定期刊）的快速本地目录，包含核验过的 ISSN 与别名。未收录的期刊名（例如 `"Cell Genomics"`）会在运行时自动通过 OpenAlex `/sources` 解析，也可以直接传入 ISSN。每本期刊还支持可选的 `preference`（`0..1`）权重。
- **`watchlists.yml`**：显式的一键追踪清单配置，可指定 `venues`、`preprint_sources`、`categories`、`query` 和 `days`。追踪清单**绝不会**被隐式注入到 `search_papers` 中。

### OpenAlex 额度控制

OpenAlex 增强能力（quick balanced 模式下的 `rerank`、deep 模式下的 `deep_semantic`，以及通过 `/sources` 批量拉取的 `venue_metrics`）会消耗 OpenAlex 免费/API 额度，可在 `default.yaml` 的 `providers.openalex` 下分别开关。旧配置中的 `semantic_search: false` 仍兼容并会关闭深度语义检索。

---

## 内置示例追踪清单（`config/watchlists.yml`）

运行 `rlib watchlists`（CLI）或 `list_config("watchlists")`（MCP）查看当前生效的预设：

| Slug | 名称 | 默认 `days` | 来源 |
| :--- | :--- |---:| :--- |
| `ai-agents` | AI Agents & LLM Reasoning | 7 | Nature、Science、Nature Communications + arXiv（`cs.AI`、`cs.CL`、`cs.LG`） |
| `computational-biology` | Computational Biology & Genomics | 14 | 7 本基因组学/生物信息期刊 + bioRxiv |
| `general-science` | Multidisciplinary Science Highlights | 7 | 6 本综合顶刊 |

无需手写 YAML，即可通过以下方式创建和管理个人清单：使用 `rlib watchlists add`（终端交互向导，或通过 `-v`、`-q`、`--preprints`、`--days` 传参）、使用 `rlib watch -v ... --save <slug>`，或在 AI 助手中调用 `manage_watchlist` MCP 工具。ResearchLib 会以原子写入方式保存到 `~/.config/researchlib/watchlists.yml`（首次写入时自动带入内置示例，并在覆盖已有 `slug` 前要求确认）。可通过以下命令离线校验任意清单：

```bash
rlib watch <slug> --preview
```
