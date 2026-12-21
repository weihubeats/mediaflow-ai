# 任务五：MediaFlow AI 发布前质量门禁

## 一、目标与结论

发布链路原本只校验「平台能力 / Markdown 预览错误 / 参考来源 WARNING」，`QualityReport` 虽已落库（含 `content_hash`、`version_no`、问题列表），但 `PublishersService` 从未读取。

本次改造建立统一门禁 `mediaflow/quality/publish_gate.py`，`preview`、`publish`、`thread_preview`、`publish_thread` 共用同一套读取与判定逻辑：

- **阻断（blocked）**：严重事实问题、必须修复的 critical / 需重生成问题、参考来源 BLOCKER，**不能用确认绕过**；
- **需确认（needs_confirmation）**：非事实类 major 问题、参考来源 WARNING、低分报告、AI/采集来源缺少报告、报告过期/被拒绝，必须显式 `confirm_quality=true` 并写入确认记录；
- **仅建议（suggestion）**：minor/info、风格一致性/个人风格偏好，**不阻断发布**；
- 重新编辑文章后旧报告 `content_hash` 不匹配，只标记为 `stale`，绝不当成最新有效报告；
- 发布权限、平台授权、Markdown 校验、参考来源校验全部保留，门禁叠加在既有校验之后。

## 二、发布门禁流程图

```mermaid
flowchart TD
    A[请求 preview / publish / thread_preview / publish_thread] --> B{平台能力与授权校验<br/>_ensure_capability}
    B -- 不通过 --> X1[422 明确拒绝<br/>不写导出记录]
    B -- 通过 --> C[读取文章当前内容]
    C --> D[Markdown 预览/结构/图片校验<br/>analyze_markdown]
    D -- 有 BLOCKER 级预览错误 --> X2[422 发布前 Markdown 校验未通过]
    D -- 通过 --> E[参考来源校验<br/>reference_report]
    E -- 有 BLOCKER --> F1[门禁 blockers += reference_blocker]
    E -- 有 WARNING --> F2[门禁 warnings += reference_warning<br/>需 confirm_warnings 或 confirm_quality]
    E -- 通过 --> G
    F1 --> G
    F2 --> G
    G[load_latest_valid_quality_report<br/>按 article_id 取报告，按 content_hash 判定有效] --> H{报告状态}
    H -- content_hash 匹配且状态<br/>EVALUATED/REVISED/ACCEPTED --> I[valid：读取 report.issues]
    H -- 有历史报告但 content_hash 不匹配 --> J[stale：旧报告失效]
    H -- 最新同内容报告为 REJECTED --> K[rejected：结果未被采纳]
    H -- 无报告 / 仅 REVISE_FAILED --> L[missing：无有效报告]
    I --> M{逐条问题分级<br/>classify_quality_issue}
    M -- critical / factual major /<br/>claim_conflict / need_regenerate major --> N1[blocker]
    M -- 其他 major --> N2[warning]
    M -- minor/info / style_consistency --> N3[suggestion]
    J --> O1[warning: quality_report_stale]
    K --> O2[warning: quality_report_rejected]
    L --> P{文章来源}
    P -- manual / import --> O3[suggestion: 允许发布，建议评估]
    P -- ai / pipeline / trending / source --> O4[warning: quality_report_missing<br/>需 confirm_quality]
    N1 --> Q[聚合 gate]
    N2 --> Q
    N3 --> Q
    O1 --> Q
    O2 --> Q
    O3 --> Q
    O4 --> Q
    Q --> R{blockers > 0?}
    R -- 是 --> S1[blocked=true / can_publish=false<br/>publish 抛 422，确认也不能绕过]
    R -- 否 --> T{warnings > 0?}
    T -- 是 --> S2[needs_confirmation<br/>publishable=false<br/>未确认 422；确认后记录并发布]
    T -- 否 --> S3[passed<br/>publishable=true 可直接发布]
```

## 三、最新有效质量报告的读取方式

`load_latest_valid_quality_report(session_factory, article_id, content_hash)`：

1. 按 `article_id` 查询全部 `quality_reports`，按 `round desc, created_at desc` 排序；
2. 计算当前正文 sha256（与 `QualityService._hash_content` 完全一致），只认 `content_hash == 当前正文指纹` 的报告；
3. 同一内容的最新报告为 `REJECTED` → 状态 `rejected`，不回退使用更早报告；
4. 跳过 `REVISE_FAILED` 子报告（修订失败未改变正文），继续找父级有效评估；
5. 有效状态：`EVALUATED` / `REVISED` / `ACCEPTED`，且 `report` 非空；
6. 有历史报告但指纹全部不匹配 → `stale`（旧报告只作为 `latest_report` 追溯，不参与判定）；
7. 完全没有报告 → `missing`。

## 四、问题三级分流规则

| 级别 | 触发条件 | 发布行为 |
| --- | --- | --- |
| blocker | 任意维度 `critical`；`factual_accuracy` 的 `major/critical`；`claim_conflict_*`；其他 `major` 且 `need_regenerate=true`；参考来源 `BLOCKER`（引用失效/伪来源/路径行号错误等） | `can_publish=false`、`publishable=false`，`publish` 返回 422，**确认不能绕过** |
| warning | 其他 `major`（如重复段落、章节重复结论、篇幅严重偏离、空链接等）；参考来源 `WARNING`；质量评分 < 60；AI/采集来源无报告；报告 `stale` / `rejected` | `can_publish=true`、`publishable=false`、`requires_confirmation=true`；`publish` 未确认返回 422，确认后成功并写入确认记录 |
| suggestion | `minor` / `info`；`style_consistency` 维度（含风格偏好/文章类型贴合度，即使 major）；`manual/import` 来源无报告提示 | 仅提示，不阻断、不需要确认 |

> 普通风格偏好（`style_consistency`）被显式排除在 blocker/warning 之外，只作为 suggestion。

## 五、无质量报告时的产品策略

| `creation_source` | 无报告策略 | 行为 |
| --- | --- | --- |
| `manual` / `import` | allow | 允许直接发布，返回 suggestion「尚未进行质量评估，建议发布前评估」 |
| `ai` / `pipeline` / `trending` / `source` | confirm | 返回 warning `quality_report_missing`，需 `confirm_quality=true` 才能发布，并记录确认 |

## 六、API 行为变化

### 1. `POST /api/v1/publish/preview`（响应新增字段，兼容旧字段）

新增：
- `quality_gate`：完整门禁结果（`status`、`blocked`、`can_publish`、`requires_confirmation`、`publishable`、`report_state`、`report`、`latest_report`、`stale_report_count`、`creation_source`、`policy`、`blockers`、`warnings`、`suggestions`、`must_fix`、`counts`、`summary`）
- `quality_report`：当前有效报告元信息（过期/无报告时为 `null`）
- `quality_status`：`passed` / `needs_confirmation` / `blocked`
- `quality_blockers` / `quality_warnings` / `quality_suggestions` / `quality_requires_confirmation`
- `blocked`：是否存在阻断项或预览错误

语义变化：
- `can_publish` 现在 = 平台能力 && 无预览错误 && 质量门禁未阻断；
- `publishable` 现在 = `can_publish` && 质量门禁不需要确认；
- `requires_confirmation` 现在 = 质量门禁需确认（包含参考来源 WARNING、质量警告、无报告/过期策略），且无预览错误、未阻断；
- 原有 `reference_report` / `reference_status` / `reference_blockers` / `reference_warnings` 保持不变。

### 2. `POST /api/v1/publish/platform/{platform}`

请求体新增 `confirm_quality: true`（也可放在 `options.confirm_quality`）。兼容原有 `confirm_warnings`：

- 阻断项 → `422`，`message` 以「发布前质量门禁未通过：」开头，列出前 5 条 blocker；
- 仅参考来源 WARNING → 沿用「发布前参考来源存在 WARNING，请确认后重试（options.confirm_warnings=true）」；
- 其他需确认项 → 未确认返回 `422`「发布前质量检查存在需确认项，请确认后重试（options.confirm_quality=true）」；
- 确认后成功发布，响应与导出记录写入：
  - `quality_report_id`
  - `quality_report_version`（报告评估时的文章版本号）
  - `quality_confirmed_at`
  - `quality_gate`（发布时门禁快照）
  - `quality_confirmation`（确认行为：`confirmed`、`action=confirm_publish`、`method=confirm_quality|confirm_warnings`、`confirmed_at`、`report_state`、`report_id`、`report_version`、`report_round`、`report_status`、`report_content_hash`、`confirmed_codes`、`confirmed_messages`）
- 平台调用失败产生的 `FAILED` 导出记录同样保存门禁快照与确认记录，便于审计。

### 3. `POST /api/v1/publish/thread/preview`

响应新增与 `preview` 相同的 `quality_*` / `blocked` 字段；`can_publish`、`requires_confirmation`、`publishable` 纳入质量门禁。

### 4. `POST /api/v1/publish/thread`

请求体新增 `confirm_quality` / `confirm_warnings`（也可放 `options`）；发布前执行与 `publish` 一致的 Markdown / 参考来源 / 质量门禁校验。响应（发布请求详情）与导出记录新增 `quality_gate`、`quality_confirmation`、`quality_report_id`、`quality_report_version`，同时保留在 `options` 中。

### 5. `GET /api/v1/publish/records` / `GET /api/v1/publish/requests/{id}`

导出记录序列化新增 `quality_report_id`、`quality_report_version`、`quality_confirmed_at`、`quality_gate`、`quality_confirmation`；发布请求序列化顶层新增 `quality_gate`、`quality_confirmation`、`quality_report_id`、`quality_report_version`。

### 6. 数据库迁移 `0022_publish_quality_gate`

`export_records` 新增列（全部可空或带默认值，历史记录无需回填）：
`quality_report_id`、`quality_report_version`、`quality_confirmed_at`、`quality_gate`、`quality_confirmation`。

## 七、修改文件清单

| 文件 | 说明 |
| --- | --- |
| `backend/mediaflow/quality/publish_gate.py`（新增） | 最新有效报告读取、三级分类、门禁评估、确认记录构造 |
| `backend/mediaflow/publishers/service.py` | `preview` / `publish` / `thread_preview` / `publish_thread` 接入门禁与审计字段；`_record` / `_record_twitter_export` / `serialize_record` 持久化与序列化 |
| `backend/mediaflow/api/v1/publish.py` | `/platform/{platform}` 与 `/thread` 接收 `confirm_quality` |
| `backend/mediaflow/models/article.py` | `ExportRecord` 新增质量门禁审计字段 |
| `backend/mediaflow/migrations/versions/0022_publish_quality_gate.py`（新增） | 迁移 0022 |
| `backend/tests/test_publish_quality_gate.py`（新增） | 12 个测试覆盖 7 场景 + 分类/报告选择/引用阻断/迁移往返 |

## 八、测试覆盖与结果

`tests/test_publish_quality_gate.py`（12 passed）：

1. `test_issue_classification_tiers`：blocker / warning / suggestion 分类（含 style_consistency 永远 suggestion）；
2. `test_latest_valid_report_selection_rules`：missing → valid → 跳过 REVISE_FAILED → rejected 不回退 → stale；
3. `test_qualified_article_passes_gate_with_real_evaluation`：真实 `evaluate(use_ai=false)` 质量合格 → `passed`，可发布、无需确认；
4. `test_severe_factual_issue_blocks_publish`：严重事实问题 → `blocked`，即使 `confirm_quality=true` 也 422，且不写导出记录；
5. `test_only_style_suggestions_do_not_block`：仅风格建议（含 style major）→ `passed`，`can_publish=true`、`publishable=true`、无需确认；
6. `test_missing_report_policy_by_creation_source`：manual 允许并提示；AI 来源需确认，未确认 422 且无记录；
7. `test_stale_report_after_edit_requires_confirmation`：编辑后旧报告 `stale`，不作为有效报告；旧阻断不误用，但必须确认；确认后记录旧报告 id/version 与确认行为；
8. `test_manual_confirmation_records_behavior_and_report_version`：major 非事实问题需确认；确认后记录 `quality_report_id/version/round/content_hash/confirmed_codes/confirmed_at`，记录 API 可回读；
9. `test_wechat_and_twitter_publish_respect_quality_gate`：微信公众号合格直接发布并记录快照；Twitter 单条与推文串未确认 422、确认后成功并写入请求与导出记录；
10. `test_export_record_serialization_includes_quality_audit_fields`：导出记录序列化字段；
11. `test_reference_blockers_are_gate_blockers`：引用失效 BLOCKER 进入统一门禁并阻断；
12. `test_migration_0022_export_quality_gate_roundtrip`：0022 升级/回滚/再升级。

回归测试：
- 相关发布/质量/文章/渲染回归：`211 passed, 1 skipped`（含 `test_publish_center.py`、`test_reference_source_gate.py`、`test_twitter_thread.py`、`test_quality.py`、`test_e2e_scenarios.py` 等）；
- 后端全量：`1170 passed, 1 skipped, 24 warnings in 695.29s`（命令：`cd backend && .venv/bin/python -m pytest tests/ -q`）；
- 前端：`npm run test`（33 文件 / 130 用例通过）、`npx tsc -b`、`npm run build` 通过；
- 静态检查：`ruff check mediaflow tests` 通过。
