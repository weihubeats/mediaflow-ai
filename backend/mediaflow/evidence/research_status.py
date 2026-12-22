"""研究状态评估：由实际证据覆盖与采样诊断决定，不做无依据推断。

状态定义：
- complete：采样到源码，识别出源码模块，无采样失败/预算耗尽，覆盖率充足；
- partial：采样到源码与模块，但存在截断比例偏高、部分采样失败、目录树截断、
  未发现入口文件（非小微仓库）等覆盖缺口；
- degraded：有素材/官方声明/外部材料，但未采样到源码或未识别出源码模块；
  此时只能引用官方声明或外部材料，禁止断言「项目没有实现」；
- failed：没有任何可用证据。
"""

from __future__ import annotations

from mediaflow.evidence.models import EvidenceCoverage, ResearchStatus


def assess_research_status(coverage: EvidenceCoverage) -> tuple[ResearchStatus, list[str]]:
    reasons: list[str] = []
    if coverage.evidence_count == 0:
        return ResearchStatus.FAILED, ["没有任何可用证据，研究失败"]

    if coverage.code_file_count == 0 or coverage.module_count == 0:
        if coverage.code_file_count == 0:
            reasons.append("未采样到源码文件/模块，无法验证实现细节；不代表项目没有实现")
        else:
            reasons.append("未识别到源码模块分组，无法开展源码级研究")
        if coverage.official_claim_count:
            reasons.append("仅有官方声明可引用，且必须标注为项目方说法（unverified）")
        elif coverage.evidence_count:
            reasons.append("仅有外部/用户材料可引用，无法验证项目实现")
        return ResearchStatus.DEGRADED, reasons

    sampling = coverage.sampling or {}
    total_source = int(sampling.get("total_source_files") or 0)
    sampled_source = int(sampling.get("sampled_source_files") or 0)
    failed_files = int(sampling.get("failed_files") or 0)
    budget_zero = int(sampling.get("budget_zero_files") or 0)
    truncated_files = int(sampling.get("truncated_files") or 0)
    sampled_total = int(sampling.get("sampled_files") or 0)

    if sampling.get("tree_truncated"):
        reasons.append("目录树被 GitHub API 截断，可能存在未发现的模块")
    if failed_files > 0:
        reasons.append(f"{failed_files} 个计划采样文件抓取失败")
    if budget_zero > 0:
        reasons.append(f"{budget_zero} 个候选文件因预算为 0 未进入证据集合")
    if sampled_total > 0 and truncated_files / max(1, sampled_total) >= 0.5:
        reasons.append(
            f"{truncated_files}/{sampled_total} 个采样文件被截断，源码覆盖不完整"
        )
    if total_source > 20 and sampled_source < min(3, total_source):
        reasons.append(
            f"仓库共有 {total_source} 个源码文件，仅采样 {sampled_source} 个"
        )
    if sampling.get("entry_files") == 0 and total_source > 5:
        reasons.append("未发现入口文件，项目结构识别可能不完整")
    if sampling.get("tests_discovered", 0) > 0 and sampled_total and coverage.test_file_count == 0:
        reasons.append("发现测试文件但未成功采样测试证据")

    if reasons:
        return ResearchStatus.PARTIAL, reasons
    return ResearchStatus.COMPLETE, ["源码采样覆盖完整，模块/入口/证据可追溯"]
