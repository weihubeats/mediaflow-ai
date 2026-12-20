"""文章类型专属质量审查回归测试。

同一素材分别以 project_recommendation / deep_analysis 审查时：
- 审查清单、Claim 策略、Prompt 与确定性编辑质量检查使用不同标准；
- 项目推荐不因缺少源码路径、调用链、Benchmark 或大量 Claim/Evidence ID 被判质量差；
- 深度分析继续要求源码证据、技术推理、性能口径与事实/推断区分；
- 类型不匹配会指出 article_type_mismatch，并允许重新组织章节；
- 未知/旧文章类型保持通用审查行为。
"""

from __future__ import annotations

from mediaflow.pipeline.article_types import (
    article_type_content_checks,
    quality_claim_policy_for,
    quality_review_profile_for,
    render_quality_review_guidance,
    review_checklist_for,
)
from mediaflow.pipeline.claims import build_claim_report
from mediaflow.pipeline.editorial_quality import build_editorial_quality_review
from tests.test_pipeline import _wait_run_status

PROJECT_ARTICLE = """## 它解决什么问题

你有没有这种时刻：资料明明存过，却在文档、截图和录音里翻半天找不到？

OpenIDEA 是一个开源的多模态知识库，面向个人知识管理用户，把散落的资料整理成可搜索的知识库。

## 两个真亮点

第一个亮点是多模态搜索：文档、图片、音频能放进同一个搜索入口。适合资料形态比较杂的人。

第二个亮点是块级引用和双向链接，让散落的笔记之间能互相引用。

## 装起来贵不贵

按 README 的安装说明，Python 3.11+ 环境执行 `pip install openidea`，再运行 `openidea serve` 即可启动本地服务。

需要保留一个限定：README 没有给出索引就绪时间，首次构建索引要等多久取决于资料规模。

## 谁适合试

个人整理多模态资料的用户值得试；现在就需要团队实时协作的读者先等等，因为当前主要支持本地单机部署，协作版还在规划中。
"""

DEEP_ARTICLE = """## 实现

源码 `src/index/engine.py` 的 `IndexEngine.rebuild` 通过 `scan_assets` 调用链把文档、图片和音频
写入统一索引；`src/search/retriever.py` 再按块 ID 合并结果。

## 性能

在热缓存条件下、相同 10 万条笔记样本下，窗口启动耗时 0.9 秒，对照 IntelliJ IDEA 为 3.1 秒；
README 没有给出索引就绪时间，不能把开窗时间当成可检索时间。

## 代价与边界

多模态索引会占用更多磁盘空间。综上，这套实现适合本地单机个人资料检索，不适合当前就要团队协作的场景。
"""


def test_project_and_deep_review_checklists_are_type_specific():
    project = review_checklist_for("project_recommendation")
    deep = review_checklist_for("deep_analysis")
    project_text = " ".join(project)
    deep_text = " ".join(deep)

    for phrase in (
        "项目定位", "核心卖点", "读者实际", "事实错误", "夸大宣传",
        "使用方式", "适用人群", "公众号阅读感", "重复", "作者风格",
    ):
        assert phrase in project_text, phrase
    assert "源码路径" not in project_text
    assert "调用链" not in project_text
    assert "Benchmark" not in project_text

    for phrase in (
        "关键结论", "源码路径", "调用链", "技术推理", "性能/测试数据",
        "事实与推断", "源码堆砌", "逻辑漏洞",
    ):
        assert phrase in deep_text, phrase

    project_policy = quality_claim_policy_for("project_recommendation")
    deep_policy = quality_claim_policy_for("deep_analysis")
    assert project_policy["mode"] == "brief"
    assert project_policy["max_claims"] <= 6
    assert project_policy["requires_source_paths"] is False
    assert project_policy["requires_benchmark"] is False
    assert deep_policy["mode"] == "strict"
    assert deep_policy["max_claims"] >= 10
    assert deep_policy["requires_source_paths"] is True
    assert deep_policy["requires_benchmark"] is True

    project_guidance = render_quality_review_guidance("project_recommendation")
    deep_guidance = render_quality_review_guidance("deep_analysis")
    assert "不要要求补充源码路径" in project_guidance
    assert "不得为了口语化删除必要事实限定" in project_guidance
    assert "article_type_mismatch" in project_guidance
    assert "重新组织章节" in project_guidance
    assert "最多 0-6" in project_guidance
    assert "技术推理是否完整" in deep_guidance
    assert "性能/测试数据是否可比" in deep_guidance
    assert "不得因口语化删除" in deep_guidance
    assert "重新组织章节" in deep_guidance


def test_project_article_is_not_penalized_for_missing_source_paths():
    checks = article_type_content_checks(PROJECT_ARTICLE, "project_recommendation")
    assert checks["article_type"] == "project_recommendation"
    assert checks["ok"] is True, checks["warnings"]
    assert checks["mismatch"] is False
    assert checks["metrics"]["source_path_mentions"] == 0

    report = build_editorial_quality_review(PROJECT_ARTICLE, article_type="project_recommendation")
    assert report["article_type"]["mismatch"] is False
    assert report["ok"] is True, report["must_fix_paragraphs"]
    assert not any(
        item.get("dimension") == "article_type" and "源码" in item.get("message", "")
        for item in report["issues"]
    )


def test_project_article_written_like_deep_analysis_is_flagged_for_restructure():
    deep_like = """## 实现细节

`src/core/engine.py`、`src/core/index.py`、`src/core/store.py` 三个模块通过函数调用链初始化，
README 没有说明内部实现，但 benchmark 显示启动速度提升 3 倍。

## 性能归因

我们根据模块拆分推断并行初始化带来了性能提升，并给出采样方法和基准测试口径。
"""
    checks = article_type_content_checks(deep_like, "project_recommendation")
    assert checks["ok"] is False
    assert checks["mismatch"] is True
    assert any(gap["kind"] == "type_mismatch" for gap in checks["fit_gaps"])

    report = build_editorial_quality_review(deep_like, article_type="project_recommendation")
    mismatch = [
        item for item in report["must_fix_paragraphs"]
        if item.get("issue_type") == "article_type_mismatch"
    ]
    assert mismatch
    assert mismatch[0]["action"] == "restructure"
    assert "重新组织" in mismatch[0]["suggestion"]
    assert report["ok"] is False


def test_project_exaggeration_is_flagged_but_author_judgment_is_allowed():
    exaggerated = PROJECT_ARTICLE + "\n\n这是最强神器，100% 解决所有资料问题，彻底解决效率焦虑。\n"
    checks = article_type_content_checks(exaggerated, "project_recommendation")
    assert any(gap["kind"] == "exaggeration" for gap in checks["fit_gaps"])
    report = build_editorial_quality_review(exaggerated, article_type="project_recommendation")
    assert any(
        item.get("issue_type") == "article_type_exaggeration"
        and item.get("action") == "hedge"
        for item in report["must_fix_paragraphs"]
    )

    judgment = "### 谁适合\n\n所以个人整理资料的用户值得试，团队协作需求先等等。\n"
    report = build_editorial_quality_review(judgment, article_type="project_recommendation")
    counts = report["argumentation"]["metrics"]
    assert counts["insufficient_evidence"] == 0
    assert counts["unsupported_causality"] == 0
    assert counts["correlation_as_causation"] == 0


def test_deep_article_requires_source_evidence_measurement_context_and_rigor():
    missing_source = """## 性能

项目启动速度提升 42%，内存降低 30%。因为换了一种方案，所以性能更好。

## 结论

因此这个项目一定比同类工具更强。
"""
    checks = article_type_content_checks(missing_source, "deep_analysis")
    kinds = {gap["kind"] for gap in checks["fit_gaps"]}
    assert "missing_source_evidence" in kinds
    assert "missing_technical_reasoning" in kinds
    assert "missing_measurement_context" in kinds
    assert checks["mismatch"] is False

    report = build_editorial_quality_review(missing_source, article_type="deep_analysis")
    issue_types = {item.get("issue_type") for item in report["must_fix_paragraphs"]}
    assert "article_type_missing_source_evidence" in issue_types
    assert "article_type_missing_measurement_context" in issue_types
    assert report["argumentation"]["metrics"]["speculation_as_fact"] >= 1

    colloquial = """## 性能

说白了，这玩意儿真香，咱们别急，神器吊打同类，翻半天也值得，碾压一切。

## 实现

源码 `src/core.py` 里实现了索引，性能提升 30%。
"""
    colloquial_checks = article_type_content_checks(colloquial, "deep_analysis")
    assert any(gap["kind"] == "technical_rigor_loss" for gap in colloquial_checks["fit_gaps"])
    assert colloquial_checks["mismatch"] is True
    colloquial_report = build_editorial_quality_review(colloquial, article_type="deep_analysis")
    assert any(
        item.get("issue_type") == "article_type_mismatch"
        and item.get("action") == "restructure"
        for item in colloquial_report["must_fix_paragraphs"]
    )

    valid = article_type_content_checks(DEEP_ARTICLE, "deep_analysis")
    assert valid["ok"] is True, valid["warnings"]
    assert valid["mismatch"] is False


def test_new_deep_analysis_checks_catch_source_stacking():
    stacked = "## 实现\n\n" + "\n".join(
        f"`src/module_{i}/handler.py` 中实现了 `Handler{i}.run`。" for i in range(1, 12)
    )
    checks = article_type_content_checks(stacked, "deep_analysis")
    assert any(gap["kind"] == "source_stacking" for gap in checks["fit_gaps"])
    report = build_editorial_quality_review(stacked, article_type="deep_analysis")
    assert any(
        item.get("issue_type") == "article_type_source_stacking"
        for item in report["must_fix_paragraphs"]
    )


def test_unknown_and_legacy_types_keep_generic_review_behavior():
    legacy = build_editorial_quality_review(
        "### 实现\n\nLRUCache 使用 OrderedDict 保存缓存项，容量满时淘汰最旧项。\n"
    )
    assert legacy["article_type"]["key"] == ""
    assert legacy["article_type"]["fit_gaps"] == []
    assert not any(item.get("dimension") == "article_type" for item in legacy["issues"])

    unknown_profile = quality_review_profile_for("unknown_legacy_type")
    assert unknown_profile["key"] == "unknown_legacy_type"
    assert unknown_profile["claim_policy"] == "standard"
    assert unknown_profile["review_checklist"] == []

    # 旧别名仍解析到深度分析，继续使用严格清单
    assert quality_review_profile_for("deep_review")["key"] == "deep_analysis"
    assert quality_review_profile_for("deep_review")["claim_policy"] == "strict"


async def test_same_material_project_and_deep_runs_use_different_quality_standards(
    client, scripted_provider
):
    material = (
        "OpenIDEA 是一个开源多模态知识库，支持文本、图片、音频搜索，"
        "安装后运行 openidea serve 启动本地服务。README 给出的窗口启动耗时是 0.9 秒，"
        "未给出索引就绪时间，首次索引取决于资料规模。适合个人整理资料，暂不支持团队协作。"
    )
    run_ids: dict[str, str] = {}
    for article_type in ("project_recommendation", "deep_analysis"):
        resp = await client.post(
            "/api/v1/pipeline/runs",
            json={
                "mode": "creative",
                "manual_text": material,
                "manual_title": "OpenIDEA",
                "article_type": article_type,
                "target_words": 1500,
            },
        )
        assert resp.status_code == 200, resp.text
        run_id = resp.json()["run"]["id"]
        run = await _wait_run_status(client, run_id, timeout=30.0)
        assert run["status"] == "SUCCESS", run.get("error_message")
        run_ids[article_type] = run_id

    # 两次运行的 quality_review Prompt 均包含各自类型专属标准
    project_prompts = [
        p for p in scripted_provider.prompts.get("quality_review", [])
        if "【文章类型】技术项目推荐（project_recommendation）" in p
    ]
    deep_prompts = [
        p for p in scripted_provider.prompts.get("quality_review", [])
        if "【文章类型】技术深度分析（deep_analysis）" in p
    ]
    assert project_prompts and deep_prompts
    project_prompt = project_prompts[0]
    deep_prompt = deep_prompts[0]
    assert "【本文章类型的质量审查清单】" in project_prompt
    assert "项目定位是否清楚" in project_prompt
    assert "不要要求补充源码路径" in project_prompt
    assert "最多 6 条" in project_prompt
    assert "不要求每个卖点建 Claim" in project_prompt
    assert "source_paths" not in project_prompt
    assert "技术推理是否完整" not in project_prompt

    assert "【本文章类型的质量审查清单】" in deep_prompt
    assert "技术推理是否完整" in deep_prompt
    assert "源码堆砌" in deep_prompt
    assert "source_paths" in deep_prompt
    assert "最多 15 条" in deep_prompt
    assert "不要要求补充源码路径" not in deep_prompt

    project_run = (await client.get(f"/api/v1/pipeline/runs/{run_ids['project_recommendation']}")).json()
    deep_run = (await client.get(f"/api/v1/pipeline/runs/{run_ids['deep_analysis']}")).json()
    project_review = project_run["stage_outputs"]["quality_review"]
    deep_review = deep_run["stage_outputs"]["quality_review"]
    assert project_review["article_type_review"]["claim_policy"]["mode"] == "brief"
    assert deep_review["article_type_review"]["claim_policy"]["mode"] == "strict"
    assert project_review["article_type_review"]["profile"]["max_claims"] == 6
    assert deep_review["article_type_review"]["profile"]["max_claims"] == 15

    # 编辑质量报告也随类型改变：项目推荐不要求源码路径，深度分析要求源码/测量口径
    project_final = project_run["stage_outputs"]["final_validation"]
    deep_final = deep_run["stage_outputs"]["final_validation"]
    project_type = project_final["checks"]["article_type"]["content_checks"]
    deep_type = deep_final["checks"]["article_type"]["content_checks"]
    assert project_type["article_type"] == "project_recommendation"
    assert deep_type["article_type"] == "deep_analysis"
    assert project_type["metrics"]["source_path_mentions"] == 0


def test_source_claim_stays_source_claim_and_planning_limit_is_not_false_conflict():
    fact = {
        "fact_id": "fact-1",
        "fact_text": "当前主要支持本地单机部署，团队协作版还在规划中",
        "fact_type": "feature",
        "verification_status": "VERIFIED",
        "evidence_type": "README",
        "source_excerpt": "当前主要支持本地单机部署，团队协作版还在规划中",
        "source_file_path": "README.md",
        "source_line_start": 1,
        "source_line_end": 1,
    }
    claim = {
        "claim_id": "claim-planning",
        "claim_text": "当前主要支持本地单机部署，团队协作版还在规划中",
        "claim_type": "SOURCE_CLAIM",
        "evidence_ids": ["fact-1"],
        "excerpt": "当前主要支持本地单机部署，团队协作版还在规划中",
    }
    report = build_claim_report(content=claim["claim_text"], raw_claims=[claim], facts=[fact])
    verified = report["claims"][0]
    assert verified["claim_type"] == "SOURCE_CLAIM"
    assert verified["verification_status"] == "PARTIALLY_VERIFIED"
    assert report["conflicts"] == []
    assert report["certainty_violations"] == []


def test_project_numbers_without_source_or_condition_are_flagged():
    article = "## 性能\n\n它启动只要 0.9 秒，速度提升 3 倍，适合所有人马上安装。\n"
    checks = article_type_content_checks(article, "project_recommendation")
    assert any(gap["kind"] == "missing_fact_qualifiers" for gap in checks["fit_gaps"])
    report = build_editorial_quality_review(article, article_type="project_recommendation")
    assert any(
        item.get("issue_type") == "article_type_missing_fact_qualifiers"
        and "事实限定" in item.get("suggestion", "")
        for item in report["must_fix_paragraphs"]
    )
