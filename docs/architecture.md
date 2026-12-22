# 架构（V1.0 本地版）

## 总体

单体 FastAPI 应用 + React SPA。唯一入口 `:8200`（仅 127.0.0.1），后端同时托管
前端构建产物，本地使用无需 Nginx / 反向代理。

```
浏览器 ──> FastAPI（127.0.0.1:8200）
            ├─ /api/v1/*    JSON REST（health/system/articles/assets/tasks/ai/sources/generation/prompts/trending/publish/settings）
            ├─ /files/*     静态素材与导出文件（LocalStorageProvider.get_url 的服务端实现）
            └─ /*           frontend/dist SPA（路由兜底回 index.html）
```

## 分层（依赖自上而下，禁止反向）

```
api/  ──>  services/  ──>  repositories/  ──>  SQLAlchemy 2 (async, aiosqlite)
              │
              ├──>  ai/            AIProvider 抽象（mock / openai / anthropic / openai_compatible）
              ├──>  storage/       StorageProvider 抽象（V1: LocalStorageProvider）
              ├──>  publishers/    PublisherProvider 抽象（local_markdown / 微信 / X / WordPress / 不支持平台）
              └──>  tasks/         TaskService + asyncio Worker + SQLite 队列
```

- **Repository 层**：每聚合一个抽象接口 + SQLAlchemy 实现；V1 只有 SQLite，接口签名不泄露方言
- **Service 不允许直接碰文件系统**：一切文件读写走 `StorageProvider`
- **相对路径铁律**：数据库业务字段与文章正文只存相对存储路径（如
  `images/2026/11/ab12.png`），机器绝对路径永不落库、不写入正文；
  对外统一经 `StorageProvider.get_url()` 得到 `/files/...` 应用内 URL

## 数据库

- SQLite + WAL，连接事件统一设置 `foreign_keys=ON / busy_timeout=5000 / synchronous=NORMAL`
- UUID 主键（32 位 hex，应用层生成）；外键约束启用（文章删除级联版本、素材置空引用）
- Alembic 迁移随包分发，**启动时自动 upgrade head**（幂等）
- FTS5 全文检索：`articles_fts(article_id UNINDEXED, title, content, tags)`
  - 中文关键设计：unicode61 分词器把连续汉字当一个 token，因此入库前把 CJK
    逐字切分（ASCII 词保持完整），查询侧同法构造 phrase 条件——任意长度中文
    短语都能命中，无需第三方分词器（见 `db/fts.py`）
  - FTS 行与文章写库在同一事务内由应用层同步（非触发器，便于测试与重建）
- **AI 长请求期间不持有数据库事务**：handler 先开短事务读数据 → 关闭会话 →
  await Provider → 再开新会话写结果。`tests/test_ai_service.py` 用「生成期间
  另一连接写库」的探针实证
- 备份走 SQLite Backup API（在线一致性快照）+ `integrity_check`，保留 N 份

## 任务系统（第五节要求逐项落实）

| 要求 | 实现 |
|---|---|
| 状态机 | PENDING → RUNNING → SUCCESS / FAILED / CANCELLED；失败且未达上限回 PENDING（指数退避） |
| SQLite 持久化 | `tasks` / `task_logs` 表，队列即表 |
| 进度 | `progress` + `progress_message`，handler 经 TaskContext 短事务直写 |
| 失败重试 | attempts/max_attempts，退避 `base * 2^(n-1)` 封顶 600s |
| 取消 | API 置 `cancel_requested` + CancelHub：协作式 `check_cancel()` + asyncio 硬中断双保险 |
| 超时 | `asyncio.wait_for(handler, timeout_seconds)` |
| 重启恢复 | 启动时 RUNNING → PENDING 重新入队；超过重试上限的标 FAILED 并注明原因 |
| 防重复执行 | 认领走 CAS：`UPDATE ... SET status='RUNNING' WHERE id=? AND status='PENDING'`，rowcount=1 才执行；SQLite 单写者保证两个 Worker 并发认领只有一个成功（有测试） |
| 执行日志 | `task_logs` 表，任务详情页可查 |

停止语义：Worker 停止时**不伪造终态**——RUNNING 行保持原样，由下次启动的
恢复逻辑处理，保证「重启后任务要么重跑、要么明确失败」。

## 本地数据目录与配置

- 进程级配置：`MEDIAFLOW_*` 环境变量（data_home / host / port / 日志级别 /
  busy_timeout / worker 并发数），全部有默认值，零配置可启动
- 业务配置（AI、热点来源、备份策略）：存 `settings` 表 JSON，Web 设置页修改，
  深合并默认值 + api_key 脱敏返回
- APScheduler 每 15 分钟 tick 一次，tick 内部按设置自节流（改间隔无需重启；
  间隔设 0 即关闭对应定时能力）：热点自动采集 + 定期备份

## 升级兼容（第九节）

四层抽象全部保留：`Repository`（`repositories/base.py`）、`StorageProvider`
（`storage/base.py`）、`AIProvider`（`ai/base.py`）、`PublisherProvider`
（`publishers/base.py`）。未来接 PostgreSQL/对象存储/新发布平台时新增实现类即可，
Service 与 API 层不动；不提前引入任何 V1.0 用不到的基础设施。

## 生成管线（generation/，13 阶段新架构）

旧 20 阶段 `pipeline/`、`branding/`、`deai/` 已全部删除，统一由 `generation/` 承载：
- `GenerationService` 负责任务 CRUD（`/api/v1/generation/jobs`）与重试/重新生产；
  数据表为 `generation_jobs` + `generation_stage_runs`（迁移 `0025`）；
- `GenerationOrchestrator` 按 `STAGE_SEQUENCE` 执行 13 个阶段：
  `task_config → source_collection → evidence_extraction → research_analysis →
  angle_planning → editorial_brief → outline_generation → article_drafting →
  editorial_revision → factual_validation → structural_validation →
  final_quality_gate → publishing`；
- 每阶段显式声明 `reads`/`writes`/`output_model`，输入经 `build_input_view` 只读视图，
  产物为冻结 Pydantic Schema（`generation/schemas.py`），失败即停、产物保留、可按阶段重试；
- `GenerationRuntime` 通过 `PromptStore` 渲染 `gen_*` Prompt（DB 覆盖 + 版本/hash）并记录
  每次模型调用追踪（失败调用也记录）；AI 调用期间不持有数据库事务；
- 素材与证据分离：`materials/` 只保存原始素材与采样预算（`MaterialFile` 的原始大小、分配预算、
  实际读取、保留字符、截断策略、失败原因）；`evidence/` 独立 Evidence Engine 产出结构化证据
  （`official_claim / source_implementation / test_evidence / benchmark_evidence / external_evidence /
  user_observation / inference / unknown`），`official_claim` 永远 `unverified`，不得写成实测结论；
  README/MDX 经语义解析只提取自然语言声明，HTML/徽章/导航/JSX/赞助章节不进入证据；
  研究状态由证据覆盖确定性判定为 `complete / partial / degraded / failed`，无源码时明确
  「不代表项目没有实现」；研究维度按文章 Goal 区分（项目推荐 vs 深度分析）；
- 发布门禁 `publishing_gate.py` 读取 `artifacts["final_quality_gate"]` 的 `ValidationReport`
  并核对 `content_hash`；设置页维护 `author_profile`（作者档案）与 `platform_profiles`（平台规则）。

详细架构图、模块职责、Schema、API 与测试说明见
[generation-architecture-refactor.md](generation-architecture-refactor.md)。

## 发布中心（publishers/，Prompt 07）

```
PublishService (publishers/service.py)
  ├─ 能力目录 capability/list_capabilities（platforms.py）
  ├─ 平台格式转换 format_for_platform（formatting.py）
  ├─ 本地导出 export_article（exporters.py）— 6 种格式
  └─ PublisherProvider 实现
       ├─ LocalMarkdownPublisher   手动导出（markdown/zip/html/txt/pdf/docx）
       ├─ WeChatPublisher          官方 API：token → media/uploadimg → material/add_material → draft/add → freepublish/submit
       ├─ TwitterPublisher         X API v2 + OAuth 1.0a（加权长度 280 校验）
       ├─ WordPressPublisher       REST API Basic Auth：/wp-json/wp/v2/media → /wp-json/wp/v2/posts
       └─ UnsupportedPublisher     知乎/小红书：当前平台 API 不支持，仅手动导出文本
```

- **能力模式四态**：`manual_export_only` / `requires_authorization` / `real_publish` /
  `unsupported`。未配置凭证的已实现平台返回 `requires_authorization` 并列出缺失字段，
  拒绝发起真实发布；`unsupported` 平台禁止发布只提供导出；**绝不模拟发布成功**。
- **格式转换**：自定义 Markdown 解析 → Block 模型 → 平台渲染器：
  - 微信：内联样式 `<section id="mediaflow-wechat-content">`，发布前上传本地图片换微信 URL；
  - WordPress：语义化 HTML（`wp-block-image` 等）；
  - X/Twitter：纯文本、去 Markdown 标记、URL=23 / CJK=2 加权长度校验；
  - 知乎/小红书：手动导出文本；
  - 通用：标题/正文/图片/代码块/引用/超链接/列表/表格/分隔线分别处理，不直接发送 Markdown 原文。
- **导出实现**：Markdown + 图片（相对路径改写，落 `exports/YYYY-MM-DD/`）、ZIP（Markdown+图片）、
  独立 HTML（内嵌样式）、TXT（占位符）、PDF（Pillow A4 多页栅格，系统 CJK 字体）、
  DOCX（最小 OOXML ZIP：document/styles/rels/media，支持图片与超链接）。全部经
  StorageProvider 读写相对路径，数据库只存 `location`（相对 key）与 `/files/...` URL。
- **发布记录**：`export_records`（迁移 0008 新增 format/status/target_url/error_message +
  `ix_export_records_status`）；失败也会写入 FAILED 记录（错误信息脱敏后保存）。
- **凭证安全**：凭证存 `settings.publish`（`SECRET_FIELDS` 脱敏读取，保存时忽略掩码回写）；
  `platforms.redact` 在错误信息返回/记录前抹去密钥值，日志不写明文。
- **预览**：`POST /publish/preview` 输出平台转换后的 `content`/`html`/`text`、字数或
  加权长度、警告与错误（如本地图片/外部链接/超长推文），不产生真实发布动作。

## 稳定性与并发加固

- **SQLite 写并发**：WAL + busy_timeout 5000ms；设置更新使用 `SettingsService.update`
  按 key 进程内 `asyncio.Lock` 串行化「读-合并-写」，仓储 `put_value` 使用 SQLite 原子
  upsert（`INSERT ... ON CONFLICT(key) DO UPDATE`），并发保存不再撞唯一约束；
- **Worker 并发**：`TaskWorker(concurrency=N)` 有界并发，任务认领走 CAS 条件 UPDATE，
  同一任务不会被两个 Worker/两个槽位重复执行；停止时不伪造终态；
- **资源上限**：`SafeHttpClient` 流式读取 + max_bytes（图片默认 25MB）、重定向次数/DNS
  逐跳校验；GitHub 分析树条目 20000 / README 30k / 单文件 12k / 源码 20 个 / 总预算 150k；
  管线上下文预算 `GenerationContext.budgets` 截断并附系统提示；AI 请求固定 max_tokens
  并透传 timeout_seconds；
- **测试覆盖**：`tests/test_stability.py`（并发写、Worker 并发边界、大仓库限额、超大图片拒绝、
  截断边界、AI 超时/Token 上限）与 `tests/test_e2e_scenarios.py`（场景 A/B/C/D）。

## 迁移与备份

- 迁移：Alembic 启动自动 upgrade head，版本清单与 0008 说明见 [migrations.md](migrations.md)；
- 备份：SQLite Backup API 在线一致性快照 + `integrity_check`，保留 N 份；恢复步骤见
  [usage.md](usage.md#本地备份与恢复)。
