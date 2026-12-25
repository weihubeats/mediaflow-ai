"""Author Style Learning Engine 验收测试。

覆盖：
1) 多篇人工终稿产生稳定规则；
2) 单篇特殊写法不被直接认定为长期风格；
3) 用户本次明确指令覆盖学习规则；
4) 不同文章类型可以保留不同的表达偏好；
5) 禁用规则不再参与生成；
6) 规则可以追溯到具体样本与版本变化；
7) 旧版 AuthorProfile 仍然正常工作；
另覆盖保存人工终稿版本时自动记录样本。
"""

from __future__ import annotations

from mediaflow.generation.article_types import ArticleType
from mediaflow.generation.profiles import platform_profile_for, profile_from_settings
from mediaflow.generation.schemas import TaskConfig
from mediaflow.generation.style_resolver import resolve_style
from mediaflow.services.style_learning_service import StyleLearningService
from tests.test_generation_pipeline import MANUAL_TEXT, wait_job

AI_BASE = (
    "这是一段由 AI 生成的原稿内容，整体句子比较长，表达方式偏正式书面，"
    "没有明显个人判断，也较少使用口语化词语。\n\n"
    "## 背景说明\n\n"
    "这里继续用较长段落说明项目背景与功能，信息密度较高，段落长度明显超过短段落标准。"
)

FINAL_A = """# 为什么说这类工具值得先试用？

你有没有遇到过：工具装好了，却不知道它到底适不适合自己的团队？

先说结论：我认为它适合想快速验证想法的小团队。项目方公布的数据显示启动更快，但官方声称的“零配置”可能还需要手动处理权限，目前尚未完全成熟。

## 它解决了什么问题

其实它把重复的配置步骤收拢成一条命令。你可以先跑一遍最小示例，再决定吧。

## 我的判断

我的判断是：先用一周做小范围试用，再根据维护成本决定是否继续。

总之，先验证，再投入。
"""

FINAL_B = """# 为什么说开源项目要先看边界？

你是否也遇到过：README 写得很漂亮，真正接入却发现限制不少？

先说结论：我认为它适合想快速做原型的小团队。项目方公布的基准显示速度不错，但官方声称的全平台支持可能仍有缺省，尚未覆盖所有场景。

## 它真正改变了什么

其实它把繁琐的接入流程压缩成两步。你可以先跑通最小示例，再决定吧。

## 我的判断

我的判断是：先小范围验证，再评估长期维护成本。

总之，先试用，再判断。
"""

FINAL_HIGH_EMOJI_A = """# 这个工具真的值得试吗？🚀

你有没有遇到过：工具装好了却不知道怎么用？😅

先说结论：我觉得它很适合小团队。🚀 项目方公布的数据显示启动很快，🔥 官方声称的零配置可能还需要手动处理，😅 尚未完全成熟。✨

## 它解决了什么 🎯

其实它把重复配置收拢成一条命令。💡 你可以先跑最小示例，再决定吧。👍

## 我的判断 🔥

我的判断是：先用一周小范围试用，🚀 再根据维护成本决定是否继续。🎯

总之，先验证，再投入。✨
"""

FINAL_HIGH_EMOJI_B = """# 开源项目该怎么判断？🚀

你是否也遇到过：README 很漂亮但限制不少？😅

先说结论：我觉得它适合快速做原型。🔥 项目方公布的基准显示速度不错，🚀 官方声称的全平台支持可能仍有缺省，😅 尚未覆盖所有场景。✨

## 它改变了什么 🎯

其实它把接入流程压缩成两步。💡 你可以先跑通最小示例，再决定吧。👍

## 我的判断 🔥

我的判断是：先小范围验证，🚀 再评估长期维护成本。🎯

总之，先试用，再判断。✨
"""

FINAL_FORMAL_A = """# 本地推理引擎的架构取舍

本文分析本地推理引擎在启动速度与内存占用上的设计取舍。因此，笔者先说明架构边界，再给出评估结论。

## 架构概览

该引擎采用分层调度与内存复用机制，显著降低初始化开销。因此，在受限设备上仍可保持稳定吞吐，但官方声称的全平台兼容仍需验证。

## 评估结论

综上，笔者建议在明确业务边界后开展小范围验证。综上，该方案适合对隐私要求较高的团队，但不宜直接替代核心生产系统。
"""

FINAL_FORMAL_B = """# 向量检索组件的性能边界

本文分析向量检索组件在召回率与延迟之间的权衡。因此，笔者先界定测试条件，再讨论适用范围。

## 测试方法

测试覆盖不同数据规模与索引参数，显著降低查询延迟。因此，在高并发场景下需要额外评估内存成本，官方公布的基准结果尚未完全复现。

## 评估结论

综上，笔者建议先建立可复现的评测集。综上，该组件适合作为辅助检索层，但不适合直接承担强一致检索需求。
"""

FINAL_NEWS_A = """# 这个新项目凭什么火了？🔥

你有没有刷到它？说白了，大家都在讨论它到底好不好用。😅

其实我觉得它适合想快速验证想法的小团队。🚀 项目方公布的数据看着不错，但官方声称的零配置吧，可能还得自己折腾。👍

## 它到底解决了啥 💡

说白了，它把配置步骤收拢成一条命令。咱们先跑个最小示例吧，再决定要不要继续。✨

## 我的判断 🔥

我觉得吧，先用一周试试，再决定要不要投入。🎯

总之，先体验，再判断。😉
"""

FINAL_NEWS_B = """# 这个开源项目值得追吗？🚀

你最近是不是也刷到它了？说白了，讨论度挺高的。😅

其实我觉得它更适合做原型的小团队。🔥 项目方公布的基准还行，但官方声称的全平台支持呢，可能还有缺省。👍

## 它改变了什么 💡

说白了，它把接入流程压缩成两步。咱们先跑通最小示例吧，再看看维护成本。✨

## 我的判断 🎯

我觉得吧，先小范围试试，再决定要不要长期用。🔥

总之，先试用，再判断。😉
"""


async def _create_sample(
    client,
    *,
    ai_content: str,
    final_content: str,
    article_type: str = "project_recommendation",
    platform: str = "wechat",
    confirmed: bool = True,
    ai_title: str = "AI 原稿标题",
    final_title: str | None = None,
) -> dict:
    title = final_title or final_content.strip().splitlines()[0].lstrip("#").strip()
    resp = await client.post(
        "/api/v1/style/learning/samples",
        json={
            "ai_title": ai_title,
            "final_title": title,
            "ai_content": ai_content,
            "final_content": final_content,
            "article_type": article_type,
            "platform": platform,
            "confirmed": confirmed,
            "run_id": "run-test-001",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_multiple_confirmed_final_drafts_produce_stable_rules_and_trace_samples(client):
    first = await _create_sample(client, ai_content=AI_BASE, final_content=FINAL_A)
    second = await _create_sample(client, ai_content=AI_BASE, final_content=FINAL_B)
    assert first["confirmed"] is True
    assert first["diff"]["changed"] is True
    assert first["analysis"]["edited_dimensions"]

    rules = (
        await client.get(
            "/api/v1/style/learning/rules",
            params={"article_type": "project_recommendation"},
        )
    ).json()
    by_field = {item["field"]: item for item in rules["items"]}
    for field in (
        "fixed_opening",
        "fixed_ending",
        "conclusion_style",
        "colloquial_level",
        "emoji_usage",
        "section_organization",
        "fact_qualification",
        "title_habit",
    ):
        assert field in by_field, f"缺少稳定规则字段: {field}"
        rule = by_field[field]
        assert rule["sample_count"] >= 2
        assert rule["confidence"] >= 0.6
        assert rule["status"] == "proposed"
        assert set(rule["source_samples"]) == {first["id"], second["id"]}
        assert rule["learned_rule"]
        assert rule["category"]
        assert rule["created_at"] and rule["updated_at"]

    opening = by_field["fixed_opening"]
    detail = (
        await client.get(f"/api/v1/style/learning/rules/{opening['id']}")
    ).json()
    assert {item["id"] for item in detail["source_sample_details"]} == {
        first["id"],
        second["id"],
    }
    assert detail["versions"]
    assert detail["versions"][0]["action"] == "created"
    samples = (
        await client.get(f"/api/v1/style/learning/rules/{opening['id']}/samples")
    ).json()
    assert samples["total"] == 2

    edited = (
        await client.patch(
            f"/api/v1/style/learning/rules/{opening['id']}",
            json={"learned_rule": "开头写法：先用读者熟悉的场景问题开场"},
        )
    ).json()
    assert edited["manually_edited"] is True
    assert edited["learned_rule"] == "开头写法：先用读者熟悉的场景问题开场"
    versions = (
        await client.get(f"/api/v1/style/learning/rules/{opening['id']}/versions")
    ).json()
    assert "updated" in {item["action"] for item in versions["items"]}

    approved = await client.post(
        f"/api/v1/style/learning/rules/{opening['id']}/approve"
    )
    assert approved.status_code == 200, approved.text
    approved_data = approved.json()
    assert approved_data["status"] == "approved"
    assert approved_data["profile_updates"]["applied"] == ["fixed_opening"]

    after = (
        await client.get(f"/api/v1/style/learning/rules/{opening['id']}/versions")
    ).json()
    actions = [item["action"] for item in after["items"]]
    assert "created" in actions and "updated" in actions and "approved" in actions


async def test_single_sample_special_writing_not_treated_as_long_term_style(client, app):
    single_final = (
        "# 为什么 Rust 值得关注？\n\n"
        "你有没有想过 Rust 为什么被反复讨论？\n\n"
        "先说结论：我认为 Rust 适合重视内存安全的团队。Rust 的借用检查让很多问题在编译期暴露，"
        "但学习曲线可能比较陡，官方文档尚未覆盖所有迁移场景。\n\n"
        "## Rust 解决了什么\n\n"
        "其实 Rust 用所有权模型减少运行时错误，你可以先写一个小工具试试吧。\n\n"
        "## 我的判断\n\n"
        "我的判断是：先用 Rust 写一个小模块验证，再决定是否推广。\n\n"
        "总之，先试用 Rust，再判断。\n"
    )
    sample = await _create_sample(
        client,
        ai_content=AI_BASE,
        final_content=single_final,
        article_type="project_recommendation",
    )
    assert sample["confirmed"] is True

    rules = (
        await client.get(
            "/api/v1/style/learning/rules",
            params={"article_type": "project_recommendation"},
        )
    ).json()["items"]
    # 单篇样本不得产生稳定规则（sample_count >= 2 / confidence >= 0.6）
    assert all(item["sample_count"] == 1 for item in rules)
    assert all(item["confidence"] < 0.6 for item in rules)
    # 文章主题词 Rust 不应成为常用词汇规则
    assert all("Rust" not in str(item["learned_rule"]) for item in rules)
    assert all(item["field"] != "common_vocabulary" for item in rules)
    # 即使人工批准单篇候选规则，也不会因置信度不足注入生成
    if rules:
        approved = await client.post(
            f"/api/v1/style/learning/rules/{rules[0]['id']}/approve"
        )
        assert approved.status_code == 200, approved.text
    service = StyleLearningService(app.state.container.session_factory)
    context = await service.learned_rule_context(
        article_type="project_recommendation", platform="wechat"
    )
    assert context == []


async def test_explicit_instruction_overrides_learned_rules(client, scripted_provider, app):
    await _create_sample(client, ai_content=AI_BASE, final_content=FINAL_HIGH_EMOJI_A)
    await _create_sample(client, ai_content=AI_BASE, final_content=FINAL_HIGH_EMOJI_B)
    rules = (
        await client.get(
            "/api/v1/style/learning/rules",
            params={"article_type": "project_recommendation", "category": "emoji_usage"},
        )
    ).json()["items"]
    assert rules
    emoji_rule = next(item for item in rules if item["field"] == "emoji_usage")
    assert "频繁" in emoji_rule["learned_rule"]
    approved = await client.post(
        f"/api/v1/style/learning/rules/{emoji_rule['id']}/approve",
        json={"apply_to_profile": False},
    )
    assert approved.status_code == 200, approved.text

    # 单元级：显式指令覆盖自动学习规则
    author = profile_from_settings(None)
    resolution = resolve_style(
        TaskConfig(manual_text="素材", custom_instruction="本篇不要 Emoji，避免使用 emoji"),
        author,
        platform_profile_for("wechat", None),
        article_type=ArticleType.PROJECT_RECOMMENDATION,
        learned_rules=[
            {
                "id": emoji_rule["id"],
                "learned_rule": emoji_rule["learned_rule"],
                "field": "emoji_usage",
                "category": "emoji_usage",
                "confidence": emoji_rule["confidence"],
                "sample_count": emoji_rule["sample_count"],
                "article_type": "project_recommendation",
                "rule_value": emoji_rule["rule_value"],
            }
        ],
    )
    emoji_conflict = next(
        item for item in resolution.conflicts if item.field == "emoji_usage"
    )
    assert emoji_conflict.winner == "custom_instruction"
    assert emoji_conflict.lower_layer == "learned_style"
    assert all("频繁" not in rule for rule in resolution.learned_rules)
    assert "不要 Emoji" in resolution.effective["emoji_usage"]

    # 生成链路：显式指令优先，学习规则不进入本次写作上下文
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 600,
            "platform": "wechat",
            "article_type": "project_recommendation",
            "custom_instruction": "本篇不要 Emoji，避免使用 emoji",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    job_resolution = job["artifacts"]["style_resolution"]
    conflict = next(
        item for item in job_resolution["conflicts"] if item["field"] == "emoji_usage"
    )
    assert conflict["winner"] == "custom_instruction"
    assert conflict["lower_layer"] == "learned_style"
    assert all("频繁" not in rule for rule in job_resolution["learned_rules"])
    draft_run = next(r for r in job["stage_runs"] if r["stage_key"] == "article_drafting")
    call = draft_run["trace"]["calls"][0]
    assert "频繁" not in call["variables_snapshot"]["learned_style_rules_text"]
    assert "emoji_usage" in call["variables_snapshot"]["style_conflict_text"]


async def test_different_article_types_keep_distinct_expression_preferences(client, app):
    await _create_sample(
        client, ai_content=AI_BASE, final_content=FINAL_FORMAL_A, article_type="technical_tutorial"
    )
    await _create_sample(
        client, ai_content=AI_BASE, final_content=FINAL_FORMAL_B, article_type="technical_tutorial"
    )
    await _create_sample(
        client, ai_content=AI_BASE, final_content=FINAL_NEWS_A, article_type="news_commentary"
    )
    await _create_sample(
        client, ai_content=AI_BASE, final_content=FINAL_NEWS_B, article_type="news_commentary"
    )

    rules = (
        await client.get("/api/v1/style/learning/rules")
    ).json()["items"]
    formal_rules = {
        item["field"]: item
        for item in rules
        if item["article_type"] == "technical_tutorial"
    }
    news_rules = {
        item["field"]: item
        for item in rules
        if item["article_type"] == "news_commentary"
    }
    assert formal_rules and news_rules
    assert "偏低" in formal_rules["colloquial_level"]["learned_rule"]
    assert "偏高" in news_rules["colloquial_level"]["learned_rule"]
    assert "基本不使用" in formal_rules["emoji_usage"]["learned_rule"]
    assert "频繁" in news_rules["emoji_usage"]["learned_rule"]
    assert "笔者" in formal_rules["self_reference"]["learned_rule"]
    assert "我" in news_rules["self_reference"]["learned_rule"]

    # 批准两类规则后，不同文章类型解析到各自偏好
    for item in rules:
        if item["article_type"] in {"technical_tutorial", "news_commentary"} and item[
            "field"
        ] in {"colloquial_level", "emoji_usage"}:
            approved = await client.post(
                f"/api/v1/style/learning/rules/{item['id']}/approve",
                json={"apply_to_profile": False},
            )
            assert approved.status_code == 200, approved.text

    service = StyleLearningService(app.state.container.session_factory)
    formal_context = await service.learned_rule_context(
        article_type="technical_tutorial", platform="wechat"
    )
    news_context = await service.learned_rule_context(
        article_type="news_commentary", platform="wechat"
    )
    formal_text = "\n".join(item["learned_rule"] for item in formal_context)
    news_text = "\n".join(item["learned_rule"] for item in news_context)
    assert "偏低" in formal_text and "偏高" not in formal_text
    assert "偏高" in news_text and "偏低" not in news_text
    assert "基本不使用" in formal_text and "频繁" not in formal_text
    assert "频繁" in news_text and "基本不使用" not in news_text


async def test_disabled_rule_not_used_in_generation(client, scripted_provider, app):
    await _create_sample(client, ai_content=AI_BASE, final_content=FINAL_A)
    await _create_sample(client, ai_content=AI_BASE, final_content=FINAL_B)
    rules = (
        await client.get(
            "/api/v1/style/learning/rules",
            params={"article_type": "project_recommendation"},
        )
    ).json()["items"]
    opening = next(item for item in rules if item["field"] == "fixed_opening")
    await client.post(
        f"/api/v1/style/learning/rules/{opening['id']}/approve",
        json={"apply_to_profile": False},
    )
    service = StyleLearningService(app.state.container.session_factory)
    assert any(
        item["id"] == opening["id"]
        for item in await service.learned_rule_context(
            article_type="project_recommendation", platform="wechat"
        )
    )

    disabled = await client.post(f"/api/v1/style/learning/rules/{opening['id']}/disable")
    assert disabled.status_code == 200
    assert disabled.json()["status"] == "disabled"
    # 重新分析已确认样本也不会重新启用被停用的规则
    analyzed = await client.post("/api/v1/style/learning/analyze")
    assert analyzed.status_code == 200
    assert all(
        item["id"] != opening["id"]
        for item in await service.learned_rule_context(
            article_type="project_recommendation", platform="wechat"
        )
    )

    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 600,
            "platform": "wechat",
            "article_type": "project_recommendation",
        },
    )
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    resolution = job["artifacts"]["style_resolution"]
    assert all("开头写法" not in rule for rule in resolution["learned_rules"])
    draft_run = next(r for r in job["stage_runs"] if r["stage_key"] == "article_drafting")
    call = draft_run["trace"]["calls"][0]
    assert "开头写法" not in call["variables_snapshot"]["learned_style_rules_text"]


async def test_rule_versions_and_source_samples_traceability(client):
    first = await _create_sample(client, ai_content=AI_BASE, final_content=FINAL_A)
    second = await _create_sample(client, ai_content=AI_BASE, final_content=FINAL_B)
    rules = (
        await client.get(
            "/api/v1/style/learning/rules",
            params={"article_type": "project_recommendation"},
        )
    ).json()["items"]
    rule = next(item for item in rules if item["field"] == "fact_qualification")
    assert set(rule["source_samples"]) == {first["id"], second["id"]}

    detail = (await client.get(f"/api/v1/style/learning/rules/{rule['id']}")).json()
    sample_ids = {item["id"] for item in detail["source_sample_details"]}
    assert sample_ids == {first["id"], second["id"]}
    for item in detail["source_sample_details"]:
        assert item["confirmed"] is True
        assert item["final_content"]
        assert item["ai_content"]
        assert item["diff"]["changed"] is True
        assert item["run_id"] == "run-test-001"
        assert item["modified_at"]

    await client.patch(
        f"/api/v1/style/learning/rules/{rule['id']}",
        json={"learned_rule": "事实限定习惯：区分项目方声称与已验证事实"},
    )
    await client.post(
        f"/api/v1/style/learning/rules/{rule['id']}/approve",
        json={"apply_to_profile": False},
    )
    await client.post(f"/api/v1/style/learning/rules/{rule['id']}/disable")
    versions = (
        await client.get(f"/api/v1/style/learning/rules/{rule['id']}/versions")
    ).json()["items"]
    actions = [item["action"] for item in versions]
    for expected in ("created", "updated", "approved", "disabled"):
        assert expected in actions
    assert [item["version"] for item in versions] == sorted(
        item["version"] for item in versions
    )
    assert versions[-1]["status"] == "disabled"
    assert any(item["status"] == "approved" for item in versions)


def test_legacy_author_profile_still_works_with_learned_rules():
    profile = profile_from_settings(
        {
            "name": "老作者",
            "enabled": True,
            "tone": "轻松",
            "self_reference": "笔者",
            "fixed_opening": "这是作者固定开场。",
            "fixed_ending": "这是作者固定结尾。",
            "common_vocabulary": ["老词"],
            "sentence_length": "短句为主",
            "paragraph_habit": "短段落",
            "opinion_expression": "先判断后证据",
            "colloquial_level": "中等",
            "emoji_usage": "克制",
            "title_habit": "陈述式标题",
            "taboos": ["不编造"],
        }
    )
    assert profile.name == "老作者"
    assert profile.common_vocabulary == ["老词"]
    assert profile.taboos == ["不编造"]
    resolution = resolve_style(
        TaskConfig(manual_text="素材"),
        profile,
        platform_profile_for("wechat", None),
        article_type=ArticleType.DEEP_ANALYSIS,
        learned_rules=[
            {
                "id": "learned-opening",
                "learned_rule": "开头写法：以问题开场",
                "field": "fixed_opening",
                "category": "fixed_opening",
                "confidence": 0.8,
                "sample_count": 2,
                "article_type": "deep_analysis",
            }
        ],
    )
    # 学习规则作为补充，不覆盖作者显式配置
    assert resolution.effective["fixed_opening"] == "这是作者固定开场。"
    assert resolution.effective["self_reference"] == "笔者"
    assert resolution.effective["tone"] == "轻松"
    assert "开头写法：以问题开场" in resolution.learned_rules


async def test_final_draft_version_records_learning_sample(client):
    article = (
        await client.post(
            "/api/v1/articles",
            json={
                "title": "人工修改前的 AI 标题",
                "content": AI_BASE,
                "article_type": "project_recommendation",
                "publish_platform": "wechat",
                "creation_source": "ai",
            },
        )
    ).json()
    article_id = article["id"]
    saved_ai = await client.post(
        f"/api/v1/articles/{article_id}/versions",
        params={"source": "ai", "note": "AI 生成稿"},
    )
    assert saved_ai.status_code == 200, saved_ai.text

    updated = await client.patch(
        f"/api/v1/articles/{article_id}",
        json={"title": "为什么说这类工具值得先试用？", "content": FINAL_A},
    )
    assert updated.status_code == 200, updated.text
    saved_final = await client.post(
        f"/api/v1/articles/{article_id}/versions",
        params={"source": "final_draft", "confirm_style_sample": "true", "note": "确认终稿"},
    )
    assert saved_final.status_code == 200, saved_final.text
    assert saved_final.json()["source"] == "final_draft"

    samples = (
        await client.get(
            "/api/v1/style/learning/samples",
            params={"article_id": article_id, "confirmed": "true"},
        )
    ).json()
    assert samples["total"] == 1
    sample = samples["items"][0]
    assert sample["article_id"] == article_id
    assert sample["article_type"] == "project_recommendation"
    assert sample["platform"] == "wechat"
    assert sample["ai_content"].strip() == AI_BASE.strip()
    assert "先验证，再投入" in sample["final_content"]
    assert sample["diff"]["changed"] is True
    assert sample["confirmed"] is True
    assert sample["modified_at"]
