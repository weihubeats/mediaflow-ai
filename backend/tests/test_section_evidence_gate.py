"""章节研究证据完整度门禁：核心结论与证据类型匹配，而非只统计条数。"""

from __future__ import annotations

from mediaflow.evidence.models import (
    EvidenceCoverage,
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
)
from mediaflow.generation.schemas import (
    ArticleOutline,
    EditorialBrief,
    OutlineSection,
    ResearchReport,
)
from mediaflow.generation.section_evidence_gate import (
    ResearchBudget,
    annotate_outline_evidence_requirements,
    build_section_evidence_gate_report,
    build_supplemental_research_plan,
    evaluate_section_evidence,
    infer_research_standard,
    render_section_evidence_gate,
)
from mediaflow.generation.stages.writing import _section_context
from mediaflow.research.models import ResearchTask


def _evidence(
    eid: str,
    kind: EvidenceType,
    claim: str,
    content: str,
    *,
    file_path: str = "",
    status: VerificationStatus = VerificationStatus.UNVERIFIED,
) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=eid,
        source_id="src-1",
        source_type="github",
        file_path=file_path,
        claim=claim,
        content=content,
        evidence_type=kind,
        verification_status=status,
    )


def _store(items: list[EvidenceItem], files: list[str] | None = None) -> EvidenceStore:
    return EvidenceStore(
        items=items,
        coverage=EvidenceCoverage(sampled_file_paths=files or [], evidence_count=len(items)),
    )


def _section(
    sid: str,
    title: str,
    role: str,
    evidence_ids: list[str],
    *,
    key_message: str = "",
    must_include: list[str] | None = None,
    required_paths: list[str] | None = None,
) -> OutlineSection:
    return OutlineSection(
        section_id=sid,
        index=1,
        section_title=title,
        section_role=role,
        reader_question=f"{title} 的依据是什么？",
        key_message=key_message,
        evidence_ids=evidence_ids,
        must_include=must_include or [],
        required_source_paths=required_paths or [],
    )


README = _evidence(
    "ev-readme",
    EvidenceType.OFFICIAL_CLAIM,
    "项目方声称支持 3 MB 原生截图与异步调用队列",
    "README 写着支持 3 MB 原生截图与异步调用队列",
)
SOURCE = _evidence(
    "ev-source",
    EvidenceType.SOURCE_IMPLEMENTATION,
    "src/queue.py 实现 async_dispatch 调用队列",
    "async_dispatch 在 src/queue.py 第 20 行创建队列并分发任务",
    file_path="src/queue.py",
    status=VerificationStatus.VERIFIED,
)
TEST = _evidence(
    "ev-test",
    EvidenceType.TEST_EVIDENCE,
    "tests/test_queue.py 验证 async_dispatch 行为",
    "test_async_dispatch 断言队列任务执行顺序",
    file_path="tests/test_queue.py",
    status=VerificationStatus.VERIFIED,
)
BENCH = _evidence(
    "ev-bench",
    EvidenceType.BENCHMARK_EVIDENCE,
    "bench/queue.py 基准测试吞吐 1200 QPS",
    "在 4 核环境 bench/queue.py 测得 1200 QPS",
    file_path="bench/queue.py",
    status=VerificationStatus.VERIFIED,
)


def test_readme_only_for_implementation_is_downgraded_not_asserted():
    section = _section(
        "sec-1",
        "核心实现：异步调用队列",
        "implementation",
        ["ev-readme"],
        key_message="async_dispatch 使用 3 MB 队列完成调度",
    )
    store = _store([README], ["README.md"])
    req = evaluate_section_evidence(section, store)
    assert req.research_depth == "implementation"
    assert req.evidence_coverage == "partial"
    assert "source_implementation" in req.missing_requirements[0]
    assert req.conclusion_policy == "attribute_claim"
    assert req.unresolved_questions
    assert "目前无法确认" in render_section_evidence_gate(
        build_section_evidence_gate_report([req])
    ) or "项目方/README 声称" in render_section_evidence_gate(
        build_section_evidence_gate_report([req])
    )


def test_source_without_tests_still_passes_implementation_when_tests_not_required():
    section = _section(
        "sec-1",
        "核心实现：异步调用队列",
        "implementation",
        ["ev-source"],
        key_message="async_dispatch 在 src/queue.py 实现调度",
    )
    store = _store([SOURCE, README], ["src/queue.py", "README.md"])
    req = evaluate_section_evidence(section, store)
    assert req.evidence_coverage == "sufficient"
    assert req.conclusion_policy == "assert_fact"
    assert req.passed

    # 若章节显式要求 test_evidence，则仍判为部分覆盖
    stricter = section.model_copy(
        update={"required_evidence_types": ["source_implementation", "test_evidence"]}
    )
    req2 = evaluate_section_evidence(stricter, store)
    assert not req2.passed
    assert "test_evidence" in req2.missing_requirements[0]


def test_tests_without_benchmark_cannot_support_performance_conclusion():
    section = _section(
        "sec-2",
        "性能分析：吞吐与延迟",
        "evaluation",
        ["ev-test", "ev-readme"],
        key_message="1200 QPS 吞吐表现",
    )
    store = _store([TEST, README], ["tests/test_queue.py", "README.md"])
    depth, required, policy = infer_research_standard(section)
    assert depth == "benchmark"
    assert required == ("benchmark_evidence",)
    assert policy == "cannot_confirm"
    req = evaluate_section_evidence(section, store)
    assert req.evidence_coverage == "missing"
    assert req.conclusion_policy == "cannot_confirm"
    assert "benchmark_evidence" in req.missing_requirements[0]
    gate_text = render_section_evidence_gate(build_section_evidence_gate_report([req]))
    assert "禁止写出未经证据支持" in gate_text
    assert "目前无法确认" in gate_text


def test_sufficient_evidence_for_performance_and_selection():
    perf = _section(
        "sec-2",
        "性能分析：吞吐与延迟",
        "evaluation",
        ["ev-bench"],
        key_message="1200 QPS 吞吐，4 核环境",
    )
    store = _store([BENCH], ["bench/queue.py"])
    req = evaluate_section_evidence(perf, store)
    assert req.evidence_coverage == "sufficient"
    assert req.conclusion_policy == "assert_fact"

    judgment = _section(
        "sec-3",
        "是否值得使用：选型判断",
        "conclusion",
        ["ev-readme", "ev-source"],
        key_message="适合轻量队列场景",
    )
    req2 = evaluate_section_evidence(judgment, _store([README, SOURCE], ["README.md", "src/queue.py"]))
    assert req2.evidence_coverage == "sufficient"
    assert req2.conclusion_policy == "hedge"


def test_missing_evidence_generates_targeted_unresolved_questions():
    section = _section("sec-1", "核心实现", "implementation", [], key_message="内部调用流程")
    req = evaluate_section_evidence(section, _store([]))
    assert req.evidence_coverage == "missing"
    assert req.conclusion_policy == "cannot_confirm"
    assert "未关联任何有效证据" in req.missing_requirements
    assert req.unresolved_questions


def test_supplemented_evidence_passes_gate():
    section = _section(
        "sec-1",
        "核心实现：异步调用队列",
        "implementation",
        ["ev-source"],
        key_message="async_dispatch 在 src/queue.py 实现调度",
    )
    before = evaluate_section_evidence(section, _store([README], ["README.md"]))
    assert not before.passed
    after = evaluate_section_evidence(section, _store([README, SOURCE], ["README.md", "src/queue.py"]))
    assert after.passed
    assert after.conclusion_policy == "assert_fact"


def test_supplemental_research_plan_enforces_budget_limits():
    sections = [
        _section(f"sec-{i}", f"核心实现 {i}", "implementation", [], required_paths=["src/queue.py"])
        for i in range(1, 7)
    ]
    store = _store([README], ["README.md", "src/queue.py", "src/worker.py"])
    requirements = [evaluate_section_evidence(s, store) for s in sections]
    gate = build_section_evidence_gate_report(requirements)

    budget = ResearchBudget(max_rounds=2, max_files=3, max_chars=10000, max_seconds=30)
    plan = build_supplemental_research_plan(gate, store, None, budget)
    assert plan.rounds <= 3
    assert plan.files_budget <= 3
    assert plan.chars_budget <= 10000
    assert plan.exhausted
    assert plan.tasks[0].candidate_files == ["src/queue.py"]

    # 超时预算立即耗尽，不生成任何研究任务
    expired = build_supplemental_research_plan(gate, store, None, budget, elapsed_seconds=31.0)
    assert expired.rounds == 0 and expired.exhausted


def test_writing_context_receives_constraints_when_evidence_cannot_be_confirmed():
    brief = EditorialBrief(
        target_reader="开发者",
        reader_problem="不知道实现依据",
        reader_payoff="明确边界",
        core_message="判断实现范围",
        article_angle="证据视角",
        hook="开头",
    )
    section = OutlineSection(
        section_id="sec-1",
        index=1,
        section_title="性能分析",
        section_role="evaluation",
        reader_question="吞吐有多少？",
        evidence_coverage="missing",
        research_depth="benchmark",
        conclusion_policy="cannot_confirm",
        required_evidence_types=["benchmark_evidence"],
        unresolved_questions=["缺少基准证据"],
    )
    text = _section_context(brief, section)
    assert "本章证据完整度：missing" in text
    assert "目前无法确认" in text
    assert "benchmark_evidence" in text


def test_outline_annotation_is_backward_compatible_and_populates_gate():
    outline = ArticleOutline(
        working_title="测试",
        sections=[
            _section("sec-1", "项目定位与背景", "background", ["ev-readme"]),
            _section("sec-2", "性能分析", "evaluation", ["ev-test"]),
        ],
    )
    store = _store([README, TEST], ["README.md", "tests/test_queue.py"])
    report = ResearchReport(
        tasks=[
            ResearchTask(
                task_id="t-1",
                area="implementation",
                question="队列实现",
                candidate_files=["src/queue.py"],
            )
        ]
    )
    annotated, gate = annotate_outline_evidence_requirements(outline, store, report)
    assert annotated.sections[0].research_question == annotated.sections[0].reader_question
    assert annotated.sections[0].evidence_coverage == "sufficient"
    assert annotated.sections[1].evidence_coverage == "missing"
    assert annotated.sections[1].conclusion_policy == "cannot_confirm"
    assert gate.supplemental_rounds > 0
    assert gate.budget_used["rounds"] > 0
    assert gate.to_dict()["passed"] is False
