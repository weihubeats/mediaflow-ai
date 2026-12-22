"""GitHub 仓库确定性分析报告（素材层描述，不包含模型推断）。

报告只描述：
- 仓库元数据（GitHub API 事实）；
- 项目类型与目录结构（确定性规则）；
- 采样预算与文件级采样记录（原始大小/预算/读取/保留/截断策略/失败原因）；
- 发现的核心模块、入口文件、测试文件、关键符号与调用关系；
- README 语义清洗统计与官方声明预览（始终是项目方声称，不是已验证实现）。
"""

from __future__ import annotations

from typing import Any

from mediaflow.evidence.readme import ReadmeExtraction
from mediaflow.materials.models import MaterialFile
from mediaflow.sources.github.analyzer import ProjectProfile


def _evidence(kind: str, ref: str, *, path: str = "", excerpt: str = "") -> dict[str, Any]:
    return {"kind": kind, "ref": ref, "path": path, "excerpt": excerpt[:240]}


class RepositoryAnalysisBuilder:
    def __init__(
        self,
        *,
        repo_info: dict,
        readme_text: str,
        records: list[MaterialFile],
        summary: dict[str, Any],
        structure: dict[str, Any],
        profile: ProjectProfile,
        image_dicts: list[dict[str, Any]],
        readme_extraction: ReadmeExtraction | None = None,
        commit_sha: str = "",
        repo_url: str = "",
        branch: str = "",
        generated_at: str = "",
        limits: dict[str, Any] | None = None,
    ) -> None:
        self.repo = repo_info or {}
        self.readme = readme_text or ""
        self.records = records or []
        self.summary = summary or {}
        self.structure = structure or {}
        self.profile = profile
        self.images = image_dicts or []
        self.readme_extraction = readme_extraction
        self.commit_sha = commit_sha
        self.branch = branch
        self.generated_at = generated_at
        self.limits = limits or {}
        full_name = self.repo.get("full_name", "")
        self.repo_url = repo_url or (f"https://github.com/{full_name}" if full_name else "")

    def build(self) -> dict[str, Any]:
        repo = self.repo
        full_name = repo.get("full_name", "")
        summary = self.summary
        structure = self.structure
        sections: list[dict[str, Any]] = []

        # 1) 项目概览
        overview_lines = [str(full_name or "")]
        if repo.get("description"):
            overview_lines.append(str(repo["description"]))
        overview_lines.append(
            f"Stars {repo.get('stargazers_count', 0)} · Forks {repo.get('forks_count', 0)} · "
            f"主语言 {repo.get('language') or '未知'} · 默认分支 {repo.get('default_branch', 'main')}"
        )
        license_name = (repo.get("license") or {}).get("name")
        if license_name:
            overview_lines.append(f"License: {license_name}")
        overview_lines.append(f"项目类型: {self.profile.project_type} · 技术栈: {'/'.join(self.profile.stacks) or '未知'}")
        sections.append(
            {
                "key": "project_overview",
                "title": "项目概览",
                "content": "\n".join(overview_lines),
                "evidence": [_evidence("api", f"/repos/{full_name}")],
            }
        )

        # 2) 采样覆盖
        coverage_lines = [
            f"目录树文件: {summary.get('total_source_files', 0)} 个源码文件 / "
            f"{summary.get('total_test_files', 0)} 个测试文件",
            f"采样计划 {summary.get('planned_files', 0)} 个文件，尝试 {summary.get('attempted_files', 0)} 个，"
            f"成功 {summary.get('sampled_files', 0)} 个（源码 {summary.get('sampled_source_files', 0)}，"
            f"测试 {summary.get('sampled_test_files', 0)}），截断 {summary.get('truncated_files', 0)} 个",
            f"抓取失败 {summary.get('failed_files', 0)} 个，预算为 0 跳过 {summary.get('budget_zero_files', 0)} 个，"
            f"大文件跳过 {summary.get('too_large_files', 0)} 个",
            f"发现模块 {summary.get('discovered_modules', 0)} 个，采样覆盖模块 {summary.get('sampled_modules', 0)} 个；"
            f"入口文件 {summary.get('entry_files', 0)} 个",
            f"预算: 总预算 {summary.get('budget', {}).get('max_total_chars', 0)} 字符，"
            f"分配 {summary.get('budget', {}).get('total_allocated', 0)}，"
            f"最终保留 {summary.get('budget', {}).get('total_kept', 0)}",
        ]
        sampled = [r for r in self.records if r.usable]
        coverage_evidence = [
            _evidence("file", r.path, path=r.path, excerpt=f"{r.category}/{r.role} 保留 {r.kept_chars} 字符")
            for r in sampled[:6]
        ] or [_evidence("tree", "/git/trees (recursive)")]
        sections.append(
            {
                "key": "sampling_coverage",
                "title": "采样覆盖与预算",
                "content": "\n".join(coverage_lines),
                "evidence": coverage_evidence,
            }
        )

        # 3) 目录结构
        dir_lines = [
            f"{d['path']}/ — {d['files']} 个文件（源码 {d['source_files']}，测试 {d['test_files']}）"
            for d in structure.get("directories", [])[:12]
        ]
        if summary.get("tree_truncated"):
            dir_lines.append("注意：GitHub 目录树被截断，可能存在未发现的目录")
        sections.append(
            {
                "key": "repository_structure",
                "title": "目录结构",
                "content": "\n".join(dir_lines) or "（仓库为空或无可识别目录）",
                "evidence": [_evidence("api", "/git/trees (recursive)")],
            }
        )

        # 4) 核心模块
        module_lines: list[str] = []
        module_evidence: list[dict[str, Any]] = []
        for module in summary.get("modules", [])[:14]:
            line = (
                f"{module.get('name')} [{module.get('role_hint', 'module')}] — "
                f"源码 {module.get('source_files', 0)} 个，已采样 "
                f"{module.get('sampled_source_files', 0)} 个源码 / {module.get('sampled_test_files', 0)} 个测试"
            )
            module_lines.append(line)
            for path in (module.get("key_files") or [])[:2]:
                module_evidence.append(_evidence("file", path, path=path, excerpt=line))
        sections.append(
            {
                "key": "core_modules",
                "title": "核心模块（按结构与采样评分）",
                "content": "\n".join(module_lines) or "（未识别到核心源码模块）",
                "evidence": module_evidence[:8] or [_evidence("tree", "模块聚合")],
            }
        )

        # 5) 关键符号（来自已采样源码）
        symbol_lines: list[str] = []
        symbol_evidence: list[dict[str, Any]] = []
        for record in sampled:
            for symbol in (record.symbols or [])[:6]:
                name = str(symbol.get("name") or "")
                if not name or name.startswith("<"):
                    continue
                symbol_lines.append(
                    f"{record.path}:{symbol.get('line_start')}-{symbol.get('line_end')} "
                    f"{symbol.get('kind', 'function')} {name} [{symbol.get('reason', '')}]"
                )
                symbol_evidence.append(
                    _evidence("file", record.path, path=record.path, excerpt=str(symbol.get("signature") or name))
                )
        sections.append(
            {
                "key": "key_symbols",
                "title": "关键类/函数（采样源码符号）",
                "content": "\n".join(symbol_lines[:30]) or "（未采样到可识别符号）",
                "evidence": symbol_evidence[:8] or [_evidence("file", "源码符号扫描")],
            }
        )

        # 6) 调用关系
        call_lines = [
            f"{edge.get('caller')} @ {edge.get('caller_file')}:{edge.get('caller_line')} → "
            f"{edge.get('callee')} @ {edge.get('callee_file')}:{edge.get('callee_line')}"
            for edge in summary.get("call_relationships", [])[:20]
        ]
        call_evidence = [
            _evidence("file", str(edge.get("caller_file")), path=str(edge.get("caller_file") or ""))
            for edge in summary.get("call_relationships", [])[:4]
        ] or [_evidence("file", "采样符号调用名扫描")]
        sections.append(
            {
                "key": "call_relationships",
                "title": "关键调用关系（采样范围内）",
                "content": "\n".join(call_lines) or "（采样范围内未发现跨符号调用关系）",
                "evidence": call_evidence,
            }
        )

        # 7) 测试与配置
        test_records = [r for r in sampled if r.category == "test"]
        config_records = [r for r in sampled if r.category in ("config", "dependency")]
        sections.append(
            {
                "key": "tests_and_config",
                "title": "测试文件与配置/依赖",
                "content": "\n".join(
                    [
                        "测试文件: " + ("、".join(r.path for r in test_records[:8]) or "未采样到测试文件"),
                        "配置/依赖: " + ("、".join(r.path for r in config_records[:10]) or "未采样到配置/依赖文件"),
                    ]
                ),
                "evidence": [
                    _evidence("file", r.path, path=r.path) for r in (test_records + config_records)[:6]
                ]
                or [_evidence("tree", "/git/trees (recursive)")],
            }
        )

        # 8) README 语义清洗与官方声明预览
        extraction = self.readme_extraction
        claim_lines: list[str] = []
        if extraction is not None:
            claim_lines.append(
                f"提取官方声明 {len(extraction.claims)} 条；跳过代码行 {extraction.skipped_code_lines}、"
                f"导航/链接/图片块 {extraction.skipped_html_blocks + extraction.skipped_links_or_nav}、"
                f"非指标表格 {extraction.skipped_tables}"
            )
            if extraction.excluded_sections:
                claim_lines.append(f"已排除章节: {'、'.join(extraction.excluded_sections[:6])}")
            for claim in extraction.claims[:8]:
                claim_lines.append(
                    f"L{claim.line_range[0]}-{claim.line_range[1]} [{claim.kind}] {claim.text[:160]}"
                )
        sections.append(
            {
                "key": "official_claims_preview",
                "title": "README 官方声明（unverified）",
                "content": "\n".join(claim_lines) or "（README 未提取到官方声明）",
                "evidence": (
                    [
                        _evidence(
                            "readme",
                            "README.md",
                            path="README.md",
                            excerpt=extraction.claims[0].text if extraction and extraction.claims else "",
                        )
                    ]
                    if extraction and extraction.claims
                    else [_evidence("readme", "README.md", path="README.md")]
                ),
            }
        )

        # 9) 局限
        limitations: list[str] = []
        if summary.get("tree_truncated"):
            limitations.append("目录树被 GitHub API 截断，采样覆盖不完整")
        if not self.readme:
            limitations.append("仓库没有可读取的 README，官方声明来源缺失")
        if summary.get("failed_files"):
            limitations.append(f"{summary['failed_files']} 个计划文件抓取失败，原因见 sampling.failed_files_detail")
        if summary.get("budget_zero_files"):
            limitations.append(f"{summary['budget_zero_files']} 个候选文件因预算为 0 未进入有效证据")
        if not summary.get("sampled_source_files"):
            limitations.append("未采样到源码文件：这不代表项目没有实现，只能引用官方声明或外部材料")
        limitations.append("源码采样有数量/预算限额；官方声明（README/文档）未经独立验证")
        sections.append(
            {
                "key": "limitations",
                "title": "采样与研究局限",
                "content": "\n".join(limitations),
                "evidence": [_evidence("heuristic", "采样限额与覆盖统计")],
            }
        )

        # 10) 参考链接
        references = [f"仓库: https://github.com/{full_name}"]
        ref_sha = self.commit_sha or self.branch
        for record in sampled[:6]:
            references.append(f"文件: https://github.com/{full_name}/blob/{ref_sha}/{record.path}")
        sections.append(
            {
                "key": "references",
                "title": "参考链接",
                "content": "\n".join(references),
                "evidence": [_evidence("api", f"/repos/{full_name}")],
            }
        )

        sampling_files = [_record_report(r) for r in self.records]
        return {
            "project": full_name,
            "generated_at": self.generated_at,
            "repo_url": self.repo_url,
            "branch": self.branch,
            "commit_sha": self.commit_sha,
            "project_type": self.profile.project_type,
            "stacks": self.profile.stacks,
            "sections": sections,
            "extracted_images": self.images,
            "sampling": {
                "stats": self.structure.get("counts", {}),
                "files": sampling_files,
                "summary": summary,
                "budget": summary.get("budget", {}),
            },
            "structure": self.structure,
            "profile": self.profile.to_dict(),
            "readme_extraction": (
                {
                    "claim_count": len(extraction.claims),
                    "claims": [claim.to_dict() for claim in extraction.claims[:40]],
                    "skipped_code_lines": extraction.skipped_code_lines,
                    "skipped_html_blocks": extraction.skipped_html_blocks,
                    "skipped_links_or_nav": extraction.skipped_links_or_nav,
                    "skipped_tables": extraction.skipped_tables,
                    "excluded_sections": extraction.excluded_sections,
                }
                if extraction is not None
                else {}
            ),
            "note": (
                "本报告全部为确定性事实提取（README/API/源码采样/符号分析），不包含 AI 推断；"
                "源码采样按预算进行并逐文件记录原始大小、分配预算、实际读取、最终保留、截断策略与失败原因；"
                "README 官方声明始终是项目方说法（official_claim / unverified），不是独立验证结果。"
            ),
        }


def _record_report(record: MaterialFile) -> dict[str, Any]:
    return {
        "path": record.path,
        "category": record.category,
        "role": record.role,
        "module": record.module,
        "language": record.language,
        "status": record.status,
        "chars": record.kept_chars,
        "kept_chars": record.kept_chars,
        "original_size": record.original_size,
        "original_chars": record.original_chars,
        "allocated_budget": record.allocated_budget,
        "fetched_chars": record.fetched_chars,
        "omitted_chars": max(0, record.original_chars - record.kept_chars),
        "truncated": record.status == "truncated",
        "truncation_strategy": record.truncation_strategy,
        "skip_reason": record.failure_reason,
        "failure_reason": record.failure_reason,
        "line_count": record.line_count,
        "symbols": record.symbols,
        "call_edges": record.call_edges,
        "metadata": record.metadata,
        "content": record.content,
    }
