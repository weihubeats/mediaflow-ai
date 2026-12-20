# ruff: noqa: E501
"""项目推荐最终编辑质量回归（OpenIDEA 本次文章 vs 上一版文章）。

覆盖：
- 开头：真实痛点、尽早定位、一个证据充分的数据、不堆功能；
- 章节职责：性能=性能+测试口径，插件=能力+生态，结尾=采用判断；
- 压缩：重复结论/无信息量过渡/重复推荐判断可定位，且不删除唯一事实与必要限定；
- 作者风格：短段落、自然口语、适量比喻/反问/Emoji、明确个人判断；
- 标题具体、结尾给出采用判断；
- 确定性回归对比章节重复率、信息增量、事实保留、阅读流畅度与作者风格，
  不只依赖模型自评分；并复用既有 Editorial Quality Review，不另起检测系统。
"""

from __future__ import annotations

import json

from mediaflow.pipeline.article_types import (
    PROJECT_EDITORIAL_GUIDANCE,
    render_project_editorial_guidance,
    render_quality_review_guidance,
)
from mediaflow.pipeline.deai_guard import validate_polished_facts
from mediaflow.pipeline.editorial_quality import build_editorial_quality_review
from mediaflow.pipeline.style_polish_policy import (
    apply_style_structure_plan,
    render_style_polish_guidance,
)

OPENIDEA_CURRENT_TITLE = "OpenIDEA 值得试吗？先看 80ms 延迟的测试条件"

OPENIDEA_CURRENT_ARTICLE = """## 资料散在三个工具里，找一份文件要切半天？

你有没有这种时刻：文档在一个工具、截图在聊天记录、会议录音又在另一个盘里，想找一份资料得来回切换？

OpenIDEA 是一个面向团队的开源多模态知识库，想解决的就是资料散落、搜索要来回切换的问题。按项目 README，它的查询延迟低于 80ms，但这是特定测试集下的结果。

## 一个搜索框，把文本、图片和音频放一起找

它支持同时搜索文本、图片与音频，资料类型混杂的团队不用再为不同格式维护几套入口。这里先看“找得到”这件事，插件和部署门槛放到后面说。

就像把几个抽屉里的资料收进同一个索引柜，省掉的是来回翻找的时间。

## 80ms 很快，但先把测试条件看清楚

前面提到的 80ms，放到测试口径里看：它来自 100 个节点的测试集，只描述该规模下的表现。真实团队资料量上来后，还要核对查询类型、并发和索引更新频率。

系统由采集层、索引层与服务层组成，资料规模扩大时，索引层的构建与更新会先成为瓶颈。我的判断是，把 80ms 当成通用承诺会踩坑，先按自己的资料规模做小范围验证更稳。

## 插件 API 能用，但生态还在早期

插件 API 是 OpenIDEA 的扩展入口，适合愿意自己写一点胶水代码、把检索接进现有流程的团队。🙂

不过 README 没有给出成熟的插件市场或大量现成示例，生态是否跟得上，要看后续维护和第三方插件数量。想开箱即用的人，先把预期放低一点。

## 谁适合先把 OpenIDEA 用起来

我的判断是：资料类型混杂、愿意自己核对索引成本的团队，值得先小范围试；只需要纯文本笔记、现在就要成熟插件生态的团队，先等等。

下一步别急着全量迁移，先拿自己最常用的一批资料跑一轮，核对查询类型、索引更新频率和团队协作需求，再决定要不要扩大使用。
"""

OPENIDEA_PREVIOUS_TITLE = "OpenIDEA 神器：一文读懂开源知识库"

# 模拟上一版：开头堆功能、性能与插件混写、结论和 80ms 反复出现、结尾没有采用判断。
OPENIDEA_PREVIOUS_ARTICLE = """## 先看性能

首先，OpenIDEA 是一款功能强大的开源多模态知识库神器，支持多模态检索、插件 API 和三层架构，查询延迟低于 80ms，非常亮眼。插件 API 也有扩展能力，但生态还不成熟，很多人第一次看到这些参数就会被吸引，却没有认真看它的适用边界。

## 性能分析

首先，OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms。换句话说。因此 OpenIDEA 的性能结论必须结合测试条件判断。因此它的性能承诺在开源项目中并不多见，插件 API 的生态限制也不容忽视，读者如果只看这一个数字就决定采用，很容易忽略资料规模、并发条件和索引维护成本。

## 插件生态

首先，插件 API 支持扩展，但生态还不成熟，这是限制。插件能力看起来是一个亮点，不过现成插件、文档示例和第三方维护者数量都需要读者自己判断，不能只看接口是否存在。

## 总结

综上所述，OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，插件 API 生态还不成熟，大家按需选择。因此 OpenIDEA 的性能结论必须结合测试条件判断。性能数字和插件生态是这篇文章反复提到的两个点，读者需要结合自己的资料规模、团队协作需求与部署条件综合判断，不要只被开头的数据吸引。
"""

OPENIDEA_REGRESSION_FACTS = [
    {
        "fact_id": "fact-1",
        "fact_text": "在 100 个节点的测试集上，查询延迟低于 80ms",
        "fact_type": "numeric",
    },
    {
        "fact_id": "fact-2",
        "fact_text": "多模态检索：同时搜索文本、图片与音频",
        "fact_type": "claim",
    },
    {
        "fact_id": "fact-3",
        "fact_text": "系统由采集层、索引层与服务层组成",
        "fact_type": "claim",
    },
]


def _review(article: str, title: str, **kwargs) -> dict:
    return build_editorial_quality_review(
        article,
        title=title,
        facts=OPENIDEA_REGRESSION_FACTS,
        article_type="project_recommendation",
        **kwargs,
    )


def test_current_openidea_article_passes_project_editorial_checks():
    report = _review(OPENIDEA_CURRENT_ARTICLE, OPENIDEA_CURRENT_TITLE)
    project = report["project_editorial"]
    assert project["applicable"] is True
    assert project["ok"] is True, project["issues"]
    assert project["issues"] == []
    assert report["ok"] is True, report["must_fix_paragraphs"]

    opening = project["opening"]
    assert opening["pain_point_present"] is True
    assert opening["positioning_early"] is True
    assert opening["data_point_count"] == 1
    assert opening["data_points"] == ["80ms"]
    assert opening["data_qualified"] is True
    assert opening["feature_dump"] is False

    roles = {item["title"]: item["role"] for item in project["sections"]}
    assert roles["资料散在三个工具里，找一份文件要切半天？"] == "opening"
    assert roles["80ms 很快，但先把测试条件看清楚"] == "performance"
    assert roles["插件 API 能用，但生态还在早期"] == "plugin"
    assert roles["谁适合先把 OpenIDEA 用起来"] == "boundary"
    assert project["ending"]["adoption_judgment_present"] is True
    assert project["ending"]["action_or_boundary_present"] is True
    assert project["title"]["specific"] is True
    assert project["title"]["generic_markers"] == []
    assert project["fact_retention"]["ratio"] == 1.0
    assert project["style"]["question_count"] >= 1
    assert project["style"]["metaphor_count"] >= 1
    assert project["style"]["emoji_count"] >= 1
    assert project["style"]["explicit_judgment_count"] >= 1
    assert project["style"]["marketing_terms"] == []
    assert project["style"]["short_paragraph_ratio"] >= 0.6


def test_previous_openidea_article_flags_opening_role_compression_and_ending_issues():
    report = _review(OPENIDEA_PREVIOUS_ARTICLE, OPENIDEA_PREVIOUS_TITLE)
    project = report["project_editorial"]
    issue_types = {item["issue_type"] for item in project["issues"]}
    assert project["applicable"] is True
    assert project["ok"] is False
    assert "project_title_generic" in issue_types
    assert "project_opening_pain_missing" in issue_types
    assert "project_opening_feature_dump" in issue_types
    assert "project_opening_data_unqualified" in issue_types
    assert "project_performance_condition_missing" in issue_types
    assert "project_section_role_mixed" in issue_types
    assert "project_section_responsibility_duplicate" in issue_types
    assert "project_ending_adoption_gap" in issue_types
    assert "project_author_judgment_missing" in issue_types

    # 压缩问题复用既有重复检测，不新增平行检测系统
    assert report["chapter_repetition_degree"] > 0
    assert any(
        item["issue_type"] in ("repeated_conclusion", "meaningless_repetition")
        for item in report["must_fix_paragraphs"]
    )
    assert project["compression"]["repeated_conclusions"] >= 1
    assert project["opening"]["feature_dump"] is True
    assert project["opening"]["data_point_count"] == 1
    assert project["opening"]["data_qualified"] is False


def test_regression_metrics_compare_current_and_previous_without_model_self_score():
    current = _review(OPENIDEA_CURRENT_ARTICLE, OPENIDEA_CURRENT_TITLE)
    previous = _review(OPENIDEA_PREVIOUS_ARTICLE, OPENIDEA_PREVIOUS_TITLE)

    # 章节重复率、信息增量：本次文章应优于旧版（确定性计算，不使用模型自评分）
    assert current["chapter_repetition_degree"] < previous["chapter_repetition_degree"]
    assert current["information_increment_score"] > previous["information_increment_score"]
    assert current["ai_template_expressions"]["score"] > previous["ai_template_expressions"]["score"]
    assert current["overall_score"] > previous["overall_score"]

    # 事实保留：本次文章完整保留三条核心事实，旧版至少缺一条；不以压缩换事实
    current_retention = current["project_editorial"]["fact_retention"]
    previous_retention = previous["project_editorial"]["fact_retention"]
    assert current_retention["ratio"] == 1.0
    assert current_retention["ratio"] >= previous_retention["ratio"]
    assert current_retention["facts_present"] == len(OPENIDEA_REGRESSION_FACTS)
    assert previous_retention["facts_present"] < len(OPENIDEA_REGRESSION_FACTS)
    # 必要限定（README/测试集/节点/索引成本）未被压缩掉
    for marker in ("readme", "测试集", "节点", "索引"):
        assert marker in current_retention["qualifier_markers"]

    # 阅读流畅度：短段落更多、单段更短、模板问题更少
    current_style = current["project_editorial"]["style"]
    previous_style = previous["project_editorial"]["style"]
    assert current_style["short_paragraph_ratio"] > previous_style["short_paragraph_ratio"]
    assert current_style["avg_paragraph_chars"] < previous_style["avg_paragraph_chars"]
    assert current["project_editorial"]["compression"]["empty_transitions"] <= 1

    # 作者风格：口语/反问/比喻/Emoji/明确判断保留，但不变成营销软文
    assert current_style["question_count"] > previous_style["question_count"]
    assert current_style["metaphor_count"] > previous_style["metaphor_count"]
    assert current_style["emoji_count"] > previous_style["emoji_count"]
    assert current_style["explicit_judgment_count"] > previous_style["explicit_judgment_count"]
    assert current_style["marketing_term_count"] == 0
    assert previous_style["marketing_term_count"] > 0
    assert current_style["natural_voice_present"] is True


def test_project_guidance_reaches_prompts_without_changing_other_types():
    assert "真实痛点" in PROJECT_EDITORIAL_GUIDANCE
    assert "测试口径" in PROJECT_EDITORIAL_GUIDANCE
    assert "插件能力与生态" in PROJECT_EDITORIAL_GUIDANCE
    assert "唯一承载事实" in PROJECT_EDITORIAL_GUIDANCE
    assert "营销软文" in PROJECT_EDITORIAL_GUIDANCE
    assert render_project_editorial_guidance("project_recommendation") == PROJECT_EDITORIAL_GUIDANCE
    assert render_project_editorial_guidance("deep_analysis") == ""
    assert render_project_editorial_guidance("") == ""

    quality_guidance = render_quality_review_guidance("project_recommendation")
    for phrase in ("真实痛点", "测试口径", "插件能力与生态", "唯一承载事实", "营销软文"):
        assert phrase in quality_guidance
    polish_guidance = render_style_polish_guidance("project_recommendation")
    for phrase in ("真实痛点", "测试口径", "插件能力与生态", "唯一承载事实", "营销软文"):
        assert phrase in polish_guidance


def test_structure_plan_and_fact_guard_preserve_unique_fact_paragraph():
    article = (
        "## 没有事实的段落\n\n这一节只是空泛的过渡说明，没有读者价值。\n\n"
        "## 部署边界\n\n它当前主要支持本地单机部署，团队协作版还在规划中。\n"
    )
    facts = [
        {
            "fact_id": "fact-local",
            "fact_text": "当前主要支持本地单机部署，团队协作版还在规划中",
            "evidence_type": "README",
            "verification_status": "PARTIALLY_VERIFIED",
        }
    ]
    result = apply_style_structure_plan(
        article,
        {
            "sections": [
                {"index": 1, "action": "keep"},
                {"index": 2, "action": "delete", "reason": "尝试删除"},
            ],
            "order": [1],
        },
        facts=facts,
    )
    assert "## 部署边界" in result["content"]
    assert result["changes"]["deleted_sections"] == []
    assert any("唯一承载事实" in warning for warning in result["warnings"])

    revised = (
        "## 没有事实的段落\n\n这一节只是空泛的过渡说明，没有读者价值。\n\n"
        "## 部署边界\n\n部署方式以本地为主。\n"
    )
    report = validate_polished_facts(
        article, revised, facts, article_type="project_recommendation"
    )
    assert report["blocked"] is True
    assert any("唯一承载事实" in item for item in report["failures"])
    assert report["verified_facts"]["source_claims_missing"]


async def test_pipeline_injects_project_guidance_and_exposes_project_editorial(
    client, scripted_provider
):
    """管线集成：项目指导进入 style_polish/quality_review/quality_revise 并输出结构化报告。"""

    def writing_hook(prompt: str) -> str:
        if "认识这个工具" in prompt:
            return (
                "### 认识这个工具\n\n"
                "你有没有这种时刻：文档在一个工具、截图在聊天记录，想找一份资料得来回切换？\n\n"
                "OpenIDEA 是一个面向团队的开源多模态知识库。按项目 README，"
                "它的查询延迟低于 80ms，但这是特定测试集下的结果。\n"
            )
        if "核心设计" in prompt:
            return (
                "### 核心设计\n\n"
                "它支持同时搜索文本、图片与音频。插件 API 是扩展入口，"
                "但 README 没有给出成熟插件市场，生态还在早期。\n"
            )
        if "上手实践" in prompt:
            return (
                "### 上手实践\n\n"
                "前面提到的 80ms 来自 100 个节点的测试集，只描述该规模下的表现。"
                "系统由采集层、索引层与服务层组成，资料规模上来后要核对索引更新频率。\n"
            )
        return (
            "### 适合谁用\n\n"
            "我的判断是：资料类型混杂、愿意自己核对索引成本的团队，值得先小范围试；"
            "只需要纯文本笔记、现在就要成熟插件生态的团队，先等等。"
            "下一步先拿自己最常用的一批资料跑一轮，核对查询类型与协作需求。\n"
        )

    def review_hook(prompt: str) -> str:
        return json.dumps({"score": 8.0, "issues": [], "suggestions": []}, ensure_ascii=False)

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        return json.dumps(
            {
                "summary": "按项目推荐编辑质量修订",
                "revised_content": content,
                "applied_issue_ids": [],
                "changes": [],
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["writing"] = writing_hook
    scripted_provider.hooks["quality_review"] = review_hook
    scripted_provider.hooks["quality_revise"] = revise_hook
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": (
                "OpenIDEA 是一个面向团队的开源多模态知识库，支持文本、图片和音频检索；"
                "在 100 个节点的测试集上查询延迟低于 80ms；插件生态还在早期。"
            ),
            "manual_title": "OpenIDEA 值得试吗？先看 80ms 的测试条件",
            "target_words": 1500,
        },
    )
    assert resp.status_code == 200, resp.text
    from tests.test_pipeline import _wait_run_status

    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    stage = run["stage_outputs"]["editorial_quality_review"]
    assert stage["project_editorial"]["applicable"] is True
    assert stage["project_editorial"]["opening"]["data_point_count"] == 1

    polish_prompt = "\n".join(scripted_provider.prompts.get("style_polish") or [])
    review_prompt = "\n".join(scripted_provider.prompts.get("quality_review") or [])
    revise_prompt = "\n".join(scripted_provider.prompts.get("quality_revise") or [])
    for prompt in (polish_prompt, review_prompt, revise_prompt):
        assert "项目推荐最终编辑质量标准" in prompt
        assert "唯一承载事实" in prompt
        assert "插件能力与生态" in prompt
    # 质量修订还能看到确定性项目编辑报告，而不是只依赖模型评审意见
    assert "项目推荐编辑质量检测" in revise_prompt
    assert '"opening"' in revise_prompt
    assert '"ending"' in revise_prompt

    final = run["stage_outputs"]["final_validation"]
    assert final["project_editorial"]["applicable"] is True
    assert final["checks"]["editorial_quality"]["project_editorial"]["applicable"] is True
    assert "style_metrics" in final["author_voice"]
    assert final["author_voice"]["style_metrics"]["paragraph_count"] >= 1
