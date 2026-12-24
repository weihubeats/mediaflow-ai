"""字数策略：默认自由写作，只在明确启用时做柔性/平台约束（全离线）。"""

from __future__ import annotations

from mediaflow.generation.schemas import TaskConfig
from mediaflow.generation.word_policy import (
    FREE,
    PLATFORM_LIMIT,
    RANGE,
    TARGET,
    WordPolicy,
    resolve_word_policy,
)
from mediaflow.quality.deterministic import analyze_structure_quality


def _content(words: int, *, sections: int = 3) -> str:
    """生成约 words 字的中文正文（每章均匀分布）。"""
    per_section = max(1, words // max(1, sections) - 6)
    block = "这是一段用于测试字数策略的正文内容，讨论项目定位、技术实现与适用边界。"
    body = []
    for index in range(1, sections + 1):
        filler = (block * (per_section // len(block) + 1))[:per_section]
        body.append(f"## 章节{index}\n\n{filler}")
    return "\n\n".join(body)


def test_default_config_is_free_mode():
    config = TaskConfig(target_words=1500)
    policy = resolve_word_policy(config)
    assert policy.mode == FREE
    assert policy.enforced is False
    assert policy.section_budget(500) == 0
    # 自由模式不向 Prompt 传递任何数字
    assert not any(char.isdigit() for char in policy.guidance())
    assert "不限字数" in policy.guidance()
    assert "不设固定字数" in policy.section_guidance(0)


def test_explicit_target_mode_uses_target_words():
    config = TaskConfig(target_words=1500, word_mode="target")
    policy = resolve_word_policy(config)
    assert policy.mode == TARGET
    assert policy.enforced is True
    assert policy.target == 1500
    assert "1500" in policy.guidance()
    assert "柔性" in policy.guidance()
    assert policy.section_budget(400) == 400
    assert "约 400 字" in policy.section_guidance(400)


def test_explicit_range_mode_uses_bounds():
    config = TaskConfig(target_words=1500, word_mode="range", word_min=1000, word_max=2000)
    policy = resolve_word_policy(config)
    assert policy.mode == RANGE
    assert (policy.minimum, policy.maximum) == (1000, 2000)
    assert "1000" in policy.guidance() and "2000" in policy.guidance()


def test_platform_limit_mode_uses_platform_cap():
    config = TaskConfig(target_words=1500, word_mode="platform_limit", platform="x")
    policy = resolve_word_policy(config)
    assert policy.mode == PLATFORM_LIMIT
    assert policy.maximum == 280
    assert policy.allows(200) is True
    assert policy.allows(800) is False
    assert "280" in policy.guidance()


def test_free_mode_ignores_length_deviation():
    policy = resolve_word_policy(TaskConfig(target_words=1500))
    long_report = analyze_structure_quality(_content(3500), word_policy=policy)
    short_report = analyze_structure_quality(_content(800), word_policy=policy)
    for report in (long_report, short_report):
        codes = {issue.code for issue in report.issues}
        assert "too_short" not in codes
        assert "below_target" not in codes
        assert "over_target" not in codes
        assert "too_long" not in codes
        assert report.passed is True


def test_target_mode_reports_deviation_as_warning_only():
    policy = resolve_word_policy(TaskConfig(target_words=1500, word_mode="target"))
    over = analyze_structure_quality(_content(6000), word_policy=policy)
    codes = {issue.code for issue in over.issues}
    assert "over_target" in codes
    warning = next(issue for issue in over.issues if issue.code == "over_target")
    assert warning.severity == "warning"
    assert "局部精简" in warning.fix_suggestion
    assert over.passed is True

    under = analyze_structure_quality(_content(600), word_policy=policy)
    codes = {issue.code for issue in under.issues}
    assert {"too_short", "below_target"} & codes
    assert all(
        issue.severity == "warning"
        for issue in under.issues
        if issue.code in {"too_short", "below_target"}
    )


def test_platform_limit_violation_blocks_publishing():
    policy = resolve_word_policy(
        TaskConfig(target_words=1500, word_mode="platform_limit", platform="x")
    )
    over = analyze_structure_quality(_content(900), word_policy=policy)
    blocker = next(issue for issue in over.issues if issue.code == "platform_word_limit")
    assert blocker.severity == "blocker"
    assert "280" in blocker.message
    assert over.passed is False

    within = analyze_structure_quality(_content(200), word_policy=policy)
    assert not [issue for issue in within.issues if issue.code == "platform_word_limit"]


def test_word_policy_does_not_replace_other_quality_checks():
    policy = WordPolicy(mode=FREE)
    report = analyze_structure_quality("只有一段没有任何标题的正文。", word_policy=policy)
    codes = {issue.code for issue in report.issues}
    assert "missing_sections" in codes
    empty = analyze_structure_quality("", word_policy=policy)
    assert any(issue.code == "empty_content" for issue in empty.issues)


async def test_pipeline_free_mode_prompts_have_no_word_target(client, scripted_provider):
    from tests.test_generation_pipeline import MANUAL_TEXT, wait_job

    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "article_type": "deep_analysis",
            "manual_title": "手动素材",
            "manual_text": MANUAL_TEXT,
            "target_words": 1500,
            "platform": "wechat",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    assert job["config"]["word_mode"] in ("", "free")

    runs = {run["stage_key"]: run for run in job["stage_runs"]}
    draft_prompt = runs["article_drafting"]["trace"]["calls"][0]["rendered_prompt"]
    outline_prompt = runs["outline_generation"]["trace"]["calls"][0]["rendered_prompt"]
    revision_prompt = runs["editorial_revision"]["trace"]["calls"][0]["rendered_prompt"]
    for prompt in (draft_prompt, outline_prompt, revision_prompt):
        assert "不限字数" in prompt
        assert "目标篇幅：" not in prompt
        assert "目标篇幅：1500 字" not in prompt
    assert "不设固定字数" in draft_prompt
    # 字数只是统计信息，不阻断质量门禁
    assert job["quality"]["status"] in ("PASSED", "WARNING")


async def test_pipeline_target_mode_passes_flexible_target(client, scripted_provider):
    from tests.test_generation_pipeline import MANUAL_TEXT, wait_job

    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "article_type": "deep_analysis",
            "manual_title": "手动素材",
            "manual_text": MANUAL_TEXT,
            "target_words": 1500,
            "word_mode": "target",
            "platform": "wechat",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    assert job["config"]["word_mode"] == "target"

    runs = {run["stage_key"]: run for run in job["stage_runs"]}
    draft_prompt = runs["article_drafting"]["trace"]["calls"][0]["rendered_prompt"]
    assert "约 1500 字" in draft_prompt
    assert "柔性" in draft_prompt
    assert "不限字数" not in draft_prompt
    assert "本章篇幅：约" in draft_prompt


async def test_pipeline_rejects_invalid_word_mode(client):
    resp = await client.post(
        "/api/v1/generation/jobs",
        json={
            "article_type": "deep_analysis",
            "manual_text": "素材",
            "target_words": 1500,
            "word_mode": "strict",
        },
    )
    assert resp.status_code == 422
