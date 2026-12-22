"""Editorial Engine 升级验收：Claim Attribution、来源限定、重复观点、表达评价与段落修订。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from mediaflow.evidence.models import (
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
)
from mediaflow.generation.editorial_engine import (
    SOURCE_QUALIFICATION_POLICY,
    ClaimAttributionEngine,
    EditorialEngine,
    ParagraphRevisionEngine,
    SourceQualificationEngine,
    apply_paragraph_edits,
    build_claim_attribution_report,
    build_claim_attributions,
    build_duplicate_viewpoint_report,
    build_revision_diffs,
    evaluate_expression_style,
    refine_source_qualification,
)
from mediaflow.generation.fact_ledger import apply_fact_protected_revision
from mediaflow.generation.schemas import FactLedgerEntry
from tests.test_generation_pipeline import MANUAL_TEXT, wait_job

FIXTURE = Path(__file__).parent / "fixtures" / "openidea_quality_regression.json"


def _fixture_data() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _fixture_store(data: dict) -> EvidenceStore:
    return EvidenceStore(
        items=[EvidenceItem(**item) for item in data["evidence"]]
    )


def _item(
    evidence_id: str,
    evidence_type: EvidenceType,
    *,
    claim: str,
    content: str = "",
    file_path: str = "README.md",
    verification: VerificationStatus = VerificationStatus.UNVERIFIED,
) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=evidence_id,
        source_id="src-1",
        source_url="https://example.com/repo",
        file_path=file_path,
        content=content or claim,
        claim=claim,
        evidence_type=evidence_type,
        verification_status=verification,
        confidence=0.6,
        line_range=(1, 2),
        collected_at="2026-01-01T00:00:00Z",
    )


def test_claim_attribution_separates_evidence_types_and_scope():
    store = EvidenceStore(
        items=[
            _item(
                "ev-official",
                EvidenceType.OFFICIAL_CLAIM,
                claim="项目方声称：打开项目 0.9 秒，内存 169 MB",
                file_path="README.md",
            ),
            _item(
                "ev-source",
                EvidenceType.SOURCE_IMPLEMENTATION,
                claim="源码实现：build_index 使用 HNSW 索引（src/index.py:1-2）",
                content="def build_index():\n    return 'hnsw'",
                file_path="src/index.py",
                verification=VerificationStatus.VERIFIED,
            ),
            _item(
                "ev-external",
                EvidenceType.EXTERNAL_EVIDENCE,
                claim="第三方评测：启动速度测试结果",
                file_path="",
                verification=VerificationStatus.PARTIAL,
            ),
            _item(
                "ev-user",
                EvidenceType.USER_OBSERVATION,
                claim="实际体验：安装后首次启动顺畅",
                file_path="",
                verification=VerificationStatus.USER_PROVIDED,
            ),
        ]
    )
    content = (
        "## 数据\n\n项目 README 介绍，打开项目 0.9 秒，内存占用 169 MB。\n\n"
        "## 实现\n\n源码显示，build_index 使用 HNSW 索引。\n\n"
        "## 第三方\n\n据第三方评测，启动速度测试结果不错。\n\n"
        "## 体验\n\n根据实际体验，安装后首次启动顺畅。"
    )
    claims = build_claim_attributions(content, store)
    by_evidence = {claim.evidence_ids[0]: claim for claim in claims if claim.evidence_ids}
    official = by_evidence.get("ev-official")
    assert official is not None
    assert official.attribution_type == "official_statement"
    assert official.verification_status == "unverified"
    assert official.required_qualifier
    assert official.attribution_scope == "official_document"
    assert "官方" in official.scope_limit or "独立实测" in official.scope_limit
    source = by_evidence.get("ev-source")
    assert source is not None
    assert source.attribution_type == "source_verified"
    assert source.verification_status == "verified"
    assert source.attribution_scope == "single_file"
    assert "单个采样文件" in source.scope_limit
    third = by_evidence.get("ev-external")
    assert third is not None
    assert third.attribution_type == "third_party_verified"
    assert "第三方" in third.required_qualifier
    user = by_evidence.get("ev-user")
    assert user is not None
    assert user.attribution_type == "user_experience"
    assert user.verification_status == "user_provided"
    assert user.required_qualifier == "根据实际体验"
    # 没有用户体验证据时，正文里的体验口吻不会被归类为 user_experience
    official_only = EvidenceStore(items=[store.items[0]])
    no_user_claims = build_claim_attributions("我试用后觉得启动很快。", official_only)
    assert all(claim.attribution_type != "user_experience" for claim in no_user_claims)
    report = build_claim_attribution_report(content, store)
    assert report.claims
    assert report.by_type.get("official_statement", 0) >= 1
    assert ClaimAttributionEngine().build(content, store)
    assert SOURCE_QUALIFICATION_POLICY


def test_layered_source_qualification_naturalizes_and_preserves_facts():
    store = EvidenceStore(
        items=[
            _item(
                "ev-official",
                EvidenceType.OFFICIAL_CLAIM,
                claim="项目方声称：打开项目 0.9 秒，内存 169 MB",
                file_path="README.md",
            )
        ]
    )
    content = (
        "## 数据\n\n"
        "项目方声称，打开项目 0.9 秒。项目方声称，打开项目也很快。\n\n"
        "项目方声称，内存占用 169 MB。\n\n"
        "| 指标 | 数值 |\n| --- | --- |\n| 打开项目 | 0.9 秒 |\n"
    )
    result = refine_source_qualification(content, store)
    assert "项目方声称" not in result.content
    assert "项目 README" in result.content
    # 同一章节连续同源引用不再反复插入来源限定
    assert result.content.split("下表")[0].count("项目 README") == 1
    # 数字与单位保持
    for token in ("0.9", "169"):
        assert token in result.content
    assert "0.9 秒" in result.content
    assert "169 MB" in result.content
    # 官方数据表格前统一交代归属，且表格行不被逐行改写
    assert result.table_attributions
    assert "下表" in result.content
    assert "| 打开项目 | 0.9 秒 |" in result.content
    # 重复 caveat 只保留一处
    repeated = (
        "## 一\n\n这些数据尚未经过独立实测，口径需要说明。\n\n"
        "## 二\n\n这些数据尚未经过独立实测，口径需要说明。\n"
    )
    repeated_result = refine_source_qualification(repeated, store)
    assert repeated_result.content.count("尚未经过独立实测") == 1
    assert repeated_result.removed_duplicate_caveats
    assert "口径需要说明" in repeated_result.content
    # 来源切换：官方来源之后出现源码证据时重新说明
    source_store = EvidenceStore(
        items=store.items
        + [
            _item(
                "ev-source",
                EvidenceType.SOURCE_IMPLEMENTATION,
                claim="源码实现：build_index 使用 HNSW 索引（src/index.py:1-2）",
                content="def build_index():\n    return 'hnsw'",
                file_path="src/index.py",
                verification=VerificationStatus.VERIFIED,
            )
        ]
    )
    switched = refine_source_qualification(
        "## 实现\n\n项目方声称，打开项目 0.9 秒。\n\n"
        "build_index 使用 HNSW 索引。",
        source_store,
    )
    assert "源码显示" in switched.content
    assert SourceQualificationEngine().apply(content, store).content


def test_duplicate_viewpoint_report_has_locations_and_suggestions_for_all_kinds():
    cases = {
        "same_viewpoint": (
            "## 一\n\n这个工具能在日常开发里提升效率，减少重复操作。\n\n"
            "## 二\n\n这个工具能在日常开发里提升效率，减少重复的操作。\n"
        ),
        "repeated_conclusion": (
            "## 一\n\n总体判断是这个项目值得试用，特别适合想换 IDE 的开发者。\n\n"
            "## 二\n\n总体判断是这个项目值得试用，特别适合想换 IDE 的开发者。\n"
        ),
        "repeated_caveat": (
            "## 一\n\n这些数字来自项目方公开材料，尚未经过独立实测。\n\n"
            "## 二\n\n这些数字来自项目方公开材料，尚未经过独立实测。\n"
        ),
        "opening_ending_repeat": (
            "## 一\n\n开头我们从一个真实使用场景说起，看看这个工具能解决什么问题。\n\n"
            "## 二\n\n这里是正文中部的新内容，讲清楚操作步骤与验证方法。\n\n"
            "## 三\n\n开头我们从一个真实使用场景说起，看看这个工具能解决什么问题。\n"
        ),
        "paraphrased_paragraph": (
            "## 一\n\n这是一个用于验证段落复述的工具介绍，包含具体的场景说明和操作步骤，帮助读者判断是否值得尝试。\n\n"
            "## 二\n\n这是一个用于验证段落复述的工具介绍，包含具体的场景说明和操作步骤，帮助读者判断是否值得尝试。\n"
        ),
    }
    for kind, content in cases.items():
        report = build_duplicate_viewpoint_report(content)
        findings = report.findings
        assert findings, kind
        assert any(item.kind == kind for item in findings), (kind, [i.kind for i in findings])
        for finding in findings:
            assert finding.first_location
            assert finding.second_location
            assert finding.suggestion
            assert finding.message
            assert finding.recommended_action
        assert report.has_duplicates is True
        assert report.summary


def test_expression_style_evaluation_has_eight_dimensions_and_ignores_emoji_volume():
    content = (
        "## 场景\n\n每天打开项目都要等待很久？OpenIDEA 启动只要 0.9 秒。\n\n"
        "## 上手\n\n运行 `brew install openidea` 后完成第一次体验。\n\n"
        "## 结论\n\n我认为值得试用，但插件生态需要先在独立环境验证。"
    )
    evaluation = evaluate_expression_style(content, platform="wechat")
    assert len(evaluation.dimensions) == 8
    expected = {
        "scene_pain_point",
        "distinct_opinion",
        "reader_benefit",
        "actionable_steps",
        "readability",
        "over_conservative_wording",
        "research_report_terminology",
        "personal_voice",
    }
    assert set(evaluation.scores) == expected
    assert evaluation.based_on_emoji_or_colloquial is False
    assert "Emoji" in evaluation.method_note
    # 加 Emoji 不会机械提高“公众号感”
    with_emoji = evaluate_expression_style(
        content.replace("场景", "场景😀").replace("结论", "结论！！"),
        platform="wechat",
    )
    assert with_emoji.emoji_count == 1
    assert with_emoji.overall_score == evaluation.overall_score
    # 报告术语与过度保守措辞会拉低对应维度并给出建议
    bad = (
        "## 证据链\n\n据项目方称，证据链与口径审查需要说明，尚未经过独立验证，"
        "本文仅基于有限材料，仅供参考，需自行验证。\n\n"
        "## 结论\n\n从评估框架、评估维度、样本偏差与可验证性来看，"
        "证据覆盖与事实核查仍需进一步验证，本项目证据不足。"
    )
    bad_eval = evaluate_expression_style(bad, platform="wechat")
    assert bad_eval.over_conservative_count >= 2
    assert bad_eval.research_report_term_count >= 2
    assert bad_eval.scores["over_conservative_wording"] < 100
    assert bad_eval.scores["research_report_terminology"] < 100


def test_paragraph_edits_record_before_after_diff_and_local_failure_keeps_other_edits():
    before = (
        "## 开头\n\n这是第一段，介绍项目。\n\n"
        "## 数据\n\n据项目方公布，打开项目 0.9 秒。\n\n"
        "## 结尾\n\n这是结尾。"
    )
    ledger = [
        FactLedgerEntry(
            fact_id="fact-1",
            original_claim="据项目方公布，打开项目 0.9 秒。",
            evidence_ids=["ev-official"],
            criticality="critical",
            allowed_rewrites=["保留数字"],
            numbers=["0.9"],
            units=["s"],
            source_qualifiers=["项目方公布"],
        )
    ]
    payload = {
        "edits": [
            {
                "action": "rewrite",
                "before": "这是第一段，介绍项目。",
                "after": "这是改写后的开头，直接进入场景。",
                "reason": "增强场景感",
            },
            {
                "action": "reorder_sections",
                "section_order": ["数据", "开头", "结尾"],
                "reason": "把数据放到前面",
            },
            {
                "action": "rewrite_heading",
                "before": "## 结尾",
                "after": "## 适用边界",
                "reason": "标题更具体",
            },
        ]
    }
    result = ParagraphRevisionEngine().apply(before, payload, task="structure_optimization")
    assert "这是改写后的开头" in result.content
    assert result.content.index("## 数据") < result.content.index("## 开头")
    assert "## 适用边界" in result.content
    assert result.diffs
    assert all(item.before != item.after for item in result.diffs if item.changed)
    assert any(item.action == "reorder" for item in result.diffs)
    protected = apply_fact_protected_revision(
        before, result.content, ledger, task="structure_optimization"
    )
    assert protected.content == result.content
    # 坏数字修改局部回退，不撤回其他段落的好修改
    bad_payload = {
        "edits": [
            {
                "action": "rewrite",
                "before": "这是第一段，介绍项目。",
                "after": "这是改写后的开头，直接进入场景。",
                "reason": "增强场景感",
            },
            {
                "action": "rewrite",
                "before": "据项目方公布，打开项目 0.9 秒。",
                "after": "打开项目 1.2 秒。",
                "reason": "更新数据",
            },
        ]
    }
    bad_result = apply_paragraph_edits(before, bad_payload, task="language_polish")
    local = apply_fact_protected_revision(
        before, bad_result.content, ledger, task="language_polish"
    )
    assert local.reverted_count == 1
    assert "这是改写后的开头" in local.content
    assert "0.9 秒" in local.content
    assert "1.2" not in local.content
    assert any(kind["kind"] == "number_changed" for kind in local.violations)
    # 旧 protocol 仍被兼容，并生成段落 diff
    legacy = EditorialEngine().apply_edits(
        before,
        {"content": before.replace("这是结尾。", "这是新的结尾。")},
        task="language_polish",
    )
    assert "这是新的结尾" in legacy.content
    assert build_revision_diffs(before, legacy.content)
    # no_change 不产生失败
    no_change = apply_paragraph_edits(
        before,
        {"edits": [{"action": "no_change", "location": "全文", "reason": "无需修改"}]},
        task="language_polish",
    )
    assert not no_change.failed
    assert no_change.content == before


def test_openidea_fixture_acceptance_keeps_core_data_and_single_caveat():
    data = _fixture_data()
    store = _fixture_store(data)
    content = data["content"]
    result = refine_source_qualification(content, store)
    final = result.content
    for token in (
        "0.9 秒",
        "3.1 秒",
        "169 MB",
        "2011 MB",
        "brew install --cask l0ng-ai/tap/openidea",
        "openidea-plugin new",
        "60 多种语言",
    ):
        assert token in final
    assert "项目方声称" not in final
    assert "据项目方称" not in final
    assert final.count("尚未经过独立实测") <= 1
    assert "口径差异" not in final
    assert "值得试用" in final
    assert "独立实测" not in result.inserted_qualifiers
    claims = build_claim_attributions(final, store)
    assert claims
    assert all(
        claim.attribution_type != "source_verified" for claim in claims
    )
    assert any("项目 README" in final for _ in [0])
    assert all(
        "实测" not in claim.required_qualifier
        for claim in claims
        if claim.attribution_type == "official_statement"
    )
    evaluation = evaluate_expression_style(
        final, article_type=data["article_type"], platform=data["platform"]
    )
    assert evaluation.overall_score > 0
    assert not evaluation.based_on_emoji_or_colloquial
    duplicate_report = build_duplicate_viewpoint_report(final)
    assert isinstance(duplicate_report.findings, list)


async def test_pipeline_accepts_paragraph_edits_protocol_and_records_diffs(
    client, scripted_provider
):
    def override(prompt: str) -> str:
        task = prompt.split("任务 key：", 1)[1].splitlines()[0].strip()
        start = prompt.find("<<<ARTICLE>>>")
        end = prompt.find("<<<END_ARTICLE>>>", start)
        content = prompt[start + len("<<<ARTICLE>>>") : end].strip()
        blocks = [part.strip() for part in re.split(r"\n\s*\n+", content) if part.strip()]
        first_paragraph = next(
            (
                block
                for block in blocks
                if not block.startswith(("#", "|", "```", ":::"))
                and not re.search(r"\d", block)
                and len(block) > 12
            ),
            "",
        )
        if task == "structure_optimization" and first_paragraph:
            return json.dumps(
                {
                    "task": task,
                    "edits": [
                        {
                            "location": "首段",
                            "action": "rewrite",
                            "before": first_paragraph,
                            "after": first_paragraph.rstrip("。") + "，先给出明确判断。",
                            "reason": "让开头更直接地给出判断",
                        }
                    ],
                    "changes": [
                        {
                            "range": "首段",
                            "location": "首段",
                            "description": "改写开头句",
                            "reason": "让开头更直接地给出判断",
                        }
                    ],
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "task": task,
                "edits": [
                    {
                        "location": "全文",
                        "action": "no_change",
                        "reason": "当前内容已满足本任务要求",
                    }
                ],
                "changes": [
                    {
                        "range": "无改动",
                        "location": "全文",
                        "description": "保留当前内容",
                        "reason": "当前内容已满足本任务要求",
                    }
                ],
            },
            ensure_ascii=False,
        )

    scripted_provider.overrides["gen_editorial_revision"] = override
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 900,
            "platform": "wechat",
            "article_type": "project_recommendation",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    revision = job["artifacts"]["editorial_revision"]
    assert len(revision["task_results"]) == 7
    structure = revision["task_results"][0]
    assert structure["task"] == "structure_optimization"
    assert structure["status"] in {"success", "partial"}
    assert structure["changes"]
    assert any(
        change["before"] and change["after"] and change["diff"]
        for change in structure["changes"]
    )
    assert any(
        diff["before"] and diff["after"] and diff["accepted"]
        for diff in structure["diffs"]
    )
    assert revision["revision_diffs"]
    assert revision["claim_attribution_report"]["claims"]
    assert revision["duplicate_report"]["has_duplicates"] in {True, False}
    assert len(revision["expression_evaluation"]["dimensions"]) == 8
