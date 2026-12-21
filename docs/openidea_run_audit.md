# OpenIDEA run 生成质量审计报告

审计对象：`3d8475565e4648a990b29c37e5fa8985`（`/tmp/mediaflow-run.json`，约 13 MB）
对比目标：微信公众号文章《内存169MB对2011MB：一个Rust写的IDE把IDEA按在地上摩擦》
审计方式：当前源码 + 实际 run 输出 + 实际 Prompt 快照 + 运行时复现；**未修改项目代码**。

---

## 0. 结论摘要

这次生成“差”的根因不是单一 prompt 写法，而是四类问题叠加：

1. **质量修订被事实守卫误伤**：模型修订稿其实删除了内部 `fact-13/fact-18` 并补入了有事实来源的环境数字，但 `claim_aware_snapshot_check` 把 `fact-N` 当硬数字保护，又把“新增数字”警告用 `、` 切分，实际却是 `, ` 拼接，导致 11/32/62 被误判为无来源新增。结果是整篇修订被跳过，12 条 quality_review 问题 + 7 条 editorial_quality_review 必改项没有落到正文。
2. **目标范文风格没有进入实际上下文**：`style_rules=[]`、`style_corpus_samples=[]`、`style_context` 只有“近期文章避免重复”提醒；`effective_style` 来自 `project_recommendation` 类型默认。作者风格注入机制本身运行了，但注入内容不是目标公众号范文风格。
3. **DB Prompt 优先造成模板漂移**：本次 run 使用 `active_source=database`，`angle/editorial_brief/outline/article_recommend/style_polish/quality_revise` 均为 `file_changed_after_db`。当前 `.j2` 里新增的 `platform_style_guidance`、`article_type_guidance`、`author_style_context` 占位符很多没有进入本次 run。
4. **选题从“强推荐”滑向“保守评测”**：`article_type=project_recommendation`、`source=explicit` 已识别，但 `angle_selection` 的 DB 模板缺少类型/平台引导，最终角度变成“性能数字亮眼，但口径不同、插件预览，适合迁移试验田，不适合生产主力”。

发布侧额外结论：`final_audit.ok=false` **不会阻止 run 落库**，run 仍是 `SUCCESS`；但正式发布链路会重新执行 final audit，当前正文含 5 处 `fact-N` 泄漏，实测发布门禁返回 `blocked=true`、`can_publish=false`。

---

## 1. 问题清单

### 1.1 已确认问题（有源码与 run 双重证据）

#### 问题 A：`quality_revise.skipped=true` 的直接原因是事实守卫误判

**证据**

- `/tmp/mf-stages/quality_revise.json`：
  ```json
  {
    "skipped": true,
    "reason": "fact_guard_failed",
    "issues_forwarded": 26,
    "fact_failures": [
      "数字丢失: 18",
      "数字丢失: 13",
      "修订新增无来源事实（数字）： 11, 32, 62"
    ]
  }
  ```
- run 实际 raw output 中，模型修订稿删除了 `(fact-18)` / `(fact-13)`，并补入：
  `Windows 11、32 核 AMD、62 GB RAM`。
- `fact_extraction.json` 中 `fact-12` 明确包含：
  `基准测试环境为 Windows 11、32 核 AMD、62 GB RAM...`，`verification_status=VERIFIED`。
- 用当前源码复现判定，得到与 run 完全一致的 3 条失败。

**源码链路**

- `backend/mediaflow/pipeline/stages.py::stage_quality_revise`（6126 行起）
  - 生成修订稿后调用 `recheck_revision_claims()`。
  - 若 `guard_only = bool(claim_recheck["fact_guard_failures"])` 为真，则 `reason = "fact_guard_failed"` 并整篇回退（6580–6606 行）。
- `backend/mediaflow/pipeline/claims.py::recheck_revision_claims`（1554 行起）
  - 调用 `claim_aware_snapshot_check()`。
- `backend/mediaflow/pipeline/claims.py::claim_aware_snapshot_check`（1502 行起）
  - 对 `compare_snapshots()` 产生的 `新增数字（请人工确认）` 警告做二次白名单判断。
- `backend/mediaflow/deai/snapshot.py::compare_snapshots`（136 行起）
  - 用 `', '.join(added[:8])` 生成新增数字警告。
  - `claim_aware_snapshot_check` 却用 `split("、")` 切分，且没有 `strip()`，导致 `" 11, 32, 62"` 整串无法匹配 `{"11","32","62"}`。
- 同时 `extract_snapshot()` 用 `_NUMBER_RE` 抽取 `fact-18` 中的 `18`、`fact-13` 中的 `13`，模型删除这些内部标识被误判为“数字丢失”。

**当前行为 vs 预期**

- 当前：事实守卫把“删除内部 fact ID”当成事实丢失，把“有来源的环境数字”当成无来源新增，整篇修订被跳过。
- 预期：
  - `fact-N` 是内部标识，不应作为正文事实保护对象；
  - 新增数字若可由 `fact_text/source_excerpt` 支持，应放行；
  - 即便局部守卫失败，也应优先句/段级回退，而不是丢掉整篇修订。

**影响**

- 质量审查发现的 12 个问题和编辑质量审查 7 个必改项没有真正应用。
- 文章保留了保守评测角度、重复解释和内部 fact ID。

---

#### 问题 B：内部 `fact-1/fact-13/fact-18` 泄漏到终稿

**证据**

- `/tmp/mf-article.md` 第 55、59、61、75、77 行共 5 处。
- `final_audit.checks.internal_fact_id = {ok:false, issue_count:5}`。
- `final_audit.summary = 确定性检查 11 项问题（严重 9，重要 2，轻微 0）`。

**源码链路**

- `stage_quality_revise` 的修订稿已经删除了 `fact-13/fact-18`，但因问题 A 被整篇回退。
- `backend/mediaflow/quality/final_audit.py::run_final_audit`（1175 行）检测 `internal_fact_id`。
- `backend/mediaflow/quality/publish_gate.py::classify_quality_issue`（203 行）把 `internal_fact_id` 归为 `TIER_BLOCKER`。
- `publish_gate.evaluate_publish_quality_gate`（356 行）会重新跑 final audit 并阻断发布。

**当前行为 vs 预期**

- 当前：run 成功落库，终稿含内部 ID；发布时才阻断。
- 预期：生成阶段就应清除内部 ID，不应让读者看到 `fact-13`。

---

#### 问题 C：目标范文风格未进入实际写作上下文

**证据**

- run `config_snapshot`：
  - `style_rules = ""`
  - `style_rule_ids = []`
  - `style_corpus_samples = []`
  - `style_stable_habits = []`
  - `style_context` 只有“近期文章表达复用提醒”
  - `author_brand_snapshot` 各风格字段基本为空
  - `effective_style` 全部来自 `type_default`，`sources.* = type_default`
- 实际 Prompt 中出现 `【作者风格统一约束`，但内容来自类型默认与近期文章避重，不是目标范文。
- `/api/v1/style/imported` 与 `/api/v1/style/rules?enabled=true` 当时为空。

**源码链路**

- `backend/mediaflow/services/pipeline_service.py`（315–330 行）把 `style_rules/style_context/style_corpus_samples/author_brand_snapshot/effective_style` 写入 `config_snapshot`。
- `backend/mediaflow/pipeline/runner.py`（1109 行起 `_persist_article` 前的上下文恢复）恢复这些信息。
- `backend/mediaflow/style/context_builder.py::StyleContextBuilder.build`（113 行）：
  ```python
  rules = [rule for rule in rules if rule.confidence >= max(min_confidence, MIN_INJECT_CONFIDENCE)]
  ```
- `backend/mediaflow/style/common.py`：
  - `MIN_INJECT_CONFIDENCE = 0.6`
  - `reference_confidence(1) = 0.45`
- `backend/mediaflow/pipeline/author_style_context.py::build_author_style_text`（279 行）聚合为统一约束块。
- `backend/mediaflow/pipeline/prompts.py::PromptManager.render`（713 行，747–749 行）有兜底注入：
  ```python
  if author_style and AUTHOR_STYLE_CONTEXT_MARKER not in rendered:
      rendered = _inject_author_style_block(rendered, author_style)
  ```

**当前行为 vs 预期**

- 当前：注入机制运行了，但注入的是“类型默认风格 + 近期文章避重提醒”。
- 预期：导入参考范文后，应有可注入的规则/画像/片段，使模型看到 Emoji 小标题、`你有没有遇到过…`、说白了、三步上手、强推荐结尾等风格信号。

**影响**

- 生成文缺少参考文的“爆款项目推荐”表达层，标题与结构偏保守。

---

#### 问题 D：DB Prompt 与文件 Prompt 漂移，关键模板未更新

**证据**

- run `prompt_versions` 中：
  - `angle_selection`：`angle@89b45bf89893:dbv3`，`file_changed_after_db`
  - `editorial_brief`：`dbv4`，`file_changed_after_db`
  - `outline`：`dbv5`，`file_changed_after_db`
  - `writing`：`article_recommend@04d5b044a369:dbv6`，`file_changed_after_db`
  - `style_polish` / `quality_revise` / `deai`：同样 `file_changed_after_db`
- 对比 `/tmp/mf-prompts-db/*.j2` 与当前 `.j2`：
  - DB `angle.j2`：`author_style_context=0`、`article_type_guidance=0`、`platform_style_guidance=0`
  - 当前文件 `angle.j2`：三者各 2 处
  - DB `editorial_brief.j2` / `outline.j2`：缺少 `platform_style_guidance`
  - DB `article_recommend.j2`：缺少 `author_style_context`

**源码链路**

- `backend/mediaflow/pipeline/prompts.py::PromptManager.provenance`（约 190–255 行）：`active_source = "database" if row is not None else ...`
- `PromptManager.render`（713 行）使用 DB 模板渲染。

**当前行为 vs 预期**

- 当前：源码文件改了，但 run 仍用旧 DB 模板。
- 预期：模板更新后显式同步到 DB，或至少有醒目的漂移阻断/确认机制。

**影响**

- 当前代码里已经补强的平台/类型/风格约束没有进入本次 run，尤其影响 `angle_selection`。

---

#### 问题 E：`project_recommendation` 被识别，但没有转化为推荐文角度

**证据**

- `article_type_selection.json`：`article_type=project_recommendation`，`source=explicit`，`model_used=false`
- `angle_selection.angle`：
  `OpenIDEA 的性能数字确实亮眼，但「就绪」口径不同、插件 API 还是预览，它更适合当迁移试验田而不是生产主力`
- `editorial_brief.central_thesis` 同样写成“迁移试验田 / 不适合生产主力”。
- `outline_review.issues` 明确指出 section-3 偏离读者价值、section-1 与 section-3 重复。

**源码链路**

- `backend/mediaflow/pipeline/article_types.py::brief_strategy_for_type`（2102 行）与 `outline_strategy_for_type`（2122 行）确实定义了 `reader_value` 策略。
- 但 DB `angle.j2` 缺少 `article_type_guidance` 与 `platform_style_guidance`，所以类型策略没有进入最早的选题阶段。
- `outline_review` 发现结构问题，但输出里出现：
  `修订大纲无效（保留原大纲）：大纲输出不是 JSON 对象`，且 `auto_revised=true`。

**当前行为 vs 预期**

- 当前：类型标签正确，但角度由保守评测主导；大纲复核“标记已修订”却保留原大纲。
- 预期：项目推荐文应突出读者收益、上手路径、适合人群、明确推荐判断；条件限定压缩为一句，不抢主线。

---

#### 问题 F：style_polish 被事实保全守卫回退

**证据**

- `/tmp/mf-stages/style_polish.json`：
  - `skipped=true`
  - `reason=preservation_guard`
  - `fact_validation.blocked=true`
  - 失败项包括 `fact-2/fact-3/fact-6/fact-7/fact-9/fact-10/fact-11/fact-12/fact-14` 等“润色后无法对应”。
- final warnings 中有：
  `风格润色整篇事实复核发现事实、来源限定或关键论证丢失，已保留润色前原文...`

**源码链路**

- `backend/mediaflow/pipeline/stages.py::stage_style_polish`（约 5153 行附近）
- `backend/mediaflow/pipeline/deai_guard.py::validate_polished_facts`（约 495 行起）做整篇 FactSnapshot/已核实事实复核。

**当前行为 vs 预期**

- 当前：润色稿即使表达更好，只要事实文本匹配度不足就整体回退。
- 预期：应保留事实与来源限定，同时允许不改变事实的表达优化；失败时优先局部回退，而不是整篇丢失。

---

#### 问题 G：`final_audit.ok=false` 不阻止 run 落库，但发布门禁会阻断

**证据**

- run `status=SUCCESS`，`article_id` 已生成。
- `backend/mediaflow/pipeline/runner.py::_persist_article`（1109 行起）只读取 `final_validation.content/title`，没有检查 `final_audit.ok`。
- `runner.py` 340–360 行直接 `finish_run(status=RUN_SUCCESS)`。
- 实测把终稿喂给 `evaluate_publish_quality_gate`：
  ```json
  {"status":"blocked","blocked":true,"can_publish":false,"publishable":false,"summary":"阻断项 5 个，需确认项 1 个，建议 0 个"}
  ```
  5 个阻断项均为 `internal_fact_id_leak`。

**源码链路**

- `backend/mediaflow/quality/publish_gate.py::evaluate_publish_quality_gate`（356 行）
  - 传入 `content` 时重新执行 `run_final_audit(...)`。
- `backend/mediaflow/publishers/service.py::_quality_gate_for_article`（239 行）
- `backend/mediaflow/publishers/service.py::_enforce_quality_gate`（268 行）
  - `gate.blocked` 时抛 `ValidationError`，正式发布不可绕过。

**当前行为 vs 预期**

- 当前：生成成功与发布可行是两个独立状态；run 页面显示成功，但发布页会阻断。
- 预期：至少在 run 结果/文章状态上明确质量门禁失败，避免误导用户以为成稿可直接发布。

---

### 1.2 疑似问题（有源码迹象，尚未完全运行验证）

1. **图片候选全部被语义规则排除，且本地化统计异常**
   - run：`source_images_count=3`，`image_semantics={total:3, allowed:0, excluded:3}`，`article_assembly.images=[]`。
   - 3 张图分别是赞助商图、QQ 群二维码、微信群二维码；规则上属于 `SPONSOR/COMMUNITY` 推广/头像类，默认不自动插入。
   - 但 `image_localization.discovered=3, unique=0, downloaded=0`，说明候选在进入下载前就未被判为可下载唯一图；原因未持久化，需要运行验证。
   - 相关源码：`backend/mediaflow/sources/github/images.py::classify_image_role`、`backend/mediaflow/pipeline/image_semantics.py::build_image_metadata`、`backend/mediaflow/pipeline/runner.py::_localize_source_images`。

2. **final_validation 阶段仍有事实守卫类警告**
   - warnings 中出现 `最终校验（Claim 重提取）：事实保护：标题层级结构变化... 新增无来源事实...`。
   - `final_audit` 本身主要报内部 ID/引用/行号问题；该警告来自更早的 claim 重提取路径，可能与问题 A 同类，需单独复现。

---

### 1.3 需要运行验证

1. 同步 DB Prompt 后，同一 run 是否能显著提升角度和标题，需 A/B 重跑验证。
2. 导入参考范文并显式批准规则/提供语料后，`style_context` 是否真的包含目标风格信号，需 API + run prompt 双重验证。
3. “按任务切换模型”目前**源码未见支持**：
   - `pipeline_service.py::_ai_config` 读取当前生效 provider/model 写入快照；
   - `runner.py::_build_provider` 用快照固定模型，整个 run 共用一个 `StageDeps(provider=...)`；
   - `stage_runs` 中 21 条 AI 调用全部为 `sensenova-6.9-flash`，6 条确定性阶段为空。
   - settings 中可见其他模型不等于支持按阶段切换；若要验证，需要新增配置入口和 run API 字段。

---

## 2. 素材与模型链路审计

### 2.1 已确认进入模型上下文的素材

- README 解析：
  - `sources[0].metadata.markdown_sections` 共 6 节，SPONSOR 节被过滤。
  - `material_view.strategy=technical`，包含 5 节，排除 1 节。
- 源码采样：
  - `sampling_limits`：`readme 30k / source file 12k / max_source_files 20 / max_total_chars 150000`。
  - 实际采样 37 个文件，约 150,393 字符，20 个 source、8 个 doc、6 个 config、1 个 readme、2 个 dependency。
  - `source_analysis.material_chars=4652`，`material_truncated=false`。
- 性能数据：
  - `0.9s / 3.1s / 1.1s / 13.2s / 169MB / 2011MB / Windows 11 / 32-core / 62GB / perf/compare` 均进入 `angle_selection`、`editorial_brief`、`outline`、`writing`、`quality_review`、`quality_revise` 的实际 Prompt。
- 安装信息：
  - README 只有 `brew install --cask l0ng-ai/tap/openidea` 和 Download 链接；没有“三步上手”流程。
  - 实际 Prompt 中出现 `brew install`，但没有 `三步` 字样。

### 2.2 结论

- **性能数据不是缺失问题**，已经进入上下文。
- **“三步上手”缺失主要是素材问题**：当前来源没有三步流程；若目标文需要，必须补充官网 docs 或手动素材，不能靠模型凭空生成。
- 上下文压缩确实发生：
  - `understand`：预算 59,000，实际 19,124，省略 17 项（含 performance_tests 等章节）。
  - `writing`：每次预算约 61,500，实际 33k–37k，但 220+ 项被省略；保留 15 个文件/证据、4–7 条事实。
  - `quality_revise`：预算 66,000，实际 54,606，未截断，上下文占用 82.7%。
- 相关源码：`backend/mediaflow/pipeline/context_diagnostics.py::stage_input_budget/build_stage_audit`、`backend/mediaflow/pipeline/stages.py::_select_compact_facts`。

### 2.3 模型

- run 配置：`provider=openai_compatible`，`model=sensenova-6.9-flash`。
- `stage_runs` 记录每个 AI 调用的实际模型，确定性阶段模型为空，这是可观测性上的优点。
- 但当前架构是**整个 run 单一模型**，不是按阶段切换：
  - `runner.py::_build_provider` 固定 provider/model；
  - `StageDeps.__init__` 只有一个 `model`；
  - `_generate_json` 的 `GenerateRequest` 不带模型字段。

---

## 3. 对文章质量影响最大的 5 个问题

| 排名 | 问题 | 质量影响 |
|---|---|---|
| 1 | 事实守卫解析 bug + 内部 fact ID 被当硬事实 | 质量修订整篇跳过，问题清单没有落地，fact ID 泄漏 |
| 2 | DB Prompt 漂移 | 新的平台/类型/风格约束未生效，angle 没被推荐文策略引导 |
| 3 | 目标范文风格未注入 | 没有 Emoji 小标题、三步结构、强推荐语气，公众号爆款感缺失 |
| 4 | 素材缺少“三步上手”与强视觉图 | 无法复现参考文的可操作开头和视觉冲击 |
| 5 | outline_review / style_polish 修订失败后仍标记成功 | 已识别问题未修复，用户误以为质量闭环已执行 |

---

## 4. 建议修复顺序与回归测试

> 原则：不关闭事实校验；所有修复都必须保持“事实、来源限定、数字、代码路径”的可验证性。

### P0：修事实守卫误判（最高优先级）

1. `backend/mediaflow/deai/snapshot.py::compare_snapshots`
   - 新增数字警告尽量结构化返回，避免靠字符串再解析。
2. `backend/mediaflow/pipeline/claims.py::claim_aware_snapshot_check`
   - 用 `re.split(r"[,、]\s*", ...)` 并逐项 `strip()`；
   - 或直接用结构化的 added tokens。
3. 对 `fact-\d+` 做内部标识归一化：
   - 快照比对前剔除内部 ID，或把它们加入可删除集合；
   - 不得放宽真实数字/版本/许可证/链接保护。
4. `stage_quality_revise`
   - 对 fact guard 失败也优先句/段级回退，而不是整篇跳过。

**回归测试**

- `backend/tests/test_pipeline_fixes.py`：扩展现有 `fact_guard_failed` 测试。
- 新增用例：
  - 修订删除 `fact-13/fact-18` 应通过；
  - 修订新增由 `fact_text/source_excerpt` 支持的 `11,32,62` 应通过；
  - 修订新增无来源数字仍应阻断；
  - 同一稿若只局部有问题，应保留其他合格修订。

### P1：同步 Prompt 并加漂移保护

1. 显式把当前 `.j2` 同步到 DB（需确认无用户自定义后执行）。
2. `angle.j2` 必须包含 `article_type_guidance`、`platform_style_guidance`、`author_style_context`。
3. 在 run 启动前检查关键模板 `file_changed_after_db`，记录醒目 warning 或要求确认。

**回归测试**

- `backend/tests/test_prompts.py`：渲染后断言关键占位符存在。
- 集成测试：同一素材创建 run，断言 `angle_selection` prompt 含 `reader_value`/微信平台约束。

### P2：让目标范文风格真正可注入

1. 明确区分“导入范文 → 低置信度提案 → 人工批准/多篇重复 → 可注入规则”。
2. 单篇范文 0.45 不应自动注入，这是合理设计；需要提供显式批准入口，把规则 confidence 提升到 ≥0.6。
3. 可注入风格必须进入 `style_context` 或 `effective_style`，并在 run prompt 中可见。

**回归测试**

- 风格 API 测试：导入单篇 → 提案存在但未注入；显式批准 → 注入。
- run 测试：确认 `style_context` 含目标风格签名，且不是“近期文章避重”文本。

### P3：修修订闭环的“假成功”

1. `outline_review`：JSON 解析失败时必须重试/修复，或把 `auto_revised=false, applied=false` 写清楚。
2. `style_polish`：事实复核失败时优先保留事实句、局部回退，不要整篇丢弃。
3. 事实复核应能识别“数字保留但表达改写”的语义等价，而不是只靠整句匹配。

**回归测试**

- 大纲修订无效时不得标记 `auto_revised=true`。
- 润色稿保留全部关键数字与来源限定时应通过事实复核。

### P4：补齐素材与视觉

1. 若目标是“三步上手”，需新增官网 docs/manual source；当前 README 没有该信息。
2. 图片方面允许用户在素材中心手动启用被排除图片，或在有真实截图时重新采样。
3. 不要为了营销感生成未来源化的安装步骤。

**回归测试**

- 提供 docs 后，prompt 中含三步流程；不提供时不出现虚构步骤。
- 图片语义准入/手动覆盖测试。

### P5：模型能力与状态呈现

1. 如要按阶段切换模型，需要新增配置字段并让 `StageDeps` 按阶段选择 provider/model；当前不存在。
2. run 页面应显示 `final_audit.ok=false` 与发布门禁状态，避免“生成成功=可发布”的误解。

**回归测试**

- `stage_runs[].model` 能反映阶段实际模型；确定性阶段为空。
- final audit 失败时 run 详情展示阻断原因。

---

## 5. 用户明确问题的逐项回答

- **为什么 `quality_revise.skipped=true`？** 模型修订稿触发事实保护，源码在 `stage_quality_revise` 6580–6606 行整篇回退。
- **`fact_guard_failed` 具体检查失败的是什么？** `数字丢失: 18`、`数字丢失: 13`（删除内部 `fact-18/fact-13`）；`修订新增无来源事实（数字）： 11, 32, 62`（其实由 `fact-12` 支持，但因分隔符/空白解析 bug 被误判）。
- **为什么守卫失败后整个质量修订被跳过？** 当前实现只有在语义回归时做句/段级修复；纯 fact guard 失败走整篇回退分支。
- **为什么内部 fact ID 最终仍泄漏？** 唯一能删掉它们的修订稿被守卫回退，后续 style_polish 也被事实保全回退，终稿保留原文。
- **质量审查问题是否正确传递到修订阶段？** 是，`issues_forwarded=26`，包含 12 条 quality_review、7 条 editorial 必改、whole/fulltext 问题；但修订结果没有落地。
- **`final_audit.ok=false` 后发布是否真正阻止？** run 落库不阻止；正式发布链路会重新执行 final audit 并阻断。实测当前正文发布门禁 `blocked=true`。

---

## 6. 审计边界

- 未修改任何项目代码；`git status` 未见 tracked 文件变更，仅有既有未跟踪 pytest 临时目录。
- 未建议关闭事实校验；相反，建议修正误判并保留真实数字/来源/许可证保护。
- 本任务未进行大规模重构；以上为可拆分为独立编码任务的审计结论。
