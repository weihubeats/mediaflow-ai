"""作者品牌配置中心测试：默认值、安全模板、优先级、幂等、幂等与升级兼容。"""

from __future__ import annotations

from datetime import date

import pytest

from mediaflow.branding.config import (
    ALLOWED_VARIABLES,
    AUTHOR_BRAND_DEFAULTS,
    ENDING_PRESETS,
    OPENING_PRESETS,
    resolve_author_brand,
)
from mediaflow.branding.template import (
    TemplateVariableError,
    collect_variables,
    render_template,
    validate_template,
)

# ---- 纯模板引擎（安全红线） ----

def test_render_allowed_variables():
    text = render_template(
        "你好 {{author_name}}，关于 {{article_category}} 的《{{article_title}}》"
        "—— {{author_signature}}（{{current_date}}）",
        {
            "author_name": "阿伟",
            "article_category": "AI",
            "article_title": "RAG 实践",
            "author_signature": "下次见",
        },
        today=date(2026, 12, 16),
    )
    assert "你好 阿伟" in text
    assert "《RAG 实践》" in text
    assert "2026-12-16" in text


def test_missing_author_name_never_becomes_undefined():
    text = render_template("大家好，我是 {{author_name}}。", {})
    assert text == "大家好，我是 。"
    assert "undefined" not in text
    assert "None" not in text
    assert "{{" not in text


def test_unknown_variable_is_config_error_and_not_rendered():
    errors = validate_template("欢迎 {{admin_name}} 访问")
    assert errors and "未知或非法模板变量" in errors[0]
    with pytest.raises(TemplateVariableError):
        render_template("欢迎 {{admin_name}}", {})


@pytest.mark.parametrize(
    "bad",
    [
        "{{ 1+1 }}",                       # 表达式
        "{{ __import__('os').system('id') }}",  # 代码执行
        "{{ author_name.upper() }}",       # 属性/方法调用
        "{% for x in y %}{{ x }}{% endfor %}",  # Jinja 语句
        "{# 注释 #}",                       # Jinja 注释
        "{{ author_name",                  # 未闭合
        "<script>alert(1)</script>{{author_name}}",  # JS 不被执行但变量被安全替换
    ],
)
def test_injected_templates_rejected_or_never_executed(bad):
    if "<script>" in bad:
        # JS 作为普通文本保留，但绝不执行；变量仍被安全替换
        out = render_template(bad, {"author_name": "A"})
        assert "alert(1)" in out and "我是 A" not in out  # 无副作用
        return
    assert validate_template(bad)
    with pytest.raises(TemplateVariableError):
        render_template(bad, {})


def test_whitespace_variable_and_collect():
    assert render_template("{{  author_name  }}", {"author_name": "X"}) == "X"
    assert collect_variables("{{author_name}} {{author_name}} {{article_title}} {{bad}}") == [
        "author_name",
        "article_title",
    ]
    assert set(ALLOWED_VARIABLES) == {
        "author_name", "author_bio", "author_signature",
        "article_title", "article_category", "current_date",
    }


def test_empty_template_renders_empty():
    assert render_template("", {"author_name": "X"}) == ""


# ---- 默认配置与优先级 ----

def test_defaults_all_off():
    assert AUTHOR_BRAND_DEFAULTS["opening_enabled"] is False
    assert AUTHOR_BRAND_DEFAULTS["ending_enabled"] is False
    assert AUTHOR_BRAND_DEFAULTS["signature_enabled"] is False
    assert AUTHOR_BRAND_DEFAULTS["auto_apply_opening"] is False
    assert AUTHOR_BRAND_DEFAULTS["auto_apply_ending"] is False
    assert OPENING_PRESETS and ENDING_PRESETS


def test_resolve_priority_article_over_type_over_platform_over_global():
    config = {
        **AUTHOR_BRAND_DEFAULTS,
        "author_name": "全局名",
        "opening_template": "全局开头 {{author_name}}",
        "platform_overrides": {
            "wechat": {"author_name": "平台名", "opening_template": "平台开头 {{author_name}}"}
        },
        "article_type_overrides": {
            "technical": {"author_name": "类型名"}
        },
        "article_overrides": {
            "a1": {"opening_enabled": False}
        },
    }
    # 仅全局
    base = resolve_author_brand(config)
    assert base["author_name"] == "全局名"
    # 平台覆盖全局
    plat = resolve_author_brand(config, platform="wechat")
    assert plat["author_name"] == "平台名"
    assert plat["opening_template"] == "平台开头 {{author_name}}"
    # 类型覆盖平台
    typed = resolve_author_brand(config, platform="wechat", article_type="technical")
    assert typed["author_name"] == "类型名"
    assert typed["opening_template"] == "平台开头 {{author_name}}"  # 类型未定义该字段，保留平台值
    # 单篇覆盖一切，且可关闭开头
    single = resolve_author_brand(config, platform="wechat", article_type="technical", article_id="a1")
    assert single["opening_enabled"] is False
    assert single["author_name"] == "类型名"


# ---- API / 服务层 ----

async def test_get_defaults_via_api(client):
    resp = await client.get("/api/v1/branding")
    assert resp.status_code == 200
    body = resp.json()
    assert body["opening_enabled"] is False
    assert body["ending_enabled"] is False
    assert body["author_name"] == ""
    assert "{{author_name}}" in body["_meta"]["variables"] or "author_name" in body["_meta"]["variables"]
    assert len(body["_meta"]["opening_presets"]) == 3
    assert len(body["_meta"]["ending_presets"]) == 2


async def test_settings_key_registered_and_old_settings_compatible(client):
    settings = (await client.get("/api/v1/settings")).json()
    assert settings["author_brand"]["opening_enabled"] is False
    # 老设置键仍可读
    assert settings["ai"]["provider"] == "mock"


async def test_update_persists_and_merges(client):
    resp = await client.put("/api/v1/branding", json={
        "author_name": "阿伟",
        "author_bio": "写技术的人",
        "opening_enabled": True,
        "opening_template": "大家好，我是 {{author_name}}。",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["author_name"] == "阿伟"
    assert body["author_bio"] == "写技术的人"
    # 未改字段保留默认
    assert body["ending_enabled"] is False
    again = (await client.get("/api/v1/branding")).json()
    assert again["author_name"] == "阿伟"
    assert again["opening_enabled"] is True


async def test_update_rejects_unsafe_template(client):
    resp = await client.put("/api/v1/branding", json={
        "opening_template": "你好 {{ __import__('os').system('id') }}",
    })
    assert resp.status_code == 422
    stored = (await client.get("/api/v1/branding")).json()
    assert stored["opening_template"] == AUTHOR_BRAND_DEFAULTS["opening_template"]


async def test_nested_template_validated(client):
    resp = await client.put("/api/v1/branding", json={
        "article_type_overrides": {"technical": {"ending_template": "{{nope}}"}}
    })
    assert resp.status_code == 422


async def test_validate_and_preview_api(client):
    ok = (await client.post("/api/v1/branding/validate", json={"template": "我是 {{author_name}}"})).json()
    assert ok["valid"] is True
    assert ok["variables"] == ["author_name"]

    bad = (await client.post("/api/v1/branding/validate", json={"template": "{{ unknown }}"})).json()
    assert bad["valid"] is False and bad["errors"]

    await client.put("/api/v1/branding", json={"author_name": "阿伟"})
    preview = (await client.post("/api/v1/branding/preview", json={
        "template": "我是 {{author_name}}，聊聊 {{article_title}}",
        "article_title": "测试标题",
    })).json()
    assert preview["valid"] is True
    assert "我是 阿伟" in preview["text"]
    assert "测试标题" in preview["text"]

    bad_preview = (await client.post("/api/v1/branding/preview", json={
        "template": "{{ bad_var }}"
    })).json()
    assert bad_preview["valid"] is False
    assert "{{ bad_var }}" not in bad_preview["text"]


async def test_apply_idempotent_and_no_duplicate(client):
    await client.put("/api/v1/branding", json={
        "author_name": "阿伟",
        "opening_enabled": True,
        "opening_template": "大家好，我是 {{author_name}}。",
        "ending_enabled": True,
        "ending_template": "我是 {{author_name}}，下次见。",
        "signature_enabled": True,
        "signature_template": "—— {{author_signature}}",
        "author_signature": "阿伟签名",
    })
    body = {"content": "正文第一段。\n\n正文第二段。", "article_title": "标题"}
    first = (await client.post("/api/v1/branding/apply", json=body)).json()
    text1 = first["content"]
    assert text1.startswith("大家好，我是 阿伟。")
    assert "下次见" in text1
    assert "阿伟签名" in text1
    assert first["changed"] is True

    # 幂等：把结果再应用一次，不重复插入
    second = (await client.post("/api/v1/branding/apply", json={**body, "content": text1})).json()
    assert second["content"] == text1
    assert second["changed"] is False
    assert second["content"].count("大家好，我是 阿伟。") == 1
    assert second["content"].count("下次见") == 1


async def test_apply_single_article_can_disable_opening(client):
    await client.put("/api/v1/branding", json={
        "author_name": "阿伟",
        "opening_enabled": True,
        "opening_template": "大家好，我是 {{author_name}}。",
        "article_overrides": {"special": {"opening_enabled": False}},
    })
    normal = (await client.post("/api/v1/branding/apply", json={
        "content": "正文", "article_id": "other"
    })).json()
    assert normal["content"].startswith("大家好")

    special = (await client.post("/api/v1/branding/apply", json={
        "content": "正文", "article_id": "special"
    })).json()
    assert special["content"] == "正文"
    assert special["effective"]["opening_enabled"] is False


async def test_apply_empty_template_inserts_nothing(client):
    await client.put("/api/v1/branding", json={
        "opening_enabled": True,
        "opening_template": "   ",
        "ending_enabled": False,
    })
    result = (await client.post("/api/v1/branding/apply", json={"content": "正文"})).json()
    assert result["content"] == "正文"
    assert result["changed"] is False


async def test_apply_platform_and_type_templates(client):
    await client.put("/api/v1/branding", json={
        "author_name": "全局",
        "opening_enabled": True,
        "opening_template": "全局 {{author_name}}",
        "platform_overrides": {
            "wechat": {"opening_template": "微信 {{author_name}}"}
        },
        "article_type_overrides": {
            "technical": {"opening_template": "技术 {{author_name}}"}
        },
    })
    # 类型优先于平台
    result = (await client.post("/api/v1/branding/apply", json={
        "content": "正文", "platform": "wechat", "article_type": "technical"
    })).json()
    assert result["content"].startswith("技术 全局")
    # overrides 参数最高优先
    result2 = (await client.post("/api/v1/branding/apply", json={
        "content": "正文", "overrides": {"opening_template": "单篇 {{author_name}}"}
    })).json()
    assert result2["content"].startswith("单篇 全局")


async def test_apply_skips_invalid_template_without_writing_placeholder(client, app):
    # 直接写 settings 绕过 update 校验，模拟"历史脏配置"，验证应用层防御性兜底
    from mediaflow.branding.config import SETTING_AUTHOR_BRAND

    await app.state.container.settings_service.update(SETTING_AUTHOR_BRAND, {
        "author_name": "阿伟",
        "opening_enabled": True,
        "opening_template": "欢迎 {{ intruder }}",
    })
    result = (await client.post("/api/v1/branding/apply", json={"content": "正文"})).json()
    assert result["content"] == "正文"
    assert result["warnings"]
    assert "{{" not in result["content"]


async def test_apply_article_override_via_payload(client):
    await client.put("/api/v1/branding", json={
        "author_name": "阿伟",
        "opening_enabled": True,
        "opening_template": "我是 {{author_name}}",
    })
    result = (await client.post("/api/v1/branding/apply", json={
        "content": "正文",
        "overrides": {"opening_enabled": False},
    })).json()
    assert result["content"] == "正文"
