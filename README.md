# MediaFlow AI

个人自媒体内容生产与资产管理工具。**V1.0 为 macOS 本地运行版本**：不部署服务器、
不考虑多用户与分布式，数据全部保存在本机（默认 `~/.mediaflow/`），安装即用、
重启不丢数据。

## 功能一览

- **文章**：Markdown 编辑器（CodeMirror 6 + 实时预览）、FTS5 全文检索、版本快照与一键恢复
- **AI 多阶段创作管线**：来源分析 / 理解 / 事实提取 / 角度选择 / 大纲 / 大纲审核 /
  正文写作 / 组装 / 标题 / 质检 / 去 AI 味 / 终稿校验（12 阶段，可断点续跑、可取消、
  可单章重生成、可编辑大纲）；支持技术解读 / 科普 / 创意 / 摘要 / 忠实原文等模式
- **多来源采集**：GitHub 仓库 / 博客文章 / X(Twitter) / 通用网页 / 手动文本；
  GitHub README/API/目录树/核心源码采样 + 图片提取 + 确定性分析报告（带 evidence）
- **热点探索**：GitHub Trending / Hacker News / V2EX / RSS / 自定义 RSS / Reddit /
  Product Hunt / X 多来源采集（可配置、可定时、可单源刷新与失败重试），URL+内容
  相似去重，AI 分析区分来源事实与推断，科普/选题分类与收藏，一键采集原文后进入 AI 管线
- **去 AI 味引擎**：确定性规则扫描 + AI 检测分离，FactSnapshot 事实快照强制门
  （数字/日期/代码/链接/表格等任何变化拒绝覆盖），检测 → 修订 → 应用/撤销版本可追溯
- **个人风格系统**：终稿修改 diff 分析 → 低置信度提案 → 用户审核采纳 → 规则聚合
  （指纹去重/置信度提升/冲突检测）→ 再次生成自动注入风格画像（规则+语料）
- **发布中心**：
  - 本地导出 6 种格式：**Markdown、Markdown+图片 ZIP、HTML、TXT、PDF、DOCX**，
    文件保存到本地 `storage/exports/YYYY-MM-DD/`，可在发布记录中下载/查看
  - 平台发布接口可扩展 `PublisherProvider`：`LocalMarkdownPublisher`（仅手动导出）、
    `WeChatPublisher` / `TwitterPublisher` / `WordPressPublisher`（已实现真实 API 发布，
    需用户配置凭证/授权）、`UnsupportedPublisher`（知乎/小红书当前平台 API 不支持）
  - 发布前按平台做格式转换与预览：标题/正文/图片/代码块/引用/超链接/Markdown 转换/
    平台长度限制（如 X 280 加权长度），不会把 Markdown 原文直接发给所有平台
  - 平台凭证保存在设置中并脱敏返回，错误信息与日志不输出明文密钥
- **图片素材**：贴 URL 下载图片（Pillow 校验、按月归档到本地存储），文章中插入相对路径引用
- **任务系统**：图片下载 / AI 生成 / 来源抓取 / 管线生成 / 热点采集全部异步化——
  SQLite 持久化队列，进度 / 日志 / 取消 / 重试 / 超时，**服务重启自动恢复**且不重复执行
- **备份**：SQLite Backup API 在线一致性快照 + integrity_check，可定时、可保留 N 份

## 需要联网 / API Key / 平台授权的能力

| 能力 | 是否可离线使用 | 说明 |
|---|---|---|
| 本地导出（6 种格式）、预览、平台能力目录、发布记录 | ✅ 离线 | 无需任何 Key |
| 文章/素材/版本/备份/任务/风格/热点管理页 | ✅ 离线 | 本地 SQLite + 本地存储 |
| AI 生成与多阶段管线 | Mock Provider 可离线跑通 | 真实模型需在「设置 → AI」配置 OpenAI / Anthropic / OpenAI-Compatible 的 API Key |
| GitHub / 博客 / 通用网页采集 | 需网络 | 公开内容可直接抓取；受 SSRF 防护约束（仅 http/https 公网地址） |
| GitHub Token（可选） | — | 配置后提高 API 限额 |
| 热点来源（Reddit / Product Hunt / X / 自定义 RSS 等） | 部分需网络/授权 | 按来源配置 Token 或 RSS 地址，未配置会在设置页提示原因 |
| 微信 / X(Twitter) / WordPress 真实发布 | 需凭证/授权 | 需在「设置 → 发布平台凭证」配置对应平台凭证并完成平台侧授权；未配置时只展示「需要用户授权」不发起真实发布 |
| 知乎 / 小红书真实发布 | ❌ 平台 API 不支持 | 只提供手动导出文本，不会伪造发布成功 |

## 环境要求

| 依赖 | 版本 |
|---|---|
| Python | **3.12+** |
| Node.js | **18+**（仅前端构建用，构建产物随仓库生成后不再需要） |
| 操作系统 | macOS（V1.0 目标平台） |

```bash
# 安装依赖（已有 uv 更快；没有也能跑）
brew install python@3.12 node      # 可选：brew install uv
```

## 快速开始

```bash
scripts/start.sh          # 首次运行会自动创建 venv、装依赖、构建前端
```

启动成功后打开 **http://127.0.0.1:8200**（仅监听本机回环地址，不暴露局域网）。

其他命令：

```bash
scripts/status.sh                  # 状态 + 数据统计
scripts/stop.sh                    # 停止（优雅退出，任务状态不伪造，重启后自动恢复）
scripts/restart.sh                 # 一键重启后端 + 按需重建前端
scripts/restart.sh --force         # 一键重启后端 + 强制重建前端（调试推荐）
scripts/build_frontend.sh          # 仅重建 frontend/dist（源码比产物新时）
scripts/build_frontend.sh --force  # 强制重建前端（--force 为可选参数，不要输入方括号）
scripts/start.sh --foreground      # 前台运行（调试用）
```

## 数据目录

默认 `~/.mediaflow/`（通过 `MEDIAFLOW_DATA_HOME` 环境变量可改到任意位置）：

```
~/.mediaflow/
├── database/    # mediaflow.db（SQLite，WAL 模式）
├── storage/     # 图片素材 / 导出 exports/（相对存储路径）
├── logs/        # 运行日志（mediaflow.log + backend.out）
├── backups/     # 数据库备份
└── config/      # 预留配置目录
```

**备份 / 恢复**：优先用应用内「系统 → 备份」（SQLite Backup API 在线快照 +
`integrity_check`）；换电脑或手动恢复时停止服务，把整个 `~/.mediaflow/` 目录
（或 `database/mediaflow.db` + `storage/` + `backups/`）拷走/拷回即可，服务会按
相对存储路径完整还原。详见 [docs/usage.md](docs/usage.md#本地备份与恢复)。

## 本地独立验收（不污染现有数据）

```bash
backend/.venv/bin/python scripts/acceptance.py
```

脚本自动创建临时 `MEDIAFLOW_DATA_HOME`（`/tmp/mediaflow-accept-*`），离线跑通：
健康检查 → 12 阶段生成管线 → 发布能力目录/平台预览/6 种导出/凭证脱敏 →
风格确认/提案/审核/再生成注入 → 数据库备份 → 服务重启后数据完整；默认结束后
删除临时目录，`--keep` 可保留检查。

## 开发模式

```bash
# 后端（热重载）
cd backend && uv venv .venv && uv pip install -e ".[dev]"
.venv/bin/python -m pytest tests/ -q --basetemp=/tmp/mf-pytest   # 后端测试，全离线
.venv/bin/ruff check mediaflow tests
.venv/bin/uvicorn mediaflow.main:app --reload

# 前端（Vite 热重载，/api 代理到 127.0.0.1:8200）
cd frontend && npm install && npm run dev
```

技术栈：FastAPI + SQLAlchemy 2 (async) + Alembic + SQLite(FTS5/WAL) + APScheduler；
React 18 + Vite + Tailwind CSS 4 + shadcn 风格组件 + Zustand + TanStack Query +
React Router + CodeMirror 6。

文档入口：

- [docs/architecture.md](docs/architecture.md) — 架构、分层、任务/存储/发布设计
- [docs/usage.md](docs/usage.md) — 使用指南、平台凭证、备份恢复、验收流程
- [docs/api.md](docs/api.md) — REST API 文档
- [docs/migrations.md](docs/migrations.md) — 数据库迁移说明（含 0008 发布中心）
- [docs/acceptance-report.md](docs/acceptance-report.md) — 功能清单与测试/验收报告

## 明确不使用（V1.0）

Redis、MinIO、PostgreSQL、Celery、Docker、Nginx——但 Repository / StorageProvider /
AIProvider / PublisherProvider 四层抽象全部保留，未来引入这些基础设施时业务层零改动。

## License

MIT
