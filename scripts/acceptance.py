#!/usr/bin/env python3
"""Prompt 07 本地验收脚本：在独立临时数据目录跑完整工作流，不污染 ~/.mediaflow。

用法（在仓库根目录执行）：
    backend/.venv/bin/python scripts/acceptance.py [--keep]

验收内容：
1. 健康检查 + 独立数据目录；
2. 生成管线（Mock Provider，离线全流程）→ 文章/版本落库；
3. 发布中心：6 种导出格式、平台能力目录（真实发布/需授权/不支持/手动导出）、
   平台格式预览、凭证脱敏不入日志；
4. 个人风格：确认终稿 → 提案提取 → 审核 → 规则生效 → 再生成注入风格画像；
5. 备份完整性；
6. 重启（关闭再启动同一数据目录）后数据/导出/备份完整。
"""

from __future__ import annotations

import argparse
import asyncio
import io
import shutil
import sys
import tempfile
import time
import zipfile
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

import httpx
from mediaflow.app import create_app
from mediaflow.config import Settings

AI_DRAFT = """## 首先，认识这个工具

首先，这个工具解决了批量处理的痛点。它让处理速度提升了 37%，默认使用 WAL 模式。

值得注意的是，它的安装非常简单。总而言之，这是一个值得关注的工具。
"""

FINAL_DRAFT = """## 这个工具解决的是什么问题？

这个工具解决了批量处理的痛点。它让处理速度提升了 37%，默认使用 WAL 模式。

它的安装非常简单。这是一个值得关注的工具，建议后端开发者上手试试。
"""

FORMATS = {
    "markdown": "article.md",
    "zip": "article.zip",
    "html": "article.html",
    "txt": "article.txt",
    "pdf": "article.pdf",
    "docx": "article.docx",
}


def pass_line(label: str, detail: str = "") -> None:
    suffix = f" — {detail}" if detail else ""
    print(f"  [PASS] {label}{suffix}")


async def wait_json(
    client: httpx.AsyncClient,
    path: str,
    *,
    done,
    timeout: float = 30.0,
) -> dict:
    deadline = time.monotonic() + timeout
    payload: dict = {}
    while time.monotonic() < deadline:
        resp = await client.get(path)
        resp.raise_for_status()
        payload = resp.json()
        if done(payload):
            return payload
        await asyncio.sleep(0.1)
    raise AssertionError(f"等待超时: {path} -> {payload}")


async def run_acceptance(settings: Settings) -> None:
    app = create_app(settings)
    container = app.state.container
    await container.startup()
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://accept") as client:
            # 1. 健康检查
            health = (await client.get("/api/v1/health")).json()
            assert health["status"] == "ok", health
            pass_line("健康检查", f"data_home={settings.data_home}")

            # 2. 生成管线（离线 Mock，走完整 12 阶段）
            resp = await client.post("/api/v1/pipeline/runs", json={
                "mode": "creative",
                "manual_text": "性能优化工具：批量处理速度提升 37%，默认使用 WAL 模式，安装简单。",
                "target_words": 1200,
                "platform": "blog",
                "article_type": "tech_share",
            })
            assert resp.status_code == 200, resp.text
            run_id = resp.json()["run"]["id"]
            run = await wait_json(
                client,
                f"/api/v1/pipeline/runs/{run_id}",
                done=lambda r: r["status"] in ("SUCCESS", "FAILED", "CANCELLED"),
            )
            assert run["status"] == "SUCCESS", run.get("error_message")
            assert len(run["completed_stages"]) == 12
            article_id = run["article_id"]
            article = (await client.get(f"/api/v1/articles/{article_id}")).json()
            assert article["content"].strip()
            versions = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
            assert versions and versions[0]["source"] == "ai"
            pass_line("12 阶段生成管线", f"run={run_id} 版本={len(versions)}")

            # 3. 发布中心：能力目录 + 预览 + 6 种导出
            providers = (await client.get("/api/v1/publish/providers")).json()
            modes = {p["platform"]: p["mode"] for p in providers["providers"]}
            assert modes["local_markdown"] == "manual_export_only"
            assert modes["zhihu"] == "unsupported" and modes["xiaohongshu"] == "unsupported"
            assert modes["wechat"] in ("requires_authorization", "real_publish")
            assert modes["twitter"] in ("requires_authorization", "real_publish")
            assert modes["wordpress"] in ("requires_authorization", "real_publish")
            formats = [f["key"] for f in providers["export_formats"]]
            assert formats == list(FORMATS)
            pass_line("发布平台能力目录", f"modes={modes}")

            for platform in ("local_markdown", "wechat", "wordpress", "twitter", "zhihu"):
                preview = await client.post(
                    "/api/v1/publish/preview",
                    json={"article_id": article_id, "platform": platform},
                )
                assert preview.status_code == 200, preview.text
                preview_body = preview.json()
                assert preview_body["content"], f"{platform} 预览为空"
                assert preview_body["platform"] == platform
            pass_line("平台格式预览", "local/wechat/wordpress/twitter/zhihu")

            for fmt, filename in FORMATS.items():
                resp = await client.post(
                    "/api/v1/publish/export",
                    json={"article_id": article_id, "format": fmt},
                )
                assert resp.status_code == 200, f"{fmt}: {resp.text}"
                record = resp.json()
                assert record["status"] == "SUCCESS"
                assert record["location"].startswith(f"exports/{date.today():%Y-%m-%d}/")
                assert record["location"].endswith(filename)
                assert await container.storage.exists(record["location"])
                if fmt == "zip":
                    blob = await container.storage.read(record["location"])
                    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                        assert "article.md" in zf.namelist()
                if fmt == "pdf":
                    blob = await container.storage.read(record["location"])
                    assert blob.startswith(b"%PDF-")
                if fmt == "docx":
                    blob = await container.storage.read(record["location"])
                    assert blob.startswith(b"PK")
            records = (await client.get("/api/v1/publish/records", params={"limit": 20})).json()
            assert len(records) == 6
            pass_line("6 种格式导出", "markdown/zip/html/txt/pdf/docx → exports/")

            # 凭证脱敏：保存后读取与日志都不含明文
            secret = "accept-wechat-secret-123456"
            saved = await client.put("/api/v1/settings/publish", json={
                "wechat": {"app_id": "wx-accept", "app_secret": secret, "author": "验收"},
            })
            assert saved.status_code == 200, saved.text
            masked = saved.json()["wechat"]["app_secret"]
            assert secret not in masked and "****" in masked
            got = (await client.get("/api/v1/settings/publish")).json()
            assert secret not in str(got) and "****" in got["wechat"]["app_secret"]
            for log_file in settings.logs_dir.glob("*"):
                if log_file.is_file():
                    assert secret not in log_file.read_text(errors="ignore")
            pass_line("平台凭证脱敏", f"masked={masked}，日志无明文")

            # 4. 个人风格进化：AI 初稿 → 人工修改 → 确认终稿 → 提案 → 审核生效
            created = (await client.post("/api/v1/articles", json={
                "title": "验收：风格进化", "content": AI_DRAFT,
            })).json()
            style_article_id = created["id"]
            saved_ai = await client.post(
                f"/api/v1/articles/{style_article_id}/versions",
                params={"note": "AI 初稿", "source": "ai"},
            )
            assert saved_ai.status_code == 200, saved_ai.text
            patched = await client.patch(
                f"/api/v1/articles/{style_article_id}", json={"content": FINAL_DRAFT}
            )
            assert patched.status_code == 200, patched.text
            confirmed = await client.post("/api/v1/style/final-drafts", json={
                "article_id": style_article_id,
                "platform": "blog",
                "article_type": "tech_share",
                "note": "验收终稿",
            })
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["proposals_created"] >= 1
            proposals = (await client.get(
                "/api/v1/style/proposals", params={"status": "PENDING"}
            )).json()
            assert proposals
            approved_rules: list[str] = []
            for proposal in proposals:
                approved = (await client.post(
                    f"/api/v1/style/proposals/{proposal['id']}/approve"
                )).json()
                approved_rules.append(approved["rule"]["rule"])
            rules = (await client.get("/api/v1/style/rules")).json()
            assert rules
            pass_line("风格进化", f"提案={len(proposals)} 规则={len(rules)}")

            # 再次生成：风格规则注入 writing Prompt / 画像
            resp = await client.post("/api/v1/pipeline/runs", json={
                "mode": "creative",
                "manual_text": "性能优化工具：批量处理速度提升 37%，默认使用 WAL 模式，安装简单。",
                "target_words": 1200,
                "platform": "blog",
                "article_type": "tech_share",
            })
            assert resp.status_code == 200, resp.text
            second = await wait_json(
                client,
                f"/api/v1/pipeline/runs/{resp.json()['run']['id']}",
                done=lambda r: r["status"] in ("SUCCESS", "FAILED", "CANCELLED"),
            )
            assert second["status"] == "SUCCESS", second.get("error_message")
            style_context = second["config_snapshot"].get("style_context", "")
            assert style_context and any(rule in style_context for rule in approved_rules)
            pass_line("风格应用于再生成", f"注入规则 {len(approved_rules)} 条")

            # 5. 备份完整性
            backup = (await client.post("/api/v1/system/backup")).json()
            assert backup["integrity"] == "ok"
            backup_path = settings.backups_dir / backup["filename"]
            assert backup_path.is_file() and backup_path.stat().st_size > 0
            pass_line("数据库备份", backup["filename"])

            before = {
                "articles": (await client.get("/api/v1/articles")).json()["total"],
                "exports": len(records),
            }
    finally:
        await container.shutdown()

    # 6. 重启同一数据目录：数据/导出/备份完整
    app2 = create_app(settings)
    container2 = app2.state.container
    await container2.startup()
    try:
        transport2 = httpx.ASGITransport(app=app2)
        async with httpx.AsyncClient(transport=transport2, base_url="http://accept") as client2:
            after = (await client2.get("/api/v1/articles")).json()["total"]
            assert after == before["articles"] == 3
            assert (await client2.get("/api/v1/style/rules")).json()
            records_after = (
                await client2.get("/api/v1/publish/records", params={"limit": 20})
            ).json()
            assert len(records_after) == before["exports"]
            for record in records_after:
                assert await container2.storage.exists(record["location"])
            assert backup_path.is_file()
            pass_line("重启后数据完整", f"文章={after} 导出={len(records_after)} 备份完好")
    finally:
        await container2.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description="MediaFlow AI 本地隔离验收")
    parser.add_argument("--keep", action="store_true", help="保留临时数据目录供检查")
    args = parser.parse_args()


    data_home = Path(tempfile.mkdtemp(prefix="mediaflow-accept-"))
    settings = Settings(data_home=data_home, log_level="WARNING", worker_concurrency=2)
    print(f"独立验收数据目录：{data_home}（不会触碰 {Path.home() / '.mediaflow'}）")
    try:
        asyncio.run(run_acceptance(settings))
    except Exception:
        print("\n验收失败，数据目录已保留：", data_home)
        raise
    print("\n本地独立验收全部通过。")
    if args.keep:
        print(f"已保留数据目录：{data_home}")
    else:
        shutil.rmtree(data_home, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
