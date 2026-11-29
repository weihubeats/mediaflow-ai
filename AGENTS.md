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

## 多来源采集（sources/，Prompt 01）

- **Provider 分治**：一种来源一个 Provider（GitHub/Blog/Twitter/Generic/Manual），
  统一输出 `SourceDocument`；禁止把解析逻辑塞进巨型函数；
- **SSRF 防护是硬约束**：所有外部 HTTP 必须走 `SafeHttpClient`
  （协议/DNS/重定向逐跳校验/大小上限/identity 编码防中间代理解压错乱）。
  本地回环默认禁止；测试的回环服务经 `SafeHttpClient.allow_private_default`
  类级白名单显式豁免，生产代码不传；
- **GitHub 采样限额全部可配**（analyzer.DEFAULT_LIMITS + fetch options 覆盖）：
  README 30k / 单文件 12k / 核心源码 20 个 / 总预算 150k——禁止整仓塞 Prompt；
- **分析报告只放确定性事实**（README/API/文件摘录），启发式推断标 heuristic，
  每个章节必须带 evidence（kind + ref），不许把 AI 推断伪装成已验证事实；
- **url_hash 唯一约束下的复用语义**：FETCHED/MANUAL_REQUIRED 复用、PENDING 且任务
  存活复用任务、FAILED/僵尸 PENDING 重置原行重入队（不能 INSERT 撞唯一约束）；
- **抓取失败也要写 Source 行**（FAILED + error_message），任务重试语义归任务系统；
- **X/Twitter 不假装能匿名抓**：能力阶梯（官方 API→提取服务→公开页→手动），
  每级失败原因记录在 document.metadata.attempts；
- 测试离线隔离：respx mock HTTP + conftest 的 fake_dns 替换 `_resolve_hosts`
  （respx 拦不了我们自己的 getaddrinfo）。

## 多阶段生成管线（pipeline/，Prompt 02）

- **阶段职责单一**：stages.py 里每个阶段只做「渲染 prompt → 调 Provider → 校验」，
  编排/进度/取消/恢复全在 runner.py；新阶段必须注册进 STAGE_SEQUENCE + STAGE_FUNCTIONS
  并加 STAGE_LABELS（前端渲染依赖）；
- **AI 调用期间禁止持有事务**：阶段结果经 StageRecorder 短事务落库；
  StageRun 记账（含渲染后 prompt 快照/模板版本/Token）在 deps.begin_ai/end_ai，
  新 AI 阶段不要绕过这两个方法；
- **Prompt 模板**：mediaflow/prompts/*.j2，首行必须带 `[mediaflow-stage:阶段key]`
  标记（MockProvider 与测试 ScriptedProvider 按它路由）；写作阶段按模式选模板
  （WRITING_TEMPLATE_BY_MODE）；DB 覆盖存 prompt_templates，编辑走 /api/v1/prompts；
- **取消三路径都要标 CANCELLED**：PipelineCancelled（阶段间）、TaskCancelledError
  （协作式）、asyncio.CancelledError（Worker 硬中断，标完要 re-raise）；
- **恢复语义**：`extra.start_stage` 显式指定 → 从该阶段强制重跑（单章重生成依赖
  此语义）；未指定 → 自然恢复，跳过已有输出的阶段。编辑大纲/单章重生成后
  记得裁剪 start_stage 之后的阶段输出；
- **反编造过滤**（validators.filter_fabricated_data）兼容 value/fact 两种条目字段，
  数值 token 必须出现在素材原文；MockProvider 的数值也是从 Prompt 素材里提取
  回填的——改 Mock 时保持这个性质；
- **MockProvider 是阶段感知的**：未配置 Key 时管线可离线全流程跑通（对齐
  「不配置也能跑」理念），新阶段记得在 mock._compose 里补对应 handler。

## 去 AI 味引擎（deai/，Prompt 03）

- **检测与修订分离**：rule_scan（确定性）+ AI 扫描（deai_analyze）只产 Issue；
  DeAIRewriter 只按 Issue 清单改写——两半严禁合并成一个巨型函数；
- **FactSnapshot 是强制门**：修订前后快照比对（数字/日期/版本号/代码块/行内代码/
  命令/链接/图片/标题层级/表格/引用），任何丢失/变化抛 FactGuardError，
  pass 标 FAILED 保留比对详情，**绝不自动覆盖原文**；
- **规则只是检测线索**：不可机械全删；规则可在线启停/自定义（settings:deai_rules），
  analyze 时的规则配置随 pass 快照留档；
- **AI Issue 的 excerpt 必须逐字存在于原文**（防位置幻觉），merge 时去重+类别白名单；
- **强度语义**：light=只 WORDING；standard=+句式语气结尾；deep=+段落节奏
  （标题层级与章节顺序任何强度都不许动）；
- **版本轨迹**：应用时先存「去 AI 味前原文」版本（撤销锚点），再存「结果」独立版本
  （source=deai）；undo 再存一个撤销版本——三步都可追溯；
- **Diff 是行级全量 opcodes**（equal 段不压缩），否则单段 apply 会有歧义；
- 评分明确带免责声明：模型辅助判断+确定性指标，不代表 AI 检测工具结果。

## 风格系统（style/，Prompt 04）

- **指纹聚合**：style_rules.fingerprint（归一化文本哈希）是合并的唯一 key；
  同指纹 add_rule 自动聚合证据/evidence_count/置信度，绝不能 INSERT 撞唯一约束；
- **单篇修改不固化**（第三节铁律）：终稿确认只产提案（PENDING），用户采纳才生效；
  置信度封顶 0.92（单篇）/ 0.95（确认后），MIN_CONFIDENCE=0.4 过滤低置信度；
- **六类风格类别**：LANGUAGE/STRUCTURE/CONTENT/TITLE/FORMATTING/PLATFORM，
  normalize_category 严格校验；extractor 输出越权类别直接丢弃；
- **平台/文章类型隔离**：StyleContextBuilder 只取 platform IN ('', target) 的规则，
  规则 platform 为空表示全平台；不同平台可以有不同规则；
- **上下文预算**：规则最多 12 条 / 1200 字，语料片段最多 3 条 / 1500 字
  ——绝不把历史文章整篇塞进 Prompt；
- **进化可撤销不可删历史**：StyleEvolution.changes 记录每步 before；
  undo 恢复 confidence/evidence_count，删除本次创建的提案，历史终稿永远保留；
- **范文导入不进原创语料**：ImportedArticle 标记 usage=style_reference，
  产出的提案 source=imported_article，与终稿学习分开；
- **MockProvider 风格阶段**：style_extract 基于确定性正则检测（机械词删除+
  标题改问句+内容精简兜底），数值从原文回填；style_test 输出 AI 味文本 vs
  风格化文本对照；
- 管线集成：create_run 时自动构建风格画像 → config_snapshot["style_context"]
  → runner 传给 ctx → writing/understand 模板通过 `{% if style_context %}` 注入。
