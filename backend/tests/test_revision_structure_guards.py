"""修订结构保护回归：标题错位/重复标题/删除预算/标题正文错位/旧素材识别（全离线）。"""

from __future__ import annotations

from mediaflow.generation.paragraph_patch import apply_paragraph_patch
from mediaflow.generation.sources import sampling_is_stale
from mediaflow.quality.deterministic import analyze_structure_quality

ARTICLE = """## 开头

这是第一段，介绍项目解决的问题与适用场景，讲清楚读者为什么要读下去。

## 定位

项目把渲染层换成 Rust，扩展仍跑在原来的宿主里，兼容层的位置决定了取舍。

## 理由一

原生体验和扩展兼容可以同时要，代价是需要自己验证常用扩展能不能加载。

## 理由二

它不是 fork，而是按发布标签重新实现，跟进上游的成本因此不同。

## 实践

- 第一步：安装依赖
- 第二步：运行命令

## 结论

先装上跑一遍，再决定要不要替换主力工具。"""


def _patch(edits: list[dict]) -> dict:
    return {"edits": edits}


def test_shifted_heading_edits_are_rejected():
    """after 命中后面另一条标题原文 = 标题整体漂移，整批拒绝。"""
    result = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "paragraph_id": "p-001",
                    "operation": "rewrite_heading",
                    "after": "## 定位",
                    "reason": "改写标题",
                },
                {
                    "paragraph_id": "p-003",
                    "operation": "rewrite_heading",
                    "after": "## 理由一",
                    "reason": "改写标题",
                },
                {
                    "paragraph_id": "p-005",
                    "operation": "rewrite_heading",
                    "after": "## 理由二",
                    "reason": "改写标题",
                },
            ]
        ),
    )
    assert result.rolled_back is True
    assert result.content == ARTICLE
    assert any(item.code == "heading_edits_shifted" for item in result.issues)


def test_duplicate_short_heading_is_rejected():
    """小标题只有十几个字，重复检查不能套用段落长度阈值。"""
    result = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "paragraph_id": "p-003",
                    "operation": "rewrite_heading",
                    "after": "## 结论",
                    "reason": "标题更短",
                }
            ]
        ),
    )
    assert result.rolled_back is True
    assert result.content == ARTICLE
    assert any(item.code == "duplicate_heading" for item in result.issues)


def test_unique_heading_rewrite_is_allowed():
    result = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "paragraph_id": "p-003",
                    "operation": "rewrite_heading",
                    "after": "## 兼容层放在哪",
                    "reason": "标题更具体",
                }
            ]
        ),
    )
    assert result.rolled_back is False
    assert "## 兼容层放在哪" in result.content


def test_delete_budget_limits_mass_deletion():
    """非重复段落的一次性批量删除必须受预算限制，不能删掉近一半正文。"""
    payload = _patch(
        [
            {"paragraph_id": "p-002", "operation": "delete", "reason": "精简"},
            {"paragraph_id": "p-004", "operation": "delete", "reason": "精简"},
            {"paragraph_id": "p-006", "operation": "delete", "reason": "精简"},
            {"paragraph_id": "p-008", "operation": "delete", "reason": "精简"},
        ]
    )
    result = apply_paragraph_patch(ARTICLE, payload)
    assert result.rolled_back is False
    assert any(item.code == "delete_budget_exceeded" for item in result.rejected)
    assert result.content.count("## ") == ARTICLE.count("## ")
    assert len(result.content) > len(ARTICLE) * 0.7


def test_structure_contains_duplicate_heading_is_blocker():
    duplicated = (
        "## 开头\n\n开头正文，交代问题与读者收益。\n\n"
        "## 结论\n\n第一段结论。\n\n"
        "## 结论\n\n第二段结论。\n"
    )
    report = analyze_structure_quality(duplicated)
    codes = {(item.code, item.severity) for item in report.issues}
    assert ("heading_hierarchy", "blocker") in codes


def test_heading_body_mismatch_is_reported():
    mismatched = """## 十分钟验证清单

更麻烦的是设置。缩进、保存即格式化、终端 shell、主题、键位映射散落在配置里，迁一次就是半天。

## 结论

先装上跑一遍，再决定要不要替换主力工具。
"""
    report = analyze_structure_quality(mismatched)
    assert any(item.code == "heading_body_mismatch" for item in report.issues)


def test_sampling_is_stale_detects_legacy_records():
    legacy = [
        {"path": "src/main.rs", "chars": 1200, "excerpt": "fn main()"},
        {"path": "README.md", "chars": 3000},
    ]
    assert sampling_is_stale(legacy) is True
    refreshed = [
        {"path": "src/main.rs", "chars": 1200, "content": "fn main() {}"},
    ]
    assert sampling_is_stale(refreshed) is False
    assert sampling_is_stale([]) is False


def test_labeled_inference_is_not_a_fact_blocker():
    from mediaflow.generation.schemas import QualityClaim
    from mediaflow.generation.stages.validation import _claim_issues

    issues = _claim_issues(
        [
            QualityClaim(
                text="这个设计真正解决的是迁移成本（推断）",
                status="overclaimed",
            ),
            QualityClaim(text="实测启动耗时 50%", status="overclaimed"),
        ]
    )
    severities = {issue.code: issue.severity for issue in issues}
    assert severities["labeled_inference"] == "suggestion"
    assert severities["overclaimed_claim"] == "blocker"


def test_source_prefix_is_capped_and_diversified():
    from mediaflow.evidence import EvidenceStore
    from mediaflow.evidence.models import (
        EvidenceItem,
        EvidenceType,
        VerificationStatus,
    )
    from mediaflow.generation.editorial_engine import refine_source_qualification

    store = EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-source",
                content="def build_index():\n    return 'hnsw'",
                claim="源码实现：build_index 使用 HNSW 索引（src/index.py:1-2）",
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                file_path="src/index.py",
                verification_status=VerificationStatus.VERIFIED,
            )
        ]
    )
    content = "\n\n".join(
        f"## 小节 {index}\n\nbuild_index 使用 HNSW 索引，返回结果供检索使用。"
        for index in range(1, 7)
    )
    result = refine_source_qualification(content, store)
    prefixes = ["源码显示", "从源码看", "源码里能看到", "代码里显示"]
    inserted = sum(result.content.count(prefix) for prefix in prefixes)
    assert inserted <= 3
    assert result.content.count("源码显示") == 1


def test_claim_with_evidence_tokens_needs_confirmation_not_blocker():
    from mediaflow.evidence import EvidenceStore
    from mediaflow.evidence.models import EvidenceItem, EvidenceType
    from mediaflow.generation.schemas import QualityClaim
    from mediaflow.generation.stages.validation import _claim_issues

    store = EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-0040",
                content='{"engines": {"rscodeWasm": ">=1.0.0"}}',
                claim="扩展 package.json 声明 rscodeWasm 入口",
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                file_path="extensions/examples/rust/package.json",
            )
        ]
    )
    issues = _claim_issues(
        [
            QualityClaim(
                text="Rust 示例通过 rscodeWasm 声明 WASM 扩展入口",
                status="unsupported",
            ),
            QualityClaim(
                text="Rust 示例通过 turboWasm 声明入口",
                status="unsupported",
            ),
        ],
        store,
    )
    severities = {issue.code: issue.severity for issue in issues}
    assert severities["claim_needs_confirmation"] == "warning"
    assert severities["unsupported_claim"] == "blocker"


def test_normalize_repairs_unclosed_bold_and_keeps_code_fence():
    from mediaflow.markdown.normalizer import normalize_markdown

    text = (
        "## 一\n\n"
        "但它足以帮你建立预期：**RSCode 当前不是 VS Code 全量替代。\n\n"
        "```bash\necho '**unclosed'\n```\n"
    )
    result = normalize_markdown(text)
    assert "**RSCode" not in result.normalized
    assert "RSCode 当前不是 VS Code 全量替代。" in result.normalized
    assert "echo '**unclosed'" in result.normalized
    assert any(change.kind == "unclosed_bold" for change in result.changes)


def test_structural_internal_id_leak_gets_deterministic_fix():
    from mediaflow.generation.schemas import QualityIssue
    from mediaflow.quality.engine import build_fix_tasks

    _issues, tasks = build_fix_tasks(
        [
            QualityIssue(
                category="structural",
                code="internal_id_leak",
                severity="blocker",
                location="第 15 行",
                message="正文泄漏内部标识「ev-0019」",
                fix_suggestion="删除内部 ID",
            )
        ]
    )
    assert [task.action for task in tasks] == ["remove_internal_ids"]


def test_normalize_drops_empty_sections():
    from mediaflow.markdown.normalizer import normalize_markdown

    text = "# 标题\n\n## 一\n\n正文一。\n\n## 空章节\n\n## 二\n\n正文二。\n"
    result = normalize_markdown(text)
    assert "## 空章节" not in result.normalized
    assert "## 一" in result.normalized and "## 二" in result.normalized
    assert [c.kind for c in result.changes].count("empty_section") == 1

    deeper = "## 新章节\n\n#### 直接跳到 H4\n\n正文。\n"
    assert "## 新章节" in normalize_markdown(deeper).normalized


def test_writing_profile_does_not_force_word_range():
    from mediaflow.generation.schemas import TaskConfig
    from mediaflow.generation.writing_profiles import apply_writing_profile

    quick = apply_writing_profile(
        TaskConfig(manual_text="素材", writing_profile="quick_take")
    )
    assert quick.writing_profile == "quick_take"
    # 字数由用户决定：形态档不再把 free 改成 800-1300 区间
    assert quick.word_mode in ("", "free")
    assert (quick.word_min, quick.word_max) == (0, 0)

    default = apply_writing_profile(TaskConfig(manual_text="素材"))
    assert default.writing_profile == "deep_review"
    assert default.word_mode in ("", "free")


def test_drafting_cleanup_demotes_headings_and_drops_meta_narration():
    from mediaflow.generation.stages.writing import (
        demote_section_headings,
        strip_meta_narration,
    )

    body = "## 小节标题\n\n这一章先讲清楚背景。扩展已经能跑通，返回 42。\n\n具体细节我会放到下一章讲。"
    cleaned = strip_meta_narration(demote_section_headings(body))
    assert "\n## 小节标题" not in cleaned
    assert "### 小节标题" in cleaned
    assert "这一章先讲清楚背景" not in cleaned
    assert "具体细节我会放到下一章讲" not in cleaned
    assert "返回 42" in cleaned


def test_heading_guard_blocks_cross_section_rewrite():
    from mediaflow.generation.schemas import ArticleOutline, OutlineSection
    from mediaflow.generation.stages.writing import guard_heading_rewrites

    outline = ArticleOutline(
        title="标题",
        sections=[
            OutlineSection(
                id="sec-1",
                index=1,
                section_title="它是什么",
                section_role="positioning",
                reader_question="这是什么",
            ),
            OutlineSection(
                id="sec-2",
                index=2,
                section_title="扩展接入跑通到什么程度",
                section_role="core_highlight",
                reader_question="跑到哪一步",
            ),
        ],
    )
    content = "## 它是什么\n\n它不是 VS Code 兼容层，只面向自身扩展生态。\n\n## 怎么做\n\n正文。"
    payload = {
        "edits": [
            {
                "paragraph_id": "p-001",
                "operation": "rewrite_heading",
                "after": "## 扩展接入跑通到什么程度",
                "reason": "更具体",
            },
            {
                "paragraph_id": "p-005",
                "operation": "rewrite_heading",
                "after": "## 它到底是什么",
                "reason": "同义改写",
            },
        ]
    }
    guarded, notes = guard_heading_rewrites(payload, content, outline)
    kept = [item["after"] for item in guarded["edits"]]
    assert "## 扩展接入跑通到什么程度" not in kept
    assert notes


def test_number_unit_aliases_are_bidirectional():
    from mediaflow.quality.deterministic import _number_unit_supported

    corpus = "Comment took 5.3 s before this rule and 13 ms after."
    assert _number_unit_supported("13", "毫秒", corpus) == (True, True)
    assert _number_unit_supported("5.3", "秒", corpus) == (True, True)
    assert _number_unit_supported("13", "秒", corpus) == (True, False)


def test_command_tokens_from_source_evidence_are_partially_verified():
    from mediaflow.evidence import EvidenceStore
    from mediaflow.evidence.models import EvidenceItem, EvidenceType
    from mediaflow.quality.actionability import _EvidenceCorpus, _verify_command

    store = EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-0002",
                content='let developer = std::process::Command::new("xcode-select").arg("-p").output();',
                claim="读取 Xcode 路径",
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                file_path="native/crates/app/build.rs",
            )
        ]
    )
    status, ids, note = _verify_command("xcode-select -p", _EvidenceCorpus(store))
    assert status == "unverified"
    assert ids == ["ev-0002"]
    assert "核对" in note


async def test_quick_take_profile_rewrites_whole_article(client, scripted_provider):
    from tests.test_generation_pipeline import MANUAL_TEXT, wait_job

    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 1200,
            "platform": "wechat",
            "article_type": "project_recommendation",
            "writing_profile": "quick_take",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    calls = scripted_provider.calls
    assert calls.count("gen_quick_take_rewrite") == 1
    assert calls.count("gen_editorial_revision") == 0
    content = job["artifacts"]["editorial_revision"]["content"]
    import re

    headings = re.findall(r"^##\s+(.+)$", content, re.MULTILINE)
    assert 3 <= len(headings) <= 8
    assert len(set(headings)) == len(headings)
    assert "上一章" not in content and "下一章" not in content


class _StaticRuntime:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls: list[str] = []

    async def complete_json(self, prompt_id, variables):
        self.calls.append(prompt_id)
        return self.payload, {"prompt_id": prompt_id}


def _quick_take_inputs(rewrite: str):
    from types import SimpleNamespace

    from mediaflow.generation.fact_ledger import extract_fact_signals
    from mediaflow.generation.schemas import (
        ArticleOutline,
        AuthorProfile,
        EditorialBrief,
        FactLedgerEntry,
        PlatformProfile,
        TaskConfig,
    )
    from mediaflow.generation.stages.writing import _run_quick_take_rewrite

    config = TaskConfig(
        manual_text="素材", target_words=1200, writing_profile="quick_take"
    )
    brief = EditorialBrief(
        target_reader="想了解工具的开发者",
        reader_problem="工具太多不好选",
        reader_payoff="十分钟内做出判断",
        core_message="这个项目值得试",
        article_angle="从实际使用出发",
        hook="打开项目只要 0.9 秒",
    )
    claim = "打开项目 0.9 秒，内存占用 169 MB"
    draft_text = f"## 开场\n\n{claim}。\n\n## 判断\n\n值得一试。"
    ledger = [
        FactLedgerEntry(
            fact_id="fact-1",
            original_claim=claim,
            evidence_ids=[],
            criticality="critical",
            allowed_rewrites=[],
            section_id="sec-1",
            paragraph_index=1,
            **extract_fact_signals(claim),
        )
    ]
    runtime = _StaticRuntime({"title": "重写标题", "content": rewrite})
    return dict(
        fn=_run_quick_take_rewrite,
        inputs=SimpleNamespace(
            author_profile=AuthorProfile(),
            platform_profile=PlatformProfile(key="wechat", label="微信公众号"),
        ),
        runtime=runtime,
        config=config,
        draft=SimpleNamespace(sections=[]),
        outline=ArticleOutline(sections=[]),
        brief=brief,
        store=SimpleNamespace(
            items=[], claims_by_section=lambda *args, **kwargs: []
        ),
        ledger=ledger,
        current_content=draft_text,
        current_title="原稿标题",
    )


_QT_BLOCK = (
    "这一节先说一个具体场景：项目打开只要 0.9 秒，内存占用 169 MB，"
    "和传统 IDE 动辄几秒的启动等待形成明显对比，日常切换项目不再被等待打断，"
    "长时间写代码也不会因为后台索引把机器拖慢。"
    "这类差异不是营销话术，而是直接决定你每天要不要等它加载。"
)


def _qt_rewrite(headings: list[str], *, extra: str = "") -> str:
    body = "\n\n".join(f"## {title}\n\n{_QT_BLOCK}" for title in headings)
    return f"{body}{extra}"


async def test_quick_take_rewrite_returns_report_for_compliant_output():
    rewrite = _qt_rewrite(
        ["开场钩子", "核心对比", "上手三步", "为什么快", "我的判断", "适合谁"]
    )
    kwargs = _quick_take_inputs(rewrite)
    fn = kwargs.pop("fn")
    report = await fn(**kwargs)
    assert report is not None
    assert report.title == "重写标题"
    assert len(report.changes) == 1
    assert report.task_results[0].task == "quick_take_rewrite"
    assert "0.9 秒" in report.content


async def test_quick_take_rewrite_does_not_limit_length():
    short = _qt_rewrite(["开场钩子", "核心对比", "上手三步", "我的判断"])
    kwargs = _quick_take_inputs(short)
    fn = kwargs.pop("fn")
    report = await fn(**kwargs)
    assert report is not None
    assert report.task_results[0].status == "success"


async def test_quick_take_rewrite_rejects_duplicate_headings():
    rewrite = _qt_rewrite(
        ["开场钩子", "核心对比", "核心对比", "为什么快", "我的判断"]
    )
    kwargs = _quick_take_inputs(rewrite)
    fn = kwargs.pop("fn")
    assert await fn(**kwargs) is None


async def test_quick_take_rewrite_rejects_invented_numbers():
    rewrite = _qt_rewrite(
        ["开场钩子", "核心对比", "上手三步", "为什么快", "我的判断"],
        extra=(
            "\n\n## 性能实测\n\n"
            "我实测打开大仓库只要 0.2 秒，内存占用 42 MB，比官方数字好得多。"
        ),
    )
    kwargs = _quick_take_inputs(rewrite)
    fn = kwargs.pop("fn")
    assert await fn(**kwargs) is None


async def test_quick_take_rewrite_flags_missing_critical_facts():
    rewrite = _qt_rewrite(
        ["开场钩子", "核心对比", "上手三步", "为什么快", "我的判断", "适合谁"]
    ).replace("0.9 秒", "很快").replace("169 MB", "占用不高")
    kwargs = _quick_take_inputs(rewrite)
    fn = kwargs.pop("fn")
    report = await fn(**kwargs)
    assert report is not None
    assert report.task_results[0].status == "partial"
    assert any("关键事实" in note for note in report.notes)


def test_quality_fix_cannot_bloat_beyond_user_word_limit():
    from mediaflow.generation.schemas import TaskConfig
    from mediaflow.generation.stages.validation import _profile_budget_overflow

    before = "## 一\n\n" + "这是一个可核对的事实。" * 60
    bloated = before + "补充说明。" * 400
    ranged = TaskConfig(
        writing_profile="quick_take",
        word_mode="range",
        word_min=800,
        word_max=1300,
    )
    assert _profile_budget_overflow(before, bloated, ranged)
    assert not _profile_budget_overflow(before, before + "补充。", ranged)
    # 用户没设字数（默认 free）时不拦截长度
    free = TaskConfig(writing_profile="quick_take", target_words=1200)
    assert not _profile_budget_overflow(before, bloated, free)


def test_fixed_opening_defaults_and_toggles():
    from mediaflow.generation.profiles import DEFAULT_AUTHOR_PROFILE, profile_from_settings
    from mediaflow.generation.text import apply_fixed_brand, brand_report

    assert "小奏技术" in DEFAULT_AUTHOR_PROFILE["fixed_opening"]
    profile = profile_from_settings(None)
    assert profile.opening_enabled is True

    content = "## 用法\n\n正文第一段。\n\n## 结论\n\n值得试。"
    branded = apply_fixed_brand(content, profile)
    assert branded.count(profile.fixed_opening) == 1
    lines = [line.strip() for line in branded.splitlines() if line.strip()]
    assert lines[0] == f"> {profile.fixed_opening}"
    assert lines[1] == "## 用法"
    # 幂等：重复应用不重复插入
    assert apply_fixed_brand(branded, profile).count(profile.fixed_opening) == 1
    report = brand_report(branded, profile)
    assert report["opening_applied"] is True
    assert report["opening_mentions"] == 1

    disabled = profile.model_copy(update={"opening_enabled": False})
    assert profile.fixed_opening not in apply_fixed_brand(content, disabled)


def test_reference_policy_collapses_github_repo_links():
    from mediaflow.evidence.models import (
        EvidenceItem,
        EvidenceStore,
        EvidenceType,
        VerificationStatus,
    )
    from mediaflow.research.engine import attach_reference_section

    items = [
        EvidenceItem(
            evidence_id="ev-1",
            source_id="src-1",
            source_url="https://github.com/rokartur/rscode",
            citation_url="https://github.com/rokartur/rscode/blob/ba9/src/main.rs#L1-L9",
            file_path="src/main.rs",
            content="fn main() {}",
            claim="入口在 src/main.rs",
            evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
            verification_status=VerificationStatus.VERIFIED,
            confidence=0.9,
            line_range=(1, 9),
            collected_at="2026-01-01T00:00:00Z",
        ),
        EvidenceItem(
            evidence_id="ev-2",
            source_id="src-1",
            source_url="https://github.com/rokartur/rscode",
            citation_url="https://github.com/rokartur/rscode/blob/ba9/README.md#L1-L3",
            file_path="README.md",
            content="# rscode",
            claim="README 介绍",
            evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
            verification_status=VerificationStatus.VERIFIED,
            confidence=0.9,
            line_range=(1, 3),
            collected_at="2026-01-01T00:00:00Z",
        ),
    ]
    store = EvidenceStore(items=items)
    auto = attach_reference_section(
        "## 一\n\n正文", store, evidence_ids=["ev-1", "ev-2"], policy="auto"
    )
    assert auto.count("- [rokartur/rscode](https://github.com/rokartur/rscode)") == 1
    assert "blob" not in auto
    detailed = attach_reference_section(
        "## 一\n\n正文", store, evidence_ids=["ev-1", "ev-2"], policy="detailed"
    )
    assert "blob" in detailed


def test_fixed_opening_is_first_line_when_body_starts_with_hook():
    from mediaflow.generation.profiles import profile_from_settings
    from mediaflow.generation.text import apply_fixed_brand

    profile = profile_from_settings(None)
    content = "先抛一个钩子段落。\n\n## 小节\n\n正文。"
    branded = apply_fixed_brand(content, profile)
    lines = [line.strip() for line in branded.splitlines() if line.strip()]
    assert lines[0] == f"> {profile.fixed_opening}"
    assert lines[1] == "## 小节"
    assert branded.count(profile.fixed_opening) == 1


def test_fixed_opening_dedupes_model_variant_line():
    from mediaflow.generation.profiles import profile_from_settings
    from mediaflow.generation.text import apply_fixed_brand, brand_report

    profile = profile_from_settings(None)
    variant = profile.fixed_opening + "。"
    content = f"{variant}\n\n钩子段落。\n\n## 小节\n\n正文。"
    branded = apply_fixed_brand(content, profile)
    assert branded.count("大家好，这里是") == 1
    assert branded.splitlines()[0] == f"> {profile.fixed_opening}"
    assert brand_report(branded, profile)["opening_mentions"] == 1


def test_quick_take_rewrite_dedupes_repeated_attribution_openers():
    from mediaflow.generation.stages.writing import _normalize_quick_take

    raw = (
        "源码显示，示例扩展注册了命令。\n\n"
        "源码显示，缩进测试覆盖两种语言。\n\n"
        "项目 README 介绍，项目是 Rust 写的。\n\n"
        "README 里写着，项目支持三种扩展。\n\n"
        "## 小节\n\n正文。"
    )
    cleaned = _normalize_quick_take(raw)
    attribution_lines = [
        line
        for line in cleaned.splitlines()
        if line.startswith(("源码显示", "项目 README", "README 里写着"))
    ]
    assert len(attribution_lines) == 2
    assert "缩进测试覆盖两种语言" in cleaned
    assert "项目支持三种扩展" in cleaned


async def test_quick_take_rewrite_accepts_long_article_without_trimming():
    long_block = _QT_BLOCK * 3
    sections = "\n\n".join(
        f"## {title}\n\n{long_block}" for title in ["开场", "定位", "亮点", "对比", "上手", "判断"]
    )
    kwargs = _quick_take_inputs(sections)
    fn = kwargs.pop("fn")
    report = await fn(**kwargs)
    assert report is not None
    assert report.task_results[0].status == "success"
    assert "最短版本" not in " ".join(report.notes)


def test_structure_regression_rejects_new_duplicate_paragraphs():
    from mediaflow.generation.stages.validation import _structure_regression

    before = "## 一\n\n第一段结论。\n\n## 二\n\n第二段结论。"
    after = before + "\n\n第一段结论。"
    assert "重复段落" in _structure_regression(before, after)
    assert _structure_regression(before, before + "\n\n新增的第三段。") == ""


def test_quick_take_normalizer_merges_caveats_and_splits_long_paragraphs():
    from mediaflow.generation.stages.writing import _normalize_quick_take

    long_para = "这是一句用来测试长段落拆分的话。" * 12
    raw = (
        f"## 数据\n\n{long_para}\n\n"
        "素材里没有给出与 VS Code 的实际兼容性测试结果。\n\n"
        "## 结论\n\n素材里没有给出与 VS Code 的实际兼容性测试结果。值得先小范围验证。"
    )
    cleaned = _normalize_quick_take(raw)
    assert cleaned.count("没有给出与") == 1
    assert cleaned.count("实际兼容性测试结果") == 1
    paragraphs = [item for item in cleaned.split("\n\n") if item.strip()]
    body_paragraphs = [item for item in paragraphs if not item.startswith("#")]
    assert max(len(item) for item in body_paragraphs) <= 130


def test_punctuation_and_tech_terms_helpers():
    from mediaflow.markdown.normalizer import (
        normalize_chinese_punctuation,
        strip_inline_reference_lines,
        strip_paragraph_end_punctuation,
        wrap_tech_terms,
    )

    text = "VS Code 用 Electron 开发,性能一般. \n\n```\nVS Code code\n```\n\n参考来源：[x](https://github.com/a/b)"
    wrapped = wrap_tech_terms(text)
    assert "`VS Code`" in wrapped and "`Electron`" in wrapped
    assert "```\nVS Code code\n```" in wrapped
    assert "参考来源：[x](https://github.com/a/b)" in wrapped
    assert normalize_chinese_punctuation("中文,句子.") == "中文，句子。"
    fixed = strip_paragraph_end_punctuation("第一段结尾有句号。\n\n## 标题\n\n- 列表项。")
    assert fixed.splitlines()[0] == "第一段结尾有句号"
    assert fixed.splitlines()[-1] == "- 列表项。"
    stripped = strip_inline_reference_lines("正文。\n\n参考来源：[rokartur/rscode](https://github.com/x)\n\n## 参考来源")
    assert "参考来源：[" not in stripped
    assert "## 参考来源" in stripped


def test_reference_section_duplicate_is_reported():
    from mediaflow.quality.deterministic import analyze_structure_quality

    text = "## 结论\n\n值得试。\n\n参考来源：[rokartur/rscode](https://github.com/rokartur/rscode)\n\n## 参考来源\n\n- [rokartur/rscode](https://github.com/rokartur/rscode)"
    report = analyze_structure_quality(text)
    codes = {issue.code for issue in report.issues}
    assert "reference_section_duplicate" in codes


def test_fixed_opening_removes_model_rewritten_greeting_variant():
    from mediaflow.generation.profiles import profile_from_settings
    from mediaflow.generation.text import apply_fixed_brand

    profile = profile_from_settings(None)
    content = (
        "## 标题\n\n"
        "（我是**小奏技术**，觉得文章不错可以点个赞和关注）\n\n"
        "正文第一段。"
    )
    branded = apply_fixed_brand(content, profile)
    assert branded.count("小奏技术") == 1
    assert "（我是" not in branded
    lines = [line.strip() for line in branded.splitlines() if line.strip()]
    assert lines[0] == f"> {profile.fixed_opening}"
    assert lines[1] == "## 标题"


def test_paragraph_end_punctuation_stripped_after_long_paragraph_split():
    from mediaflow.generation.stages.writing import _normalize_quick_take

    long_para = "".join(
        f"第{index}句用来把段落撑长以便触发拆分吗？" for index in range(1, 9)
    )
    raw = f"## 小节\n\n{long_para}\n\n## 结论\n\n值得试。"
    cleaned = _normalize_quick_take(raw)
    paragraphs = [
        item
        for item in cleaned.split("\n\n")
        if item.strip() and not item.startswith(("#", "!["))
    ]
    assert paragraphs
    for paragraph in paragraphs:
        assert paragraph[-1] not in "。！？!?；;：:，,、."


def test_quick_take_dedupes_sentences_repeated_across_sections():
    from mediaflow.generation.stages.writing import _normalize_quick_take

    raw = (
        "## 亮点\n\n"
        "`build.rs` 在构建期生成 VS Code 资源，说明工程投入。新增事实在这里\n\n"
        "## 设计\n\n"
        "`build.rs` 在构建期生成 VS Code 资源，说明工程投入。另一条独立信息\n"
    )
    cleaned = _normalize_quick_take(raw)
    assert cleaned.count("在构建期生成") == 1
    assert "另一条独立信息" in cleaned
