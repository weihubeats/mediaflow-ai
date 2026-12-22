# Editorial Engine 升级：Claim Attribution、来源限定、重复观点与段落修订

本次升级基于最新 15 阶段 Generation Engine，不保留旧 Editorial Revision Prompt 的整篇 `content` 输出协议作为唯一入口，同时后端继续兼容旧协议，保证已有脚本、Mock 与测试平滑过渡。

## 1. Claim Attribution Engine

实现位于 `backend/mediaflow/generation/editorial_engine.py`，结构化记录定义在 `backend/mediaflow/generation/schemas.py`。

每条 Claim 记录包含：

- `claim_id`
- `evidence_ids`
- `attribution_type`：`official_statement` / `source_verified` / `third_party_verified` / `user_experience` / `inference` / `unknown`
- `verification_status`：`verified` / `partial` / `unverified` / `user_provided` / `inference`
- `required_qualifier`：正文建议使用的自然限定
- `attribution_scope`：`official_document` / `single_file` / `module_or_repo` / `third_party_source` / `user_experience` / `inference` / `unknown`
- `scope_limit`、`recommended_expression`、`location`、`source_ids`、`source_urls`、`evidence_types` 等审计字段

归属规则：

- **official_statement**：可写“项目文档介绍”“项目 README 介绍”“项目 README 给出的数据”，不得伪装成独立实测；
- **source_verified**：可写“源码显示”，只描述证据覆盖的实现；单个采样文件标记为 `single_file`，限制不能推断整个项目能力；
- **third_party_verified**：必须标注第三方来源；
- **user_experience**：只有在 `user_observation` 真实体验素材存在时生成，不虚构体验；
- 其余未知/推断明确标为未知或推断。

Claim 记录会随写作 Prompt、编辑修订 Prompt、`DraftSections`、`RevisionReport`、`EditorialQualityReport` 与最终 `QualityReport` 持久化，供审计和后续改写使用。

## 2. 分层来源限定策略

`refine_source_qualification` / `apply_layered_source_qualification` 在 Editorial Revision 末尾执行确定性收口：

1. 段落/章节首次出现来源时自然交代来源；
2. 同一来源连续引用时沿用上下文，后续段落不重复机械限定；
3. 来源切换（如官方声明 → 源码/第三方/用户体验）时重新说明；
4. 官方数据表格前统一说明数据归属，表格行不逐行追加免责声明；
5. 同一个 caveat/口径说明只保留一处，重复 caveat 不跨章节反复出现。

该策略只调整来源表达和重复 caveat，不修改数字、单位、比较对象、结论强度或核心事实；官方声明仍保持“非独立实测”的事实边界。

## 3. 重复观点检测

`detect_duplicate_viewpoints` / `build_duplicate_viewpoint_report` 输出重复内容的位置、摘录、相似度、处理建议与推荐动作，覆盖：

- `same_viewpoint`：跨章节同一观点或换词复述；
- `repeated_conclusion`：重复结论；
- `repeated_caveat`：重复 caveat/口径说明；
- `opening_ending_repeat`：开头结尾重复；
- `paraphrased_paragraph`：段落级换词复述。

检测结果在编辑修订 Prompt、`RevisionReport.duplicate_report`、`EditorialQualityReport.duplicate_report` 与最终 `QualityReport.duplicate_report` 中可见；作为质量审查的诊断参考，不直接改变既有 PASSED/WARNING 判定语义。

## 4. 微信公众号项目推荐表达评价

`evaluate_expression_style` 提供 8 个维度：

- 场景痛点 (`scene_pain_point`)
- 鲜明观点 (`distinct_opinion`)
- 读者收益 (`reader_benefit`)
- 可操作步骤 (`actionable_steps`)
- 可读性 (`readability`)
- 过度保守措辞 (`over_conservative_wording`)
- 研究报告术语 (`research_report_terminology`)
- 个人表达 (`personal_voice`)

评价基于结构、场景词、观点/收益/步骤信号、过度保守短语与报告术语统计；Emoji 与口语词只统计，不参与“更像公众号”的加分。评价结果写入 `RevisionReport.expression_evaluation`、`EditorialQualityReport.expression_evaluation` 与最终 `QualityReport.expression_evaluation`。

## 5. 段落级编辑修订

当前 7 个编辑任务保持原任务 key 序列，但指令改为按段落执行，允许：

- 重写句子/段落；
- 合并重复段落、拆分长段落；
- 调整章节顺序；
- 优化文章标题与章节小标题；
- 重写开头与结尾。

`gen_editorial_revision.j2` 输出优先使用 `edits` 段落协议：

```json
{
  "task": "structure_optimization",
  "edits": [
    {
      "location": "章节/段落范围",
      "action": "rewrite / merge / split / delete / insert / reorder_sections / rewrite_heading / no_change",
      "before": "修改前原文",
      "after": "修改后文本",
      "reason": "修改原因"
    }
  ],
  "changes": []
}
```

后端 `apply_paragraph_edits` 支持 `edits` 新协议和旧 `content` 协议；每次修改记录 `RevisionDiff`（`before`、`after`、`unified_diff`、`action`、`accepted`），并挂到 `EditTaskResult.diffs`、`RevisionReport.revision_diffs` 与 `RevisionChange.before/after/diff`。

事实保护仍使用 Fact Ledger，只回退破坏事实信号的段落；局部段落编辑失败或某一条 edit 找不到目标时只跳过该局部修改，不影响其他段落或整篇文章。Fact Ledger 的来源限定保护已兼容自然来源改写（如“项目方声称”→“项目 README 介绍”）以及重复 caveat 的局部删除。

## 6. 验收测试

- `backend/tests/test_editorial_engine_upgrade.py`：Claim 归属、分层来源限定、重复观点、8 维表达评价、段落 edits 协议与 Diff、局部失败、OpenIDEA 固定素材验收；
- 原有 `test_drafting_revision_rewrite.py`、`test_quality_engine_publishing.py` 与 `test_generation_pipeline.py` 继续通过。

> 注意：修改 `.j2` 模板后，已有本地数据库里的 `prompt_templates` 覆盖层需要通过 `PUT /api/v1/prompts/{key}` 同步 DB，否则运行时会继续使用旧模板。
