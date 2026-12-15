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

## 热点探索与智能选题（trending/，Prompt 06）

- **来源 Provider 隔离**：`trending/providers.py` 的 `TrendingSource` 子类只管拉取并输出
  `TopicDraft`；新增来源用 `register_source(cls)` 注册（或直接 `SOURCE_REGISTRY[name] = cls`），
  启用/落库/去重/失败隔离/重试都在 `TrendingService` 与任务系统，不要改采集流程；
- **外部请求必须走 `SafeHttpClient`**：GitHub/HN/V2EX/RSS/Reddit/Product Hunt/X 均经
  SSRF 防护客户端；需要授权的来源（Reddit/ProductHunt/X/RSS）未配置时抛
  `ValidationError` 写明原因，不匿名假装可抓；
- **去重三重判定**：`topic_url_hash`（URL 规范化去掉跟踪参数）跨来源判重 + 标题相似度 +
  长摘要相似度（`summaries_similar` 要求 ≥24 字）；同 URL 仅同来源刷新热度指标，
  避免混用不同来源口径；`(source, url_hash)` 唯一约束冲突必须复用/跳过，不能 INSERT 撞约束；
- **业务字段**：`category/language/source_metadata/hot_score/collected_at/published_at/
  status/ai_summary/ai_analysis/relevance_score`；状态机 `new/saved/ignored/created`
  （收藏→saved，标记已创作→created 且保留 bookmarked），自定义分类可经 PATCH status 传
  `category` 并记 `source_metadata.category_origin = "user"`；
- **AI 分析区分事实与推断**：`ai_analysis` JSON 固定 `{origin, inference, disclaimer}`，
  `origin` 保存来源标题/链接/摘要/指标/时间，`inference` 存摘要/背景/核心事件/技术价值/
  潜在影响/文章方向/推荐标题/相关度；Prompt `trending_analyze.j2` 首行带 stage 标记，
  未配置 Key 时 `MockProvider._trending_analyze` 离线回填；分析失败保留原行不变，不覆盖标题摘要；
- **热点转文章不可跳过原文**：`compose()` 先经 `SourceService.enqueue_fetch` 建 Source 并等待
  `source_fetch` 任务，正文不足 `MIN_ARTICLE_CHARS=280` 直接失败；通过后附同分类相关线索
  （明确标注未核实全文）再进 `pipeline_service.create_run(mode="technical")`，成功后状态
  `created` 并把 `run_id/article_id/source_id` 写回 `source_metadata`；
- **定时与重试**：`scheduler.py` 按 `trending.schedule_interval_minutes` 节流入队
  `trending_collect`（APScheduler + SQLite 任务队列，无 Redis/Celery）；单源/全量刷新都走
  `enqueue_collect`，`/collect/retry` 仅允许 `trending_collect` 任务，任务日志在
  `task_logs`（handler 经 `ctx.log` 记录逐源统计与失败原因）；
- **设置密钥回写保护**：`SettingsService.update` 会丢弃与当前掩码相同的机密字段值
  （`_drop_masked_secrets`），前端保存整份设置表单不会把真实 Token 覆盖成 `abcd****wxyz`；
- **前端**：`TrendingPage` 六个视图（今日热点/GitHub 热榜/技术资讯/AI 话题/我的选题/
  已生成文章）+ 分类筛选 + 自定义分类；卡片展示来源/分类/热度/原始指标/发布时间/AI 摘要/
  推荐角度/一键生成文章；AI 分析弹窗分栏展示来源事实与模型推断；`SettingsPage` 用卡片面板
  分区配置：`AISettingsPanel`（Provider 卡片/测试连通/脱敏密钥）、`TrendingSettingsPanel`
  （调度/来源卡片/RSS/Reddit/ProductHunt/X）、`ExternalServicesPanel`（GitHub/Reader/X
  服务卡片，公共数据源优先默认：GitHub 匿名 API、Reader `https://r.jina.ai`、X 公共提取
  服务 `https://api.fxtwitter.com`，需授权凭证留空）、`PublishCredentialsPanel`（微信/X/
  WordPress 平台卡片）；密钥仅存本地数据库 settings 表，`.env*` 不入库。

## 发布中心、端到端与稳定性（publishers/，Prompt 07）

- **导出六格式**（`publishers/exporters.py`）：`markdown` / `zip` / `html` / `txt` / `pdf` /
  `docx`，全部落 `exports/YYYY-MM-DD/` 相对 key，经 StorageProvider 读写；导出记录
  `export_records` 在迁移 0008 增加 `format/status/target_url/error_message`，失败也要
  写 FAILED 记录再抛错；不要绕过 0008 直接改历史迁移。
- **PublisherProvider 能力四态**（`publishers/platforms.py` 的 `capability()`）：
  `manual_export_only`（local_markdown）/ `requires_authorization`（已实现但缺凭证）/
  `real_publish`（凭证齐全）/ `unsupported`（知乎/小红书）。**禁止模拟发布成功**：
  缺凭证或 unsupported 必须拒绝并说明原因；发布/导出前先 `preview` 做平台格式转换。
- **平台格式转换**（`formatting.py`）：自定义 Markdown 解析为 Block 再按平台渲染，
  禁止把 Markdown 原文直接发给平台；微信内联样式 `<section id="mediaflow-wechat-content">`、
  WordPress 语义化 class、X/Twitter 纯文本 + 加权长度（URL=23、CJK=2、上限 280）、
  知乎/小红书手动文本；本地图片在真实发布前先上传平台换 URL。
- **凭证安全**：凭证存 `settings.publish`（`SECRET_FIELDS[SETTING_PUBLISH]` 含
  wechat app_secret / twitter 4 个密钥 / wordpress application_password）；接口读取与
  保存均脱敏（`****` 掩码回写不覆盖真实值）；平台错误信息必须经 `redact()` 再返回/落库，
  日志不写明文；测试断言日志/错误中无明文密钥。
- **真实平台 API**：微信（token → media/uploadimg → material/add_material → draft/add →
  freepublish/submit）、X（API v2 + OAuth 1.0a HMAC-SHA1）、WordPress（REST Basic Auth，
  Application Password）。新增平台实现 `PublisherProvider` 并在 `build_publisher` /
  `PlatformSpec.catalog()` 注册，不要改 `PublishService` 编排逻辑。
- **设置并发**：`SettingsService.update` 按 key 进程内 `asyncio.Lock` 串行化读改写，
  `SqlAlchemySettingRepository.put_value` 用 SQLite 原子 upsert（`ON CONFLICT(key)`）；
  并发保存/并发写测试见 `tests/test_stability.py`。
- **端到端场景**（`tests/test_e2e_scenarios.py`）：A GitHub 仓库创作（抓取/分析/图片/
  12 阶段/引用来源/导出）、B 博客创作（抓取/图片/生成/引用）、C 个人风格进化
  （生成→人工修改→确认终稿→提案→审核→再生成注入风格）、D 服务重启恢复（停服后重启
  任务续跑、attempts=2、无重复执行/无重复版本、备份完整）。写测试时注意：
  `detect_source_type` 仅识别白名单博客域名（如 `blog.csdn.net`），任意域名返回 `web`；
  `deai` 的 ScriptedProvider hook 需剥离模板尾部规则（`_clean_deai`）。
- **稳定性专项**（`tests/test_stability.py`）：Worker 并发上限与每任务只执行一次、
  12 并发文章创建 + 设置更新不撞锁、5000 条大仓库树有界采样与总字符预算、超大图片响应
  被拒、上下文截断提示、OpenAI Provider 超时可读错误与 max_tokens/Token 截断识别。
- **本地独立验收**：`backend/.venv/bin/python scripts/acceptance.py`（自动创建/清理临时
  `MEDIAFLOW_DATA_HOME`，离线跑完整管线+发布中心+风格+备份+重启，不污染 `~/.mediaflow`；
  `--keep` 保留目录）。手工验收仍可用 `MEDIAFLOW_DATA_HOME=/tmp/mf-e2e scripts/restart.sh`。
