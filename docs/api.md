# REST API 文档

所有接口前缀 `/api/v1`，默认仅监听 `127.0.0.1:8200`。请求/响应 JSON（导出/媒体文件
下载除外）。错误统一返回：

```json
{ "code": "validation_error", "message": "可读错误信息" }
```

常见错误码：`validation_error`(422) / `not_found`(404) / `invalid_state`(409) /
`external_service_error`(502)。静态文件与导出文件通过 `/files/<相对存储路径>` 访问。

## 系统与健康

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查（status/db/storage/version） |
| GET | `/system/info` | 数据目录/统计/版本信息 |
| POST | `/system/backup` | 创建 SQLite 在线备份并 integrity_check，返回 filename/size/integrity |
| GET | `/system/backups` | 备份列表 |
| DELETE | `/system/backups/{filename}` | 删除备份（校验文件名） |
| POST | `/system/publish` | 旧版导出入口（等价 `/publish/export`，请求 field 为 `format` 可选） |
| GET | `/system/exports` | 旧版导出记录列表（兼容 `export_records`） |

## 文章与版本

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/articles` | 创建文章 `{title, content?, ...}` |
| GET | `/articles?q=&limit=&offset=` | 列表 + FTS5 搜索 + total |
| GET | `/articles/{id}` | 文章详情（含发布状态等） |
| PATCH | `/articles/{id}` | 更新标题/正文/分类等（支持版本一致性校验） |
| DELETE | `/articles/{id}` | 删除（级联版本，素材引用置空） |
| POST | `/articles/{id}/titles` | 生成候选标题 |
| POST | `/articles/{id}/versions?note=&source=` | 保存当前正文为版本 |
| GET | `/articles/{id}/versions` | 版本列表（倒序） |
| GET | `/articles/{id}/versions/{version_no}` | 版本内容 |
| POST | `/articles/{id}/versions/{version_no}/restore` | 恢复版本（恢复前自动备份当前内容） |

## 图片资产

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/assets/download` | 入队下载图片 `{url, article_id?, source_id?}`（dedup） |
| GET | `/assets?article_id=&source_id=&limit=&offset=` | 素材列表 |
| GET | `/assets/{id}` | 素材元数据 |
| GET | `/assets/{id}/file` | 读取素材文件（Content-Type 为图片） |
| DELETE | `/assets/{id}` | 删除数据库行与存储文件 |

## 任务

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/tasks?type=&status=&limit=&offset=` | 任务列表 |
| GET | `/tasks/{id}` | 任务详情（status/progress/attempts/result/last_error） |
| GET | `/tasks/{id}/logs` | 任务日志 |
| POST | `/tasks/{id}/cancel` | 取消（PENDING 直接 CANCELLED；RUNNING 协作取消） |
| POST | `/tasks/{id}/retry` | 失败/取消任务手动重试 |

任务类型：`download_image`、`ai_generate`、`source_fetch`、`pipeline_generate`、
`trending_collect` 等。终态：`SUCCESS / FAILED / CANCELLED`；服务重启时 RUNNING
残留自动恢复或不重复执行。

## AI 助手（单次调用）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/ai/generate` | 入队生成任务 `{article_id, instruction, mode: create\|polish\|continue}` |
| POST | `/ai/paragraph` | 段落辅助改写（同步） |
| GET | `/ai/providers` | 可用 Provider 与模式 |
| POST | `/ai/test` | 测试当前 AI Provider 连通性 |

## 多阶段创作管线

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/article-types` | 文章类型目录（8 类型 key/label/description/section_roles/writing_template/is_primary、default_type） |
| POST | `/pipeline/runs` | 创建生成运行 `{mode, source_id?, manual_text?, target_words?, platform?, article_type?, instruction?, extra?}` |
| GET | `/pipeline/runs` | 运行列表 |
| GET | `/pipeline/stages` | 阶段定义（key/label 顺序，共 20 阶段） |
| GET | `/pipeline/runs/{run_id}` | 运行详情（status/current_stage/completed_stages/stage_runs/stage_outputs/config_snapshot/article_id） |
| POST | `/pipeline/runs/{run_id}/regenerate` | 整篇重新生产（新建 run 全链路重跑；可覆盖 `instruction` / `target_words` / `article_type`，不传 `article_type` 沿用上次，空串重新自动判断） |
| POST | `/pipeline/runs/{run_id}/cancel` | 取消 |
| POST | `/pipeline/runs/{run_id}/resume` | 断点恢复/从 `extra.start_stage` 重跑 |
| PUT | `/pipeline/runs/{run_id}/outline` | 编辑大纲（裁剪后续阶段输出） |
| POST | `/pipeline/runs/{run_id}/sections/{section_id}/regenerate` | 单章重生成 |
| POST | `/pipeline/runs/{run_id}/title` | 选择候选标题更新文章 |
| POST | `/pipeline/runs/{run_id}/titles/regenerate` | 重新生成标题 |
| GET/PUT | `/prompts` / `/prompts/{key}` | Prompt 模板列表/读取/覆盖（数据库版本） |
| PUT | `/prompts/style-rules` | 写作风格规则提示词 |
| GET | `/prompts/{key}/versions` | 模板版本历史 |

## 多来源采集

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/sources/inspect` | 仅 URL 检测来源类型与可用性 |
| POST | `/sources/fetch` | 入队抓取 `{url, force?}`，返回 `{reused, source, task}` |
| POST | `/sources` | 直接保存手动来源 `{title, content, url?}` |
| GET | `/sources?limit=&offset=` | 来源列表 |
| GET | `/sources/{id}` | 来源详情（source_type/fetch_status/content/metadata/has_analysis） |
| POST | `/sources/{id}/refetch` | 重新抓取 |
| GET | `/sources/{id}/analysis` | GitHub 仓库确定性分析报告（project/sections/sampling/extracted_images，每节带 evidence） |
| DELETE | `/sources/{id}` | 删除来源 |

## 热点探索

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/trending?source=&category=&status=&q=&limit=&offset=` | 热点列表 |
| GET | `/trending/sources` | 来源目录与启用/配置状态 |
| POST | `/trending/collect` | 触发采集任务（可指定来源） |
| POST | `/trending/collect/retry` | 重试失败的热点采集任务 |
| PATCH | `/trending/{id}/bookmark` | 收藏/取消收藏 |
| PATCH | `/trending/{id}/status` | 更新状态/自定义分类（记录 category_origin=user） |
| POST | `/trending/{id}/analyze` | AI 分析（origin 事实 + inference 推断 + disclaimer） |
| POST | `/trending/{id}/compose` | 抓取原文 → 创建技术模式管线生成文章 |

## 去 AI 味

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/PUT | `/deai/rules` | 规则列表/在线启停与自定义 |
| POST | `/deai/articles/{article_id}/analyze` | 分析文章 AI 味，产出 pass 与 issues |
| POST | `/deai/passes/{pass_id}/rewrite` | 按 issues 生成修订（FactSnapshot 门禁） |
| GET | `/deai/articles/{article_id}/passes` | 文章的检测/修订记录 |
| GET | `/deai/passes/{pass_id}` | pass 详情（含 diff/score/校验结果） |
| POST | `/deai/passes/{pass_id}/apply` | 应用（存前文版本 + 结果版本） |
| POST | `/deai/passes/{pass_id}/reject` | 拒绝 |
| POST | `/deai/passes/{pass_id}/undo` | 撤销（再存撤销版本） |

## 个人风格

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `/style/rules` | 规则列表/手动新建（同指纹自动聚合） |
| PATCH/DELETE | `/style/rules/{id}` | 启停/修改/删除规则 |
| GET | `/style/profile` | 当前风格画像 |
| GET | `/style/conflicts` | 冲突规则 |
| POST | `/style/rules/{keep_id}/merge/{drop_id}` | 合并冲突规则 |
| POST | `/style/final-drafts` | 确认终稿（`auto_evolve` 默认 true，自动提取 PENDING 提案） |
| GET | `/style/final-drafts` | 终稿列表 |
| GET | `/style/final-drafts/preview/{article_id}` | 终稿确认前 Diff 预览 |
| GET | `/style/final-drafts/{draft_id}` | 终稿详情 |
| GET | `/style/proposals?status=PENDING\|APPROVED\|REJECTED` | 提案列表 |
| POST | `/style/proposals/{id}/approve` | 审核通过（写入/合并规则） |
| POST | `/style/proposals/{id}/reject` | 拒绝提案（同指纹不再重复提议） |
| POST | `/style/evolution/run` | 手动进化分析最近 N 篇终稿 |
| GET | `/style/evolution/history` | 进化历史 |
| POST | `/style/evolution/{id}/undo` | 撤销某次进化 |
| POST | `/style/import` | 范文导入（urls / markdowns） |
| GET | `/style/imported` | 已导入范文 |
| GET | `/style/corpus/search` | 语料检索 |
| GET | `/style/context-preview?platform=&article_type=` | 预览注入 Prompt 的风格上下文 |
| POST | `/style/test` | 风格化对照测试 |
| GET | `/style/compare/meta` | A/B/C 对比模式说明、默认参数、结构反馈维度与免责声明 |
| POST | `/style/compare/estimate` | 估算调用次数（3 次）/预计 Token/费用（仅配置价格时；不调用模型） |
| POST/GET | `/style/compare/runs` | 创建 A/B/C 对比任务（同配置进行中返回 409）/历史记录 |
| GET | `/style/compare/runs/{run_id}` | 对比详情（Prompt 快照、上下文、三版本、确定性对比、反馈） |
| POST | `/style/compare/runs/{run_id}/cancel` | 取消进行中的对比任务 |
| POST | `/style/compare/runs/{run_id}/resume` | 恢复失败/部分成功/已取消任务（跳过已成功版本） |
| GET/POST | `/style/compare/runs/{run_id}/feedback` | 读取/保存人工反馈（可 add_to_learning 生成 PENDING 提案） |
| POST | `/style/compare/runs/{run_id}/feedback/to-learning` | 反馈转为待学习建议（只生成 PENDING 提案） |

## 发布中心（Prompt 07）

> 凭证配置：`PUT /api/v1/settings/publish`；凭证不会明文返回。

### GET `/publish/providers`

返回平台能力目录与导出格式：

```json
{
  "providers": [
    {
      "platform": "wechat", "label": "微信公众号", "provider": "wechat",
      "mode": "real_publish",
      "status_label": "已实现真实发布",
      "reason": "", "configured": false, "can_publish": false,
      "missing_fields": ["app_id", "app_secret", "thumb_media_id"],
      "supports_manual_export": false,
      "manual_export_formats": [],
      "formats": ["wechat_html"],
      "limits": {"title_max": 64},
      "warnings": ["需要配置平台凭证并完成授权后才能真实发布"]
    }
  ],
  "export_formats": [
    {"key": "markdown", "label": "Markdown"},
    {"key": "zip", "label": "Markdown + 图片 ZIP"},
    {"key": "html", "label": "HTML"},
    {"key": "txt", "label": "TXT"},
    {"key": "pdf", "label": "PDF"},
    {"key": "docx", "label": "DOCX"}
  ]
}
```

`mode` 取值：

- `manual_export_only`：仅支持手动导出（`local_markdown`，6 种格式）
- `requires_authorization`：需要用户授权/配置凭证（平台已实现）
- `real_publish`：凭证齐全，可真实发布
- `unsupported`：当前平台 API 不支持（知乎/小红书，仅提供手动导出文本）

### POST `/publish/preview`

请求：`{"article_id": "...", "platform": "wechat|twitter|wordpress|local_markdown|zhihu|xiaohongshu", "format": "html", "options": {}}`

- `format` 仅对 `local_markdown` 有意义（默认 `markdown`，可选 6 种）；
- 返回：`platform` / `provider` / `capability` / `publishable` / `format` / `title` /
  `content`（平台转换后的 HTML 或纯文本）/ `html`（本地导出 html 预览或独立文档）/
  `text`（pdf/docx/zip 文本预览）/ `char_count` / `length_unit`（`chars` 或 `weighted`）/
  `errors` / `warnings` / `reference_report` / `reference_status` /
  `reference_blockers` / `reference_warnings` / `requires_confirmation` / `can_publish`。
  不会真实发布。
- 参考来源校验以最终数据库原文（非前端渲染结果）为准：`reference_status` 为
  `blocked`（存在 BLOCKER，不可直接发布）/ `needs_confirmation`（仅 WARNING，可保存但需确认）/
  `passed`（全部通过）。`publishable` 仅在平台能力允许且全部校验通过时为 true；
  WARNING 需在真实发布时传 `options.confirm_warnings=true` 确认。

### POST `/publish/export`

请求：`{"article_id": "...", "format": "markdown|zip|html|txt|pdf|docx",
"platform": "可选", "mark_published": false}`

返回 `ExportRecord`：

```json
{
  "id": "...", "article_id": "...", "version_no": 1, "title": "...",
  "provider": "local_markdown", "platform": "markdown",
  "format": "markdown", "status": "SUCCESS",
  "location": "exports/2026-12-15/article.md",
  "url": "/files/exports/2026-12-15/article.md",
  "target_url": null, "error_message": null,
  "images_copied": 1, "word_count": 123, "size_bytes": 4567,
  "created_at": "2026-12-15T12:00:00Z"
}
```

文件落盘到本地 `storage/exports/YYYY-MM-DD/`。非法格式返回 422。

### POST `/publish/platform/{platform}`

请求：`{"article_id": "...", "mark_published": true, "options": {}, "provider_name": "可选"}`

- 平台：`wechat` / `twitter` / `wordpress` / `local_markdown` / `zhihu` / `xiaohongshu`；
- 未配置凭证的已实现平台返回 422 并指出缺失字段（`requires_authorization`）；
- `unsupported` 平台返回 422「当前平台 API 不支持」；`local_markdown` 导入为本地导出；
- 成功返回 `ExportRecord`（`status=SUCCESS`、`target_url` 为平台返回链接/草稿 ID）；
  失败也写一条 `status=FAILED` 记录并在 `error_message` 返回脱敏后的原因。

### GET `/publish/records?article_id=&limit=`

发布/导出历史记录（倒序），字段同上。

### 平台凭证配置（settings: publish）

`GET /settings/publish` 返回脱敏值；`PUT /settings/publish` 增量更新（深合并）：

```json
{
  "wechat": {
    "app_id": "", "app_secret": "", "thumb_media_id": "",
    "author": "", "publish_mode": "publish"
  },
  "twitter": {
    "consumer_key": "", "consumer_secret": "",
    "access_token": "", "access_token_secret": ""
  },
  "wordpress": {
    "base_url": "", "username": "",
    "application_password": "", "default_status": "publish"
  }
}
```

密钥字段（`app_secret` / `consumer_secret` / `access_token_secret` /
`application_password` 等）读取时只显示 `前4****后4`；再次提交掩码字符串不会覆盖真实值。

## 设置

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/settings` | 全部分区（密钥脱敏） |
| GET | `/settings/{key}` | 单个分区；key ∈ `ai/trending/backup/github/reader/twitter/publish` |
| PUT | `/settings/{key}` | 增量更新（深合并；显式 `null` 清除密钥；自动忽略掩码回写） |

## 任务与并发说明

- 所有异步任务通过 SQLite 队列 + CAS 认领，多个 Worker 不会重复执行同一任务；
- AI/网络长请求期间不持有数据库事务（短事务读 → await → 新事务写）；
- 设置更新按 key 进程内串行化 + SQLite 原子 upsert，并发保存不会撞唯一约束；
- 服务停止时 RUNNING 任务保持 RUNNING，下次启动由 `recover_running()` 恢复
  （未超重试上限 → PENDING 重新入队；已超限 → FAILED 并写明「服务重启时任务中断」）。
