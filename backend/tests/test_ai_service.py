"""AI 服务：Provider 请求期间不持有数据库事务（第六节硬约束）。

手法：把 provider 替换成「生成中写库」的探针——如果 handler 在 AI 调用
期间持有写事务，SQLite 单写者会让探针写库阻塞到 busy_timeout 超时报
「database is locked」；探针写成功即证明无事务占用。
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
import respx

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
    assert set(body["modes"]) == {"create", "polish", "continue", "edit", "optimize"}


async def test_mock_provider_test_endpoint(client):
    """默认 mock 配置的连通性测试通过。"""
    resp = await client.post("/api/v1/ai/test")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


async def test_ai_optimize_whole_article_preserves_images_and_reports_dropped_facts(
    client, probe_provider
):
    """整篇优化：空指令可提交，标题与全文入 Prompt，丢图自动补回，硬事实缺失给出提醒。"""
    from tests.conftest import wait_task

    original = (
        "## RSCode 是什么\n\nRSCode 覆盖 7309/7866 测试。\n\n"
        "![编辑器](/files/images/auto/rscode/2026/12/abc.png)\n\n"
        "## 值不值得试\n\n结尾建议。"
    )
    created = await client.post("/api/v1/articles", json={
        "title": "把 VS Code 重写在 Rust 里", "content": original,
    })
    aid = created.json()["id"]

    class OptimizingProvider(AIProvider):
        name = "optimizing-probe"

        def __init__(self):
            self.request = None

        @property
        def model(self) -> str:
            return "optimizing-1"

        async def generate(self, request: GenerateRequest) -> GenerateResult:
            self.request = request
            # 模拟模型漏掉图片与一个数字
            return GenerateResult(
                text="## 开场\n\nRSCode 是为了让配置跟着人走。\n\n## 结论\n\n值得试。",
                model="optimizing-1", provider=self.name,
            )

        async def health_check(self) -> dict:
            return {"ok": True}

    provider = OptimizingProvider()
    import mediaflow.services.ai_service as ai_module

    original_build = ai_module.build_provider
    ai_module.build_provider = lambda config=None: provider
    try:
        resp = await client.post("/api/v1/ai/generate", json={
            "article_id": aid, "instruction": "", "mode": "optimize",
        })
        assert resp.status_code == 200, resp.text
        task = await wait_task(client, resp.json()["id"])
    finally:
        ai_module.build_provider = original_build

    assert task["status"] == "SUCCESS", task
    assert provider.request is not None
    assert "把 VS Code 重写在 Rust 里" in provider.request.prompt
    assert "7309/7866" in provider.request.prompt
    assert "结尾建议" in provider.request.prompt
    assert provider.request.max_tokens >= 4096

    result = task["result"]
    assert result["mode"] == "optimize"
    assert result["restored_images"] == 1
    assert {"7309", "7866"} <= set(result["dropped_fact_tokens"])

    detail = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert "![编辑器](/files/images/auto/rscode/2026/12/abc.png)" in detail["content"]
    versions = (await client.get(f"/api/v1/articles/{aid}/versions")).json()
    assert versions[0]["note"] == "AI 优化全文"


def test_optimize_budget_scales_with_article_length():
    from mediaflow.services.ai_service import _optimize_max_tokens

    assert _optimize_max_tokens("短") == 4096
    assert _optimize_max_tokens("字" * 6000) > 4096
    assert _optimize_max_tokens("字" * 100000) == 12000


async def test_openai_style_provider_error_surface():
    """真实 OpenAI Provider 对不可达端点给出可读错误。"""
    from mediaflow.ai.openai_provider import OpenAIProvider
    from mediaflow.core.errors import ExternalServiceError

    provider = OpenAIProvider(api_key="sk-test", model="gpt-4o-mini",
                              base_url="http://127.0.0.1:9/v1")
    with pytest.raises(ExternalServiceError):
        await provider.generate(GenerateRequest(prompt="hi"))


async def test_ai_test_endpoint_returns_metadata_for_temp_config(client):
    """设置页用未保存的临时配置测试连通性：返回 provider / model / 延迟。"""
    resp = await client.post(
        "/api/v1/ai/test",
        json={"provider": "mock", "timeout_seconds": 15},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["provider"] == "mock"
    assert body["model"]
    assert isinstance(body["latency_ms"], int)


@respx.mock
async def test_ai_test_endpoint_resolves_masked_key(client):
    """临时配置带脱敏密钥时，用已保存真实密钥请求 Provider，不把掩码当 Key 发出。"""
    import httpx

    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [
                    {"message": {"content": "pong"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    respx.post("https://api.openai.com/v1/chat/completions").mock(side_effect=handler)
    await client.put(
        "/api/v1/settings/ai",
        json={
            "provider": "openai",
            "openai": {"api_key": "sk-real-secret-abcd", "model": "gpt-4o-mini"},
        },
    )
    masked = (await client.get("/api/v1/settings")).json()["ai"]["openai"]["api_key"]
    assert masked == "sk-r****abcd"

    resp = await client.post(
        "/api/v1/ai/test",
        json={
            "provider": "openai",
            "timeout_seconds": 30,
            "openai": {"api_key": masked, "model": "gpt-4o-mini", "base_url": ""},
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["provider"] == "openai"
    assert body["model"] == "gpt-4o-mini"
    assert isinstance(body["latency_ms"], int)
    assert captured["auth"] == "Bearer sk-real-secret-abcd"


@respx.mock
async def test_health_check_handles_reasoning_model_without_content_field():
    """推理模型只返回 reasoning、没有 content 字段时，不报结构异常而是给出可读结果。"""
    from mediaflow.ai.openai_provider import OpenAICompatibleProvider

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "sensenova-6.8-flash-lite",
                "choices": [
                    {
                        "message": {"role": "assistant", "reasoning": "thinking..."},
                        "finish_reason": "length",
                    }
                ],
            },
        )

    respx.post("https://token.sensenova.cn/v1/chat/completions").mock(side_effect=handler)
    provider = OpenAICompatibleProvider(
        api_key="sk-test",
        model="sensenova-6.8-flash-lite",
        base_url="https://token.sensenova.cn/v1",
    )
    result = await provider.health_check()
    assert result["ok"] is False
    assert "空内容" in result["message"]
    assert "finish_reason=length" in result["message"]
    # 推理模型需要更大的 max_tokens，避免 8 token 全被 reasoning 消耗
    assert captured["max_tokens"] == 1024
    # SenseNova 默认开启思考模式，结构化阶段会耗尽 token，需显式关闭
    assert captured["thinking"] == {"type": "disabled"}


@respx.mock
async def test_openai_official_does_not_send_sensenova_thinking_field():
    from mediaflow.ai.openai_provider import OpenAIProvider

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [{"message": {"content": "pong"}, "finish_reason": "stop"}],
            },
        )

    respx.post("https://api.openai.com/v1/chat/completions").mock(side_effect=handler)
    provider = OpenAIProvider(api_key="sk-test", model="gpt-4o-mini")
    result = await provider.generate(GenerateRequest(prompt="ping", max_tokens=64))
    assert result.text == "pong"
    assert "thinking" not in captured


@respx.mock
async def test_json_mode_sets_response_format_for_compatible_provider():
    """结构化阶段启用 json_mode 时携带 response_format，避免模型输出散文。"""
    from mediaflow.ai.openai_provider import OpenAICompatibleProvider

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "sensenova-6.8-flash-lite",
                "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
            },
        )

    respx.post("https://token.sensenova.cn/v1/chat/completions").mock(side_effect=handler)
    provider = OpenAICompatibleProvider(
        api_key="sk-test",
        model="sensenova-6.8-flash-lite",
        base_url="https://token.sensenova.cn/v1",
    )
    result = await provider.generate(
        GenerateRequest(prompt="输出 JSON", max_tokens=64, json_mode=True)
    )
    assert result.text == '{"ok": true}'
    assert captured["response_format"] == {"type": "json_object"}
    assert captured["thinking"] == {"type": "disabled"}


@respx.mock
async def test_deepseek_json_mode_disables_thinking_only_for_json_stages():
    """DeepSeek V4 默认高强度思考会挤占正文 token：JSON 阶段关闭，写作阶段保留。"""
    from mediaflow.ai.openai_provider import OpenAICompatibleProvider

    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            },
        )

    respx.post("https://api.deepseek.com/chat/completions").mock(side_effect=handler)
    provider = OpenAICompatibleProvider(
        api_key="sk-test", model="deepseek-v4-flash", base_url="https://api.deepseek.com"
    )
    await provider.generate(
        GenerateRequest(prompt="输出 JSON", max_tokens=64, json_mode=True)
    )
    await provider.generate(GenerateRequest(prompt="写正文", max_tokens=64))
    await provider.generate(
        GenerateRequest(prompt="去 AI 味", max_tokens=64, disable_thinking=True)
    )

    assert captured[0]["thinking"] == {"type": "disabled"}
    assert captured[0]["response_format"] == {"type": "json_object"}
    assert "thinking" not in captured[1]
    assert captured[2]["thinking"] == {"type": "disabled"}


async def test_ai_models_endpoint_returns_mock_model(client):
    """Mock Provider 拉取模型列表返回内置模型。"""
    resp = await client.post("/api/v1/ai/models", json={"provider": "mock"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["provider"] == "mock"
    assert body["models"] == ["mock-1"]


@respx.mock
async def test_ai_models_endpoint_resolves_masked_key_and_parses_ids(client):
    """OpenAI 兼容接口拉取模型列表：脱敏密钥还原为真实 Key，解析 data[].id。"""
    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        captured["path"] = request.url.path
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"id": "sensenova-6.8-flash-lite", "object": "model"},
                    {"id": "deepseek-chat", "object": "model"},
                    {"id": "sensenova-6.8-flash-lite", "object": "model"},
                ],
            },
        )

    respx.get("https://token.sensenova.cn/v1/models").mock(side_effect=handler)
    await client.put(
        "/api/v1/settings/ai",
        json={
            "provider": "openai_compatible",
            "openai_compatible": {
                "api_key": "sk-real-secret-abcd",
                "base_url": "https://token.sensenova.cn/v1",
                "model": "sensenova-6.8-flash-lite",
                "models": ["sensenova-6.8-flash-lite", "deepseek-chat"],
            },
        },
    )
    saved = (await client.get("/api/v1/settings/ai")).json()
    assert saved["openai_compatible"]["models"] == [
        "sensenova-6.8-flash-lite",
        "deepseek-chat",
    ]
    masked = saved["openai_compatible"]["api_key"]
    assert masked == "sk-r****abcd"

    resp = await client.post(
        "/api/v1/ai/models",
        json={
            "provider": "openai_compatible",
            "timeout_seconds": 30,
            "openai_compatible": {
                "api_key": masked,
                "base_url": "https://token.sensenova.cn/v1",
                "model": "sensenova-6.8-flash-lite",
                "models": ["sensenova-6.8-flash-lite"],
            },
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["provider"] == "openai_compatible"
    assert body["models"] == ["sensenova-6.8-flash-lite", "deepseek-chat"]
    assert captured["auth"] == "Bearer sk-real-secret-abcd"
    assert captured["path"] == "/v1/models"


@respx.mock
async def test_ai_models_endpoint_surfaces_upstream_error(client):
    """上游返回 401 时给出 502 + 可读错误，而不是空列表。"""
    respx.get("https://token.sensenova.cn/v1/models").mock(
        return_value=httpx.Response(401, json={"error": {"message": "invalid api key"}})
    )
    resp = await client.post(
        "/api/v1/ai/models",
        json={
            "provider": "openai_compatible",
            "openai_compatible": {
                "api_key": "sk-bad",
                "base_url": "https://token.sensenova.cn/v1",
                "model": "",
                "models": [],
            },
        },
    )
    assert resp.status_code == 502
    assert "401" in resp.json()["message"]


@respx.mock
async def test_anthropic_list_models_parses_data_and_pagination():
    from mediaflow.ai.anthropic_provider import AnthropicProvider

    respx.get("https://api.anthropic.com/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [{"id": "claude-sonnet-4-20250514"}, {"id": "claude-3-5-haiku-20241022"}],
                "has_more": False,
            },
        )
    )
    provider = AnthropicProvider(api_key="sk-ant-test", model="claude-sonnet-4-20250514")
    models = await provider.list_models()
    assert models == ["claude-sonnet-4-20250514", "claude-3-5-haiku-20241022"]


def test_build_provider_falls_back_to_first_configured_model():
    """旧配置/未显式指定 model 时，从 models 列表取第一个作为当前模型。"""
    from mediaflow.ai.factory import build_provider

    provider = build_provider(
        {
            "provider": "openai_compatible",
            "openai_compatible": {
                "api_key": "sk-test",
                "base_url": "https://example.com/v1",
                "model": "",
                "models": ["deepseek-chat", "qwen2.5:14b"],
            },
        }
    )
    assert provider.model == "deepseek-chat"
