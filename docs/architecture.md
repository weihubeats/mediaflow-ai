# 架构（V1.0 本地版）

## 总体

单体 FastAPI 应用 + React SPA。唯一入口 `:8200`（仅 127.0.0.1），后端同时托管
前端构建产物，本地使用无需 Nginx / 反向代理。

```
浏览器 ──> FastAPI（127.0.0.1:8200）
            ├─ /api/v1/*    JSON REST（articles / assets / tasks / ai / trending / settings / system）
            ├─ /files/*     静态素材（LocalStorageProvider.get_url 的服务端实现）
            └─ /*           frontend/dist SPA（路由兜底回 index.html）
```

## 分层（依赖自上而下，禁止反向）

```
api/  ──>  services/  ──>  repositories/  ──>  SQLAlchemy 2 (async, aiosqlite)
              │
              ├──>  ai/            AIProvider 抽象（mock / openai / anthropic / openai_compatible）
              ├──>  storage/       StorageProvider 抽象（V1: LocalStorageProvider）
              ├──>  publishers/    PublisherProvider 抽象（V1: LocalMarkdownPublisher）
              └──>  tasks/         TaskService + asyncio Worker + SQLite 队列
```

- **Repository 层**：每聚合一个抽象接口 + SQLAlchemy 实现；V1 只有 SQLite，接口签名不泄露方言
- **Service 不允许直接碰文件系统**：一切文件读写走 `StorageProvider`
- **相对路径铁律**：数据库业务字段与文章正文只存相对存储路径（如
  `images/2026/11/ab12.png`），机器绝对路径永不落库、不写入正文；
  对外统一经 `StorageProvider.get_url()` 得到 `/files/...` 应用内 URL

## 数据库

- SQLite + WAL，连接事件统一设置 `foreign_keys=ON / busy_timeout=5000 / synchronous=NORMAL`
- UUID 主键（32 位 hex，应用层生成）；外键约束启用（文章删除级联版本、素材置空引用）
- Alembic 迁移随包分发，**启动时自动 upgrade head**（幂等）
- FTS5 全文检索：`articles_fts(article_id UNINDEXED, title, content, tags)`
  - 中文关键设计：unicode61 分词器把连续汉字当一个 token，因此入库前把 CJK
    逐字切分（ASCII 词保持完整），查询侧同法构造 phrase 条件——任意长度中文
    短语都能命中，无需第三方分词器（见 `db/fts.py`）
  - FTS 行与文章写库在同一事务内由应用层同步（非触发器，便于测试与重建）
- **AI 长请求期间不持有数据库事务**：handler 先开短事务读数据 → 关闭会话 →
  await Provider → 再开新会话写结果。`tests/test_ai_service.py` 用「生成期间
  另一连接写库」的探针实证
- 备份走 SQLite Backup API（在线一致性快照）+ `integrity_check`，保留 N 份

## 任务系统（第五节要求逐项落实）

| 要求 | 实现 |
|---|---|
| 状态机 | PENDING → RUNNING → SUCCESS / FAILED / CANCELLED；失败且未达上限回 PENDING（指数退避） |
| SQLite 持久化 | `tasks` / `task_logs` 表，队列即表 |
| 进度 | `progress` + `progress_message`，handler 经 TaskContext 短事务直写 |
| 失败重试 | attempts/max_attempts，退避 `base * 2^(n-1)` 封顶 600s |
| 取消 | API 置 `cancel_requested` + CancelHub：协作式 `check_cancel()` + asyncio 硬中断双保险 |
| 超时 | `asyncio.wait_for(handler, timeout_seconds)` |
| 重启恢复 | 启动时 RUNNING → PENDING 重新入队；超过重试上限的标 FAILED 并注明原因 |
| 防重复执行 | 认领走 CAS：`UPDATE ... SET status='RUNNING' WHERE id=? AND status='PENDING'`，rowcount=1 才执行；SQLite 单写者保证两个 Worker 并发认领只有一个成功（有测试） |
| 执行日志 | `task_logs` 表，任务详情页可查 |

停止语义：Worker 停止时**不伪造终态**——RUNNING 行保持原样，由下次启动的
恢复逻辑处理，保证「重启后任务要么重跑、要么明确失败」。

## 本地数据目录与配置

- 进程级配置：`MEDIAFLOW_*` 环境变量（data_home / host / port / 日志级别 /
  busy_timeout / worker 并发数），全部有默认值，零配置可启动
- 业务配置（AI、热点来源、备份策略）：存 `settings` 表 JSON，Web 设置页修改，
  深合并默认值 + api_key 脱敏返回
- APScheduler 每 15 分钟 tick 一次，tick 内部按设置自节流（改间隔无需重启；
  间隔设 0 即关闭对应定时能力）：热点自动采集 + 定期备份

## 升级兼容（第九节）

四层抽象全部保留：`Repository`（`repositories/base.py`）、`StorageProvider`
（`storage/base.py`）、`AIProvider`（`ai/base.py`）、`PublisherProvider`
（`publishers/local_markdown.py`）。未来接 PostgreSQL/对象存储/真实发布平台时
新增实现类即可，Service 与 API 层不动；不提前引入任何 V1.0 用不到的基础设施。
