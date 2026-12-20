# 文章类型与写作风格系统：架构分析与设计

> 状态：设计稿（待确认，未改代码）
> 范围：文章生成 Pipeline、大纲生成与审核、正文生成、Prompt 模板、作者风格配置、文章编辑与重新生成、质量审查
> 目标：让 MediaFlow AI 从「技术研究报告生成器」升级为「支持多种公众号创作风格的 AI 写作系统」，重点支持「公众号技术项目推荐」

---

## 0. 结论速览

1. 现有系统已经有一套**叙述类型**（`pipeline/narrative.py`，6 种）和一套**作者品牌/风格**（`author_brand` + `WritingContext` + `style/`），方向是对的，**不需要重建 Pipeline**。
2. 核心矛盾不是「没有类型」，而是：
   - **类型只影响提示词文字，不影响写作模板与结构契约**：写作模板按 `mode` 选（`WRITING_TEMPLATE_BY_MODE`），同一 mode 下所有类型共用 `article.j2`/`technical.j2`；大纲 `section_role` 写死为研究报告六角色；质量审查清单是技术报告口径。
   - **类型定义字段不全**：缺少目标读者/写作目的/语言表达特征/开头结尾策略等显式字段（部分散落在 profile 里但语域单一），没有「技术教程 / 产品体验分享 / 行业热点解读（公众号）/ 技术项目推荐（公众号）」的差异化 profile。
   - **作者风格只有布尔级「口语化」**，缺少口语化程度、段落长度、Emoji 程度、比喻/反问倾向、观点强度、通俗程度等结构化字段，无法稳定渲染为可执行约束，也无法被质量审查校验。
   - **类型/风格作用域口径分裂**：`style/common.normalize_article_type` 只认 `technical/project_intro/opinion`，`branding/config.ARTICLE_TYPES` 混列新旧值，`narrative.py` 又有一套 6 种 key，同一篇文章在不同表里可能存不同字符串。
   - **Pipeline 缺三个环节**：基于素材的「文章类型识别」、大纲之后的「定向研究」、正文之后的「风格润色」。
3. 推荐方案：**新增 `pipeline/article_types.py` 作为文章类型唯一事实来源（6 个主类型 + 2 个保留扩展类型 + 旧 key 别名）**；**扩展 `author_brand` 的结构化风格字段**；**复用现有 17 个阶段**，只新增 3 个轻量阶段（`article_type_selection`、`targeted_research`、`style_polish`），旧 run 可恢复、旧风格规则按别名继续命中、无新数据库表、无强制迁移。

---

## 1. 当前架构分析

### 1.1 现状盘点（基于最新代码）

#### A. 生成 Pipeline（`backend/mediaflow/pipeline/`）

`STAGE_SEQUENCE`（`stages.py`）共 17 个阶段：

```
source_analysis(本地) → understand → source_research → fact_extraction
→ angle_selection → editorial_brief → outline → outline_review
→ writing → article_assembly(本地) → title_generation
→ quality_review → editorial_quality_review(本地) → quality_revise
→ deai → technical_review(本地) → final_validation(本地)
```

- 编排/取消/恢复在 `runner.py`；阶段实现全部在 `stages.py`（5168 行）；阶段结果经 `StageRecorder` 短事务落库；AI 调用期间不持有事务。
- `create_run`（`services/pipeline_service.py`）在创建时用**确定性规则** `resolve_narrative_type()` 固化 `config_snapshot["narrative_type"]` 与 `writing_context` / `author_brand_snapshot`。
- 所有阶段的 Prompt 渲染都经 `PromptManager.render()`：`.j2` 文件为基线，DB `prompt_templates` 覆盖优先，版本自增留历史；模板首行 `[mediaflow-stage:xxx]` 供 `MockProvider`/测试路由。

#### B. 大纲生成与审核

- `stage_editorial_brief` 产出 10 字段 `EditorialBrief`（core_question/target_reader/reader_pain/central_thesis/key_evidence/competing_view/author_insight/article_angle/excluded_topics/article_value）。
- `_generate_outline` + `validate_outline`（`validators.py`）强制每章携带：`section_role`（仅 `background/principle/implementation/comparison/evaluation/conclusion`）、`section_purpose`、`research_question/main_question`、`key_claims`、`required_evidence`、`must_study`、`allowed_evidence`、`new_information`、`information_gain_target`、`previous_section_dependency`、`depends_on`、`avoid_repeating`、`author_analysis`、`fact_ids` 等。
- `_finalize_outline_research` 合并同题章节并 `build_section_research_plan`；`stage_outline_review` 用 `analyze_outline_quality` 做确定性检查（README 目录翻译、研究问题重复、标题句式、偏离 brief 等）再交模型审稿，不通过可自动重写。

#### C. 正文生成

- 写作模板选择：`WRITING_TEMPLATE_BY_MODE = {"creative": "article", "faithful": "faithful", "technical": "technical", "summary": "summary"}`（`pipeline/prompts.py`）——**只按 mode，不按文章类型**。
- `article.j2`：115 行，开头即「你是资深技术作者，正在按大纲逐章写作」，以事实清单/本章职责/EditorialBrief/叙述指引/作者上下文/风格画像/11 条写作红线/11 条 Markdown 规范为主体。
- `technical.j2`：写死「你是资深开发者技术作者，正在写一篇 GitHub 开源项目的技术深度解析」。
- 逐章写作：每章注入 `narrative_guidance`、`section_narrative_guidance`、`writing_context`、`style_context`、`style_rules`、`section_source_evidence`（`section_evidence.py` 检索源码摘录）、`facts`（按章节筛选）等；写后由 `article_assembly` 确定性插图并应用作者固定开头/结尾/签名。

#### D. Prompt 模板（`backend/mediaflow/prompts/`，24 个 `.j2`）

- 每阶段一个模板；写作 4 个（article/technical/faithful/summary）。
- 已有叙述类型变量：`narrative_guidance`（`angle.j2` / `editorial_brief.j2` / `outline.j2` / `article.j2` / `technical.j2` / `quality_review.j2` / `quality_revise.j2`）。
- **DB 覆盖层会遮蔽 `.j2` 修改**（AGENTS.md 已有踩坑记录）：改模板文件后必须 PUT `/api/v1/prompts/{key}`，否则线上仍用旧模板。

#### E. 作者风格配置

- `author_brand`（settings JSON，无独立表）：`branding/config.py` 的 `AUTHOR_BRAND_DEFAULTS` 约 40 个字段，分身份/表达个性/文章习惯/品牌模板/默认平台与类型；支持 `platform_overrides / article_type_overrides / article_overrides` 四层覆盖（`resolve_author_brand`）。
- 当前字段：
  - 身份：author_name / author_bio / author_positioning / author_domains / target_readers / author_signature / avatar_url
  - 表达：tone / first_person_style / opinion_style / technical_depth / judgment_tendency / topic_angle_preference / technical_focus / opinion_formation / organization_style / allow_colloquial(bool)
  - 习惯：opening_habit / body_organization / ending_habit / title_preference / paragraph_length / heading_style / emphasis_style / visual_habits
  - 模板：opening_template(+enabled/auto_apply) / ending_template(+enabled/auto_apply) / signature_template(+enabled)
- `WritingContext`（`branding/writing_context.py`）把有效配置渲染为六块注入 Prompt：作者身份 / 写作个性 / 文章习惯 / 作者风格决策 / 作者品牌 / 模式边界 / 本章定位；全空时返回空串（未配置零影响）。
- 风格学习系统（`style/` + `branding/learning*.py`）：`StyleRule`（6 类）按 `platform`/`article_type` 作用域注入（`StyleContextBuilder`，≥0.6 置信度、≤12 条/1200 字、示例 ≤4 段/1500 字），终稿确认只产提案，采纳才生效。

#### F. 文章编辑与重新生成

- 人工编辑：`PATCH /api/v1/articles/{id}`（乐观锁 `expected_updated_at` / `expected_version_no`），版本留档。
- 整篇重产：`POST /pipeline/runs/{id}/regenerate` → `regenerate_run()` 新建 run 全链路重跑、写回同一文章新版本；**只允许覆盖 `instruction` 与 `target_words`**，沿用原 `article_type`/`platform`/风格快照；模型取当前 AI 设置。
- 断点续跑：`resume_run(run_id, from_stage)`；单章重生成：`regenerate_section`（`extra.regen_section` + 从 writing 恢复）；大纲人工编辑：`edit_outline`（丢弃 outline 之后阶段，从 writing 继续）。
- 段落级辅助：`ai_service.assist_paragraph` + `paragraph_assist.j2`，当前只注入 `style_context`（且构建时未传 `article_type`），**未注入文章类型与作者风格配置**。
- 质量修复：`QualityService`（evaluate → revise → accept/reject）与 `deai`（analyze → rewrite → apply/undo）均有 FactSnapshot/guard 保护。

#### G. 质量审查

- 生成管线内：`quality_review`（AI，17 项检查 + Claim 建账）→ `editorial_quality_review`（确定性：重复/信息增量/论证/完整性/AI 模板化）→ `quality_revise`（按问题清单修订，事实保护）→ `deai`（去 AI 味，分块 ≤1800 字、FactSnapshot + `deai_guard`）→ `technical_review`（确定性事实审查）→ `final_validation`（汇总 checks、参考来源、标点规范化、品牌重排）。
- 文章级：`quality/deterministic.py`（10 维分 + 问题）、`quality/ai_review.py`（AI 只报问题不改稿，摘录需逐字存在）。
- `whole_article.py` 的 `build_whole_article_review` 做跨章节整体阅读检查，`_NARRATIVE_SIGNALS` 对 6 种叙述类型有各自关键词信号。

### 1.2 当前架构问题（按影响排序）

| # | 问题 | 证据（文件/函数） | 对「公众号技术项目推荐」的影响 |
|---|---|---|---|
| 1 | **写作模板按 mode 选，不按文章类型选** | `pipeline/prompts.py::WRITING_TEMPLATE_BY_MODE`；`stages.stage_writing` 调 `writing_template_key(ctx.mode)` | `project_intro` 与 `github_deep_dive` 在 creative 下共用 `article.j2`、technical 下共用 `technical.j2`，类型差异只剩一段 `narrative_guidance` 文本，无法产生真正不同的结构/语言/叙事 |
| 2 | **类型 profile 语域单一、字段不全** | `pipeline/narrative.py::_PROFILES`；`project_intro` 是「决策者评估是否采用」的克制技术语域；无「技术教程 / 产品体验分享 / 行业热点解读（公众号）/ 项目推荐」profile | 缺少目标读者、写作目的、语言表达特征、Emoji/段落节奏/标题策略/技术通俗度等类型级定义；`project_intro` 的 `technical_focus` 仍含「部署/接入前提、维护成本」等研究报告项 |
| 3 | **大纲章节角色写死为研究报告骨架** | `validators.validate_outline` 的 `section_role` 六选一；`outline.j2` 要求每章 research_question/key_claims/required_evidence/author_analysis 等完整契约 | 公众号常用的 hook/pain_point/reveal/highlight/use_case/limitation/verdict、tutorial 的 step/verification、experience 的 scenario/pros_cons 角色无处安放；短小精悍的推荐文被强行写成研究任务书 |
| 4 | **作者风格缺结构化表达维度** | `branding/config.py` 只有 `allow_colloquial` 布尔；`paragraph_length`/`title_preference`/`technical_depth` 为自由文本 | 无法表达「口语化程度 / Emoji 使用程度 / 比喻和反问倾向 / 观点表达强度 / 技术解释通俗程度」，Prompt 里只能靠模型自由发挥，质量审查也无法校验 |
| 5 | **文章类型作用域口径分裂** | `style/common.normalize_article_type` 仅 3 个别名；`branding/config.ARTICLE_TYPES` 混列 6+5；`narrative.py` 另一套 6 种 key；`article.article_type` / `run.config_snapshot.article_type` / `narrative_type` / `StyleRule.article_type` / `FinalDraft.article_type` 各自为政 | `technical` 在 narrative 里映射 `github_deep_dive`，在 style 里保持 `technical`；同一篇文章的规则/语料/类型覆盖可能错配或漏命中 |
| 6 | **缺「文章类型识别」环节，默认值偏研究报告** | `create_run` 确定性 `resolve_narrative_type`；GitHub 素材/technical 模式默认 `github_deep_dive`，creative 默认 `project_intro` | 用户不显式选类型时几乎不会得到「公众号项目推荐」；没有基于素材理解的自动识别与 type_fit 提示 |
| 7 | **定向研究时机与内容不匹配类型** | `source_research` 在 understand 后、fact_extraction 前，固定 7 维源码研究（`pipeline/research.py`、`sources/github/research.py`）；逐章研究计划与 `section_source_evidence` 只在 writing 内部隐式检索 | 项目推荐类文章被要求做 7 维源码审计（过重且关注点错）；大纲确定后才真正知道每章要什么证据，却没有独立「定向研究」产出可审计的章节证据包 |
| 8 | **正文后没有风格润色阶段** | 只有 `quality_revise`（只改问题清单）与 `deai`（去套话，不增风格）；`article.j2` 11 条红线以「禁止」为主 | 口语化、短段落、Emoji、反问/比喻、通俗解释、明确观点收尾无法系统性落地到全文 |
| 9 | **质量审查用技术报告口径评判公众号文章** | `quality_review.j2` 17 项；`quality/deterministic.py::MECHANICAL_HEADING_RE` 把「为什么…/如何…/什么是…」判为机械章节；`editorial_quality.py` 信息增量/重复规则；`whole_article.py` 模板化开头检测 | 问句式小标题、短段落、反复强调核心卖点可能被误判；缺少风格合规检查（段落长度、Emoji 密度、口语度、观点强度、通俗度） |
| 10 | **事实红线与风格目标张力未建模** | `article.j2` 红线 1「禁止虚构个人经历与使用体验」；`validators.detect_experience_fabrication` | 「用读者熟悉的生活场景/痛点开头」「产品体验分享」容易滑向虚构亲历；需要明确区分「泛化读者场景（允许）」与「作者亲历（禁止，素材无依据时）」 |
| 11 | **重产不能换类型/风格** | `pipeline_service.regenerate_run` 仅 `instruction/target_words` 可覆盖 | 同一份 OpenIDEA 素材要生成两篇文章需手工建两次 run；缺「同素材换类型重产并保留版本对比」的一等入口 |
| 12 | **段落辅助/编辑缺类型与风格上下文** | `ai_service.assist_paragraph` 只传 `style_context`，且 `StyleContextBuilder.build` 未传 `article_type` | 编辑器里「润色/调整语气」不会遵守当前文章类型与作者风格配置 |
| 13 | **Prompt 单模板耦合 + DB 覆盖治理** | 每阶段 1 模板；`.j2` 改动被 DB 覆盖遮蔽 | 若靠复制大模板实现类型差异，模板会迅速膨胀且难以维护；需「Python 渲染结构化指引块 + 少量类型化模板」 |

---

## 2. 新的架构设计

### 2.1 总原则

1. **文章类型决定「怎么组织」**：目标读者、写作目的、推荐叙事结构（可选流向，非固定模板）、开头/结尾策略、正文组织方式、技术内容深度、语言表达特征、章节角色词表、定向研究关注点、审查清单、写作模板。
2. **作者风格决定「怎么表达」**：作者名称、固定开场白/结尾、口语化程度、段落长度偏好、Emoji 程度、标题/小标题风格、比喻与反问倾向、观点表达强度、技术解释通俗程度、以及既有的语气/人称/关注细节等自由文本字段。
3. **冲突优先级（确定性渲染进 Prompt）**：
   `事实与证据边界（最高） > 文章类型（结构/内容取舍/深度） > 作者风格（语气/节奏/排版/首尾） > 平台排版`
4. **不写死结构**：类型 profile 的 `narrative_structure` 明确标注为「推荐流向（可按素材增删/调序）」，`fixed_section_template=False`；大纲只校验「角色属于该类型词表或旧六角色」，不要求角色齐全。
5. **复用优先**：复用 `narrative.py` 的规划/渲染模式、`WritingContext`、`PromptManager`、`stage_*` 阶段契约、`section_evidence`、`editorial.build_section_research_plan`、`deai_guard`/FactSnapshot、`style/compare_metrics` 度量、`MockProvider` 阶段感知机制。

### 2.2 文章类型注册表（`pipeline/article_types.py`，唯一事实来源）

#### 2.2.1 类型清单

**六个主类型（需求要求）** + 两个保留扩展类型（现有能力不丢）：

| key | 中文名 | 写作目的（一句话） | 目标读者 | 技术深度 | 章节角色词表（可选） | 写作模板 |
|---|---|---|---|---|---|---|
| `project_recommendation` | 技术项目推荐 | 3 分钟讲清「解决什么烦恼、2-3 个亮点、值不值得试」 | 公众号开发者/技术爱好者/选工具的一线工程师 | 通俗（类比优先，最多 1-2 处轻量示例，不贴大段源码） | hook / pain_point / reveal / highlight / use_case / limitation / verdict | `article_recommend` |
| `tutorial` | 技术教程 | 让读者照着步骤做成，并知道哪里会踩坑 | 想动手复现/上手的开发者 | 实操级（命令/配置/代码准确，原理点到为止） | outcome / prerequisites / step / verification / troubleshooting / next_steps | `article_tutorial` |
| `deep_analysis` | 技术深度分析 | 解释关键设计如何实现、代价与边界，区分事实/推断/自述 | 想理解实现细节/架构取舍的工程师、技术决策者 | 深入（源码路径/函数/调用链/测试数据） | background / principle / implementation / comparison / evaluation / conclusion | `technical`（现有） |
| `hot_take` | 行业热点解读 | 看懂「发生了什么、为什么现在发生、跟我什么关系、接下来看什么」 | 关注行业动态的从业者/公众号读者 | 适中（够理解即可，不堆源码） | signal / timeline / drivers / impact / counterpoint / watchlist | `article`（现有，配类型指引） |
| `opinion_commentary` | 个人观点评论 | 亮明有边界的判断，给出推理并回应反方 | 想听独立判断而非资料汇总的读者 | 视选题，适中 | thesis / reasoning / counterpoint / boundary / conclusion | `article`（现有，配类型指引） |
| `product_experience` | 产品体验分享 | 用具体任务场景讲清「用它做了什么、爽在哪、坑在哪、适合谁」 | 在评估是否使用某产品/工具的人 | 通俗偏实用 | scenario / first_look / highlights / drawbacks / verdict | `article_recommend`（复用推荐骨架 + 类型指引） |
| `technical_explainer`（保留） | 技术原理解释 | 讲清概念/机制为什么存在、如何运作、何时失效 | 学习者 | 适中偏深 | background / principle / implementation / comparison / evaluation / conclusion | `article` |
| `product_comparison`（保留） | 产品和竞品对比 | 按明确维度比较差异、代价与选择条件 | 选型决策者 | 适中 | background / principle / implementation / comparison / evaluation / conclusion | `article` |

#### 2.2.2 每个类型的定义字段（`ArticleTypeProfile`，dataclass + dict 导出）

```python
@dataclass(frozen=True)
class ArticleTypeProfile:
    key: str
    label: str
    short_label: str
    description: str
    target_reader: str            # 目标读者
    writing_purpose: str          # 写作目的
    narrative_structure: tuple[str, ...]   # 推荐叙事结构（可选流向，不是固定章节模板）
    opening_strategies: tuple[str, ...]    # 开头策略
    body_organization: tuple[str, ...]     # 正文组织方式
    technical_depth: str          # 技术内容深度：plain / practical / balanced / deep / source
    technical_depth_guidance: str
    language_features: tuple[str, ...]     # 语言表达特征（类型基线，不含个人化程度）
    closing_strategies: tuple[str, ...]    # 结尾策略
    avoid: tuple[str, ...]
    section_roles: dict[str, str]          # 角色 key -> 说明（允许自由使用旧六角色）
    role_to_legacy: dict[str, str]         # 新角色 -> 旧六角色（供现有确定性分析器复用）
    research_focus: tuple[str, ...]        # 定向研究关注点
    research_dimensions: tuple[str, ...]   # 对应 GitHub 7 维的子集；空=不要求源码研究
    review_checklist: tuple[str, ...]      # 质量审查专属检查项
    outline_guidance: str                  # 章节数量/篇幅/组织建议
    default_expression: dict[str, str]     # 类型级默认表达基线（被作者风格显式值覆盖）
    brief_extensions: tuple[str, ...]      # EditorialBrief 扩展字段（如 reader_hook/highlight_points/verdict）
    writing_template: str                  # 写作模板 key
    fixed_section_template: bool = False
    version: str = ARTICLE_TYPE_REGISTRY_VERSION
```

**「技术项目推荐」示例（关键内容）**：

- target_reader：`对新技术/开源项目好奇的开发者、技术爱好者，以及正在找工具解决具体问题的一线工程师；公众号碎片化阅读场景`
- writing_purpose：`让读者在 3 分钟内判断：这个东西解决我什么烦恼、最吸引人的 2-3 个点是什么、值不值得点开 README 试一下`
- narrative_structure（推荐流向，可增删）：
  1. 读者熟悉的场景/工作痛点钩子（不铺陈行业背景）
  2. 项目亮相：一句话定位 + 它不是什么
  3. 核心亮点 2-3 个：每个 = 功能 + 证据/数字 + 使用场景
  4. 上手门槛与真实限制（安装/依赖/已知问题）
  5. 明确观点收尾：适合谁试、先验证什么
- opening_strategies：`从读者熟悉的日常场景/工作痛点切入（"你有没有遇到过…"）`；`从一个反常识现象或具体工作画面切入`；`直接抛出项目解决的那个具体麻烦`；禁止「随着…的发展」「在当今…」
- body_organization：`1-3 句成段的短段落`；`每节只讲一个亮点，小标题口语化（可用问句/短句）`；`亮点用"场景→怎么做→好处/代价"展开`；`技术原理用类比或一句话讲清，最多 1-2 处轻量命令/代码`；`关键数字来自事实清单，不堆参数表`
- technical_depth：`plain`（通俗：术语首次出现用一句人话解释；不贴源码路径/调用链；需要证据时给数字或结果而不是实现细节）
- language_features：`口语化、第二人称"你"、短句、适度反问与比喻、少量 Emoji 点缀小标题/要点、少用书面连接词`
- closing_strategies：`明确判断：如果你正在…值得试；如果你…先等等`；`给一个可执行的下一步（看 demo / 跑最小示例 / 核对某个限制）`；不写空洞升华与"未来可期"
- avoid：`论文式摘要与行业背景铺陈`、`按 README 功能清单逐项翻译`、`堆砌源码路径/架构术语`、`每节结尾强行总结`、`夸大"颠覆/革命性/吊打"`、`虚构作者亲历`
- research_focus：`项目定位与目标用户`、`亮点功能及其可核对证据`、`典型使用场景`、`上手步骤/依赖/安装成本`、`限制与已知问题`、`与替代做法的差异`
- research_dimensions：`项目定位和功能`、`项目成熟度和已知限制`（可选 `插件与扩展机制`），不要求 7 维全开
- review_checklist：`开头 3 句内是否出现场景/痛点钩子`、`核心亮点是否 ≤3 个且每个带证据或数字`、`是否通俗（有无未解释术语/大段源码/调用链）`、`段落是否短、小标题是否易扫读`、`Emoji/反问/比喻是否符合配置程度`、`数字是否都能在事实清单找到`、`是否有明确推荐判断与适合人群`、`是否出现 AI 套话或论文腔`
- default_expression：`{"colloquial_level": "casual", "paragraph_length_pref": "short", "emoji_level": "sparse", "rhetorical_question_tendency": "occasional", "metaphor_tendency": "occasional", "technical_accessibility": "plain", "opinion_strength": "measured"}`（作者显式配置覆盖）
- brief_extensions：`reader_hook`、`highlight_points`、`verdict`
- writing_template：`article_recommend`

其余类型同样按 8 项定义（目标读者/写作目的/推荐叙事结构/开头策略/正文组织/技术深度/语言表达特征/结尾策略）填写，保证两两可区分（测试断言字段集合两两不同）。

#### 2.2.3 旧 key 别名与兼容

```python
ARTICLE_TYPE_ALIASES = {
    # 旧 project_intro 系 → project_recommendation
    "project_intro": "project_recommendation", "project-introduction": "project_recommendation",
    "project": "project_recommendation", "intro": "project_recommendation",
    "overview": "project_recommendation", "项目介绍": "project_recommendation",
    "技术项目介绍": "project_recommendation", "产品介绍": "project_recommendation",
    # 旧深挖系 → deep_analysis
    "github_deep_dive": "deep_analysis", "github-deep-dive": "deep_analysis",
    "github_analysis": "deep_analysis", "deep_dive": "deep_analysis",
    "deep_dive_analysis": "deep_analysis", "tech_analysis": "deep_analysis",
    "technical": "deep_analysis", "technical_analysis": "deep_analysis",
    "deep_review": "deep_analysis", "技术深度分析": "deep_analysis",
    "开源项目深度分析": "deep_analysis", "github 开源项目深度分析": "deep_analysis",
    # 教程 / 原理解释
    "tutorial": "tutorial", "教程": "tutorial", "技术教程": "tutorial", "入门教程": "tutorial",
    "technical_explainer": "technical_explainer", "explainer": "technical_explainer",
    "how_it_works": "technical_explainer", "技术原理解释": "technical_explainer",
    "技术原理": "technical_explainer", "原理解释": "technical_explainer",
    # 对比（保留）
    "product_comparison": "product_comparison", "comparison": "product_comparison",
    "compare": "product_comparison", "versus": "product_comparison", "vs": "product_comparison",
    "产品和竞品对比": "product_comparison", "产品对比": "product_comparison",
    "竞品对比": "product_comparison", "选型对比": "product_comparison",
    # 热点 / 观点 / 体验
    "industry_trend": "hot_take", "industry-trend": "hot_take", "trend": "hot_take",
    "trend_analysis": "hot_take", "industry": "hot_take", "news_brief": "hot_take",
    "news": "hot_take", "行业趋势分析": "hot_take", "行业趋势": "hot_take",
    "趋势分析": "hot_take", "行业热点解读": "hot_take", "热点解读": "hot_take",
    "personal_opinion": "opinion_commentary", "opinion": "opinion_commentary",
    "personal": "opinion_commentary", "commentary": "opinion_commentary",
    "story": "opinion_commentary", "个人观点文章": "opinion_commentary",
    "个人观点": "opinion_commentary", "观点文章": "opinion_commentary",
    "观点评论": "opinion_commentary", "个人观点评论": "opinion_commentary",
    "product_experience": "product_experience", "产品体验": "product_experience",
    "体验分享": "product_experience", "产品体验分享": "product_experience",
    "上手体验": "product_experience", "review": "product_experience",
}
```

- `normalize_article_type(raw)` 返回 canonical key（未知非空值返回 `""`，不静默透传，避免脏作用域）。
- `article_type_scope_values(key)` 返回 `(canonical, *旧别名)`，供 `style/`、`branding/` 查询时做 `IN` 扩展：**旧 `StyleRule.article_type="project_intro"` 与 `FinalDraft.article_type="github_deep_dive"` 不需要数据迁移也能命中新类型文章**；新写入统一存 canonical key。
- `narrative.py` 保留旧常量/函数名作为兼容薄封装（`resolve_narrative_type` 委托 `resolve_article_type`，`build_narrative_plan`/`render_narrative_guidance` 委托新函数），旧 run 恢复时 `normalize_narrative_type` 自动归一到新 key。
- 默认推断（LLM 不可用/离线）：`mode=technical` 或 GitHub 素材 + `technical` → `deep_analysis`；`mode=creative` → `project_recommendation`；`mode=summary` → `technical_explainer`；`mode=faithful` → `project_recommendation`（但写作走 faithful 模板）。

### 2.3 作者风格配置模型

#### 2.3.1 新增结构化字段（存入 `settings.author_brand`，加入 `_TEXT_FIELDS` 自动支持分层覆盖）

| 字段 | 取值（空=未配置，不注入） | 渲染为可执行约束示例 |
|---|---|---|
| `colloquial_level` | `formal` 书面克制 / `semi_formal` 自然书面 / `casual` 轻松口语 / `very_casual` 强口语聊天感 | casual：`可用"你/其实/说白了/我猜"等口语词，少用书面连接词；不用网络烂梗` |
| `paragraph_length_pref` | `short` 1-3 句/段 / `medium` 3-5 句/段 / `long` 5 句以上 | short：`每段 1-3 句，关键判断可独立成段；避免超过 4 行的段落` |
| `emoji_level` | `none` / `sparse` 每 2-3 节 1 个 / `moderate` 每节 1-2 个 / `heavy` 大量 | sparse：`整篇 2-4 个 Emoji，只放在小标题或要点开头，不放在正文句中`；none：`全文不使用 Emoji` |
| `heading_style_pref` | `question` 问句 / `short_punchy` 短句口语 / `descriptive` 说明式 / `mixed` | question：`小标题优先用短问句（不超过 14 字），避免每节都用同一句式` |
| `metaphor_tendency` | `none` / `occasional` / `frequent` | occasional：`每 2-3 节可用 1 个生活化比喻解释抽象概念，比喻不能改变事实含义` |
| `rhetorical_question_tendency` | `none` / `occasional` / `frequent` | occasional：`每节最多 1 个反问/设问，用于引出下文，不要连续追问` |
| `opinion_strength` | `neutral` 克制 / `measured` 有明确判断 / `assertive` 鲜明 / `provocative` 尖锐 | measured：`在适合人群/取舍处给出明确判断，但用"更适合/不太建议"等有边界的措辞` |
| `technical_accessibility` | `plain` 通俗类比 / `balanced` 术语首次解释 / `technical` 面向同行 / `expert` 源码协议级 | plain：`术语首次出现用一句人话或类比解释；不假设读者读过源码` |
| `title_style_pref` | `curiosity` / `benefit` / `contrarian` / `question` / `howto` / `story` | 供 `titles.j2` 参考的标题风格偏好（不硬性限制候选多样性） |

**保留现有字段**：`author_name`、`opening_template/opening_enabled/auto_apply_opening`、`ending_template/ending_enabled/auto_apply_ending`、`signature_template/signature_enabled`、`tone`、`first_person_style`、`opinion_style`、`technical_depth`、`judgment_tendency`、`topic_angle_preference`、`technical_focus`、`opinion_formation`、`organization_style`、`opening_habit`、`body_organization`、`ending_habit`、`title_preference`、`paragraph_length`、`heading_style`、`emphasis_style`、`visual_habits`、`allow_colloquial`。

兼容规则：
- 新旧同义字段并存时：**新结构化字段优先**，旧自由文本字段作为补充说明追加（例如 `paragraph_length` 与 `paragraph_length_pref` 同时存在时，pref 生成硬约束，自由文本作为备注）。
- 新字段默认空串 → `WritingContext.render()` 不输出对应行，**未配置零影响**（保持现有升级兼容红线）。
- `allow_colloquial=true` 且未设 `colloquial_level` → 视作 `semi_formal`/`casual` 之间的兼容提示（保留旧行为）。

#### 2.3.2 有效风格合成（`resolve_effective_style(type_profile, author_brand)`）

```
effective_style[field] = author_brand[field]（非空时） else type_profile.default_expression[field] else ""
```

- 结果记录每字段来源（`source: "author" | "type_default" | "unset"`），随 run 快照落库，可追溯。
- 渲染为两块（保持旧块不破坏现有测试）：
  - `WritingContext.render()` 追加 `【作者风格表达约束（结构化）】`（只渲染显式配置的作者字段）；
  - 新 `render_style_guidance(effective_style, author_brand)` 生成 `【本篇表达基线（类型默认 + 作者覆盖）】`，供写作/润色/审查使用。

#### 2.3.3 风格与类型分离的接口约定

```python
# branding/style_profile.py（新）
STYLE_PROFILE_FIELDS: tuple[tuple[str, str, dict[str, str]], ...]  # 字段、中文名、取值标签
def normalize_style_profile(raw: dict) -> dict          # 只保留合法枚举值
def resolve_effective_style(type_profile, author_brand) -> dict  # {values, sources}
def render_style_guidance(effective: dict) -> str        # 确定性文本块（≤700 字）
def style_compliance_checks(content, effective) -> dict  # 段落长度/Emoji/问句标题/口语标记等确定性指标
```

### 2.4 Prompt 组织方式

#### 2.4.1 分层：Python 渲染结构化指引 + 精简模板

| 层 | 产出 | 说明 |
|---|---|---|
| 类型指引层 | `article_types.render_article_type_guidance(plan)` → `article_type_guidance` | 目标读者 / 写作目的 / 推荐叙事流向（非固定）/ 开头策略 / 正文组织 / 技术深度 / 语言特征 / 结尾策略 / 避免 / 章节角色词表 / 章节组织建议；≤900 字 |
| 风格指引层 | `style_profile.render_style_guidance(effective)` → `author_style_guidance` | 口语化/段落/Emoji/标题/比喻/反问/观点强度/通俗度，每条都是可执行约束；≤700 字 |
| 审查清单层 | `article_types.review_checklist(plan)` + 通用事实项 + `style_compliance_checks` 结果 → `review_checklist` | 按类型给专属审查项，事实审查项共用 |
| 模板层 | `.j2` 只负责阶段任务、JSON schema、变量占位 | 写作模板按 `(mode, article_type)` 选择，新增 2 个公众号模板 |

**关键兼容技巧**：旧模板变量 `narrative_guidance` 继续传入（值 = 新 `article_type_guidance`），这样即使数据库里已有旧版覆盖模板（只含 `{{ narrative_guidance }}`），新类型指引仍能生效；新增变量在旧模板中不出现也无害。

#### 2.4.2 模板选择规则（`pipeline/prompts.py`）

```python
WRITING_TEMPLATE_BY_MODE = {  # 保留兜底
    "creative": "article", "faithful": "faithful",
    "technical": "technical", "summary": "summary",
}
WRITING_TEMPLATE_BY_TYPE = {  # 仅对 creative 生效；faithful/summary 永远按 mode
    "project_recommendation": "article_recommend",
    "product_experience": "article_recommend",
    "tutorial": "article_tutorial",
    "deep_analysis": "technical",
}
async def writing_template_key(self, mode: str, article_type: str = "") -> str:
    if mode == "creative":
        canonical = normalize_article_type(article_type)
        return WRITING_TEMPLATE_BY_TYPE.get(canonical, "article")
    return WRITING_TEMPLATE_BY_MODE.get(mode, "article")
```

新模板 key（`article_recommend`、`article_tutorial`）是新文件，首次访问自动 seed 为 DB v1，不受历史覆盖影响。

#### 2.4.3 新/改模板清单与变量契约

| 模板 | 类型 | 新增/变化变量 | 要点 |
|---|---|---|---|
| `article_type_select.j2`（新） | 新阶段 | `title/summary/key_points/target_audience/source_type/source_has_code/author_preference/user_requirements/article_types_catalog` | 输出 JSON：`article_type/confidence/rationale/alternatives/type_fit_notes`；只允许注册表内 key |
| `article_recommend.j2`（新） | 写作（推荐/体验） | 复用写作变量 + `article_type_guidance` + `author_style_guidance` + `targeted_evidence` | 正向写法为主：开头钩子示例、短段落、小标题、Emoji 规范、通俗解释、反问/比喻、观点收尾；事实红线压缩为不可突破清单（数字只来自事实清单、不虚构亲历、不自行插图、标准 Markdown、保留 ::: 块规则） |
| `article_tutorial.j2`（新） | 写作（教程） | 同上 | 步骤化：前置条件→每步目标/命令/验证→常见坑→下一步；代码块与命令只能来自素材/事实清单 |
| `style_polish.j2`（新） | 新阶段 | `content/article_type_guidance/author_style_guidance/facts_guard/style_rules/chunk_index/chunk_total` | 只改表达不改事实：重排段落、加口语/反问/比喻/Emoji/小标题、收紧开头钩子与观点收尾；禁止新增素材外数字/个人经历；保留图片行、代码、`:::` 块、Markdown 结构 |
| `angle.j2` / `editorial_brief.j2` | 改 | + `article_type_guidance` + `author_style_guidance`；`brief_extensions` 条件字段 | 角度与 brief 按类型差异化；brief 扩展 `reader_hook/highlight_points/verdict`（仅类型声明时请求） |
| `outline.j2` / `outline_review.j2` | 改 | + `article_type_guidance` + `section_roles_catalog` + `review_checklist` | 章节角色从类型词表选择，不要求齐全；结构不写死；审查按类型清单 |
| `article.j2` / `technical.j2` | 改 | + `article_type_guidance` + `author_style_guidance` + `targeted_evidence` | 把「类型决定写法」写进正文要求；去掉 technical.j2 写死的「GitHub 深度解析」表述，改为按类型指引 |
| `quality_review.j2` / `quality_revise.j2` | 改 | + `article_type_guidance` + `author_style_guidance` + `review_checklist` | 审查项分型；修订保留类型与风格差异；不得把公众号文章改回报告腔 |
| `titles.j2` | 改 | + `article_type_guidance` + `title_style_pref` | 标题风格贴合类型与作者偏好，保留事实数字红线 |
| `source_research.j2` | 改 | + `research_tasks`（按类型子集） | 仅执行类型需要的研究维度 |
| `deai.j2` / `deai_rewrite.j2` | 改 | + `style_preservation` 说明 | 去套话但不得删除口语化表达、Emoji、短段落节奏、反问/比喻与作者观点块 |
| `paragraph_assist.j2` | 改 | + `article_type_guidance` + `author_style_guidance` | 编辑器段落润色遵守当前类型与作者风格 |
| `understand.j2` | 改（可选） | 可选输出 `reader_scenarios / standout_features / usage_scenarios / quick_start` | 均为可选字段、缺失不报错，为推荐/教程/体验类提供素材理解线索 |

#### 2.4.4 治理

- 新模板 key 自动入库，无需迁移；改既有模板后必须同步 DB 覆盖层——新增 `scripts/sync_prompts.py`（列出文件与 DB 差异，`--key`/`--all` 显式同步，`--force` 覆盖用户改动），并在文档/AGENTS 中注明。
- `PromptManager.render` 继续 `ChainableUndefined`，所有新增变量在模板中用 `{% if %}`/`default` 保护，旧 DB 覆盖模板渲染不报错。
- `MockProvider` 按 `[mediaflow-stage:...]` 路由：新增 `_article_type_select`、`_style_polish`；`_outline`/`_writing`/`_editorial_brief`/`_angle` 按新类型输出可区分的确定性内容（保持数值从 Prompt 素材回填的性质）。

---

## 3. Pipeline 改造方案

### 3.1 目标链路 vs 现有阶段映射

| 目标环节 | 现有阶段 | 改造 |
|---|---|---|
| 素材理解 | `source_analysis` + `understand` + `fact_extraction`（+ `source_research`） | 保留；`understand` 可选扩展读者场景/亮点字段；`source_research` 改为**按类型**决定维度/是否运行 |
| 文章类型识别 | `create_run` 确定性 `resolve_narrative_type` | **新增 `article_type_selection` 阶段**（understand 之后）：显式类型→零 LLM 校验并固化；`auto`/空→一次轻量 LLM 选择 + 确定性校验与兜底；输出 `article_type_plan`（含 profile 快照、type_fit、source） |
| 文章角度选择 | `angle_selection` | 复用；注入类型指引 + 风格指引 + 扩展角度族 |
| 叙事大纲生成 | `editorial_brief` + `outline` + `outline_review` | 复用；章节角色词表/大纲契约按类型；brief 支持类型扩展字段；审查清单分型 |
| 定向研究 | `source_research`（前置、固定 7 维）+ writing 内联检索 | 拆两层：① `source_research` 改为类型驱动子集；② **新增 `targeted_research` 本地阶段**（outline_review 之后）：复用 `build_section_research_plan`、`build_section_evidence_index().select_for_section`、`retrieve_facts_for_query`，为每章产出可审计的证据包 `evidence_bundle`（fact_ids、源码摘录、素材节选、证据缺口、类型化研究提示），写入 `ctx.outputs["targeted_research"]` 并注入写作 |
| 正文写作 | `writing` | 复用；模板按 `(mode, article_type)` 选；消费 `targeted_evidence`（无则回退内联计算，兼容旧 run） |
| 组装 | `article_assembly` | 复用（插图、品牌开头结尾） |
| 风格润色 | 无（仅 `quality_revise` + `deai`） | **新增 `style_polish` 阶段**（assembly 之后、title_generation/quality_review 之前）：整篇按有效风格润色；先 `detach_brand_segments` 再润色再装回；FactSnapshot + `check_deai_preservation` 守卫，失败/降级回退原文并告警；`faithful` 或无风格/无类型基线时 `skipped=True` |
| 质量审查 | `title_generation` → `quality_review` → `editorial_quality_review` → `quality_revise` → `deai` → `technical_review` → `final_validation` | 复用；审查清单分型；确定性审查（editorial_quality / whole_article / quality.deterministic）类型感知（不误伤短段落/问句小标题）；`deai` 增加风格保护；`final_validation` 增加 `checks.article_type` / `checks.style` / 风格合规指标 |

### 3.2 新阶段序列（20 阶段）

```
source_analysis(本地)
→ understand
→ article_type_selection   ★新增（显式类型零调用；auto 一次轻量 LLM；本地兜底）
→ source_research          （类型驱动：deep_analysis 7 维全开；推荐/体验/教程子集；热点/观点可 skipped）
→ fact_extraction
→ angle_selection
→ editorial_brief
→ outline
→ outline_review
→ targeted_research        ★新增（本地确定性，无模型调用）
→ writing
→ article_assembly(本地)
→ style_polish             ★新增（可 skipped；LLM 分块润色 + 事实/品牌/图片守卫）
→ title_generation
→ quality_review
→ editorial_quality_review(本地)
→ quality_revise
→ deai
→ technical_review(本地)
→ final_validation(本地)
```

### 3.3 各新阶段细节

#### 3.3.1 `article_type_selection`

- 输入：`understand` 输出（summary/key_points/target_audience/advantages/limitations/source_type）、`ctx.article_type`（显式或空/auto）、作者默认类型偏好（`author_brand.default_article_type`、`article_type_overrides`）、用户 `instruction`。
- 显式类型：`normalize_article_type` 命中 → 直接产出 `{article_type, label, source:"explicit", profile_snapshot, type_fit}`，不调模型（记录 `StageRun` 或按本地阶段处理；为审计与 UI 一致性，建议作为普通阶段但 `tokens=0`，`skipped=False`）。类型不匹配素材时写 warning（如 `tutorial` 但素材无任何命令/步骤；`deep_analysis` 但无源码采样），不阻断。
- 自动类型：`article_type` 为空/`auto` 时渲染 `article_type_select.j2`；输出校验：key 必须在注册表；低置信度/失败 → `resolve_article_type` 确定性兜底 + warning。
- 输出落库并同步 `run.config_snapshot`：`article_type`(canonical)、`article_type_profile`(精简快照含 version)、`article_type_source`；`narrative_type` 同步为 canonical（兼容旧字段读取）；`ctx.article_type`/`ctx.narrative_type`/`ctx.article_type_plan` 更新。
- 兼容：旧 run 恢复无该阶段输出时，`_article_type_plan_for_ctx(ctx)` 用 snapshot 的 `article_type/narrative_type` 经 `build_article_type_plan` 现算。

#### 3.3.2 `targeted_research`（本地确定性）

- 输入：`outline`（含 `research_plan`）、`fact_extraction`（facts + fact_index）、`source_research`（若运行）、`ctx.material`（material_view 文本 + github_analysis）。
- 逻辑（全部复用现有函数，抽到 `pipeline/targeted_research.py`）：
  1. `build_section_evidence_index(github_analysis)`（源码证据索引，已有）；
  2. 逐章：`select_for_section(section, budget=section_source_evidence)` → 源码摘录；`_select_section_facts` / `retrieve_facts_for_query` → 本章事实；`_select_material_for_section` → 素材节选；`plan_section`（`section_research_plan`）→ research_question / allowed_fact_ids / 证据充分性；
  3. 按类型补充 `research_hints`：推荐/体验 → 「该节亮点对应的功能/数字证据」「是否缺少上手方式证据」；教程 → 「该节步骤所需的命令/配置/验证证据」；深度分析 → 「该节需要的源码路径/函数/测试数据」；
  4. 输出 `{"sections": {section_id: evidence_bundle}, "coverage": {...}, "gaps": [...]}`；预算/缺口显式记录（`evidence_status`、`scope_instruction` 复用现有语义）。
- 写作阶段优先消费 `ctx.outputs["targeted_research"]["sections"][section_id]`；旧 run/直接从 writing 恢复且无该输出时回退现有内联检索（行为不变）。

#### 3.3.3 `style_polish`

- 触发条件：`ctx.mode != "faithful"` 且 `effective_style` 有任一非空字段（作者显式配置或类型默认基线）；否则 `skipped=True, reason="no_style_profile"`。
- 流程：
  1. 取 `article_assembly.content`；`detach_brand_segments` 剥离品牌开头/结尾/签名（复用 `branding/service.py`，`deai` 同款做法）；
  2. 按 `_split_deai_chunks` 同款逻辑切块（≤1800 字，代码块/图片行/`:::` 块作为原子保护）；
  3. 逐块渲染 `style_polish.j2`（带 `article_type_guidance`、`author_style_guidance`、`facts_guard`（仅数字/术语清单，防改数）、`style_rules`、块序号）；
  4. 单块失败/超时/输出过短 → 回退该块原文并 warning（不 FAILED）；全部失败 → `skipped=True, reason="degraded_all_chunks"`；
  5. 全文守卫：`extract_snapshot`/`compare_snapshots`（数字/日期/版本/代码/链接/图片/标题层级/表格/引用）+ `check_deai_preservation`（关键论证、数字、代码、观点块、长度骤降）；失败回退润色前原文 + warning；
  6. 确定性风格归一：`emoji_level=none` 时剥离 Emoji；超出 `emoji_level` 上限时裁剪多余 Emoji（只动 Emoji，不动文字）；
  7. `apply_brand_to_content_detailed` 装回品牌段；输出 `{content, changed, chunks, degraded, style_metrics_before/after, skipped}`。
- 与 `deai` 顺序：`style_polish` 在 `deai` 之前；`deai` 增加风格保护（见 3.4），避免把口语化/Emoji/短段落洗回书面报告腔。

### 3.4 现有阶段的关键改动

| 阶段/模块 | 改动 |
|---|---|
| `understand` | 可选新增字段 `reader_scenarios/standout_features/usage_scenarios/quick_start`（缺省空，不破坏校验）；`category` 可扩展 `product_experience` |
| `source_research` | `research_dimensions_for_type(article_type)` 决定任务子集；无源码/类型不需要时 `skipped=True, reason="not_required_for_article_type"`；`select_research_modules` 上限按类型（deep 5 / 推荐·教程 3）；`render_research_findings` 不变 |
| `angle_selection` | 注入 `article_type_guidance` + `author_style_guidance`；角度族按类型扩展（推荐：解决什么烦恼/最值得试的亮点；教程：能做成什么；热点：事件信号与影响；体验：真实任务场景） |
| `editorial_brief` | 注入类型/风格指引；类型声明 `brief_extensions` 时追加字段（`reader_hook/highlight_points/verdict`）；`validate_editorial_brief` 保持 10 必填 + 可选扩展；`brief_quality_checks` 分型（如推荐类不要求 `competing_view` 写成学术反方，但要求替代方案/不适合人群；仍禁止 README 复述） |
| `outline` / `validate_outline` | `section_role` 允许「类型词表 ∪ 旧六角色」；`role_to_legacy` 供现有分析器归桶；类型为轻契约时不强制 8 个研究字段（保留 `title/section_role/section_purpose/research_question/key_points/fact_ids/estimated_length`，`author_analysis`/`new_information` 等可选）；`fixed_section_template=False` 写进指引 |
| `outline_review` | 注入 `review_checklist`；确定性 `analyze_outline_quality` 使用 `role_to_legacy` 与类型化规则（如推荐类不按「研究问题重复」强合并短亮点节，改为「亮点重复/卖点堆砌」） |
| `writing` | 模板 `writing_template_key(ctx.mode, ctx.article_type)`；注入 `article_type_guidance`/`author_style_guidance`/`targeted_evidence`；类型化本章建议 `_section_strategy` 使用类型角色词表 |
| `article_assembly` | 不变（图片/品牌确定性注入） |
| `title_generation` | 注入类型指引 + `title_style_pref`；标题公式库按类型微调 |
| `quality_review` | 注入 `review_checklist`（分型）+ 风格合规确定性结果；`whole_article_review` 的 `_NARRATIVE_SIGNALS` 增加新类型信号；Claim/事实检查不变 |
| `editorial_quality_review` | 类型感知：公众号类不惩罚短段落/问句小标题；增加「开头钩子缺失」「无明确观点收尾」「段落过长/过碎」「Emoji 超限」「报告腔/论文腔」检查；事实类规则共用 |
| `quality_revise` | 注入类型/风格指引与清单；修订规则明确「保留类型差异与作者风格，不得改回报告腔」；事实保护不变 |
| `deai` | `deai.j2`/`deai_rewrite.j2` 增加风格保护条款；`check_deai_preservation` 增加「风格元素保留」检查（口语化词/Emoji/反问句比例、短段落不被合并）；`soften_ai_cliches` 对口语化表达白名单 |
| `final_validation` | `checks` 增加 `article_type`（类型匹配/模板/角色）、`style`（风格合规指标）；输出 `article_type_report` / `style_report` |
| `quality/deterministic.py` | 接收 `article_type`；`MECHANICAL_HEADING_RE` 对公众号类型放行问句小标题；新增风格合规指标与问题项 |
| `style/compare_metrics.py` | 新增度量：`emoji_count`、`colloquial_marker_per_k`、`question_heading_ratio`（已有）、`avg_paragraph_len`（已有）、`subhead_density`、`source_path_mentions`、`code_block_count`（已有）、`second_person_count`、`hook_opening` 判定 — 供验收与质量报告复用 |

### 3.5 编辑与重新生成

- `regenerate_run(run_id, *, instruction=None, target_words=None, article_type=None, interrupt=False)`：新增 `article_type` 覆盖（canonical 或 `auto`），不传则沿用原快照；新 run 重新走 `article_type_selection`（显式则零调用），写回同一文章新版本，原 run 只读。前端 `RunDetailPage` 重新生产 Dialog 增加「文章类型」下拉（默认沿用当前类型）。
- `create_run`：`article_type` 接受 canonical/别名/空/`auto`；快照写入 `article_type`(canonical)、`article_type_source`、`article_type_profile`、`effective_style`、`author_style_snapshot`。
- `edit_outline` / `regenerate_section`：沿用 run 的类型与风格快照；`_refresh_brand_snapshot` 使用 canonical `article_type` 解析 `article_type_overrides`（兼容旧 key）。
- `ai_service.assist_paragraph`：从关联 run 快照/文章 `article_type` 取类型与 `effective_style`，注入 `paragraph_assist.j2`；`StyleContextBuilder.build` 传 `article_type`。
- `articles` API：`POST/PATCH` 时 canonical 化 `article_type`；返回 `article_type_label`。

---

## 4. 数据模型建议

### 4.1 表结构：无需新增表、无需强制迁移

| 存储 | 变化 | 说明 |
|---|---|---|
| `settings.author_brand`（JSON） | 新增 9 个结构化风格字段（空默认）；`article_type_overrides` 键使用 canonical（读取时别名兼容）；`default_article_type` 保持兼容 | `branding/config.py` `_TEXT_FIELDS` + `AUTHOR_BRAND_DEFAULTS`；前端 `types.ts`/`authorBrand.ts` 同步 |
| 文章类型注册表 | 代码常量 `pipeline/article_types.py`（`ARTICLE_TYPE_REGISTRY_VERSION`） | 内置类型版本化随代码发布；不建表；未来如需用户自定义类型，可仿 `custom_themes` 存 `settings.article_types`（本期不做） |
| `generation_runs.config_snapshot`（JSON） | 新增 `article_type`(canonical)、`article_type_source`、`article_type_profile`(精简快照)、`effective_style`(含 sources)；保留 `narrative_type`（同步 canonical） | 快照不可变，保证历史可追溯；改配置不反向影响历史 run |
| `generation_runs.stage_outputs`（JSON） | 新增 `article_type_selection`、`targeted_research`、`style_polish` | 断点续跑自然恢复；旧 run 缺输出时有回退逻辑 |
| `articles.article_type`（String(32)） | 新写入 canonical；读取/展示兼容旧值（`article_type_label()`） | 无列变更 |
| `style_rules.article_type` / `final_drafts.article_type` / `imported_articles.article_type` / `author_brand_proposals.article_type` | 新写入 canonical；查询用 `article_type_scope_values(key)` 做 `IN` 扩展 | 旧数据零迁移、旧规则继续命中 |
| `prompt_templates` / `prompt_template_versions` | 新增模板 key 自动 seed；修改既有模板需同步 DB（脚本/API） | 无结构变化 |
| `final_drafts` / `quality_reports` | 可选：`quality_reports` 的 metrics 增加风格合规字段（JSON 内，无列变更） | 无结构变化 |

**结论**：本期无需 Alembic 迁移（迁移 head 保持 `0019_style_reference`）；若后续决定新增 `articles.style_profile_key` 之类列再追加 `0020`（不修改历史迁移）。

### 4.2 快照示例（`config_snapshot` 增量）

```json
{
  "article_type": "project_recommendation",
  "article_type_source": "explicit",
  "narrative_type": "project_recommendation",
  "article_type_profile": {
    "key": "project_recommendation",
    "label": "技术项目推荐",
    "version": "2026-12-20",
    "writing_template": "article_recommend",
    "technical_depth": "plain",
    "section_roles": ["hook", "pain_point", "reveal", "highlight", "use_case", "limitation", "verdict"],
    "fixed_section_template": false
  },
  "effective_style": {
    "values": {
      "colloquial_level": "casual",
      "paragraph_length_pref": "short",
      "emoji_level": "sparse",
      "rhetorical_question_tendency": "occasional",
      "metaphor_tendency": "occasional",
      "opinion_strength": "measured",
      "technical_accessibility": "plain",
      "heading_style_pref": "question"
    },
    "sources": {
      "colloquial_level": "type_default",
      "emoji_level": "author",
      "heading_style_pref": "author"
    }
  }
}
```

### 4.3 文章类型目录 API

`GET /api/v1/article-types` → `{types: [{key, label, short_label, description, target_reader, writing_purpose, technical_depth, writing_template, section_roles, legacy_keys, is_primary}], default_type}`；前端 StudioPage / RunDetailPage / AuthorBrandingPanel / StylePage 统一从该接口或共享常量取选项，避免多处硬编码。

---

## 5. 需要修改的具体文件

### 5.1 后端新增

| 文件 | 内容 |
|---|---|
| `backend/mediaflow/pipeline/article_types.py` | 类型注册表（6+2 profile、别名、resolve、build_plan、render_guidance、section role 映射、research_focus/dimensions、review_checklist、writing template 映射、brief 扩展声明） |
| `backend/mediaflow/pipeline/targeted_research.py` | 逐章证据包构建（复用 `build_section_research_plan`、`section_evidence`、`fact_evidence.retrieve_facts_for_query`、`_select_material_for_section` 逻辑） |
| `backend/mediaflow/pipeline/style_polish.py` | 风格润色编排辅助：分块、FactSnapshot/`deai_guard` 守卫、Emoji/段落确定性归一、品牌剥离/装回、指标前后对比 |
| `backend/mediaflow/branding/style_profile.py` | 结构化风格字段枚举/标签/校验、`resolve_effective_style`、`render_style_guidance`、`style_compliance_checks` |
| `backend/mediaflow/prompts/article_type_select.j2` | 自动类型识别 Prompt |
| `backend/mediaflow/prompts/article_recommend.j2` | 公众号技术项目推荐/产品体验写作模板 |
| `backend/mediaflow/prompts/article_tutorial.j2` | 技术教程写作模板 |
| `backend/mediaflow/prompts/style_polish.j2` | 风格润色 Prompt |
| `backend/scripts/sync_prompts.py` | 列出/同步 `.j2` 与 DB `prompt_templates` 差异（显式 `--key/--all/--force`） |
| `backend/tests/test_article_types.py` | 注册表/别名/指引/角色映射/有效风格合成/模板选择单测 |
| `backend/tests/test_article_type_style_pipeline.py` | OpenIDEA 双类型验收 + 新阶段 + 风格润色守卫 + 自动类型识别 + 重产换类型 |
| `frontend/tests/articleTypeStyle.test.tsx` | Studio 类型选项、品牌面板新字段、侧栏新阶段、重产换类型 |

### 5.2 后端修改

| 文件 | 改动 |
|---|---|
| `pipeline/narrative.py` | 兼容薄封装：旧常量/函数委托 `article_types`；保留旧测试可读的标签导出；`_PROFILES` 不再作为唯一事实来源（迁移或引用新 profile） |
| `pipeline/stages.py` | 注册 3 新阶段（`STAGE_SEQUENCE`/`STAGE_LABELS`/`LOCAL_STAGE_KEYS`/`STAGE_FUNCTIONS`）；`stage_understand` 可选字段；`stage_source_research` 类型驱动；`stage_angle_selection`/`stage_editorial_brief`/`_generate_outline`/`stage_outline_review`/`stage_quality_review`/`stage_quality_revise`/`stage_title_generation`/`stage_writing` 注入新指引变量；`stage_writing` 用新模板选择与 `targeted_evidence`；`stage_deai` 风格保护；`stage_final_validation` 新 checks |
| `pipeline/prompts.py` | `WRITING_TEMPLATE_BY_TYPE`、`writing_template_key(mode, article_type="")`；`render` 不变 |
| `pipeline/context.py` | `GenerationContext` 增加 `article_type_plan: dict`、`effective_style: dict`；可选预算 `style_polish_chars` |
| `pipeline/validators.py` | `validate_outline` 接受类型角色词表（新增 `allowed_roles`/`profile` 参数，默认保持旧六角色兼容）；新增 `validate_article_type_selection` |
| `pipeline/editorial.py` | `validate_editorial_brief`/`brief_quality_checks` 类型扩展字段与分型规则；`build_section_research_plan`/`analyze_outline_quality` 使用 `role_to_legacy` 与类型化检查 |
| `pipeline/research.py` / `sources/github/research.py` | 研究维度按类型子集选择（`dimensions` 参数/过滤函数）；未变默认行为保持 7 维 |
| `pipeline/whole_article.py` | `_NARRATIVE_SIGNALS` 增加新类型；整体阅读检查类型感知（公众号类不按报告腔标准判开头/模板） |
| `pipeline/editorial_quality.py` | 类型感知阈值与规则（短段落/问句标题放行；新增钩子/收尾/报告腔/Emoji 超限检查） |
| `pipeline/author_voice.py` | 观点检测按类型/观点强度调整边界 |
| `pipeline/deai_guard.py` | 增加风格元素保留检查（口语/Emoji/反问/短段落） |
| `pipeline/runner.py` | `_build_context` 构造 `article_type_plan`/`effective_style`（旧快照兼容）；阶段完成后回写 canonical 类型到 `config_snapshot`；旧 run 新阶段回退 |
| `ai/mock.py` | 新增 `_article_type_select`、`_style_polish`；`_angle`/`_editorial_brief`/`_outline`/`_writing` 支持新类型（数值从 Prompt 回填） |
| `branding/config.py` | `_TEXT_FIELDS`/`AUTHOR_BRAND_DEFAULTS` 新字段；`ARTICLE_TYPES` 更新（canonical + legacy）；`resolve_author_brand` 别名兼容 |
| `branding/writing_context.py` | 结构化风格字段进入快照与渲染（保留旧块与测试断言）；`to_dict/from_dict` 版本 2 向后兼容 |
| `branding/service.py` | `load_effective_brand`/`resolve_author_brand` 别名解析；`_with_meta` 增加 `style_options`/`article_types` 新列表；`validate_config_templates` 不涉新字段 |
| `branding/learning.py` / `learning_service.py` | `article_type` canonical 化（别名扩展）；后续可为新字段产提案（可选） |
| `style/common.py` | `normalize_article_type` 委托新注册表；新增 `article_type_scope_values` |
| `style/rule_service.py` / `corpus_service.py` / `compare_context.py` / `reference_importer.py` | 作用域过滤使用 `article_type_scope_values`；新写入 canonical |
| `services/pipeline_service.py` | `create_run` 类型解析/快照/有效风格；`regenerate_run` 支持 `article_type` 覆盖；`_refresh_brand_snapshot`/`edit_outline`/`regenerate_section` canonical |
| `services/ai_service.py` | `assist_paragraph` 注入类型与作者风格上下文 |
| `api/v1/pipeline.py` | `regenerate` body 支持 `article_type`；新增 `GET /api/v1/article-types` |
| `api/v1/branding.py` | meta 增加风格选项与 canonical 类型 |
| `api/v1/articles.py` / `services/article_service.py` | `article_type` canonical 化与 label 返回 |
| `quality/deterministic.py` | 接收文章类型，放行公众号风格标题/段落，新增风格合规项 |
| `style/compare_metrics.py` | 新增 Emoji/口语/第二人称/源码路径/钩子开头等确定性指标 |
| 既有 `.j2` 模板 | `angle.j2`、`editorial_brief.j2`、`outline.j2`、`outline_review.j2`、`article.j2`、`technical.j2`、`quality_review.j2`、`quality_revise.j2`、`titles.j2`、`source_research.j2`、`deai.j2`、`deai_rewrite.j2`、`paragraph_assist.j2`、`understand.j2`（按 2.4.3 同步 DB） |
| 既有测试 | `test_narrative_author_style.py`（canonical 断言 + 新类型）、`test_pipeline.py`/`test_pipeline_reliability.py`/`test_e2e_scenarios.py`/`test_regenerate_run.py`（阶段数 17→20 与顺序）、`test_editorial_planning.py`/`test_editorial_quality.py`/`test_quality.py`/`test_writing_context.py`/`test_author_branding.py`/`test_brand_learning.py`/`test_style_reference_import.py`/`test_style_compare.py`/`test_source_research.py`（类型作用域与别名兼容） |

### 5.3 前端修改

| 文件 | 改动 |
|---|---|
| `frontend/src/lib/types.ts` | `ArticleTypeKey` 更新（6 主 + 2 扩展 + 旧别名）；`AuthorBrandSettings` 新增 9 字段；`ArticleTypeCatalog`/`RunSnapshot`/阶段标签类型 |
| `frontend/src/lib/authorBrand.ts` | 默认值、`normalizeAuthorBrand` 白名单、meta 选项（风格字段取值标签） |
| `frontend/src/pages/StudioPage.tsx` | 文章类型下拉改为新 6 类（+扩展/自动），显示类型简介；透传 canonical key |
| `frontend/src/components/run/RunPipelineSidebar.tsx` | `STAGE_LABELS`/`STAGE_ORDER` 增加 `article_type_selection`/`targeted_research`/`style_polish` |
| `frontend/src/pages/RunDetailPage.tsx` | 重新生产 Dialog 增加文章类型选择（同素材换类型重产）；展示类型/有效风格摘要 |
| `frontend/src/components/settings/AuthorBrandingPanel.tsx` | 新增 9 个风格字段控件（下拉/选项标签）与「写作效果预览」；保留旧自由文本字段 |
| `frontend/src/pages/StylePage.tsx` / `components/style/StyleComparePanel.tsx` / `BrandLearningPanel.tsx` | 文章类型选项更新为 canonical + 旧值兼容展示 |
| `frontend/src/pages/ArticleEditorPage.tsx` / `components/editor/ParagraphAssistPanel.tsx` | 显示当前文章类型与风格；段落辅助沿用后端注入 |
| `frontend/tests/pipelineReliability.test.tsx` | 阶段数/顺序断言更新 |

---

## 6. 分阶段实施计划

### Phase 0：设计确认（本次）
- 评审本文档；确认 canonical key 命名（`project_recommendation/tutorial/deep_analysis/hot_take/opinion_commentary/product_experience` + 保留 `technical_explainer/product_comparison`）、旧 key 别名映射、是否接受新增 3 个阶段、类型默认表达基线是否生效（无作者配置时也按类型基线）。

### Phase 1：类型与风格模型基础（不改生成行为，可独立合并）
- 新增 `pipeline/article_types.py` 与 `branding/style_profile.py`；`narrative.py` 改为兼容封装（旧 key 全部可解析到 canonical）。
- 扩展 `author_brand` 新字段（后端 config/writing_context/service + 前端 types/authorBrand/AuthorBrandingPanel），保持未配置零影响。
- 新增 `GET /api/v1/article-types`；前端 StudioPage 类型选项切换。
- `style/` 与 `branding/` 作用域查询改为别名扩展（旧规则零迁移继续命中）。
- 测试：`test_article_types.py`；更新 `test_narrative_author_style.py`、`test_writing_context.py`、`test_author_branding.py`、`test_style*.py` 的 canonical 断言。
- 验收：全量后端/前端测试绿；旧 run 恢复、旧配置渲染 Prompt 与改造前一致（快照对比测试）。

### Phase 2：类型驱动生成（Prompt / 模板 / 大纲 / 质量）
- 新增 `article_recommend.j2`、`article_tutorial.j2`；更新既有模板注入 `article_type_guidance`/`author_style_guidance`/`review_checklist`（保留 `narrative_guidance` 兼容变量）。
- `PromptManager.writing_template_key(mode, article_type)`；`stages` 全链路注入；`validators/editorial` 类型化角色与 brief 扩展；`whole_article/editorial_quality/quality.deterministic` 类型感知；`titles`/`paragraph_assist`/`source_research` 类型驱动；`MockProvider` 新类型输出。
- `create_run` 写入 `article_type_profile`/`effective_style` 快照；`regenerate_run` 支持 `article_type` 覆盖；`RunDetailPage` 重产换类型 UI。
- `scripts/sync_prompts.py` + 文档说明；改过的既有模板同步 DB。
- 验收：OpenIDEA 双类型（推荐 vs 深度分析）离线 Mock 管线测试通过；确定性指标差异达标；现有测试更新后全绿。

### Phase 3：新阶段接入（类型识别 / 定向研究 / 风格润色）
- 新增 `article_type_selection`、`targeted_research`、`style_polish` 阶段（`stages.py` 注册 + `runner` 快照回写 + `MockProvider` handler + 前端侧栏 + 阶段计数测试）。
- `pipeline/targeted_research.py` 抽取与 `stage_writing` 回退逻辑；`pipeline/style_polish.py` 守卫与降级；`deai_guard` 风格保护。
- 旧 run 恢复兼容（缺新阶段输出时回退/现算）；`final_validation` 新 checks。
- 验收：新阶段单测 + 管线集成 + 取消/恢复/并发租约不回归；`scripts/acceptance.sh` 全绿。

### Phase 4：真实模型调优与验收
- 可选真实 LLM 冒烟（`REAL_LLM_TEST` 手动工作流）验证公众号文风效果；根据输出调 Prompt/类型 profile。
- 可选：`branding/learning.py` 为终稿学习新增 `emoji_level`/`paragraph_length_pref`/`colloquial_level` 提案（仍只提案不改配置）。
- 更新 `AGENTS.md`、`docs/architecture.md`、`docs/api.md`；全量 pytest + ruff + 前端 test/tsc/build + 干净数据目录验收。

---

## 7. 测试与验收标准

### 7.1 固定测试案例：OpenIDEA 项目介绍

素材：`tests/test_github_markdown_sections.py::OPENIDEA_README` + `tests/test_editorial_planning.py::OPENIDEA_FACTS`（或 manual_text 形式），同一份素材分别生成：

- **A 篇**：`article_type="project_recommendation"`（技术项目推荐，作者风格：`colloquial_level=casual`、`paragraph_length_pref=short`、`emoji_level=sparse`、`rhetorical_question_tendency=occasional`、`metaphor_tendency=occasional`、`opinion_strength=measured`、`technical_accessibility=plain`、`heading_style_pref=question`）
- **B 篇**：`article_type="deep_analysis"`（技术深度分析，同一作者风格配置）

### 7.2 验收断言（离线确定性，MockProvider / ScriptedProvider 必须全绿；真实 LLM 作为人工/手动冒烟）

**类型与配置层**
1. 6 个主类型 + 2 个保留类型全部可解析；每个 profile 的 8 个定义字段（目标读者/写作目的/推荐叙事结构/开头策略/正文组织/技术深度/语言表达特征/结尾策略）非空且类型间两两不同；`fixed_section_template=False`。
2. 9 个作者风格字段可保存/读取/分层覆盖/快照；未配置时 Prompt 与旧版本完全一致；`emoji_level=none` 时最终正文 Emoji 数为 0；`paragraph_length_pref=short` 时平均段落长度 ≤ 90 字且 90% 段落 ≤ 4 行。
3. 旧 key 别名全部解析到 canonical；旧 `StyleRule(article_type="project_intro")` 与旧 `FinalDraft(article_type="github_deep_dive")` 能命中新类型文章；旧 run 恢复成功且不报错。

**双类型差异（核心验收）**
4. `config_snapshot.article_type_profile.key` 分别为 `project_recommendation`/`deep_analysis`；写作模板分别为 `article_recommend`/`technical`（StageRun.template_key 可查）。
5. 大纲：两篇章节标题重合率 < 30%；A 的 `section_role` 使用推荐词表（含 hook/verdict 类角色），B 使用研究角色（含 implementation/evaluation 类角色）；章节数/平均篇幅不同；均不强制齐全角色。
6. Prompt 快照：A 的写作 Prompt 包含「场景/痛点钩子」「短段落」「Emoji 规则」「通俗解释」「观点收尾」等指引，且不含源码级契约；B 的 Prompt 包含「源码路径/证据链/测试数据」指引；两者 `article_type_guidance` 文本不同。
7. 内容确定性指标（复用并扩展 `style/compare_metrics.analyze_variant`）：
   - `avg_paragraph_len(A) < avg_paragraph_len(B)`（且 A ≤ 0.7 × B 或 A ≤ 100 字）；
   - `question_heading_ratio(A) > 0`（作者 `heading_style_pref=question`）且 ≥ B；
   - `emoji_count(A) > 0`（`emoji_level=sparse`，2-4 个）且 `emoji_count(B) == 0` 或 ≤ A；
   - `code_blocks(A) < code_blocks(B)`；`source_path_mentions(A) < source_path_mentions(B)`（B 含 `src/...py`/函数/测试证据）；
   - A 开头 3 句内命中钩子信号（场景/痛点/问句），B 开头命中设计选择/数据/源码信号；
   - `text_similarity(A, B) < 0.6`；标题不同且标题风格符合各自类型。
8. 事实与安全：两篇出现的数字全部 ∈ 事实清单/素材数字集合；B 保留源码路径/测试数据证据；A 不出现未在素材中的作者亲历表述（`我最近|我实测|我用了|我测试了|我们团队上线` 正则不命中）；A 不出现编造图片；品牌固定开头/结尾/签名（如配置）确定性出现在正确位置。
9. 质量报告：A 的 `quality_review` 清单含推荐类专属项（场景钩子/亮点≤3/通俗/节奏/观点收尾），不因短段落或问句小标题被 `editorial_quality_review`/`deterministic` 判为机械章节；B 的清单含源码证据/设计代价项；两篇 `technical_review`/`final_validation` 事实检查均通过。

**新阶段与流程**
10. `article_type_selection`：显式类型时 Provider 调用数不增加；`auto` 时输出合法类型 + rationale；模型输出非法类型时回退确定性默认并 warning。
11. `targeted_research`：每章产出 `evidence_bundle`（fact_ids/源码摘录/素材节选/证据缺口）；写作 Prompt 注入了对应 bundle；从 writing 恢复且无 bundle 时回退内联检索成功。
12. `style_polish`：配置风格时润色前后指标朝目标移动（如 avg_paragraph_len 下降/emoji 出现/问句增加）；数字/代码/图片/品牌段/`:::` 块不变（FactSnapshot 守卫）；单块失败回退原文不 FAILED；`faithful` 模式 `skipped=True`。
13. 同素材换类型重产：`regenerate_run(run_id, article_type="deep_analysis")` 生成新 run、新版本，原 run 不变；两篇文章可通过文章版本对比。

**工程门禁**
14. `cd backend && .venv/bin/python -m pytest tests/ -q` 全绿；`.venv/bin/ruff check mediaflow tests` clean；`scripts/check_migrations.py` 通过（无新迁移，head 仍 0019）。
15. `cd frontend && npm run test && npx tsc -b && npm run build` 全绿。
16. `scripts/acceptance.sh`（干净 `MEDIAFLOW_DATA_HOME`）通过；新增阶段后 `RunPipelineSidebar`/`/pipeline/stages` 一致。
17. 更新 `AGENTS.md` 记录：新类型注册表、风格字段、3 个新阶段、模板同步脚本、验收测试。

---

## 8. 风险与待确认决策

| 项 | 建议 | 备选 |
|---|---|---|
| canonical key 命名与旧 key 改名 | 6 主 + 2 保留，旧 key 全部做别名，旧数据零迁移 | 保留旧 6 key 不动，仅新增 3 个新 key（改动更小但语义仍偏技术报告） |
| 新增 3 阶段（17→20） | 接受；测试/前端侧栏同步更新 | `targeted_research` 折叠进 `outline_review`、`style_polish` 折叠进 `quality_revise`（阶段数不变但可审计性下降） |
| 类型默认表达基线（无作者配置也生效） | 生效：类型决定默认表达基线，作者显式配置覆盖；faithful 不受影响 | 仅作者显式配置时生效（对未配置作者的老用户零变化，但公众号风格弱） |
| 既有模板 DB 覆盖 | 保留旧变量名 `narrative_guidance` 继续传新指引 + 新变量增量 + `sync_prompts.py` 显式同步 | 强制覆盖 DB（破坏用户自定义模板，不推荐） |
| 事实红线 vs 场景化开头 | 明确「泛化读者场景/痛点」允许，「作者亲历/实测」无素材依据禁止；Prompt + `detect_experience_fabrication` 双向约束 | 放开体验类文章亲历表述（违反现有反编造红线，不推荐） |
| 成本增加 | `article_type_selection` 仅 auto 时 1 次小调用；`style_polish` 1-3 块调用，可按配置/faithful 跳过 | 全部本地确定性，不调模型（风格化效果受限） |
