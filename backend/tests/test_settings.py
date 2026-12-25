"""设置服务：默认值合并、增量更新、密钥脱敏与清除。"""

from __future__ import annotations


async def test_defaults(client):
    resp = await client.get("/api/v1/settings")
    assert resp.status_code == 200
    settings = resp.json()
    assert settings["ai"]["provider"] == "mock"
    assert settings["trending"]["sources"] == ["github", "hackernews", "v2ex", "demo"]
    assert settings["backup"]["retention"] == 10


async def test_update_merges(client):
    resp = await client.put("/api/v1/settings/ai", json={"openai": {"api_key": "sk-test-1234567890"}})
    assert resp.status_code == 200
    body = resp.json()  # /settings/{key} 返回该键的脱敏内容
    assert body["provider"] == "mock"  # 未动的字段保留
    assert body["openai"]["model"] == "gpt-4o-mini"
    assert "****" in body["openai"]["api_key"]  # 脱敏


async def test_api_key_never_returned_in_plain(client):
    await client.put("/api/v1/settings/ai", json={"anthropic": {"api_key": "sk-ant-abcdef123456"}})
    settings = (await client.get("/api/v1/settings")).json()
    assert "sk-ant-abcdef123456" not in str(settings)
    assert "****" in settings["ai"]["anthropic"]["api_key"]


async def test_null_clears_secret(client):
    await client.put("/api/v1/settings/ai", json={"openai": {"api_key": "sk-clear-me-1234"}})
    body = (await client.put("/api/v1/settings/ai", json={"openai": {"api_key": None}})).json()
    assert body["openai"]["api_key"] == ""


async def test_omitted_secret_preserved(client):
    """更新其他字段时，不传 api_key 不清除已存密钥。"""
    await client.put("/api/v1/settings/ai", json={"openai": {"api_key": "sk-keep-me-9999"}})
    await client.put("/api/v1/settings/ai", json={"openai": {"model": "gpt-4o"}})
    settings = (await client.get("/api/v1/settings/ai")).json()
    assert "****" in settings["openai"]["api_key"]
    assert settings["openai"]["model"] == "gpt-4o"


async def test_trending_and_backup_settings(client):
    resp = await client.put("/api/v1/settings/trending", json={
        "enabled": False, "schedule_interval_minutes": 0,
    })
    body = resp.json()
    assert body["enabled"] is False
    assert body["max_per_source"] == 15  # 默认值保留

    resp = await client.put("/api/v1/settings/backup", json={"interval_hours": 6})
    assert resp.json()["interval_hours"] == 6


async def test_unknown_setting_key(client):
    resp = await client.put("/api/v1/settings/nope", json={})
    assert resp.status_code == 404


async def test_masked_secret_roundtrip_preserves_real_value(client, app):
    put = await client.put(
        "/api/v1/settings/trending",
        json={"producthunt": {"enabled": True, "token": "ph-secret-token-123456"}},
    )
    masked = put.json()["producthunt"]["token"]
    assert "****" in masked and "ph-secret-token-123456" not in masked

    # 模拟前端保存整份表单：机密字段带着脱敏值回来，不能把真实密钥覆盖成掩码
    again = await client.put(
        "/api/v1/settings/trending",
        json={
            "producthunt": {"enabled": True, "token": masked},
            "max_per_source": 20,
        },
    )
    assert again.status_code == 200
    stored = await app.state.container.settings_service.get("trending")
    assert stored["producthunt"]["token"] == "ph-secret-token-123456"
    assert stored["max_per_source"] == 20

    # 同一机制覆盖嵌套 AI 密钥
    await client.put("/api/v1/settings/ai", json={"openai": {"api_key": "sk-ai-secret-123456"}})
    ai = (await client.get("/api/v1/settings/ai")).json()
    assert "****" in ai["openai"]["api_key"]
    await client.put("/api/v1/settings/ai", json={"openai": {"api_key": ai["openai"]["api_key"], "model": "gpt-4o"}})
    stored_ai = await app.state.container.settings_service.get("ai")
    assert stored_ai["openai"]["api_key"] == "sk-ai-secret-123456"
    assert stored_ai["openai"]["model"] == "gpt-4o"


async def test_public_data_source_defaults(client):
    """有公共可用数据源的服务默认使用公共地址；需要凭证的保持留空。"""
    settings = (await client.get("/api/v1/settings")).json()
    assert settings["github"]["token"] == ""
    assert settings["reader"]["enabled"] is True
    assert settings["reader"]["base_url"] == "https://r.jina.ai"
    assert settings["reader"]["api_key"] == ""
    assert settings["twitter"]["bearer_token"] == ""
    assert settings["twitter"]["extract_base_url"] == "https://api.fxtwitter.com"
    assert settings["publish"]["wechat"]["app_secret"] == ""
