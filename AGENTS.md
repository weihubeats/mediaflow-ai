# AGENTS.md — MediaFlow AI

个人本地优先的自媒体内容工具：FastAPI + SQLAlchemy 2 (async) + SQLite（WAL/FTS5）
后端、React 18 + Vite + Tailwind 4 前端。V1.0 仅 macOS 本地运行。

## 常用命令

```bash
scripts/start.sh | stop.sh | restart.sh | status.sh
scripts/restart.sh --force            # 一键重启后端 + 强制重建前端（调试推荐）
scripts/build_frontend.sh [--force]   # 仅重建 frontend/dist（start/restart 在源码比产物新时也会自动重建）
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

## 通用文章生成规范（最高优先级，禁止指定项目编码）

MediaFlow AI 是**通用**的自媒体文章生成工具，不是为任何一个具体项目/仓库定制的生成器。
所有生产代码（Python、`.j2` Prompt、前端、规则表、词表、证据排序、质量门禁、解析正则）
**禁止出现按具体项目编写的逻辑或预期**：

- **禁止写死具体项目名、产品名、公司名、仓库 slug、特定文件路径、特定口号或特定项目的示例句**
  （包括用于「正例/反例」的 Prompt 示例、定位校验期望词、证据排序加分/扣分正则、术语白名单）。
- **禁止在校验里要求文章必须出现某个语言/框架/工具/基准名**：对象名、定位关键术语、
  命令、数字、证据引用一律从当次任务的 `task_config` / `EvidenceStore` /
  `Source.document.metadata` / `project_positioning` **动态派生**，并只做通用契约校验
  （点名文章对象、不否认素材自带的基准入口、4-7 个 H2、来源限定次数、数字可核对等）。
- **允许保留的静态词表仅限跨项目通用技术名词**：编程语言、协议、平台、文件格式、
  通用技术缩写（如 `API`/`CLI`/`README`）。具体产品名、竞品名与项目专属词必须走
  `generation/tech_terms.py` 的 `collect_terms_from_texts` 动态收集。
- **通用化判据**：规则对任意题材（工具、库、协议、产品、概念、资讯）都成立；
  把测试 fixture 换成另一个完全不同领域的项目时，无需改动任何生产代码也应得到同等质量的输出。
- **测试可以用具体项目名做 fixture**，但断言只能验证通用行为与动态派生结果，
  不得要求生产代码内置识别某个具体项目；`tests/test_generic_generation.py` 负责
  扫描生产 Prompt 与代码中的具体项目名硬编码回归。
- 字数由用户策略决定（`generation/word_policy.py` 默认自由写作），**不得把字数纳入
  通用形态硬阈值**；硬阈值只针对结构与来源限定这类跨项目契约。
- **门禁必须基于终稿文本判定**：`final_quality_gate` 内先执行与 `publishing` 相同的
  `_normalize_quick_take` 确定性收口，否则门禁会对已被后续阶段修正的文本作出过期
  `BLOCKED`；来源表达自然化在来源限定受限形态下必须 `allow_inserts=False`，只删减
  机械重复，禁止向假设场景/判断段落注入「按项目 README 的说法」这类前缀。
- **改研究/证据选择器前先确认调用链**：管线实际调用 `research/engine.py` 的
  `select_research_modules`（与 `sources/github/research.py` 的同名函数不同），
  核心源码目录保底与源码证据保底必须落在真实生效的函数和 `gen_quick_take_rewrite`
  的证据视野里，否则文章只会转述 README。

## 前端约定

- `@/*` 指向 `src/*`，新增目录无需改配置（alias 已在 vite.config.ts）。
- API 调用一律走 `lib/api.ts` 的类型化函数；新增端点先补 `lib/types.ts`。
- 整篇重新生产入口在 `RunDetailPage`：非运行中显示"重新生产"按钮 → Dialog 可改
  `instruction`/`target_words`、显示设置里的当前模型（引导去设置换模型）→ 调
  `api.regenerateRun(id, body)` 成功后跳转新 run；与 `resumeRun`（断点续跑）、
  `regenerateSection`（单章）语义不同，勿混用。
- 轮询任务用 `api.waitTask(id)`（自带终态判断与 onTick 进度回调）。
- UI 基元在 `components/ui/`（Button/Input/Card/Dialog），不要引第三方组件库。
- Markdown 渲染必须过 `MarkdownPreview`（DOMPurify 消毒），不要直接 dangerouslySetInnerHTML。
- 测试跑 `npm run test`（vitest + jsdom），类型检查 `npx tsc -b`，两者都要绿。
- **实时预览防抖与请求取消**：`useRenderPreview` 默认防抖 400ms（`debounceMs` 可配），正文/标题/平台/主题/
  作者品牌/图片映射统一快照防抖；列表/详情等普通接口无需防抖，发布预览（`PublishPage`）保持立即请求。
  所有预览请求必须把 TanStack Query 的 `signal` 透传到 `api.renderPreview(body, { signal })` /
  `api.previewPublish(body, { signal })`，禁止只 `() => api.xxx(body)` 丢弃 signal（否则卸载/切换不会中止后端）。
- **预览 Query Key 禁止包含完整正文**：用 `renderPreviewQueryKey` 的定长指纹（平台/主题/标题/正文/作者品牌/
  图片映射指纹），`gcTime=30s`、上限 `RENDER_PREVIEW_MAX_CACHE_ENTRIES=12` 由 `pruneRenderPreviewCache` 回收；
  平台/主题/作者品牌不同必须产生不同 Key，不得错误复用。
- **发布中心复制 HTML 前必须校验版本**：`/api/v1/publish/preview` 返回 `article_version_no` / `article_updated_at`；
  复制前先 `/article/{id}` 取最新版本，版本不一致或预览仍在请求时 `refetch` 预览，仍不一致要阻止复制并提示，
  绝不把旧版本 HTML 写入剪贴板（缓存命中也必须通过版本核对才可直接复制）。

## 验收红线

改动后端核心（任务系统/存储/FTS/备份）或前端页面后，至少跑：
`backend pytest` + `frontend npm run test && npm run build`，并用
`MEDIAFLOW_DATA_HOME=/tmp/mf-e2e scripts/restart.sh` 在干净数据目录走一遍
「建文章 → 下载图 → 存版本 → AI 生成 → 热点采集 → 重启 → 数据完整」。

## 多来源采集（sources/，Prompt 01）

- **Provider 分治**：一种来源一个 Provider（GitHub/Blog/Twitter/Generic/Manual），
  统一输出 `SourceDocument`；禁止把解析逻辑塞进巨型函数；
- **外部抓取 URL 校验**：所有外部 HTTP 必须走 `SafeHttpClient`
  （协议/字面量主机名与 IP/重定向逐跳校验/大小上限/identity 编码防中间代理解压错乱）。
  域名解析后的 IP 校验与 DNS rebinding 复查已按本地代理 fake-ip 兼容需求禁用；
  本地回环字面量仍默认禁止；测试的回环服务经 `SafeHttpClient.allow_private_default`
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

## README 章节语义与素材过滤（sources/github，Prompt 04）

- **解析单一来源**：`sources/github/markdown_sections.py` 的 `parse_markdown_sections` 统一解析
  README：多级标题/段落/图片(含 HTML)/链接/表格/列表/代码块/未闭合代码块/无标题 README；
  代码块与 HTML 注释内的 `##` 等标记绝不识别为标题，媒体也不从其中抽取。
  `MarkdownSection` 带 `start_line/end_line/raw_content/images/links/parent_section`，
  以及规则分类结果 `content_role/relevance/exclusion_reason`；前后端按 `key` 引用章节，不用 heading 文本。
- **规则优先、AI 只辅助**：14 种 `ContentRole`（PROJECT_OVERVIEW/FEATURE/ARCHITECTURE/
  PERFORMANCE/INSTALLATION/DEMO/SCREENSHOT/DOCUMENTATION/COMMUNITY/SPONSOR/PROMOTION/
  BADGE/AUTHOR_NOTICE/UNKNOWN）由 heading + 正文 + URL/alt 信号规则判定；
  AI 提示只能微调非排除角色，SPONSOR/PROMOTION 等排除角色必须规则命中，禁止 AI 单独决定过滤事实。
- **原始素材零删除**：Provider 把章节解析结果写进 `Source.document.metadata.readme_sections`，
  原 README 全文仍在 `document.content`/`document.markdown_content`；用户端一律可见。
- **写作视图分层**：`sources/material_view.py` 的 `ArticleMaterialView` 按策略构建
  （技术解读默认排除 SPONSOR/PROMOTION，商业模式/融资/赞助生态包含），`understand`/`outline`/
  写作阶段只看筛选后的 `ctx.material["material_view"]`（`to_prompt_text`），
  `fact_extraction` 事实核查仍可访问完整原文；事实进入写作前按章节 key 再过滤一次，防止推广事实回流。
- **恢复与追溯**：`excluded_content`/`excluded_images` 带 reason/role/章节；手动覆盖用
  `overrides=[{"section_key":..., "included": true|false, "content_role": ...}]`，
  通过 `GET/PUT /api/v1/sources/{id}/sections` 读写偏好（存 Source.metadata 的
  `material_filter_preferences`），前端 `components/source/SourceSectionsPanel.tsx` 展示与编辑。
  新增分类规则或字段必须同步 material_view 的 `to_dict/from_dict` 与前端类型。

## GitHub 源码研究与独立技术发现（`sources/github/research.py` + `pipeline/research.py`）

- **确定性源码研究先行**：`build_repository_research` 从采样源码确定性提取 7 个研究维度
  （项目定位和功能 / 技术栈和系统架构 / 核心模块实现 / 关键技术设计 / 性能和测试数据 /
  插件与扩展机制 / 项目成熟度和已知限制）、模块/符号/导入/调用链/路由/Hooks/设计信号/
  测试与 Benchmark 线索，并读取 README 声称逐条做保守核验：`source_verified`（命中相关实现行）、
  `test_verified`（测试/基准中命中数字）、`partial_source_evidence`（仅相关痕迹）、
  `readme_only`（无实现证据或含源码不存在的限定能力如分布式/持久化/高可用）。限制：只做检索与
  结构判断，不做语义推断；没有源码内容时直接跳过，不伪造分析。
- **动态模块选择**：`select_research_modules` 按文章选题/README 中英概念别名与路径、符号、
  关键词重叠排序，只把相关模块（默认最多 5 个）的行号摘录送入研究 Prompt；不要求每篇文章
  分析全部文件。中文选题与英文标识符通过 `_CONCEPT_ALIASES`/`_QUALIFIER_ALIASES` 做最小映射。
- **独立研究阶段 `source_research`**：在 `understand` 之后、`fact_extraction` 之前，先渲染
  `source_research.j2` 的 7 类研究任务（问题、为什么重要、所需证据、候选模块），要求模型先逐一
  回答 task 再生成发现；无 GitHub 分析或采样源码时 `skipped` 并写未知提示，不调模型。
- **证据硬校验**：`validate_research_output` 要求 `source_implementation`/`test_result` 的每个
  evidence 路径必须存在于采样列表、摘录必须是该文件真实逐字内容且行号可自动校正；README/
  非源码路径、伪造路径/摘录、回答中证据找不到的数字都会拒绝并降级为 `unknown`；
  发现必须带合法源码证据与 `why_it_matters`，复述 README（二元组相似度 >0.78）会被丢弃。
  模型回答 `category` 固定区分 `source_implementation / test_result / author_inference /
  readme_claim / unknown`；README 声称只能作为待验证假设，不能作为 `test_result`。
- **研究结果进入写作链路**：`build_research_facts` 只把源码/测试回答与源码发现转成带真实
  `source_file_path/source_line_start/source_excerpt` 的 `SOURCE_CODE` 事实（`fact_evidence_source=
  source_research`；作者推断/README 声称永不转事实），追加到 `fact_extraction` 并同样经
  `verify_facts` 核验；`render_research_findings` 生成精简的「源码研究发现/README 声称但源码
  无法验证/仅部分证据/当前未知/已选模块」注入 angle/editorial/outline/outline_review/writing
  条件块，非 GitHub 或空报告时块渲染为空，不改变既有 Prompt 长度。
- **Prompt JSON 中文可读**：`PromptManager` 的 `tojson` 使用 `ensure_ascii=False`，避免中文任务
  与源码证据被转成 `\uXXXX` 拉长 Prompt；修改后仍需 PUT `/api/v1/prompts/{key}` 同步 DB。
- **测试**：`tests/test_source_research.py` 覆盖 7 维报告、README 声称核验、动态模块选择、
  伪造证据/README 当源码证据拒绝、作者推断不入事实，以及管线级「研究先回答→源码事实→
  写作 Prompt 注入→最终文章包含真实源码路径/函数发现」。

## 独立 Editorial Quality Review（`pipeline/editorial_quality.py`）

- **与事实审查分离**：`build_editorial_quality_review` 是独立于 `technical_review`/Claim 事实审查的
  编辑质量审查，确定性输出 `chapter_repetition_degree`、`information_increment` 评分、
  `argumentation`、`ai_template_expressions`、`completeness`、`required_revisions` /
  `must_fix_paragraphs`，并标记 `independent_from_fact_review=true`。
- **重复与呼应**：跨章节句子相似度聚类检测无意义重复/同一结论反复解释/主题重复；带明确回指
  （如前文所述/上一节/第 X 节）且后文提供新数字、源码细节或新分析时归入 `reasonable_callbacks`，
  不计入无意义重复与重复度。
- **信息增量**：逐章统计新事实、新数字/源码标识符、源码发现、技术分析与独立判断，给出每章
  0-100 分；没有新增事实/源码发现/分析/判断或只是改写复述的章节进入 `low_increment_sections`。
- **论证/完整性/模板**：检测结论缺论据、相关性直接写成因果、无证据因果、推测写成确定事实、
  前后未解决矛盾；检测未完成句子、未闭合代码围栏/`:::`/加粗/行内代码/括号、错误链接、
  参考来源无法对应正文；检测重复章节开头/转折/总结模板、每章机械总结结构与无信息量过渡句。
- **编辑修订与阶段集成**：`editorial_quality_review` 位于 `quality_review → quality_revise` 之间
  （本地确定性阶段，已注册 STAGE_SEQUENCE/LABELS/FUNCTIONS/LOCAL_STAGE_KEYS 与前端
  `RunPipelineSidebar`）。`quality_revise` 只消费 `must_fix` 编辑质量项，并与模型质量问题一起
  进入 Prompt；`quality_revise.j2` 明确要求优先合并重复/删除无效段落/补充真正缺失信息、
  禁止只做同义词替换、不得为降低 AI 痕迹破坏技术准确性（修改后须同步 DB）。
  `final_validation` 会再次确定性复核并输出 `checks.editorial_quality` 与完整
  `editorial_quality_report`；`quality/deterministic.py` 的质量评估报告也附带独立
  `editorial_quality` 字段与指标。
- **测试**：`tests/test_editorial_quality.py` 覆盖多章节重复观点与合理呼应、低信息增量、
  无证据推断/因果/矛盾、未完成结尾/未闭合 Markdown/错误链接/参考来源失配、AI 模板化表达、
  必须修改段落与管线级独立审查/修订 Prompt 注入。

## 动态叙述类型、作者风格决策与整体阅读编辑（pipeline/narrative.py）

- **六种叙述类型**：`project_intro`（技术项目介绍）、`github_deep_dive`（GitHub 开源项目深度分析）、
  `technical_explainer`（技术原理解释）、`product_comparison`（产品和竞品对比）、
  `industry_trend`（行业趋势分析）、`personal_opinion`（个人观点文章）；`resolve_narrative_type` 支持
  article_type、历史类型（`tech_analysis`/`deep_review`/`news_brief`/`tutorial`/`opinion` 等）、
  用户要求关键词、GitHub 素材与 mode 推断。`create_run` 固化 `config_snapshot["narrative_type"]`，
  runner 传入 `GenerationContext.narrative_type`，`generate/regenerate/resume` 保持同步。
- **不再强制固定章节结构**：`build_narrative_plan` / `render_narrative_guidance` 为每种类型提供不同的
  读者目标、叙述流向、开头/结尾策略、论证方式、观点规则、技术关注点与章节可选动作；显式标记
  `fixed_section_template=False`，不要求每章使用「开头 → 论证 → opinion 总结」。angle/editorial_brief/
  outline/writing/quality_review/quality_revise 均注入叙述指引；`editorial_brief.j2`、`outline.j2`、
  `article.j2`、`technical.j2` 与各阶段同步修改后必须 PUT `/api/v1/prompts/{key}`。
- **作者风格影响生成决策**：`AUTHOR_BRAND_DEFAULTS` 新增 `topic_angle_preference / technical_focus /
  opinion_formation / organization_style`（同步前端 `types.ts`/`authorBrand.ts`/品牌面板），
  `WritingContext.render` 输出「作者风格决策」块，明确影响选题角度、关注技术细节、观点形成方式、
  事实与观点组织、开头结尾；`render` 增加 `narrative_type` 并允许论文类型差异，不把一种模板套所有文章。
  作者风格字段仍只在已配置时输出，faithful 模式不注入身份/风格决策。
- **稳定表达习惯**：`style/expression_habits.py` 的 `extract_stable_expression_habits` 从至少两篇历史终稿
  归纳开头/结尾/句段节奏/第一人称/判断与限定/证据密度/小标题等抽象模式；`CorpusService.stable_expression_habits`
  经平台/文章类型过滤后接入 `StyleContextBuilder`（`include_corpus` 时），`StyleContext.render` 追加
  「稳定表达习惯」块并明确禁止照抄原句；单篇终稿不输出稳定习惯。
- **整体阅读与编辑**：`pipeline/whole_article.py` 的 `build_whole_article_review` 在生成完成后做跨章节检查
  （模板化开头、章节承接、篇幅失衡、叙述类型特征、作者独立观点）；`pipeline/author_voice.py` 的
  `analyze_author_voice` 保留作者观点检测，同时标记「绝对化无证据观点包装成事实」。
  `quality_review` Prompt 注入整体阅读报告并给出整体编辑项；`quality_revise` 接收 whole must_edit 与
  `whole_article_guidance`，要求先通读全文再修订；`final_validation` 输出 `checks.narrative`、
  `checks.whole_article`、`checks.author_voice` 与 `whole_article_report / author_voice` 字段。
- **DeAI 技术内容保护**：`pipeline/deai_guard.py` 的 `check_deai_preservation` 在 `compare_snapshots`
  之外保护关键论证句、数字/版本/URL/命令/代码/行内代码、:::opinion 作者观点块与长度骤降；
  `stage_deai` 每块改写被拦截时回退原文并写 warning，全文残差检查失败回退去 AI 味前原文；
  `deai.j2`/`deai_rewrite.j2` 明确禁止为去 AI 味删除技术细节、数据、代码、关键论证或作者观点。
- **回归测试**：`tests/test_narrative_author_style.py` 覆盖六种类型解析/差异、章节策略可选、作者风格
  决策渲染与类型差异、稳定表达习惯（单篇为空/不复制原句）、DeAI 删除拦截、整体阅读/观点边界，
  以及同一素材用 `project_intro`/`github_deep_dive`/`personal_opinion` 生成三篇在结构、内容和表达上真实
  不同的文章；`MockProvider` 同步按叙述类型生成不同大纲与正文，保持离线全链路可跑。

## 文章类型与结构化写作风格系统（article_types / style_inheritance）

- **类型注册表唯一来源**：`pipeline/article_types.py` 定义 6 主类型（`project_recommendation / tutorial / deep_analysis / hot_take / opinion_commentary / product_experience`）+ 2 扩展类型（`technical_explainer / product_comparison`），每个类型含展示名/目标读者/写作目的/技术深度/章节角色词表/大纲组织建议/质量检查清单/写作模板路由（`writing_template_for_type`：推荐与体验→`article_recommend`，教程→`article_tutorial`，深度分析→`technical`，其余→`article`）。`GET /api/v1/article-types` 返回目录（key/label/description/section_roles/writing_template/is_primary 等）。
- **新增三阶段（共 20 阶段）**：`article_type_selection`（`understand` 之后；显式已知类型零模型调用 `source=explicit`，auto 走一次轻量模型判断 `article_type_select.j2`，非法输出回退 `infer_article_type` 并标记 `fallback`）、`targeted_research`（`outline_review` 之后，按章节定向检索证据包注入写作）、`style_polish`（`article_assembly` 之后；faithful / `auto_style_polish=false` / 无有效风格时跳过；剥离品牌块→分块润色→保真守卫→Emoji 确定性归一→装回品牌）。`style_polish` 生效后下游审查/修订统一读取 `_assembled_content(ctx)`。
- **类型驱动 Prompt/审查**：类型指引（`render_article_type_guidance`，含 `【文章类型】中文名（key）` 供 Mock 路由）、作者表达基线（`render_style_guidance`）、质量清单（`review_checklist_for`）、章节角色词表注入 outline/writing/quality/deai/titles/paragraph_assist 等模板；`validate_outline`/`merge_similar_outline_sections`/`build_section_research_plan`/`analyze_outline_quality`/`validate_editorial_brief`/`brief_quality_checks`/`build_editorial_quality_review`/`build_whole_article_review` 全部透传 `article_type`，章节可带 `section_role_type`（类型角色）。`final_validation.checks.article_type` 与 `checks.style` 输出类型内容检查与结构化风格指标（段落/Emoji/问句小标题/口语/源码路径/钩子开头/收尾判断），只提示不阻断。
- **结构化风格 9 字段**：`colloquial_level / paragraph_length_preference / emoji_level / heading_style / metaphor_tendency / rhetorical_question_tendency / opinion_strength / technical_simplification / title_style_preference`（`STYLE_FIELDS`）。继承优先级：单篇显式 > 作者全局/平台/类型显式 > 类型默认基线（`branding/style_inheritance.py: resolve_effective_style`）；faithful 不强制类型基线。`create_run` 将 `article_type_source / article_type_profile / article_type_plan / effective_style` 固化进 `config_snapshot`，auto 类型在 `article_type_selection` 完成后回写，`_refresh_brand_snapshot` 刷新品牌快照时同步刷新。`config_snapshot.article_type` 为空的旧 run 读取时回退自动判断，不破坏历史数据。
- **Prompt 渲染并发安全**：`PromptManager._ensure_seeded` 容忍多 run 并发首次渲染同一模板时的 `prompt_templates.key` 唯一约束冲突（另一事务已写入基线即成功）；`render()` 保留 variables 中已有的 `style_rules`/`style_context`，不被默认空串覆盖。
- **前端同步**：`types.ts` 增 `ArticleTypeCatalog`/`ArticleTypePlan`/`EffectiveStyleSnapshot` 等类型（`AuthorBrandSettings.heading_style` 沿用旧自由文本字段，避免重复声明）；`api.articleTypeCatalog()`；`AuthorBrandingPanel` 增 9 项结构化风格下拉与覆盖层级 select（首项「未设置（沿用类型默认基线）」/「不覆盖（继承上层）」，历史自定义值原样保留）；`StudioPage` 默认 `project_recommendation`、阶段文案 20；`RunDetailPage` 重产弹窗新增文章类型下拉（默认沿用当前类型，可选「自动判断类型」）；`RunPipelineSidebar` 20 阶段标签。
- **测试**：`tests/test_article_type_style_pipeline.py`（9 项：20 阶段顺序、目录 API、模板路由与别名归一、显式类型零模型调用与模板/角色/最终校验、auto 模型选择、非法输出回退、同素材双类型差异、style_polish 执行/faithful 跳过、regenerate_run 类型覆盖/沿用）；`tests/test_article_types.py`、`tests/test_style_compare.py`、`tests/test_editorial_quality.py` 同步。MockProvider 的 `_outline` 按类型输出 `section_role`（类型角色），`_article_type_select` 依据指令/摘要/素材摘录判断（教程/安装步骤→tutorial、源码→deep_analysis、其余→project_recommendation）。

## 图片语义分类与智能配图（Prompt 05）

- **分类单一来源**：`sources/github/images.py` 的 `ImageRole` + `classify_image_role` 规则优先判定
  12 种角色；证据优先级为章节角色 → 徽章/头像域名 → alt/caption → 章节正文 → 路径弱信号。
  文件名绝不单独决定用途；解析正文时必须剔除 URL 再匹配关键词（`https` 含 `tps` 会误命中性能）。
- **元数据与准入**：`pipeline/image_semantics.py` 的 `ImageMeta` 是唯一结构化图片模型
  （image_id/source_url/local_asset_url/source_section/source_line/alt/caption/image_role/
  content_role/relevance_score/confidence/exclusion_reason/width/height/mime_type）。
  技术解读默认排除 SPONSOR/PROMOTION/BADGE/AVATAR，LOGO/UNKNOWN 不自动插入；
  商业模式/赞助生态策略可放宽 SPONSOR/PROMOTION；用户覆盖用 `image_preferences.images`，
  `enabled=true` 可在单篇文章恢复被排除图片（来源级默认 + run 级逐字段覆盖）。
- **语义匹配**：`pipeline/images.py` 的 `match_images_to_sections` 取代均摊算法，按
  alt/caption/来源章节/文件名（弱信号）/类型 与大纲标题+章节正文做中文 2-gram + 英文词匹配，
  角色与章节用途一致时加权；输出 image_id/target_section_id/relevance_score/placement_reason/position。
  低于阈值或没有合适章节就不插图。`inject_semantic_images` 保证一张图全篇一次、每章最多一张、
  图片不与图片直接相邻、前后有正文、alt 有实际描述（仓库名不能当通用 alt）；上限 6 张。
- **本地化元数据不可丢**：`runner._localize_source_images` 下载/复用 Asset 时把
  width/height/mime_type/local_asset_url 附到 ref；已有 Asset 复用同样带出，不能只回传 URL。
  AssetService 路径格式 `images/YYYY/MM/<uuid>.<ext>`、StorageProvider 与取消/预算语义不变。
- **前端/API**：`GET/PUT /api/v1/sources/{id}/sections[/preferences]` 返回并保存 image_metadata
  与 image_preferences；`SourceImagesPanel.tsx` 展示预览、角色、来源章节、准入原因、推荐章节、
  手动启用/禁用与插入位置。新角色/字段必须同步 ImageMeta.to_dict/from_dict 与前端类型。

## 结构化文章排版块（:::callout / opinion / info / warning / takeaway）

- **语法与解析单一来源**：`publishers/formatting.py` 的 `parse_markdown` 解析 `:::` 围栏块
  （`Block(kind="block", variant=...)`）；前端 `lib/blocks.ts` 的 `splitMarkdownBlocks` 与其同构。
  块类型只接受白名单五种，`callout` 的 `type` 缺失/非法、未知块名 → 降级为普通内容并写 warning；
  未闭合块按普通文本保留、绝不吞掉后续标题/列表；代码围栏内的 `:::` 不算边界；支持嵌套计数。
- **渲染**：`themes.block_style(theme_key, variant)` 生成主题+变体样式（5 主题 × 5 变体），
  `block_doc_css` 给通用文档独立 `<style>`，`wp_block_css` 给 WordPress 预览；
  公众号/知乎输出内联 style 的 `<section data-mf-block=...>`，WordPress/通用输出语义化
  `<aside class="mf-block mf-block-*" role="note">`，X/小红书纯文本降级为 `【重点提示】` 标签 + 内容。
- **安全**：`inline_html` 拒绝 `javascript:`/`data:`/`file:` 等危险协议链接与图片；块内 HTML 一律转义，
  只有 `article.j2`/`technical.j2` 可要求 AI 使用块（最多 2-4 处），`deai.j2`/`faithful.j2` 强制保留块标记原样。
- 改 `.j2` 后仍要 PUT `/api/v1/prompts/{key}` 同步 DB 覆盖层。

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
- **整篇重新生产**（`PipelineService.regenerate_run` / `POST /pipeline/runs/{id}/regenerate`）：
  与"恢复/单章重生成"（原地改 run、只跑部分阶段）不同，重新生产是**新建 run** 从
  source_analysis 全链路重跑：读原 run 的 config_snapshot/extra 提取素材（source_ids /
  manual_text / article_id）与开关，允许覆盖 `instruction`/`target_words`/`article_type`
  （不传 `article_type` 沿用上次类型；传空串则重新自动判断）；复用原
  `article_id` → `persist_ai_result` 更新同一篇文章并存新版本（可对比/回退），原 run
  只读不改并在 `extra.regenerations` 记录派生 run。**模型取当前 AI 设置**（用户先在
  设置里换模型再重产即生效），不沿用旧快照；父 run 运行中（RUNNING）禁止重产。
- **反编造过滤**（validators.filter_fabricated_data）兼容 value/fact 两种条目字段，
  数值 token 必须出现在素材原文；MockProvider 的数值也是从 Prompt 素材里提取
  回填的——改 Mock 时保持这个性质；
- **MockProvider 是阶段感知的**：未配置 Key 时管线可离线全流程跑通（对齐
  「不配置也能跑」理念），新阶段记得在 mock._compose 里补对应 handler。
- **配图只用来源原图，且一律先下载到本地**（`pipeline/images.py` +
  `runner._localize_source_images`）：`runner._load_source` 合并 `Source.document.images`
  与已下载 `Asset` 后，`_localize_source_images`（写作前、无 DB 长事务）把每张原始 http 图
  下载为本地 Asset 并把 `url` 替换为 `/files/<relative_path>`（防源站防盗链）：已下载过的
  Asset 按 `Asset.url` 复用、不再重复下载；Referer 取图片来源页面（`source_path`/来源 URL），
  `SafeHttpClient` 仍做 SSRF 防护；单张失败只告警并**剔除该图**，绝不把原始 http URL 写进正文。
  `stage_article_assembly` 先 `filter_unknown_images` 清掉不在原图清单内的图片
  Markdown（禁止模型自己生成/编造图片），再按章节均摊确定性插入（章节标题+首段之后，
  最多 6 张，已存在不重复）。写作/去 AI 味 Prompt 明确禁止模型自行输出图片、要求原样保留图片行；
  下载器 `asset_service.py` 支持 PNG/JPEG/GIF/WEBP/BMP（Pillow）与 SVG（禁用 script/事件），
  对外下载 API `POST /assets/download` 可传 `referer`。
- **图片本地化取消与预算**（`pipeline/image_budget.py` + `runner._localize_source_images`）：
  预算默认值集中定义在 `ImageLocalizationBudget`（`max_images=8`、`max_bytes_per_image=5MB`、
  `max_total_bytes=20MB`、`max_duration_seconds=45`、`max_concurrency=3`），单次 run 可用
  `POST /pipeline/runs` 的 `image_budget` 覆盖并写入 `config_snapshot.image_budget`；
  预算耗尽时保留已成功图片、跳过剩余并记录 `skip_reasons`（`max_images`/`per_image_bytes`/
  `total_bytes`/`duration`/`duplicate`/`invalid`），文章继续生成且正文绝不回退远程 URL；
  统计写入 `ctx.material["image_localization"]` 与 `source_analysis` 阶段输出。
  `TaskContext.check_cancel` 经 `PipelineRunner(check_cancel=...)` 贯穿图片下载全链路
  （下载前/请求流式分块与轮询/响应后写文件前/解析后/落库前/每张完成后），`TaskCancelledError`
  与 `asyncio.CancelledError` 必须原样传播、不得转成普通失败警告；取消或预算丢弃时
  `discard_saved_image` 清理已写文件，不留未关联文件、不写新 Asset；`persist_asset` 支持
  `check_cancel`，未提交即回滚；`SafeHttpClient.get(..., check_cancel=...)` 支持流式取消；
  URL 用 `normalize_image_url` 归一化去重，Referer 按每张图自身 `source_path`/所属来源 URL 推导。
- **文章末尾不留句读标点**（`validators.normalize_article_punctuation`）：
  `final_validation` 去掉标题行与正文末尾（含 `## 参考来源` 之前的正文末句）的
  `。！？；：，、` 等尾标点；`_persist_article` 在应用作者品牌结尾/签名后再 strip 一次 EOF。
  只改每行末尾与全文结尾，不动句子中间标点、代码块、参考链接。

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
- **上下文预算**：规则最多 12 条 / 1200 字，语料片段最多 4 条 / 1500 字（开头/观点/结尾代表片段
  + 主题相关 1 条）——绝不把历史文章整篇塞进 Prompt；
- **进化可撤销不可删历史**：StyleEvolution.changes 记录每步 before；
  undo 恢复 confidence/evidence_count，删除本次创建的提案，历史终稿永远保留；
- **范文导入不进原创语料**：ImportedArticle 标记 usage=style_reference，
  产出的提案 source=imported_article，与终稿学习分开；
- **MockProvider 风格阶段**：style_extract 基于确定性正则检测（机械词删除+
  标题改问句+内容精简兜底），数值从原文回填；style_test 输出 AI 味文本 vs
  风格化文本对照；
- 管线集成：create_run 时自动构建风格画像 → config_snapshot["style_context"]
  → runner 传给 ctx → writing/understand 模板通过 `{% if style_context %}` 注入。

## 作者身份与表达风格注入（branding/ + writing_context）

- **三层配置**：`AUTHOR_BRAND_DEFAULTS`（身份/个性/文章习惯字段全部空字符串与 False，升级兼容）
  → `clean_author_brand` 规范化 → `resolve_author_brand` 按「单篇 > 文章类型 > 平台 > 全局」合并，
  新增字段必须同时加进 `_TEXT_FIELDS`/`_BOOL_FIELDS`（覆盖字段范围由它们推导）；
- **WritingContext 复用 GenerationContext，不另起上下文体系**：`branding/writing_context.py` 把有效配置
  渲染成「作者身份 / 写作个性 / 文章习惯 / 作者品牌 / 模式边界 / 本章定位」六块，
  runner 从 `config_snapshot["writing_context"]` 反序列化后挂到 `ctx.writing_context`；
- **未配置零影响**：所有字段为空时 `render()` 返回空字符串，Prompt 与旧版本完全一致——不要给
  空配置补「通用作者」默认话术；
- **章节定位在渲染层硬保证**：固定开头只在第一章、固定结尾与签名只在最后一章，中间章节显式禁止
  重复自我介绍；`include_brand=False` 用于大纲/标题阶段（只给身份与偏好，不暗示插入品牌）；
- **faithful 模式红线**：只输出 tone/technical_depth/opinion_style 等表达偏好，绝不注入身份、开头、
  结尾、签名；`runner._persist_article` 的自动应用也跳过 faithful，忠实原文优先；
- **快照不可变**：`create_run` 固化 `author_brand_snapshot` + `writing_context`，`_persist_article`
  只用快照应用开头/结尾（读不到快照才回退当前设置）——改配置不得反向改写历史文章的正文与记录；
- **生成记录可追溯**：`/api/v1/style/articles/{id}/rules` 返回 `author_brand`、`writing_context`、
  `corpus_samples`（开头/观点/结尾用途）与 `prompt_versions`；
- **示例不靠堆数量**：`StyleContextBuilder` 优先同平台 + 同文章类型的代表片段（开头/观点/结尾各 1 条，
  主题相关最多 1 条），上下文分「作者规则 / 作者示例」两块，禁止把历史终稿整篇塞 Prompt；
- **确定性检测只告警不改稿**：`detect_experience_fabrication`（疑似虚构个人经历）、
  `repeated_self_intro_warning`（中间章节重复自我介绍）写入 run warnings，供作者发布前确认；
- **Prompt 红线**：不虚构「我最近用了/我测试了」等经历、不每章自我介绍、不把「大家好，我是……」
  当默认开头；提高技术判断/方案比较/优缺点/适用性权重，压低「首先/其次/最后」、空洞背景与机械小结。
- **固定开头/结尾/签名由程序确定性控制**（`branding/service.py` 的
  `apply_brand_to_content_detailed` / `detach_brand_segments` / `validate_brand_application`）：
  `article_assembly` 组装后插入（开头落在首个标题块之后），`deai` 前剥离品牌块、完成后原样装回，
  `final_validation` 在参考来源与标点规范化之后再统一重排（签名位于全文最后）并做确定性校验；
  段落级精确匹配 + 幂等，正文中间同文字不视作已应用，相似段落保留原文只告警；
  faithful 模式一律不注入；config 开关以 `*_enabled` 为准；
  重跑/恢复/单章重生成会刷新运行品牌快照（手动修改配置优先于旧快照），历史文章版本不受影响。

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
  20 阶段/引用来源/导出）、B 博客创作（抓取/图片/生成/引用）、C 个人风格进化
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

## 统一文章渲染链路（Publishers Renderer，Prompt 04 排版一致性）

- **单一渲染入口**：`publishers/renderers.py` 的 `ArticleRenderer` 子类（Generic / WeChat /
  Zhihu / WordPress / X）统一接收 Markdown + 标题 + 平台 + 主题 + 图片映射，输出
  `preview_html` / `platform_html` / `text` / `markdown`；底层仍走 `formatting.format_for_platform`
  与 `parse_markdown`，不要在前端或另起函数里重新解释 Markdown；
- **编辑预览与发布中心同源**：编辑器经 `POST /api/v1/render/preview` 取 `preview_html` 放
  iframe srcDoc；`PublishService.preview` 也必须经 `get_renderer(...).render(...)` 生成
  `html/preview_html/text/degradations`，发布中心复制直接用后端 `html`/`platform_html`
  （禁止从展示 DOM 的 innerHTML 反序列化复制）；
- **主题只改样式不改正文**：`themes.py` 的 `themed_styles/theme_doc_css` 只覆盖样式声明，
  切换主题时 `text` / `markdown` 与去标签后的正文必须完全一致；`default` 主题保持历史输出；
- **作者品牌默认主题**：`/render/preview` 未传 `theme` 时按「请求 author_brand.default_theme >
  settings author_brand.default_theme > default」解析并回传 `theme_source`；
- **平台降级显式化**：`capabilities.supports` 为 False 的能力必须配 `degradations` 文案
  （X/小红书纯文本 `platform_html` 为空，知乎/微信内联样式，WordPress 语义化 class），禁止
  伪装支持；前端预览面板展示降级说明；
- **预览配置隔离**：主题/平台/桌面或窄屏/公众号阅读效果存在 `stores/render.ts`（localStorage
  持久化），只影响渲染请求，绝不触发文章保存或修改正文；`/render/*` 接口不写文章；
- **前端组件**：`ArticleRendererPreview`（统一 iframe 渲染）、`RenderDocumentFrame`（桌面/375px
  窄屏框，发布中心复用）、`EditorRenderPreviewPanel`（编辑器工具栏 + 实时预览）；`PublishPage`
  预览同样使用 `RenderDocumentFrame` 消费 `preview_html`；
- **回归样本**（`tests/test_render_consistency.py`）：标题/引用/代码/表格/图片/列表/分隔线统一
  Markdown；断言编辑器预览与发布中心 HTML/预览/纯文本一致、主题切换不改正文、平台降级与
  图片映射生效。

## 作者品牌与写作习惯持续进化（Branding Learning，Prompt 05）

- **确定性学习引擎**：`branding/learning.py` 的 `analyze_brand_signals()` 只做规则/结构统计：
  跨终稿重复表达识别固定开头/自我介绍/结尾/签名、标题/小标题风格；
  `visual_metrics()` 只统计结构变化（小标题/引用/提示块/加粗/代码/短段落/签名），
  禁止把内容事实或主题词学成风格规则；
- **作用域与置信度**：重复出现按 `occurrences` 计算置信度（2 篇 0.64、3 篇更高，封顶 0.92）；
  只在单平台/单文章类型出现时记录 `platform` / `article_type` 作用域；单篇、活动日期
  或 TEMP_WORDS 标记为 `temporary` 且置信度 ≤0.35（只作建议）；低于 0.6 一律
  `suggestion_only=true`；
- **自动学习只提案不改配置**：`FeedbackService.confirm_final_draft` 末尾调用
  `BrandLearningService.analyze_history(trigger="final_draft")`，只写 `author_brand_proposals`，
  绝不更新 settings 里的 author_brand；采纳前配置保持原样；
- **审核与作用域写入**：`POST /api/v1/style/brand/proposals/{id}/approve` 才写配置：
  平台作用域写 `platform_overrides[platform]`、文章类型作用域写
  `article_type_overrides[type]`，全平台/全类型才写全局；开头/结尾/签名采纳同时打开对应
  enabled 开关；视觉习惯采纳合并追加到 `author_brand.visual_habits`（分号分隔，已写入
  WritingContext 的 `article_preferences`）；
- **手动配置优先**：`PUT /api/v1/branding` 后调用 `record_manual_update`，把有变化的字段
  写入 `author_brand_field_meta(source="manual")` 并记一条 revision；再次学习不覆盖配置，
  列表返回 `manual_override`/`manual_conflict` 提示；`brand_learning_runs` 记录每次分析；
- **拒绝/禁用不重复**：同指纹提案状态为 REJECTED/DISABLED 时后续自动学习跳过（除非显式
  force）；手动编辑过的提案 `edited=true`，重学仅更新置信度/证据，不覆盖用户改过的 value；
- **历史版本可恢复**：每次手动保存/采纳/恢复前确保存在 baseline 快照，revision 记录
  `snapshot + fields + action`，`POST /style/brand/revisions/{id}/restore` 恢复快照并新增
  restore 记录，不删除任何历史；
- **数据表**（迁移 0015_brand_learning）：`author_brand_proposals`、`author_brand_revisions`、
  `author_brand_field_meta`、`brand_learning_runs`；新字段 `author_brand.visual_habits`
  已同步进后端 `config.py` / `writing_context.py` 与前端 `authorBrand.ts` / `types.ts`；
- **前端**：风格工场新增「作者品牌」标签页 `components/style/BrandLearningPanel.tsx`：
  身份/模板/主题偏好/排版习惯编辑保存、待审核建议（置信度/出现次数/适用平台与类型/
  临时与低置信度标记/样本文章/冲突提示）、采纳/拒绝/手动修改/禁用、历史学习记录与
  重新分析历史终稿、历史版本恢复；接口 `api.brandOverview / brandProposals /
  approveBrandProposal / rejectBrandProposal / disableBrandProposal / updateBrandProposal /
  learnBrand / brandRuns / brandRevisions / restoreBrandRevision`；
- **回归测试**：`tests/test_brand_learning.py`（14 项）+ `frontend/tests/brandLearning.test.tsx`（5 项）。

## 生成质量与去 AI 味降级（Prompt 04 后补优化）

- **deai 阶段禁止整篇单次调用**：`stage_deai` 按 Markdown 块切分为 ≤1800 字符的分块逐段调用
  （`_split_deai_chunks`），单块超时/Provider 错误/输出过短只回退该块原文并记 warning，
  绝不让整次生成 FAILED；全部块失败时 `deai.skipped=True, reason=degraded_all_chunks`；
  分块调用在 Prompt 中带 `chunk_index/chunk_total`，模板仍保留「文章全文：」「规则：」标记
  （MockProvider / ScriptedProvider 依赖）；
- **事实清单不得在 outline/writing/quality_review 被截断**：`context.py` 默认预算
  facts_for_outline/writing/review 均为 20000，`compact_facts_for_prompt(excerpt_chars=160)`
  省略空字段控制体积（`_select_compact_facts` 用 limit=60）；否则质检会误判正文数字为编造；
- **写作/质检/标题 Prompt 反 AI 味约束**：`article.j2` / `technical.j2` 禁用
  「不是…而是…」「不仅…更是…」「真正的…是…」「核心逻辑在于」「边界不在…而在…」
  「这为…提供了可复用的模板」等句式，禁止每节结尾强行升华；`deai.j2` 同步强化清单与
  分块说明；`quality_review.j2` 区分「事实清单中 UNVERIFIED」与「编造」；
  `titles.j2` 禁止数字/斜杠堆砌（如 411/442部分实现1:1匹配）；
- **Prompt 模板改了文件还要同步 DB**：`prompt_templates` 表里已 seed 的 key 会覆盖 .j2 文件，
  修改文件后必须 `PUT /api/v1/prompts/{key}` 刷入数据库（版本自增并留历史），否则线上继续用旧模板；
- **自定义固定开头**：`PUT /api/v1/branding` 同时设置 `opening_enabled=true`、
  `auto_apply_opening=true` 与 `opening_template`，才既注入写作上下文又在落稿时确定性补齐首段。

## 生成失败与质量修复（2026-12-16 实测补充）

- **AI 调用超时自动重试一次**：`StageDeps.call_provider` 对 `TimeoutError` / 含 timeout 的 Provider 异常
  重试 1 次（同一 StageRun，仍失败才标 FAILED timeout）；取消（CancelledError）不重试；
- **deai 失败不再让 run FAILED**：分块内单块失败降级保留该块原文，StageRun 记 SUCCESS +
  `degraded` 输出；`deai.skipped=True, reason=degraded_all_chunks` 仅在全部块失败时出现；
- **DB prompt_templates 会覆盖 .j2 文件**：历史 seed 的旧模板（fact_extraction/outline/understand 等）
  曾长期覆盖代码最新模板，导致事实无 evidence 全部 UNVERIFIED、质检误判编造。升级模板文件后
  必须同步 PUT /api/v1/prompts/{key}；生产排查先对比 `prompt_templates` 与 `.j2` 文件内容；
- **事实提取 max_tokens=8192 且最多 20 条**：新 evidence schema 输出较长，4096 会截断成非法 JSON；
- **确定性去 AI 味兜底**：`validators.soften_ai_cliches` 在 stage_deai 每块输出后调用（含降级块），
  只做保守句式替换（不是…而是…→是…并非…、标题→与其说…不如说…、删值得注意的是等），
  保护代码块/行内代码/链接，不改数字与事实；deai Prompt 明确要求“命中清单必须重写、禁止照抄”；
- **角度/大纲 Prompt 禁止虚构规模数字**：angle 的 hook 与 outline 标题不得出现素材/事实清单之外的
  数字（如「亿行级」）；生成后仍需人工/确定性校验标题，必要时通过 PATCH /articles/{id} 修正并留版本；
- **自定义固定开头**：已为用户配置 opening_template=「大家好，这里是小奏技术，觉得文章不错可以点个赞和关注」，
  opening_enabled + auto_apply_opening = true；落点在正文首节标题之后、正文之前。


## 自定义个人排版主题（Prompt 04，themes_service）

- **安全 JSON Token，禁止任意 CSS/JS**：`themes.py` 的 `THEME_TOKEN_SPECS` 是唯一白名单（26 个 token），
  所有写入必须走 `clean_theme_tokens`（十六进制颜色、px 范围、行高 1.2–2.4、字重 100 倍数、
  H1>H2>H3、字体预设或安全字体栈且必须通用字体结尾、拒绝 url()/expression()/javascript:/;{}<>）；
  渲染层只消费 `custom_theme_from_tokens` 生成的 `Theme` 对象，禁止拼接原始 CSS；
- **内置主题只读**：`THEMES` 五个内置主题不可更新/删除（422），只能 `POST /themes/{key}/duplicate`
  或 `POST /themes` 基于内置创建副本；`restore` 对内置幂等、对自定义重置回 base_theme；
- **持久化**：自定义主题存 settings key `custom_themes`（`{"themes": [...]}`），不建新表；
  `SettingsService.mutate` 在按 key 串行锁内读-改-整份写回，用于列表与需要删除嵌套键的作用域清理；
- **作用域复用 author_brand**：优先级保持 显式(单篇临时) > 请求 author_brand > article_overrides >
  article_type_overrides > platform_overrides（twitter 归一为 x） > 全局 default_theme > default；
  `ThemeService.resolve_for_context` 统一解析；已保存引用失效时回退 default，显式非法 key 422；
- **删除必须清理引用**：`delete_theme` 同时清理全局/平台/文章类型/单篇里指向它的 default_theme，
  回退 default 并返回 reset_scopes；
- **历史快照不可变**：发布/导出记录保存 `theme_snapshot`（`export_records.theme_snapshot`，迁移
  0016_theme_snapshot；PublishRequest.article_snapshot 也内嵌 theme_snapshot），历史渲染可用
  `/render/preview` 的 `theme_snapshot` 或 `theme_from_snapshot` 复现，不随主题编辑/删除变化；
- **发布链路**：`PublishService.render_theme` 返回 Theme 对象；options 注入 `theme`（key）与
  `theme_snapshot`，`platforms._payload_theme` / `local_markdown` 优先用快照还原 Theme，
  保证「预览看到的就是发出去的」；
- **前端**：设置页 `ThemeStudioPanel`（复制/编辑/实时草稿预览 `/themes/preview`/保存/重命名/复制/
  删除/恢复/设为默认/作用域）；`RenderPreviewPanel`/`PublishPage` 主题下拉按内置/自定义分组，
  主题删除自动回退；预览 Query Key 纳入 `themeFingerprint/articleType/articleId`；
- **测试**：`backend/tests/test_custom_themes.py`（8 项）、`frontend/tests/customThemes.test.tsx`（2 项），
  报告 `docs/custom-themes-report.md`。

## 作者风格生成效果对比（Prompt 05，style/compare_*）

- **三模式注入矩阵固定**：A 只注入素材+事实清单；B 只注入作者品牌/表达偏好/固定开头结尾签名；
  C 注入品牌+高置信度规则（`StyleContextBuilder` ≥0.6、最多 12 条/1200 字）+ 同平台同类型终稿片段
  （最多 4 段/1500 字）+ 结构化视觉习惯。`context_snapshot.injections` 记录逐版本布尔注入状态，
  `prompt_snapshot`/`prompt_version` 可追溯；
- **对比不用模型自评分**：`compare_metrics.py` 只做确定性分析（11 维指标/Dice 文本相似度/数值核对/
  与人工终稿 13 维风格距离）；`METHOD_NOTE` 与界面必须保留「不采用模型自评分」声明；
- **事实准确性是硬核对**：`check_fact_accuracy` 比较素材/事实清单与生成文本的数值 token（忽略 Markdown
  列表序号与标题编号）；C 编造数 > A 时 warnings 必须出现「作者表达注入可能损害技术准确性」；
  Mock `_compare_snippet` 截断必须避开数字边界（曾把「27%」截成「2」被事实核对判成编造）；
- **faithful 守卫**：`build_compare_contexts` 在 faithful 时清空 `brand_segments`/`visual_habits_text`、
  `include_corpus=False`、`categories=("LANGUAGE",)`，且 `injections["B/C"]["brand"]=False`；
  B/C 模板都必须写「忠实模式守卫/忠实模式约束」；C 内新增/修改结构、标题、视觉类规则不得在 faithful 注入；
- **平台/文章类型隔离**：规则/终稿/视觉统计沿用 `StyleContextBuilder`/`CorpusService` 的
  `platform IN ('','generic',当前平台)` 与 `article_type IN ('',当前类型)` 过滤，禁止为对比另写一套查询；
- **任务与成本铁律**：`StyleCompareService.create_run` 同 `dedupe_key` 且 PENDING/RUNNING → 409；
  任务 `max_attempts=1`，`execute` 跳过 SUCCESS 版本；`resume` 只允许 FAILED/PARTIAL/CANCELLED 并重置
  非成功版本；`cancel` 保留已成功版本结果；费用只经 `pipeline/cost.py` 的 `compute_cost`，未配置价格返回
  None + `priced=False`，禁止虚构费用；
- **反馈只作学习证据**：`feedback_to_learning` 只创建 `StyleProposal(source="compare_feedback",
  status=PENDING, confidence=0.45)`，绝不直接改规则/品牌；`approve_proposal` 来源白名单已加入
  `compare_feedback`（批准后 confidence≥0.65 才注入）；同指纹 PENDING 已存在时跳过；
- **前端**：`components/style/StyleComparePanel.tsx` 挂在 `StylePage` 的「A/B/C 对比」标签；轮询仅
  GET 详情、不会重复触发模型；估算/运行展示预计与实际调用、Token、费用（未配置价格明确提示）；
- **测试**：`backend/tests/test_style_compare.py`（18 项，含 10 主题多终稿验收）、
  `frontend/tests/styleCompare.test.tsx`（3 项）；报告 `docs/style-compare-report.md`。

## 多 AI Provider 配置校验与 ID 一致性（ai/config.py）

- **ID 不静默改写**：`apply_ai_update` 的 `providers` 整体替换路径对重复 `id`、非法 `id`（`PROVIDER_ID_RE`：1–64 位字母/数字/`_`/`-`，字母数字开头，保留字 `mock`）、未知 `kind` 一律抛 `ValidationError`（422），禁止旧 `_dedupe_ids` 那种自动加后缀改名；只有旧配置读取/迁移才走 `_dedupe_ids_compat` 确定性加 `-2/-3` 并用 `_remap_active_for_compat` 保证 `active_provider_id` 指向原条目。
- **严格校验边界**（`_validate_raw_entry` + `validate_normalized_entry`）：kind ∈ `PROVIDER_KINDS`、name 1–80、base_url ≤2048 且 http(s)、openai_compatible 必填 base_url、model ≤200、models ≤100 且每项非空 ≤200、api_key ≤4096、timeout 0<秒≤3600；新配置里未知 kind 绝不自动归入 openai_compatible，只有 `normalize_entry`（兼容读取/临时配置）才对未知 kind 兜底。
- **active 一致性**：显式 `active_provider_id` 指向不存在条目必须报错；删除当前生效项（未显式给 active）才确定性回退到剩余第一条。前端 `validateAiSettings` 同规则，`removeProvider` 删除当前项时展示回退结果 notice。
- **脱敏密钥按 ID 还原**：`resolve_ai_config_secrets` 严格按 `id` 匹配已存条目回填脱敏串，不因 kind/base_url 相同误用别的供应商密钥；清空用 `""` 或 `null`；`_looks_like_masked` 拒绝把无法还原的脱敏串当明文 Key 存。
- **测试/拉取模型不泄密**：`ai_service.list_models/test_provider` 的异常文本经 `_scrub_text`、返回值经 `_scrub_result` 递归清理密钥字段与密钥字符串（`ExternalServiceError` → 502）；`health_check` 自身捕获异常返回 `ok=False`（HTTP 200），断言看 `ok` 字段而非状态码。测试：`tests/test_ai_providers.py`、`frontend/tests/aiConfig.test.ts`、`frontend/tests/aiSettings.test.tsx`。

## 文章级生成提交租约与版本一致性（pipeline 并发安全）

- **单一提交权**：`article_generation_leases`（迁移 0018）以 `article_id` 为主键，一篇文章至多一行；`run_id` 是当前持有者（NULL=失效），`token` 单调递增作 fencing token。同一篇文章同时只有一个有权提交最终版本的 run，不依赖前端禁用按钮，不引入 Redis。
- **原子抢占**：`ArticleGenerationLeaseService.acquire` 用 SQLite 条件 upsert（`INSERT ... ON CONFLICT DO UPDATE ... WHERE`）在单条 SQL 内完成「旧持有者是否已终态→换 run→token+1」；`rowcount=0` 表示被活跃 run 占用，调用方抛 `InvalidStateError(code="generation_in_progress")`（409）。**相关子查询必须用 `text()` 原生 SQL 显式关联外层租约表**——SQLAlchemy 的 `exists(ArticleGenerationLease.run_id...)` 会编译成交叉连接，多篇文章租约表上误判活跃持有者（踩过坑）。
- **抢占时机**：`create_run` 先建 run 行（PENDING）再 acquire——保证并发时活跃性子查询能看到对方的 PENDING 行；抢占失败则删除占位 run 再报错。无 `article_id`（首生成新文章）不参与租约，产出各属不同文章不相覆盖。
- **提交权校验**：token 写 `run.extra.generation_lease_token`；runner 在生成开始时读 token 与文章 `current_version_no`/`updated_at` 基线，`_persist_article` 传给 `ArticleService.persist_ai_result(..., expected_lease_token, expected_version_no, expected_updated_at)`，在**同一短事务内**校验 run 活跃 + 租约 run_id/token 匹配 + 版本 + updated_at 乐观锁（人工编辑只改正文不升版本，必须靠 updated_at 检出）。任一不符抛 `InvalidStateError`（`stale_run`/`lease_lost`/`version_conflict`/`manual_edit_conflict`），run 落 FAILED 而非静默覆盖。
- **取消/恢复区分**：`cancel_run`、`_force_finalize_run`、runner `_cancel_run` 均调 `invalidate`（仅置 `run_id=NULL`、保留 token），旧 run 迟到完成必失资格；`resume_run`/`regenerate_section` 复用原 run 前先 `_renew_lease` 续租（被其它活跃 run 接管则拒绝）；`regenerate_run` 新建 run 全链路重跑、独立抢占租约。`reconcile_orphan_runs` 收尾僵尸 run 后租约同样失效。
- **测试**：`tests/test_pipeline_concurrency.py`（7 类并发/恢复场景：连点重生成、中断后抢占、旧 run 迟到写入、双 run 争抢/跨文章并行、生成期人工编辑、DB 提交后 worker 未标记、重启恢复），均验证最终 DB 正文与版本顺序；全量 `pytest` 636 passed / 1 skipped。

## 超长素材分层分析与事实覆盖率（layered_analysis.py）

- **9 步分层**：分块 → 逐块提取 → 每块摘要 → 合并 → 全局去重 → 冲突检测 → 全局结构化摘要 → 重要事实索引 → 按章节检索。确定性部分集中在 `pipeline/layered_analysis.py` 与 `fact_evidence.py` 的 dedupe/detect/build_*/retrieve_* 函数；`stages.stage_fact_extraction` 只做编排（渲染 prompt → 调 Provider），遵守「阶段不巨型化」。
- **动态分块数**：`plan_chunks` 按 `chunk_chars`（聚焦度）× 上下文窗口 × Token 预算 × 绝对上限（默认 48）动态决定块数，`MAX_FACT_EXTRACTION_CHUNKS=10` 不再是硬上限；预算可用 `budgets.fact_context_window / fact_token_budget / fact_reserved_per_call / fact_max_chunks / material_for_fact_extraction` 覆盖。极长代码块段内按字符硬切，单块不撑爆窗口。
- **事实溯源不丢**：每块 fact_extraction prompt 要求带 source_id / source_location / source_excerpt / fact_type；`verify_facts` 是唯一确定性核验入口，全局去重 `dedupe_facts_global` 把重复条目的 supporting_sources / merged_fact_ids 并入主条目，绝不因摘要丢来源。
- **覆盖率与告警**：`build_coverage_report` 记录原始/处理长度、分块/成功/失败/截断数、事实数、未覆盖来源；`coverage_warning` 把未覆盖部分明确写入 `_warnings`（用户可见）。预算耗尽保留已分析部分 + 告警，不静默截断。
- **成本控制**：`estimate_tokens` 事前估算；缓存键 `chunk_cache_key(chunk, prompt_version, context)` 复用相同素材/模板的分块分析，不重复调用；每块摘要优先用模型顺带产出的 `chunk_summary`，缺失时确定性补齐（不额外增加调用）。
- **取消与恢复**：每块边界 `deps.check_cancel()`；单块失败不吞成告警——实时把已完成块写入 `ctx.outputs["fact_extraction"]["_layered"]["done"]`，抛错让 run FAILED；resume 时 `stage_fact_extraction` 从该缓存跳过已完成块，只补未完成块。取消异常（TaskCancelledError/PipelineCancelled/CancelledError）原样上抛给 runner。
- **按章节检索**：`build_fact_index`（关键词+证据权重）→ `_select_section_facts(..., fact_index=...)` 复用 `retrieve_facts_for_query`，旧 run 无索引时回退关键词打分。
- **测试**：`tests/test_layered_analysis.py`（15 项：≤10/＞10 块、极长代码块、多来源溯源、重复/冲突事实、索引检索、全局摘要、尾部唯一信息覆盖、失败恢复、取消、预算耗尽）。全量 pytest 651 passed / 1 skipped。

## CI 与发布门禁（.github/workflows/）

- **主门禁 `ci.yml`**：PR 到 main / push main / 手动触发。backend job（Python 3.12，`pip install -e ".[dev]"` + pip cache 按 `backend/pyproject.toml`）跑 ruff check、`scripts/check_migrations.py`、全量 pytest；integration job 把 9 类关键集成测试逐组分步执行（任一步失败即红）；frontend job（Node 20，npm cache 按 `package-lock.json`）跑 `npm ci`、`npm test`、`npx tsc -b`、`npm run build`。`concurrency` 取消同分支旧 run。
- **ruff format 未启用**：项目尚未采用 `ruff format`（大量文件未格式化），按需求「如果项目已采用」不加 format check，`ci.yml` 内保留注释说明。
- **迁移检查不用 `alembic check`**：SQLite FTS5 影子表会让 autogenerate 误报漂移。`scripts/check_migrations.py` 确定性检查：迁移链单一 head 且无断链、空库 `run_migrations` 到 head、二次执行幂等、`Base.metadata` 业务表齐全、关键表存在且 `alembic_version=head`。
- **数据隔离/密钥安全**：workflow 顶层 `MEDIAFLOW_DATA_HOME=${{ runner.temp }}/...`、`MEDIAFLOW_REAL_LLM_TEST=0`、真实密钥 env 置空；`conftest.py` autouse fixture 在非 opt-in 时清空 `OPENAI_API_KEY/ANTHROPIC_API_KEY/DEEPSEEK_API_KEY/OPENAI_BASE_URL`（opt-in 真实模型时放行）；测试默认 ScriptedProvider/MockProvider + `fake_dns` 离线。
- **真实模型测试**：仅 `.github/workflows/real-model-tests.yml` 的 `workflow_dispatch` 手动触发，需输入 `confirm=YES` 且配置 Secrets `REAL_LLM_API_KEY`（可选 `REAL_LLM_MODEL`/`REAL_LLM_BASE_URL`），PR 绝不触发。发布前清单见 `.github/CI.md`。

## 文章策划 EditorialBrief 与独立观点生成（editorial.py）

- **阶段顺序**：`angle_selection → editorial_brief → outline → outline_review → writing`。`editorial_brief` 在 `STAGE_SEQUENCE` / `STAGE_LABELS` / `STAGE_FUNCTIONS` 注册，前端 `RunPipelineSidebar` 的 `STAGE_LABELS`/`STAGE_ORDER` 同步（共 20 阶段，含 `article_type_selection`、`source_research`、`targeted_research`、`style_polish`、`editorial_quality_review`）；新增/调整阶段时测试中的阶段计数与集合断言（`test_pipeline.py`、`test_pipeline_reliability.py`、`test_e2e_scenarios.py`、`test_regenerate_run.py`、`test_article_type_style_pipeline.py`、`frontend/tests/pipelineReliability.test.tsx`）必须同步。
- **EditorialBrief 10 字段**：`core_question / target_reader / reader_pain / central_thesis / key_evidence / competing_view / author_insight / article_angle / excluded_topics / article_value`；`validate_editorial_brief` 缺必填字段直接报错，`brief_quality_checks` 确定性标记 README 复述式核心判断、无推理的 author_insight、多个问号、空 excluded_topics/competing_view、无依据 key_evidence，告警写入 `ctx.warnings`（`文章策划：...`）与 stage output 的 `quality`。
- **章节职责字段与章节研究规划**：每章必须带 `section_purpose / research_question(main_question) / section_role / key_claims / required_evidence / must_study / allowed_evidence / new_information / information_gain_target / previous_section_dependency / depends_on / avoid_repeating / author_analysis`（`validate_outline` 保留并兼容旧 `purpose`，旧大纲回退推导角色/依赖/证据字段）。`section_role` 限定 `background/principle/implementation/comparison/evaluation/conclusion`；`depends_on` 只能指向更早章节，产出 `dependencies` 图。`merge_similar_outline_sections` 在 `stage_outline`/`outline_review` 生成前合并核心研究问题高度相似（≥0.75）的章节，禁止为凑章节数拆分，`validate_outline` 默认 `min_sections=1`。`build_section_research_plan` 为每章产出独立问题、允许事实/证据、充分性状态（素材不足时缩小建议篇幅并注入「当前素材不足以确认」约束）、信息增量目标（与前后文换说法相似即判无增量）与前文核心观点/禁止重复清单；写作 Prompt 注入这些字段与前文已写核心观点。`analyze_outline_quality` 确定性检查研究问题重复、无信息增量、标题句式重复、README 目录翻译（≥半数标题命中素材 `##/###`）、偏离 EditorialBrief（共享二元组 <4）与依赖错误；issues 合并进 `outline_review` 并阻断 `ok`（人工编辑大纲的缺失字段不触发自动重写），`outline_review` 输出 `section_research_plan`，`writing` 输出 `section_research_plan` 并逐章落库研究问题/角色/增量目标/证据状态。
- **写作与质检注入**：`stage_writing` 的 `common_vars` 必须传 `editorial_brief` 与上述 8 个职责字段 + `written_titles`；`article.j2`（creative 默认模板）与 `technical.j2` 都必须包含 EditorialBrief/本章职责占位与四层观点要求，改模板后必须同步 DB 覆盖层。`outline.j2`/`outline_review.j2`/`quality_review.j2`/`quality_evaluate.j2` 同样需要同步。
- **不凑字数**：`validate_outline` 仅在估算 >2 倍目标时缩放；<0.5 倍不放大，只写 `drift_warning`（「不强制扩写凑字数」）。
- **全文重复检测**：`detect_article_repetition`（章节主题重复 / 语义重复 / 同一结论多次出现 / 段落无信息增量 / 标题句式重复）在 `quality_review` 与 `final_validation` 产出 `repetition_report`（`checks.repetition` 含 metrics），重复问题写入 warnings 但不自动追加 quality_review.issues（避免无问题用例被强制修订）；独立质量评估 `quality/deterministic.py` 的 metrics 同步 `repetition_*` 指标，`quality_evaluate.j2` 增重复检查项。
- **最终技术审查**（`pipeline/technical_review.py`，`stage_technical_review`，deai 之后、final_validation 之前的本地确定性阶段）：对最终文章逐条结论给出三档结果 `VERIFIED`（有直接证据）/ `INFERENCE`（合理推断需推断措辞）/ `UNSUPPORTED`（重要结论要求修改或删除），每条结论保存证据的文件路径/行号/commit SHA/摘录，并定位 10 类问题：代码路径缺失、路径行号内容不匹配、架构无实现证据、性能无 Benchmark、数值计算不一致、推断写成事实、技术常识当实测、无来源因果、参考来源不支撑、事实遗漏/过度归因/前后矛盾。复用 `claims.py` 与 `fact_evidence.py` 的核查结果，全部确定性计算、不返回整体分数。产出进入 `stage_outputs.technical_review` 与 `final_validation.checks.technical_review`；`tests/test_technical_review.py` 12 项 + 管线集成。
- **测试**：`tests/test_editorial_planning.py`（17 项，OpenIDEA 素材回归：EditorialBrief 校验/质量、章节职责与大纲质量、README 翻译/偏离/标题句式、全文重复、管线集成与质量报告）。

## 公众号范文导入与个人写作风格提取（StyleReferenceImporter）

- **复用现有 style 系统**：不新建风格库。范文仍存 `ImportedArticle`（`usage="style_reference"`），提案走 `StyleProposal(source="imported_article")`，确认后经 `FeedbackService.approve` 成为 `StyleRule`；试写复用 `StyleABTest` 表与 `style_test.j2`。导入逻辑集中在 `style/reference_importer.py`（`StyleReferenceImporter`），`style/import_service.py` 只是兼容薄包装。
- **四种输入**：URL（公众号 `mp.weixin.qq.com` 保留查询参数，先 SafeHttpClient 直抓 HTML 再用 `detect_and_build` 的 BlogProvider 链兜底）、Markdown 文件、TXT 文件、手动粘贴全文；也支持 `articles` 内联对象。HTML→Markdown 单一入口 `style/html_markdown.py`（保留标题层级/图片位置 data-src、引用、代码块、列表、表格、`:::callout|takeaway|info|warning|opinion` 特殊块、作者/标题/来源 URL）。TXT/粘贴走 `extract_text_meta` + `normalize_text_to_markdown`。
- **抓取失败必须诚实**：`_fetch_url_reference` 失败返回 `ReferenceFetchError`，写入 `fetch_errors`（`attempts` 保留每级原因、`manual_required=True`、`guidance` 指引粘贴/上传，若尝试过 Reader API 会提示配置 Key，不默认接付费第三方、绝不伪造成功也不落库）。测试用 `respx.mock` 拦直抓/Reader/Wayback。
- **确定性分析（不调 LLM）**：`style/reference_analyzer.py` 的 `parse_reference_markdown` → `_compute_metrics` → 六维 trait 生成（opening/body/subheadings/opinion/ending/formatting），产出 `StyleProfile`、`StyleRuleProposal`、`StyleEvidence`（带 excerpt/position/line/imported_article_id）、`RepresentativeSamples`；每条规则带 `confidence`、`low_confidence`、`apply_eligible`、`fingerprint`。
- **防过拟合**：`reference_confidence(n)` = min(0.90, 0.45+0.15*(n-1))：单篇 0.45 低于 `MIN_INJECT_CONFIDENCE=0.60` 不自动注入；同 fingerprint 跨文章聚合，每篇只计 1 条证据；同一 scope 内已确认规则或已有非 PENDING 提案时不覆盖；签名/作者自述 `apply_eligible=False`。
- **scope 隔离**：`rule_fingerprint(rule, platform=, article_type=)` 把归一化后的平台/文章类型纳入哈希（无 scope 时与旧 16 位哈希兼容）；`normalize_article_type` 映射 技术文章→technical / 项目介绍→project_intro / 观点文章→opinion。导入时按 `(platform, article_type)` 分别聚合提案。
- **重复范文**：按 `content_hash`（空白归一化 sha256）+ 同 scope 去重，命中返回 `duplicates`，不重复建行也不重复累加置信度。
- **删除引用样本**：`delete_reference` 只清理 `source=="imported_article"` 的规则与 PENDING 导入提案：剥离该样本证据、剩余证据重算 confidence/occurrences，证据清空才删规则/提案；绝不改 manual/final_draft/evolution/compare_feedback 来源的已确认规则、APPROVED/REJECTED 提案、FinalDraft、Evolution 记录。
- **风格试写**：`POST /style/ab/run` 传 `reference_article_id` 走 `ABTestService.run_with_reference`：已确认上下文规则 + 参考范文 top 6 可应用规则（跳过已确认 fingerprint，排除 `apply_eligible=False`），返回原始版本/风格化版本/`diff_explanation`/`applied_rules`/`unapplied_rules`（带原因：禁用、低于阈值、固定签名、超出上限、上下文裁剪）。
- **API**：`POST /style/import`、`GET /style/imported?platform&article_type`、`GET/DELETE /style/imported/{id}`、`GET /style/reference-profile`；前端 `StylePage` 的「范文导入」tab（导入表单/结果/画像/试写/样本列表/详情/聚合画像/删除确认）。迁移 head `0019_style_reference`（`imported_articles` 增 author/source_kind/content_hash + 索引）。
- **测试**：`tests/test_style_reference_import.py` 15 项（单篇/多篇聚合、低置信度、HTML→MD 与图片保留、TXT、重复范文、URL 抓取失败诚实降级+粘贴兜底、类型/平台隔离、风格试写与未应用原因、删除样本后的证据与历史保护）。前端 `tests/styleReferenceImport.test.tsx` 2 项。全量：后端 743 passed/1 skipped，前端 119 passed。

## Markdown 规范化与公众号排版质量（publishers/markdown_*）

- **单一规范化入口**：`publishers/markdown_normalizer.py` 的 `normalize_markdown` 在 `parse_markdown`、`format_for_platform`、`RenderResult`、`export_article`、各 AI 阶段边界（writing/article_assembly/style_polish/quality_revise/deai）与 `stage_final_validation` 共用；只修复可明确识别的错误转义（`\###`、`\*\*加粗\*\*`、`\| 表格 \|`、列表标记、`\![alt]\(url\)`、`\[text]\(url\)`），代码块/行内代码/数学公式/链接地址/单字符字面量转义原样保留，**禁止全局** `replace("\\", "")`。所有变更进 `NormalizationResult.changes/diff`，原文仍在 `markdown_original`/`normalization.original`。
- **校验与渲染分离**：`publishers/markdown_validation.py` 的 `analyze_markdown` 输出 `normalized_markdown`（原文保留）、`render_markdown`（非法图片从渲染副本移除）、`structure`/`image_report`/`errors`/`warnings`；`parse_markdown` 的既有 warnings 语义不变（结构化块降级仍由解析器报告），校验报告只在 `format_for_platform`/`RenderResult`/`preview` 层合并，避免破坏 `test_structured_blocks` 的 3 条降级告警断言。
- **图片准入**：`publishers/image_context.py` 用 `ArticleSourceLink` + `build_image_refs` + `build_image_metadata` 生成允许/排除集合（与素材角色过滤同一规则，SPONSOR/PROMOTION/BADGE/AVATAR 排除并带原因），`StorageProvider.exists` 检查 `/files/...`；已映射为远程地址的图片跳过本地存在检查。`ImageValidationContext.allowed_urls=None` 表示无来源文章不启用白名单。非法图片：`errors` 阻断 `preview.publishable` 与真实发布，渲染副本移除但不改文章原文。
- **预览/发布一致**：`/render/preview` 与 `/publish/preview` 都构建同一图片上下文；`RenderResult.markdown` 返回规范化后的文本，`markdown_original` 保留原文；`PublishService.preview` 额外返回 `normalization/structure/image_report`，真实 `publish()` 前用同一 `analyze_markdown` 复核，非法内容直接拒绝发布。主题切换只改样式，不改 `text`/`markdown`。
- **公众号排版**：主题系统不变；`formatting.py` 的 `_WECHAT_STYLES` 调整 H1/H2 层次、正文行高、图片自适应 + figcaption、引用与观点卡片区分、代码块可读；参考来源列表带 `data-mf-ref="1"` 与统一小字样式。图片说明只在 alt 有实际意义时显示（通用 alt 如「配图」不显示）。
- **前端**：`MarkdownQualityPanel`（源码/公众号最终效果/校验提示/规范化 Diff 四视图）复用 `RenderDocumentFrame` 语义与 `DiffViewer` + `computeLineDiff`，接入 `ArticleRendererPreview` 与 `PublishPage`；`lib/blocks.ts` 的 `findUnclosedBlocks` 与后端栈语义一致（代码围栏内 `:::` 不计入）。类型：`types.ts` 增 `MarkdownNormalizationReport`/`MarkdownStructureReport`/`MarkdownImageReport` 及预览字段。
- **提示词**：`article.j2`/`technical.j2` 第 11 条要求标准 Markdown 语法、禁止反斜杠转义标记、`:::` 成对闭合、只有一个 `## 参考来源`；改 `.j2` 后仍需 `PUT /api/v1/prompts/{key}` 同步 DB 覆盖层。
- **测试**：`tests/test_markdown_normalization.py` 13 项（12 项验收清单 + 重复参考来源/多余空行）；`frontend/tests/markdownNormalizationPreview.test.tsx` 5 项。全量：后端 756 passed/1 skipped、ruff clean、migrations head `0019_style_reference`；前端 31 files/124 tests、tsc/build 通过；`MEDIAFLOW_DATA_HOME=/tmp/mf-e2e-markdown MEDIAFLOW_PORT=8211 scripts/acceptance.sh` 27 通过 0 失败。

## Prompt 版本溯源与阶段级质量回归（pipeline/quality_regression.py）

- **Prompt 文件版本 vs 数据库生效版本**：`PromptManager.provenance(key)` 返回 `active_source`（database/file）、`active_version`/`effective_version`、`active_hash`/`active_full_hash`、`db_version`/`db_hash`/`db_content_hash`/`db_updated_at`、`file_hash`/`file_content_hash`/`file_version`/`file_modified_at`，并给出 `sync_status`（synced / file_changed_after_db / db_overrides_file / file_missing / db_not_seeded）、`database_overrides_file`、`file_changed_after_db` 与 warning。`GET /api/v1/prompts` 同时返回 `summary`；修改 `.j2` 后不会自动覆盖数据库旧版本，必须 `PUT /api/v1/prompts/{key}` 或显式调用 `POST /api/v1/prompts/{key}/sync-from-file`。
- **StageRun 实际调用记录**：迁移 `0020_stage_prompt_provenance` 为 `stage_runs` 增加 `prompt_content`（完整渲染后 Prompt，不截断）、`prompt_hash`（SHA-256）、`prompt_meta`（模板版本、DB/文件 hash、active_source、模型/Provider、渲染长度）与 `model_params`（temperature/max_tokens/json_mode/disable_thinking 等实际请求参数）；历史 Run 只有 `input_snapshot` 时 API 回退输出 `prompt_content`/`prompt_meta.legacy=true` 且不报错。
- **阶段级质量回归 trace**：`quality_regression.py` 对五个真实问题做确定性扫描（暖缓存=第二次打开、WebAssembly 沙箱=安全保证、README 声称=已实际验证、窗口打开时间=就绪时间、Benchmark 入口=同类项目少见），并生成每阶段 `quality_trace`（before/after 的 Claim 变化、新增/修复/持续问题、Prompt provenance）；`quality_review` 的确定性扫描问题进入完整 `issue_records`（不再截断 12 条），`quality_revise` 消费全部 `issue_records` 并输出 `issues_forwarded` / `forwarded_issue_ids`。
- **回归拦截**：`quality_revise` 引入新的高风险问题回退原文（`reason=quality_regression`）；`deai` 在块级守卫后再次执行语义复核（Claim 重提取、事实限定/确定性升级、数字、质量扫描），失败回退去 AI 味前原文；尝试被拦截的改写保留在 `quality_trace.attempted_after` 供定位，不污染最终正文与 `technical_review` 的 Claim 报告。
- **首次出现阶段定位**：`final_validation.quality_regression` 按阶段顺序聚合 trace，输出每个问题的 `first_seen_stage`、`introduced_stages`、`reintroduced_stages`、`attempted_introduced_stages`、`attempted_reintroduced_stages`、`guard_reverted_stages`、`fixed_stage` 与 `status`（open / reintroduced / fixed / blocked_reverted）；历史 Run 缺失 trace 时静默跳过。
- **测试**：`tests/test_quality_regression.py` 9 项覆盖五类真实问题及正确限定不误报、Prompt 文件/DB 版本区分与显式同步、StageRun Prompt/hash/model_params 记录与 DB 覆盖、历史 StageRun 兼容、15 条质量问题完整传递、quality_revise 引入问题回退、deai 重新引入已修复问题回退及阶段定位。

## 事实语义保护与段落级回退（pipeline/semantic_protection.py）

- **Claim 语义限定字段**：`Claim` / `verify_claim` 增加 `original_fact`（原始事实）、`fact_source`（证据类型+文件/README 行号/URL）、`is_readme_claim`、`is_measured_result`、`is_inference`、`test_conditions`、`has_test_conditions`、`unverified_limitations` 与 `semantic_qualification`；`attach_semantic_qualification` 可在 `technical_review` / `final_validation` 对历史 Claim 重新补齐，不改写原判定。README 自述、缺少 Benchmark 的实测声明、推断/观点会自动进入未验证限制。
- **五类语义保护**：`pipeline/semantic_protection.py` 的 `detect_semantic_regressions` 复用 Claim 语义限定、结论领域（新增 `time_scope` / `verification` / `universality`）与 `deai_guard` 来源限定守卫，检测暖缓存=第二次启动、窗口出现=索引完成、沙箱设计=安全已验证、README 声称=用户侧验证、复现入口=性能普遍性，以及测试条件/未验证限制丢失、推断确定性升级、技术概念过度简化；`claims.py` 的 `verify_claim` 同步对 README 验证声明、窗口/索引口径与普遍性推导降级为推断/保留限定。不新增关键词大黑名单，不改变文章类型策略与作者风格注入。
- **优先段落级回退**：`repair_semantic_regressions` 按句子/段落定位问题文本，有对应原文时替换回原始事实句，无原文的新增坏句直接删除，保留同段/同块其它无问题改写；每条回归与修复记录包含 `original_text`、`modified_text`、`claim`/`claim_id`、`trigger_stage`、`repaired_text` 与动作。`style_polish`、`quality_revise`、`deai` 在块/整篇守卫失败时先做段落回退并复核，只有修复仍无法通过时才回退整块/整篇；被拦截的尝试内容仍保留给 `quality_trace.attempted_after` 做回归归因。
- **技术审查与最终校验**：`technical_review` 的每条 Claim 输出 `semantic_qualification` 等字段并新增 `readme_claim_as_fact`、`measurement_conditions_missing`、`semantic_limitation_missing` 问题；`final_validation` 输出顶层与 `checks.semantic_protection`（阶段 `stage_log`、`repair_log`、`final_regressions`、`qualification_summary`），并汇总 `semantic_regressions` / `semantic_repairs`，历史 Run 缺失字段时安全回退。
- **测试**：`tests/test_semantic_protection.py` 11 项覆盖 Claim 语义限定字段、五类 OpenIDEA 语义回归与修复、段落回退保留正常润色、技术审查展示限定、`quality_revise`/`deai`/`style_polish` 三阶段问题句回退与最终链路日志；全量后端 `1017 passed, 1 skipped`。


## 参考来源生成与发布前引用门禁（fact_evidence / markdown_* / publish）

- **真实文件链接**：`build_fact_references` 对 GitHub README/源码只用显式证据路径或来源元数据 `readme_path` 构造真实 `/blob/<ref>/<path>` 链接，优先使用 commit SHA，缺失时回退来源 `branch` 并在校验中给出 `missing_commit_sha` WARNING；禁止根据标题猜测路径/URL。`resolve_reference_url` 会修正旧 blob/tree 链接中的错误文件路径，`format_reference_line` 仅在路径精确匹配时追加 `#L` 行号锚点，普通网页不伪造行号。
- **来源过滤与去重**：分析报告/AI 生成摘要（`source_is_report`、`source_type=ai_summary/analysis_report`、伪标题/分析报告位置）不得进入参考来源；同一 URL + 文件去重，`line_positions` 保留同文件不同证据位置（如 `README.md:3, 7`），不同文件分别保留；事实引用自动带 `fact_ids`，`link_claims_to_references` 按 fact_id/source_id/文件路径/URL 把正文 Claim 关联到参考来源（`claim_references`、`reference_quality.claim_links`、`source_references[].claim_ids`）。
- **BLOCKER/WARNING 分级**：`validate_reference_quality` 与 `publishers/markdown_validation.py` 的 `validate_markdown_references` 均输出 `level=BLOCKER|WARNING`、`blockers/warnings` 与 `publishable/can_publish/requires_confirmation`。BLOCKER：URL 无效、伪来源、文件路径/行号明显无效或与证据不一致、GitHub 文件路径不匹配、缺少对应证据、重复章节/重复引用；WARNING：缺行号、仓库首页/目录引用、缺少 commit SHA、可合并引用等。行号校验同时覆盖所有 `line_positions` 并对照来源文件实际行数。
- **Markdown URL 转义**：`normalize_markdown` 修复普通文本/链接中的 `https\://`（及 `https:\/\/`）为 `https://` 并记录 `url_escape` 变更，同时保护围栏代码、行内代码、`$...$`/`$$...$$` 与显式 LaTeX `\(...\)`/`\[...\]` 区域；重复执行保持幂等。
- **发布门禁**：`analyze_markdown` 增加 `reference_report` 并进入 `errors/warnings`；`/publish/preview` 始终校验数据库原始 `article.content`，返回 `reference_status`（blocked/needs_confirmation/passed）与 `reference_report`；`publishable` 仅在平台能力允许且全部通过时为 true，WARNING 可保存但需确认，真实 `publish()` 在存在 WARNING 时要求 `options.confirm_warnings=true`，BLOCKER 直接拒绝。
- **测试**：`tests/test_reference_source_gate.py` 11 项覆盖 README、GitHub 源码、普通网页、缺少 commit SHA、错误行号、AI 摘要/分析报告过滤、多文件/多证据位置、Claim 关联、URL 转义幂等、Markdown BLOCKER/WARNING 与发布预览/确认门禁；`tests/test_markdown_reference_quality.py` 既有用例兼容。全量后端 `1028 passed, 1 skipped`。

## 模型调用层 JSON 可靠性与有限重试（ai/json_reliability.py）

- **单一实现**：`ai/json_reliability.py` 统一处理「截断识别 → 失败分类 → 有限重试 → 记录每次尝试」，
  `GenerationRuntime.complete_json/complete_text` 与 `AIService` 的段落辅助/标题候选都走它；
  不要在 Provider 或阶段里另写重试循环。
- **截断判定三信号**：Provider 明确信号（`finish_reason` ∈ length/max_tokens/max_output_tokens/token_limit、
  `raw.truncated=true`）、Token 预算用尽（`output_tokens ≥ 0.9 × 本次预算`）且 JSON 结构未闭合、
  输出未闭合但未报告截断（仍按截断重试并抬预算）。JSON 语法错误（括号配平但解析失败）与截断必须分开报告，
  禁止把解析失败一律当截断。
- **有限重试**：`CallPolicy(max_attempts ≤ 4，默认 2)`；截断类问题按 `budget_growth` 抬高预算（上限为模型
  `max_output_tokens`），格式/空输出类问题降低 temperature 0.2，Provider 异常只在
  `ProviderTransientError`（网络/408/409/425/429/5xx）时重试，认证/参数类 4xx 立即终止。
  重试耗尽抛 `JsonCallError(code=output_truncated | invalid_model_json | empty_model_output | model_call_failed)`，
  消息包含每次尝试的 tokens/耗时/失败原因；`output_truncated` 归 `FailureCategory.MODEL_CALL`，
  `model_call_rejected` 为非重试码。
- **模型能力表**：`ModelCapabilities`/`capabilities_for()` 决定 `max_tokens` vs `max_completion_tokens`
  （o1/o3/o4/gpt-5 系列）、`response_format` 是否可用（Anthropic 不支持）、预算上限、是否支持 temperature、
  思考开关策略（`always_disabled` / `toggle` / `unsupported`）。关闭思考只对能力表声明支持的模型下发，
  且由「JSON 模式或用户显式配置」触发，禁止对所有模型无条件 `disable_thinking`。
- **输出预算**：`runtime.PROMPT_OUTPUT_BUDGETS` 给编辑修订/质量审查/标题等结构化阶段设置较小预算
  （`min(用户 max_tokens, 阶段预算)`），截断时由重试层抬高；编辑任务只要求局部修改，不要求返回全文。
- **审计**：`ModelCallRecord` 增加 `finish_reason` / `truncated` / `attempts`（每次尝试的 tokens、耗时、错误码），
  阶段 trace 的 `calls` 每次尝试一条，失败尝试保留 `error` 与原始输出。
- **测试**：`tests/test_ai_json_reliability.py` 18 项覆盖正常 JSON、截断 JSON、finish_reason=length、
  token 超限、Provider 异常（可重试/不可重试）、JSON 语法错误、重试成功、重试耗尽、
  按 Prompt 预算夹紧、能力表差异与 runtime 审计链。

## 段落级安全 Patch（generation/paragraph_patch.py）

- **唯一实现**：`paragraph_patch.py` 的 `index_paragraphs` / `apply_paragraph_patch` /
  `validate_patch_structure` 是编辑协议的单一来源；`apply_paragraph_edits` 检测到编辑项带
  `paragraph_id`/`operation` 时转交它，旧 `before` 协议与整篇 `content` 协议保留兼容。
- **稳定 paragraph_id**：按原文块序号生成 `p-001…`（生命周期内稳定，不按文本相似度猜段落）；
  插入块不分配可复用 id，章节重排后按文本回填 id。`WritingContext`/Prompt 的【段落清单】
  由 `paragraph_units_text` 输出 `[p-003] …`，模型只能引用清单里的 id。
- **协议**：`{"edits":[{"paragraph_id":"p-003","operation":"replace|insert|delete|rewrite_heading|no_change",
  "after":"…","anchor_paragraph_id":"仅 insert","position":"before|after","reason":"…"}]}`；
  不再要求模型回传修改前全文。
- **结构保护（应用后确定性校验，失败整批回滚）**：标题数量/层级序列不变（章节重排需显式
  `reorder_sections` 并保持标题集合）、未声明段落不得丢失、不得新增重复段落（≥20 字重复）、
  图片与链接标记不得丢失、代码围栏必须配对、正文不得无故缩短到 60% 以下；
  标题块只能 `rewrite_heading`（层级必须一致），代码块/标题块禁止删除，正文改写不得夹带新标题。
- **局部失败与回滚**：不存在的 id、空 `after`、非法操作只记录并跳过（不影响其他段落）；
  同一段落被重复编辑、结构校验失败时 `PatchResult.rolled_back=True` 且 `content` 保持原文，
  `issues` 带 code/message 供重新生成局部 Patch；`ParagraphEditResult` 增加
  `rolled_back`/`issues`，`stage_editorial_revision` 把拒绝原因写入任务 notes。
- **测试**：`tests/test_editorial_patch_safety.py` 12 项覆盖稳定 id、标题删除/层级改动、
  复制段落、段落丢失（旧整篇协议）、重复编辑、不存在的 id、空内容、图片/链接保护、
  锚点插入与禁止插入标题、部分成功部分失败。

## 字数策略：默认自由写作（generation/word_policy.py）

- **单一解析入口**：`word_policy.resolve_word_policy(config)` 返回 `WordPolicy(mode/target/minimum/maximum)`，
  四态 `free`（默认）/`target`/`range`/`platform_limit`；TaskConfig 新增 `word_mode`/`word_min`/`word_max`
  （旧 `target_words` 保留但默认只是提示与统计，不再强制）。
- **free 模式**：不向 Prompt 传任何固定字数（`word_guidance` 输出「不限字数」，`word_budget_text`
  输出「按内容需要，不设固定字数」，类型指引不出现「推荐字数」），大纲不把章节预算归一到目标总量
  （`plan_outline_progressively(normalize_budget=False)`），质量检查不产生任何字数 issue，
  也不因字数触发压缩/扩写或额外模型调用。
- **target/range 模式**：仅用户显式 `word_mode` 才启用；规划参考目标、初稿优先内容完整，
  质量检查产出 `below_target`/`too_short`/`over_target` 且全部为 warning，修复建议明确
  「内容完整可保留，只对确有遗漏/重复的局部调整」，禁止机械截断与为凑字数扩写。
- **platform_limit 模式**：`PLATFORM_WORD_LIMITS` 给出平台硬上限（x/twitter 280、weibo 2000），
  超出才产生 `platform_word_limit` blocker（无法发布），其余字数条件永远不阻断。
- **兼容**：`analyze_structure_quality` 只传 `target_words`（旧调用）时保持历史阈值；
  传入 `word_policy` 才用新语义。Stage/Prompt 统一取 `resolve_word_policy(config)`，
  不要在各阶段自行判断字数。
- **测试**：`tests/test_word_policy.py` 11 项覆盖默认 free 不传字数、target 1500、range 1000-2000、
  platform_limit 上限、3500 字不压缩、800 字不扩写、超出但有价值不截断、字数检查不影响其他质量检查、
  非法 word_mode 拒绝，以及管线级「free/target 两种 Prompt 与阶段输入」。
