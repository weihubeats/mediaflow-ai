# 功能清单与测试报告（Prompt 07 收尾）

生成时间：2026-12-15。运行环境：macOS 本地，Python 3.12，Node.js，离线测试（respx +
fake_dns），独立临时数据目录验收。

## 一、功能清单

### 1. 发布中心（Prompt 07）

| 功能 | 状态 | 后端实现 | 前端交互 | 数据持久化 | 自动化测试 |
|---|---|---|---|---|---|
| Markdown 导出 | ✅ 已实现 | `exporters.py` + `LocalMarkdownPublisher` | 发布中心选择格式/导出/下载 | `export_records` + `storage/exports/` | `test_publish_center.py` |
| Markdown + 图片 ZIP | ✅ 已实现 | 图片改写相对路径 + ZIP 打包 | 同上 | 同上 | 同上（ZIP 内容断言） |
| HTML 导出 | ✅ 已实现 | 独立文档内嵌样式 | 同上 | 同上 | 同上 |
| TXT 导出 | ✅ 已实现 | 纯文本占位（图片/代码/表格） | 同上 | 同上 | 同上 |
| PDF 导出 | ✅ 已实现 | Pillow A4 多页栅格 + 系统 CJK 字体 | 同上 | 同上 | 同上（`%PDF-` 魔数） |
| DOCX 导出 | ✅ 已实现 | 最小 OOXML ZIP（段落/图片/超链接） | 同上 | 同上 | 同上（XML/关系/图片断言） |
| 发布平台能力目录 | ✅ 已实现 | `platforms.capability()` 四态 | 平台卡片状态文案/按钮 | — | 后端 + 前端测试 |
| 发布前格式预览 | ✅ 已实现 | `PublishService.preview` 按平台转换 | 发布中心预览区/警告/长度 | — | 后端 + 前端测试 |
| 微信真实发布 | ✅ 已实现（需凭证/授权） | 官方 API 全链路（上传图片/素材/草稿/发布） | 未配置时「需要用户授权」+去设置；已配置可发布 | 发布记录 SUCCESS/FAILED | respx mock 全链路 + 密钥脱敏 |
| X/Twitter 真实发布 | ✅ 已实现（需凭证/授权） | API v2 + OAuth 1.0a；280 加权长度校验 | 同上 | 同上 | respx mock + OAuth 头断言 |
| WordPress 真实发布 | ✅ 已实现（需凭证/授权） | REST Basic Auth 媒体+文章 | 同上 | 同上 | respx mock |
| 本地手动导出平台 | ✅ 已实现 | `LocalMarkdownPublisher`（manual_export_only） | 导出按钮 | 导出记录 | 后端 + 前端 |
| 知乎/小红书 | ⚠️ 平台 API 不支持 | `UnsupportedPublisher`（仅手动导出文本） | 禁用发布按钮 + 提示导出 | 记录/导出 | 后端 + 前端（拒绝发布） |
| 凭证安全 | ✅ 已实现 | 设置脱敏 + `redact()` 错误脱敏 | 设置页密码框/掩码展示 | `settings.publish` | 测试断言接口/日志无明文 |
| 发布历史记录 | ✅ 已实现 | `GET /publish/records` | 历史列表/状态/下载/目标链接 | `export_records`（迁移 0008） | 后端 + 前端 |

### 2. 平台/格式/数据与管线

| 模块 | 状态 | 说明 |
|---|---|---|
| 多阶段生成管线（12 阶段） | ✅ | Mock 可离线全流程；AI 请求不持事务；取消/恢复/单章重生成/编辑大纲 |
| 多来源采集（GitHub/博客/X/通用/手动） | ✅ | SSRF 防护、GitHub 预算采样、图片提取、失败写 FAILED 来源行 |
| 去 AI 味引擎 | ✅ | 检测/修订分离、FactSnapshot 强制门、版本可撤销 |
| 个人风格进化 | ✅ | 终稿 Diff → 提案（不直接固化）→ 审核 → 指纹聚合 → 再生成注入 |
| 热点探索 | ✅ | 多来源、去重、AI 事实/推断分离、一键生成文章 |
| 任务系统 | ✅ | SQLite 队列 + CAS + 并发上限 + 超时/重试/取消 + 重启恢复 |
| 图片资产 | ✅ | URL 下载、Pillow 校验、大小上限、月归档、相对路径 |
| 备份 | ✅ | SQLite Backup API + integrity_check + 保留策略 |
| 数据库迁移（0008） | ✅ | 自动 upgrade head；新增 export_records 4 列 + 状态索引；旧记录默认回填 |
| 独立验收脚本 | ✅ | `scripts/acceptance.py`，临时数据目录、不污染用户数据 |
| 设置页结构化面板 | ✅ | AI Provider 卡片、热点采集卡片、外部服务（GitHub/Reader/X）卡片与发布平台凭证卡片；公共数据源优先默认、密钥脱敏 |
| 公共数据源默认 | ✅ | GitHub 匿名 API、Reader `https://r.jina.ai`、X 公共提取服务 `https://api.fxtwitter.com`；需授权的凭证留空 |

### 3. 需要 API Key / 平台授权 / 网络的功能（明确标注）

- **真实 AI 模型**：需在设置中配置 OpenAI / Anthropic / OpenAI-Compatible 的 API Key；
  未配置时默认 Mock Provider 可离线演示全流程。
- **微信 / X / WordPress 真实发布**：已验证通过本地 mock HTTP 的真实请求编排与脱敏，
  真实线上发布需用户配置对应平台凭证并完成平台授权；未配置时前端只显示
  「需要用户授权」，不会发送请求或伪造成功。
- **知乎 / 小红书**：当前平台 API 不支持直接发布，仅支持导出后手动发布。
- **来源抓取/热点采集**：需网络；部分来源需 Token/RSS 配置；付费墙/反爬站点可能失败并
  记录原因，不编造内容。

## 二、自动化测试结果

| 命令 | 结果 |
|---|---|
| `backend/.venv/bin/ruff check mediaflow tests` | ✅ All checks passed |
| `backend/.venv/bin/python -m pytest tests/ -q --basetemp=/tmp/mf-pytest` | ✅ **252 passed**（2 warnings，均为第三方/历史无害警告） |
| `frontend/npm run test` | ✅ **42 passed**（13 个测试文件） |
| `frontend/npx tsc -b` | ✅ 无类型错误 |
| `frontend/npm run build` | ✅ 构建成功（仅 Vite chunk >500kB 体积提示） |

新增/重点测试文件：

- `backend/tests/test_publish_center.py`（12 tests）：六格式导出内容与记录、能力目录、
  平台预览与格式转换、未授权/不支持拒绝、凭证脱敏、微信/WordPress/Twitter mock 真实发布、
  错误脱敏、0008 迁移与列持久化。
- `backend/tests/test_e2e_scenarios.py`（4 tests）：
  - 场景 A：GitHub 仓库（README/目录树/源码采样/图片提取/12 阶段/引用来源/导出）；
  - 场景 B：博客 URL（正文抓取/图片提取与入库/正文生成/引用来源）；
  - 场景 C：个人风格进化（生成 → 人工修改 → 确认终稿 → 提案 → 审核 → 再生成注入规则与画像）；
  - 场景 D：服务重启（运行中停服 → 重启 → 任务恢复 attempts=2、无重复 AI 调用/无重复版本、
    文章与备份完整）。
- `backend/tests/test_stability.py`（8 tests）：Worker 并发=2 有界且每任务仅一次、
  12 并发文章创建 + 6 并发设置更新无锁失败（SQLite 并发写加固回归）、5000 条大仓库树
  噪声过滤与采样/预算限额、超大图片下载被拒、上下文截断边界、AI 超时错误、max_tokens
  与 Token 截断识别。
- `frontend/tests/publish.test.tsx`（4 tests）：发布中心导出/预览/真实发布/不支持平台/
  设置页凭证脱敏。
- `frontend/tests/polling.test.tsx`（1 test）：资产页按 3s 轮询自动刷新。
- `frontend/tests/aiSettings.test.tsx`（2 tests）：AI Provider 卡片切换、测试连通、脱敏与清除、失败展示。
- `frontend/tests/trendingSettings.test.tsx`（2 tests）：热点采集卡片、调度预设、RSS/Reddit 编辑与保存载荷。
- `frontend/tests/externalServices.test.tsx`（2 tests）：外部服务卡片切换、公共默认与 GitHub/Reader/X 保存、发布平台凭证卡片切换。
- 后端新增：推理模型响应缺少 `content` 的健壮解析与健康检查 `max_tokens` 校验、公共数据源默认值断言。

## 三、本地独立验收结果

命令：`backend/.venv/bin/python scripts/acceptance.py`（临时目录
`/tmp/mediaflow-accept-*`，不触碰 `~/.mediaflow`，结束后自动清理）

```
[PASS] 健康检查
[PASS] 12 阶段生成管线（12/12 阶段 SUCCESS，版本 source=ai）
[PASS] 发布平台能力目录（local=manual_export_only；wechat/twitter/wordpress=requires_authorization；zhihu/xiaohongshu=unsupported）
[PASS] 平台格式预览（local/wechat/wordpress/twitter/zhihu）
[PASS] 6 种格式导出（markdown/zip/html/txt/pdf/docx → exports/YYYY-MM-DD/，ZIP/PDF/DOCX 文件头校验）
[PASS] 平台凭证脱敏（返回掩码 ****，日志文件无明文）
[PASS] 风格进化（提案=4 规则=4，审核生效）
[PASS] 风格应用于再生成（style_context 注入规则）
[PASS] 数据库备份（integrity=ok，备份文件存在）
[PASS] 重启后数据完整（文章=3，导出=6 文件均存在，备份完好）
本地独立验收全部通过。
```

额外验证：`tests/test_e2e_scenarios.py` 场景 D 使用真实 `create_app` 启动/关闭/重启同一
数据目录，验证 RUNNING 残留恢复、无重复执行与数据完整。

## 四、已知限制与说明

- PDF 采用 Pillow 栅格渲染（A4 多页），不依赖浏览器/LaTeX；大文档导出耗时随页数增长。
- DOCX 为最小 OOXML 实现，覆盖常用标题/段落/列表/引用/代码/图片/超链接，不含复杂样式模板。
- 真实微信/WordPress/X 发布依赖平台凭证与平台侧权限，自动化测试用 respx mock 验证请求
  编排与错误脱敏，不执行真实线上发布（避免产生外部副作用）。
- 博客抓取依赖目标站点可访问性；失败时来源记录 FAILED 与错误原因，由任务重试/用户处理。
- 基线测试中 `pytest` 默认 `tmp_path` 在部分沙箱目录可能受权限影响，验收命令统一使用
  `--basetemp=/tmp/mf-pytest`。
