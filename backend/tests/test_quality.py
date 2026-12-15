"""深度文章质量评估引擎测试（Prompt 02）。

覆盖：
- 确定性检查与十个维度评分（29 篇测试文章库：故障/空/混乱/重复/高质量/观点/低来源）；
- AI 审阅输出校验（逐字摘录、越权维度、幻觉摘录丢弃）与混合评分；
- 评估 API / 选择性修订 / 一键修复 / 事实保护拦截 / 接受拒绝 / 版本轨迹 / 轮次上限；
- 真实模型可选集成测试（默认跳过）。
"""

from __future__ import annotations

import json
import os
import re

import pytest

from mediaflow.ai.base import GenerateResult
from mediaflow.ai.mock import MockProvider
from mediaflow.quality.ai_review import (
    locate_verbatim_excerpt,
    mark_ai_unavailable,
    merge_ai_review,
    validate_ai_review,
)
from mediaflow.quality.deterministic import run_deterministic_checks
from mediaflow.quality.report import DIMENSION_KEYS, compute_overall
from tests.quality_fixtures import CASES, QualityArticleCase

STAGE_RE = re.compile(r"\[mediaflow-stage:(\w+)\]")

REVISABLE_ARTICLE = """## 缓存策略

值得注意的是，本地缓存使用 LRU 淘汰策略，默认容量为 256 MB。写入时先更新内存索引，再异步落盘，避免阻塞主线程。

本地缓存使用 LRU 淘汰策略，默认容量为 256 MB。写入时先更新内存索引，再异步落盘，避免阻塞主线程。

## 失效处理

综上所述，条目过期后由后台任务清理，清理间隔为 60 秒，避免频繁扫描带来的额外开销。由此可见，这套清理机制可以稳定运行。
"""

GUARD_ARTICLE = """## 性能表现

值得注意的是，顺序写速度提升 42%，默认开启 WAL 模式。

## 使用说明

综上所述，这是一段用于测试的正文内容。由此可见，整体体验不错。
"""


class QualityScriptedProvider:
    """质量服务测试用 Provider：按 stage 标记路由，未指定 hook 时回退到 MockProvider。"""

    name = "scripted"
    model = "scripted-1"

    def __init__(self, hooks: dict | None = None):
        self.hooks = hooks or {}
        self.prompts: list[str] = []
        self._mock = MockProvider()

    async def generate(self, request):  # noqa: ANN001
        prompt = request.prompt
        self.prompts.append(prompt)
        match = STAGE_RE.search(prompt)
        stage = match.group(1) if match else ""
        hook = self.hooks.get(stage)
        if hook is not None:
            text = hook(prompt) if callable(hook) else str(hook)
        else:
            text = self._mock._compose(stage, prompt)
        return GenerateResult(
            text=text,
            model=self.model,
            provider=self.name,
            input_tokens=len(prompt),
            output_tokens=len(text),
            finish_reason="stop",
        )

    async def health_check(self) -> dict:
        return {"ok": True, "message": "scripted"}


def _install_provider(monkeypatch, provider) -> None:
    import mediaflow.quality.service as quality_service

    monkeypatch.setattr(quality_service, "build_provider", lambda _config: provider)


async def _create_article(client, title: str, content: str) -> dict:
    resp = await client.post("/api/v1/articles", json={"title": title, "content": content})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


async def _seed_run(app, article_id: str, *, facts: list[dict], target_words: int = 1000) -> str:
    from mediaflow.db.base import new_uuid
    from mediaflow.models.pipeline import GenerationRun
    from mediaflow.models.source import Source

    container = app.state.container
    async with container.session_factory() as session:
        source = Source(
            url="https://example.com/docs",
            url_hash=new_uuid(),
            source_type="web",
            fetch_status="FETCHED",
            title="官方文档",
            content="默认连接池大小为 8 个连接。顺序写速度提升 42%。",
            markdown_content="默认连接池大小为 8 个连接。顺序写速度提升 42%。",
        )
        session.add(source)
        await session.flush()
        run = GenerationRun(
            article_id=article_id,
            source_id=source.id,
            mode="technical",
            status="SUCCESS",
            stage_outputs={"fact_extraction": {"facts": facts}},
            target_words=target_words,
            extra={},
        )
        session.add(run)
        await session.commit()
        return run.id


# ======================================================================
# 一、确定性检查与报告结构
# ======================================================================


def _run_case(case: QualityArticleCase) -> dict:
    return run_deterministic_checks(
        case.content,
        title=case.title,
        target_words=case.target_words,
        facts=case.facts,
        sources=case.sources,
        material_text=case.material_text,
    )


@pytest.mark.parametrize("case", CASES, ids=[c.key for c in CASES])
def test_quality_article_library(case: QualityArticleCase):
    """29 篇测试文章：确定性规则命中、维度分约束与报告字段完整性。"""
    report = _run_case(case)
    issue_types = {issue["issue_type"] for issue in report["issues"]}

    for expected in case.expect_issues:
        assert expected in issue_types, f"{case.key} 未命中规则 {expected}；实际={sorted(issue_types)}"
    for forbidden in case.forbid_issues:
        assert forbidden not in issue_types, f"{case.key} 误报规则 {forbidden}"
    if case.min_score is not None:
        assert report["overall_score"] >= case.min_score, (
            f"{case.key} 总分 {report['overall_score']} < {case.min_score}"
        )
    if case.max_score is not None:
        assert report["overall_score"] <= case.max_score, (
            f"{case.key} 总分 {report['overall_score']} > {case.max_score}"
        )
    for key, minimum in case.dimension_min.items():
        assert report["dimensions"][key]["score"] >= minimum, f"{case.key} {key} 过低"
    for key, maximum in case.dimension_max.items():
        assert report["dimensions"][key]["score"] <= maximum, (
            f"{case.key} {key}={report['dimensions'][key]['score']} 应 <= {maximum}"
        )

    # 报告结构
    assert set(report["dimensions"].keys()) == set(DIMENSION_KEYS)
    assert report["grade"] in {"A", "B", "C", "D", "F"}
    assert report["disclaimer"]
    assert report["ai_review"]["available"] is False
    assert report["deterministic"]["checks_run"]
    for dim in report["dimensions"].values():
        assert 0 <= dim["score"] <= 100
        assert isinstance(dim["evidence"], list)
        assert isinstance(dim["suggestions"], list)
    severities = [i["severity"] for i in report["issues"]]
    order = {"critical": 0, "major": 1, "minor": 2, "info": 3}
    assert severities == sorted(severities, key=lambda s: order.get(s, 9))
    for issue in report["issues"]:
        for field in (
            "issue_id",
            "dimension",
            "dimension_label",
            "severity",
            "issue_type",
            "excerpt",
            "message",
            "why",
            "suggestion",
            "need_regenerate",
            "source",
        ):
            assert field in issue
        if case.content.strip() and issue["excerpt"] and issue["issue_type"] != "word_count_low":
            assert issue["excerpt"] in case.content, (
                f"{case.key} 摘录不是原文片段：{issue['issue_type']} -> {issue['excerpt'][:40]}"
            )


def test_high_quality_scores_above_faulty_articles():
    scores = {case.key: _run_case(case)["overall_score"] for case in CASES}
    assert scores["empty_article"] == 0
    assert scores["high_quality_technical"] >= 75
    assert scores["high_quality_technical"] > scores["duplicate_paragraphs"]
    assert scores["high_quality_technical"] > scores["placeholder_leftover"]
    assert scores["high_quality_technical"] > scores["low_source_unverified"]
    assert scores["high_quality_opinion"] > scores["chaotic_structure"]


def test_deterministic_issue_line_numbers_point_to_content():
    content = "## 背景\n\n这里正常。\n\n## 空章节\n\n## 结尾\n\n正常收尾内容。"
    report = run_deterministic_checks(content)
    empty = next(i for i in report["issues"] if i["issue_type"] == "empty_section")
    lines = content.split("\n")
    assert empty["line"] == 5
    assert "## 空章节" in lines[empty["line"] - 1]


def test_word_count_drift_against_target():
    short = run_deterministic_checks("## 标题\n\n太短了。", target_words=3000)
    assert any(i["issue_type"] == "word_count_low" for i in short["issues"])
    assert short["metrics"]["word_ratio"] < 0.6
    long_content = "## 标题\n\n" + "这是一段足够长的正文内容，用来测试字数超出目标。" * 30
    long = run_deterministic_checks(long_content, target_words=100)
    assert any(i["issue_type"] == "word_count_high" for i in long["issues"])
    assert long["metrics"]["word_ratio"] > 1.8


# ======================================================================
# 二、AI 审阅：逐字摘录校验、合并评分、降级
# ======================================================================


def test_locate_verbatim_excerpt_variants():
    content = "第一段包含数据 42%。\n\n第二段  有多余空格。"
    assert locate_verbatim_excerpt(content, "第一段包含数据 42%。") == ("第一段包含数据 42%。", 1)
    assert locate_verbatim_excerpt(content, "  第一段包含数据 42%。 ") == ("第一段包含数据 42%。", 1)
    located = locate_verbatim_excerpt(content, "第二段 有多余空格。")
    assert located is not None and located[1] == 3
    assert locate_verbatim_excerpt(content, "原文中不存在的句子") is None
    assert locate_verbatim_excerpt(content, "") is None


def test_validate_ai_review_drops_fabricated_and_invalid_entries():
    content = "这是第一段正文，包含具体数据 42%。\n\n这是第二段正文，用于验证摘录定位。"
    raw = {
        "summary": "整体不错，但仍有问题。",
        "dimension_feedback": {
            "readability": {"score": 90, "evidence": ["行文流畅"], "suggestions": ["保持"]},
            "invalid_dimension": {"score": 10},
        },
        "issues": [
            {
                "dimension": "readability",
                "severity": "major",
                "excerpt": "这是第一段正文，包含具体数据 42%。",
                "message": "数据缺少解释",
                "why": "读者不知道 42% 指什么",
                "suggestion": "补充指标口径",
            },
            {
                "dimension": "readability",
                "severity": "minor",
                "excerpt": "这句话原文中根本不存在",
                "message": "幻觉摘录",
            },
            {
                "dimension": "unknown_dimension",
                "severity": "minor",
                "excerpt": "这是第二段正文",
                "message": "越权维度",
            },
            {
                "dimension": "readability",
                "severity": "minor",
                "excerpt": "这是第二段正文",
                "message": "",
            },
        ],
    }
    validated = validate_ai_review(content, raw)
    assert validated["dropped_invalid_excerpts"] == 3
    assert len(validated["issues"]) == 1
    issue = validated["issues"][0]
    assert issue["excerpt"] == "这是第一段正文，包含具体数据 42%。"
    assert issue["excerpt"] in content
    assert issue["line"] == 1
    assert issue["severity"] == "major"
    assert set(validated["dimension_feedback"].keys()) == {"readability"}
    assert validated["dimension_feedback"]["readability"]["score"] == 90.0


def test_merge_ai_review_blends_scores_and_recomputes_overall():
    content = "## 标题\n\n这是正文内容，包含数据 42%，但没有任何来源说明。\n"
    det = run_deterministic_checks(content)
    det_readability = det["dimensions"]["readability"]["score"]
    validated = validate_ai_review(
        content,
        {
            "summary": "可读性问题",
            "dimension_feedback": {
                "readability": {"score": 60, "evidence": ["句式单一"], "suggestions": ["增加短句"]},
            },
            "issues": [
                {
                    "dimension": "readability",
                    "severity": "major",
                    "excerpt": "这是正文内容，包含数据 42%，但没有任何来源说明。",
                    "message": "长句缺乏停顿",
                    "why": "影响扫读",
                    "suggestion": "拆成两句",
                }
            ],
        },
    )
    merged = merge_ai_review(det, validated, model="m-1", provider_name="mock")
    expected = max(0.0, min(100.0, round(0.65 * det_readability + 0.35 * 60 - 8, 1)))
    assert merged["dimensions"]["readability"]["score"] == expected
    ai_issue = next(i for i in merged["issues"] if i["source"] == "ai")
    assert ai_issue["issue_id"] == "ai-1"
    assert ai_issue["dimension"] == "readability"
    assert merged["ai_review"]["available"] is True
    assert merged["ai_review"]["accepted_issue_count"] == 1
    assert merged["ai_review"]["dropped_invalid_excerpts"] == 0
    overall, grade = compute_overall(merged["dimensions"])
    assert merged["overall_score"] == overall
    assert merged["grade"] == grade
    assert merged["severity_counts"]["major"] >= 1


def test_mark_ai_unavailable_keeps_report():
    det = run_deterministic_checks("## 标题\n\n正文内容足够长一些用于评分测试。")
    marked = mark_ai_unavailable(det, "连接超时")
    assert marked["ai_review"]["available"] is False
    assert "连接超时" in marked["ai_review"]["error"]
    assert marked["overall_score"] == det["overall_score"]


def test_mock_provider_quality_stages_are_self_consistent():
    provider = MockProvider()
    content = "## 标题\n\n值得注意的是，正文包含 42% 的数据说明。\n\n## 第二节\n\n综上所述，这里补充一些内容。"
    evaluate_prompt = (
        "[mediaflow-stage:quality_evaluate]\n文章标题：测试\n<<<ARTICLE>>>\n"
        + content
        + "\n<<<END_ARTICLE>>>\n"
    )
    raw = json.loads(provider._compose("quality_evaluate", evaluate_prompt))
    validated = validate_ai_review(content, raw)
    assert set(raw["dimension_feedback"].keys()) == set(DIMENSION_KEYS)
    assert validated["issues"], "Mock 应基于原文套话给出可定位的问题"
    assert validated["dropped_invalid_excerpts"] == 0
    assert all(i["excerpt"] in content for i in validated["issues"])

    revise_prompt = (
        "[mediaflow-stage:quality_revise]\n文章标题：测试\n<<<ISSUES_JSON>>>\n"
        + json.dumps(
            [
                {
                    "issue_id": "det-hollow_phrasing-1",
                    "issue_type": "hollow_phrasing",
                    "message": "检测到套话",
                    "excerpt": "值得注意的是",
                }
            ],
            ensure_ascii=False,
        )
        + "\n<<<END_ISSUES_JSON>>>\n<<<ARTICLE>>>\n"
        + content
        + "\n<<<END_ARTICLE>>>\n"
    )
    revised = json.loads(provider._compose("quality_revise", revise_prompt))
    assert "值得注意的是" not in revised["revised_content"]
    assert "综上所述" not in revised["revised_content"]
    assert revised["applied_issue_ids"] == ["det-hollow_phrasing-1"]
    assert revised["revised_content"] != content


# ======================================================================
# 三、API：评估 / 修订 / 一键修复 / 接受拒绝 / 事实保护 / 轮次上限
# ======================================================================


@pytest.mark.asyncio
async def test_evaluate_article_api_and_report_shape(client):
    article = await _create_article(client, "质量评估测试", REVISABLE_ARTICLE)
    resp = await client.post(f"/api/v1/quality/articles/{article['id']}/evaluate", json={})
    assert resp.status_code == 200, resp.text
    report = resp.json()

    assert report["status"] == "EVALUATED"
    assert report["round"] == 1
    assert report["revision_depth"] == 0
    assert report["can_revise"] is True
    assert report["can_accept"] is False
    data = report["report"]
    assert set(data["dimensions"].keys()) == set(DIMENSION_KEYS)
    assert data["ai_review"]["available"] is True  # 默认 Mock Provider 可用
    assert data["ai_review"]["model"] == "mock-1"
    assert data["disclaimer"]
    issue_types = {i["issue_type"] for i in data["issues"]}
    assert "duplicate_paragraph" in issue_types
    assert "hollow_phrasing" in issue_types
    assert any(i["source"] == "ai" for i in data["issues"])

    listed = await client.get(f"/api/v1/quality/articles/{article['id']}/reports")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    detail = await client.get(f"/api/v1/quality/reports/{report['id']}")
    assert detail.status_code == 200
    assert detail.json()["id"] == report["id"]


@pytest.mark.asyncio
async def test_evaluate_uses_article_run_facts(client, app):
    article = await _create_article(
        client,
        "低来源文章",
        "## 性能\n\n该方案写入吞吐提升了 42%。\n\n## 其他\n\n这里补充一些普通说明内容，让文章不至于太短。",
    )
    from tests.quality_fixtures import fact

    run_id = await _seed_run(
        app,
        article["id"],
        facts=[
            fact(
                "fact-1",
                "写入吞吐提升了 42%",
                "UNVERIFIED",
                source_title="",
                source_url="",
                excerpt="",
            ),
            fact("fact-2", "写入吞吐提升了 42%", "UNVERIFIED"),
        ],
    )
    resp = await client.post(
        f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["run_id"] == run_id  # 自动发现最新带事实清单的运行
    report = data["report"]
    assert report["metrics"]["facts_total"] == 2
    assert report["metrics"]["facts_unverified"] == 2
    assert report["metrics"]["facts_without_source"] == 1
    assert report["ai_review"]["available"] is False
    assert report["ai_review"]["skipped"] is True
    issue_types = {i["issue_type"] for i in report["issues"]}
    assert {"fact_without_source", "fact_unverified"} <= issue_types

    explicit = await client.post(
        f"/api/v1/quality/articles/{article['id']}/evaluate",
        json={"run_id": run_id, "use_ai": False, "target_words": 1000},
    )
    assert explicit.status_code == 200
    assert explicit.json()["report"]["metrics"]["target_words"] == 1000


@pytest.mark.asyncio
async def test_selective_revise_re_evaluates_and_accept_saves_versions(client):
    article = await _create_article(client, "选择性修订", REVISABLE_ARTICLE)
    evaluated = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    issues = evaluated["report"]["issues"]
    dup_issue = next(i for i in issues if i["issue_type"] == "duplicate_paragraph")
    assert dup_issue["fixable"] is True

    resp = await client.post(
        f"/api/v1/quality/reports/{evaluated['id']}/revise",
        json={"issue_ids": [dup_issue["issue_id"]], "use_ai": False},
    )
    assert resp.status_code == 200, resp.text
    revised = resp.json()
    assert revised["status"] == "REVISED", (revised.get("error_message"), revised.get("fact_check"))
    assert revised["parent_report_id"] == evaluated["id"]
    assert revised["round"] == 2
    assert revised["revision_depth"] == 1
    assert revised["selected_issue_ids"] == [dup_issue["issue_id"]]
    assert revised["can_accept"] is True
    assert revised["revised_content"] != REVISABLE_ARTICLE
    assert revised["revised_content"].count("本地缓存使用 LRU 淘汰策略") == 1
    # 只修了重复段落：套话仍在（选择性修订不越权改动其他内容）
    assert "值得注意的是" in revised["revised_content"]
    assert revised["diff"] and any(seg["op"] != "equal" for seg in revised["diff"])
    assert revised["fact_check"]["passed"] is True
    assert revised["fact_check"]["fact_guard"]["passed"] is True
    assert revised["fact_check"]["before"]["unsupported_claims"] == 0
    assert revised["score_delta"] is not None
    assert revised["report"]["overall_score"] > evaluated["report"]["overall_score"]
    new_issue_types = {i["issue_type"] for i in revised["report"]["issues"]}
    assert "duplicate_paragraph" not in new_issue_types
    assert "hollow_phrasing" in new_issue_types

    # 接受修订：写入文章并保留前后两个独立版本
    accepted_resp = await client.post(f"/api/v1/quality/reports/{revised['id']}/accept", json={})
    assert accepted_resp.status_code == 200, accepted_resp.text
    accepted = accepted_resp.json()
    assert accepted["status"] == "ACCEPTED"
    assert accepted["original_version_no"] is not None
    assert accepted["result_version_no"] == accepted["original_version_no"] + 1
    assert accepted["accepted_at"]

    fresh = (await client.get(f"/api/v1/articles/{article['id']}")).json()
    assert fresh["content"] == revised["revised_content"].strip()
    versions = (await client.get(f"/api/v1/articles/{article['id']}/versions")).json()
    by_no = {v["version_no"]: v for v in versions}
    assert by_no[accepted["original_version_no"]]["source"] == "manual"
    assert "质量修订前原文" in (by_no[accepted["original_version_no"]]["note"] or "")
    assert by_no[accepted["result_version_no"]]["source"] == "quality"
    assert "质量修订结果" in (by_no[accepted["result_version_no"]]["note"] or "")

    # 已接受后不能再次接受/拒绝
    assert (await client.post(f"/api/v1/quality/reports/{revised['id']}/accept", json={})).status_code == 409
    assert (await client.post(f"/api/v1/quality/reports/{revised['id']}/reject")).status_code == 409


@pytest.mark.asyncio
async def test_fix_single_issue_endpoint_and_reject_keeps_article(client):
    article = await _create_article(client, "一键修复", REVISABLE_ARTICLE)
    evaluated = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    hollow = next(
        i for i in evaluated["report"]["issues"] if i["issue_type"] == "hollow_phrasing"
    )
    fixed = await client.post(
        f"/api/v1/quality/reports/{evaluated['id']}/issues/{hollow['issue_id']}/fix",
        json={"use_ai": False},
    )
    assert fixed.status_code == 200, fixed.text
    child = fixed.json()
    assert child["selected_issue_ids"] == [hollow["issue_id"]]
    assert "值得注意的是" not in child["revised_content"]
    assert child["revised_content"].count("本地缓存使用 LRU 淘汰策略") == 2  # 重复段落未动
    assert child["fact_check"]["passed"] is True

    rejected = await client.post(f"/api/v1/quality/reports/{child['id']}/reject")
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "REJECTED"
    unchanged = (await client.get(f"/api/v1/articles/{article['id']}")).json()
    assert unchanged["content"] == REVISABLE_ARTICLE
    # 未找到问题 / 不可修复问题
    missing = await client.post(
        f"/api/v1/quality/reports/{evaluated['id']}/issues/no-such-issue/fix", json={}
    )
    assert missing.status_code == 422


@pytest.mark.asyncio
async def test_revise_fact_guard_blocks_lost_numbers(client, monkeypatch):
    provider = QualityScriptedProvider(
        hooks={
            "quality_revise": lambda _prompt: json.dumps(
                {
                    "summary": "删除数字",
                    "revised_content": "## 性能表现\n\n顺序写速度提升明显，默认开启 WAL 模式。\n\n## 使用说明\n\n整体体验不错。",
                    "applied_issue_ids": [],
                },
                ensure_ascii=False,
            )
        }
    )
    _install_provider(monkeypatch, provider)
    article = await _create_article(client, "事实保护", GUARD_ARTICLE)
    evaluated = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    resp = await client.post(
        f"/api/v1/quality/reports/{evaluated['id']}/revise",
        json={"issue_ids": [evaluated["report"]["issues"][0]["issue_id"]], "use_ai": False},
    )
    assert resp.status_code == 200, resp.text
    failed = resp.json()
    assert failed["status"] == "REVISE_FAILED"
    assert failed["can_accept"] is False
    assert "事实保护" in (failed["error_message"] or "")
    assert failed["fact_check"]["passed"] is False
    assert failed["fact_check"]["fact_guard"]["passed"] is False
    assert any("数字丢失" in f for f in failed["fact_check"]["failures"])
    assert failed["revised_content"]  # 保留修订稿现场供查看
    assert failed["diff"]

    accept = await client.post(f"/api/v1/quality/reports/{failed['id']}/accept", json={})
    assert accept.status_code == 409
    # 原文未被覆盖
    fresh = (await client.get(f"/api/v1/articles/{article['id']}")).json()
    assert fresh["content"] == GUARD_ARTICLE


@pytest.mark.asyncio
async def test_revise_blocks_new_unsourced_numbers(client, app, monkeypatch):
    article = await _create_article(
        client,
        "新增无来源数字",
        "## 性能\n\n值得注意的是，顺序写速度提升 42%。\n\n## 说明\n\n综上所述，这套方案适合本地部署。由此可见，维护成本较低。",
    )
    from tests.quality_fixtures import fact

    await _seed_run(
        app,
        article["id"],
        facts=[fact("fact-1", "顺序写速度提升 42%", "VERIFIED")],
    )
    provider = QualityScriptedProvider(
        hooks={
            "quality_revise": lambda _prompt: json.dumps(
                {
                    "summary": "增加数字",
                    "revised_content": (
                        "## 性能\n\n顺序写速度提升 42%。\n\n## 说明\n\n"
                        "这套方案适合本地部署，吞吐量达到 9999 QPS。维护成本较低。"
                    ),
                    "applied_issue_ids": [],
                },
                ensure_ascii=False,
            )
        }
    )
    _install_provider(monkeypatch, provider)
    evaluated = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    resp = await client.post(
        f"/api/v1/quality/reports/{evaluated['id']}/revise", json={"use_ai": False}
    )
    assert resp.status_code == 200, resp.text
    failed = resp.json()
    assert failed["status"] == "REVISE_FAILED"
    assert "新增无来源数字断言" in (failed["error_message"] or "")
    assert failed["fact_check"]["new_unsupported_claims"]
    assert any("9999" in f for f in failed["fact_check"]["failures"])


ROUND_ARTICLE = """## 缓存策略

值得注意的是，本地缓存使用 LRU 淘汰策略，默认容量为 256 MB。写入时先更新内存索引，再异步落盘，避免阻塞主线程。

本地缓存使用 LRU 淘汰策略，默认容量为 256 MB。写入时先更新内存索引，再异步落盘，避免阻塞主线程。

## 失效处理

综上所述，条目过期后由后台任务清理，清理间隔为 60 秒。由此可见，这套清理机制可以稳定运行。TODO: 补充压测数据。
"""


@pytest.mark.asyncio
async def test_revision_round_limit_and_fresh_evaluate_resets_chain(client):
    article = await _create_article(client, "轮次上限", ROUND_ARTICLE)
    root = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    current = root
    expected_round_types = ["hollow_phrasing", "duplicate_paragraph", "placeholder_leftover"]
    for depth, expected_type in enumerate(expected_round_types, start=1):
        target = next(
            i for i in current["report"]["issues"] if i["issue_type"] == expected_type
        )
        child_resp = await client.post(
            f"/api/v1/quality/reports/{current['id']}/revise",
            json={"issue_ids": [target["issue_id"]], "use_ai": False},
        )
        assert child_resp.status_code == 200, child_resp.text
        child = child_resp.json()
        assert child["revision_depth"] == depth
        assert child["status"] == "REVISED", child.get("error_message")
        assert child["fact_check"]["passed"] is True
        # 拒绝当前修订稿，保留文章原文，继续在修订链上迭代
        rejected = await client.post(f"/api/v1/quality/reports/{child['id']}/reject")
        assert rejected.status_code == 200
        current = rejected.json()
    assert current["revision_depth"] == 3
    assert current["can_revise"] is False
    over = await client.post(f"/api/v1/quality/reports/{current['id']}/revise", json={})
    assert over.status_code == 422
    assert "最大修订轮次" in over.json()["message"]

    # 重新评估创建新的根报告（depth=0，可重新修订）
    fresh = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    assert fresh["revision_depth"] == 0
    assert fresh["round"] == 5
    assert fresh["can_revise"] is True


@pytest.mark.asyncio
async def test_conflict_detection_when_article_modified(client):
    article = await _create_article(client, "并发冲突", REVISABLE_ARTICLE)
    evaluated = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    await client.patch(
        f"/api/v1/articles/{article['id']}", json={"content": REVISABLE_ARTICLE + "\n\n新增一段。"}
    )
    conflict = await client.post(
        f"/api/v1/quality/reports/{evaluated['id']}/revise", json={"use_ai": False}
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "conflict"

    # 重新评估后修订成功，但修订后文章又被修改 -> 接受冲突；force 可覆盖
    evaluated2 = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    revised = (
        await client.post(
            f"/api/v1/quality/reports/{evaluated2['id']}/revise", json={"use_ai": False}
        )
    ).json()
    assert revised["status"] == "REVISED"
    await client.patch(
        f"/api/v1/articles/{article['id']}",
        json={"content": REVISABLE_ARTICLE + "\n\n人工再次修改。"},
    )
    conflict_accept = await client.post(
        f"/api/v1/quality/reports/{revised['id']}/accept", json={}
    )
    assert conflict_accept.status_code == 409
    assert conflict_accept.json()["code"] == "conflict"
    forced = await client.post(
        f"/api/v1/quality/reports/{revised['id']}/accept", json={"force": True}
    )
    assert forced.status_code == 200
    assert forced.json()["status"] == "ACCEPTED"


@pytest.mark.asyncio
async def test_ai_review_failure_degrades_to_deterministic(client, monkeypatch):
    def _broken(_config):
        raise RuntimeError("AI 服务不可用")

    import mediaflow.quality.service as quality_service

    monkeypatch.setattr(quality_service, "build_provider", _broken)
    article = await _create_article(client, "AI 降级", REVISABLE_ARTICLE)
    resp = await client.post(
        f"/api/v1/quality/articles/{article['id']}/evaluate", json={}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["report"]
    assert data["ai_review"]["available"] is False
    assert "AI 服务不可用" in data["ai_review"]["error"]
    assert data["overall_score"] > 0
    assert any(i["source"] == "deterministic" for i in data["issues"])


@pytest.mark.asyncio
async def test_evaluate_empty_article_and_not_found(client):
    article = await _create_article(client, "空文章评估", "")
    resp = await client.post(
        f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
    )
    assert resp.status_code == 200
    data = resp.json()["report"]
    assert data["overall_score"] == 0
    assert data["grade"] == "F"
    assert data["issues"][0]["issue_type"] == "empty_article"
    assert data["issues"][0]["severity"] == "critical"

    assert (await client.post("/api/v1/quality/articles/nope/evaluate", json={})).status_code == 404
    assert (await client.get("/api/v1/quality/reports/nope")).status_code == 404
    assert (await client.get("/api/v1/quality/articles/nope/reports")).status_code == 404
    assert (await client.post("/api/v1/quality/reports/nope/revise", json={})).status_code == 404


@pytest.mark.asyncio
async def test_revise_without_fixable_issues_is_rejected(client):
    article = await _create_article(client, "不可自动修复", "")
    evaluated = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    resp = await client.post(
        f"/api/v1/quality/reports/{evaluated['id']}/revise", json={"use_ai": False}
    )
    assert resp.status_code == 422
    assert "没有可自动修订" in resp.json()["message"]
    empty = await _create_article(client, "占位符", "## 标题\n\nTODO: 待补充。")
    evaluated2 = (
        await client.post(
            f"/api/v1/quality/articles/{empty['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    placeholder = next(
        i for i in evaluated2["report"]["issues"] if i["issue_type"] == "placeholder_leftover"
    )
    assert placeholder["fixable"] is True


@pytest.mark.asyncio
async def test_revise_failed_when_model_returns_no_change(client, monkeypatch):
    provider = QualityScriptedProvider(
        hooks={
            "quality_revise": lambda _prompt: json.dumps(
                {"summary": "无改动", "revised_content": REVISABLE_ARTICLE.strip(), "applied_issue_ids": []},
                ensure_ascii=False,
            )
        }
    )
    _install_provider(monkeypatch, provider)
    article = await _create_article(client, "无改动", REVISABLE_ARTICLE)
    evaluated = (
        await client.post(
            f"/api/v1/quality/articles/{article['id']}/evaluate", json={"use_ai": False}
        )
    ).json()
    resp = await client.post(
        f"/api/v1/quality/reports/{evaluated['id']}/revise", json={"use_ai": False}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "REVISE_FAILED"
    assert "未产生任何内容变化" in data["error_message"]
    assert data["revised_content"] is None


# ======================================================================
# 四、真实模型可选集成测试（未配置环境变量时跳过）
# ======================================================================

REAL_LLM_ENABLED = os.environ.get("MEDIAFLOW_REAL_LLM_TEST") == "1" and bool(
    os.environ.get("OPENAI_API_KEY")
)


@pytest.mark.skipif(
    not REAL_LLM_ENABLED,
    reason="设置 MEDIAFLOW_REAL_LLM_TEST=1 与 OPENAI_API_KEY 后启用",
)
@pytest.mark.asyncio
async def test_real_model_quality_evaluation_optional(client, monkeypatch):
    """真实模型集成测试：验证真实 LLM 输出可被逐字摘录校验与混合评分消费。"""
    import mediaflow.quality.service as quality_service
    from mediaflow.ai.openai_provider import OpenAIProvider

    provider = OpenAIProvider(
        api_key=os.environ["OPENAI_API_KEY"],
        model=os.environ.get("MEDIAFLOW_REAL_LLM_MODEL", "gpt-4o-mini"),
    )
    monkeypatch.setattr(quality_service, "build_provider", lambda _config: provider)
    article = await _create_article(client, "真实模型评估", REVISABLE_ARTICLE)
    resp = await client.post(
        f"/api/v1/quality/articles/{article['id']}/evaluate", json={}
    )
    assert resp.status_code == 200, resp.text
    report = resp.json()["report"]
    assert report["ai_review"]["available"] is True
    for issue in report["issues"]:
        if issue["source"] == "ai":
            assert issue["excerpt"] in REVISABLE_ARTICLE


def test_article_library_has_at_least_20_cases():
    assert len(CASES) >= 20
    keys = [c.key for c in CASES]
    assert len(keys) == len(set(keys))
    categories = {c.category.split("-")[0] for c in CASES}
    assert {"高质量", "故障", "混乱", "低原创", "低来源"} <= categories
    assert any("观点" in c.category for c in CASES)
