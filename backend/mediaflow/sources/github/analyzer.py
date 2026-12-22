"""GitHub 仓库结构分析与采样规划。

不再整仓下载，也不按文件头机械截断：
1. 目录树去噪与文件分类（源码 / 测试 / 配置 / 依赖 / 文档）；
2. 项目类型识别（Rust workspace / Tauri 混合 / Node 前端 / Python / Go / JVM 等）；
3. 发现目录结构、入口文件、核心模块、测试文件、关键文件；
4. 按模块多样性与重要度制定采样计划，为每个文件分配显式字符预算；
5. 预算为 0 的文件保留原因记录，但绝不进入有效证据集合。
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# ---- 目录/文件噪音过滤 ----
EXCLUDED_DIR_PATTERNS = (
    "node_modules", "vendor", "dist", "build", "out", ".git", "target",
    "__pycache__", ".next", ".nuxt", ".cache", "coverage", ".venv", "venv",
    "env", "site-packages", ".idea", ".vscode", "gradle", ".gradle",
    "generated", ".turbo", "tmp", "temp", "pods", "carthage",
    ".circleci", "charts", ".terraform",
    "fixtures", "testdata", "test-data", "__fixtures__", "__snapshots__",
    "locales", "i18n", "sounds", "resources", "assets", "static", "public",
    "docs/snippets", ".github/assets",
)
EXCLUDED_FILE_PATTERNS = (
    "*.min.js", "*.min.css", "*.map", "*.lock", "*.sum", "*.pyc", "*.class",
    "*.jar", "*.so", "*.dylib", "*.dll", "*.exe", "*.bin", "*.o", "*.a",
    "*.woff", "*.woff2", "*.ttf", "*.eot", "*.otf", "*.png", "*.jpg", "*.jpeg",
    "*.gif", "*.webp", "*.ico", "*.svg", "*.mp4", "*.mov", "*.avi", "*.mp3",
    "*.pdf", "*.zip", "*.tar.gz", "*.gz", "*.snapshot", "*.snap", "*.dic",
    "*.jsonl", "*.wasm", "*.scm", "*.wit", "*.bpmn", "*.wat",
)
DOC_DIR_PREFIXES = ("docs/", "doc/", "documentation/", "wiki/")
DEPENDENCY_FILES = {
    "package.json": "Node.js", "pyproject.toml": "Python", "setup.py": "Python",
    "setup.cfg": "Python", "requirements.txt": "Python", "Pipfile": "Python",
    "Cargo.toml": "Rust", "go.mod": "Go", "pom.xml": "Java",
    "build.gradle": "Java", "build.gradle.kts": "Java", "Gemfile": "Ruby",
    "composer.json": "PHP", "Package.swift": "Swift", "deno.json": "Deno",
    "mix.exs": "Elixir",
}
LANGUAGE_BY_EXT = {
    ".py": "Python", ".rs": "Rust", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".go": "Go", ".java": "Java", ".kt": "Kotlin", ".swift": "Swift",
    ".c": "C", ".h": "C", ".cc": "C++", ".cpp": "C++", ".hpp": "C++",
    ".cs": "C#", ".rb": "Ruby", ".php": "PHP", ".vue": "Vue", ".svelte": "Svelte",
    ".dart": "Dart", ".scala": "Scala", ".sh": "Shell",
}
SOURCE_EXTENSIONS = tuple(LANGUAGE_BY_EXT.keys())

ENTRY_FILE_RE = re.compile(
    r"^(main|index|app|server|cli|boot|entry|lib|manage|wsgi|asgi|"
    r"bootstrap|start|program)\.(rs|py|ts|tsx|js|jsx|go|java|kt|swift|c|cc|cpp|rb|php)$",
    re.IGNORECASE,
)
CRATE_ROOT_RE = re.compile(r"^(crates/[^/]+/src/(lib|main)\.rs|src-tauri/src/(lib|main)\.rs)$")
CORE_NAME_HINTS = (
    "core", "engine", "service", "server", "client", "agent", "analysis", "analyzer",
    "search", "index", "indexer", "workspace", "editor", "terminal", "debug", "vcs",
    "git", "plugin", "lsp", "protocol", "runtime", "cache", "store", "database",
    "db", "pipeline", "parser", "compiler", "syntax", "render", "router", "session",
    "config", "settings", "workspace", "project", "build", "run", "tasks",
)
TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|e2e|integration)(/|$)|"
    r"(^|/)[^/]*(?:\.|_)(?:test|spec|tests)\.[a-z0-9]+$|"
    r"(^|/)[^/]*_tests\.(?:rs|py|go|ts|js)$|(^|/)(?:test_[^/]+|[^/]+_test)\.(?:py|go|rs)$",
    re.IGNORECASE,
)
CONFIG_FILE_RE = re.compile(
    r"^(dockerfile|docker-compose\.(yml|yaml)|compose\.(yml|yaml)|makefile|cmakelists\.txt|"
    r"vite\.config\.[cm]?[jt]s|webpack\.config\.[cm]?[jt]s|tsconfig(\.[^/]+)?\.json|"
    r"eslint\.config\.[cm]?[jt]s|\.eslintrc(\.[a-z]+)?|prettier\.config\.[cm]?[jt]s|\.prettierrc(\.[a-z]+)?|"
    r"[^/]+\.config\.[cm]?[jt]s|\.env(\.[a-z]+)?|\.editorconfig|\.gitignore|"
    r"nextest\.toml|rust-toolchain(\.toml)?|\.config/nextest\.toml|"
    r"alembic\.ini|pytest\.ini|tox\.ini|tailwind\.config\.[cm]?[jt]s|postcss\.config\.[cm]?[jt]s)$",
    re.IGNORECASE,
)
DOC_BASENAME_RE = re.compile(
    r"^(readme|contributing|architecture|design|faq|changelog|security|guide|"
    r"introduction|overview|roadmap|setup|install|usage|configuration|development)"
    r"[^/]*\.(md|mdx|rst|txt)$",
    re.IGNORECASE,
)
DOC_DIR_RE = re.compile(r"^(docs|doc|documentation|wiki)/.+\.(md|mdx|rst|txt)$", re.IGNORECASE)

DEFAULT_LIMITS: dict[str, Any] = {
    "readme_max_chars": 30000,
    "doc_file_max_chars": 10000,
    "source_file_max_chars": 12000,
    "test_file_max_chars": 8000,
    "config_file_max_chars": 6000,
    "max_source_files": 20,
    "max_test_files": 6,
    "max_config_files": 8,
    "max_doc_files": 6,
    "max_total_chars": 150000,
    "min_source_budget_chars": 40000,
    "source_fetch_max_chars": 60000,
    "max_file_size_bytes": 400 * 1024,
    "max_tree_entries": 20000,
    "min_file_budget_chars": 1200,
    "max_files_per_module": 2,
    "max_diff_files": 40000,
}

STATUS_SAMPLED = "sampled"
STATUS_TRUNCATED = "truncated"
STATUS_SKIPPED = "skipped"

TRUNCATION_NONE = "none"
TRUNCATION_SYMBOL = "symbol_selection"
TRUNCATION_HEAD = "head_truncate"
TRUNCATION_SKIPPED = "skipped"

FAIL_FILE_TOO_LARGE = "file_too_large"
FAIL_FETCH_FAILED = "fetch_failed"
FAIL_EMPTY_CONTENT = "empty_content"
FAIL_BUDGET_ZERO = "budget_zero"
FAIL_EXCLUDED = "excluded"
FAIL_TREE_TRUNCATED = "tree_truncated"


def _fnmatch_any(path: str, patterns: tuple[str, ...]) -> bool:
    from fnmatch import fnmatch

    lowered = path.lower()
    name = lowered.rsplit("/", 1)[-1]
    return any(fnmatch(lowered, pat) or fnmatch(name, pat) for pat in patterns)


def _excluded(path: str) -> bool:
    parts = path.lower().split("/")
    if any(part in EXCLUDED_DIR_PATTERNS for part in parts[:-1]):
        return True
    # 低价值巨量目录：fixtures/tests 资源文件也跳过
    lowered = path.lower()
    if any(lowered.startswith(prefix) for prefix in ("fixtures/", "e2e/fixtures/", "vendor/", ".git/")):
        return True
    if any(part.startswith(".") and part not in (".github", ".config") for part in parts[1:]):
        return True
    return _fnmatch_any(path, EXCLUDED_FILE_PATTERNS)


def language_of(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return ""
    ext = "." + name.rsplit(".", 1)[-1].lower()
    return LANGUAGE_BY_EXT.get(ext, "")


def classify(path: str) -> str:
    """文件分类：test / dependency / doc / config / source。"""
    name = path.rsplit("/", 1)[-1].lower()
    if name in DEPENDENCY_FILES:
        return "dependency"
    if TEST_PATH_RE.search(path):
        return "test"
    if DOC_DIR_RE.match(path) or DOC_BASENAME_RE.match(name):
        return "doc"
    if CONFIG_FILE_RE.match(path) or CONFIG_FILE_RE.match(name):
        return "config"
    return "source"


def _module_of(path: str) -> str:
    parts = [p for p in path.strip("/").split("/") if p]
    if len(parts) <= 1:
        return "."
    if parts[0] == "crates" and len(parts) >= 2:
        return f"crates/{parts[1]}"
    if parts[0] == "src-tauri":
        return "src-tauri"
    if parts[0] in ("mobile", "sdk", "java", "python", "packages", "languages", "evals"):
        return "/".join(parts[:2]) if len(parts) >= 2 else parts[0]
    if parts[0] == "src":
        if parts[1] == "features" and len(parts) >= 3:
            return "/".join(parts[:3])
        if parts[1] in ("editor", "platform", "ui", "core") and len(parts) >= 3:
            return "/".join(parts[:3])
        if len(parts) >= 3:
            return "/".join(parts[:2])
        return parts[0]
    if parts[0] in ("tests", "test", "e2e", "benches", "benchmarks", "perf"):
        return parts[0]
    if len(parts) >= 2:
        return "/".join(parts[:2])
    return parts[0]


def is_entry_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    if CRATE_ROOT_RE.match(path):
        return True
    if path.lower() in ("src-tauri/src/main.rs", "src-tauri/src/lib.rs", "main.py", "app.py", "manage.py", "main.go"):
        return True
    if "/" not in path and ENTRY_FILE_RE.match(name):
        return True
    if path.startswith("src/") and path.count("/") <= 1 and ENTRY_FILE_RE.match(name):
        return True
    if path.startswith(("cmd/", "bin/")) and ENTRY_FILE_RE.match(name):
        return True
    return False


def importance_score(
    path: str,
    size: int,
    primary_languages: tuple[str, ...] = (),
    *,
    role: str = "",
) -> float:
    """采样排序用启发式分数（不代表内容价值结论）。"""
    score = 0.0
    name = path.rsplit("/", 1)[-1].lower()
    depth = path.count("/")
    lang = language_of(path)
    if role == "entry":
        score += 5.0
    if CRATE_ROOT_RE.match(path):
        score += 4.0
    elif is_entry_path(path):
        score += 2.6
    if any(hint in path.lower() for hint in CORE_NAME_HINTS):
        score += 1.8
    if depth <= 2:
        score += 1.2
    elif depth <= 4:
        score += 0.4
    else:
        score -= 0.4
    if lang:
        score += 0.8
        if lang in primary_languages:
            score += 1.6
    if 400 <= size <= 40_000:
        score += 1.2
    elif size < 160:
        score -= 1.4
    elif size > 120_000:
        score -= 3.0
    if name.endswith((".d.ts", ".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx")):
        score -= 2.0
    if TEST_PATH_RE.search(path) or re.search(r"(^|/)(test_[^/]+|[^/]+_test)\.(py|go|rs|ts|js)$", path, re.IGNORECASE):
        score -= 1.5
    if re.search(r"(^|/)(generated|gen|dist|proto)/", path.lower()):
        score -= 4.0
    return round(score, 3)


@dataclass
class TreeFile:
    path: str
    size: int
    category: str = "source"   # source | test | config | dependency | doc
    role: str = "general"      # entry | core_module | test | config | dependency | doc | general
    module: str = ""
    language: str = ""
    importance: float = 0.0


@dataclass
class PlanItem:
    path: str
    category: str
    role: str = "general"
    module: str = ""
    size: int = 0
    language: str = ""
    importance: float = 0.0
    allocated_budget: int = 0
    reason: str = ""


@dataclass
class ProjectProfile:
    project_type: str = "unknown"
    stacks: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)
    has_rust: bool = False
    has_node: bool = False
    has_python: bool = False
    has_go: bool = False
    has_jvm: bool = False
    has_tauri: bool = False
    has_workspace: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_type": self.project_type,
            "stacks": list(self.stacks),
            "manifests": list(self.manifests),
            "has_rust": self.has_rust,
            "has_node": self.has_node,
            "has_python": self.has_python,
            "has_go": self.has_go,
            "has_jvm": self.has_jvm,
            "has_tauri": self.has_tauri,
            "has_workspace": self.has_workspace,
        }


class RepositoryAnalyzer:
    """目录树分析 + 采样规划（纯确定性）。"""

    def __init__(self, limits: dict[str, Any] | None = None):
        self.limits = {**DEFAULT_LIMITS, **(limits or {})}
        self._last_tree_stats: dict[str, Any] = {}

    @property
    def tree_stats(self) -> dict[str, Any]:
        return self._last_tree_stats

    # ---- 树分析 ----

    def analyze_tree(self, tree_data: dict, primary_languages: tuple[str, ...] = ()) -> list[TreeFile]:
        entries = (tree_data or {}).get("tree") or []
        truncated_tree = bool((tree_data or {}).get("truncated"))
        files: list[TreeFile] = []
        excluded_count = 0
        for entry in entries[: self.limits["max_tree_entries"]]:
            if entry.get("type") != "blob":
                continue
            path = str(entry.get("path") or "")
            size = int(entry.get("size") or 0)
            if not path or _excluded(path):
                excluded_count += 1
                continue
            category = classify(path)
            module = _module_of(path)
            role = category if category in ("test", "config", "dependency", "doc") else "general"
            if category == "source" and is_entry_path(path):
                role = "entry"
            score = importance_score(path, size, primary_languages, role=role)
            if category == "dependency":
                score += 3.0
            elif category == "config":
                score += 1.2
            elif category == "doc":
                score += 0.8
            elif category == "test":
                score += 0.6
            files.append(
                TreeFile(
                    path=path,
                    size=size,
                    category=category,
                    role=role,
                    module=module,
                    language=language_of(path),
                    importance=round(score, 3),
                )
            )
        self._last_tree_stats = {
            "total_entries": len(entries),
            "files": len(files),
            "excluded": excluded_count,
            "truncated": truncated_tree,
            "by_category": _count_by(files, "category"),
        }
        return files

    # ---- 项目类型识别 ----

    def detect_profile(self, files: list[TreeFile], languages: dict | None = None) -> ProjectProfile:
        paths = [f.path for f in files]
        lower_paths = [p.lower() for p in paths]
        manifests = [f.path for f in files if f.category == "dependency"]
        cargo_count = sum(1 for p in paths if p.rsplit("/", 1)[-1] == "Cargo.toml")
        has_rust = cargo_count > 0
        has_node = any(p.rsplit("/", 1)[-1] == "package.json" for p in paths)
        has_python = any(
            p.rsplit("/", 1)[-1].lower() in ("pyproject.toml", "setup.py", "requirements.txt")
            for p in paths
        )
        has_go = any(p.rsplit("/", 1)[-1] == "go.mod" for p in paths)
        has_jvm = any(
            p.rsplit("/", 1)[-1] in ("pom.xml", "build.gradle", "build.gradle.kts")
            for p in paths
        )
        has_tauri = any(p.startswith("src-tauri/") for p in lower_paths)
        has_workspace = cargo_count >= 3 or any(p.startswith("crates/") for p in lower_paths)

        stacks: list[str] = []
        if has_rust:
            stacks.append("rust")
        if has_node:
            stacks.append("node")
        if has_python:
            stacks.append("python")
        if has_go:
            stacks.append("go")
        if has_jvm:
            stacks.append("jvm")
        if has_tauri:
            stacks.append("tauri")
        if not stacks:
            for lang in (languages or {}):
                value = str(lang).lower()
                if value and value not in stacks:
                    stacks.append(value)
        if has_tauri and has_rust and has_node:
            project_type = "tauri_hybrid"
        elif has_workspace:
            project_type = "rust_workspace"
        elif has_rust and has_node:
            project_type = "rust_node_hybrid"
        elif has_rust:
            project_type = "rust_project"
        elif has_node:
            project_type = "node_project"
        elif has_python:
            project_type = "python_project"
        elif has_go:
            project_type = "go_module"
        elif has_jvm:
            project_type = "jvm_project"
        elif any(f.category == "source" for f in files):
            project_type = "polyglot"
        else:
            project_type = "unknown"
        return ProjectProfile(
            project_type=project_type,
            stacks=stacks,
            manifests=manifests[:16],
            has_rust=has_rust,
            has_node=has_node,
            has_python=has_python,
            has_go=has_go,
            has_jvm=has_jvm,
            has_tauri=has_tauri,
            has_workspace=has_workspace,
        )

    # ---- 结构发现 ----

    def discover_structure(self, files: list[TreeFile], profile: ProjectProfile) -> dict[str, Any]:
        source_files = [f for f in files if f.category == "source"]
        test_files = [f for f in files if f.category == "test"]
        config_files = [f for f in files if f.category in ("config", "dependency")]
        doc_files = [f for f in files if f.category == "doc" and f.path.rsplit("/", 1)[-1].lower() != "readme.md"]
        entry_files = [f for f in source_files if is_entry_path(f.path) or f.role == "entry"]
        entry_paths = {f.path for f in entry_files}

        # 模块聚合
        modules: dict[str, dict[str, Any]] = {}
        for f in files:
            if f.category not in ("source", "test"):
                continue
            module = f.module or _module_of(f.path)
            data = modules.setdefault(
                module,
                {
                    "name": module,
                    "source_files": 0,
                    "test_files": 0,
                    "size_bytes": 0,
                    "entry_files": 0,
                    "key_files": [],
                    "sample_score": 0.0,
                    "role_hint": "",
                },
            )
            if f.category == "source":
                data["source_files"] += 1
                data["size_bytes"] += f.size
                if f.path in entry_paths:
                    data["entry_files"] += 1
            else:
                data["test_files"] += 1
            data["key_files"].append((f.importance, f.path))

        for name, data in modules.items():
            low = name.lower()
            score = 0.0
            if data["source_files"]:
                score += math.log1p(data["source_files"]) * 1.6
                score += min(4.0, math.log1p(data["size_bytes"]) * 0.25)
                score += data["entry_files"] * 2.5
                score += sum(1.5 for hint in CORE_NAME_HINTS if hint in low) * 0.5
                score += 1.0 if data["source_files"] >= 3 else 0.0
                if data["test_files"]:
                    score += 0.8
            data["sample_score"] = round(score, 3)
            if "crates/" in name:
                data["role_hint"] = "rust_crate"
            elif name.startswith("src-tauri"):
                data["role_hint"] = "tauri_backend"
            elif name.startswith("src/features/"):
                data["role_hint"] = "frontend_feature"
            elif name.startswith("src/editor"):
                data["role_hint"] = "frontend_editor"
            elif name.startswith("src/"):
                data["role_hint"] = "frontend_module"
            elif name.startswith(("tests", "test", "e2e")):
                data["role_hint"] = "tests"
            else:
                data["role_hint"] = "module"
            data["key_files"] = [
                p for _, p in sorted(data["key_files"], reverse=True)[:5]
            ]

        top_modules = sorted(
            (m for m in modules.values() if m["source_files"] > 0),
            key=lambda m: (-m["sample_score"], m["name"]),
        )
        directories: dict[str, dict[str, int]] = {}
        for f in files:
            top = f.path.split("/", 1)[0] if "/" in f.path else "."
            bucket = directories.setdefault(
                top, {"files": 0, "source": 0, "test": 0, "other": 0, "bytes": 0}
            )
            bucket["files"] += 1
            bucket["bytes"] += f.size
            if f.category == "source":
                bucket["source"] += 1
            elif f.category == "test":
                bucket["test"] += 1
            else:
                bucket["other"] += 1
        return {
            "project_type": profile.project_type,
            "stacks": profile.stacks,
            "directories": [
                {
                    "path": name,
                    "files": info["files"],
                    "source_files": info["source"],
                    "test_files": info["test"],
                    "size_bytes": info["bytes"],
                }
                for name, info in sorted(
                    directories.items(), key=lambda kv: (-kv[1]["files"], kv[0])
                )[:24]
            ],
            "entry_files": [
                {"path": f.path, "module": f.module, "importance": f.importance}
                for f in sorted(entry_files, key=lambda f: (-f.importance, f.path))[:30]
            ],
            "modules": [
                {
                    "name": m["name"],
                    "role_hint": m["role_hint"],
                    "source_files": m["source_files"],
                    "test_files": m["test_files"],
                    "size_bytes": m["size_bytes"],
                    "entry_files": m["entry_files"],
                    "sample_score": m["sample_score"],
                    "key_files": m["key_files"],
                }
                for m in top_modules[:40]
            ],
            "tests": [
                {"path": f.path, "module": f.module, "size": f.size, "importance": f.importance}
                for f in sorted(test_files, key=lambda f: (-f.importance, f.path))[:30]
            ],
            "configs": [
                {"path": f.path, "category": f.category, "size": f.size, "importance": f.importance}
                for f in sorted(config_files, key=lambda f: (-f.importance, f.path))[:30]
            ],
            "docs": [
                {"path": f.path, "size": f.size, "importance": f.importance}
                for f in sorted(doc_files, key=lambda f: (-f.importance, f.path))[:20]
            ],
            "counts": {
                "total_files": len(files),
                "source_files": len(source_files),
                "test_files": len(test_files),
                "config_files": len(config_files),
                "doc_files": len(doc_files),
                "modules": len(top_modules),
                "entry_files": len(entry_paths),
            },
            "too_large_files": [
                f.path for f in files
                if f.size > self.limits["max_file_size_bytes"] and f.category == "source"
            ][:10],
        }

    # ---- 采样计划与预算分配 ----

    def plan(
        self,
        files: list[TreeFile],
        structure: dict[str, Any] | None = None,
        *,
        available_chars: int | None = None,
    ) -> list[PlanItem]:
        """按模块多样性挑选候选文件并分配显式预算（未含 README）。"""
        profile_structure = structure or self.discover_structure(
            files, self.detect_profile(files)
        )
        limits = self.limits
        by_path = {f.path: f for f in files}
        selected: list[PlanItem] = []
        chosen_paths: set[str] = set()

        def add(f: TreeFile, role: str, reason: str) -> None:
            if f.path in chosen_paths:
                return
            chosen_paths.add(f.path)
            selected.append(
                PlanItem(
                    path=f.path,
                    category=f.category,
                    role=role,
                    module=f.module,
                    size=f.size,
                    language=f.language,
                    importance=f.importance,
                    reason=reason,
                )
            )

        source_files = [f for f in files if f.category == "source"]
        module_info = {m["name"]: m for m in profile_structure.get("modules", [])}
        entry_paths = {item["path"] for item in profile_structure.get("entry_files", [])}

        # 1) 入口文件与核心模块文件（按模块多样性轮询）
        module_groups: dict[str, list[TreeFile]] = {}
        for f in source_files:
            if f.size > limits["max_file_size_bytes"]:
                continue
            module_groups.setdefault(f.module or _module_of(f.path), []).append(f)
        module_order = sorted(
            module_groups,
            key=lambda name: (-module_info.get(name, {}).get("sample_score", 0), name),
        )
        # 入口文件先占少量名额
        entry_candidates = sorted(
            (f for f in source_files if f.path in entry_paths and f.size <= limits["max_file_size_bytes"]),
            key=lambda f: (-f.importance, f.path),
        )
        for f in entry_candidates[: min(4, limits["max_source_files"])]:
            add(f, "entry", "entry_file")

        per_module_cap = max(1, int(limits["max_files_per_module"]))
        module_cursor: dict[str, int] = {}
        progress = True
        while len([i for i in selected if i.category == "source"]) < limits["max_source_files"] and progress:
            progress = False
            for module in module_order:
                if len([i for i in selected if i.category == "source"]) >= limits["max_source_files"]:
                    break
                group = module_groups.get(module, [])
                group_sorted = sorted(group, key=lambda f: (-f.importance, f.path))
                picked = 0
                for f in group_sorted:
                    if f.path in chosen_paths:
                        continue
                    if module_cursor.get(module, 0) >= per_module_cap:
                        break
                    role = "entry" if f.path in entry_paths else "core_module"
                    reason = "entry_file" if role == "entry" else "core_module_top_rank"
                    add(f, role, reason)
                    module_cursor[module] = module_cursor.get(module, 0) + 1
                    picked += 1
                    progress = True
                    if picked >= 1:
                        break
                if progress and len([i for i in selected if i.category == "source"]) >= limits["max_source_files"]:
                    break

        # 2) 测试文件：跨模块轮询，优先非 e2e 的真实单测/集成测试
        test_files = [
            f for f in files
            if f.category == "test" and f.size <= limits["max_file_size_bytes"]
        ]
        test_by_module: dict[str, list[TreeFile]] = {}
        for f in test_files:
            test_by_module.setdefault(f.module or ".", []).append(f)
        for module in test_by_module:
            test_by_module[module].sort(
                key=lambda f: (
                    0 if "e2e/" not in f.path.lower() else 1,
                    -f.importance,
                    f.path,
                )
            )
        test_module_order = sorted(
            test_by_module,
            key=lambda name: (
                0 if "e2e" not in name.lower() else 1,
                -(module_info.get(name, {}).get("sample_score", 0)),
                name,
            ),
        )
        test_cursors = {name: 0 for name in test_module_order}
        progress = True
        while len([i for i in selected if i.category == "test"]) < limits["max_test_files"] and progress:
            progress = False
            for module in test_module_order:
                if len([i for i in selected if i.category == "test"]) >= limits["max_test_files"]:
                    break
                group = test_by_module[module]
                cursor = test_cursors[module]
                if cursor >= len(group) or cursor >= 1:
                    continue
                add(group[cursor], "test", "test_file")
                test_cursors[module] = cursor + 1
                progress = True

        # 3) 配置/依赖清单
        manifests = [
            f for f in files
            if f.category in ("config", "dependency") and f.size <= limits["max_file_size_bytes"]
        ]
        manifests.sort(key=lambda f: (-f.importance, f.path.count("/"), f.path))
        for f in manifests:
            if len([i for i in selected if i.category in ("config", "dependency")]) >= limits["max_config_files"]:
                break
            add(f, f.category, "config_or_dependency")

        # 4) 文档文件（README 单独走专用接口）
        docs = [
            f for f in files
            if f.category == "doc"
            and f.path.rsplit("/", 1)[-1].lower() != "readme.md"
            and f.size <= limits["max_file_size_bytes"]
        ]
        docs.sort(key=lambda f: (-f.importance, f.path))
        for f in docs:
            if len([i for i in selected if i.category == "doc"]) >= limits["max_doc_files"]:
                break
            add(f, "doc", "documentation")

        # 5) 预算分配
        self._assign_budgets(selected, available_chars=available_chars)
        _ = by_path
        return selected

    def _assign_budgets(self, items: list[PlanItem], *, available_chars: int | None = None) -> None:
        limits = self.limits
        total_budget = int(limits["max_total_chars"])
        if available_chars is not None:
            total_budget = max(0, min(total_budget, int(available_chars)))
        caps = {
            "source": int(limits["source_file_max_chars"]),
            "test": int(limits["test_file_max_chars"]),
            "config": int(limits["config_file_max_chars"]),
            "dependency": int(limits["config_file_max_chars"]),
            "doc": int(limits["doc_file_max_chars"]),
        }
        min_alloc = int(limits["min_file_budget_chars"])
        source_items = [i for i in items if i.category in ("source", "test")]
        other_items = [i for i in items if i.category not in ("source", "test")]

        # 先给配置/依赖/文档预留小额预算（manifest 小文件很关键）
        reserved_other = 0
        other_targets: dict[int, int] = {}
        for item in other_items:
            cap = caps.get(item.category, 4000)
            target = min(cap, max(min_alloc, min(item.size or min_alloc, cap)))
            other_targets[id(item)] = target
            reserved_other += target
        source_pool = max(0, total_budget - min(reserved_other, total_budget // 3))
        if not source_items:
            source_pool = 0

        # 源码/测试：先保底再按权重分配剩余预算
        remaining = source_pool
        for item in source_items:
            cap = caps.get(item.category, 8000)
            floor = min(min_alloc, cap, max(0, remaining))
            item.allocated_budget = floor
            remaining -= floor
        eligible = [i for i in source_items if i.allocated_budget < caps.get(i.category, 8000)]
        guard = 0
        while remaining > 0 and eligible and guard < 64:
            guard += 1
            total_weight = sum(max(0.2, i.importance + 1.0) for i in eligible) or 1.0
            progressed = False
            for item in list(eligible):
                if remaining <= 0:
                    break
                cap = caps.get(item.category, 8000)
                weight = max(0.2, item.importance + 1.0)
                share = max(1, int(remaining * weight / total_weight))
                add = min(share, cap - item.allocated_budget, remaining)
                if add > 0:
                    item.allocated_budget += add
                    remaining -= add
                    progressed = True
                if item.allocated_budget >= cap:
                    eligible.remove(item)
            if not progressed:
                break

        # 剩余预算分配给配置/依赖/文档
        leftover = max(0, total_budget - sum(i.allocated_budget for i in source_items))
        for item in other_items:
            target = other_targets.get(id(item), 0)
            alloc = min(target, leftover, caps.get(item.category, 4000))
            item.allocated_budget = max(0, alloc)
            leftover -= item.allocated_budget


def _count_by(files: list[TreeFile], attr: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for f in files:
        key = str(getattr(f, attr, "") or "")
        counts[key] = counts.get(key, 0) + 1
    return counts
