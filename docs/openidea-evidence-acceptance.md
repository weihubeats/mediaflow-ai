# OpenIDEA 真实仓库 Evidence Engine 验收报告

- 验收对象：`https://github.com/l0ng-ai/openidea`（真实 GitHub 抓取，无 mock）
- 抓取 commit：`32ebf72c982c74cb420970cfb1ac44c8c57885de`
- 项目类型：`tauri_hybrid`（Rust + TypeScript/Tauri）
- 复现命令：`backend/.venv/bin/python scripts/openidea_evidence_acceptance.py`
- 机器可读报告：`docs/openidea-evidence-acceptance.json`
- 结论：**验收通过（`passed: true`，`failures: []`）**

---

## 1. 采样预算与源码数量核对

| 指标 | 值 |
|---|---:|
| 计划文件 planned_files | 46 |
| 尝试读取 attempted_files | 37 |
| 成功采样 sampled_files | 37 |
| 其中真实源码 sampled_source_files | **20**（summary、coverage、实际可用文件三方一致） |
| 测试文件 sampled_test_files | 6 |
| 截断文件 truncated_files | 26 |
| 预算为 0 budget_zero_files | 3 |
| 过大跳过 too_large_files | 6 |
| 失败 failed_files | 0 |
| 仓库源码总数 total_source_files | 4661 |
| 发现测试数 tests_discovered | 3070 |
| 入口文件 entry_files | 56 |
| 目录树截断 tree_truncated | false |

预算池：`max_total_chars=150000`，`total_allocated=145749`，`total_kept=113646`
（README 4251、源码 58570、测试 10214）。

- 每条采样记录都显式带 `original_size / allocated_budget / fetched_chars / kept_chars /
  truncation_strategy / failure_reason`；
- `budget_zero`、`file_too_large`、`fetch_failed`、空内容文件不会进入有效证据集合。

## 2. 关键模块识别

识别到 49 个模块，包含关键核心模块：
`src-tauri`、`crates/ide-host`、`crates/ide-agent`、`crates/ide-lsp`、`crates/ide-workspace`、
`crates/ide-core`、`crates/ide-plugin`、`crates/ide-index`、`crates/ide-analysis`、
`crates/ide-dap`、`crates/ide-db`、`src/features/debugger`、`src/features/plugins`、
`src/editor/core` 等。

## 3. README / MDX 语义清洗

- 使用 BeautifulSoup 语义解析，过滤 HTML 标签/图片/徽章/导航/语言切换/隐藏元素/
  JSX 表达式/front matter/MDX import/export/赞助·社区·许可章节，只提取自然语言声明；
- 自动验收扫描全部 `official_claim`：**HTML/JSX/徽章/元数据垃圾 claim 数 = 0**；
- 文档中的合法占位符（如 Spring `${name}`）不会被误判为 JSX 垃圾。

## 4. 官方性能数据保留（且不被伪装成实测）

README Benchmark 表格保留 6 条 `metric` 声明，示例：

| 字段 | 值 |
|---|---|
| evidence_id | `ev-0217` |
| claim | 项目方声称：Benchmark：Window with the project — OpenIDEA 0.9 s；IntelliJ IDEA 2026.2.3 3.1 s |
| evidence_type | `official_claim` |
| verification_status | `unverified` |
| file_path / line_range | `README.md` / `[60, 60]` |

- 全部 87 条 `official_claim` 均为 `unverified`；
- 不存在把 README 性能声明归为 `benchmark_evidence` 或 `source_implementation` 的证据；
- `performance_highlights` 研究维度因未采样到基准源码，状态为 `official_only`，
  并保留 `ev-0217` 作为官方说法引用（源码中出现 `memory`/`cpu` 标识符不会被误判为性能证据）。

## 5. 证据结构与可追溯性

| 指标 | 值 |
|---|---:|
| 证据总数 | 229 |
| source_implementation | 121 |
| test_evidence | 21 |
| official_claim | 87 |
| verified / partial / unverified | 10 / 132 / 87 |
| benchmark_evidence | 0 |

- 每条证据均带 `evidence_id / source_id / source_type / source_url / commit_sha / content /
  claim / evidence_type / confidence / verification_status / collected_at`；
- 所有 `source_implementation` / `test_evidence` / `benchmark_evidence` 均带真实
  `file_path` 与 `line_range`，且文件必须属于实际可用采样集合；
- `verified` 源码证据均带 `file_path`；截断文件的证据降级为 `partial`。

## 6. 研究状态与无伪造实现结论

- 真实仓库研究状态：`partial`
  - 原因：`3 个候选文件因预算为 0 未进入证据集合`；`26/37 个采样文件被截断，源码覆盖不完整`
  - 由实际采样覆盖确定性判定，未掩盖覆盖缺口。
- 模型越权/伪造验证：研究阶段注入了一个故意返回越权结论的模型替身：
  - 引用官方性能声明 `ev-0217` 并声称“系统实测打开项目仅需 0.9 秒” → 被强制纠正为
    `official_claim`（`confidence=0.6`），不会成为 `source_finding`；
  - 引用不存在的 `ev-9999` 的“源码实现了分布式索引” → 被直接丢弃；
  - 研究发现中所有 `evidence_id` 都真实存在。
- 0 源码模块场景（仅 README）：研究状态为 `degraded`，原因明确包含
  「未采样到源码文件/模块，无法验证实现细节；**不代表项目没有实现**」与
  「仅有官方声明可引用，且必须标注为项目方说法（unverified）」；
  各研究维度仅为 `official_only` 或 `unknown`，无 `supported`。
- 完全无证据场景：研究状态为 `failed`。

## 7. 自动化测试

| 命令 | 结果 |
|---|---|
| `backend/.venv/bin/python -m pytest tests/test_evidence_engine.py` | 15 passed |
| `backend/.venv/bin/python -m pytest tests/ -q --basetemp=/tmp/pytest-mf` | 381 passed |
| `backend/.venv/bin/ruff check mediaflow tests` | All checks passed |
| `frontend/npm run test` | 90 passed（23 文件） |
