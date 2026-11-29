"""AI 服务：Provider 请求期间不持有数据库事务（第六节硬约束）。

手法：把 provider 替换成「生成中写库」的探针——如果 handler 在 AI 调用
期间持有写事务，SQLite 单写者会让探针写库阻塞到 busy_timeout 超时报
「database is locked」；探针写成功即证明无事务占用。
"""

from __future__ import annotations

import asyncio

import pytest

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult


class ProbeProvider(AIProvider):
    """生成期间用独立连接写库，验证没有写事务被长期持有。"""

    name = "probe"

    def __init__(self, session_factory):
        self._factory = session_factory
        self.wrote_during_generate = False

    @property
    def model(self) -> str:
        return "probe-1"

    async def generate(self, request: GenerateRequest) -> GenerateResult:

        from mediaflow.models.setting import Setting

        await asyncio.sleep(0.05)  # 模拟网络延迟
        async with self._factory() as session:
            session.add(Setting(key=f"probe_{id(self)}", value={"during": "generate"}))
            await session.commit()
        self.wrote_during_generate = True
        return GenerateResult(text="# 探针生成\n\n写入事务探针通过。", model="probe-1", provider="probe")

    async def health_check(self) -> dict:
        return {"ok": True, "message": "probe ok"}


@pytest.fixture()
def probe_provider(app):
    provider = ProbeProvider(app.state.container.session_factory)
    # 替换 ai_service 模块内的 build_provider 引用
    import mediaflow.services.ai_service as ai_module

    original = ai_module.build_provider
    ai_module.build_provider = lambda config=None: provider
    yield provider
    ai_module.build_provider = original


async def test_ai_generation_writes_version_and_content(client, probe_provider):
    created = await client.post("/api/v1/articles", json={"title": "AI 测试", "content": "原始内容"})
    aid = created.json()["id"]

    resp = await client.post("/api/v1/ai/generate", json={
        "article_id": aid, "instruction": "写一段关于测试的正文", "mode": "polish",
    })
    assert resp.status_code == 200
    task_id = resp.json()["id"]

    from tests.conftest import wait_task

    task = await wait_task(client, task_id)
    assert task["status"] == "SUCCESS", task
    assert task["result"]["version_no"] == 1
    assert probe_provider.wrote_during_generate, "探针未在生成期间写库"

    # 正文已替换，版本已保存（source=ai）
    detail = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert "探针生成" in detail["content"]
    versions = (await client.get(f"/api/v1/articles/{aid}/versions")).json()
    assert versions[0]["source"] == "ai"

    # FTS 同步：能搜到生成内容
    found = await client.get("/api/v1/articles", params={"q": "探针"})
    assert found.json()["total"] == 1


async def test_ai_mode_continue_appends(client, probe_provider):
    created = await client.post("/api/v1/articles", json={"title": "续写测试", "content": "开头。"})
    aid = created.json()["id"]
    resp = await client.post("/api/v1/ai/generate", json={
        "article_id": aid, "instruction": "接着写", "mode": "continue",
    })
    task_id = resp.json()["id"]

    from tests.conftest import wait_task

    task = await wait_task(client, task_id)
    assert task["status"] == "SUCCESS"
    detail = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert detail["content"].startswith("开头。")
    assert "探针生成" in detail["content"]


async def test_ai_generate_missing_article(client):
    resp = await client.post("/api/v1/ai/generate", json={
        "article_id": "ghost", "instruction": "x", "mode": "create",
    })
    assert resp.status_code == 404


async def test_ai_generate_invalid_mode(client):
    created = await client.post("/api/v1/articles", json={"title": "x"})
    resp = await client.post("/api/v1/ai/generate", json={
        "article_id": created.json()["id"], "instruction": "x", "mode": "nonsense",
    })
    assert resp.status_code == 502


async def test_providers_endpoint(client):
    resp = await client.get("/api/v1/ai/providers")
    body = resp.json()
    names = [p["name"] for p in body["providers"]]
    assert {"mock", "openai", "anthropic", "openai_compatible"} <= set(names)
    assert set(body["modes"]) == {"create", "polish", "continue"}


async def test_mock_provider_test_endpoint(client):
    """默认 mock 配置的连通性测试通过。"""
    resp = await client.post("/api/v1/ai/test")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


async def test_openai_style_provider_error_surface():
    """真实 OpenAI Provider 对不可达端点给出可读错误。"""
    from mediaflow.ai.openai_provider import OpenAIProvider
    from mediaflow.core.errors import ExternalServiceError

    provider = OpenAIProvider(api_key="sk-test", model="gpt-4o-mini",
                              base_url="http://127.0.0.1:9/v1")
    with pytest.raises(ExternalServiceError):
        await provider.generate(GenerateRequest(prompt="hi"))
