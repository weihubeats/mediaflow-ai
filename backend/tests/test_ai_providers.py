"""多供应商 AI 配置：列表/切换/脱敏密钥按 id 还原/工厂解析/运行快照固定供应商。"""

from __future__ import annotations

import httpx
import respx

from mediaflow.ai.config import (
    apply_ai_update,
    mask_secret,
    normalize_ai_config,
    pin_provider_config,
    resolve_ai_config_secrets,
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


# ---------------------------------------------------------------------------
# Prompt：多 Provider 配置校验与 ID 一致性
# ---------------------------------------------------------------------------


def test_duplicate_id_rejected_not_silently_renamed():
    """新增/修改配置时重复 id 明确报错，绝不静默加后缀改写用户输入。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    dup = dict(SILICON, id=DEEPSEEK["id"])
    try:
        apply_ai_update(cfg, {"providers": [dict(DEEPSEEK), dup]})
        raise AssertionError("重复 id 应报错")
    except ValidationError as exc:
        assert "id 重复" in str(exc)
    # 原配置未被改动
    assert [p["id"] for p in cfg["providers"]] == ["deepseek", "siliconflow"]


async def test_duplicate_id_via_api_returns_400(client):
    """经 API 保存重复 id 返回 400，不落库。"""
    payload = _multi_provider_payload("deepseek")
    payload["providers"] = [dict(DEEPSEEK), dict(SILICON, id=DEEPSEEK["id"])]
    resp = await client.put("/api/v1/settings/ai", json=payload)
    assert resp.status_code == 422, resp.text


def test_active_provider_id_conflict_rejected():
    """显式指定不存在的 active_provider_id 报错，不静默回退到别的供应商。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    try:
        apply_ai_update(cfg, {"active_provider_id": "nonexistent"})
        raise AssertionError("active 冲突应报错")
    except ValidationError as exc:
        assert "当前生效供应商不存在" in str(exc)


def test_unknown_kind_rejected_not_coerced_to_compatible():
    """未知类型明确报错，不自动转成 openai_compatible。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    try:
        apply_ai_update(cfg, {"providers": [dict(DEEPSEEK, kind="gemini")]})
        raise AssertionError("未知类型应报错")
    except ValidationError as exc:
        assert "gemini" in str(exc)
        assert "不支持的供应商类型" in str(exc)


def test_invalid_id_chars_and_length_rejected():
    """id 长度/字符非法明确报错。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    for bad in ("has space", "中文id", "", "a" * 65, "-leading", "mock"):
        try:
            apply_ai_update(cfg, {"providers": [dict(DEEPSEEK, id=bad)]})
            raise AssertionError(f"非法 id 应报错: {bad!r}")
        except ValidationError:
            pass


def test_name_and_model_validation_rejected():
    """name / base_url / models / timeout 非法值明确报错。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    bad_cases = [
        {"providers": [dict(DEEPSEEK, name="")]},
        {"providers": [dict(DEEPSEEK, name="x" * 81)]},
        {"providers": [dict(DEEPSEEK, base_url="ftp://evil")]},
        {"providers": [dict(DEEPSEEK, models=["x" * 201])]},
        {"timeout_seconds": 0},
        {"timeout_seconds": 9999},
    ]
    for patch in bad_cases:
        try:
            apply_ai_update(cfg, patch)
            raise AssertionError(f"非法字段应报错: {patch}")
        except ValidationError:
            pass


def test_delete_current_provider_deterministic_fallback():
    """删除当前生效供应商：确定性回退到剩余第一条，前端会显示回退结果。"""
    cfg = normalize_ai_config(_multi_provider_payload("siliconflow"))
    assert cfg["active_provider_id"] == "siliconflow"
    # 只保留 deepseek（非当前项），未显式指定 active → 回退到 deepseek
    result = apply_ai_update(cfg, {"providers": [dict(DEEPSEEK)]})
    assert result["active_provider_id"] == "deepseek"
    assert [p["id"] for p in result["providers"]] == ["deepseek"]


def test_delete_non_current_provider_keeps_active():
    """删除非当前供应商：active 保持不变。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    result = apply_ai_update(cfg, {"providers": [dict(DEEPSEEK)]})
    assert result["active_provider_id"] == "deepseek"


def test_legacy_config_migration_keeps_correct_active_and_secrets():
    """旧结构 provider + 三槽位可读取升级；重复 id 确定性改后缀并重映射 active。"""
    legacy = {
        "provider": "openai_compatible",
        "active_provider_id": "svc",
        "providers": [
            {**DEEPSEEK, "id": "svc"},
            {**SILICON, "id": "svc"},
        ],
    }
    cfg = normalize_ai_config(legacy)
    # 确定性兼容：第一条保留 svc，第二条改 svc-2；active 指向第一条
    assert [p["id"] for p in cfg["providers"]] == ["svc", "svc-2"]
    assert cfg["active_provider_id"] == "svc"
    resolved = resolve_provider_entry(cfg)
    assert resolved["base_url"] == DEEPSEEK["base_url"]


def test_masked_secret_restored_only_by_matching_id_not_shared():
    """脱敏密钥按 id 还原；编辑一个供应商不影响另一个供应商的真实密钥。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    temp = {
        "active_provider_id": "deepseek",
        "providers": [
            {**DEEPSEEK, "api_key": mask_secret(DEEPSEEK["api_key"])},
            {**SILICON, "api_key": ""},  # 第二个供应商密钥清空
        ],
    }
    resolved = resolve_ai_config_secrets(temp, cfg)
    by_id = {p["id"]: p["api_key"] for p in resolved["providers"]}
    # deepseek 的脱敏串还原成自己的真实密钥；siliconflow 清空生效且没有误用别人的
    assert by_id["deepseek"] == DEEPSEEK["api_key"]
    assert by_id["siliconflow"] == ""
    assert SILICON["api_key"] not in by_id.values()


def test_masked_string_never_persisted_as_real_key():
    """未修改密钥时不能把脱敏字符串写回存储。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    masked = apply_ai_update(
        cfg,
        {
            "providers": [
                {**DEEPSEEK, "api_key": mask_secret(DEEPSEEK["api_key"])},
                {**SILICON, "api_key": mask_secret(SILICON["api_key"])},
            ]
        },
    )
    for entry in masked["providers"]:
        assert "****" not in entry["api_key"]
    by_id = {p["id"]: p["api_key"] for p in masked["providers"]}
    assert by_id == {"deepseek": DEEPSEEK["api_key"], "siliconflow": SILICON["api_key"]}


def test_clear_key_truly_clears_only_target():
    """显式清空密钥真正清空，且只影响该供应商。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    result = apply_ai_update(
        cfg,
        {"providers": [dict(DEEPSEEK, api_key=""), dict(SILICON)]},
    )
    by_id = {p["id"]: p["api_key"] for p in result["providers"]}
    assert by_id["deepseek"] == ""
    assert by_id["siliconflow"] == SILICON["api_key"]


@respx.mock
async def test_list_models_failure_and_test_never_leak_secret(client):
    """拉取模型/连通测试失败时，异常文本不泄露 api_key。"""
    resp = await client.put("/api/v1/settings/ai", json=_multi_provider_payload("deepseek"))
    assert resp.status_code == 200, resp.text
    ai = (await client.get("/api/v1/settings")).json()["ai"]

    # 拉取模型失败：模拟上游把密钥回显在错误体里
    def models_error(request: httpx.Request) -> httpx.Response:
        leaked = request.headers.get("authorization", "")
        return httpx.Response(401, json={"error": f"bad key {leaked}"})

    respx.get("https://api.deepseek.com/v1/models").mock(side_effect=models_error)
    resp = await client.post("/api/v1/ai/models", json=ai)
    assert resp.status_code in (400, 502, 500)
    assert DEEPSEEK["api_key"] not in resp.text

    # 连通测试失败同样不泄露
    def chat_error(request: httpx.Request) -> httpx.Response:
        leaked = request.headers.get("authorization", "")
        return httpx.Response(401, json={"error": f"invalid {leaked}"})

    respx.post("https://api.deepseek.com/v1/chat/completions").mock(side_effect=chat_error)
    resp = await client.post("/api/v1/ai/test", json=ai)
    # health_check 捕获异常返回 ok=False（HTTP 200），但消息里的密钥必须被脱敏
    assert resp.status_code == 200, resp.text
    assert resp.json().get("ok") is False
    assert DEEPSEEK["api_key"] not in resp.text


@respx.mock
async def test_list_models_success_never_returns_secret(client):
    """拉取模型成功：响应体只含 models，不含任何密钥字段。"""
    resp = await client.put("/api/v1/settings/ai", json=_multi_provider_payload("deepseek"))
    assert resp.status_code == 200, resp.text
    ai = (await client.get("/api/v1/settings")).json()["ai"]

    def models_ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "m1"}, {"id": "m2"}]})

    respx.get("https://api.deepseek.com/v1/models").mock(side_effect=models_ok)
    resp = await client.post("/api/v1/ai/models", json=ai)
    assert resp.status_code == 200, resp.text
    assert resp.json()["models"] == ["m1", "m2"]
    assert "api_key" not in resp.json()


def test_current_model_not_lost_when_missing_from_remote_list():
    """当前模型不在远端列表时，规范化不会丢失它（写入 models 供前端保留）。"""
    entry = {**DEEPSEEK, "model": "my-custom-model", "models": ["chat"]}
    cfg = normalize_ai_config({"providers": [entry], "active_provider_id": "deepseek"})
    resolved = resolve_provider_entry(cfg)
    assert resolved["model"] == "my-custom-model"
    assert "my-custom-model" in resolved["models"]


def test_manual_model_add_and_current_model_delete_fallback():
    """手动添加模型 ID 保留；删除当前模型时确定性回退到剩余第一个。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    # 手动添加新模型并设为当前
    updated = apply_ai_update(
        cfg,
        {
            "providers": [
                {
                    **DEEPSEEK,
                    "model": "deepseek-v4",
                    "models": ["deepseek-chat", "deepseek-reasoner", "deepseek-v4"],
                },
                dict(SILICON),
            ]
        },
    )
    entry = next(p for p in updated["providers"] if p["id"] == "deepseek")
    assert entry["model"] == "deepseek-v4"
    assert "deepseek-v4" in entry["models"]

    # 删除当前模型：明确回退到剩余第一个
    removed = apply_ai_update(
        updated,
        {
            "providers": [
                {
                    **entry,
                    "model": "deepseek-chat",
                    "models": ["deepseek-chat", "deepseek-reasoner"],
                },
                dict(SILICON),
            ]
        },
    )
    entry2 = next(p for p in removed["providers"] if p["id"] == "deepseek")
    assert entry2["model"] == "deepseek-chat"
    assert "deepseek-v4" not in entry2["models"]


def test_switch_provider_uses_only_selected_key_and_model():
    """多供应商之间切换：密钥/模型/地址都来自当前生效项，不串用。"""
    cfg = normalize_ai_config(_multi_provider_payload("deepseek"))
    provider = build_provider(cfg)
    assert provider._api_key == DEEPSEEK["api_key"]
    assert provider.model == DEEPSEEK["model"]

    switched = apply_ai_update(cfg, {"active_provider_id": "siliconflow"})
    provider2 = build_provider(switched)
    assert provider2._api_key == SILICON["api_key"]
    assert provider2.model == SILICON["model"]
    assert provider2._api_key != DEEPSEEK["api_key"]
