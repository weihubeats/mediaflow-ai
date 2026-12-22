#!/usr/bin/env python3
"""OpenIDEA 真实仓库 Evidence Engine 验收脚本。

用法（在仓库根目录执行）：
    backend/.venv/bin/python scripts/openidea_evidence_acceptance.py

流程（真实网络抓取 GitHub 仓库，不做任何 mock）：
1. GitHubProvider.fetch 抓取 l0ng-ai/openidea（README + 目录树 + 预算化源码采样）；
2. 素材层 MaterialCollection → 独立 Evidence Engine extract_evidence；
3. 核对：采样源码数量准确、关键模块可识别、README 无 HTML/JSX 垃圾 claim、
   官方性能数据保留为 official_claim/unverified、证据可追溯、无伪造实现结论；
4. 额外验证：0 源码模块时研究状态降级为 degraded 且明确「不代表项目没有实现」，
   模型强行把官方声明标成 source_finding 会被纠正、伪造 evidence_id 会被丢弃。
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from mediaflow.evidence import (  # noqa: E402
    EvidenceCoverage,
    EvidenceStore,
    EvidenceType,
    ResearchStatus,
    VerificationStatus,
    assess_research_status,
    extract_evidence,
)
from mediaflow.generation.context import StageInputView  # noqa: E402
from mediaflow.generation.schemas import Goal, TaskConfig  # noqa: E402
from mediaflow.generation.sources import material_file_from_record  # noqa: E402
from mediaflow.generation.stages.planning import (  # noqa: E402
    ResearchAnalysisStage,
    assess_research_areas,
)
from mediaflow.materials import (  # noqa: E402
    MaterialBundle,
    MaterialCollection,
    MaterialFile,
)
from mediaflow.sources.github.provider import GitHubProvider  # noqa: E402

REPO_URL = "https://github.com/l0ng-ai/openidea"
REPORT_PATH = REPO_ROOT / "docs" / "openidea-evidence-acceptance.json"

_GARBAGE_PATTERNS = (
    ("html_tag", re.compile(r"<[a-zA-Z/][^>]*>")),
    ("attr", re.compile(r"\b(?:href|src|srcset|alt|align|width|height)=")),
    ("markdown_image", re.compile(r"!\[[^\]]*\]\(")),
    ("badge", re.compile(r"shields\.io|badge", re.IGNORECASE)),
    # JSX 表达式（排除 ${name} 这类文档中的合法占位符）
    ("jsx_expression", re.compile(r"(?<!\$)\{[A-Za-z_][A-Za-z0-9_.]*(?:\.[A-Za-z_][A-Za-z0-9_]*|\([^)]*\))?\}")),
    ("mdx_import", re.compile(r"^\s*(?:import|export)\s+", re.MULTILINE)),
    ("front_matter", re.compile(r"^---\s*$|og:title|sidebarTitle", re.MULTILINE)),
    ("meta_line", re.compile(r"^(?:Topics|Tags|Keywords):", re.IGNORECASE)),
)


class _FabricatingRuntime:
    """故意返回伪造/越权结论的模型替身，验证研究阶段不会采信。"""

    def __init__(self, official_id: str) -> None:
        self.official_id = official_id
        self.calls: list[str] = []

    async def complete_json(self, prompt_key: str, variables: dict) -> tuple[dict, None]:
        self.calls.append(prompt_key)
        return (
            {
                "findings": [
                    {
                        "area": "performance_highlights",
                        "claim": "系统实测打开项目仅需 0.9 秒",
                        "evidence_ids": [self.official_id],
                        "kind": "source_finding",
                    },
                    {
                        "area": "core_features",
                        "claim": "源码实现了分布式索引",
                        "evidence_ids": ["ev-9999"],
                        "kind": "source_finding",
                    },
                ],
                "unknowns": [],
            },
            None,
        )


def _bundle_from_document(document, source_id: str) -> MaterialBundle:
    metadata = document.metadata if isinstance(document.metadata, dict) else {}
    analysis = metadata.get("analysis") if isinstance(metadata.get("analysis"), dict) else {}
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    summary = metadata.get("sampling_summary") if isinstance(metadata.get("sampling_summary"), dict) else {}
    raw_files = sampling.get("files") if isinstance(sampling.get("files"), list) else []
    files: list[MaterialFile] = []
    for raw in raw_files:
        record = material_file_from_record(raw)
        if record is not None:
            files.append(record)
    repository = {
        "project": analysis.get("project") or "",
        "project_type": analysis.get("project_type") or metadata.get("project_type") or "",
        "stacks": analysis.get("stacks") or metadata.get("stacks") or [],
        "branch": metadata.get("branch") or "",
        "commit_sha": metadata.get("commit_sha") or "",
        "collected_at": metadata.get("collected_at") or "",
        "sampling": {"summary": summary, "budget": sampling.get("budget") or {}},
        "modules": summary.get("modules") or [],
        "structure": analysis.get("structure") or {},
    }
    return MaterialBundle(
        source_id=source_id,
        title=document.title,
        url=document.original_url,
        source_type=document.source_type,
        author=document.author,
        description=document.description,
        commit_sha=str(metadata.get("commit_sha") or ""),
        branch=str(metadata.get("branch") or ""),
        collected_at=str(metadata.get("collected_at") or ""),
        content=document.content,
        markdown_content=document.markdown_content,
        files=files,
        repository=repository,
        document=metadata,
        metadata=metadata,
    )


def _garbage_claims(store: EvidenceStore) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for item in store.of_type(EvidenceType.OFFICIAL_CLAIM):
        for name, pattern in _GARBAGE_PATTERNS:
            if pattern.search(item.content):
                found.append(
                    {
                        "evidence_id": item.evidence_id,
                        "file_path": item.file_path,
                        "line_range": list(item.line_range or ()),
                        "pattern": name,
                        "content": item.content[:160],
                    }
                )
                break
    return found


async def run_acceptance() -> tuple[dict[str, Any], list[str]]:
    failures: list[str] = []

    def check(condition: bool, message: str) -> None:
        if not condition:
            failures.append(message)

    provider = GitHubProvider()
    document = await provider.fetch(REPO_URL)
    metadata = document.metadata
    summary = metadata.get("sampling_summary") or {}
    bundle = _bundle_from_document(document, source_id="openidea-live")
    store = extract_evidence(MaterialCollection(bundles=[bundle]))
    status, status_reasons = assess_research_status(store.coverage)

    usable_files = [f for f in bundle.files if f.usable]
    usable_source_files = [f for f in usable_files if f.category == "source"]
    usable_test_files = [f for f in usable_files if f.category == "test"]
    modules = summary.get("modules") or []
    module_names = [str(m.get("name") or "") for m in modules]

    # 1) 采样源码数量准确：summary / coverage / 实际可用文件三方一致
    check(
        store.coverage.sampled_source_file_count == len(usable_source_files),
        f"coverage.sampled_source_file_count={store.coverage.sampled_source_file_count} "
        f"!= 实际可用 source 文件 {len(usable_source_files)}",
    )
    if "sampled_source_files" in summary:
        check(
            summary["sampled_source_files"] == len(usable_source_files),
            f"summary.sampled_source_files={summary.get('sampled_source_files')} "
            f"!= 实际可用 source 文件 {len(usable_source_files)}",
        )
    check(usable_source_files, "没有采样到任何可用源码文件")
    check(
        all(f.allocated_budget > 0 and f.content.strip() for f in usable_files),
        "存在预算为 0 或空内容文件进入可用素材集合",
    )

    # 2) 关键模块可识别
    check(len(modules) >= 3, f"识别到的模块过少：{module_names}")
    check(
        any(name.startswith(("crates/", "src-tauri")) for name in module_names),
        f"未识别到预期关键模块（crates/*、src-tauri）：{module_names}",
    )

    # 3) README 无 HTML/JSX/徽章垃圾 claim
    garbage = _garbage_claims(store)
    check(not garbage, f"README/文档出现 HTML/JSX 垃圾 claim：{garbage[:3]}")

    # 4) 官方性能数据保留且只能是 official_claim + unverified
    official = store.of_type(EvidenceType.OFFICIAL_CLAIM)
    check(bool(official), "未提取到任何官方声明（official_claim）")
    check(
        all(item.verification_status == VerificationStatus.UNVERIFIED for item in official),
        "存在被标记为 verified/partial 的 official_claim",
    )
    metric_claims = [item for item in official if item.metadata.get("claim_kind") == "metric"]
    perf_claim = next(
        (
            item
            for item in official
            if "Window with the project" in item.content and "0.9 s" in item.content
        ),
        None,
    )
    check(perf_claim is not None, "README Benchmark 中的 0.9 s 性能数据未保留")
    check(
        len(metric_claims) >= 6,
        f"Benchmark 指标表格提取数量不足：{len(metric_claims)}",
    )
    if perf_claim is not None:
        check(
            perf_claim.evidence_type == EvidenceType.OFFICIAL_CLAIM
            and perf_claim.verification_status == VerificationStatus.UNVERIFIED,
            "性能数据被错误分类为非 official_claim/unverified",
        )
        check(
            "项目方声称" in perf_claim.claim,
            f"性能声明 claim 未标明项目方声称：{perf_claim.claim}",
        )
        check(
            perf_claim.file_path == "README.md" and perf_claim.line_range is not None,
            "性能声明缺少 README.md 文件路径/行号",
        )
        check(
            not any(
                item.evidence_type == EvidenceType.BENCHMARK_EVIDENCE
                and item.file_path == "README.md"
                for item in store.items
            ),
            "README 性能声明被错误归类为 benchmark_evidence",
        )

    # 5) 证据可追溯
    trace_issues: list[str] = []
    for item in store.items:
        if not item.source_id or not item.source_url or not item.commit_sha or not item.collected_at:
            trace_issues.append(f"{item.evidence_id} 缺少来源/commit/采集时间")
        if not item.content.strip() or not item.claim.strip():
            trace_issues.append(f"{item.evidence_id} 缺少内容或 claim")
        if item.evidence_type in (
            EvidenceType.SOURCE_IMPLEMENTATION,
            EvidenceType.TEST_EVIDENCE,
            EvidenceType.BENCHMARK_EVIDENCE,
        ):
            if not item.file_path or not item.line_range:
                trace_issues.append(f"{item.evidence_id} 缺少 file_path/line_range")
            elif item.file_path not in {f.path for f in usable_files}:
                trace_issues.append(f"{item.evidence_id} 引用了未采样文件 {item.file_path}")
            elif item.verification_status == VerificationStatus.VERIFIED and not item.file_path:
                trace_issues.append(f"{item.evidence_id} verified 但缺少 file_path")
    check(not trace_issues, f"证据溯源字段缺失：{trace_issues[:5]}")

    # 6) 无伪造实现结论：研究阶段纠正越权 kind、丢弃伪造 evidence_id
    research: dict[str, Any] = {}
    if perf_claim is not None:
        runtime = _FabricatingRuntime(perf_claim.evidence_id)
        inputs = StageInputView(
            {
                "task_config": TaskConfig(
                    manual_text="验收", goal=Goal.PROJECT_RECOMMENDATION, target_words=800
                ),
                "evidence_store": store,
            }
        )
        report = await ResearchAnalysisStage().run(inputs, runtime)
        by_claim = {finding.claim: finding for finding in report.findings}
        fabricated = by_claim.get("系统实测打开项目仅需 0.9 秒")
        check(fabricated is not None, "研究阶段丢弃了引用真实官方证据的发现")
        if fabricated is not None:
            check(
                fabricated.kind == "official_claim",
                f"官方声明被模型标成 source_finding 未被纠正：{fabricated.kind}",
            )
            check(
                fabricated.confidence <= 0.6,
                f"official_claim 置信度未限制：{fabricated.confidence}",
            )
        check(
            "源码实现了分布式索引" not in by_claim,
            "引用了伪造 evidence_id 的发现未被丢弃",
        )
        known = {item.evidence_id for item in store.items}
        check(
            all(eid in known for finding in report.findings for eid in finding.evidence_ids),
            "研究发现引用了不存在的 evidence_id",
        )
        research = {
            "status": report.status,
            "required_areas": report.required_areas,
            "findings": [
                {"area": f.area, "kind": f.kind, "confidence": f.confidence, "evidence_ids": f.evidence_ids}
                for f in report.findings
            ],
            "areas": [
                {"key": a.key, "status": a.status, "evidence_ids": a.evidence_ids, "note": a.note}
                for a in report.areas
            ],
        }
        perf_area = next((a for a in report.areas if a.key == "performance_highlights"), None)
        check(perf_area is not None, "缺少 performance_highlights 研究维度")
        if perf_area is not None:
            expected_status = "supported" if store.coverage.has_benchmark else "official_only"
            check(
                perf_area.status == expected_status,
                f"performance_highlights 状态应为 {expected_status}，实际 {perf_area.status}",
            )
            if perf_claim is not None:
                check(
                    perf_claim.evidence_id in perf_area.evidence_ids,
                    "performance_highlights 未保留官方性能声明证据 ID",
                )

    # 7) 0 源码模块场景：必须降级并明确不代表项目没有实现
    readme_only_files = [f for f in bundle.files if f.path.lower() == "readme.md"]
    readme_only_bundle = MaterialBundle(
        source_id="openidea-readme-only",
        title=bundle.title,
        url=bundle.url,
        source_type=bundle.source_type,
        author=bundle.author,
        commit_sha=bundle.commit_sha,
        branch=bundle.branch,
        collected_at=bundle.collected_at,
        content=bundle.content,
        markdown_content=bundle.markdown_content,
        files=readme_only_files,
        repository={
            **bundle.repository,
            "modules": [],
            "sampling": {
                "summary": {**summary, "modules": [], "sampled_source_files": 0},
                "budget": (bundle.repository.get("sampling") or {}).get("budget") or {},
            },
        },
        metadata=bundle.metadata,
    )
    degraded_store = extract_evidence(MaterialCollection(bundles=[readme_only_bundle]))
    degraded_status, degraded_reasons = assess_research_status(degraded_store.coverage)
    check(
        degraded_status == ResearchStatus.DEGRADED,
        f"仅 README 无源码时研究状态应为 degraded，实际 {degraded_status}",
    )
    check(
        any("不代表项目没有实现" in reason for reason in degraded_reasons),
        f"降级原因缺少「不代表项目没有实现」：{degraded_reasons}",
    )
    degraded_areas = assess_research_areas(
        degraded_store, Goal.PROJECT_RECOMMENDATION, []
    )
    check(
        all(area.status != "supported" for area in degraded_areas),
        f"仅官方声明场景出现 supported 维度：{[a.key for a in degraded_areas if a.status == 'supported']}",
    )

    # 8) 无证据场景：必须 failed
    failed_status, _failed_reasons = assess_research_status(
        EvidenceCoverage(evidence_count=0)
    )
    check(failed_status == ResearchStatus.FAILED, "无证据场景研究状态应为 failed")

    report_data = {
        "repository": REPO_URL,
        "commit_sha": bundle.commit_sha,
        "project_type": bundle.repository.get("project_type"),
        "research_status": {
            "status": status,
            "reasons": status_reasons,
            "coverage": store.coverage.model_dump(mode="json"),
        },
        "sampling": {
            "planned_files": summary.get("planned_files"),
            "attempted_files": summary.get("attempted_files"),
            "sampled_files": summary.get("sampled_files"),
            "sampled_source_files_summary": summary.get("sampled_source_files"),
            "sampled_source_files_actual": len(usable_source_files),
            "sampled_test_files": len(usable_test_files),
            "truncated_files": summary.get("truncated_files"),
            "failed_files": summary.get("failed_files"),
            "skipped_files": summary.get("skipped_files"),
            "budget_zero_files": summary.get("budget_zero_files"),
            "too_large_files": summary.get("too_large_files"),
            "total_source_files": summary.get("total_source_files"),
            "tests_discovered": summary.get("tests_discovered"),
            "entry_files": summary.get("entry_files"),
            "tree_truncated": summary.get("tree_truncated"),
            "budget": (bundle.repository.get("sampling") or {}).get("budget"),
        },
        "modules": module_names,
        "evidence": {
            "total": len(store.items),
            "by_type": store.coverage.by_type,
            "by_verification": store.coverage.by_verification,
            "official_claim_count": len(official),
            "metric_claim_count": len(metric_claims),
            "perf_claim": (
                {
                    "evidence_id": perf_claim.evidence_id,
                    "claim": perf_claim.claim,
                    "content": perf_claim.content,
                    "file_path": perf_claim.file_path,
                    "line_range": list(perf_claim.line_range or ()),
                    "verification_status": perf_claim.verification_status,
                }
                if perf_claim is not None
                else None
            ),
            "garbage_claims": garbage,
            "sample_source_evidence": [
                {
                    "evidence_id": item.evidence_id,
                    "file_path": item.file_path,
                    "line_range": list(item.line_range or ()),
                    "claim": item.claim,
                }
                for item in store.of_type(EvidenceType.SOURCE_IMPLEMENTATION)[:5]
            ],
        },
        "research_stage": research,
        "degraded_without_source": {
            "status": degraded_status,
            "reasons": degraded_reasons,
            "areas": [{"key": a.key, "status": a.status} for a in degraded_areas],
        },
        "failed_without_evidence": failed_status,
        "failures": failures,
        "passed": not failures,
    }
    return report_data, failures


def main() -> int:
    report, failures = asyncio.run(run_acceptance())
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if failures:
        print("\n验收失败：", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    print(f"\n验收通过，报告已写入 {REPORT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
