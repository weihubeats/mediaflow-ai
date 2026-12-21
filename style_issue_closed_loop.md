# 任务四交付物：作者风格一致性进入质量审查与修订闭环

## 一、结论摘要

改动前：`style_compliance_checks()`（段落/Emoji/口语/标题/源码路径等指标）只在 `style_polish` 与
`final_validation` 被调用，风格偏离仅写入 warnings；`stage_quality_review` 的 `issue_records` 不含风格问题，
`stage_quality_revise` 自然无法修订。改动后：显式作者风格被违反会生成结构化 issue 进入修订清单，
事实边界相关偏离只记录，修订后做风格/事实/引用复核并记录问题关闭，按 run 限制风格修订轮次防循环。

## 二、Issue 生成 → 修订 → 复核 完整调用链

```
[GenerationContext.effective_style]  (resolve_effective_style：article_override > author_explicit > type_default)
        │
        ▼
stage_quality_review (stages.py)
        │  article_text = _assembled_content(ctx)
        │  build_author_style_issues(article_text, _effective_style_for_ctx(ctx), article_type, style_rules)
        │      └─ 复用 style_compliance_checks() 的指标与偏离判定（阈值单一来源）
        │      └─ 三级分流：
        │         · must_fix    = 作者显式(source=author_explicit/article_override) + 严重偏离
        │         · suggest     = 作者显式 + 轻度偏离（局部语气/节奏）
        │         · record_only = 类型默认兜底 / 事实边界字段(technical_simplification, opinion_strength) / 未知
        │  actionable(must_fix+suggest) → add_issue(source="author_style", severity, fixable,
        │         style_field, fingerprint, local_only=True, preserve_facts=True) → issue_records
        │  record_only → ctx.warnings（"作者风格（仅记录）"），不进 issue_records
        │  stage output: author_style_review = {must_fix, suggest, record_only, metrics, summary}
        ▼
stage_quality_revise (stages.py)
        │  ① 防循环：ctx.extra["style_revision_round"] >= MAX_STYLE_REVISION_ROUNDS(1)
        │            → 从 review_records 与 issues 中剔除 author_style，仅告警，不转发
        │  ② issues_payload 转发风格 issue 时带上 severity/fixable/style_field/fingerprint/
        │            local_only/preserve_facts（非风格 issue 保持原结构，向后兼容）
        │  ③ prompt: quality_revise.j2 新增「作者风格问题修订规则」——
        │     只改 style_field 对应表达、不整篇重写、不动数字/代码/路径/引用/结论、
        │     conflict_with_facts 跳过、不统一口语化、record_only 不在清单
        │  ④ _generate_json → revised；既有事实保护继续执行：
        │     recheck_revision_claims + detect_semantic_regressions + quality_trace.introduced_issues
        │     → 回退问题句或保留原文（防御「修订后出现新的事实错误」）
        │  ⑤ 复核：compare_style_revision(original, revised, effective, forwarded, round)
        │     └─ 重新跑风格检查 → before/after 严重度计数、improved、closed/remaining fingerprint
        │     └─ check_reference_preservation → URL / 源码路径 / Markdown 链接是否丢失
        │     └─ facts_and_conclusions_preserved = 引用未丢
        │  ⑥ 输出 style_revision 报告；仅当实际转发了风格 issue 才占用一轮并写回 ctx.extra
        ▼
输出可追溯：quality_review.issue_records[].severity/style_field/fingerprint
            quality_revise.style_revision.{before,after,closed_issue_ids,remaining_issue_ids,
                                          improved,reference_preservation,round}
```

## 三、三级分流实测（同一篇文章同时命中三类）

| 字段 | 来源 | 现象 | 分流 |
| --- | --- | --- | --- |
| emoji_level=none | author_explicit | 正文 6 个 Emoji（严重） | must_fix |
| paragraph_length_preference=short | author_explicit | 平均段长超阈值但比例未达严重线 | suggest |
| technical_simplification=accessible | author_explicit | 出现 3+ 源码路径（与事实严谨冲突） | record_only |

## 四、五项测试场景（tests/test_style_issue_closed_loop.py，14 passed）

1. 完全符合作者风格 → actionable=0，ok=True。
2. 明显偏离（显式 none 却大量 Emoji）→ must_fix 结构化 issue，带 local_only/preserve_facts。
3. 少数段落偏离 → 仅 suggest，不升级 must_fix。
4. 风格与事实冲突（accessible + 多源码路径）→ record_only，不进修订清单。
5. 修订后出现新的事实错误（42%→87% 无来源）→ 事实保护守卫拦截/保留原文。

附加：真实 stage_quality_review 生成 author_style issue_records；stage_quality_revise 转发并
在修订后记录问题关闭；轮次上限后不再转发；修订模板声明局部修改规则；引用丢失检测。

## 五、修改文件

- 新增 `backend/mediaflow/pipeline/style_issue_review.py`：三级分流、引用保护、前后对比/关闭记录。
- 新增 `backend/tests/test_style_issue_closed_loop.py`：14 个用例覆盖全部场景。
- `backend/mediaflow/pipeline/stages.py`：
  - review 阶段调用 build_author_style_issues 并写入 issue_records / warnings / stage output；
  - `add_issue` 支持扩展字段；
  - revise 阶段防循环、转发风格元数据、写入模板规则变量、修订后 compare_style_revision 与轮次计数。
- `backend/mediaflow/prompts/quality_revise.j2`：新增作者风格局部修订规则段（6 条）。

## 六、特别要求落实

- 不为符合风格牺牲事实：事实边界字段强制 record_only；修订 issue 带 preserve_facts=true；
  模板禁止删改数字/代码/引用；既有 Claim/语义回归守卫不变。
- 不统一口语化：只有作者显式设置才生成可修复 issue；模板明确「不要把所有文章改成同一种口语化表达」；
  类型默认值只记录不强制。
- 防无限循环：单篇风格修订轮次上限 1，超限后从 issue 列表与字符串列表双重剔除风格 issue。

## 七、测试结果

- 新测试文件：14 passed。
- 受影响套件（quality/style/prompt）：119 passed, 1 skipped（既有 SAWarning 无关）。
- ruff check mediaflow tests：通过。
- 全量后端测试：**1158 passed, 1 skipped**（613s，0 失败；24 条 warning 均为既有 SQLAlchemy GC / pytest-asyncio 弃用提示）。
