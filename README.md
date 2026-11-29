# MediaFlow AI

个人自媒体内容生产与资产管理工具。**V1.0 为 macOS 本地运行版本**：不部署服务器、
不考虑多用户与分布式，数据全部保存在本机（默认 `~/.mediaflow/`），安装即用、
重启不丢数据。

## 功能一览

- **文章**：Markdown 编辑器（CodeMirror 6 + 实时预览）、FTS5 全文检索、版本快照与一键恢复
- **素材**：贴 URL 下载图片（Pillow 校验、按月归档到本地存储），文章中插入相对路径引用
- **AI 生成**：创作 / 润色 / 续写三种模式，OpenAI / Anthropic / OpenAI-Compatible 任意切换，
  未配置 Key 时用 Mock 离线跑通全流程；生成结果自动存版本
- **热点搜集**：Hacker News / V2EX / Demo（离线）多来源采集，去重落库，一键转文章
- **任务系统**：图片下载 / AI 生成 / 热点采集全部异步化——SQLite 持久化队列，
  进度 / 日志 / 取消 / 重试 / 超时，**服务重启自动恢复**
- **备份**：SQLite Backup API 在线一致性快照 + integrity_check，可定时、可保留 N 份
- **导出**：文章导出为本地 Markdown bundle（图片随行拷贝并改写为相对路径）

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
scripts/status.sh         # 状态 + 数据统计
scripts/stop.sh           # 停止（优雅退出，任务状态不伪造，重启后自动恢复）
scripts/restart.sh        # 重启
scripts/start.sh --foreground   # 前台运行（调试用）
```

## 数据目录

默认 `~/.mediaflow/`（通过 `MEDIAFLOW_DATA_HOME` 环境变量可改到任意位置）：

```
~/.mediaflow/
├── database/    # mediaflow.db（SQLite，WAL 模式）
├── storage/     # 图片素材 / 导出 bundle（相对存储路径）
├── logs/        # 运行日志（mediaflow.log + backend.out）
├── backups/     # 数据库备份
└── config/      # 预留配置目录
```

备份 / 换电脑：整个 `~/.mediaflow/` 目录打包拷走即可，服务会从 `database/` 里
的库文件与 `storage/` 里的相对路径完整还原。

## 开发模式

```bash
# 后端（热重载）
cd backend && uv venv .venv && uv pip install -e ".[dev]"
.venv/bin/python -m pytest            # 78 个测试，全离线
.ven/bin/ruff check mediaflow tests
.venv/bin/uvicorn mediaflow.main:app --reload

# 前端（Vite 热重载，/api 代理到 127.0.0.1:8200）
cd frontend && npm install && npm run dev
```

技术栈：FastAPI + SQLAlchemy 2 (async) + Alembic + SQLite(FTS5/WAL) + APScheduler；
React 18 + Vite + Tailwind CSS 4 + shadcn 风格组件 + Zustand + TanStack Query +
React Router + CodeMirror 6。架构说明见 [docs/architecture.md](docs/architecture.md)。

## 明确不使用（V1.0）

Redis、MinIO、PostgreSQL、Celery、Docker、Nginx——但 Repository / StorageProvider /
AIProvider / PublisherProvider 四层抽象全部保留，未来引入这些基础设施时业务层零改动。

## License

MIT
