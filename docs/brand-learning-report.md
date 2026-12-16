# MediaFlow AI 作者品牌与写作习惯持续进化（Prompt 05）验收报告

日期：2026-12-16

## 一、实现架构

```
确认终稿（含 AI 初稿版本）
        │
        ├─ 既有：风格规则提取（AI 偏好提案）
        └─ 新增：BrandLearningService.analyze_history(trigger="final_draft")
                 │  只生成 author_brand_proposals，不改 author_brand 配置
                 ▼
branding/learning.py（确定性分析，无模型依赖）
  ├─ 跨终稿重复表达：固定开头 / 作者自我介绍 / 固定结尾 / 作者签名
  │    · 归一化去标点空白后跨文章聚合出现次数
  │    · 判断是否仅单平台（platform 作用域）/仅单文章类型（article_type 作用域）
  │    · 活动词/日期/单篇 → temporary=true，置信度 ≤ 0.35 仅建议
  ├─ 标题风格 / 小标题风格（疑问句/数字/冒号/简短等）
  └─ 视觉排版习惯：对比 AI 初稿 → 人工终稿的结构指标
       小标题增加 / 引用块增加 / 重点提示块增加 / 加粗强调增加 /
       短段落倾向 / 代码示例增加 / 结尾新增签名
       （只统计结构计数，不把内容事实或主题词写进规则）
        ▼
风格工场「作者品牌」标签页（BrandLearningPanel）
  ├─ 作者身份 / 固定开头·结尾·签名 / 主题偏好 / 排版与视觉习惯 手动编辑保存
  ├─ 待审核建议：置信度、出现次数、适用平台/文章类型、样本文章、原始片段
  │    采纳 / 拒绝 / 手动修改（采纳前） / 禁用
  ├─ 历史学习记录 + 重新分析历史终稿
  └─ 历史版本：恢复任意历史快照（不删除历史）
```

### 关键数据表（迁移 `0015_brand_learning`）

| 表 | 用途 |
|---|---|
| `author_brand_proposals` | 学习建议：kind / field / value / description / excerpt / fingerprint / confidence / occurrences / platform / article_type / temporary / edited / evidence / status |
| `author_brand_revisions` | 配置历史版本快照：action（baseline/manual_update/approve_proposal/restore）、fields、snapshot、restore_of |
| `author_brand_field_meta` | 字段来源（manual/proposal）用于「手动配置优先」与冲突提示 |
| `brand_learning_runs` | 每次学习分析记录：分析篇数、新增/更新/跳过建议、高置信度学习示例 |

新增配置字段：`author_brand.visual_habits`（采纳视觉习惯建议后合并追加，并进入 WritingContext 的 `article_preferences`）。

## 二、置信度与晋级规则

| 场景 | 置信度 | 行为 |
|---|---|---|
| 重复 2 篇（全平台/全类型 2/2） | 0.62–0.68 | 可审核采纳；≥0.6 不标「仅建议」 |
| 重复 3 篇 | 0.78+ | 置信度随出现次数与占比上升，封顶 0.92 |
| 视觉习惯 2/2 篇 Diff 出现 | 0.70 | 建议采纳，合并追加到 `visual_habits` |
| 视觉习惯仅 1 篇出现 | 0.35 | 低置信度，仅建议 |
| 单篇临时活动文案（双十一/限时/活动/日期等） | 0.24–0.35 | `temporary=true`，仅建议，不自动启用 |
| 单篇特殊签名 | 0.30 | 低置信度建议，仅作签名候选 |
| 低置信度阈值 | `< 0.6` | `suggestion_only=true`，仅展示为建议 |

原则落地：
- 自动学习仅写提案，**不修改全局 `author_brand` 配置**；
- 采纳才写入配置，且按作用域落位：仅公众号 → `platform_overrides.wechat`；仅某文章类型 → `article_type_overrides.<type>`；全平台/全类型才写全局；
- 手动保存配置标记字段 `source=manual`，后续学习不覆盖配置并在建议上提示 `manual_conflict`（手动配置优先）；
- 拒绝/禁用的建议指纹在同指纹后续自动学习中跳过；手动编辑过的建议重学不覆盖其 `value`。

## 三、学习示例（使用 `analyze_brand_signals` 实际运行输出）

输入 7 篇合成终稿（2 篇公众号技术解析含相同开头/结尾/视觉增强、1 篇博客教程、1 篇双十一活动推文、1 篇单篇特殊签名、2 篇带 AI 初稿 Diff 的视觉习惯样本）。实际检出：

| 类型 | 建议内容 | 置信度 | 出现 | 平台 | 文章类型 | 标记 |
|---|---|---|---|---|---|---|
| 固定开头 | 大家好，我是阿伟，专注后端架构与数据库实践分享。 | 0.64 | 2 | 全平台 | technical | — |
| 作者自我介绍 | 大家好，我是阿伟，专注后端架构与数据库实践分享。 | 0.64 | 2 | 全平台 | technical | — |
| 固定结尾 | 以上就是技术解析的全部内容，我们下篇见。 | 0.64 | 2 | wechat | 全类型 | — |
| 作者签名 | —— 阿伟 | 0.64 | 2 | wechat | 全类型 | — |
| 视觉习惯 | 偏好短段落 / 倾向用小标题拆分长段落 / 倾向用引用块强调内容 / 倾向使用重点提示块 / 倾向用加粗标记重点 / 倾向补充代码示例 / 倾向在结尾增加作者签名 | 0.70 | 2/2 篇 | 全平台 | 全类型 | 仅结构变化 |
| 标题风格 | 标题偏简短 | 0.83 | 7 | 全平台 | 全类型 | — |
| 小标题风格 | 小标题偏简短 | 0.82 | 5 | 全平台 | 全类型 | — |
| 临时活动开头 | 双十一限时活动开启，今天给大家介绍年度优惠方案。 | 0.24 | 1 | 全平台 | news | `temporary=true` 仅建议 |
| 临时活动结尾 | 活动说明结束。 | 0.24 | 1 | wechat | 全类型 | `temporary=true` 仅建议 |
| 单篇特殊签名 | 作者：老周 \| 公众号：老周聊后端 | 0.24 | 1 | wechat | 全类型 | `temporary=true` 仅建议 |

每条建议均记录：`sample_articles`（文章标题/平台/类型/原始片段/确认时间）、`sample_count`、`occurrences`、`platform`、`article_type`、`confidence`、`temporary`、`suggestion_only`、`suggested_action`。

### 视觉习惯证据示例（只记录结构变化）

```
原始片段：平均段长 53.5→18.2 字，短段落占比 0.0→1.0
metrics_before: {headings:0, quotes:0, callouts:0, emphasis:0, code_blocks:0, has_signature:false}
metrics_after:  {headings:1, quotes:1, callouts:1, emphasis:2, code_blocks:1, has_signature:true}
```

主题词（如测试中的独特事实词）不会出现在建议 `value` / `description` 中。

## 四、API 与前端入口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/style/brand/overview` | 当前配置、字段来源（manual/proposal）、视觉习惯、待审核数 |
| GET | `/api/v1/style/brand/proposals?status=PENDING` | 建议列表（含样本文章/置信度/作用域/冲突提示） |
| PATCH | `/api/v1/style/brand/proposals/{id}` | 采纳前手动修改建议 value / description |
| POST | `/api/v1/style/brand/proposals/{id}/approve` | 采纳并按作用域写入配置 + 记录版本 |
| POST | `/api/v1/style/brand/proposals/{id}/reject` | 拒绝 |
| POST | `/api/v1/style/brand/proposals/{id}/disable` | 禁用（不再重复建议，不改已采纳配置） |
| POST | `/api/v1/style/brand/learn` | 重新分析历史终稿（可按平台/文章类型过滤；返回新增/更新/跳过） |
| GET | `/api/v1/style/brand/runs` | 历史学习记录与学习示例 |
| GET | `/api/v1/style/brand/revisions` | 历史版本列表 |
| POST | `/api/v1/style/brand/revisions/{id}/restore` | 恢复历史版本（新增 restore 记录，不删历史） |

风格工场新增「作者品牌」标签页；手动配置仍走既有 `PUT /api/v1/branding`，保存时自动写入版本快照并标记手动字段。确认终稿响应新增 `brand_proposals_created` / `brand_learning_run_id`。

## 五、测试结果

新增测试：
- 后端 `backend/tests/test_brand_learning.py`：**14 项全部通过**
  - 多篇相同开头（置信度/样本文章/片段/出现次数）；仅公众号固定开头 → 采纳只写平台覆盖；
  - 不同文章类型不同结尾 → 采纳只写类型覆盖；
  - 临时活动文案、单篇特殊签名 → 低置信度仅建议、配置不变；
  - 视觉习惯 Diff 学习（7 类结构信号）且不泄漏主题事实词；采纳合并写入 `visual_habits`；
  - 拒绝/禁用后不重复创建；编辑建议后重学不覆盖；手动修改覆盖 AI 学习并记录 manual，恢复历史版本可用；
  - 历史终稿重新分析聚合出现次数与学习记录；确认终稿自动学习不改全局配置；平台过滤学习。
- 前端 `frontend/tests/brandLearning.test.tsx`：**5 项全部通过**
  - 建议卡片（置信度/次数/作用域/临时与低置信度/冲突标记/样本文章展开/采纳/拒绝/禁用）；
  - 采纳前手动修改；作者身份与模板/主题/习惯保存；学习记录、重新分析、恢复历史版本；标签页入口。

全量回归：

| 检查 | 结果 |
|---|---|
| 后端全量 `pytest` | **445 passed, 1 skipped** |
| 后端 `ruff check mediaflow tests` | All checks passed |
| 前端 `npm run test` | **23 文件 / 85 项全部通过** |
| 前端 `npx tsc -b` | 通过 |
| 前端 `npm run build` | 通过 |
