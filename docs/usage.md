# 使用指南

MediaFlow AI 是本地优先的个人自媒体内容工具。V1.0 仅 macOS 本地运行，默认数据目录
`~/.mediaflow/`，可用环境变量 `MEDIAFLOW_DATA_HOME` 改到任意目录（例如独立验收用
`/tmp/mf-e2e`）。所有功能都可以在未配置任何 API Key 的情况下用 Mock Provider 离线
跑通，真实模型与真实平台发布需要按需配置凭证。

## 1. 启动与页面

```bash
scripts/start.sh        # 首次自动建 venv、装依赖、构建前端并启动
scripts/status.sh       # 状态 + 数据统计
scripts/stop.sh         # 优雅停止（RUNNING 任务不伪造终态，重启自动恢复）
scripts/restart.sh      # 重启
```

打开 <http://127.0.0.1:8200>（仅监听回环地址）。主要页面：

- **工作台**：总览、最近文章/任务/热点与备份状态
- **文章管理**：Markdown 编辑器、实时预览、FTS 搜索、版本快照与恢复
- **创作中心**：统一粘贴任意链接（自动识别 GitHub 仓库 / X 推文 / 技术博客 / 普通网页，无需手选类型）或手动素材 → 发起多阶段管线 → 查看阶段进度/产物 →
  大纲编辑/单章重生成 → 进入文章编辑器
- **素材中心**：来源抓取（GitHub / 博客 / 通用网页 / X / 手动）与来源分析报告
- **热点探索**：多来源热榜、AI 分析（事实与推断分栏）、分类/收藏、一键生成文章
- **图片资产**：URL 下载图片（Pillow 校验、按月归档）、复制相对路径/删除
- **个人风格**：规则管理、终稿确认与差异分析、待审核提案、进化历史与撤销、范文导入
- **发布中心**：选文章 → 选平台与导出格式 → 预览/导出/真实发布 → 发布记录
- **设置**：AI Provider、热点来源、发布平台凭证、备份策略（密钥脱敏展示）

## 2. 创作管线

`POST /api/v1/pipeline/runs` 创建任务（异步），阶段顺序固定为 12 个：
`source_analysis → understand → fact_extraction → angle_selection → outline →
outline_review → writing → article_assembly → title_generation → quality_review →
deai → final_validation`。

- 素材来源：`source_id`（已抓取来源）或 `manual_text`；
- 模式：`technical` / `creative` / `popular` / `summary` / `faithful` 等；
- 支持取消、断点续跑（`/resume`）、编辑大纲（`PUT /outline`）、单章重生成、
  选择标题；`final_validation` 会附加「## 参考来源」Markdown 链接（来自来源行与事实）。
- 未配置真实模型时使用 Mock Provider：所有阶段按 Prompt 阶段标记确定性生成，
  数值从素材回填（不会编造），可离线完成全流程。
- 真实模型：在「设置 → AI」通过 Provider 卡片选择 `openai` / `anthropic` /
  `openai_compatible`，填写 API Key（OpenAI-Compatible 还需 `base_url`），
  可调请求超时 `timeout_seconds`（10–600 秒）并点选常用模型预设。
  密钥保存后接口只返回脱敏值（`sk-xxxx****abcd`），支持显示/隐藏与清除；
  「测试连通」会使用当前表单（含未保存修改）发起测试并展示延迟与失败原因，
  临时配置里的脱敏密钥由后端还原为已保存的真实密钥，不会把掩码当作 Key 发出。
  例如接入商汤 SenseNova：`openai_compatible` + `base_url=https://token.sensenova.cn/v1`
  + `model=sensenova-6.8-flash-lite`，在 API Key 中填写控制台创建的完整 key 即可
  （密钥只写入本地数据库，不进入仓库文件）。没有 Key 时管线仍可用 Mock 跑通，
  但内容是演示性质。

## 3. 发布中心

### 3.1 导出格式（全部离线可用）

| 格式 key | 说明 | 文件 |
|---|---|---|
| `markdown` | Markdown + 图片文件随行（改写为相对路径 `images/...`） | `article.md` + `images/` |
| `zip` | Markdown + 图片打成 ZIP 包 | `article.zip` |
| `html` | 独立 HTML 文档（内嵌样式，图片相对路径，代码块/引用/表格/链接保留） | `article.html` |
| `txt` | 纯文本（图片/代码块/表格用文字占位，便于粘贴） | `article.txt` |
| `pdf` | A4 多页 PDF（Pillow 栅格渲染，使用系统 CJK 字体） | `article.pdf` |
| `docx` | 最小 OOXML Word 文档（标题/段落/列表/引用/代码/图片/超链接） | `article.docx` |

所有导出保存到 `storage/exports/YYYY-MM-DD/`（数据库只存相对路径，接口返回
`/files/exports/...` 访问地址），并在 `export_records` 表留记录
（format/status/location/url/error_message 等）。`mark_published=true` 时同步更新文章
发布状态。

### 3.2 平台能力与真实发布

| 平台 | 模式 | 真实发布 | 需要凭证/授权 |
|---|---|---|---|
| `local_markdown` 本地导出 | `manual_export_only` | 否（本地导出 6 格式） | 无 |
| `wechat` 微信公众号 | `real_publish` | 已实现官方 API（草稿箱/发布） | 是：AppID、AppSecret、thumb_media_id；可选作者/发布方式 |
| `twitter` X / Twitter | `real_publish` | 已实现 X API v2 + OAuth 1.0a | 是：Consumer Key/Secret、Access Token/Secret |
| `wordpress` WordPress | `real_publish` | 已实现 REST API（媒体上传 + 文章创建） | 是：站点地址、用户名、Application Password、默认状态 |
| `zhihu` 知乎 | `unsupported` | 否（当前平台 API 不支持） | 仅手动导出文本 |
| `xiaohongshu` 小红书 | `unsupported` | 否（当前平台 API 不支持） | 仅手动导出文本 |

- 平台未配置凭证时能力状态为 `requires_authorization`，前端按钮显示「需要用户授权」
  并引导到设置页，不会尝试真实发布，更不会返回假成功。
- 凭证在「设置 → 发布平台凭证」保存到 `settings.publish`，接口读取与返回均脱敏
  （只显示前后 4 位）；平台错误信息统一经过 `redact` 去除密钥值，日志不写明文。
- 真实发布前请先看预览：`POST /api/v1/publish/preview` 会按平台转换：
  - 微信：内联样式 `<section id="mediaflow-wechat-content">`，代码块/引用/图片/标题
    全部转换成公众号可粘贴 HTML，本地图片在发布时会先上传换取微信图片 URL；
    外部链接、本地图片依赖等会给 warnings；
  - WordPress：语义化 HTML（`wp-block-image` 等 class），媒体库上传后替换图片；
  - X/Twitter：纯文本（去掉 Markdown 标记），按加权长度计算（URL=23，CJK=2），
    超过 280 返回 errors 且不可发布；
  - 知乎/小红书：手动导出纯文本，附「仅支持导出后手动发布」提示。

### 3.3 发布流程（前端）

1. 进入「发布中心」，选择文章；
2. 左侧选择导出格式（6 种）与目标平台；
3. 查看平台预览、字数/加权长度与警告；
4. 按目标平台选择操作：
   - 本地导出：点击「导出 Markdown/ZIP/HTML/TXT/PDF/DOCX」；
   - 需要授权的平台：点击「前往设置授权」配置凭证后回到本页，发布按钮变为可用；
   - 不支持的平台：按钮禁用，可复制文本或导出后手动发布；
5. 发布历史列出每次导出/发布记录（格式、状态、错误、下载/查看目标链接），
   支持筛选与标记已发布。

## 4. 个人风格

1. 生成文章后人工修改正文（或直接编辑已有文章）；
2. 在风格页确认终稿（或 `POST /api/v1/style/final-drafts`）：系统对比 AI 初稿与终稿，
   只创建 **PENDING 提案**（单篇修改不直接固化为规则，置信度封顶 0.9）；
3. 在待审核提案中逐条「采纳」或「拒绝」；采纳后写入 `style_rules`
   （同指纹规则自动聚合证据与置信度，冲突可手动 merge）；
4. 可手动「进化」分析最近 N 篇终稿补充提案，进化历史可撤销（恢复置信度并移除本次
   创建的提案，终稿永久保留）；
5. 下一次创建管线任务时自动构建风格画像（规则 ≤12 条/1200 字 + 语料 ≤3 条/1500 字），
   注入写作 Prompt 与 `config_snapshot.style_context`。

规则类别仅允许：`LANGUAGE / STRUCTURE / CONTENT / TITLE / FORMATTING / PLATFORM`；
按平台隔离（规则 `platform` 为空表示全平台）。

## 5. 热点探索与采集

- 来源：GitHub Trending、Hacker News、V2EX、RSS、自定义 RSS、Reddit、
  Product Hunt、X；每个来源有启用/配置项，未配置凭证的来源会明确报错，不匿名假装抓取。
- 设置页「热点采集」：摘要栏展示定时采集状态/启用来源数/缺少配置数；来源以卡片开关
  统一启停（同步写回 `reddit.enabled`/`producthunt.enabled`/`x_enabled`，避免两处
  不一致）；按需展开 RSS / 自定义 RSS（逐行名称+地址编辑器与格式校验）、Reddit
  （subreddit 标签编辑器）、Product Hunt（脱敏 Token）、X/Twitter（查询预设与
  Bearer Token 状态）；采集间隔提供 30 分钟–24 小时预设，可「恢复已保存」。
- 采集任务异步执行：`POST /api/v1/trending/collect`（或定时调度）；`/collect/retry`
  只重试失败的 `trending_collect` 任务。
- 去重：URL 规范化哈希跨来源判重 + 标题/长摘要相似度；同 URL 仅刷新同来源热度指标。
- AI 分析结果固定分为 `origin`（来源事实：标题/链接/摘要/指标）与 `inference`
  （模型推断：摘要/背景/影响/角度/标题）以及 `disclaimer`，不混淆事实与推断。
- 一键生成文章：先 `POST /api/v1/sources/fetch` 抓取原文并等待抓取任务成功，正文不足
  280 字会失败；成功后创建技术模式管线并把 `run_id/article_id/source_id` 写回主题。

## 6. 设置与凭证脱敏

- 设置分区：`ai` / `trending` / `backup` / `github` / `reader` / `twitter` / `publish`；
- 设置页按卡片组织：
  - AI 服务：Provider 卡片选择、当前生效摘要、密钥显示/隐藏、模型预设、超时、测试连通；
  - 热点采集：调度摘要、来源卡片开关、按需展开 RSS/Reddit/Product Hunt/X 配置；
  - 外部服务与采集凭证：GitHub / Reader / X 三个服务卡片切换，独立保存与恢复；
  - 发布平台凭证：微信 / X / WordPress 平台卡片切换，展示缺少项与凭证完整状态。
- 公共数据源优先默认：
  - GitHub 匿名公共 API 默认可用（Token 留空即 60 次/小时，配置后 5,000 次/小时）；
  - Reader 默认 `https://r.jina.ai`（Key 留空走公共免费额度）；
  - X/Twitter 默认公共提取服务 `https://api.fxtwitter.com`（Bearer Token 留空）；
  - 没有公共可用服务的凭证（GitHub Token、Reader Key、X 官方 Token、微信/WordPress
    凭证等）保持留空，不用假值占位；各卡片支持「恢复公共默认 / 恢复已保存」。
- 所有密钥字段（如 `api_key`、`app_secret`、`application_password`、
  `access_token_secret` 等）在读取接口中脱敏为 `前4****后4`；保存整份表单时前端
  提交的掩码值不会覆盖真实密钥；
- 凭证只保存在本地数据目录的 SQLite 数据库（`<data_home>/database/mediaflow.db` 的
  `settings` 表），不会写入仓库代码；`.env` 与 `.env.*` 已加入 `.gitignore`，请勿在
  提交中携带真实密钥；
- 系统提示中不可暴露明文密钥；平台发布错误信息会经 `redact` 脱敏后再返回/记录。

## 7. 本地备份与恢复

### 7.1 在线备份

- Web「系统 → 备份」或 `POST /api/v1/system/backup`：使用 SQLite Backup API 生成一致性
  快照到 `backups/mediaflow-YYYYMMDD-HHMMSS-xxxx.db`，随后执行 `PRAGMA integrity_check`，
  返回 `integrity: "ok"` 才算成功；
- `GET /api/v1/system/backups` 列出备份；`DELETE /api/v1/system/backups/{filename}`
  删除（校验文件名防止路径穿越）；
- 设置 `backup` 可配置定时与保留份数（超出自动清理最旧备份）。

### 7.2 恢复步骤

1. `scripts/stop.sh` 停止服务（避免写入中覆盖）；
2. 备份当前 `~/.mediaflow/`（可选但推荐）；
3. 将备份数据库文件拷到 `<data_home>/database/mediaflow.db`（同时删除同名 `-wal`/
   `-shm` 文件）；
4. 若换机器/重装：同时拷贝 `<data_home>/storage/`（图片与导出文件，数据库只存相对路径）
   与 `<data_home>/backups/`；
5. 启动 `scripts/start.sh`，启动时自动跑 Alembic 迁移到最新版本，打开文章/素材确认数据完整。

> 备份只包含数据库快照；`storage/` 中的图片、导出文件需与数据目录一起备份/迁移。

## 8. 测试与独立验收

```bash
# 后端（离线，当前 252 个测试）
cd backend && .venv/bin/python -m pytest tests/ -q --basetemp=/tmp/mf-pytest
.venv/bin/ruff check mediaflow tests

# 前端（当前 42 个测试）
cd frontend && npm run test && npx tsc -b && npm run build

# 独立数据目录验收（自动创建并清理 /tmp/mediaflow-accept-*）
backend/.venv/bin/python scripts/acceptance.py
# 保留验收数据目录查看
backend/.venv/bin/python scripts/acceptance.py --keep
```

独立验收不会使用或修改 `~/.mediaflow`；如需手工在干净目录启动完整服务，可执行：

```bash
MEDIAFLOW_DATA_HOME=/tmp/mf-e2e scripts/restart.sh
```

## 9. 已知限制

- V1.0 仅 macOS 本地单用户；SQLite 单写者，Worker 并发默认 3（可配）。
- PDF 使用 Pillow 栅格渲染（A4 多页），不依赖浏览器/LaTeX；超大文档导出耗时与页数线性。
- 知乎/小红书没有开放发布 API，发布中心只提供手动导出，不做模拟发布。
- 微信/WordPress/X 真实发布需要用户自行完成平台侧账号、权限与凭证配置。
- 博客抓取依赖目标站点可访问与 trafilatura/启发式解析；付费墙/反爬站点可能失败并
  记录原因，不编造正文。
