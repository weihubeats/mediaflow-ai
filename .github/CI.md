# MediaFlow AI — CI 与发布前检查清单

本目录的 GitHub Actions 是唯一的自动化质量门禁。原则：**任何关键检查失败，Workflow 必
须返回失败状态**；不得把历史文档里的「测试通过记录」当作本次 CI 实际通过。

## Workflow 一览

| Workflow | 触发 | 内容 | 真实模型 |
|---|---|---|---|
| `ci.yml` | PR 到 `main`、push 到 `main`、手动 | Backend lint/migration/全量 pytest；9 类关键集成测试逐组；Frontend test/tsc/build | ❌ 绝不调用 |
| `real-model-tests.yml` | **仅手动** `workflow_dispatch` | opt-in 真实模型集成测试，需输入 `YES` + 专用 Secrets | ✅ 会产生费用 |

## 数据隔离与密钥安全

- 所有测试的 `MEDIAFLOW_DATA_HOME` 指向 runner 临时目录；每个 pytest 用例另由 `conftest.py`
  的 `data_home` fixture 使用 `tmp_path` 独立目录。零读取真实用户数据。
- `conftest.py` 的 `isolate_from_real_credentials_and_data` autouse fixture 在非 opt-in 时
  清空 `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `DEEPSEEK_API_KEY` / `OPENAI_BASE_URL`，
  普通 CI/本地测试无法误用真实密钥。
- `fake_dns` fixture 固定 DNS 解析，阻断真实网络；图片下载测试用类级白名单显式豁免回环地址。
- 主 `ci.yml` 顶层 `env` 显式把真实密钥置空、`MEDIAFLOW_REAL_LLM_TEST=0`，双重保险。
- 真实模型密钥只从 GitHub Secrets `REAL_LLM_API_KEY` 注入，仅在手动 workflow 中使用，不回显。

## Ruff Format 说明

项目当前**尚未采用** `ruff format`（代码库中大量文件未按 ruff format 排版）。按需求
「Ruff Format Check（如果项目已采用）」，`ci.yml` 不启用该门禁以免全仓误红。将来统一
格式化后，取消 `ci.yml` 中被注释的 `Ruff format check` step 即可。

## Alembic 迁移检查

不使用 `alembic check`：本项目含 SQLite FTS5 虚拟表，autogenerate 会把影子表误报为漂移。
`scripts/check_migrations.py` 做确定性检查：

1. 迁移链完整（单一 head、无断链/分叉）；
2. 空库执行 `run_migrations` 能升到 head；
3. 二次执行幂等；
4. `Base.metadata` 中所有业务表齐全；
5. 关键业务表存在且 `alembic_version` 指向 head。

## 发布前检查清单（发布/打 tag 前逐项确认）

- [ ] `ci.yml` 在目标提交上为 **success**（含 backend / integration / frontend 三个 job）。
- [ ] 9 类关键集成测试逐组全绿：首次启动、空库迁移、AI 多供应商、Pipeline 全流程、
      图片本地化、作者品牌、事实核查、文章导出、中断与重新生成。
- [ ] `scripts/check_migrations.py` 通过；若有新增迁移，已提交到 `migrations/versions/` 且无分叉 head。
- [ ] Frontend `npm test` / `npx tsc -b` / `npm run build` 全绿，`package-lock.json` 已随依赖变更更新。
- [ ] 新增/变更的 `.j2` prompt 模板已同步到 DB 覆盖层（PUT `/api/v1/prompts/{key}`）。
- [ ] 未提交任何真实 API Key / `.env` / 数据库文件（`*.db`、`data/`）；`git status` 无敏感文件。
- [ ] 若涉及真实模型行为变更，**手动**运行 `real-model-tests.yml`（输入 `YES`）并确认 Secrets 已配置。
- [ ] PR 未触发真实模型测试；`ci.yml` 中密钥置空护栏仍生效。
- [ ] CHANGELOG / 版本号（如适用）已更新。
- [ ] 在干净数据目录（`MEDIAFLOW_DATA_HOME=/tmp/...`）本地走一遍端到端冒烟。
