# 数据库迁移说明

## 机制

- Alembic 迁移脚本随包分发：`backend/mediaflow/migrations/versions/`；
- **启动时自动执行 `upgrade head`**（`db/engine.py::run_migrations`，幂等），无需手工
  `alembic upgrade`，也不存在 `alembic.ini`（程序化 Config）；
- **历史迁移文件不可修改**：已应用版本号只追加，不改旧文件；
- SQLite 连接参数统一在 `db/engine.py` 的 connect 事件中设置：
  `foreign_keys=ON`、`journal_mode=WAL`、`busy_timeout`、`synchronous=NORMAL`；
- SQLite 不支持部分 ALTER，变更列使用 Alembic `batch_alter_table`（重建表）完成。

## 版本清单

| revision | 内容 |
|---|---|
| `0001_initial` | articles / article_versions / assets / tasks / task_logs / settings / export_records 等基础表，FTS5 |
| `0002_sources` | 多来源采集 sources 表（url_hash 唯一约束、fetch_status/metadata/analysis 等） |
| `0003_pipeline` | 多阶段管线：generation_runs / stage_runs / prompt_templates 等 |
| `0004_deai` | 去 AI 味：deai_passes / deai_issues / 规则配置等 |
| `0005_style` | 个人风格：style_rules / style_proposals / final_drafts / style_evolutions / imported_articles / 语料索引等 |
| `0006_ui_upgrade` | 前端体验升级所需字段与索引（版本一致性等） |
| `0007_trending_intel` | 热点探索：trending_topics / 来源配置 / 去重与分类字段等 |
| `0008_publish_center` | 发布中心：`export_records` 增加 `format` / `status` / `target_url` / `error_message` 与 `ix_export_records_status` 索引 |

## 0008_publish_center 说明（Prompt 07）

升级操作（`batch_alter_table("export_records")`）：

- `format` VARCHAR(16) NOT NULL DEFAULT `'markdown'` —— 导出格式（markdown/zip/html/txt/pdf/docx）
- `status` VARCHAR(16) NOT NULL DEFAULT `'SUCCESS'` —— 发布/导出状态（SUCCESS/FAILED）
- `target_url` TEXT NOT NULL DEFAULT `''` —— 平台真实发布返回链接/草稿 ID（本地导出为空）
- `error_message` TEXT NULL —— 失败原因（已脱敏）
- 索引 `ix_export_records_status`（按状态查询发布记录）

兼容性：

- 旧导出记录自动回填默认值（format=`markdown`、status=`SUCCESS`、target_url=`''`），
  不丢历史数据；
- 降级（`downgrade`）会移除上述列与索引，历史 md 文件仍留在 `storage/exports/`；
- 新代码（`ExportRecord` 模型、发布中心 API、前端类型）与 0008 同步，旧数据可直接读取。

## 备份与升级建议

1. 升级前先备份：Web「系统 → 备份」或 `POST /api/v1/system/backup`（SQLite 在线快照 +
   `integrity_check`）；也可直接复制整个 `~/.mediaflow/` 数据目录（含 `storage/` 图片与导出）；
2. 新版本启动时自动迁移到 head；若迁移失败会记录日志并阻止服务进入不可用状态，
   此时用备份数据库替换 `database/mediaflow.db`（删除 `-wal`/`-shm`）后重试；
3. 恢复后启动即自动校验/补跑迁移；可用 `GET /api/v1/health` 与 `/api/v1/system/info`
   确认状态。

## 本地备份/恢复命令参考

```bash
scripts/stop.sh
cp -R ~/.mediaflow ~/.mediaflow.bak-$(date +%Y%m%d%H%M%S)   # 全量备份（含 storage）
# 恢复数据库快照：
cp ~/.mediaflow/backups/mediaflow-YYYYMMDD-HHMMSS-xxxx.db ~/.mediaflow/database/mediaflow.db
rm -f ~/.mediaflow/database/mediaflow.db-wal ~/.mediaflow/database/mediaflow.db-shm
scripts/start.sh
```

更多恢复步骤见 [usage.md](usage.md#本地备份与恢复)。
