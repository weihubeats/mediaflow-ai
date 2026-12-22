# 生成 Pipeline 全面重构（13 阶段架构）

本次重构用一套职责独立的 13 阶段生成系统替换原有 20 阶段 `pipeline/`，
旧 Pipeline、旧 Prompt 管理、旧数据表、旧接口与旧页面全部删除，不做长期并存。

## 0. Editorial Planning 与 Article Type 重构（迁移 0026）

- 创作配置固定为 8 个字段：`platform`、`article_type`、`target_audience`、`content_goal`、
  `target_words`、`tone`、`author_profile`、`custom_instruction`；`article_type` 只决定
  **写作目标/核心内容/推荐结构/必要章节/禁止内容/推荐字数/质量标准**，不再决定语气与表达风格。
- 7 种文章类型定义集中在 `mediaflow/generation/article_types.py`：`project_recommendation`、
  `project_introduction`、`technical_tutorial`、`deep_analysis`、`news_commentary`、`comparison`、
  `summary`；`GET /api/v1/article-types` 与 `/generation/stages` 均返回完整定义和默认类型。
- Angle Planning 同时考虑读者痛点、核心价值、证据亮点、发布目的、读者行动与局限；
  项目推荐优先回答六个读者问题，证据不完整只进入 `caveats`，不自动成为文章主线。
- Editorial Brief 输出 `target_reader / reader_problem / reader_payoff / core_message /
  article_angle / hook / key_points / evidence_mapping / caveats / desired_reader_action`，
  每个关键观点必须有至少一个真实 `evidence_id`。
- Outline 章节字段固定为 `section_title / section_role / reader_question / key_message /
  evidence_ids / writing_direction / estimated_words`；各文章类型按自身必要章节校验，
  项目推荐默认结构为「痛点开场 → 项目定位 → 核心亮点 → 数据对比 → 上手步骤 → 技术解释 → 推荐结论」。
- 迁移 `0026_editorial_refactor`：`generation_jobs.goal -> article_type`、
  `instruction -> custom_instruction`（映射旧 goal 值），并删除与新 Schema 不兼容的旧 `gen_*` Prompt 覆盖。

- 后端生成核心：`backend/mediaflow/generation/`
- 数据迁移：`0025_generation_architecture`（新表 + 清理旧表/旧 Prompt）
- 前端：创作中心 `StudioPage`、任务详情 `RunDetailPage`、Prompt 管理 `PromptsPage`、设置页作者档案/平台规则
- 保留能力：素材管理（sources）、文章管理（articles/versions/lineage）、图片资产（assets）、
  模型配置（settings.ai）、发布中心（publish/thread/export）、热点探索（trending）、任务队列（tasks）

---

## 1. 新架构图

```mermaid
flowchart TD
    UI["前端 SPA<br/>React 18 + React Query"]
    API["FastAPI /api/v1<br/>generation · prompts · settings · publish ..."]
    SVC["GenerationService<br/>create/list/get/cancel/retry/regenerate"]
    TASK["TaskWorker / TaskService<br/>SQLite 持久化任务队列<br/>CAS 认领 · 超时 · 取消 · 恢复"]
    ORCH["GenerationOrchestrator<br/>按 STAGE_SEQUENCE 顺序执行<br/>阶段级短事务 + Schema 校验"]
    CTX["PipelineState<br/>不可变阶段产物 + 输入视图 build_input_view"]
    STAGES["13 个 Stage 实现<br/>inputs / planning / writing / validation"]
    RT["GenerationRuntime<br/>PromptStore 渲染 · Provider 调用 · ModelCallRecord"]
    DB[("SQLite (WAL/FTS5)<br/>generation_jobs<br/>generation_stage_runs<br/>prompt_templates / prompt_template_versions")]
    PUB["PublishGate + PublishService<br/>复制/发布前版本与质量门禁"]

    UI --> API --> SVC --> TASK --> ORCH
    ORCH --> CTX
    ORCH --> STAGES --> RT
    ORCH --> DB
    SVC --> DB
    STAGES --> DB
    API --> PUB
    PUB --> DB
```

### 五条职责原则（互不越权）

| 原则 | 承载模块 | 约束 |
|---|---|---|
| 文章类型决定内容结构 | `TaskConfig` / `ArticleType` / `AnglePlanningStage` / `EditorialBriefStage` / `OutlineGenerationStage` | 类型只决定写作目标、核心内容、推荐/必要章节与质量标准，不决定语气与表达风格 |
| 证据系统决定哪些内容是事实 | `materials/` 素材层 / `evidence/` Evidence Engine / `ResearchAnalysisStage` / `FactualValidationStage` | 素材与证据严格分离；事实必须带 `evidence_id`；`official_claim` 永远 `unverified`，不得写成系统实测 |
| 作者风格与 tone 决定如何表达 | `AuthorProfile`（设置页维护）/ `TaskConfig.tone` / `EditorialRevisionStage` | 仅影响表达，不能把无证据观点写成事实；未开启时不注入 |
| 平台规则决定排版与阅读体验 | `PlatformProfile` / `StructuralValidationStage` | 禁用 HTML、标题层级、段落长度等结构规则在结构校验中阻断 |
| 质量系统决定能否发布 | `FinalQualityGateStage` → `ValidationReport` / `publishing_gate.py` | 发布/复制前按 `content_hash` 校验对应版本，FAIL 阻断，WARN 需确认 |

---

## 2. 模块职责说明

### 后端 `mediaflow/generation/`

| 文件 | 职责 |
|---|---|
| `schemas.py` | 全部强类型产物 Schema（`Artifact` 基类 `extra=forbid, frozen=True`）、`ArticleType`/`PipelineStage` 等枚举、`STAGE_OUTPUT_MODELS` |
| `article_types.py` | 7 种文章类型定义（写作目标/目标读者/核心内容/推荐结构/必要章节/禁止内容/推荐字数/质量标准）与别名归一 |
| `profiles.py` | `AuthorProfile` / `PlatformProfile` 规范化、默认平台配置（wechat/zhihu/x/generic/local_markdown）、作者档案合并；不依赖文章类型 |
| `context.py` | `PipelineState` 统一上下文、`StageInputView`、`build_input_view`（只暴露阶段声明的 reads，缺输入直接报错）、深拷贝隔离 |
| `contracts.py` | `Stage` 抽象、`StageFailure` 错误分类、`ModelCallRecord` 调用追踪、`StageExecutionResult` |
| `runtime.py` | `GenerationRuntime`：PromptStore 渲染 + Provider 调用 + token/耗时记录；失败调用也落 `error="model_call_failed"` 追踪；取消异常透传 |
| `prompt_store.py` | `gen_*` Prompt 目录、DB 覆盖内置模板、`db:vN` 版本与 content_hash、渲染首行标记、保存校验 |
| `materials/models.py` | 素材层（`MaterialFile`/`MaterialBundle`/`MaterialCollection`）：只记录抓到了什么原始内容与采样预算（原始大小、分配预算、实际读取、保留字符、截断策略、失败原因），不做证据推断 |
| `evidence/models.py` | 证据层（`EvidenceItem`/`EvidenceStore`/`EvidenceCoverage`）：8 种 `EvidenceType` 与 4 种 `VerificationStatus`；模型层强制 `official_claim` 只能 `unverified`、`inference` 不能 `verified`、`user_observation` 必须 `user_provided`、`verified` 源码证据必须带 `file_path` |
| `evidence/engine.py` | `extract_evidence`：仅 `allocated_budget > 0` 且非空正文的采样文件进入证据集合；按测试/基准/实现分类并保留 `file_path/commit_sha/line_range/collected_at`；覆盖率只统计真实 `source` 采样文件 |
| `evidence/readme.py` | README/MDX 语义解析：BeautifulSoup 过滤 HTML 标签/图片/徽章/导航/隐藏元素/JSX 表达式/front matter/赞助社区许可章节，只提取自然语言 claim；指标表格保留为 `official_claim + unverified` |
| `evidence/research_status.py` | `assess_research_status`：由实际证据覆盖与采样诊断确定性判定 `complete/partial/degraded/failed`；无源码时明确「不代表项目没有实现」 |
| `sources.py` | 阶段内读取素材并构造 `SourceCollection`（复用素材中心已有抓取状态，失败在阶段内本地化） |
| `text.py` | 文本切分、哈希、字数、相似度等确定性工具 |
| `orchestrator.py` | 执行 13 阶段、阶段前后短事务读写、阶段失败即停、产物落 `artifacts`、`force_from` 断点重跑、取消检查、`reconcile_orphan_jobs` 收尾 |
| `service.py` | 任务创建/查询/取消/重试/重新生产；`build_task_config` 校验请求；任务类型 `generation_run` |
| `models.py` | ORM：`GenerationJob`、`GenerationStageRun`、`PromptTemplate`、`PromptTemplateVersion` |
| `stages/inputs.py` | `task_config` / `source_collection` / `evidence_extraction` |
| `stages/planning.py` | `research_analysis` / `angle_planning` / `editorial_brief` / `outline_generation`（含伪证据丢弃、README 证据降级、大纲规范化） |
| `stages/writing.py` | `article_drafting` / `editorial_revision` |
| `stages/validation.py` | `factual_validation` / `structural_validation` / `final_quality_gate` / `publishing`（`analyze_structure` 检测未闭合代码块、坏表格、原始 HTML、H1 混用、超长段落等） |
| `stages/__init__.py` | `STAGE_CLASSES` 固定顺序与 `stage_catalog()` 目录 |
| `prompts/gen_*.j2` | 10 个生成阶段 Prompt 模板（planning/writing/validation/titles/paragraph/trending） |

### 其他改动模块

| 模块 | 职责变化 |
|---|---|
| `mediaflow/publishing_gate.py` | 发布门禁改为读取 `GenerationJob.artifacts["final_quality_gate"]` 的 `ValidationReport` 并校验 `content_hash` 与文章版本一致 |
| `mediaflow/services/ai_service.py` | 重写为 `gen_titles` / `gen_paragraph_assist` 等生成侧辅助，依赖新 PromptStore 与 Provider |
| `mediaflow/services/trending_service.py` | `compose` 改为调用 `GenerationService.create_job`，返回 `run_id/job_id/article_id` |
| `mediaflow/services/article_service.py` | `persist_generated_article` 写入文章、版本（`source="ai"`）、lineage `pipeline_runs`（`article_type` 字段） |
| `mediaflow/services/settings_service.py` | 新设置键：`author_profile`、`platform_profiles`、`theme_assignments`、`custom_themes` |
| `mediaflow/services/theme_service.py` | 主题/平台渲染目录重写，不再依赖旧 branding |
| `mediaflow/api/v1/generation.py` | 生成中心 API：目录、任务 CRUD、取消、重试（可按阶段）、重新生产 |
| `mediaflow/api/v1/prompts.py` | `gen_*` Prompt 目录/读取/保存（非 `gen_` 前缀 404） |
| `mediaflow/app.py` | Container 去除旧服务，装配 `GenerationService`/`PromptStore` 等 |
| 迁移 `0025_generation_architecture.py` | 建 `generation_jobs`/`generation_stage_runs`；清理旧 pipeline 表与 `key NOT LIKE 'gen_%'` 的旧 Prompt 数据 |

### 前端改动

| 页面/组件 | 说明 |
|---|---|
| `pages/StudioPage.tsx` | 新创作中心：文章类型（`GET /generation/stages` 的 `article_types`）+ `platform` / `target_audience` / `content_goal` / `target_words` / `tone` / `author_profile` / `custom_instruction`、选择已采集素材/手动素材、作者档案开关；创建任务跳转 `/studio/runs/:jobId`；最近生成任务与 13 阶段说明 |
| `pages/RunDetailPage.tsx` | 任务详情：13 阶段状态网格、阶段 `stage_runs`（attempt 切换、Prompt 版本/hash、模型、tokens、耗时、调用 trace、输出、输入快照）、产物 artifacts、校验报告（blockers/warnings/suggestions）、终稿预览；取消 / 重试（可选起始阶段）/ 重新生产（`custom_instruction`/`target_words`/`article_type`/interrupt） |
| `pages/PromptsPage.tsx` | 仅管理 `gen_*` 模板：列表、搜索、CodeMirror 编辑、保存说明、版本与 hash 展示 |
| `components/settings/AuthorProfilePanel.tsx` | 作者档案 17 字段（含 dos/donts/sample_excerpts）配置 |
| `components/settings/PlatformProfilesPanel.tsx` | 多平台规则（内容格式、标题/段落/emoji 规则、禁止项）配置 |
| `pages/SettingsPage.tsx` | 移除旧品牌配置，保存 `author_profile` / `platform_profiles` |
| `pages/DashboardPage.tsx` | 最近生成任务改读 `/generation/jobs`，流程引导指向新架构 |
| `pages/TasksPage.tsx` | `generation_run` 任务跳转 `/studio/runs/:jobId` |
| `pages/TrendingPage.tsx` | 热点创作完成后按 `job_id/run_id` 跳转任务详情 |
| `pages/ArticleEditorPage.tsx` | 关联生成任务改查 `GET /generation/jobs?article_id=`，lineage 使用 `run.article_type` |
| `pages/PublishPage.tsx` / `MarkdownQualityPanel` / `ArticleRendererPreview` | 保留发布中心与渲染预览，移除旧 branding 依赖 |
| `lib/api.ts` / `lib/types.ts` | 新增 generation/prompt 类型化 API 与类型，删除旧 pipeline/branding/deai/style/quality API |
| 删除 `StylePage.tsx`、`/style` 路由与导航项 | 旧个人风格页面下线，表达约束迁入设置页作者档案 |

---

## 3. Pipeline 执行流程

### 3.1 13 阶段与产物

| # | stage key | 名称 | 读取（统一上下文） | 写入 artifact | 输出 Schema |
|---|---|---|---|---|---|
| 1 | `task_config` | 任务配置 | 用户请求（`POST /generation/jobs`） | `task_config` | `TaskConfig` |
| 2 | `source_collection` | 素材采集 | `task_config`, `source_ids`/`manual_text` | `source_collection` | `SourceCollection` |
| 3 | `evidence_extraction` | 证据提取 | `source_collection` | `evidence_extraction` | `EvidenceStore` |
| 4 | `research_analysis` | 研究分析 | `task_config`, `evidence_extraction` | `research_analysis` | `ResearchReport` |
| 5 | `angle_planning` | 角度规划 | `task_config`, `evidence_extraction`, `research_analysis` | `angle_planning` | `AnglePlan` |
| 6 | `editorial_brief` | 编辑纲要 | `task_config`, `angle_planning`, `evidence_extraction` | `editorial_brief` | `EditorialBrief` |
| 7 | `outline_generation` | 大纲生成 | `task_config`, `editorial_brief`, `evidence_extraction` | `outline_generation` | `ArticleOutline` |
| 8 | `article_drafting` | 文章草稿 | `task_config`, `outline_generation`, `editorial_brief`, `evidence_extraction`, `author_profile` | `article_drafting` | `DraftSections` |
| 9 | `editorial_revision` | 编辑修订 | `task_config`, `article_drafting`, `author_profile`, `platform_profile` | `editorial_revision` | `RevisionReport` |
| 10 | `factual_validation` | 事实校验 | `task_config`, `editorial_revision`, `evidence_extraction` | `factual_validation` | `FactualValidation` |
| 11 | `structural_validation` | 结构校验 | `task_config`, `editorial_revision`, `platform_profile` | `structural_validation` | `StructuralValidation` |
| 12 | `final_quality_gate` | 终审门禁 | 上述校验结果 + `task_config` | `final_quality_gate` | `ValidationReport` |
| 13 | `publishing` | 发布准备 | `task_config`, `final_quality_gate`, `article_drafting` | `publishing` | `PublicationPackage` |

> 额外持久化产物：`final_article`（`FinalArticle`，写入文章版本与 lineage）、
> `author_profile` / `platform_profile` 快照（配置解析结果，供调试追踪）。
> 阶段名与 artifact 键一致的直接用 stage key；`evidence_extraction`→`evidence_store`
> 等映射由 `PipelineState.field_for_stage` 统一处理。

### 3.2 阶段执行规范

对每个 stage（`GenerationOrchestrator`）：

1. **输入校验**：`build_input_view(job, stage)` 按 `stage.reads` 构造只读输入视图，
   缺失依赖直接阶段失败（`missing_input`），不允许阶段自行拼自由文本。
2. **短事务**：读取配置/产物用独立短事务；所有 AI 调用（`GenerationRuntime`）期间
   **不持有数据库会话/事务**；产物写回用新的短事务。
3. **统一 Schema 校验**：输出必须通过 `stage.output_model`（`Artifact` 冻结、拒绝额外字段）；
   校验失败归为 `schema_invalid`，不写入 `artifacts`。
4. **记录追踪**：每次尝试写一条 `generation_stage_runs`：
   - `attempt` 递增（同阶段重试累加）
   - `model` / `provider_name`、`prompt_key` / `prompt_version` / `prompt_hash`
   - `input_tokens` / `output_tokens` / `duration_ms`
   - `input_snapshot`（输入摘要）、`output`、`trace`（每次模型调用的 Prompt 内容、
     raw_output、错因、耗时）
   - `error_code` / `error_message`、`started_at` / `finished_at`
5. **失败即停**：阶段失败时 `GenerationJob.status=FAILED`，记录失败阶段与错误码，
   已完成阶段的 `artifacts` 保留；不继续后续阶段。
6. **取消**：`TaskContext.check_cancel` 传入 orchestrator；取消时任务置 `CANCELLED`，
   已完成阶段产物保留。
7. **独立重试**：`POST /generation/jobs/{id}/retry` 可传 `from_stage`；
   - 默认从失败/中断阶段继续（跳过已成功且有产物的阶段）
   - 指定 `from_stage` 时清除该阶段及之后的 artifacts 与 `final_article`，`attempt` 继续递增
   - 仅允许 `FAILED`/`CANCELLED` 任务；未知阶段 422，状态不符 409
8. **重新生产**：`POST /generation/jobs/{id}/regenerate` 以原任务配置为模板创建**新任务**
   （可覆盖 `custom_instruction`/`target_words`/`article_type`/`target_audience`/`content_goal`/`tone` 等），
   产出写回同一篇文章的新版本；原任务 `config.derived_jobs` 记录派生关系。
   原任务若仍在运行，需 `interrupt=true` 才会先取消等待终态。

### 3.3 任务状态机

```
PENDING ──claim(CAS)──> RUNNING ──全部 13 阶段成功──> SUCCEEDED
   ▲                       │
   │ retry                 ├──阶段失败──> FAILED ──retry──> PENDING
   └───────────────────────┴──取消─────> CANCELLED ──retry──> PENDING
```

服务重启时 `reconcile_orphan_jobs` 对无存活执行者的 `PENDING/RUNNING` 任务：
对应任务成功则 SUCCEEDED，取消则 CANCELLED，否则标记 `FAILED(error_code=interrupted)`，
已完成阶段产物保留，等待人工重试。

---

## 4. 核心 Schema（`mediaflow/generation/schemas.py`）

所有产物继承 `Artifact`：`ConfigDict(extra="forbid", frozen=True)`，跨阶段只读。

| Schema | 关键字段 |
|---|---|
| `TaskConfig` | 素材字段 `source_ids`, `article_id`, `manual_title`, `manual_text`；创作配置 8 字段 `platform`, `article_type`, `target_audience`, `content_goal`, `target_words(300-20000)`, `tone`, `author_profile`, `custom_instruction` |
| `MaterialCollection` | `manifest[MaterialSummary]`, `bundles[MaterialBundle]`, `manual[ManualMaterial]`；`MaterialBundle.files[MaterialFile]` 携带采样预算/截断/失败记录 |
| `EvidenceItem` | `evidence_id`, `source_id/source_type/source_url`, `file_path`, `commit_sha`, `content`, `claim`, `evidence_type(official_claim/source_implementation/test_evidence/benchmark_evidence/external_evidence/user_observation/inference/unknown)`, `confidence`, `verification_status(verified/partial/unverified/user_provided)`, `line_range`, `collected_at`, `symbol`, `metadata` |
| `EvidenceStore` | `items[EvidenceItem]`, `coverage(EvidenceCoverage)`（按类型/核验状态统计 + 采样诊断） |
| `ResearchReport` | `status`, `areas`, `findings[ResearchFinding]`, `readme_claims[ReadmeClaimAssessment]`, `modules[ResearchModule]`, `unknowns` |
| `AnglePlan` | `angle`, `thesis`, `target_reader`, `reader_pain`, `core_value`, `evidence_highlights`, `publishing_purpose`, `reader_payoff`, `desired_reader_action`, `caveats`, `hook`, `excluded_angles`, `key_evidence_ids` |
| `EditorialBrief` | `target_reader`, `reader_problem`, `reader_payoff`, `core_message`, `article_angle`, `hook`, `key_points[BriefKeyPoint]`（每个绑定真实 `evidence_ids`）, `evidence_mapping`, `caveats`, `desired_reader_action`, `claims_to_label`, `must_avoid`, `working_title` |
| `ArticleOutline` | `title`, `sections[OutlineSection]`（id/index/section_title/section_role/reader_question/key_message/evidence_ids/writing_direction/estimated_words）, `total_target_words` |
| `DraftSections` | `sections[DraftSection]`（id/index/title/content/evidence_ids/word_count）, `content`, `word_count` |
| `RevisionReport` | `content`, `changes[RevisionChange]`, `word_count`, `notes` |
| `FactualValidation` | `claims[FactClaim]`（text/status(supported/unsupported/overclaimed)/evidence_ids/note）, `issues[ValidationIssue]`, `passed` |
| `StructuralValidation` | `issues`, `passed`, `word_count`, `heading_count` |
| `ValidationReport` | `status(PASS/WARN/FAIL)`, `publishable`, `requires_confirmation`, `blockers/warnings/suggestions[ValidationIssue]`, `summary`, `content_hash` |
| `FinalArticle` | `title`, `content`, `word_count`, `gate_status`, `evidence_used`, `content_hash` |
| `PublicationPackage` | `article_id`, `title`, `platform`, `content`, `word_count`, `gate_status`, `ready_to_publish`, `requires_confirmation`, `summary` |

配置档案：`AuthorProfile`（身份/定位/语气/句式/标题/开头结尾习惯/dos/donts/sample_excerpts/enabled）、
`PlatformProfile`（key/label/content_format/title_rule/heading_rule/paragraph_rule/emoji_rule/
markdown_rules/length_rule/forbidden）。

### 数据库表

| 表 | 说明 |
|---|---|
| `generation_jobs` | 任务账本：`article_id`, `task_id`, `status`, `current_stage`, `article_type`, `platform`, `target_words`, `source_ids`, `config`, `artifacts`, `custom_instruction`, `model`, `provider_name`, tokens/耗时/`retry_count`, `error_code/message` |
| `generation_stage_runs` | 阶段尝试记录：`job_id`, `stage_key`, `attempt`, `status`, 模型/Prompt 版本/hash, tokens/耗时, `input_snapshot`, `output`, `trace`, 错误, 起止时间 |
| `prompt_templates` / `prompt_template_versions` | 复用原表，新 key 前缀 `gen_`（`db:vN` 版本与内容哈希） |

---

## 5. 迁移后的 API

### 5.1 新增 / 重写接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/generation/stages` | 13 阶段目录（key/label/reads/writes/output_schema）+ `article_types`（完整类型定义）+ `default_article_type` |
| GET | `/api/v1/article-types` | 文章类型目录（key/label/description/writing_goal/target_reader/core_content/recommended_structure/required_sections/forbidden_content/recommended_words/word_range/quality_criteria） |
| POST | `/api/v1/generation/jobs` | 创建任务，body 支持 `platform/article_type/target_audience/content_goal/target_words/tone/author_profile/custom_instruction` 与 `source_ids/article_id/manual_title/manual_text`；返回 `{job, task_id}` |
| GET | `/api/v1/generation/jobs` | 列表，支持 `status` / `article_id` / `limit` / `offset` |
| GET | `/api/v1/generation/jobs/{id}` | 详情：job + `artifacts` + `stage_runs` + `stages`（每阶段最新状态）+ `validation` + `final_article` |
| POST | `/api/v1/generation/jobs/{id}/cancel` | 取消，返回 `{job}` |
| POST | `/api/v1/generation/jobs/{id}/retry` | 重试，body 可选 `{from_stage}` |
| POST | `/api/v1/generation/jobs/{id}/regenerate` | 重新生产新任务，body 可覆盖 `custom_instruction/target_words/article_type/platform/target_audience/content_goal/tone/author_profile/source_ids/manual_text/manual_title/interrupt` |
| GET | `/api/v1/prompts` | `gen_*` Prompt 列表 `{items:[{key,version,content_hash,content,source}]}` |
| GET | `/api/v1/prompts/{key}` | 读取单个 `gen_*` 模板（非 `gen_` 前缀 404） |
| PUT | `/api/v1/prompts/{key}` | 保存 `{content, note?}`，生成新 `db:vN` 版本 |

### 5.2 已删除的旧接口

- `/api/v1/pipeline/*`（旧 `/runs` 创建/列表/详情/取消/恢复/重新生成/单章重生成）
- `/api/v1/branding/*`（旧品牌学习/配置/应用）
- `/api/v1/deai/*`（旧去 AI 味分析/改写）
- `/api/v1/style/*`（旧风格档案/提案/对比）
- `/api/v1/quality/*`（旧质量报告/校验）
- 旧 Prompt 接口（`/api/v1/prompts` 旧版同步、版本列表、校验、diff、debug catalog/run）

保留并可能复用新数据源的接口：`/api/v1/articles/*`（lineage 中 `pipeline_runs` 返回新任务字段
`article_type/target_words/source_ids/...`）、`/api/v1/sources/*`、`/api/v1/assets/*`、`/api/v1/publish/*`
（`/publish/preview` 的 `quality_gate` 来自新 `ValidationReport`）、`/api/v1/settings/*`、
`/api/v1/ai/*`、`/api/v1/trending/*`（`compose` 返回 `run_id/job_id/article_id`）。

---

## 6. 测试体系

### 后端（`backend/tests/`，共 398 passed）

- `tests/test_generation_core.py`（18 项，单元）：
  - Schema 冻结/严格校验、`TaskConfig` target_words 范围、`ArticleType` 归一化与 7 类型目录、
    `clean_author_profile`、目标与 profile 隔离、`PipelineState` 往返与深拷贝隔离、
    `build_input_view` 缺输入报错
  - 新证据语义约束（`official_claim` 只能 `unverified` 等）、`extract_evidence` 分类/覆盖率/预算为 0 跳过、`assess_readme_claims` 官方声明评估
  - `ResearchAnalysisStage` 伪证据丢弃、README 证据降级、空证据短路
  - `OutlineGenerationStage` 规范化与非法输出拒绝
  - `FactualValidationStage` overclaimed/unsupported/无有效证据降级、`unverified_number` 警告
  - `analyze_structure` 各类结构问题、`FinalQualityGateStage` PASS/WARN/FAIL
  - `PromptStore` 目录/渲染标记/`db:v1`→`db:v2` 版本、非法 key/空内容拒绝
- `tests/test_evidence_engine.py`（15 项，独立 Evidence Engine）：
  - OpenIDEA README/MDX 真实夹具：只提取自然语言 claim、排除赞助/社区/许可、无 HTML/JSX 垃圾；
    Benchmark 表格 6 条指标保留为 `official_claim + unverified` 且不归类为 `benchmark_evidence`
  - 采样预算/截断/失败记录、`budget_zero`/`fetch_failed` 不入证据、调用关系过滤通用名并优先同模块
  - 覆盖率只计真实 `source` 采样文件；研究状态 `complete/partial/degraded/failed` 四态；
    按文章类型输出不同研究维度；`degraded/failed` 不调用模型且不伪造发现；
    官方声明不可升格为 `source_finding`、`inference` 置信度上限 0.45、大纲过滤伪造证据 ID
- `tests/test_generation_pipeline.py`（10 项，HTTP 集成）：
  - 请求校验与 404、13 阶段端到端（阶段记录/Prompt 版本/trace/产物/文章版本/lineage/发布门禁预览）
  - GitHub 素材证据提取、素材失败本地化（无模型调用）
  - 阶段失败保留产物 + `retry`（指定/自动 `from_stage`、attempts 递增、终态/未知阶段错误码）
  - 取消运行任务并重试、重新生产产生新任务与新文章版本（进行中 409）
  - 任务列表过滤、Prompt 目录/读取/保存 API
- `tests/test_editorial_refactor.py`（9 项，编辑器重构验收）：
  7 类型定义完整性、8 字段创作配置与类型/风格解耦、Angle 六问与 caveat 降级、Brief 证据绑定、
  Outline 新字段与类型必要章节、OpenIDEA + project_recommendation + 微信公众号 + 1500 字
  读者导向大纲（非性能审计大纲）、deep_analysis 严谨技术结构、缺少必要章节拒绝。
- 原有能力测试（素材来源、存储、备份、FTS、发布、设置、稳定性等）全部保持通过。
- 真实仓库验收：`scripts/openidea_evidence_acceptance.py` 抓取 `l0ng-ai/openidea` 并核对采样数量、
  关键模块、README 语义清洗、官方性能声明、证据溯源与无伪造实现结论，报告见
  `docs/openidea-evidence-acceptance.md` / `docs/openidea-evidence-acceptance.json`。

### 前端（`frontend/tests/`，共 90 passed）

- 新增 `tests/generationWorkbench.test.tsx`（5 项）：
  - 创作中心选择素材/填写要求 → POST `/generation/jobs` 载荷正确并跳转详情
  - 任务详情展示 13 阶段、调用追踪、校验报告、终稿与文章链接
  - 失败任务重试（默认从失败阶段）、重新生产跳转新任务
  - 运行中任务取消
  - Prompt 管理加载 `gen_*` 模板并保存修改
- 既有 85 项测试（发布中心、渲染一致性/性能、设置、AI 配置、Markdown、热点等）全部通过。
- 静态检查：`npx tsc -b --noEmit` 通过；`npm run build` 通过。

### 冒烟验证

干净数据目录 `MEDIAFLOW_DATA_HOME=/tmp/mf-e2e-smoke MEDIAFLOW_PORT=8299 scripts/start.sh`：
`/api/v1/health` 200、`/api/v1/generation/stages` 返回 13 阶段/5 个创作目标、
`/api/v1/prompts` 返回 10 个 `gen_*` 模板、SPA `/` 200，`scripts/stop.sh` 正常退出。

---

## 7. 删除的旧模块清单

### 后端（`backend/mediaflow/`）

- 旧 Pipeline 包：`pipeline/`（`runner.py`、`stages.py`、`article_types.py`、`prompts.py`、
  `prompt_catalog.py`、`prompt_variables.py`、`context.py`、`context_diagnostics.py`、
  `claims.py`、`editorial.py`、`editorial_quality.py`、`fulltext_edit.py`、`fact_evidence.py`、
  `images.py`、`image_budget.py`、`image_semantics.py`、`layered_analysis.py`、`narrative.py`、
  `platform_style.py`、`quality_regression.py`、`recorder.py`、`author_style_context.py`、
  `author_voice.py`、`benchmark_research.py`、`cost.py`、`deai_guard.py` 等）
- 旧品牌模块：`branding/`（config/learning/learning_service/models/service/style_inheritance/
  style_profile/template/writing_context）
- 旧去 AI 味模块：`deai/`（analyzer/rewriter/rules/rules_config/scoring/service/snapshot）
- 旧模型：`models/pipeline.py`、`models/quality.py`、`models/deai.py`
- 旧 API 路由：`api/v1/pipeline.py`、`api/v1/branding.py`、`api/v1/deai.py`、`api/v1/style.py`、
  `api/v1/quality.py`
- 旧数据表（迁移 `0025` 清理）：旧 pipeline run/stage 表、旧 quality/deai/style/branding 相关表；
  `prompt_templates` 中非 `gen_` 旧模板数据
- 旧测试：依赖已删除模块的测试文件（如 `test_image_semantics.py` 等）随模块删除/改写

### 前端（`frontend/src/`）

- 页面：`pages/StylePage.tsx`（个人风格），路由 `/style` 与侧栏导航项同步移除
- 组件：`components/deai/`、`components/quality/`、`components/style/`、`components/run/`、
  `components/studio/MultiSourceInput.tsx`、`components/editor/FinalDraftPanel.tsx`、
  `components/prompts/PromptDebugPanel.tsx`、`components/settings/AuthorBrandingPanel.tsx`
- 工具：`lib/authorBrand.ts`、`lib/deaiUtils.ts`
- 旧测试：`authorBranding`、`brandLearning`、`styleCompare`、`styleQuality`、
  `styleReferenceImport`、`quality`、`factCheck`、`workbench`、`runTrace`、
  `contextDiagnostics`、`pipelineReliability`、`promptsPage`、`urlAutoDetect`
- `lib/api.ts` 中所有旧 `pipeline`/`branding`/`deai`/`style`/`quality`/旧 `prompts` 方法

---

## 8. Style Engine 与 Prompt Studio 重构

### 三层风格拆分（独立配置/展示/注入）

- **Author Profile**（`generation/schemas.py:AuthorProfile` + `profiles.py`）：只负责表达方式，字段为
  自称方式、固定开场、固定结尾、常用词汇、句子长度、段落习惯、观点表达、口语化程度、
  Emoji 使用习惯、标题习惯、个人表达禁忌；设置页 `AuthorProfilePanel` 独立编辑并写入
  `settings.author_profile`。
- **Platform Profile**（`profiles.py:DEFAULT_PLATFORM_PROFILES`）：内置 `wechat`/`x`/`markdown_blog`
  （另保留 zhihu/generic/local_markdown），独立配置标题/结构/段落/Emoji/格式/禁止项/移动端属性；
  微信公众号默认短段落、手机阅读友好、合理小标题、避免过长技术段落、合理 Emoji、移动端排版。
- **Article Type Profile**（`article_types.py`）：只提供内容目标、论证方式、必要章节与质量清单，
  不包含任何口吻、段落或平台排版字段；在 Outline/写作 Prompt 中以 `article_type_text` 独立注入。
- **优先级与冲突诊断**（`style_resolver.py`）：严格按
  `事实约束 > 用户显式创作指令 > 用户作者风格 > 平台表达规范 > 文章类型默认表达建议` 解析；
  检测事实与显式指令、显式指令与作者、作者与平台、显式指令与平台等冲突，写入
  `StyleResolution.conflicts`（`field/higher_layer/lower_layer/higher_value/lower_value/winner/
  resolution/message`），并随任务 artifacts 持久化；Prompt 注入优先级与冲突诊断文本，绝不静默覆盖。
- **范文学习**（`style_learning.py` + `services/style_learning_service.py` + `models/style.py`）：
  支持多篇范文导入/列表/启停/删除；确定性提取结构化作者特征并生成规则提案；人工批准、修改、
  禁用、删除后才生效；已批准规则作为作者侧补充规则进入 `effective`/Prompt（原文不进入 Prompt）；
  支持与生成文章做结构化风格对比。数据表 `style_references`/`style_engine_rules`（迁移 0027）。
- **固定开场/结尾**：作者档案启用且填写时，终稿派生阶段确定性应用并保证幂等，不重复堆叠。

### Prompt Studio

- 后端 `generation/prompt_store.py` 提供模板目录（按 pipeline 阶段元数据/筛选）、变量定义、
  示例变量、真实渲染预览、版本历史、发布、回滚、Diff、模板来源/实际生效版本/内容哈希。
- API（`api/v1/prompts.py`）：`GET/PUT /prompts`、`GET /prompts/{key}/versions|diff`、
  `POST /prompts/{key}/render`（只渲染不调用模型）、`POST /prompts/{key}/test`（事务外独立模型测试）、
  `POST /prompts/{key}/publish|rollback`、`GET /prompts/test-runs`、`GET /prompts/runs/{job_id}`
  （按阶段还原原始模板、全部变量、缺失变量、最终 Prompt、模型/参数、tokens/延迟/脱敏原始输出）。
- 每次模型调用记录 `prompt_id/prompt_key`、`prompt_version`、`prompt_hash`、`template_content`、
  `template_source`、`rendered_prompt`、`variables_snapshot`、`missing_variables`、`model`、`provider`、
  `model_parameters`、`input_tokens`、`output_tokens`、`latency_ms/latency`、`raw_output`，经
  `generation/redaction.py` 对 API Key 与敏感配置脱敏；Prompt 独立测试记录持久化到 `prompt_test_runs`。
- 前端：`PromptsPage` 升级为 Prompt Studio（阶段筛选、模板编辑器、变量定义/JSON 调整、只渲染预览、
  模型测试、版本发布/回滚、Diff、最近测试记录、按 Run 的阶段调用还原）；`RunDetailPage` 增加
  「风格与生效」标签与更完整的调用字段展示；设置页新增范文参考学习面板。

### 验证

- 后端：`pytest tests/ -q` 414 passed；`ruff check mediaflow tests` 通过。
- 前端：`npm run test` 90 passed；`npx tsc -b`、`npm run build` 通过。
- 新增 `tests/test_style_engine_prompt_studio.py` 覆盖三层配置、优先级冲突诊断、范文生命周期、
  Prompt 版本/Diff/发布/回滚/渲染/模型测试、Run 调用还原、脱敏与固定开场结尾写入终稿。

---

## 9. 分章节写作与多任务编辑修订重构

- **分章节 Article Drafting**（`generation/stages/writing.py`）：按 Outline 每个 `OutlineSection` 独立调用
  `gen_article_drafting`，每次 Prompt 明确 `writing_goal`、`target_reader`/`section_target_reader`、
  `key_message`、`evidence_ids`、`word_budget`、`section_context`、`previous_section`/`next_section`；
  章节产物 `DraftSection` 同步保存这些字段与 `fact_ids`，全部生成后统一组装为 `DraftSections.content`。
- **证据约束**：Prompt 按 Evidence Store 的证据类型（official_claim / source_implementation /
  test_evidence / benchmark_evidence / inference / unknown）给出使用规则，只允许引用本章证据清单；
  项目推荐文章可统一交代“据项目方公布/官方介绍”，不要求每句插入 README 声称，但不得写成独立实测事实。
- **结构化 Fact Ledger**（`generation/fact_ledger.py`）：从分章节初稿 + Evidence Store 构建
  `fact_id / original_claim / evidence_ids / criticality / allowed_rewrites`，并保存数字、单位、比较对象、
  来源限定、否定语义、结论强度、限定词等事实信号；不再用整篇文本相似度作为事实保护标准。
- **Editorial Revision 拆分为 7 个独立任务**（`generation/editorial_tasks.py`）：结构优化、语言润色、
  重复内容清理、标题优化、段落拆分、作者风格应用、平台排版；每个任务独立调用 `gen_editorial_revision`，
  返回 `range`/`location` 修改范围与 `reason` 修改原因，产物记录 `task_results`、`changes`、
  `failed_changes` 与 `fact_ledger`；标题优化可更新 `RevisionReport.title` 并用于终稿标题。
- **段落级事实保护与局部失败回退**：每个任务修订后逐段比对 Fact Ledger；数字、单位、比较对象、
  结论扩大、来源限定丢失、否定语义变化、删除关键事实、新增无依据数字均会触发该段落回退，其余成功
  修改保留；任务调用失败或丢失章节标题只拒绝该任务并继续后续任务，不允许一次局部失败回退整篇。
- **前端**：`RunDetailPage` 的 `StageRunDetail` 增加分章节写作摘要（写作目标/读者/核心观点/证据 ID/
  字数预算/前后章关系/Fact Ledger）和 7 个编辑任务的修改范围、原因、回退违规原因展示。
- **测试**：`tests/test_drafting_revision_rewrite.py`（6 项）覆盖分章节 Prompt 变量与调用次数、
  Fact Ledger 结构、六类事实信号变化、段落级局部回退、任务失败保留其他修改、标题优化生效；
  后端合计 `414 passed`，前端 `90 passed`，`tsc`/`build` 通过。

---

## 10. Article Quality Engine 与 Publishing Gate 重构

- **四层质量模型**（`mediaflow/quality/` + `generation/schemas.py`）：
  - `FactualQualityReport`：数字/单位错误、事实与证据匹配、官方声明是否写成独立实测、无依据推断、内部 fact/evidence ID 泄漏；
  - `EditorialQualityReport`：文章目标、选题角度、读者价值、核心观点、无意义重复、审稿报告口吻；
  - `StructuralQualityReport`：标题层级、表格语法、扩展块闭合、Markdown 可渲染、空章节/空白、段落长度、图片位置、引用格式；
  - `PlatformQualityReport`：微信公众号阅读习惯、移动端体验、标题/开头吸引力、章节结构、结尾价值或行动建议。
- **规则引擎与模型分工**：
  - 确定性规则（`quality/deterministic.py`）负责 fact ID 泄漏、数字/单位、空白内容、Markdown/标题层级、表格语法、扩展块闭合、图片位置、引用格式；不调用模型；
  - 模型只负责 `gen_factual_validation` 的事实语义、`gen_editorial_quality` 的编辑质量、`gen_platform_quality` 的平台阅读体验；Prompt 明确禁止模型重复检查正则/AST 可判定问题；
  - `structural_validation` 阶段 trace.calls 恒为空；编辑/平台审查不接收事实/结构语法判定任务。
- **问题与修订任务**（`quality/engine.py`）：
  - 每条 `QualityIssue` 强制包含 `issue_id / category / location / severity / message / fix_suggestion / revision_status / revision_task_id`；
  - 审查后按类别与动作生成 `QualityFixTask`（移除内部 ID、修正事实口径、删除重复/审稿口吻、平台阅读优化、人工核验/结构修复），不再只输出问题清单；
  - 事实/编辑/平台修复通过 `gen_quality_fix` 执行，保持 Fact Ledger 事实保护并记录 `applied/failed/manual_required`；内部 fact/evidence ID 由确定性任务直接清理；结构破坏不允许模型做正则式“修复”，保留 BLOCKED 并给出修复建议与人工任务。
- **独立 Publishing Gate**（`QualityReport.status` = `PASSED / WARNING / BLOCKED`）：
  - `BLOCKED`：事实错误、内部 ID 泄漏、表格/扩展块/Markdown 结构破坏等不可确认绕过；
  - `WARNING`：只有编辑/平台风格问题，需用户 `options.confirm_quality=true` 人工确认；
  - `PASSED`：无未解决问题；
  - 发布预览/发布中心读取生成任务的 QualityReport，并按文章内容哈希判断 `valid/stale/missing`；Run 状态与质量门禁分离（Run 可 `SUCCEEDED` 而门禁 `BLOCKED`）。
- **固定 OpenIDEA 回归文章**：`tests/fixtures/openidea_quality_regression.json` + `tests/test_quality_engine_publishing.py`，断言无内部 fact ID、无错误表格、无未闭合扩展块、无错误数字、无审稿备注，四层均 PASSED；并覆盖官方声明不得写成独立实测、数字/单位错误、问题修复任务状态、BLOCKED 与 Run SUCCEEDED 分离、WARNING 人工确认。
- **前端**：`RunDetailPage` 校验报告标签展示四层质量状态、逐条 Issue 的类别/定位/修复建议/修订状态，以及质量修复任务列表。
- **测试**：后端 `422 passed`（原 414 + 8 项质量引擎/门禁验收），前端 `90 passed`，`tsc`/`build` 通过。

---

## 11. AI Run Trace、证据追踪、Run 对比与 A/B 实验

- **Stage Trace（`generation/observability.py`）**：
  - `GET /api/v1/generation/jobs/{id}/trace`（`get_job` 同时内嵌 `trace/evidence_trace/diagnostics`）返回 13 阶段时间线，每个阶段包含每次尝试（`attempts`）、状态、开始/结束时间、耗时、模型、Prompt key/版本/hash、输入/输出 tokens、输入快照、输出、失败码/原因与调用列表；
  - `trace.calls` 汇总每次模型调用：Prompt 版本、模板来源、实际渲染 Prompt、变量快照、模型、模型参数、tokens、耗时、原始输出与错误；
  - 模型/参数覆盖：`TaskConfig` 支持 `model / model_parameters / prompt_overrides`，运行时按 job 配置覆盖 Provider 模型、temperature/max_tokens/disable_thinking 与指定 Prompt 内容，并完整记录到 stage_run/trace。
- **证据反向追踪**：
  - `GET /api/v1/generation/jobs/{id}/evidence-trace` 从最终文章/Fact Ledger/EvidenceStore 反查事实与 Evidence：来源文件、URL、Git commit、行号、证据类型、核验状态、是否官方声明、是否源码验证、是否人工确认、被哪些事实/章节/阶段引用、是否进入最终文章；
  - 输出 `stage_coverage`、`lost_source_evidence`（含 `last_seen_stage` 与 `dropped_at_stage`）与 `missing_evidence_ids`，可直接定位源码在哪一阶段丢失。
- **Run 质量对比**：
  - `GET /api/v1/generation/compare?left_id=&right_id=` 返回两个 Run 的标题、文章长度、章节结构、段落长度、读者价值、事实准确度、风格符合度、重复率、引用完整性、图片使用情况 10 项指标，以及配置差异、相同 Source 判定与正文逐段 Diff（equal/replace/insert/delete + 相似度）；
  - 对比完全确定性计算，不调用模型；前端 `RunComparePage`（`/studio/compare`）提供指标表、配置差异和高亮逐段 Diff。
- **A/B 实验**：
  - 新表 `generation_experiments`（迁移 `0028_generation_observability`）；`ExperimentService` + `/api/v1/generation/experiments` API 固定 `Source / Model / Model Parameters / Article Type / Platform / Author Profile`，只改变 `variable` 并一次创建 A/B 两个独立 Run（若 Base 为已有 `article_id`，先固化为手动素材快照，避免两个 Run 写回同一篇文章）；
  - 支持变量：`article_type / platform / model / model_parameters / angle_prompt（Prompt 版本或内容）/ author_profile / custom_instruction`；`fixed_fields` 返回固定配置快照，`arms` 关联两个 Run 的状态、质量状态、标题与字数；
  - 前端 `ExperimentsPage`（`/studio/experiments`）提供固定配置、唯一变量与 A/B 取值表单，实验记录可一键进入两个 Run Trace 或直接进行 Run 对比。
- **验收定位**：`diagnostics` 汇总阶段失败（含重试次数与错误）、修订任务引入的 Markdown 结构问题（`EditTaskResult.before_hash/after_hash/introduced_structural_issues`）、质量门禁问题及关联 Prompt 调用、源码证据丢失阶段；Run 详情页新增「执行时间线」「证据追踪」标签，校验页保留四层质量与阻断原因。
- **测试**：`tests/test_observability_compare_experiments.py` 覆盖 Stage Trace 全字段与重试、证据追踪与人工确认/源码验证、丢失源码定位、修订破坏 Markdown 诊断、10 项 Run 对比指标与逐段 Diff、A/B 固定 Base/参数/模型/Prompt 版本变量与校验；前端 `tests/observabilityCompare.test.tsx` 覆盖 Run 详情 Trace/证据 UI、Run 对比与 A/B 实验界面。后端 `432 passed`，前端 `93 passed`，`tsc`/`build` 通过。


## 12. 标题生成引擎（TitleSet / 两阶段标题生成）

标题不再依附于 `ArticleOutline.title` 或 `FinalArticle.title` 单值字段，而是独立的领域产物：

- `TitleCandidate`：id、title、category、formula、explanation、score、score_breakdown（7 维模型辅助评分）、target_audience、evidence_ids、risk_flags、source_stage；
- `TitleSet`：candidates、recommended_candidate_id、selected_candidate_id、generation_model、prompt_version、generation_status、instruction；
- 支持的标题类型：`number_contrast` / `pain_point` / `strong_opinion` / `curiosity` / `project_value` / `experience` / `comparison`；
- 评分为模型辅助判断，界面明确声明不代表真实点击率预测。

生成 Pipeline 新增两个独立 Stage（共 15 阶段，均有独立 `stage_runs` 与 Stage Trace）：

1. `title_planning`（`gen_title_planning.j2`）：在 Outline 后基于 AnglePlan、EditorialBrief、ArticleOutline、EvidenceStore 生成 6-8 个不同方向标题候选，只存 `title_plan_set`，不预选最终标题；`ArticleOutline` 保留 `working_title`。
2. `title_finalization`（`gen_title_finalization.j2`）：在正文与质量检查完成后，对照最终正文逐个校验：删除正文不一致、无证据数字、内部 ID、未验证实测声明或严重夸大/重复候选；补充候选并重新推荐排序，最终以 `title_set` 独立存储。`FinalArticle` 保存选定标题与 `title_candidate_id`，`PublicationPackage` 保存发布标题。

领域引擎 `generation/titles.py` 负责确定性校验：数字必须同时出现在最终正文与关联 Evidence 中（模型漏填时按证据内容确定性补齐，无证据则删除）；标题间相似度去重与差异度重算；7 维评分归一化；风险标记包括 `unsupported_number`、`body_mismatch`、`unverified_claim`、`marketing_hype`、`overclaim` 等。

API：

- `GET /api/v1/generation/titles/meta`：标题类型与评分维度元数据；
- `GET /api/v1/generation/jobs/{job_id}/titles`：返回 `title_set` 与 `title_plan_set`；
- `POST /api/v1/generation/jobs/{job_id}/titles/regenerate`：以当前终稿为基准重新生成标题，追加独立 `title_finalization` 阶段记录与 Trace；
- `POST /api/v1/generation/jobs/{job_id}/titles/select`（别名 `select-title`）：选择或编辑候选标题，校验后同步 `TitleSet`、`FinalArticle`、`PublicationPackage`、文章标题与新版本（`source=title`）；
- `POST /api/v1/articles/{article_id}/titles`：编辑器内重新生成，统一返回 `TitleSet` 并走同一标题引擎。

前端：

- `RunDetailPage` 终稿区直接展示 `TitleCandidatesPanel`，Run 完成后无需再次调用独立接口即可查看 6-8 个候选；
- `TitleCandidatesPanel` 复用统一 `TitleSet` 领域模型，展示标题类型、推荐理由、7 维评分、Evidence ID、风险标记、当前标题对比；支持输入偏好重新生成、编辑标题、选择最终标题；
- 编辑器内标题候选面板仍可用，但调用统一标题引擎并写入文章版本。
