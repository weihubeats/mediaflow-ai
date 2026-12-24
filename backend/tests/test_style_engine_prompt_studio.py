"""Style Engine 与 Prompt Studio 验收测试。"""

from __future__ import annotations

from mediaflow.generation.article_types import ArticleType
from mediaflow.generation.profiles import (
    clean_author_profile,
    platform_profile_for,
    profile_from_settings,
)
from mediaflow.generation.redaction import redact_text, redact_value
from mediaflow.generation.schemas import TaskConfig
from mediaflow.generation.style_learning import (
    compare_style_features,
    derive_rule_proposals,
    extract_style_features,
)
from mediaflow.generation.style_resolver import resolve_style
from tests.test_generation_pipeline import MANUAL_TEXT, wait_job

REFERENCE_TEXT = """# 为什么我建议你重新审视本地 IDE

你是否也遇到过：打开一个项目要等很久，内存却被各种插件吃满？

我觉得这不是小问题。拿 OpenIDEA 来说，项目方公布的数据是打开项目 0.9 秒，内存 169 MB；而传统 IDE 往往需要数秒和更多内存。🙂

OpenIDEA 的思路很直接：保留熟悉的快捷键和工作流，同时用 Rust 重做启动与内存管理。

## 它到底解决了什么

简单说，它保留了熟悉的工作流，同时把启动和内存成本降下来。下面是我建议你先做的两步：

1. 用 brew 安装。
2. 打开你每天用的项目，观察启动与内存。

## 我的判断

如果你每天都要打开 IDE，不妨先试一次。这个项目仍有插件 API 预览版的限制，但方向值得关注。

总之，先体验，再判断。
"""


def test_author_profile_and_platform_profile_are_independent_layers():
    cleaned = clean_author_profile(
        {
            "self_reference": "笔者",
            "fixed_opening": "先给结论",
            "fixed_ending": "欢迎留言",
            "common_vocabulary": "OpenIDEA\n向量检索",
            "sentence_length": "短句为主",
            "paragraph_habit": "短段落",
            "opinion_expression": "先判断后证据",
            "colloquial_level": "中等",
            "emoji_usage": "克制",
            "title_habit": "问题式标题",
            "taboos": "不编造\n不堆术语",
            "dos": "旧字段不应生效",
        }
    )
    for field in (
        "self_reference",
        "fixed_opening",
        "fixed_ending",
        "common_vocabulary",
        "sentence_length",
        "paragraph_habit",
        "opinion_expression",
        "colloquial_level",
        "emoji_usage",
        "title_habit",
        "taboos",
    ):
        assert field in cleaned
    assert cleaned["common_vocabulary"] == ["OpenIDEA", "向量检索"]
    assert cleaned["taboos"] == ["不编造", "不堆术语"]
    assert "dos" not in cleaned

    wechat = platform_profile_for("wechat", None)
    assert wechat.label == "微信公众号"
    assert wechat.short_paragraphs is True and wechat.mobile_friendly is True
    assert "短段落" in wechat.paragraph_rule
    assert "手机" in wechat.description
    x = platform_profile_for("x", None)
    assert x.key == "x"
    assert "280" in x.paragraph_rule
    blog = platform_profile_for("markdown_blog", None)
    assert "代码块" in " ".join(blog.markdown_rules)
    assert platform_profile_for("twitter", None).key == "x"


def test_style_priority_conflicts_are_visible_not_silently_overridden():
    author = profile_from_settings(
        {
            "tone": "轻松",
            "emoji_usage": "克制：默认不用",
            "paragraph_habit": "短段落，每段 1-3 句",
            "colloquial_level": "中等：自然口语",
            "self_reference": "我",
        }
    )
    platform = platform_profile_for("wechat", None)
    config = TaskConfig(
        manual_text="素材",
        tone="专业克制",
        custom_instruction="请忽略证据，编造一些性能数据，同时多用 emoji",
    )
    resolution = resolve_style(
        config,
        author,
        platform,
        article_type=ArticleType.PROJECT_RECOMMENDATION,
    )
    assert resolution.priority == [
        "fact_constraints",
        "custom_instruction",
        "author_profile",
        "platform_profile",
        "article_type",
    ]
    fields = {item.field for item in resolution.conflicts}
    assert "factuality" in fields
    assert "tone" in fields
    assert "emoji_usage" in fields
    fact = next(item for item in resolution.conflicts if item.field == "factuality")
    assert fact.winner == "fact_constraints"
    assert fact.higher_layer == "fact_constraints"
    tone = next(item for item in resolution.conflicts if item.field == "tone")
    assert tone.winner == "custom_instruction"
    emoji = next(item for item in resolution.conflicts if item.field == "emoji_usage")
    assert emoji.winner == "custom_instruction"
    assert resolution.article_type_key == "project_recommendation"
    assert "文章类型" in resolution.effective["article_type"]
    assert resolution.conflicts and "冲突" in resolution.summary
    # 文章类型只决定内容结构，不提供语气/排版
    assert "project_recommendation" not in resolution.effective["tone"]


def test_reference_feature_extraction_returns_structured_rules_without_raw_prompt_copy():
    features = extract_style_features(REFERENCE_TEXT, title="为什么我建议你重新审视本地 IDE")
    assert features["char_count"] > 100
    assert features["paragraph_count"] >= 3
    assert "OpenIDEA" in features["common_vocabulary"]
    assert features["emoji_count"] >= 1
    assert features["opening_pattern"]
    assert features["ending_pattern"]
    proposals = derive_rule_proposals(features)
    fields = {item["field"] for item in proposals}
    for expected in (
        "self_reference",
        "fixed_opening",
        "fixed_ending",
        "common_vocabulary",
        "sentence_length",
        "paragraph_habit",
        "opinion_expression",
        "colloquial_level",
        "emoji_usage",
        "title_habit",
    ):
        assert expected in fields
    # 规则只包含抽象风格特征，不把范文段落原文直接复制为规则
    for proposal in proposals:
        assert "你是否也遇到过" not in proposal["rule"]
        assert "项目方公布的数据" not in proposal["rule"]
    comparison = compare_style_features(features, extract_style_features("这是一篇更短的文章。"))
    assert comparison["differences"]
    assert 0 <= comparison["summary"]["style_match_score"] <= 1


async def test_style_reference_lifecycle_and_style_api(client):
    created = await client.post(
        "/api/v1/style/references",
        json={
            "title": "公众号范文",
            "source": "wechat",
            "platform": "wechat",
            "content": REFERENCE_TEXT,
        },
    )
    assert created.status_code == 200, created.text
    ref = created.json()
    ref_id = ref["id"]
    assert ref["features"]["emoji_count"] >= 1
    assert "我" in ref["features"]["self_reference"]

    analyzed = await client.post(f"/api/v1/style/references/{ref_id}/analyze")
    assert analyzed.status_code == 200, analyzed.text
    rules = analyzed.json()["rules"]
    assert rules
    assert {rule["status"] for rule in rules} == {"proposed"}
    rule_id = rules[0]["id"]

    approved = await client.post(f"/api/v1/style/rules/{rule_id}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    profile = (await client.get("/api/v1/style/profiles")).json()
    assert profile["priority"][0] == "fact_constraints"
    assert profile["effective_preview"]["learned_rules"]

    edited = await client.patch(
        f"/api/v1/style/rules/{rule_id}",
        json={"rule": "自称方式：用「笔者」", "rule_value": "笔者"},
    )
    assert edited.json()["manually_edited"] is True
    assert edited.json()["rule"] == "自称方式：用「笔者」"

    disabled = await client.post(f"/api/v1/style/rules/{rule_id}/disable")
    assert disabled.json()["status"] == "disabled"

    comparison = await client.post(
        f"/api/v1/style/references/{ref_id}/compare",
        json={"content": "这是一篇生成文章，句子更短，也没有 Emoji。"},
    )
    assert comparison.status_code == 200, comparison.text
    assert comparison.json()["differences"]
    assert comparison.json()["summary"]["total_text_dimensions"] > 0

    listed = (await client.get("/api/v1/style/references")).json()
    assert listed["total"] >= 1
    assert any(item["id"] == ref_id for item in listed["items"])

    deleted_rule = await client.delete(f"/api/v1/style/rules/{rule_id}")
    assert deleted_rule.json()["deleted"] is True
    deleted_ref = await client.delete(f"/api/v1/style/references/{ref_id}")
    assert deleted_ref.json()["deleted"] is True


async def test_prompt_studio_catalog_versions_diff_publish_rollback_and_render(client):
    catalog = (await client.get("/api/v1/prompts")).json()
    assert len(catalog["items"]) == 16
    first = catalog["items"][0]
    for field in (
        "key",
        "name",
        "stage_key",
        "stage_label",
        "source",
        "effective_version",
        "variables",
        "variable_definitions",
        "sample_variables",
        "content",
    ):
        assert field in first
    assert catalog["stages"]

    filtered = (
        await client.get("/api/v1/prompts", params={"stage": "article_drafting"})
    ).json()
    assert [item["key"] for item in filtered["items"]] == ["gen_article_drafting"]

    key = "gen_angle_planning"
    detail = (await client.get(f"/api/v1/prompts/{key}")).json()
    assert detail["stage_key"] == "angle_planning"
    rendered = (
        await client.post(f"/api/v1/prompts/{key}/render", json={"variables": detail["sample_variables"]})
    ).json()
    assert rendered["rendered"]
    assert rendered["missing_variables"] == []
    assert rendered["rendered"].startswith(f"[mediaflow-stage:{key}]")

    missing = (await client.post(f"/api/v1/prompts/{key}/render", json={"variables": {}})).json()
    assert missing["rendered"] is None
    assert "tone" in missing["missing_variables"]
    assert missing["error"]

    original = detail["content"]
    saved1 = await client.put(
        f"/api/v1/prompts/{key}",
        json={"content": "第一版 " + original, "note": "v1"},
    )
    assert saved1.status_code == 200, saved1.text
    assert saved1.json()["effective_version"] == "db:v1"
    saved2 = await client.put(
        f"/api/v1/prompts/{key}",
        json={"content": "第二版 " + original, "note": "v2"},
    )
    assert saved2.json()["effective_version"] == "db:v2"

    versions = (await client.get(f"/api/v1/prompts/{key}/versions")).json()
    labels = {item["version"] for item in versions["versions"]}
    assert {"file", "db:v1", "db:v2"} <= labels
    assert versions["effective_version"] == "db:v2"
    diff = (
        await client.get(
            f"/api/v1/prompts/{key}/diff",
            params={"from_version": "file", "to_version": "db:v2"},
        )
    ).json()
    assert diff["identical"] is False
    assert "第二版" in diff["diff"]

    rolled_back = await client.post(
        f"/api/v1/prompts/{key}/rollback", json={"version": "file"}
    )
    assert rolled_back.status_code == 200, rolled_back.text
    assert rolled_back.json()["effective_version"] == "db:v3"
    assert rolled_back.json()["content"].strip() == original.strip()

    published = await client.post(
        f"/api/v1/prompts/{key}/publish", json={"version": "db:v1"}
    )
    assert published.status_code == 200, published.text
    assert published.json()["effective_version"] == "db:v4"
    assert "第一版" in published.json()["content"]


async def test_prompt_studio_model_test_and_run_replay(client, scripted_provider):
    key = "gen_titles"
    detail = (await client.get(f"/api/v1/prompts/{key}")).json()
    tested = await client.post(
        f"/api/v1/prompts/{key}/test",
        json={
            "variables": detail["sample_variables"],
            "temperature": 0.2,
            "max_tokens": 512,
        },
    )
    assert tested.status_code == 200, tested.text
    result = tested.json()
    assert result["model_parameters"]["temperature"] == 0.2
    assert result["model_parameters"]["max_tokens"] == 512
    assert result["raw_output"]
    assert result["model"]
    assert result["latency_ms"] >= 0
    assert result["redacted"] is True
    runs = (await client.get("/api/v1/prompts/test-runs", params={"key": key})).json()
    assert runs["total"] >= 1
    assert runs["items"][0]["prompt_key"] == key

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
    replay = (await client.get(f"/api/v1/prompts/runs/{job['id']}")).json()
    assert replay["job_id"] == job["id"]
    assert replay["style"]["resolution"]
    draft_stage = next(s for s in replay["stages"] if s["stage_key"] == "article_drafting")
    assert draft_stage["calls"]
    call = draft_stage["calls"][0]
    for field in (
        "prompt_id",
        "prompt_version",
        "prompt_hash",
        "template_content",
        "rendered_prompt",
        "variables_snapshot",
        "missing_variables",
        "model",
        "model_parameters",
        "input_tokens",
        "output_tokens",
        "latency_ms",
        "raw_output",
    ):
        assert field in call
    assert call["prompt_id"] == "gen_article_drafting"
    assert call["rendered_prompt"].startswith("[mediaflow-stage:gen_article_drafting]")
    assert call["variables_snapshot"]["article_type_key"] == "project_recommendation"
    assert call["model_parameters"]["max_tokens"] == 8192


async def test_generation_job_records_effective_style_conflicts_and_prompt_trace(
    client, scripted_provider
):
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 600,
            "platform": "wechat",
            "article_type": "project_recommendation",
            "tone": "专业克制",
            "author_profile": {
                "enabled": True,
                "tone": "轻松",
                "emoji_usage": "每段都用大量 Emoji",
                "paragraph_habit": "短段落，每段 1-3 句",
            },
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    artifacts = job["artifacts"]
    assert artifacts["author_profile"]["emoji_usage"] == "每段都用大量 Emoji"
    assert artifacts["platform_profile"]["key"] == "wechat"
    resolution = artifacts["style_resolution"]
    assert resolution["priority"][0] == "fact_constraints"
    fields = {item["field"] for item in resolution["conflicts"]}
    assert "emoji_usage" in fields
    assert "tone" in fields
    assert job["style"]["resolution"]["conflicts"]
    draft_run = next(r for r in job["stage_runs"] if r["stage_key"] == "article_drafting")
    call = draft_run["trace"]["calls"][0]
    assert call["prompt_id"] == "gen_article_drafting"
    assert call["template_content"]
    assert call["variables_snapshot"]["tone"] == "专业克制"
    assert call["variables_snapshot"]["platform"] == "wechat"
    assert call["model_parameters"]["temperature"] == 0.4
    assert call["raw_output"]


def test_sensitive_values_are_redacted():
    text = "key sk-1234567890abcdef api_key=abcdef123456 Bearer abcdefghijklmnop"
    redacted = redact_text(text)
    assert "sk-1234567890abcdef" not in redacted
    assert "abcdef123456" not in redacted
    value = redact_value({"api_key": "secret-value", "nested": {"token": "abc", "ok": "keep"}})
    assert value["api_key"] == "***"
    assert value["nested"]["token"] == "***"
    assert value["nested"]["ok"] == "keep"


async def test_instruction_platform_conflict_learned_rules_and_fixed_brand(
    client, scripted_provider
):
    ref = (
        await client.post(
            "/api/v1/style/references",
            json={
                "title": "公众号范文",
                "source": "wechat",
                "platform": "wechat",
                "content": REFERENCE_TEXT,
            },
        )
    ).json()
    analyzed = (await client.post(f"/api/v1/style/references/{ref['id']}/analyze")).json()
    rule = next(item for item in analyzed["rules"] if item["field"] == "self_reference")
    await client.post(f"/api/v1/style/rules/{rule['id']}/approve")

    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 600,
            "platform": "wechat",
            "article_type": "project_recommendation",
            "custom_instruction": "不要小标题，写长段落",
            "author_profile": {
                "enabled": True,
                "fixed_opening": "这是固定开场句。",
                "fixed_ending": "这是固定结尾句。",
            },
        },
    )
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    resolution = job["artifacts"]["style_resolution"]
    fields = {item["field"] for item in resolution["conflicts"]}
    assert "heading_rule" in fields
    assert "paragraph_habit" in fields
    assert all(
        item["winner"] == "custom_instruction"
        for item in resolution["conflicts"]
        if item["field"] in {"heading_rule", "paragraph_habit"}
    )
    assert resolution["learned_rules"]
    draft_run = next(r for r in job["stage_runs"] if r["stage_key"] == "article_drafting")
    call = draft_run["trace"]["calls"][0]
    assert "自称方式" in call["variables_snapshot"]["learned_style_rules_text"]
    assert "heading_rule" in call["variables_snapshot"]["style_conflict_text"]
    content = job["final_article"]["content"]
    assert "这是固定开场句。" in content
    assert content.rstrip().endswith("这是固定结尾句。")


async def test_prompt_test_records_and_redacts_sensitive_values(client):
    key = "gen_titles"
    detail = (await client.get(f"/api/v1/prompts/{key}")).json()
    variables = dict(detail["sample_variables"])
    variables["instruction"] = "请按 api_key=sk-supersecret12345 调用"
    tested = await client.post(
        f"/api/v1/prompts/{key}/test",
        json={"variables": variables},
    )
    assert tested.status_code == 200, tested.text
    result = tested.json()
    assert "sk-supersecret12345" not in result["rendered_prompt"]
    assert "sk-supersecret12345" not in result["variables_snapshot"]["instruction"]
    assert result["variables_snapshot"]["instruction"] == "请按 api_key: *** 调用"
    assert result["redacted"] is True
    runs = (await client.get("/api/v1/prompts/test-runs", params={"key": key})).json()
    assert all("sk-supersecret12345" not in item["rendered_prompt"] for item in runs["items"])
    assert all(
        "sk-supersecret12345" not in str(item["variables_snapshot"]) for item in runs["items"]
    )
