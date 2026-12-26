"""任务 A：构建 Repository Research Context。

只读取管线已产出的 EvidenceStore 与 MaterialCollection，不发起任何抓取或模型调用。
上下文把「仓库身份、README、技术栈、目录结构、核心模块、入口与依赖、示例与测试、
真实符号与调用关系、用户创作目标」汇总为单一只读视图，供后续问题规划与模块评分复用。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from mediaflow.evidence.models import EvidenceStore, EvidenceType
from mediaflow.materials.models import MaterialCollection
from mediaflow.research.planning.models import RepositoryResearchContext
from mediaflow.research.strategy import strategy_for_article_type

# 规划阶段的确定性上限：避免大仓把上下文/评分撑爆，不增加任何模型 Token 开销
_MAX_FILES = 240
_MAX_CONTENT_CHARS_PER_ITEM = 1200
_MAX_TOTAL_CONTENT_CHARS = 90000
_MAX_README_CHARS = 4000
_MAX_README_CLAIMS = 30
_MAX_SYMBOLS_PER_FILE = 24
_MAX_DEPENDENCIES = 36
_MAX_DIRECTORY_ENTRIES = 40

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{1,}")
_AUX_DIR_RE = re.compile(
    r"(?:^|/)(?:examples?|samples?|demos?|tests?|spec|specs|docs?|site|website|"
    r"scripts?|tools?|fixtures?|assets?|static|benchmarks?|experimental|notebooks?)(?:/|$)",
    re.IGNORECASE,
)
_EXAMPLE_DIR_RE = re.compile(r"(?:^|/)(?:examples?|samples?|demos?)(?:/|$)", re.IGNORECASE)
_TEST_DIR_RE = re.compile(r"(?:^|/)(?:tests?|spec|specs|fixtures?)(?:/|$)", re.IGNORECASE)
_DEPENDENCY_FILE_RE = re.compile(
    r"(?:^|/)(?:package\.json|pyproject\.toml|setup\.py|requirements[^\/]*\.txt|"
    r"Cargo\.toml|go\.mod|pom\.xml|build\.gradle|Gemfile|composer\.json|"
    r"CMakeLists\.txt|mix\.exs|pubspec\.yaml|deno\.json|bun\.lock)",
    re.IGNORECASE,
)
_ENTRY_NAME_RE = re.compile(
    r"(?:^|/)(?:main|index|app|cli|server|lib|mod|entry|bootstrap|__init__|run|start)"
    r"\.[A-Za-z0-9]+$",
    re.IGNORECASE,
)
_EXT_LANGUAGE = {
    ".py": "python", ".pyi": "python", ".ts": "typescript", ".tsx": "typescript",
    ".js": "javascript", ".jsx": "javascript", ".rs": "rust", ".go": "go",
    ".java": "java", ".kt": "kotlin", ".rb": "ruby", ".c": "c", ".cc": "cpp",
    ".cpp": "cpp", ".h": "c", ".hpp": "cpp", ".cs": "csharp", ".swift": "swift",
    ".sh": "shell", ".toml": "toml", ".json": "json",
}
_DEP_QUOTED_RE = re.compile(r"""["']([A-Za-z0-9_@./-]{2,64})["']\s*[:=]""")
_DEP_TOML_RE = re.compile(r"^\s*([A-Za-z0-9_.-]{2,64})\s*=\s*[\"']", re.MULTILINE)


def tokens(text: str) -> set[str]:
    """跨语言中英文词元：英文保留标识符，中文取二元组。"""
    lowered = (text or "").lower()
    result = {word for word in _WORD_RE.findall(lowered) if len(word) >= 2}
    cjk = _CJK_RE.findall(lowered)
    result.update(cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1))
    return result


def module_for_path(path: str) -> str:
    """与 research/engine.py::_module_key 对齐的目录级模块键。"""
    parts = [part for part in (path or "").strip().strip("/").split("/") if part]
    if len(parts) <= 1:
        return parts[0] if parts else "."
    if len(parts) == 2:
        return parts[0]
    return "/".join(parts[:2])


def _dedupe(values: list[str], *, limit: int = 0) -> list[str]:
    out = list(dict.fromkeys(str(value).strip() for value in values if str(value or "").strip()))
    return out[:limit] if limit else out


def _as_list(value: Any, *, limit: int = 0) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return _dedupe([str(item) for item in value if item is not None], limit=limit)


def _category_from_path(path: str, evidence_type: EvidenceType) -> str:
    lowered = (path or "").lower()
    if _TEST_DIR_RE.search(lowered) or "test" in lowered.rsplit("/", 1)[-1]:
        return "test"
    if _DEPENDENCY_FILE_RE.search(lowered):
        return "dependency"
    if lowered.endswith((".md", ".mdx", ".rst", ".txt")):
        return "doc"
    if "benchmark" in lowered:
        return "benchmark"
    if evidence_type == EvidenceType.TEST_EVIDENCE:
        return "test"
    if evidence_type == EvidenceType.BENCHMARK_EVIDENCE:
        return "benchmark"
    return "source"


def _extract_dependencies(
    files: dict[str, dict[str, Any]],
) -> list[str]:
    found: list[str] = []
    for path, info in files.items():
        if info.get("category") != "dependency" and not _DEPENDENCY_FILE_RE.search(path):
            continue
        content = str(info.get("content") or "")[:3000]
        candidates = _DEP_QUOTED_RE.findall(content) + _DEP_TOML_RE.findall(content)
        for name in candidates:
            clean = name.strip().strip("/")
            if not clean or clean.startswith((".", "@types/")):
                continue
            if clean in ("name", "version", "description", "license", "main", "type", "scripts"):
                continue
            if len(clean) > 64 or "/" in clean.strip("/") and clean.count("/") > 2:
                continue
            found.append(clean)
    return _dedupe(found, limit=_MAX_DEPENDENCIES)


def _readme_excerpt(collection: MaterialCollection | None, store: EvidenceStore) -> str:
    if collection:
        for bundle in collection.bundles:
            text = (bundle.markdown_content or bundle.content or "").strip()
            if text:
                # 优先标题行与功能/架构段落，跳过徽章与纯链接行
                lines: list[str] = []
                for line in text.splitlines():
                    stripped = line.strip()
                    if not stripped or stripped.startswith(("![]", "[![", "<img", "|")):
                        continue
                    if "shields.io" in stripped or stripped.startswith("http"):
                        continue
                    lines.append(stripped[:240])
                    if sum(len(item) for item in lines) >= _MAX_README_CHARS:
                        break
                if lines:
                    return "\n".join(lines)
    claims = [item.content for item in store.items if item.evidence_type == EvidenceType.OFFICIAL_CLAIM]
    return "\n".join(claims[:10])[:_MAX_README_CHARS]


def _collect_from_store(
    store: EvidenceStore,
    files: dict[str, dict[str, Any]],
    context: RepositoryResearchContext,
) -> None:
    sampled = store.sampled_paths()
    budget = _MAX_TOTAL_CONTENT_CHARS
    for item in store.items:
        if item.evidence_type == EvidenceType.OFFICIAL_CLAIM:
            context.official_evidence_ids.append(item.evidence_id)
            claim = (item.content or item.claim).strip()
            if claim and len(context.readme_claims) < _MAX_README_CLAIMS:
                context.readme_claims.append(claim[:240])
            if not context.repo_name:
                match = re.search(r"项目名称：([^\n]+)", claim)
                if match:
                    context.repo_name = match.group(1).strip()
                elif not context.source_url and item.source_url:
                    context.source_url = item.source_url
            continue
        if item.evidence_type not in (
            EvidenceType.SOURCE_IMPLEMENTATION,
            EvidenceType.TEST_EVIDENCE,
            EvidenceType.BENCHMARK_EVIDENCE,
        ):
            continue
        path = (item.file_path or "").strip().lstrip("/")
        if not path or (sampled and path not in sampled):
            continue
        if item.evidence_type == EvidenceType.SOURCE_IMPLEMENTATION:
            context.source_evidence_ids.append(item.evidence_id)
        elif item.evidence_type == EvidenceType.TEST_EVIDENCE:
            context.test_evidence_ids.append(item.evidence_id)
        else:
            context.benchmark_evidence_ids.append(item.evidence_id)
        if len(files) >= _MAX_FILES:
            continue
        entry = files.setdefault(
            path,
            {
                "path": path,
                "module": str(item.metadata.get("module") or "").strip().strip("/") or module_for_path(path),
                "category": str(item.metadata.get("category") or "")
                or _category_from_path(path, item.evidence_type),
                "role": "",
                "language": str(item.metadata.get("language") or "")
                or next((tag for tag in item.tags if tag in {"python", "rust", "typescript", "javascript", "go", "java"}), ""),
                "symbols": [],
                "calls": [],
                "imports": [],
                "evidence_ids": [],
                "content": "",
                "tokens": set(),
            },
        )
        if item.evidence_id not in entry["evidence_ids"]:
            entry["evidence_ids"].append(item.evidence_id)
        symbol = str(item.symbol or "").strip()
        if symbol and symbol != "<dependencies>" and symbol not in entry["symbols"]:
            entry["symbols"].append(symbol)
        calls = item.metadata.get("calls")
        if isinstance(calls, list):
            for call in calls:
                name = str(call).strip()
                if name and name not in entry["calls"]:
                    entry["calls"].append(name)
        imports = item.metadata.get("imports")
        if isinstance(imports, list):
            for name in imports:
                value = str(name).strip()
                if value and value not in entry["imports"]:
                    entry["imports"].append(value)
        if budget > 0:
            piece = (item.content or "")[: min(_MAX_CONTENT_CHARS_PER_ITEM, budget)]
            entry["content"] += ("\n" if entry["content"] else "") + piece
            budget -= len(piece)
        entry["tokens"].update(tokens(f"{path} {item.claim} {item.content[:600]}"))
    context.has_source_code = bool(context.source_evidence_ids)
    context.has_tests = bool(context.test_evidence_ids) or any(
        info.get("category") == "test" for info in files.values()
    )
    context.has_benchmarks = bool(context.benchmark_evidence_ids)
    context.has_readme = bool(context.readme_claims or context.readme_excerpt)


def _collect_from_material(
    collection: MaterialCollection | None,
    files: dict[str, dict[str, Any]],
    context: RepositoryResearchContext,
) -> None:
    if collection is None:
        return
    context.source_count = len(collection.bundles) or len(collection.manifest)
    if collection.manual and not collection.bundles:
        context.repo_name = collection.manual.title or ""
        context.readme_excerpt = (collection.manual.text or "")[:_MAX_README_CHARS]
        context.has_readme = bool(context.readme_excerpt)
    for bundle in collection.bundles:
        context.repo_name = context.repo_name or bundle.title or ""
        context.repo_description = context.repo_description or bundle.description or ""
        context.source_url = context.source_url or bundle.url or ""
        repository = bundle.repository if isinstance(bundle.repository, dict) else {}
        metadata = bundle.metadata if isinstance(bundle.metadata, dict) else {}
        context.project_type = str(
            repository.get("project_type") or metadata.get("project_type") or ""
        )
        context.tech_stack = _dedupe(
            context.tech_stack
            + _as_list(repository.get("stacks"), limit=20)
            + _as_list(metadata.get("stacks"), limit=20)
        )
        repo_meta = metadata.get("repo") if isinstance(metadata.get("repo"), dict) else {}
        context.languages = _dedupe(
            context.languages
            + _as_list(metadata.get("languages"), limit=20)
            + ([str(repo_meta.get("language"))] if repo_meta.get("language") else [])
        )
        structure = repository.get("structure") if isinstance(repository.get("structure"), dict) else {}
        for entry in structure.get("entry_files") or []:
            if isinstance(entry, dict) and entry.get("path"):
                context.entry_files.append(str(entry["path"]))
            elif isinstance(entry, str):
                context.entry_files.append(entry)
        for module in repository.get("modules") or []:
            if isinstance(module, dict) and module.get("name"):
                context.directory_structure.append(str(module["name"]))
        for file in bundle.files:
            path = (file.path or "").strip().lstrip("/")
            if not path:
                continue
            entry = files.setdefault(
                path,
                {
                    "path": path,
                    "module": file.module or module_for_path(path),
                    "category": file.category or "source",
                    "role": file.role or "",
                    "language": file.language or "",
                    "symbols": [],
                    "calls": [],
                    "imports": [],
                    "evidence_ids": [],
                    "content": "",
                    "tokens": set(),
                },
            )
            entry["module"] = entry["module"] or file.module or module_for_path(path)
            entry["category"] = file.category or entry["category"]
            entry["role"] = file.role or entry["role"]
            entry["language"] = file.language or entry["language"]
            for raw in file.symbols or []:
                if not isinstance(raw, dict):
                    continue
                name = str(raw.get("name") or "").strip()
                if name and name != "<dependencies>" and name not in entry["symbols"]:
                    entry["symbols"].append(name)
                for call in raw.get("calls") or []:
                    value = str(call).strip()
                    if value and value not in entry["calls"]:
                        entry["calls"].append(value)
            for edge in file.call_edges or []:
                if not isinstance(edge, dict):
                    continue
                target = str(edge.get("to") or edge.get("target") or "").strip()
                if target and target not in entry["calls"]:
                    entry["calls"].append(target)
            if file.content and not entry["content"]:
                piece = file.content[:_MAX_CONTENT_CHARS_PER_ITEM]
                entry["content"] = piece
                entry["tokens"].update(tokens(f"{path} {piece[:600]}"))
    context.directory_structure = _dedupe(
        context.directory_structure + [info["module"] for info in files.values()],
        limit=_MAX_DIRECTORY_ENTRIES,
    )
    for info in files.values():
        if info["category"] == "source" and info["symbols"]:
            info["tokens"].update(tokens(" ".join(info["symbols"][: _MAX_SYMBOLS_PER_FILE])))


def _finalize(
    context: RepositoryResearchContext,
    files: dict[str, dict[str, Any]],
) -> RepositoryResearchContext:
    for path, info in sorted(files.items()):
        context.sampled_files.append(path)
        context.file_modules[path] = info["module"]
        context.file_categories[path] = info["category"]
        if info["role"]:
            context.file_roles[path] = info["role"]
        if info["language"]:
            context.file_languages[path] = info["language"]
        if info["symbols"]:
            context.symbols_by_file[path] = info["symbols"][:_MAX_SYMBOLS_PER_FILE]
        if info["calls"]:
            context.calls_by_file[path] = info["calls"][:24]
        if info["imports"]:
            context.imports_by_file[path] = info["imports"][:24]
        if _EXAMPLE_DIR_RE.search(path):
            context.example_dirs.append(info["module"])
        if _TEST_DIR_RE.search(path) or info["category"] == "test":
            context.test_dirs.append(info["module"])
    context.example_dirs = _dedupe(context.example_dirs, limit=20)
    context.test_dirs = _dedupe(context.test_dirs, limit=20)
    context.entry_files = _dedupe(
        context.entry_files
        + [
            path
            for path, info in sorted(files.items())
            if info["role"] == "entry" or _ENTRY_NAME_RE.search(path)
        ],
        limit=30,
    )
    module_counts: Counter[str] = Counter(
        info["module"]
        for info in files.values()
        if info["category"] == "source" and not _AUX_DIR_RE.search(info["module"])
    )
    context.core_modules = [name for name, _count in module_counts.most_common(20)]
    context.directory_structure = _dedupe(
        context.directory_structure
        + [info["module"] for info in files.values()],
        limit=_MAX_DIRECTORY_ENTRIES,
    )
    if not context.repo_name and context.source_url:
        match = re.search(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", context.source_url)
        if match:
            context.repo_name = match.group(1).removesuffix(".git")
    inferred_languages = [
        _EXT_LANGUAGE.get("." + path.rsplit(".", 1)[-1].lower(), "")
        for path in context.sampled_files
        if "." in path.rsplit("/", 1)[-1]
    ]
    context.languages = _dedupe(
        context.languages + list(context.file_languages.values()) + inferred_languages,
        limit=24,
    )
    context.dependencies = _extract_dependencies(files)
    context.tech_stack = _dedupe(
        context.tech_stack + list(context.languages), limit=24
    )
    # 从真实文件与符号中提取高频技术信号，供动态问题规划使用
    signal_counts: Counter[str] = Counter()
    for info in files.values():
        per_file = tokens(
            f"{info['path']} {' '.join(info['symbols'][:_MAX_SYMBOLS_PER_FILE])} "
            f"{' '.join(info['content'][:400].splitlines()[:12])}"
        )
        for token in per_file:
            signal_counts[token] += 1
    for claim in context.readme_claims[:20]:
        for token in tokens(claim):
            signal_counts[token] += 0.5
    context.capability_signals = [
        token
        for token, _count in signal_counts.most_common(160)
        if len(token) >= 3
    ][:120]
    return context


def build_repository_context(
    store: EvidenceStore,
    *,
    collection: MaterialCollection | None = None,
    config: Any = None,
) -> RepositoryResearchContext:
    """复用现有素材与证据，构建统一研究上下文（零重复采集、零模型调用）。"""
    context = RepositoryResearchContext(
        evidence_count=len(store.items),
        readme_excerpt=_readme_excerpt(collection, store),
    )
    files: dict[str, dict[str, Any]] = {}
    _collect_from_store(store, files, context)
    _collect_from_material(collection, files, context)
    if config is not None:
        context.content_goal = str(getattr(config, "content_goal", "") or "")
        context.target_audience = str(getattr(config, "target_audience", "") or "")
        context.custom_instruction = str(getattr(config, "custom_instruction", "") or "")
        article_type = getattr(config, "article_type", None)
        key = str(getattr(article_type, "value", article_type) or "")
        context.article_type = key
        context.article_type_label = strategy_for_article_type(key).label
    context.evidence_count = len(store.items)
    return _finalize(context, files)


def render_research_context(context: RepositoryResearchContext, *, limit: int = 24) -> str:
    """把研究上下文压缩成可注入研究 Prompt 的确定性摘要（不新增素材采集）。"""
    lines: list[str] = []
    identity = " / ".join(part for part in (context.repo_name, context.repo_description) if part)
    if identity:
        lines.append(f"仓库：{identity[:220]}")
    if context.tech_stack:
        lines.append("技术栈：" + "、".join(context.tech_stack[:10]))
    if context.dependencies:
        lines.append("依赖：" + "、".join(context.dependencies[:10]))
    if context.entry_files:
        lines.append("入口文件：" + "、".join(context.entry_files[:6]))
    if context.core_modules:
        lines.append("核心模块：" + "、".join(context.core_modules[:8]))
    if context.directory_structure:
        lines.append("目录结构：" + "、".join(context.directory_structure[:10]))
    if context.example_dirs:
        lines.append("示例目录：" + "、".join(context.example_dirs[:5]))
    if context.test_dirs:
        lines.append("测试目录：" + "、".join(context.test_dirs[:5]))
    if not context.has_source_code:
        lines.append("源码状态：未采样到源码，仅能依据现有官方声明/外部资料")
    return "\n".join(lines[:limit])
