"""源码研究（source_research）的校验、证据核验与下游注入。

与 `sources/github/research.py` 的分工：
- github/research.py：纯确定性源码解析，产出 7 维研究领域、模块/调用图/README 声称核验、
  基础研究发现和待回答的研究任务；
- 本模块：校验模型对研究任务的回答，逐条核对源码路径/行号/摘录，拒绝无证据或
  伪造证据的“实现结论”，合并为研究报告并生成可注入 Prompt 的简明发现及事实条目。

所有核验都是确定性的；模型只能回答任务，不能修改任务或伪造源码证据。
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from mediaflow.pipeline.article_types import research_budget_for_type, research_profile_for_type
from mediaflow.sources.github.research import (
    AREA_FOCUS,
    AREA_LABELS,
    RESEARCH_AREAS,
    build_repository_research,
    build_research_tasks,
    select_research_modules,
)

_SOURCE_EXTS = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs",
    ".java", ".kt", ".kts", ".scala", ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp",
    ".cs", ".rb", ".php", ".swift", ".m", ".mm", ".sh", ".bash", ".zsh", ".sql",
    ".vue", ".svelte", ".dart", ".lua", ".r", ".jl", ".zig",
}
_TEST_MARKERS = re.compile(
    r"\b(test|assert|expect|benchmark|bench|criterion|pytest|unittest|go test|"
    r"describe\(|it\(|assert_eq!)\b|性能测试|基准测试|压测",
    re.I,
)
_BENCH_PATH_MARKERS = ("test", "spec", "bench", "perf")
_CATEGORIES = {"source_implementation", "test_result", "author_inference", "unknown", "readme_claim"}
_CLAIM_STATUSES = {"source_verified", "test_verified", "partial_source_evidence", "readme_only"}
_NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])\d+(?:\.\d+)?(?:%|ms|s|µs|us|ns|MB|GB|KB|x|倍)?")


def _research_profile(profile: Any, article_type: str = "") -> dict[str, Any]:
    """把调用方传入的 article_type/profile 归一化为同一份研究预算。"""
    if isinstance(profile, dict) and profile:
        canonical = str(profile.get("article_type") or article_type or "")
        base = research_profile_for_type(canonical)
        merged = {**base, **profile}
        if merged.get("research_dimensions") and merged.get("dimension_limit") is not None:
            merged["dimension_limit"] = min(
                int(merged["dimension_limit"]), len(merged["research_dimensions"])
            )
        return merged
    return research_profile_for_type(article_type)


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _compact(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _is_source_path(path: str) -> bool:
    suffix = PurePosixPath(str(path or "")).suffix.lower()
    return suffix in _SOURCE_EXTS


def _is_test_path(path: str) -> bool:
    lowered = str(path or "").lower()
    parts = PurePosixPath(lowered).parts
    name = parts[-1] if parts else lowered
    return (
        any(part in ("tests", "test", "__tests__", "spec", "e2e") for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith(("_test.py", "_test.go", "_test.rs", ".test.js", ".test.ts", ".spec.ts"))
        or any(marker in name for marker in _BENCH_PATH_MARKERS)
    )


def _line_count(text: str) -> int:
    return max(1, len((text or "").splitlines()))


def _find_excerpt_lines(
    content: str,
    excerpt: str,
    *,
    declared_start: int | None = None,
    declared_end: int | None = None,
) -> tuple[int | None, int | None, bool]:
    """在真实源码中核对摘录；返回 (start, end, found)。行号优先按实际命中修正。"""
    excerpt = str(excerpt or "")
    if not excerpt.strip() or not content:
        return None, None, False
    lines = content.splitlines()
    compact_excerpt = _compact(excerpt)
    if len(compact_excerpt) < 6:
        return None, None, False
    # 先尝试按声明行号范围核对
    if declared_start and 1 <= int(declared_start) <= len(lines):
        start = int(declared_start)
        end = int(declared_end or start)
        end = min(max(end, start), len(lines))
        snippet = "\n".join(lines[start - 1 : end])
        if compact_excerpt in _compact(snippet):
            return start, end, True
    # 再在全文按行查找（兼容模型略微偏移的行号）
    full_compact = _compact(content)
    if compact_excerpt not in full_compact:
        return None, None, False
    # 精确行匹配：找到第一个包含摘录首行的行号
    first_line = next((line.strip() for line in excerpt.splitlines() if line.strip()), "")
    found_start: int | None = None
    if first_line:
        compact_first = _compact(first_line)
        for index, line in enumerate(lines, start=1):
            if compact_first and compact_first in _compact(line):
                found_start = index
                break
    if found_start is None:
        # 退化为按字符位置估算行号
        pos = full_compact.find(compact_excerpt)
        prefix = full_compact[: max(0, pos)]
        found_start = max(1, len(re.findall(r"\S", prefix)) and 1)
    excerpt_lines = max(1, len(excerpt.splitlines()))
    return found_start, min(len(lines), found_start + excerpt_lines - 1), True


_DOC_EXTS = {".md", ".rst", ".txt"}


def _is_documentation_path(path: str, meta: dict[str, Any] | None = None) -> bool:
    meta = meta or {}
    category = str(meta.get("category") or "").lower()
    evidence_type = str(meta.get("evidence_type") or "").upper()
    if evidence_type in ("README", "DOCUMENTATION"):
        return True
    if category in ("readme", "doc"):
        return True
    lowered = str(path or "").lower()
    name = lowered.rsplit("/", 1)[-1]
    return name in ("readme", "readme.md", "readme.rst") or PurePosixPath(lowered).suffix in _DOC_EXTS


def _documentation_evidence_type(path: str, meta: dict[str, Any] | None = None) -> str:
    meta = meta or {}
    evidence_type = str(meta.get("evidence_type") or "").upper()
    if evidence_type in ("README", "DOCUMENTATION"):
        return evidence_type
    if str(meta.get("category") or "").lower() == "readme":
        return "README"
    name = str(path or "").lower().rsplit("/", 1)[-1]
    return "README" if name in ("readme", "readme.md", "readme.rst") else "DOCUMENTATION"


def _file_meta_by_path(analysis: Any) -> dict[str, dict[str, Any]]:
    meta: dict[str, dict[str, Any]] = {}
    if not isinstance(analysis, dict):
        return meta
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    for item in sampling.get("files") or []:
        if isinstance(item, dict) and item.get("path"):
            meta[str(item["path"])] = {
                "category": str(item.get("category") or ""),
                "evidence_type": str(item.get("evidence_type") or ""),
            }
    return meta


def _validate_evidence(
    raw_items: Any,
    files_by_path: dict[str, str],
    *,
    allow_documentation: bool = False,
    file_meta_by_path: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    if not isinstance(raw_items, list):
        return valid, rejected
    meta_by_path = file_meta_by_path or {}
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        path = str(raw.get("path") or raw.get("file_path") or "").strip()
        excerpt = str(raw.get("excerpt") or raw.get("code") or "").strip()
        if not path or path not in files_by_path:
            rejected.append({"path": path, "reason": "path_not_sampled", "excerpt": excerpt[:120]})
            continue
        content = files_by_path.get(path, "")
        start, end, found = _find_excerpt_lines(
            content,
            excerpt,
            declared_start=_to_int(raw.get("line_start")),
            declared_end=_to_int(raw.get("line_end")),
        )
        if not found or start is None:
            rejected.append({"path": path, "reason": "excerpt_not_in_source", "excerpt": excerpt[:120]})
            continue
        meta = meta_by_path.get(path) or {}
        is_source = _is_source_path(path) or (_is_test_path(path) and not _is_documentation_path(path, meta))
        if not is_source:
            # 源码深度分析不接受 README/文档冒充实现证据；文档优先类型可核验文档原文，
            # 但会明确标注为 README/DOCUMENTATION，不能转成源码事实。
            if not (allow_documentation and _is_documentation_path(path, meta)):
                rejected.append({"path": path, "reason": "not_source_path", "excerpt": excerpt[:120]})
                continue
        symbol = str(raw.get("symbol") or "").strip()
        if symbol:
            lines = content.splitlines()
            nearby = "\n".join(
                lines[max(0, start - 6) : min(len(lines), (end or start) + 6)]
            )
            if symbol not in nearby:
                symbol = ""
        if is_source:
            evidence_type = "SOURCE_CODE"
            is_documentation = False
            is_test = _is_test_path(path)
        else:
            evidence_type = _documentation_evidence_type(path, meta)
            is_documentation = True
            is_test = False
        valid.append({
            "path": path,
            "line_start": start,
            "line_end": end or start,
            "symbol": symbol,
            "excerpt": excerpt[:500],
            "evidence_type": evidence_type,
            "is_test": is_test,
            "is_documentation": is_documentation,
        })
    return valid, rejected


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _numbers_supported(text: str, evidence_text: str) -> bool:
    """模型回答中的数字/单位必须能在其引用的源码证据中找到，防止顺手编造数据。"""
    numbers = _NUMBER_TOKEN_RE.findall(str(text or ""))
    if not numbers:
        return True
    evidence_compact = str(evidence_text or "")
    return all(number in evidence_compact for number in numbers)


def _text_overlap(a: str, b: str) -> float:
    """轻量 bigram Jaccard，用于拒绝把 README 原句包装成独立发现。"""
    def _grams(text: str) -> set[str]:
        clean = re.sub(r"\s+", "", str(text or "").lower())
        if len(clean) < 2:
            return {clean} if clean else set()
        return {clean[i : i + 2] for i in range(len(clean) - 1)}
    grams_a, grams_b = _grams(a), _grams(b)
    if not grams_a or not grams_b:
        return 0.0
    return len(grams_a & grams_b) / len(grams_a | grams_b)


_DOC_FOCUS_TERMS: tuple[str, ...] = (
    "安装", "使用", "配置", "运行", "启动", "快速开始", "功能", "特性", "亮点", "定位",
    "面向", "目标", "用户", "性能", "延迟", "基准", "测试", "限制", "不支持", "许可",
    "维护", "版本", "示例", "前置", "要求", "环境", "命令", "错误",
    "install", "usage", "config", "run", "serve", "quickstart", "getting started",
    "features", "overview", "performance", "benchmark", "limitation", "limitations",
    "license", "maintain", "example", "prerequisite", "requirement", "demo", "release",
)


def _numbered_doc_excerpt(content: str, max_chars: int, focus_terms: tuple[str, ...]) -> str:
    """生成带行号的文档摘录：优先标题与高频关注词附近行，受字符预算约束。"""
    text = str(content or "")
    if not text.strip() or max_chars <= 0:
        return ""
    lines = text.splitlines()
    if not lines:
        return ""
    indices: set[int] = set(range(min(len(lines), 32)))
    matches: list[tuple[int, int]] = []
    for index, line in enumerate(lines):
        lowered = line.lower()
        score = sum(1 for term in focus_terms if term and term in lowered)
        if line.lstrip().startswith("#"):
            score += 1
        if score:
            matches.append((score, index))
    for _score, index in sorted(matches, key=lambda item: (-item[0], item[1]))[:16]:
        for offset in range(max(0, index - 3), min(len(lines), index + 4)):
            indices.add(offset)
    out: list[str] = []
    used = 0
    previous = -1
    for index in sorted(indices):
        if index >= len(lines):
            break
        if previous >= 0 and index > previous + 1:
            out.append("…")
            used += 2
        rendered = f"{index + 1:4d}| {lines[index]}"
        if out and used + len(rendered) + 1 > max_chars:
            out.append("…（文档摘录按预算截断）")
            break
        out.append(rendered)
        used += len(rendered) + 1
        previous = index
    return "\n".join(out)


def _build_documentation_context(
    analysis: Any,
    *,
    report: dict[str, Any] | None = None,
    budget: dict[str, Any] | None = None,
    readme_text: str = "",
) -> dict[str, Any]:
    """为文档优先类型构造 README/官方文档/Release 的可定位摘录（受预算约束）。"""
    budget = budget or {}
    limit = int(budget.get("documentation_limit") or 0)
    total_chars = int(budget.get("documentation_char_limit") or 0)
    per_file = int(budget.get("documentation_per_file_chars") or 0) or total_chars
    if limit <= 0 or total_chars <= 0:
        return {"documents": [], "project_facts": []}
    files: list[dict[str, Any]] = []
    meta_by_path = _file_meta_by_path(analysis)
    sampling = analysis.get("sampling") if isinstance(analysis, dict) and isinstance(analysis.get("sampling"), dict) else {}
    for item in sampling.get("files") or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        content = str(item.get("content") or item.get("excerpt") or "").strip()
        if not content:
            continue
        meta = meta_by_path.get(path) or {
            "category": str(item.get("category") or ""),
            "evidence_type": str(item.get("evidence_type") or ""),
        }
        if not _is_documentation_path(path, meta):
            continue
        if _is_source_path(path):
            continue
        files.append({
            "path": path,
            "category": str(meta.get("category") or ""),
            "evidence_type": _documentation_evidence_type(path, meta),
            "content": content,
        })
    if not any(item["evidence_type"] == "README" for item in files) and str(readme_text or "").strip():
        files.insert(0, {
            "path": "README.md",
            "category": "readme",
            "evidence_type": "README",
            "content": str(readme_text),
        })
    files.sort(key=lambda item: (0 if item["evidence_type"] == "README" else 1, item["path"]))
    focus_terms = list(_DOC_FOCUS_TERMS)
    for area in (budget.get("research_areas") or []):
        if isinstance(area, dict):
            focus_terms.extend(re.findall(r"[A-Za-z]{3,}|[\u4e00-\u9fff]{2,4}", str(area.get("focus") or "")))
    for key in budget.get("research_dimensions") or []:
        for token in re.findall(r"[A-Za-z]{3,}|[\u4e00-\u9fff]{2,4}", str(key)):
            focus_terms.append(token.lower())
    terms = tuple(dict.fromkeys(term for term in focus_terms if term))
    documents: list[dict[str, Any]] = []
    used = 0
    for item in files:
        if len(documents) >= limit:
            break
        remaining = min(per_file, total_chars - used)
        if remaining < 160:
            break
        excerpt = _numbered_doc_excerpt(item["content"], remaining, terms)
        if not excerpt.strip():
            continue
        documents.append({
            "path": item["path"],
            "category": item["category"],
            "evidence_type": item["evidence_type"],
            "excerpt": excerpt,
            "chars": len(excerpt),
        })
        used += len(excerpt)
    project_facts: list[str] = []
    for section in (analysis.get("sections") if isinstance(analysis, dict) else []) or []:
        if not isinstance(section, dict):
            continue
        if str(section.get("key") or "") in ("project_highlights", "limitations"):
            content = _clean(section.get("content") or "")
            if content:
                project_facts.append(content[:800])
    return {"documents": documents, "project_facts": project_facts}


def _attach_documentation(
    report: dict[str, Any],
    analysis: Any,
    budget: dict[str, Any],
    *,
    readme_text: str = "",
) -> dict[str, Any]:
    if not isinstance(report, dict) or not report:
        return report
    docs = _build_documentation_context(
        analysis, report=report, budget=budget, readme_text=readme_text
    )
    report["documentation"] = docs["documents"]
    report["project_facts"] = docs["project_facts"]
    return report


_DOC_AREA_KEYWORDS: dict[str, tuple[str, ...]] = {
    "adoption_usage": (
        "install", "安装", "setup", "配置", "config", "usage", "使用", "快速开始",
        "quickstart", "getting started", "prerequisite", "要求", "启动", "serve", "run", "命令",
    ),
    "setup_prerequisites": (
        "install", "安装", "setup", "配置", "prerequisite", "要求", "环境", "require",
        "依赖", "版本", "version", "windows", "linux", "macos", "支持",
    ),
    "usage_steps": (
        "install", "安装", "usage", "使用", "serve", "run", "启动", "config", "配置",
        "命令", "quickstart", "getting started", "example", "示例",
    ),
    "troubleshooting_examples": (
        "error", "错误", "problem", "问题", "troubleshoot", "常见", "issue", "fix",
        "失败", "limitation", "限制", "不支持", "example", "示例",
    ),
}


def _analysis_doc_sources(analysis: Any) -> list[tuple[str, str, str]]:
    """从分析结果的 sampling.files 提取 README/文档源文件。"""
    sources: list[tuple[str, str, str]] = []
    meta_by_path = _file_meta_by_path(analysis)
    sampling = analysis.get("sampling") if isinstance(analysis, dict) and isinstance(analysis.get("sampling"), dict) else {}
    for item in sampling.get("files") or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        content = str(item.get("content") or item.get("excerpt") or "")
        if not content.strip():
            continue
        meta = meta_by_path.get(path) or {
            "category": str(item.get("category") or ""),
            "evidence_type": str(item.get("evidence_type") or ""),
        }
        if _is_source_path(path) or not _is_documentation_path(path, meta):
            continue
        sources.append((path, _documentation_evidence_type(path, meta), content))
    return sources


def _doc_area_entry(
    key: str,
    area_def: dict[str, Any] | None,
    doc_sources: list[tuple[str, str, str]],
    claims: list[dict[str, Any]],
) -> dict[str, Any]:
    area_def = area_def or {}
    label = str(area_def.get("label") or AREA_LABELS.get(key, key))
    focus = str(area_def.get("focus") or AREA_FOCUS.get(key, ""))
    keywords = list(_DOC_AREA_KEYWORDS.get(key) or ())
    keywords.extend(re.findall(r"[A-Za-z]{3,}|[\u4e00-\u9fff]{2,4}", f"{label} {focus}".lower()))
    keywords = [item for item in dict.fromkeys(keywords) if item]
    evidence: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for path, evidence_type, content in doc_sources:
        for line_no, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith(("```", "~~~", "![", "[![")):
                continue
            lowered = stripped.lower()
            if any(keyword in lowered for keyword in keywords):
                if (path, line_no) in seen:
                    continue
                seen.add((path, line_no))
                evidence.append({
                    "path": path,
                    "line_start": line_no,
                    "line_end": line_no,
                    "excerpt": stripped[:220],
                    "kind": "readme_claim" if evidence_type == "README" else "documentation",
                    "evidence_type": evidence_type,
                })
                if len(evidence) >= 6:
                    break
        if len(evidence) >= 6:
            break
    if len(evidence) < 4:
        for claim in claims:
            text = str(claim.get("text") or "")
            if not text:
                continue
            lowered = text.lower()
            if keywords and not any(keyword in lowered for keyword in keywords):
                continue
            line_no = int(claim.get("readme_line") or 1)
            evidence.append({
                "path": "README.md",
                "line_start": line_no,
                "line_end": line_no,
                "excerpt": text[:220],
                "kind": "readme_claim",
                "evidence_type": "README",
            })
            if len(evidence) >= 6:
                break
    status = "readme_only" if evidence else "unknown"
    if status == "readme_only":
        summary = (
            f"README/文档中定位到 {len(evidence)} 条相关说明；"
            "这是文档自述，未经源码/实测验证（状态：readme_only）"
        )
        unknowns: list[str] = []
    else:
        summary = f"{label}：README/文档中没有足够证据（状态：unknown）"
        unknowns = [f"{label}：README/文档中没有足够证据"]
    return {
        "key": key,
        "label": label,
        "focus": focus,
        "status": status,
        "summary": summary,
        "evidence": evidence[:8],
        "unknowns": unknowns,
    }


def _areas_for_profile(
    report: dict[str, Any],
    analysis: Any,
    budget: dict[str, Any],
) -> list[dict[str, Any]]:
    """按文章类型的研究维度重建报告 areas（标准维度复用源码分析，文档维度用文档定位）。"""
    dims = [str(item) for item in (budget.get("research_dimensions") or []) if str(item)]
    if not dims:
        return [item for item in report.get("areas") or [] if isinstance(item, dict)]
    existing_by_key = {
        str(item.get("key")): item
        for item in report.get("areas") or []
        if isinstance(item, dict) and item.get("key")
    }
    defs_by_key = {
        str(item.get("key")): item
        for item in (budget.get("research_areas") or RESEARCH_AREAS)
        if isinstance(item, dict) and item.get("key")
    }
    doc_sources = _analysis_doc_sources(analysis)
    claims = [claim for claim in report.get("readme_claims") or [] if isinstance(claim, dict)]
    areas: list[dict[str, Any]] = []
    for key in dims:
        area_def = defs_by_key.get(key)
        # 自定义文档维度（adoption_usage 等）即使旧报告没有，也按文档定位重建；
        # 标准源码/文档混合维度优先保留确定性分析摘要。
        if key in existing_by_key and key not in _DOC_AREA_KEYWORDS:
            areas.append(existing_by_key[key])
        else:
            areas.append(_doc_area_entry(key, area_def, doc_sources, claims))
    return areas


def _normalize_base_report(
    analysis: Any,
    *,
    topic_text: str = "",
    readme_text: str = "",
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(analysis, dict):
        return {}
    budget = _research_profile(profile)
    module_limit = max(1, int(budget.get("source_module_limit") or 5))
    existing = analysis.get("research")
    if isinstance(existing, dict) and (existing.get("modules") or existing.get("readme_claims")):
        report = dict(existing)
        modules = [module for module in report.get("modules") or [] if isinstance(module, dict)]
        claims = [claim for claim in report.get("readme_claims") or [] if isinstance(claim, dict)]
        selected = select_research_modules(modules, topic_text, limit=module_limit)
        report["selected_modules"] = [str(module.get("path")) for module in selected]
        report["selected_module_details"] = [
            {
                "path": module.get("path"),
                "selection_score": module.get("selection_score"),
                "selection_reason": module.get("selection_reason"),
            }
            for module in selected
        ]
        # 研究任务按文章类型重建：项目推荐/教程不继承默认 7 个源码任务
        report["tasks"] = build_research_tasks(
            modules,
            claims,
            selected,
            topic_text=topic_text,
            areas=budget.get("research_areas"),
            task_templates=budget.get("task_templates"),
            dimension_keys=budget.get("research_dimensions"),
            dimension_limit=budget.get("dimension_limit"),
            evidence_per_task=budget.get("evidence_per_task", 4),
        )
        report["topic"] = topic_text or str(report.get("topic") or "")
        report["research_dimensions"] = list(budget.get("research_dimensions") or [])
        report["research_budget"] = research_budget_for_type(budget.get("article_type", ""))
        report["areas"] = _areas_for_profile(report, analysis, budget)
        coverage = dict(report.get("coverage") or {})
        coverage["research_selected_modules"] = len(selected)
        coverage["research_dimension_count"] = len(report.get("tasks") or [])
        coverage["areas_with_source_evidence"] = sum(
            1 for area in report["areas"] if area.get("status") == "source_supported"
        )
        coverage["areas_unknown"] = sum(
            1 for area in report["areas"] if area.get("status") == "unknown"
        )
        report["coverage"] = coverage
        return _attach_documentation(report, analysis, budget, readme_text=readme_text)
    # 旧分析/测试分析没有 research 字段：从 sampling.files 的 sampled 内容兜底构建
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    files = sampling.get("files") if isinstance(sampling.get("files"), list) else []
    sampled = [
        {
            "path": item.get("path"),
            "category": item.get("category") or "source",
            "content": item.get("content") or "",
        }
        for item in files
        if isinstance(item, dict)
    ]
    if not any(str(item.get("content") or "").strip() for item in sampled) and not str(readme_text or "").strip():
        return {}
    report = build_repository_research(
        repo={
            "full_name": analysis.get("project") or "",
            "language": "",
            "created_at": analysis.get("created_at") or "",
            "pushed_at": analysis.get("pushed_at") or "",
            "open_issues_count": analysis.get("open_issues_count"),
        },
        readme=readme_text or "",
        sampled=sampled,
        topic_text=topic_text,
        areas=budget.get("research_areas"),
        task_templates=budget.get("task_templates"),
        dimension_keys=budget.get("research_dimensions"),
        dimension_limit=budget.get("dimension_limit"),
        evidence_per_task=budget.get("evidence_per_task", 4),
        module_limit=module_limit,
    )
    report["research_dimensions"] = list(budget.get("research_dimensions") or [])
    report["research_budget"] = research_budget_for_type(budget.get("article_type", ""))
    return _attach_documentation(report, analysis, budget, readme_text=readme_text)


def enrich_analysis_with_research(
    analysis: dict[str, Any],
    *,
    topic_text: str = "",
    readme_text: str = "",
    profile: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """返回 (enriched_analysis, deterministic_research_report)，并补齐可核验证据索引。"""
    report = _normalize_base_report(
        analysis, topic_text=topic_text, readme_text=readme_text, profile=profile
    )
    if not report:
        return analysis, {}
    enriched = dict(analysis)
    enriched["research"] = report
    existing_index = [
        item for item in (enriched.get("evidence_index") or []) if isinstance(item, dict)
    ]
    seen_keys = {
        (
            str(item.get("path") or ""),
            _to_int(item.get("line_start")),
            _to_int(item.get("line_end")),
            _compact(item.get("excerpt") or ""),
        )
        for item in existing_index
    }
    seen_ids = {str(item.get("evidence_id") or "") for item in existing_index}
    added = 0
    for entry in report.get("evidence_entries") or []:
        if not isinstance(entry, dict):
            continue
        key = (
            str(entry.get("path") or ""),
            _to_int(entry.get("line_start")),
            _to_int(entry.get("line_end")),
            _compact(entry.get("excerpt") or ""),
        )
        if key in seen_keys:
            continue
        evidence_id = str(entry.get("evidence_id") or "")
        if not evidence_id or evidence_id in seen_ids:
            evidence_id = f"src-ev-{len(existing_index) + 1}"
        seen_keys.add(key)
        seen_ids.add(evidence_id)
        existing_index.append({**entry, "evidence_id": evidence_id})
        added += 1
    enriched["evidence_index"] = existing_index
    report["evidence_entries_added"] = added
    return enriched, report


def _files_by_path(analysis: Any) -> dict[str, str]:
    files: dict[str, str] = {}
    if not isinstance(analysis, dict):
        return files
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    for item in sampling.get("files") or []:
        if isinstance(item, dict) and item.get("path"):
            files[str(item["path"])] = str(item.get("content") or item.get("excerpt") or "")
    return files


def _model_prompt_modules(report: dict[str, Any], selected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    modules_by_path = {
        str(module.get("path")): module
        for module in report.get("modules") or []
        if isinstance(module, dict)
    }
    prompt_modules: list[dict[str, Any]] = []
    for item in selected or []:
        path = str(item.get("path") or "")
        module = modules_by_path.get(path) or item
        prompt_modules.append({
            "path": path,
            "language": module.get("language") or "",
            "summary": module.get("summary") or "",
            "symbols": [
                {
                    "name": symbol.get("name"),
                    "kind": symbol.get("kind"),
                    "line_start": symbol.get("line_start"),
                    "line_end": symbol.get("line_end"),
                    "signature": symbol.get("signature"),
                    "calls": symbol.get("calls") or [],
                }
                for symbol in (module.get("symbols") or [])[:18]
            ],
            "imports": module.get("imports") or [],
            "calls": module.get("calls") or [],
            "routes": module.get("routes") or [],
            "hooks": module.get("hooks") or [],
            "tests": module.get("tests") or [],
            "benchmarks": module.get("benchmarks") or [],
            "design_signals": module.get("design_signals") or [],
            "selection_reason": item.get("selection_reason") or "",
            # 给模型的实际源码摘录（带行号）；不是整文件，不靠 README 摘要
            "excerpt": module.get("excerpt") or "",
        })
    return prompt_modules


def build_research_prompt_payload(
    report: dict[str, Any],
    *,
    topic_text: str = "",
    module_char_limit: int = 1600,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造发给模型的研究任务与动态选择的源码模块（预算在任务/模块筛选阶段生效）。"""
    budget = _research_profile(profile)
    module_limit = max(1, int(budget.get("source_module_limit") or 5))
    module_char_limit = max(200, int(budget.get("module_char_limit") or module_char_limit))
    modules = [module for module in report.get("modules") or [] if isinstance(module, dict)]
    selected = select_research_modules(modules, topic_text, limit=module_limit)
    if not selected:
        selected = [module for module in modules[: max(1, min(module_limit, 4))]]
    prompt_modules = _model_prompt_modules(report, selected)
    for module in prompt_modules:
        excerpt = str(module.get("excerpt") or "")
        if len(excerpt) > module_char_limit:
            module["excerpt"] = excerpt[:module_char_limit] + "\n…（摘录按预算截断）"
    tasks = (report.get("tasks") or [])[: max(1, int(budget.get("dimension_limit") or 7))]
    claim_limit = int(budget.get("readme_claim_limit") or 12)
    finding_limit = int(budget.get("finding_limit") or 12)
    docs_limit = int(budget.get("documentation_limit") or 0)
    documentation = [
        {
            "path": doc.get("path"),
            "evidence_type": doc.get("evidence_type"),
            "excerpt": doc.get("excerpt"),
        }
        for doc in (report.get("documentation") or [])[: max(0, docs_limit)]
        if isinstance(doc, dict)
    ]
    project_facts = [
        str(item) for item in (report.get("project_facts") or []) if str(item).strip()
    ][:4]
    claims = [
        {
            "claim_id": claim.get("claim_id"),
            "text": claim.get("text"),
            "area": claim.get("area"),
            "verification_status": claim.get("verification_status"),
            "note": claim.get("note"),
        }
        for claim in (report.get("readme_claims") or [])[:claim_limit]
        if isinstance(claim, dict)
    ]
    deterministic_findings = [
        {
            "finding_id": finding.get("finding_id"),
            "area": finding.get("area"),
            "statement": finding.get("statement"),
            "why_it_matters": finding.get("why_it_matters"),
            "evidence": finding.get("evidence") or [],
        }
        for finding in (report.get("findings") or [])[:finding_limit]
        if isinstance(finding, dict)
    ]
    return {
        "tasks": tasks,
        "modules": prompt_modules,
        "selected_modules": [module.get("path") for module in prompt_modules],
        "readme_claims": claims,
        "deterministic_findings": deterministic_findings,
        "documentation": documentation,
        "project_facts": project_facts,
        "readme_claim_count": len(claims),
        "source_module_count": len(modules),
        "research_dimensions": list(budget.get("research_dimensions") or []),
        "source_module_limit": module_limit,
        "source_sampling": {
            "sampled_source_files": len(modules),
            "selected_modules": len(prompt_modules),
            "limit": module_limit,
        },
    }


def validate_research_output(
    data: Any,
    *,
    base_report: dict[str, Any],
    analysis: Any,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """校验模型对研究任务的回答、源码证据与独立发现，输出最终研究报告。"""
    budget = _research_profile(profile)
    evidence_per_answer = max(1, int(budget.get("evidence_per_task") or 8))
    evidence_per_finding = max(1, int(budget.get("evidence_per_finding") or 4))
    allow_documentation = str(budget.get("mode") or "source_deep") != "source_deep"
    files_by_path = _files_by_path(analysis)
    file_meta_by_path = _file_meta_by_path(analysis)
    area_labels = {str(k): str(v) for k, v in (budget.get("area_labels") or {}).items()}
    allowed_areas = {str(item) for item in (budget.get("research_dimensions") or []) if str(item)}
    default_area = next(iter(budget.get("research_dimensions") or []), "core_modules")
    tasks = [task for task in base_report.get("tasks") or [] if isinstance(task, dict)]
    task_by_id = {str(task.get("task_id")): task for task in tasks}
    data = data if isinstance(data, dict) else {}
    raw_answers = data.get("answers") if isinstance(data.get("answers"), list) else []
    answer_by_task: dict[str, dict] = {}
    rejected_evidence: list[dict[str, Any]] = []
    contradictions: list[dict[str, Any]] = []

    for raw in raw_answers:
        if not isinstance(raw, dict):
            continue
        task_id = str(raw.get("task_id") or raw.get("id") or "").strip()
        if not task_id or task_id not in task_by_id:
            continue
        task = task_by_id[task_id]
        category = str(raw.get("category") or raw.get("claim_category") or "unknown").strip()
        if category not in _CATEGORIES:
            category = "unknown"
        evidence, bad = _validate_evidence(
            raw.get("evidence"),
            files_by_path,
            allow_documentation=allow_documentation,
            file_meta_by_path=file_meta_by_path,
        )
        rejected_evidence.extend(bad)
        answer_text = _clean(raw.get("answer") or raw.get("conclusion") or "")
        unknowns: list[str] = []
        if isinstance(raw.get("unknowns"), list):
            unknowns.extend(_clean(item) for item in raw.get("unknowns") if _clean(item))
        valid_source_evidence = [
            item for item in evidence
            if item.get("evidence_type") == "SOURCE_CODE" and not item.get("is_test")
        ]
        test_evidence = [
            item for item in evidence
            if item.get("evidence_type") == "SOURCE_CODE"
            and (
                item.get("is_test")
                or _is_test_path(item["path"])
                or _TEST_MARKERS.search(item.get("excerpt") or "")
            )
        ]
        note = ""
        if category in ("source_implementation", "test_result"):
            if category == "source_implementation" and not valid_source_evidence:
                category = "unknown"
                note = "缺少可核验源码证据，已将原回答降级为未知；不得写成已实现"
                unknowns.append(note)
            elif category == "test_result" and not test_evidence:
                if valid_source_evidence:
                    category = "source_implementation"
                    note = "未提供测试/基准文件或测试断言证据，已按源码实现证据处理，不能写成测试验证结果"
                else:
                    category = "unknown"
                    note = "缺少测试/基准证据，已将原回答降级为未知"
                    unknowns.append(note)
            elif not answer_text:
                category = "unknown"
                note = "回答为空，已标记为未知"
                unknowns.append(note)
            elif not _numbers_supported(
                answer_text,
                "\n".join(str(item.get("excerpt") or "") for item in evidence),
            ):
                category = "unknown"
                note = "回答中的数字/单位未能出现在引用的源码证据中，已降级为未知"
                unknowns.append(note)
        elif category == "readme_claim":
            note = (
                "仅项目文档/README 自述，不作为源码实现证据，也不能写成源码已验证"
                if allow_documentation
                else "仅 README/文档声称，不作为源码实现证据"
            )
        elif category == "author_inference":
            note = "作者推断，不是源码事实"
        else:
            if not unknowns:
                unknowns.append("证据不足或源码无法确认，保持未知")
        area_key = str(task.get("area") or "")
        answer_by_task[task_id] = {
            "task_id": task_id,
            "area": task.get("area"),
            "area_label": task.get("area_label") or area_labels.get(area_key) or AREA_LABELS.get(area_key, ""),
            "question": task.get("question") or "",
            "answer": answer_text if category != "unknown" else (answer_text or "证据不足，无法回答"),
            "category": category,
            "claim_category": category,
            "confidence": _clamp_confidence(raw.get("confidence")),
            "evidence": evidence[:evidence_per_answer],
            "evidence_types": [
                item.get("evidence_type") for item in evidence[:evidence_per_answer]
            ],
            "unknowns": list(dict.fromkeys(unknowns)),
            "note": note,
            "evidence_rejected": len(bad),
        }
        if category == "unknown" and answer_text:
            # 保留原回答文本仅作审计线索，明确标注不能用于文章
            answer_by_task[task_id]["rejected_answer"] = answer_text[:500]
            answer_by_task[task_id]["answer"] = "证据不足，无法确认"
        if raw.get("contradicts_readme") or raw.get("readme_claim_mismatch"):
            contradictions.append({
                "task_id": task_id,
                "area": task.get("area"),
                "contradicts_readme": True,
                "note": _clean(raw.get("contradicts_readme") or raw.get("readme_claim_mismatch")),
            })

    # 每个任务必须有一个答案；未回答的任务明确标记 unknown，不假装完成研究
    answers: list[dict[str, Any]] = []
    unknowns: list[str] = []
    for task in tasks:
        task_id = str(task.get("task_id"))
        answer = answer_by_task.get(task_id)
        if answer is None:
            area_key = str(task.get("area") or "")
            answer = {
                "task_id": task_id,
                "area": task.get("area"),
                "area_label": task.get("area_label") or area_labels.get(area_key) or AREA_LABELS.get(area_key, ""),
                "question": task.get("question") or "",
                "answer": "证据不足，无法回答",
                "category": "unknown",
                "claim_category": "unknown",
                "confidence": 0.0,
                "evidence": [],
                "evidence_types": [],
                "unknowns": ["模型未回答该研究任务，保持未知"],
                "note": "未回答",
                "evidence_rejected": 0,
            }
        answers.append(answer)
        for item in answer.get("unknowns") or []:
            if item and item not in unknowns:
                unknowns.append(str(item))
        task["status"] = "answered" if answer.get("category") not in ("unknown",) else "unknown"
        task["answer_category"] = answer.get("category")
        task["answered_evidence_paths"] = [
            item.get("path") for item in answer.get("evidence") or []
        ]

    # 独立发现：模型发现必须带源码证据、且有独立解释（不是 README 功能复述）
    readme_claim_texts = [
        str(claim.get("text") or "")
        for claim in base_report.get("readme_claims") or []
        if isinstance(claim, dict)
    ]
    findings: list[dict[str, Any]] = []
    finding_seen: set[str] = set()
    rejected_findings: list[dict[str, Any]] = []

    def _add_finding(finding: dict[str, Any]) -> None:
        statement = _clean(finding.get("statement") or "")
        key = statement.lower()
        if not statement or key in finding_seen:
            return
        finding_seen.add(key)
        findings.append(finding)

    # 确定性发现作为基础（来自源码解析/调用链/测试与 README 不一致）；
    # 文档优先类型只保留属于本类型研究维度的发现，避免项目推荐被源码细节占据。
    for finding in base_report.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        if (
            allow_documentation
            and allowed_areas
            and str(finding.get("area") or "") not in allowed_areas
        ):
            continue
        _add_finding({
            **finding,
            "origin": finding.get("origin") or "deterministic_source_analysis",
        })

    raw_findings = data.get("findings") if isinstance(data.get("findings"), list) else []
    for raw in raw_findings:
        if not isinstance(raw, dict):
            continue
        statement = _clean(raw.get("statement") or raw.get("finding") or "")
        why = _clean(raw.get("why_it_matters") or raw.get("significance") or "")
        if not statement:
            continue
        evidence, bad = _validate_evidence(
            raw.get("evidence"),
            files_by_path,
            allow_documentation=allow_documentation,
            file_meta_by_path=file_meta_by_path,
        )
        rejected_evidence.extend(bad)
        source_evidence = [
            item for item in evidence if item.get("evidence_type") == "SOURCE_CODE"
        ]
        doc_evidence = [
            item for item in evidence
            if item.get("evidence_type") in ("README", "DOCUMENTATION")
        ]
        if len(statement) < 12:
            rejected_findings.append({"statement": statement[:160], "reason": "发现过于空泛"})
            continue
        if not why:
            rejected_findings.append({"statement": statement[:160], "reason": "缺少独立解释/意义"})
            continue
        raw_area = str(raw.get("area") or "").strip()
        if allow_documentation and allowed_areas and raw_area and raw_area not in allowed_areas:
            rejected_findings.append(
                {"statement": statement[:160], "reason": "研究维度不在本文章类型范围内"}
            )
            continue
        finding_area = raw_area or str(default_area)
        if not source_evidence:
            if allow_documentation and doc_evidence:
                # 文档优先类型的发现只能标为项目文档自述；build_research_facts 不会把它转成源码事实
                _add_finding({
                    "finding_id": str(raw.get("finding_id") or f"model-finding-{len(findings) + 1}"),
                    "area": finding_area,
                    "statement": statement,
                    "why_it_matters": why,
                    "evidence": doc_evidence[:evidence_per_finding],
                    "confidence": _clamp_confidence(raw.get("confidence") or 0.75),
                    "origin": "model_research",
                    "claim_category": "readme_claim",
                })
                continue
            rejected_findings.append({"statement": statement[:160], "reason": "缺少可核验源码证据"})
            continue
        if any(_text_overlap(statement, claim) >= 0.78 for claim in readme_claim_texts):
            rejected_findings.append({"statement": statement[:160], "reason": "只是复述 README 声称"})
            continue
        category = str(raw.get("claim_category") or raw.get("category") or "source_finding")
        if category not in ("source_finding", "source_implementation", "author_inference", "test_result"):
            category = "source_finding"
        _add_finding({
            "finding_id": str(raw.get("finding_id") or f"model-finding-{len(findings) + 1}"),
            "area": finding_area,
            "statement": statement,
            "why_it_matters": why,
            "evidence": source_evidence[:evidence_per_finding],
            "confidence": _clamp_confidence(raw.get("confidence") or 0.75),
            "origin": "model_research",
            "claim_category": category,
        })

    # 模型报告的 README 声称不一致需要落入合法 claim，并保守处理
    claim_by_text = {
        _clean(claim.get("text") or "").lower(): claim
        for claim in base_report.get("readme_claims") or []
        if isinstance(claim, dict)
    }
    claim_mismatches: list[dict[str, Any]] = []
    raw_mismatches = data.get("readme_claim_mismatches") if isinstance(data.get("readme_claim_mismatches"), list) else []
    for raw in raw_mismatches:
        if not isinstance(raw, dict):
            continue
        claim_text = _clean(raw.get("claim") or "")
        key = claim_text.lower()
        matched = claim_by_text.get(key)
        if not matched:
            # 允许模型用近似的 claim 文本；不凭空制造 README 声称
            matched = next(
                (
                    claim for claim in base_report.get("readme_claims") or []
                    if isinstance(claim, dict) and claim_text and _text_overlap(claim_text, str(claim.get("text") or "")) >= 0.6
                ),
                None,
            )
        if not matched:
            continue
        verdict = str(raw.get("verdict") or "unverified").strip()
        if verdict not in ("unverified", "partial", "contradicted"):
            verdict = "unverified"
        note = _clean(raw.get("reason") or "")
        if verdict in ("unverified", "contradicted"):
            matched["verification_status"] = "readme_only"
        elif verdict == "partial" and matched.get("verification_status") == "source_verified":
            matched["verification_status"] = "partial_source_evidence"
        matched["model_verdict"] = verdict
        matched["model_note"] = note
        claim_mismatches.append({
            "claim_id": matched.get("claim_id"),
            "claim": matched.get("text"),
            "verdict": verdict,
            "reason": note,
        })

    claims = [claim for claim in base_report.get("readme_claims") or [] if isinstance(claim, dict)]
    unverified_claims = [
        claim for claim in claims if claim.get("verification_status") == "readme_only"
    ]
    partially_verified_claims = [
        claim for claim in claims if claim.get("verification_status") == "partial_source_evidence"
    ]
    for claim in unverified_claims:
        if allow_documentation:
            text = (
                f"README/文档声称「{claim.get('text')}」属于项目文档自述，"
                "未经源码或实测验证，不能写成源码已验证"
            )
        else:
            text = f"README 声称「{claim.get('text')}」源码无法完整验证，不能写成已实现"
        if text not in unknowns:
            unknowns.append(text)

    # 领域未知项进入报告级 unknowns
    for area in base_report.get("areas") or []:
        if not isinstance(area, dict):
            continue
        for item in area.get("unknowns") or []:
            if item and item not in unknowns:
                unknowns.append(str(item))
    if contradictions:
        for item in contradictions:
            text = f"模型标注 README 与源码不一致：{item.get('note') or '需人工复核'}"
            if text not in unknowns:
                unknowns.append(text)

    # 研究结果进入写作的优先级：先按类型的来源/维度偏好排序，再按预算限量。
    origin_order = {str(name): index for index, name in enumerate(budget.get("finding_origin_priority") or [])}
    area_order = {str(name): index for index, name in enumerate(budget.get("finding_area_priority") or [])}

    source_deep = str(budget.get("mode") or "source_deep") == "source_deep"

    def _finding_rank(item: dict[str, Any]) -> tuple[int, int, float]:
        origin = str(item.get("origin") or "")
        area = str(item.get("area") or "")
        origin_rank = origin_order.get(origin, len(origin_order))
        area_rank = area_order.get(area, len(area_order))
        if source_deep:
            return (origin_rank, area_rank, -float(item.get("confidence") or 0))
        # 文档优先类型先按类型研究维度排序，确保项目亮点/使用步骤优先于源码细节。
        return (area_rank, origin_rank, -float(item.get("confidence") or 0))

    finding_limit = max(1, int(budget.get("finding_limit") or 12))
    findings = sorted(findings, key=_finding_rank)[:finding_limit]

    report = {
        **base_report,
        "research_dimensions": list(budget.get("research_dimensions") or []),
        "research_budget": research_budget_for_type(budget.get("article_type", "")),
        "tasks": tasks,
        "answers": answers,
        "findings": findings,
        "unknowns": list(dict.fromkeys(unknowns)),
        "unverified_readme_claims": unverified_claims,
        "partially_verified_readme_claims": partially_verified_claims,
        "claim_mismatches": claim_mismatches,
        "contradictions": contradictions,
        "model_used": True,
        "validation": {
            "tasks_total": len(tasks),
            "tasks_answered": sum(1 for answer in answers if answer.get("category") != "unknown"),
            "tasks_unknown": sum(1 for answer in answers if answer.get("category") == "unknown"),
            "source_answers": sum(
                1 for answer in answers if answer.get("category") in ("source_implementation", "test_result")
            ),
            "documentation_answers": sum(
                1 for answer in answers
                if answer.get("category") == "readme_claim"
                and any(
                    item.get("evidence_type") in ("README", "DOCUMENTATION")
                    for item in answer.get("evidence") or []
                )
            ),
            "evidence_rejected": len(rejected_evidence),
            "findings_total": len(findings),
            "findings_from_model": sum(1 for finding in findings if finding.get("origin") == "model_research"),
            "findings_rejected": rejected_findings,
            "readme_claims_total": len(claims),
            "readme_claims_unverified": sum(
                1 for claim in claims if claim.get("verification_status") == "readme_only"
            ),
        },
        "rejected_evidence": rejected_evidence[:50],
    }
    return report


def _clamp_confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return round(min(1.0, max(0.0, number)), 2)


def research_report_from_analysis(
    analysis: Any,
    *,
    topic_text: str = "",
    readme_text: str = "",
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """读取或构造（未修改的）确定性研究报告。"""
    if not isinstance(analysis, dict):
        return {}
    budget = _research_profile(profile)
    existing = analysis.get("research")
    if isinstance(existing, dict) and (existing.get("modules") or existing.get("readme_claims")):
        report = dict(existing)
        modules = [module for module in report.get("modules") or [] if isinstance(module, dict)]
        claims = [claim for claim in report.get("readme_claims") or [] if isinstance(claim, dict)]
        module_limit = max(1, int(budget.get("source_module_limit") or 5))
        selected = select_research_modules(modules, topic_text, limit=module_limit)
        report["selected_modules"] = [str(module.get("path")) for module in selected]
        report["selected_module_details"] = [
            {
                "path": module.get("path"),
                "selection_score": module.get("selection_score"),
                "selection_reason": module.get("selection_reason"),
            }
            for module in selected
        ]
        report["tasks"] = build_research_tasks(
            modules,
            claims,
            selected,
            topic_text=topic_text,
            areas=budget.get("research_areas"),
            task_templates=budget.get("task_templates"),
            dimension_keys=budget.get("research_dimensions"),
            dimension_limit=budget.get("dimension_limit"),
            evidence_per_task=budget.get("evidence_per_task", 4),
        )
        report["topic"] = topic_text or str(report.get("topic") or "")
        report["research_dimensions"] = list(budget.get("research_dimensions") or [])
        report["research_budget"] = research_budget_for_type(budget.get("article_type", ""))
        report["areas"] = _areas_for_profile(report, analysis, budget)
        coverage = dict(report.get("coverage") or {})
        coverage["research_selected_modules"] = len(selected)
        coverage["research_dimension_count"] = len(report.get("tasks") or [])
        coverage["areas_with_source_evidence"] = sum(
            1 for area in report["areas"] if area.get("status") == "source_supported"
        )
        coverage["areas_unknown"] = sum(
            1 for area in report["areas"] if area.get("status") == "unknown"
        )
        report["coverage"] = coverage
        return _attach_documentation(report, analysis, budget, readme_text=readme_text)
    return _normalize_base_report(
        analysis, topic_text=topic_text, readme_text=readme_text, profile=profile
    )


def build_research_facts(
    report: dict[str, Any],
    *,
    source_id: str = "",
    commit_sha: str = "",
    profile: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """把已验证的源码研究回答/发现转换为可进入写作与质检的事实条目。"""
    if not isinstance(report, dict):
        return []
    budget = _research_profile(profile)
    facts: list[dict[str, Any]] = []
    seen: set[str] = set()
    source_paths = {
        str(module.get("path"))
        for module in report.get("modules") or []
        if isinstance(module, dict) and module.get("path")
    }

    def _add_fact(
        text: str,
        evidence: list[dict],
        *,
        fact_type: str,
        category: str,
        origin_id: str,
        area: str = "",
    ) -> None:
        text = _clean(text)[:400]
        if not text or len(text) < 8:
            return
        source_ev = [item for item in evidence or [] if str(item.get("path")) in source_paths]
        if not source_ev:
            return
        first = source_ev[0]
        key = f"{first.get('path')}:{first.get('line_start')}:{first.get('line_end')}:{text[:80]}"
        if key in seen:
            return
        seen.add(key)
        excerpt = str(first.get("excerpt") or "")
        facts.append({
            "fact_id": f"research-fact-{len(facts) + 1}",
            "fact_text": text,
            "fact_type": fact_type,
            "claim_type_hint": "MEASURED_RESULT" if category == "test_result" else "DIRECT_FACT",
            "evidence_type": "SOURCE_CODE",
            "source_id": source_id,
            "source_title": "GitHub 源码研究",
            "source_url": "",
            "source_location": f"{first.get('path')}:{first.get('line_start')}-{first.get('line_end')}",
            "source_file_path": str(first.get("path") or ""),
            "source_line_start": first.get("line_start"),
            "source_line_end": first.get("line_end"),
            "source_excerpt": excerpt,
            "commit_sha": commit_sha,
            "fact_evidence_source": "source_research",
            "research_origin": origin_id,
            "research_area": area,
        })

    for answer in report.get("answers") or []:
        if not isinstance(answer, dict):
            continue
        category = str(answer.get("category") or "")
        if category not in ("source_implementation", "test_result"):
            continue
        evidence = [item for item in answer.get("evidence") or [] if isinstance(item, dict)]
        fact_type = "performance" if category == "test_result" else "architecture"
        _add_fact(
            str(answer.get("answer") or ""),
            evidence,
            fact_type=fact_type,
            category=category,
            origin_id=str(answer.get("task_id") or ""),
            area=str(answer.get("area") or ""),
        )
    for finding in report.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        if finding.get("origin") != "model_research":
            continue
        if finding.get("claim_category") in ("author_inference", "readme_claim", "unknown"):
            continue
        evidence = [item for item in finding.get("evidence") or [] if isinstance(item, dict)]
        _add_fact(
            str(finding.get("statement") or ""),
            evidence,
            fact_type="architecture",
            category="source_implementation",
            origin_id=str(finding.get("finding_id") or ""),
            area=str(finding.get("area") or ""),
        )
    area_order = {str(name): index for index, name in enumerate(budget.get("finding_area_priority") or [])}
    facts.sort(key=lambda item: area_order.get(str(item.get("research_area") or ""), len(area_order)))
    return facts[: max(1, int(budget.get("fact_limit") or 16))]


def render_research_findings(
    report: dict[str, Any],
    *,
    max_chars: int = 1800,
    profile: dict[str, Any] | None = None,
) -> str:
    """生成注入 outline/writing 的研究发现（按类型优先级，不是 README 摘要堆叠）。"""
    if not isinstance(report, dict) or not report:
        return ""
    budget = _research_profile(profile)
    max_chars = min(max_chars, int(budget.get("finding_chars") or max_chars))
    findings = [item for item in report.get("findings") or [] if isinstance(item, dict)]
    origin_order = {str(name): index for index, name in enumerate(budget.get("finding_origin_priority") or [])}
    area_order = {str(name): index for index, name in enumerate(budget.get("finding_area_priority") or [])}
    # deep_analysis 保持原行为：模型独立发现 > 确定性发现 > 置信度；
    # 文档优先类型先按类型研究维度排序（项目亮点/使用步骤优先），再按来源优先级。
    source_deep = str(budget.get("mode") or "source_deep") == "source_deep"
    findings.sort(
        key=lambda item: (
            (
                origin_order.get(str(item.get("origin") or ""), len(origin_order)),
                area_order.get(str(item.get("area") or ""), len(area_order)),
            )
            if source_deep
            else (
                area_order.get(str(item.get("area") or ""), len(area_order)),
                origin_order.get(str(item.get("origin") or ""), len(origin_order)),
            )
        )
        + (-(float(item.get("confidence") or 0)),)
    )
    findings = findings[: max(1, int(budget.get("finding_limit") or len(findings) or 12))]
    lines: list[str] = []
    if budget.get("mode") == "source_deep":
        lines.append("【源码研究发现（先回答研究任务，再写作；只可引用下列源码证据）】")
    else:
        lines.append("【研究发现（优先项目文档/使用价值；源码结论只在有采样证据时使用）】")
    area_labels = {str(k): str(v) for k, v in (budget.get("area_labels") or {}).items()}
    for finding in findings:
        evidence = [
            f"{item.get('path')}:{item.get('line_start')}"
            for item in finding.get("evidence") or []
            if isinstance(item, dict) and item.get("path")
        ]
        statement = _clean(finding.get("statement") or "")
        if not statement:
            continue
        suffix = f"（证据：{'、'.join(evidence[:2])}）" if evidence else ""
        area_key = str(finding.get("area") or "")
        area_label = area_labels.get(area_key) or AREA_LABELS.get(area_key, area_key or "发现")
        doc_tag = (
            "【项目文档自述，未经源码验证】"
            if str(finding.get("claim_category") or "") == "readme_claim"
            else ""
        )
        lines.append(f"- [{area_label}]{doc_tag} {statement}{suffix}")
        if len("\n".join(lines)) >= max_chars * 0.65:
            break

    unverified = [
        claim for claim in report.get("unverified_readme_claims") or []
        if isinstance(claim, dict)
    ]
    if not unverified:
        unverified = [
            claim for claim in report.get("readme_claims") or []
            if isinstance(claim, dict) and claim.get("verification_status") == "readme_only"
        ]
    if unverified:
        if budget.get("mode") == "source_deep":
            lines.append("【README 声称但源码无法验证（只能写成项目文档称/未验证，不得写成已实现）】")
        else:
            lines.append("【README/文档自述（只能写成项目文档称/未验证，不得写成源码已验证）】")
        for claim in unverified[:4]:
            lines.append(f"- {_clean(claim.get('text') or '')}")
    partial_claims = [
        claim for claim in report.get("partially_verified_readme_claims") or []
        if isinstance(claim, dict)
    ]
    if not partial_claims:
        partial_claims = [
            claim for claim in report.get("readme_claims") or []
            if isinstance(claim, dict) and claim.get("verification_status") == "partial_source_evidence"
        ]
    if partial_claims:
        lines.append("【README 声称仅有部分源码证据（不得写成已完整实现）】")
        for claim in partial_claims[:3]:
            lines.append(f"- {_clean(claim.get('text') or '')}")
    unknowns = [str(item) for item in report.get("unknowns") or [] if str(item).strip()]
    if unknowns:
        lines.append("【当前未知（证据不足，禁止猜测实现细节）】")
        for item in unknowns[:4]:
            lines.append(f"- {item}")
    selected = report.get("selected_modules") or []
    if selected:
        lines.append(
            ("【本篇动态选择的源码模块】" if budget.get("mode") == "source_deep" else "【本篇补充的源码模块】")
            + "、".join(str(path) for path in selected[:5])
        )
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max(0, max_chars - 1)] + "…"
    return text


def research_prompt_context(
    report: dict[str, Any], *, profile: dict[str, Any] | None = None, **kwargs: Any
) -> str:
    return render_research_findings(report, profile=profile, **kwargs)
