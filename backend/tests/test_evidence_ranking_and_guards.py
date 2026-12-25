"""证据决策相关度排序、硬 token 事实核验、重复检测降噪与配图筛选的回归测试。"""

from __future__ import annotations

from mediaflow.evidence import (
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
    extract_readme,
)
from mediaflow.evidence.ranking import evidence_relevance, key_decision_facts, rank_store
from mediaflow.generation.editorial_engine import detect_duplicate_viewpoints
from mediaflow.generation.schemas import (
    ImagePlanReport,
    PlannedImage,
    QualityClaim,
)
from mediaflow.generation.stages.images import _exclusion_reason, insert_planned_images
from mediaflow.generation.stages.validation import (
    _claim_issues,
    _hard_claim_tokens,
    _missing_hard_tokens,
    _normalize_presence,
)
from mediaflow.generation.text import render_evidence_digest, render_evidence_list


def _item(
    evidence_id: str,
    claim: str,
    *,
    content: str = "",
    evidence_type: EvidenceType = EvidenceType.OFFICIAL_CLAIM,
    file_path: str = "README.md",
    tags: tuple[str, ...] = (),
    metadata: dict | None = None,
) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=evidence_id,
        source_id="src-1",
        source_url="https://github.com/demo/app",
        file_path=file_path,
        content=content or claim,
        claim=claim,
        evidence_type=evidence_type,
        verification_status=VerificationStatus.UNVERIFIED,
        confidence=0.6,
        tags=list(tags),
        metadata=metadata or {},
        collected_at="2026-01-01T00:00:00Z",
    )


def _decision_store() -> EvidenceStore:
    return EvidenceStore(
        items=[
            _item(
                "ev-build",
                "源码实现：build_script 生成图标与本地化资源（build.rs:1-20）",
                content='fn main() { println!("cargo:rerun-if-changed=build.rs"); }',
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                file_path="build.rs",
            ),
            _item(
                "ev-ci",
                "项目方声称：CI 在 macOS 与 Windows 上运行测试",
                file_path=".github/workflows/ci.yml",
            ),
            _item(
                "ev-positioning",
                "项目方声称（官方定位）：把 VS Code 重写在 Rust 里，保留原有扩展与快捷键",
                content="The IDE you know, rebuilt in Rust. Use your VS Code extensions and keybindings.",
                tags=("positioning", "readme", "official"),
                metadata={"positioning": True},
            ),
            _item(
                "ev-install",
                "项目方声称：可从 Open VSX 安装扩展，或下载 macOS 安装包",
                tags=("install",),
            ),
            _item(
                "ev-exclude",
                "项目方声称：按设计不做 AI 功能、不接入微软服务与 telemetry，这是明确限制",
                tags=("limitation",),
            ),
            _item(
                "ev-bench",
                "项目方声称：release notes benchmark 显示启动 5.3s 降到 13ms，覆盖率 156 parts",
                tags=("benchmark",),
            ),
        ]
    )


def test_evidence_ranking_prefers_decision_facts_over_build_scripts():
    store = _decision_store()
    scores = {item.evidence_id: evidence_relevance(item) for item in store.items}
    # 构建脚本/CI 配置这类实现杂活必须排在定位、安装、排除项、基准之后
    for decision_id in ("ev-positioning", "ev-install", "ev-exclude", "ev-bench"):
        assert scores[decision_id] > scores["ev-build"]
        assert scores[decision_id] > scores["ev-ci"]

    ranked = rank_store(store, limit=4)
    ranked_ids = [item.evidence_id for item in ranked]
    assert "ev-positioning" in ranked_ids
    assert "ev-build" not in ranked_ids
    assert "ev-ci" not in ranked_ids

    key_ids = [item.evidence_id for item in key_decision_facts(store, limit=8)]
    assert {"ev-positioning", "ev-install", "ev-exclude"} <= set(key_ids[:4])
    assert "ev-build" not in key_ids

    # 渲染清单同样按相关度排序：排在前面的不再是构建脚本
    listing = render_evidence_list(store, limit=3, excerpt_chars=120)
    assert "ev-build" not in listing
    assert "ev-ci" not in listing
    assert listing.index("ev-install") < listing.index("ev-exclude")
    digest = render_evidence_digest(store, limit=4, chars=80)
    assert "ev-build" not in digest
    # 定位条目展示 README 首屏原文，而不是只有一句 claim
    assert "rebuilt in Rust" in digest or "定位" in digest


def test_readme_image_alt_metrics_become_evidence_claims():
    readme = (
        "# demo/app\n\n"
        "## Progress\n\n"
        "![661 of 685 items done. 419 of the 442 parts translated](docs/progress.svg)\n\n"
        '<img alt="7309 of 7866 detected UI sites" src="docs/sites.svg" />\n\n'
        "![badge](docs/badge.svg)\n"
    )
    extraction = extract_readme(readme)
    metric_claims = [
        claim for claim in extraction.claims if claim.metadata.get("image_alt")
    ]
    texts = [claim.text for claim in metric_claims]
    assert any("661 of 685" in text for text in texts)
    assert any("7309 of 7866" in text for text in texts)
    # 纯徽章 alt（无数字）不当作指标声明
    assert not any(text.strip() == "badge" for text in texts)
    for claim in metric_claims:
        assert claim.kind == "metric"
        assert claim.has_metrics is True
        assert claim.section == "Progress"
        assert claim.metadata.get("image_url")
        assert claim.line_range[0] == claim.line_range[1]


def test_hard_token_claim_checks_distinguish_fabrication_from_scope_wording():
    store = EvidenceStore(
        items=[
            _item(
                "ev-1",
                "项目方声称：已发布到 Open VSX，累计 1,234 次下载，覆盖 156 个部件",
                content="Available on Open VSX. 1,234 downloads. 156 of 442 parts translated.",
            )
        ]
    )
    # 归一化：忽略空白、千分位逗号与大小写
    assert _normalize_presence("1,234 次") == "1234次"
    tokens = _hard_claim_tokens("已发布到 Open VSX，累计 1,234 次下载")
    assert "Open VSX" in tokens or "Open" in tokens or "VSX" in tokens
    assert "1,234" in tokens
    assert _missing_hard_tokens(["1,234"], store, ["ev-1"]) == []
    assert _missing_hard_tokens(["9,999"], store, ["ev-1"]) == ["9,999"]

    issues = _claim_issues(
        [
            QualityClaim(text="累计下载 9,999 次，覆盖 156 个部件", status="unsupported"),
            QualityClaim(text="它比 VS Code 快 3 倍", status="unsupported", evidence_ids=["ev-1"]),
            QualityClaim(
                text="按设计不做 AI 功能，Open VSX 上可安装",
                status="overclaimed",
                evidence_ids=["ev-1"],
            ),
            QualityClaim(text="我判断它更适合追求启动速度的开发者", status="unsupported"),
        ],
        store,
    )
    by_text = {issue.excerpt: issue for issue in issues}
    fabricated = by_text["累计下载 9,999 次，覆盖 156 个部件"]
    assert fabricated.code == "unsupported_claim"
    assert fabricated.severity == "blocker"
    assert fabricated.revision_status == "open"
    assert "9,999" in fabricated.message

    # 硬 token 能在证据里逐字找到：降级为 warning（可自动修订/人工确认），不再当编造 blocker
    scope = by_text["按设计不做 AI 功能，Open VSX 上可安装"]
    assert scope.code == "overclaimed_claim"
    assert scope.severity == "warning"
    assert scope.revision_status == "open"

    labeled = by_text["我判断它更适合追求启动速度的开发者"]
    assert labeled.code == "labeled_inference"
    assert labeled.severity == "suggestion"

    # 没有任何硬 token 的陈述仍按模型结论保守处理为 blocker
    bare = _claim_issues(
        [QualityClaim(text="它比传统方案好用很多", status="unsupported")], store
    )
    assert bare[0].severity == "blocker"


def test_reference_section_and_bare_url_lines_do_not_count_as_duplicate_viewpoints():
    content = (
        "## 核心亮点\n\n"
        "这个工具把编辑器核心换成 Rust，冷启动和搜索响应都明显更快，适合经常开大项目的开发者。\n\n"
        "## 上手步骤\n\n"
        "先在扩展市场安装对应插件，再打开已有项目按提示完成首次配置，几分钟内就能验证核心体验。\n\n"
        "## 参考来源\n\n"
        "https://github.com/demo/app\n"
        "https://github.com/demo/app\n"
        "项目地址：https://github.com/demo/app\n"
    )
    assert detect_duplicate_viewpoints(content) == []

    # 正文真的重复时仍要报出来，且不会把参考来源区算进重复
    repeated = (
        "## 核心亮点\n\n"
        "这个工具把编辑器核心换成 Rust，冷启动和搜索响应都明显更快，适合经常开大项目的开发者。\n\n"
        "## 技术解释\n\n"
        "这个工具把编辑器核心换成 Rust，冷启动和搜索响应都明显更快，适合经常开大项目的开发者。\n\n"
        "## 参考来源\n\n"
        "https://github.com/demo/app\n"
    )
    findings = detect_duplicate_viewpoints(repeated)
    assert findings
    assert all("参考来源" not in finding.first_location for finding in findings)
    assert all("参考来源" not in finding.second_location for finding in findings)


def test_hero_banner_excluded_from_body_images_and_alt_fallback_is_section_scoped():
    assert (
        _exclusion_reason(
            url="https://example.com/banner.png",
            alt="项目横幅",
            source_path="README.md",
            role="HERO",
            kind="image",
        )
        == "项目横幅/封面图不占正文配图位"
    )

    plan = ImagePlanReport(
        items=[
            PlannedImage(
                image_id="img-1",
                url="https://example.com/shot.png",
                local_url="/media/images/shot.png",
                alt="",
                role="SCREENSHOT",
                source_path="README.md",
                target_section_title="核心亮点",
                target_section_index=1,
                included=True,
            )
        ],
        included_count=1,
    )
    content = "## 核心亮点\n\n这一节讲核心亮点。\n\n## 推荐结论\n\n值得试。"
    result = insert_planned_images(content, plan)
    assert "![核心亮点 相关配图](/media/images/shot.png)" in result
    assert "项目界面预览" not in result
