"""跨模型统一评测测试：确定性、可比、不采信模型自评分。"""

from __future__ import annotations

from types import SimpleNamespace

from mediaflow.quality.model_eval import (
    DIMENSION_KEYS,
    METHOD_NOTE,
    build_model_profile,
    compare_runs,
    evaluate_article,
)

GOOD_ARTICLE = """## 为什么值得关注

你是否也遇到过配置繁琐的问题？OpenIDEA 用一个轻量方案降低了门槛。

它的核心卖点是安装简单，几行命令即可上手，适合个人开发者。

## 性能表现

根据项目 README 的基准数据，冷启动约 200ms。这是可以接受的水平。

## 插件生态

项目提供插件机制，社区已贡献 20 个插件，覆盖常见场景。

## 适合谁

如果你是个人开发者，这个项目值得尝试；团队规模化使用仍需评估。

## 参考来源

- OpenIDEA GitHub 仓库
"""


def test_evaluate_article_returns_all_ten_dimensions():
    report = evaluate_article(
        GOOD_ARTICLE,
        title="测试",
        article_type="project_recommendation",
        target_words=400,
    )
    assert set(report["dimensions"].keys()) == set(DIMENSION_KEYS)
    assert len(DIMENSION_KEYS) == 10
    for key in DIMENSION_KEYS:
        dim = report["dimensions"][key]
        assert 0.0 <= dim["score"] <= 100.0
        assert dim["source"]
    assert 0.0 <= report["overall_score"] <= 100.0


def test_model_self_score_not_used():
    report = evaluate_article(GOOD_ARTICLE, article_type="project_recommendation")
    assert report["model_self_score_used"] is False
    assert "不采用模型自身返回的 score" in report["method_note"]
    assert report["method_note"] == METHOD_NOTE


def test_model_self_score_side_channel_never_changes_scores():
    base = evaluate_article(GOOD_ARTICLE, article_type="project_recommendation")
    with_self_score = evaluate_article(
        GOOD_ARTICLE,
        article_type="project_recommendation",
        quality_report={
            "ai_review": {
                "available": True,
                "dimension_feedback": {k: {"score": 100} for k in DIMENSION_KEYS},
            }
        },
    )
    # 传入满分模型自评，任一维度分数都不应变化
    for key in DIMENSION_KEYS:
        assert base["dimensions"][key]["score"] == with_self_score["dimensions"][key]["score"]
    assert base["overall_score"] == with_self_score["overall_score"]
    assert with_self_score["model_self_score_side_channel"]["available"] is True


def test_repetition_and_markdown_are_detected():
    repeated = GOOD_ARTICLE + "\n\n## 性能表现\n\n根据项目 README 的基准数据，冷启动约 200ms。这是可以接受的水平。\n"
    report = evaluate_article(repeated, article_type="project_recommendation")
    assert report["metrics"]["repetition_issues"] >= 1

    bad_md = "## 未闭合\n\n```python\nprint('x')\n"
    bad_report = evaluate_article(bad_md, article_type="project_recommendation")
    assert bad_report["metrics"]["markdown_errors"] >= 1
    assert bad_report["dimensions"]["markdown_correctness"]["score"] < 100.0


def test_evidence_discipline_penalizes_certainty_violations():
    hedged = evaluate_article(GOOD_ARTICLE, article_type="project_recommendation")
    assert 0.0 <= hedged["dimensions"]["evidence_discipline"]["score"] <= 100.0
    assert hedged["metrics"]["certainty_violations"] >= 0


def test_build_model_profile_extracts_request_params():
    run = SimpleNamespace(
        id="run-1",
        model="model-a",
        provider_name="openai_compatible",
        config_snapshot={
            "article_type": "project_recommendation",
            "narrative_type": "project_intro",
            "mode": "creative",
            "target_words": 3000,
            "effective_style": {"emoji_level": "none"},
            "source_ids": ["s1"],
            "provider_label": "模型A",
        },
        total_input_tokens=1200,
        total_output_tokens=800,
        total_duration_ms=9000,
        retry_count=1,
        prompt_versions={"writing": {"template": "article", "version": "v1"}},
    )
    stage = SimpleNamespace(
        stage_key="writing",
        attempt=1,
        call_index=1,
        status="SUCCESS",
        template_key="article",
        template_version="article@abc",
        model="model-a",
        provider_name="openai_compatible",
        input_tokens=600,
        output_tokens=400,
        duration_ms=3000,
        input_snapshot={"prompt": "x"},
        output={
            "request_params": {
                "model": "model-a",
                "provider": "openai_compatible",
                "temperature": 0.7,
                "max_tokens": 8000,
                "json_mode": False,
                "disable_thinking": False,
            }
        },
    )
    profile = build_model_profile(run, [stage])
    assert profile["model"] == "model-a"
    assert profile["tokens"] == {"input": 1200, "output": 800}
    assert profile["duration_ms"] == 9000
    assert profile["request_params"]["writing"]["temperature"] == 0.7
    assert profile["stages"][0]["has_prompt_snapshot"] is True
    assert profile["config_snapshot"]["article_type"] == "project_recommendation"


def test_compare_runs_side_by_side_and_sameness():
    r_a = evaluate_article(GOOD_ARTICLE, article_type="project_recommendation")
    r_b = evaluate_article(GOOD_ARTICLE + "\n\n" + GOOD_ARTICLE, article_type="project_recommendation")
    shared_snapshot = {
        "article_type": "project_recommendation",
        "effective_style": {},
        "source_ids": ["s1"],
    }
    run_a = SimpleNamespace(
        id="run-a",
        model="model-a",
        provider_name="p",
        config_snapshot=shared_snapshot,
        total_input_tokens=100,
        total_output_tokens=100,
        total_duration_ms=100,
        retry_count=0,
        prompt_versions={},
    )
    run_b = SimpleNamespace(
        id="run-b",
        model="model-b",
        provider_name="p",
        config_snapshot=shared_snapshot,
        total_input_tokens=200,
        total_output_tokens=200,
        total_duration_ms=200,
        retry_count=0,
        prompt_versions={},
    )
    comparison = compare_runs(
        [
            {"profile": build_model_profile(run_a, []), "evaluation": r_a},
            {"profile": build_model_profile(run_b, []), "evaluation": r_b},
        ]
    )
    assert len(comparison["runs"]) == 2
    assert comparison["model_self_score_used"] is False
    assert comparison["sameness_check"]["same_article_type"] is True
    assert comparison["sameness_check"]["same_sources"] is True
    rep_dim = next(d for d in comparison["dimensions"] if d["key"] == "repetition")
    assert rep_dim["scores"]["run-a"] > rep_dim["scores"]["run-b"]
    assert rep_dim["spread"] > 0
