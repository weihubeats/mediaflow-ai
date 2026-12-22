# 重新生产与创作配置体验

## 两种重新生产模式

`POST /api/v1/generation/jobs/{job_id}/regenerate` 支持互不混用的两种模式：

- `inherit`（按原配置重新生成）：完整复制原 Run 的最终有效 `TaskConfig`（文章类型、平台、字数、作者档案、模型及参数、素材、Prompt 覆盖等），只允许修改 `custom_instruction`；提交其它配置字段若与原配置不同会被 422 拒绝。
- `reconfigure`（重新配置创作任务）：从原 Run 配置出发，允许重新选择文章类型、平台、目标读者、内容目标、目标字数、语气、作者风格、模型与模型参数、素材、额外指令，并可通过 `template_id` 应用创作模板；新任务实际使用重新计算后的配置。

未显式传 `mode` 时，仅修改/提交 `custom_instruction` 按 `inherit` 处理；提交其它配置字段或模板按 `reconfigure` 处理。

## 提交前预览：配置差异与 Preflight

`POST /api/v1/generation/jobs/{job_id}/regenerate/preview`（别名 `/regenerate/preflight`）只计算配置，不创建任务、不修改原 Run：

- `old_config` / `new_config` / `effective_config`：旧配置、新配置与最终生效配置。
- `diff`：`changed_fields`（字段级 old/new 摘要）、`structure_changed`、`style_changed`、`impact_level`、`is_simple_polish`、`message`。当文章类型/目标字数等变化时明确提示：将改变文章结构和表达方式，不是简单润色。
- `preflight`：逐项检查文章类型与平台匹配、目标字数合理性、素材充分性、历史证据覆盖、作者风格启用状态、模型可用性、所需 Prompt 是否存在、额外指令与结构化配置是否矛盾。只返回 `warnings` / `suggestions` / `checks`，不会静默修改配置。
- `config_snapshot`：与即将创建的新 Run 相同的配置快照。

## 创作模板

- `GET /api/v1/generation/templates`：返回内置模板与用户自定义模板（`items` / `templates`）。
- `POST /api/v1/generation/templates`：保存自定义模板（`name`、`description`、`config`）；模板校验与 `TaskConfig` 一致，但不允许包含素材字段。
- `GET /api/v1/generation/templates/{id}`、`PUT`、`DELETE`：读取、更新、删除；内置模板只读。
- 内置模板：
  - `builtin-wechat-project-recommendation`：微信公众号项目推荐，`project_recommendation / wechat / 1500 字`，高口语化、短段落、场景型标题、明确推荐结论。
  - `builtin-wechat-deep-analysis`：微信公众号技术深度分析，`deep_analysis / wechat / 3000 字`，技术细节优先、保留证据链、技术解释充分。
- `POST /api/v1/generation/jobs` 与重新生产接口均支持 `template_id`；应用模板时用户显式提交字段优先于模板值。

## 与 Run 绑定的最终有效配置快照

每个新 Run 在 `generation_jobs.config_snapshot` 保存配置快照（迁移 `0029_generation_config_snapshot`），并在任务详情/列表的 `config_snapshot` 返回：

- `submitted` / `submitted_config`：用户提交的配置与原始请求字段；
- `template` / `template_source` / `template_values`：模板来源（id/name/builtin/description）与模板配置；
- `defaults`：默认值（默认文章类型/平台/字数、设置页作者档案、当前模型与默认参数）；
- `user_overrides`：用户显式提交的覆盖字段；
- `effective` / `effective_config`：最终生效的完整 `TaskConfig`；
- `conflict_diagnostics` / `conflicts`：风格与指令冲突诊断；
- `model` / `model_parameters`：最终模型、供应商、参数（含默认参数合并后的生效值）；
- `preflight`、`diff`、`mode`、`source_job_id`。

`RunDetailPage` 的重新生产弹窗支持模式切换、模板列表/保存/选择、完整创作配置字段、实时配置差异与 Preflight 警告/建议；新建的重新配置 Run 详情页展示绑定的配置快照、来源 Run、模板与旧/新配置差异。
