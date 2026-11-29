# AGENTS.md — MediaFlow AI

个人本地优先的自媒体内容工具：FastAPI + SQLAlchemy 2 (async) + SQLite（WAL/FTS5）
后端、React 18 + Vite + Tailwind 4 前端。V1.0 仅 macOS 本地运行。

## 常用命令

```bash
scripts/start.sh | stop.sh | restart.sh | status.sh
cd backend  && .venv/bin/python -m pytest tests/ -q        # 全部离线
            && .venv/bin/ruff check mediaflow tests
cd frontend && npm run test && npx tsc -b && npm run build
```

后端 venv 在 `backend/.venv`（本机用 uv 管理：`uv pip install -p backend/.venv/bin/python -e backend`）。

## 后端铁律（踩坑实证）

- **migrations/ 不可改已应用文件**：Alembic 只追加新版本号；改历史文件会校验失败。
  启动自动 `run_migrations()`，`alembic.ini` 不存在——程序化 Config 在 `db/engine.py`。
- **AI 长请求期间禁止持有数据库事务**：handler 必须「短事务读 → 关会话 → await
  Provider → 新会话写」。`tests/test_ai_service.py` 的探针测试会把违反者变成
  `database is locked`。
- **Service 不许直接碰文件系统**：一律走 `StorageProvider`；`tasks/handlers/deps.py`
  是 handler 取依赖的唯一入口（`get_services()`）。
- **业务字段只存相对存储路径**（`images/2026/11/xx.png`），`storage/local.py` 的
  `validate_key` 会拒绝绝对路径与 `..`；对外 URL 一律 `StorageProvider.get_url()`。
- **任务认领必须走 CAS**：`SqlAlchemyTaskRepository.claim()` 的条件 UPDATE 是
  「不允许重复执行」的唯一保证，不要改成先查后改。
- **Worker 停止时不伪造任务终态**：RUNNING 行留给下次启动 `recover_running()` 处理。
- **SQLite 连接参数只在 `db/engine.py` 的 connect 事件里设置**（WAL/FK/busy_timeout），
  别处不要再建引擎。
- **FTS5 中文靠 CJK 逐字切分 + phrase 查询**（`db/fts.py`）：新增搜索场景必须复用
  `normalize_for_storage` / `match_query`，两侧行为必须对称，否则查询丢结果。
- **服务方法各自短事务提交**（session_factory 模式）：新增 service 方法结束时
  `await session.commit()`，忘记提交会导致「看似成功、会话关闭即回滚」
  （SettingsService 踩过）。

## 前端约定

- `@/*` 指向 `src/*`，新增目录无需改配置（alias 已在 vite.config.ts）。
- API 调用一律走 `lib/api.ts` 的类型化函数；新增端点先补 `lib/types.ts`。
- 轮询任务用 `api.waitTask(id)`（自带终态判断与 onTick 进度回调）。
- UI 基元在 `components/ui/`（Button/Input/Card/Dialog），不要引第三方组件库。
- Markdown 渲染必须过 `MarkdownPreview`（DOMPurify 消毒），不要直接 dangerouslySetInnerHTML。
- 测试跑 `npm run test`（vitest + jsdom），类型检查 `npx tsc -b`，两者都要绿。

## 验收红线

改动后端核心（任务系统/存储/FTS/备份）或前端页面后，至少跑：
`backend pytest` + `frontend npm run test && npm run build`，并用
`MEDIAFLOW_DATA_HOME=/tmp/mf-e2e scripts/restart.sh` 在干净数据目录走一遍
「建文章 → 下载图 → 存版本 → AI 生成 → 热点采集 → 重启 → 数据完整」。
