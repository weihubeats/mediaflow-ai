"""多供应商 AI 配置：列表/切换/脱敏密钥按 id 还原/工厂解析/运行快照固定供应商。"""

from __future__ import annotations

import httpx
import respx

from mediaflow.ai.config import (
    apply_ai_update,
    mask_secret,
    normalize_ai_config,
    pin_provider_config,
    resolve_provider_entry,
)
from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import ValidationError
from tests.test_pipeline import _wait_run_status

DEEPSEEK = {
    "id": "deepseek",
    "name": "DeepSeek 官方",
    "kind": "openai_compatible",
    "api_key": "sk-deep-11112222",
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "models": ["deepseek-chat", "deepseek-reasoner"],
}
SILICON = {
    "id": "siliconflow",
    "name": "硅基流动",
    "kind": "openai_compatible",
    "api_key": "sk-sili-33334444",
    "base_url": "https://api.siliconflow.cn/v1",
    "model": "deepseek-ai/DeepSeek-V3",
    "models": ["deepseek-ai/DeepSeek-V3"],
}


def _multi_provider_payload(active: str = "deepseek") -> dict:
    return {
        "active_provider_id": active,
        "provider": "openai_compatible",
        "timeout_seconds": 90,
        "providers": [dict(DEEPSEEK), dict(SILICON)],
    }


async def test_legacy_settings_derived_into_providers(client, app):
    """旧结构（provider + 三个固定槽位）读取时自动派生 providers 列表，写回统一为规范形态。"""
    ai = (await client.get("/api/v1/settings")).json()["ai"]
    assert ai["active_provider_id"] == "mock"
    assert ai["provider"] == "mock"
    assert ai["timeout_seconds"] == 120
    ids = [p["id"] for p in ai["providers"]]
    # 完全没配置过的 openai_compatible 空槽位不派生成条目（否则前端校验会被永久拦住）
    assert ids == ["openai", "anthropic"]
    assert ai["openai"]["model"] == "gpt-4o-mini"

    # 旧写法 PUT（只传 provider + openai section）仍然生效
    resp = await client.put(
        "/api/v1/settings/ai",
        json={
            "provider": "openai",
            "openai": {"api_key": "sk-real-secret-abcd", "model": "gpt-4o-mini"},
        },
    )
    assert resp.status_code == 200, resp.text
    ai = (await client.get("/api/v1/settings")).json()["ai"]
    assert ai["active_provider_id"] == "openai"
    assert ai["provider"] == "openai"
    openai_entry = next(p for p in ai["providers"] if p["id"] == "openai")
    assert openai_entry["api_key"] == "sk-r****abcd"
    # 真实密钥仍在库里（接口只脱敏返回）
    raw = await app.state.container.settings_service.get("ai")
    raw_entry = next(p for p in raw["providers"] if p["id"] == "openai")
    assert raw_entry["api_key"] == "sk-real-secret-abcd"


async def test_multiple_providers_switch_and_masked_secret_preserved(client, app):
    """可配置多个供应商并按 id 切换；脱敏回传不覆盖真实密钥；删除生效项自动回退。"""
    resp = await client.put("/api/v1/settings/ai", json=_multi_provider_payload("deepseek"))
    assert resp.status_code == 200, resp.text

    ai = (await client.get("/api/v1/settings")).json()["ai"]
    assert ai["active_provider_id"] == "deepseek"
    assert ai["provider"] == "openai_compatible"
    assert [p["id"] for p in ai["providers"]] == ["deepseek", "siliconflow"]
    masked = {p["id"]: p["api_key"] for p in ai["providers"]}
    assert masked == {"deepseek": "sk-d****2222", "siliconflow": "sk-s****4444"}
    # 旧结构镜像指向当前生效供应商
    assert ai["openai_compatible"]["base_url"] == DEEPSEEK["base_url"]

    # 模拟前端整份保存：密钥仍是脱敏值，改名 + 切换生效项 + 改超时
    edited = dict(ai)
    edited["active_provider_id"] = "siliconflow"
    edited["timeout_seconds"] = 75
    edited["providers"] = [
        {**p, "name": "DeepSeek（改）"} if p["id"] == "deepseek" else p
        for p in ai["providers"]
    ]
    resp = await client.put("/api/v1/settings/ai", json=edited)
    assert resp.status_code == 200, resp.text

    raw = await app.state.container.settings_service.get("ai")
    assert raw["active_provider_id"] == "siliconflow"
    assert raw["provider"] == "openai_compatible"
    assert raw["timeout_seconds"] == 75
    by_id = {p["id"]: p for p in raw["providers"]}
    # 脱敏值不覆盖真实密钥
    assert by_id["deepseek"]["api_key"] == DEEPSEEK["api_key"]
    assert by_id["siliconflow"]["api_key"] == SILICON["api_key"]
    assert by_id["deepseek"]["name"] == "DeepSeek（改）"

    # 显式空串清除密钥
    cleared = dict(edited)
    cleared["providers"] = [
        {**p, "api_key": ""} if p["id"] == "deepseek" else p for p in edited["providers"]
    ]
    resp = await client.put("/api/v1/settings/ai", json=cleared)
    assert resp.status_code == 200, resp.text
    raw = await app.state.container.settings_service.get("ai")
    by_id = {p["id"]: p for p in raw["providers"]}
    assert by_id["deepseek"]["api_key"] == ""
    assert by_id["siliconflow"]["api_key"] == SILICON["api_key"]

    # 删除当前生效项：回退到剩余第一条
    resp = await client.put(
        "/api/v1/settings/ai",
        json={"providers": [dict(DEEPSEEK)]},
    )
    assert resp.status_code == 200, resp.text
    ai = (await client.get("/api/v1/settings")).json()["ai"]
    assert ai["active_provider_id"] == "deepseek"
    assert [p["id"] for p in ai["providers"]] == ["deepseek"]


@respx.mock
async def test_ai_test_and_models_route_to_selected_provider_by_id(client):
    """临时配置按 active_provider_id 选择供应商，并按 id 还原各自的脱敏密钥。"""
    resp = await client.put("/api/v1/settings/ai", json=_multi_provider_payload("deepseek"))
    assert resp.status_code == 200, resp.text

    ai = (await client.get("/api/v1/settings")).json()["ai"]
    temp = dict(ai)
    temp["active_provider_id"] = "siliconflow"
    temp["provider"] = "openai_compatible"

    captured: dict[str, str | None] = {}

    def chat_handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        captured["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "model": SILICON["model"],
                "choices": [{"message": {"content": "pong"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    respx.post("https://api.siliconflow.cn/v1/chat/completions").mock(side_effect=chat_handler)
    respx.post("https://api.deepseek.com/v1/chat/completions").mock(
        side_effect=AssertionError("不应调用未生效的供应商")
    )
    resp = await client.post("/api/v1/ai/test", json=temp)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["provider_id"] == "siliconflow"
    assert body["provider_name"] == "硅基流动"
    assert body["model"] == SILICON["model"]
    assert captured["auth"] == f"Bearer {SILICON['api_key']}"

    # 拉取模型同样路由到选中的供应商并还原密钥
    models_captured: dict[str, str | None] = {}

    def models_handler(request: httpx.Request) -> httpx.Response:
        models_captured["auth"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={"data": [{"id": "m-a"}, {"id": "m-b"}]},
        )

    respx.get("https://api.siliconflow.cn/v1/models").mock(side_effect=models_handler)
    resp = await client.post("/api/v1/ai/models", json=temp)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["provider_id"] == "siliconflow"
    assert body["provider_name"] == "硅基流动"
    assert body["models"] == ["m-a", "m-b"]
    assert models_captured["auth"] == f"Bearer {SILICON['api_key']}"


def test_apply_ai_update_and_pin_provider_config():
    """配置层：增删供应商、active 回退、模型固定不随当前生效项漂移。"""
    cfg = normalize_ai_config(_multi_provider_payload("siliconflow"))
    assert cfg["active_provider_id"] == "siliconflow"
    assert resolve_provider_entry(cfg)["id"] == "siliconflow"

    # 脱敏回传保留真实密钥
    masked_cfg = apply_ai_update(
        cfg,
        {
            "providers": [
                {**DEEPSEEK, "api_key": mask_secret(DEEPSEEK["api_key"])},
                SILICON,
            ]
        },
    )
    by_id = {p["id"]: p for p in masked_cfg["providers"]}
    assert by_id["deepseek"]["api_key"] == DEEPSEEK["api_key"]

    # 清空列表 → 回退 mock
    empty = apply_ai_update(cfg, {"providers": []})
    assert empty["active_provider_id"] == "mock"
    assert empty["provider"] == "mock"
    assert empty["providers"] == []

    # 快照固定：原 run 用 deepseek / deepseek-reasoner，即使当前生效项已切到硅基流动
    pinned = pin_provider_config(
        cfg, provider_id="deepseek", kind="openai_compatible", model="deepseek-reasoner"
    )
    assert pinned["active_provider_id"] == "deepseek"
    entry = resolve_provider_entry(pinned)
    assert entry["id"] == "deepseek"
    assert entry["model"] == "deepseek-reasoner"
    assert "deepseek-reasoner" in entry["models"]

    # 原供应商被删除：回退到当前生效项，仍固定模型
    fallback = pin_provider_config(
        normalize_ai_config(_multi_provider_payload("siliconflow")),
        provider_id="ghost",
        kind="openai_compatible",
        model="legacy-model",
    )
    fallback_entry = resolve_provider_entry(fallback)
    assert fallback_entry["id"] == "siliconflow"
    assert fallback_entry["model"] == "legacy-model"


def test_factory_builds_selected_provider_entry():
    """build_provider 按当前生效条目构造，切换后模型/地址/密钥随之变化。"""
    cfg = normalize_ai_config(_multi_provider_payload("siliconflow"))
    provider = build_provider(cfg)
    assert provider.model == SILICON["model"]
    assert provider._base_url == "https://api.siliconflow.cn/v1"
    assert provider._api_key == SILICON["api_key"]
    assert provider._timeout == 90.0

    switched = apply_ai_update(cfg, {"active_provider_id": "deepseek"})
    provider = build_provider(switched)
    assert provider.model == "deepseek-chat"
    assert provider._base_url == "https://api.deepseek.com/v1"
    assert provider._api_key == DEEPSEEK["api_key"]

    # 兼容接口缺 base_url：报错信息带供应商名称
    broken = normalize_ai_config(
        {
            "active_provider_id": "broken",
            "providers": [
                {
                    "id": "broken",
                    "name": "缺地址服务",
                    "kind": "openai_compatible",
                    "api_key": "sk-x",
                }
            ],
        }
    )
    try:
        build_provider(broken)
        raise AssertionError("应当抛出 ValidationError")
    except ValidationError as exc:
        assert "缺地址服务" in str(exc)
        assert "base_url" in str(exc)


async def test_pipeline_run_snapshot_records_provider_and_resume_keeps_it(
    client, scripted_provider
):
    """运行快照记录 provider_id/provider_label；断点续跑沿用快照，不随设置切换漂移。"""
    resp = await client.put("/api/v1/settings/ai", json=_multi_provider_payload("deepseek"))
    assert resp.status_code == 200, resp.text

    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "性能优化工具素材：顺序写速度提升 42%，默认开启 WAL 模式。",
            "manual_title": "性能优化工具",
            "target_words": 1500,
        },
    )
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    snapshot = run["config_snapshot"]
    assert snapshot["provider_id"] == "deepseek"
    assert snapshot["provider_label"] == "DeepSeek 官方"
    assert snapshot["model"] == "deepseek-chat"

    # 切换到另一个供应商后从 outline 断点续跑：快照仍固定为 deepseek
    resp = await client.put("/api/v1/settings/ai", json=_multi_provider_payload("siliconflow"))
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume", json={"from_stage": "outline"})
    assert resp.status_code == 200, resp.text
    resumed = await _wait_run_status(client, run_id)
    assert resumed["status"] == "SUCCESS", resumed.get("error_message")
    assert resumed["config_snapshot"]["provider_id"] == "deepseek"
    assert resumed["config_snapshot"]["provider_label"] == "DeepSeek 官方"
    assert resumed["config_snapshot"]["model"] == "deepseek-chat"
