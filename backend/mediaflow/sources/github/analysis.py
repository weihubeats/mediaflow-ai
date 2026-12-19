"""RepositoryAnalysis 报告（第二节）。

原则：所有事实必须能追溯到具体来源（README / 文件路径 / API 数据），
启发式推断只放入明确标注 evidence 的字段，不伪装成已验证事实。
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from typing import Any

from mediaflow.sources.github.markdown_sections import DEFAULT_EXCLUDED_ROLES

logger = logging.getLogger(__name__)

# 路线图/计划措辞：这些内容的证据是「打算做」，不能支撑「已经实现」的结论。
ROADMAP_MARKERS = (
    "计划", "规划", "路线图", "未来", "将支持", "即将", "预计", "roadmap",
    "待实现", "尚未实现", "后续会", "后续将", "打算",
)


@dataclass
class Evidence:
    kind: str        # readme | file | api | heuristic
    ref: str         # 文件路径 / API 路径 / "README 摘录"
    path: str = ""   # 可定位的文件路径（供证据链核验）
    excerpt: str = ""
    line_start: int | None = None
    line_end: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _excerpt(text: str, *, max_lines: int = 8, max_chars: int = 220) -> tuple[str, int]:
    """截取文件开头若干行作为可定位摘录；返回 (摘录, 结束行号)。"""
    lines = (text or "").split("\n")
    picked: list[str] = []
    total = 0
    for line in lines[:max_lines]:
        if total + len(line) + 1 > max_chars and picked:
            break
        picked.append(line)
        total += len(line) + 1
    excerpt = "\n".join(picked).strip()[:max_chars]
    return excerpt, max(1, len(picked))


def _file_evidence_type(category: str, path: str) -> str:
    if category == "readme" or path.lower().rsplit("/", 1)[-1] in ("readme.md", "readme.rst", "readme"):
        return "README"
    if category == "doc" or path.lower().endswith((".md", ".rst", ".txt")):
        return "DOCUMENTATION"
    return "SOURCE_CODE"


@dataclass
class ReportSection:
    key: str
    title: str
    content: str
    evidence: list[Evidence] = field(default_factory=list)


class RepositoryAnalysisBuilder:
    """从 GitHub 抓取的结构化事实构建报告（不调用 LLM，全部确定性生成）。"""

    def __init__(self, repo_info: dict, readme_text: str, sampled_files: list,
                 languages: dict, releases: list, commits: list, issues: list,
                 doc_files: list,                  images: list, tree_stats: dict,
                 sections: list[dict] | None = None,
                 commit_sha: str = "", repo_url: str = "", branch: str = ""):  # noqa: ANN001
        self.repo = repo_info
        self.readme = readme_text or ""
        self.sampled = sampled_files or []
        self.languages = languages or {}
        self.releases = releases or []
        self.commits = commits or []
        self.issues = issues or []
        self.doc_files = doc_files or []
        self.images = images or []
        self.tree_stats = tree_stats or {}
        self.sections = sections or []  # README 章节语义标注（可选，旧调用方无需传）
        full_name = repo_info.get("full_name", "")
        self.repo_url = repo_url or (f"https://github.com/{full_name}" if full_name else "")
        self.branch = branch or repo_info.get("default_branch") or "main"
        self.commit_sha = commit_sha or ""

    # ---- 事实提取 ----

    @staticmethod
    def _readme_section(readme: str, headings: tuple[str, ...], max_chars: int = 1200) -> str:
        """按 README 小节标题提取正文摘录（evidence=README）。"""
        if not readme:
            return ""
        lines = readme.split("\n")
        for heading in headings:
            collecting = False
            buffer: list[str] = []
            for line in lines:
                stripped = line.strip()
                if re_heading_level(stripped) and heading.lower() in stripped.lower().lstrip("# ").lower():
                    collecting = True
                    continue
                if collecting:
                    if re_heading_level(stripped):
                        break
                    if stripped:
                        buffer.append(stripped)
                if sum(len(b) for b in buffer) > max_chars:
                    break
            text = "\n".join(buffer).strip()
            if text:
                return text[:max_chars]
        return ""

    def _allowed_readme_text(self) -> str:
        """排除赞助/推广章节后的 README 文本（仅用于报告摘录，原文不删改）。"""
        if not self.sections:
            return self.readme
        parts = [
            str(sec.get("raw_content") or "").strip()
            for sec in self.sections
            if isinstance(sec, dict)
            and not sec.get("exclusion_reason")
            and str(sec.get("content_role") or "") not in DEFAULT_EXCLUDED_ROLES
        ]
        return "\n\n".join(part for part in parts if part)

    def _features_from_readme(self) -> str:
        if self.sections:
            pieces: list[str] = []
            for sec in self.sections:
                if not isinstance(sec, dict) or sec.get("exclusion_reason") \
                        or str(sec.get("content_role") or "") in DEFAULT_EXCLUDED_ROLES:
                    continue
                if str(sec.get("content_role") or "") not in ("FEATURE", "PROJECT_OVERVIEW"):
                    continue
                text = str(sec.get("raw_content") or "").strip()
                if text:
                    pieces.append(text)
                if sum(len(p) for p in pieces) >= 1200:
                    break
            if pieces:
                return "\n\n".join(pieces)[:1200]
        section = self._readme_section(self.readme, ("features", "功能", "特性", "what it does", "功能一览"))
        if section:
            return section
        # 退路：排除推广章节后的开头 800 字
        return self._allowed_readme_text().strip()[:800]

    @staticmethod
    def _deps_summary(sampled: list) -> dict:
        """从依赖声明文件提取技术栈证据。"""
        stack: dict[str, str] = {}
        for f in sampled:
            if f.category != "dependency":
                continue
            name = f.path.rsplit("/", 1)[-1].lower()
            try:
                if name == "package.json":
                    data = json.loads(f.content)
                    deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
                    frameworks = [
                        k for k in ("react", "vue", "next", "svelte", "express", "fastify", "electron", "vite")
                        if k in deps
                    ]
                    if frameworks:
                        stack["前端/框架"] = ", ".join(frameworks)
                    stack["包管理"] = "npm/node"
                elif name in ("pyproject.toml", "requirements.txt", "setup.py"):
                    frameworks = [
                        k for k in ("fastapi", "django", "flask", "sqlalchemy", "pydantic", "click")
                        if k in f.content.lower()
                    ]
                    if frameworks:
                        stack["Python 框架/库"] = ", ".join(frameworks)
                    stack["包管理"] = "pip/python"
                elif name == "cargo.toml":
                    frameworks = [k for k in ("tokio", "axum", "actix", "serde", "clap") if k in f.content.lower()]
                    if frameworks:
                        stack["Rust 框架/库"] = ", ".join(frameworks)
                    stack["包管理"] = "cargo"
                elif name in ("go.mod",):
                    stack["语言"] = "Go"
                    stack["包管理"] = "go modules"
            except Exception:  # noqa: BLE001 依赖文件解析失败不阻断报告
                continue
        return stack

    # ---- 报告构建 ----

    def build(self) -> dict:
        repo = self.repo
        full_name = repo.get("full_name", "")
        sections: list[ReportSection] = []
        api_evidence = Evidence(kind="api", ref=f"/repos/{full_name}")

        # project_overview
        overview_parts = [f"{full_name}"]
        if repo.get("description"):
            overview_parts.append(repo["description"])
        stats = (
            f"Stars {repo.get('stargazers_count', 0)} · Forks {repo.get('forks_count', 0)} · "
            f"主语言 {repo.get('language') or '未知'} · 默认分支 {repo.get('default_branch', 'main')}"
        )
        overview_parts.append(stats)
        license_name = (repo.get("license") or {}).get("name")
        if license_name:
            overview_parts.append(f"License: {license_name}")
        sections.append(ReportSection(
            key="project_overview", title="项目概览", content="\n".join(overview_parts),
            evidence=[api_evidence],
        ))

        # core_features
        readme_excerpt, readme_line_end = _excerpt(self.readme)
        sections.append(ReportSection(
            key="core_features", title="核心功能（README 摘录）",
            content=self._features_from_readme() or "（README 中未找到明确的功能描述）",
            evidence=[Evidence(
                kind="readme", ref="README", path="README.md" if self.readme else "",
                excerpt=readme_excerpt, line_start=1 if readme_excerpt else None,
                line_end=readme_line_end if readme_excerpt else None,
            )],
        ))

        # technology_stack
        lang_line = "、".join(f"{k} ({v})" for k, v in list(self.languages.items())[:6]) or (repo.get("language") or "未知")
        deps = self._deps_summary(self.sampled)
        stack_lines = [f"语言分布（API /languages）: {lang_line}"]
        for key, value in deps.items():
            stack_lines.append(f"{key}: {value}（依赖声明文件）")
        sections.append(ReportSection(
            key="technology_stack", title="技术栈",
            content="\n".join(stack_lines),
            evidence=[Evidence(kind="api", ref="/repos/{full_name}/languages"),
                      Evidence(kind="file", ref="依赖声明文件")] if deps else [Evidence(kind="api", ref="/languages")],
        ))

        # architecture：从文档文件摘录（不臆测）
        arch_text = ""
        for doc in self.doc_files:
            if any(kw in doc.path.lower() for kw in ("architecture", "design", "docs/")):
                arch_text = self._readme_section(doc.content, ("architecture", "架构", "design", "结构"))
                if not arch_text:
                    arch_text = doc.content[:1000]
                doc_excerpt, doc_line_end = _excerpt(doc.content)
                sections.append(ReportSection(
                    key="architecture", title="架构说明（来自文档摘录）",
                    content=arch_text or "（文档中未找到架构小节）",
                    evidence=[Evidence(
                        kind="file", ref=doc.path, path=doc.path, excerpt=doc_excerpt,
                        line_start=1 if doc_excerpt else None,
                        line_end=doc_line_end if doc_excerpt else None,
                    )],
                ))
                break
        if not arch_text:
            sections.append(ReportSection(
                key="architecture", title="架构说明",
                content="（仓库文档中未发现专门的架构说明文件；可结合核心源码文件列表自行分析）",
                evidence=[Evidence(kind="heuristic", ref="文档文件扫描")],
            ))

        # directory_structure
        dir_lines = self._top_dirs()
        sections.append(ReportSection(
            key="directory_structure", title="目录结构（采样统计）",
            content="\n".join(dir_lines) or "（空仓库）",
            evidence=[Evidence(kind="api", ref="/git/trees (recursive)")],
        ))

        # important_files
        file_lines = []
        for f in self.sampled[:20]:
            mark = "（截断）" if getattr(f, "truncated", False) else ""
            file_lines.append(f"{f.path} [{f.category} · {f.chars} 字符]{mark}")
        first_sampled = next((f for f in self.sampled if f.path != "README.md"), None)
        if first_sampled is not None:
            fs_excerpt, fs_line_end = _excerpt(first_sampled.content)
            important_evidence = Evidence(
                kind="file", ref=first_sampled.path, path=first_sampled.path,
                excerpt=fs_excerpt, line_start=1 if fs_excerpt else None,
                line_end=fs_line_end if fs_excerpt else None,
            )
        else:
            important_evidence = Evidence(kind="file", ref="RepositoryAnalyzer 采样")
        sections.append(ReportSection(
            key="important_files", title="重要文件（采样结果）",
            content="\n".join(file_lines) or "（未采样到文件）",
            evidence=[important_evidence],
        ))

        # key_implementation_details：入口文件内容开头摘录（标注为摘录）
        entry = next((f for f in self.sampled if f.category == "source"), None)
        if entry:
            snippet = entry.content[:800]
            entry_excerpt, entry_line_end = _excerpt(entry.content)
            sections.append(ReportSection(
                key="key_implementation_details", title="关键实现摘录",
                content=f"`{entry.path}` 开头摘录：\n\n```\n{snippet}\n```",
                evidence=[Evidence(
                    kind="file", ref=entry.path, path=entry.path, excerpt=entry_excerpt,
                    line_start=1 if entry_excerpt else None,
                    line_end=entry_line_end if entry_excerpt else None,
                )],
            ))
        else:
            sections.append(ReportSection(
                key="key_implementation_details", title="关键实现摘录",
                content="（未采样到核心源码文件）",
                evidence=[Evidence(kind="heuristic", ref="采样")],
            ))

        # project_highlights：Stars/Topics/最新 Release（全部 API 事实）
        highlights = []
        topics = repo.get("topics") or []
        if topics:
            highlights.append(f"Topics: {', '.join(topics)}")
        if self.releases:
            latest = self.releases[0]
            highlights.append(f"最新 Release: {latest.get('tag_name', '')}（{latest.get('published_at', '')[:10]}）")
        if self.commits:
            latest_commit = self.commits[0].get("commit", {}).get("message", "").split("\n")[0]
            highlights.append(f"最近提交: {latest_commit[:80]}")
        if self.issues:
            top_issue = self.issues[0]
            highlights.append(f"讨论最热 Issue: #{top_issue.get('number')} {top_issue.get('title', '')[:60]}")
        sections.append(ReportSection(
            key="project_highlights", title="项目亮点（API 事实）",
            content="\n".join(highlights) or "（无额外亮点数据）",
            evidence=[api_evidence],
        ))

        # limitations：明确告诉读者哪些内容是启发式/缺失
        limitations = []
        if self.tree_stats.get("tree_truncated"):
            limitations.append("目录树被 GitHub API 截断（超大仓库），采样覆盖不完整")
        if not self.readme:
            limitations.append("仓库没有 README，功能与用途信息缺失")
        if not self.languages:
            limitations.append("语言分布数据缺失")
        limitations.append("核心源码采样有数量/大小限额，见 important_files 标注；结论请以实际文件为准")
        sections.append(ReportSection(
            key="limitations", title="本报告的局限",
            content="\n".join(limitations),
            evidence=[Evidence(kind="heuristic", ref="采样限额")],
        ))

        # references
        references = [f"仓库: https://github.com/{full_name}"]
        if repo.get("homepage"):
            references.append(f"主页: {repo['homepage']}")
        ref_sha = self.commit_sha or self.branch
        for f in self.sampled[:5]:
            references.append(f"文件: https://github.com/{full_name}/blob/{ref_sha}/{f.path}")
        sections.append(ReportSection(
            key="references", title="参考链接",
            content="\n".join(references),
            evidence=[api_evidence],
        ))

        sampling_files: list[dict] = []
        evidence_index: list[dict] = []
        for f in self.sampled:
            excerpt, line_end = _excerpt(f.content)
            evidence_type = _file_evidence_type(f.category, f.path)
            sampling_files.append({
                "path": f.path, "category": f.category, "chars": f.chars,
                "truncated": getattr(f, "truncated", False),
                "evidence_type": evidence_type,
                "excerpt": excerpt,
                "line_start": 1 if excerpt else None,
                "line_end": line_end if excerpt else None,
                # 完整（已按限额截断）的源码正文：供 writing 阶段章节级证据检索
                # 注入实际源码摘录；不进入理解/写作阶段的索引压缩 Prompt。
                "content": f.content,
            })
            if excerpt:
                evidence_index.append({
                    "path": f.path,
                    "kind": "readme" if evidence_type == "README" else "file",
                    "evidence_type": evidence_type,
                    "excerpt": excerpt,
                    "location": f"{f.path}:1-{line_end}",
                    "line_start": 1,
                    "line_end": line_end,
                    "commit_sha": self.commit_sha,
                })

        # Claim 断言目录（确定性）：每条报告断言标注证据类型与可表述的结论类型。
        # API/Release/可定位源码 = 直接事实；README/文档自述 = 项目作者声称；
        # heuristic/无定位信息 = 未知。供文章 Claim 检查复用，避免把推断写成事实。
        assertion_catalog: list[dict] = []
        roadmap_notes: list[dict] = []
        for report_section in sections:
            for evidence in report_section.evidence:
                if evidence.kind == "api":
                    hint = "DIRECT_FACT"
                elif evidence.kind == "readme":
                    hint = "SOURCE_CLAIM"
                elif evidence.kind == "file" and evidence.path and evidence.excerpt:
                    hint = "DIRECT_FACT"
                else:
                    hint = "UNKNOWN"
                assertion_catalog.append({
                    "section_key": report_section.key,
                    "claim_type_hint": hint,
                    "evidence_kind": evidence.kind,
                    "path": evidence.path,
                    "line_start": evidence.line_start,
                    "line_end": evidence.line_end,
                    "excerpt": evidence.excerpt[:160],
                    "verified": hint in ("DIRECT_FACT", "MEASURED_RESULT"),
                })
            section_text = str(report_section.content or "")
            if any(marker in section_text for marker in ROADMAP_MARKERS):
                roadmap_notes.append({
                    "section_key": report_section.key,
                    "excerpt": section_text[:200],
                    "note": "计划/路线图内容，不得写成已实现功能",
                })

        return {
            "project": full_name,
            "generated_at": "",   # provider 填充
            "repo_url": self.repo_url,
            "branch": self.branch,
            "commit_sha": self.commit_sha,
            "sections": [
                {"key": s.key, "title": s.title, "content": s.content,
                 "evidence": [e.to_dict() for e in s.evidence]}
                for s in sections
            ],
            "extracted_images": [
                {"url": img.url, "source_path": img.source_path, "alt": img.alt, "kind": img.kind}
                for img in self.images
            ],
            "sampling": {
                "stats": self.tree_stats,
                "files": sampling_files,
            },
            "evidence_index": evidence_index,
            "assertion_catalog": assertion_catalog,
            "roadmap_notes": roadmap_notes,
            "note": "本报告全部为确定性事实提取（README/API/文件摘录），未包含 AI 推断；"
                    "标注 heuristic 的内容为启发式判断，不作为已验证事实。"
                    "assertion_catalog 区分直接事实与项目作者自述，roadmap_notes 标记计划内容。",
        }

    def _top_dirs(self) -> list[str]:
        from collections import Counter

        dirs: Counter = Counter()
        files_by_dir: dict[str, int] = {}
        for f in self.sampled:
            if "/" in f.path:
                top = f.path.split("/", 1)[0]
            else:
                top = "（根目录）"
            dirs[top] += 1
            files_by_dir[top] = files_by_dir.get(top, 0) + 1
        lines = [f"{name}/ — 采样 {count} 个文件" for name, count in dirs.most_common(12)]
        if self.tree_stats:
            lines.append(
                f"树统计: 共 {self.tree_stats.get('files', 0)} 个文件，"
                f"过滤噪音 {self.tree_stats.get('excluded', 0)} 个"
                + ("，树被截断" if self.tree_stats.get("tree_truncated") else "")
            )
        return lines


def re_heading_level(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("#") and len(stripped) - len(stripped.lstrip("#")) <= 4


def build_analysis(**kwargs) -> dict[str, Any]:
    """便捷入口：Builder.build() 的模块级包装。"""
    return RepositoryAnalysisBuilder(**kwargs).build()
