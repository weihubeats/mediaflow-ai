"""RepositoryAnalyzer：智能源码采样（第二节「智能源码采样」）。

绝不整仓下载：拿目录树 → 过滤噪音 → 识别文档/配置/依赖文件 → 按语言挑核心源码
→ 重要性评分 → 按限额采样。所有限额可配置（options 覆盖默认值）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# ---- 目录/文件噪音过滤 ----
EXCLUDED_DIR_PATTERNS = (
    "node_modules", "vendor", "dist", "build", "out", ".git", "target",
    "__pycache__", ".next", ".nuxt", ".cache", "coverage", ".venv", "venv",
    "env", "site-packages", ".idea", ".vscode", "gradle", ".gradle", "bin/obj",
    "Generated", "generated", "min", "tmp", "temp", "Pods", "Carthage",
    ".circleci", ".github/workflows", "charts", ".terraform", "packages_lock",
)
EXCLUDED_FILE_PATTERNS = (
    "*.min.js", "*.min.css", "*.map", "*.lock", "*.sum", "*.pyc", "*.class",
    "*.jar", "*.so", "*.dylib", "*.dll", "*.exe", "*.bin", "*.o", "*.a",
    "*.woff", "*.woff2", "*.ttf", "*.eot", "*.otf", "*.png", "*.jpg", "*.jpeg",
    "*.gif", "*.webp", "*.ico", "*.svg", "*.mp4", "*.mov", "*.avi", "*.mp3",
    "*.pdf", "*.zip", "*.tar.gz", "*.gz", "*.snapshot", "*.snap",
)

# ---- 文档与依赖声明文件（单独分类，不占源码名额） ----
DOC_FILE_RE = re.compile(
    r"(^|/)(readme|contributing|architecture|design|faq|changelog|security)([^/]*)(\.md|\.rst|\.txt)?$",
    re.IGNORECASE,
)
DOC_DIR_PREFIXES = ("docs/", "doc/", "documentation/", "wiki/")
DEPENDENCY_FILES = {
    "package.json": "Node.js", "package-lock.json": "Node.js", "yarn.lock": "Node.js",
    "pnpm-lock.yaml": "Node.js", "pyproject.toml": "Python", "setup.py": "Python",
    "setup.cfg": "Python", "requirements.txt": "Python", "Pipfile": "Python",
    "poetry.lock": "Python", "Cargo.toml": "Rust", "go.mod": "Go", "go.sum": "Go",
    "pom.xml": "Java", "build.gradle": "Java", "build.gradle.kts": "Java",
    "Gemfile": "Ruby", "composer.json": "PHP", "packages.config": ".NET",
    "*.csproj": ".NET", "*.fsproj": ".NET", "mix.exs": "Elixir", "Podfile": "Swift",
    "Package.swift": "Swift", "deno.json": "Deno", "bun.lockb": "Bun",
}

# ---- 核心源码识别 ----
LANGUAGE_EXTENSIONS = {
    "Python": (".py",),
    "JavaScript": (".js", ".mjs", ".cjs", ".jsx"),
    "TypeScript": (".ts", ".tsx"),
    "Go": (".go",), "Rust": (".rs",),
    "Java": (".java",), "Kotlin": (".kt",), "Swift": (".swift",),
    "C": (".c", ".h"), "C++": (".cpp", ".cc", ".hpp", ".cxx"), "C#": (".cs",),
    "Ruby": (".rb",), "PHP": (".php",), "Shell": (".sh", ".bash", ".zsh"),
    "Vue": (".vue",), "Svelte": (".svelte",), "Dart": (".dart",), "Scala": (".scala",),
}
ENTRY_FILE_HINTS = re.compile(
    r"(^|/)(main|index|app|server|cli|__init__|entry|mod|lib|boot|wsgi|asgi|manage)\.[a-z]+$",
    re.IGNORECASE,
)
CORE_PATH_HINTS = re.compile(
    r"(^|/)(src|core|server|api|app|lib|engine|services|internal|pkg|cmd|domain|models|handlers|controllers)(/|$)",
    re.IGNORECASE,
)
TEST_PATH_RE = re.compile(r"(^|/)(tests?|__tests__|spec|e2e)(/|[^/]*\.(py|ts|js|go|rs)$)", re.IGNORECASE)
CONFIG_FILE_RE = re.compile(
    r"(^|/)((docker|docker-compose|compose)|(\.)?(env|editorconfig|eslintrc|prettierrc|babelrc|"
    r"nvmrc|github|gitlab-ci|travis)|makefile|dockerfile|procfile|cmakelists|vite|webpack|tsconfig|"
    r"alembic\.ini|pyproject\.toml|cargo\.toml)", re.IGNORECASE,
)

# ---- 默认限额（全部可通过 options 覆盖） ----
DEFAULT_LIMITS = {
    "readme_max_chars": 30000,
    "doc_file_max_chars": 15000,
    "source_file_max_chars": 12000,
    "max_source_files": 20,
    "max_doc_files": 8,
    "max_config_files": 6,
    "max_total_chars": 150000,
    "max_file_size_bytes": 400 * 1024,     # 超过直接跳过
    "max_tree_entries": 20000,             # 超大仓库树条目上限
}


@dataclass
class TreeFile:
    path: str
    size: int
    category: str = "source"     # source | doc | config | dependency
    importance: float = 0.0


@dataclass
class SampledFile:
    path: str
    category: str                # readme | doc | config | dependency | source
    content: str
    chars: int
    truncated: bool = False
    importance: float = 0.0


@dataclass
class SampleResult:
    files: list[SampledFile] = field(default_factory=list)
    total_chars: int = 0
    tree_stats: dict = field(default_factory=dict)      # {files: n, dirs: n, excluded: n}
    limits: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _fnmatch_any(path: str, patterns: tuple) -> bool:
    from fnmatch import fnmatch

    lowered = path.lower()
    return any(fnmatch(lowered, pat) for pat in patterns)


def _excluded(path: str) -> bool:
    parts = path.lower().split("/")
    if any(part in EXCLUDED_DIR_PATTERNS for part in parts[:-1]):
        return True
    if any(part.startswith(".") and part not in (".github",) for part in parts[1:]):
        return True  # 顶层隐藏目录（如 .github）保留，子级隐藏目录跳过
    return _fnmatch_any(path, EXCLUDED_FILE_PATTERNS)


def classify(path: str) -> str:
    name = path.rsplit("/", 1)[-1].lower()
    if name in DEPENDENCY_FILES or _fnmatch_any(path, tuple(DEPENDENCY_FILES.keys())):
        return "dependency"
    if DOC_FILE_RE.search(path) or path.lower().startswith(DOC_DIR_PREFIXES) and name.endswith((".md", ".rst", ".txt")):
        return "doc"
    if CONFIG_FILE_RE.search(name):
        return "config"
    return "source"


def importance_score(path: str, size: int, primary_languages: tuple[str, ...]) -> float:
    """重要性评分（启发式，仅用于采样排序，不代表内容价值结论）。"""
    score = 0.0
    name = path.rsplit("/", 1)[-1].lower()
    ext = ("." + name.rsplit(".", 1)[-1]) if "." in name else ""
    depth = path.count("/")

    if ENTRY_FILE_HINTS.search(path):
        score += 4.0
    if CORE_PATH_HINTS.search(path):
        score += 3.0
    if TEST_PATH_RE.search(path):
        score -= 4.0  # 测试代码默认靠后
    if depth <= 2:
        score += 1.5
    elif depth <= 4:
        score += 0.5
    else:
        score -= 0.5
    if ext and any(ext in exts for exts in LANGUAGE_EXTENSIONS.values()):
        score += 1.0
    if any(ext in LANGUAGE_EXTENSIONS.get(lang, ()) for lang in primary_languages):
        score += 2.5
    # 太小（<200B）或太大（>60KB 文本）的源码文件降权
    if size < 200:
        score -= 1.0
    if size > 60 * 1024:
        score -= 1.5
    return score


class RepositoryAnalyzer:
    """目录树分析 + 采样计划制定 + 内容截断。"""

    def __init__(self, limits: dict | None = None):
        self.limits = {**DEFAULT_LIMITS, **(limits or {})}
        self.total_chars = 0
        self._last_tree_stats: dict = {}

    # ---- 树分析 ----

    def analyze_tree(self, tree_data: dict, primary_languages: tuple[str, ...] = ()) -> list[TreeFile]:
        """从 git/trees recursive 响应提取 blob 文件列表并分类评分。"""
        entries = tree_data.get("tree") or []
        truncated_tree = bool(tree_data.get("truncated"))
        files: list[TreeFile] = []
        excluded_count = 0

        for entry in entries[: self.limits["max_tree_entries"]]:
            if entry.get("type") != "blob":
                continue
            path = entry.get("path", "")
            size = int(entry.get("size") or 0)
            if _excluded(path):
                excluded_count += 1
                continue
            category = classify(path)
            score = importance_score(path, size, primary_languages)
            if category == "dependency":
                score += 3.0
            elif category == "doc":
                score += 2.0
            elif category == "config":
                score += 1.0
            files.append(TreeFile(path=path, size=size, category=category, importance=score))

        stats = {
            "total_entries": len(entries),
            "files": len(files),
            "excluded": excluded_count,
            "tree_truncated": truncated_tree,
        }
        if truncated_tree:
            files = files[: self.limits["max_tree_entries"]]
        self._last_tree_stats = stats
        return files

    # ---- 采样计划 ----

    def plan(self, files: list[TreeFile]) -> dict[str, list[TreeFile]]:
        """按分类挑出要抓取的文件（不含 README，README 走专用接口）。"""
        limits = self.limits
        plan: dict[str, list[TreeFile]] = {"source": [], "doc": [], "config": [], "dependency": []}

        by_cat: dict[str, list[TreeFile]] = {"source": [], "doc": [], "config": [], "dependency": []}
        for f in files:
            by_cat[f.category].append(f)

        for cat in by_cat:
            by_cat[cat].sort(key=lambda f: f.importance, reverse=True)

        plan["source"] = by_cat["source"][: limits["max_source_files"]]
        plan["doc"] = by_cat["doc"][: limits["max_doc_files"]]
        plan["config"] = by_cat["config"][: limits["max_config_files"]]
        plan["dependency"] = by_cat["dependency"][:2]

        # 去掉与 doc/config 重复的路径
        picked = {f.path for cat in plan for f in plan[cat]}
        plan = {cat: [f for f in items if f.path in picked] for cat, items in plan.items()}
        return plan

    # ---- 内容截断 ----

    def truncate(self, path: str, category: str, content: str) -> SampledFile:
        if category == "readme":
            cap = self.limits["readme_max_chars"]
        elif category == "doc":
            cap = self.limits["doc_file_max_chars"]
        else:
            cap = self.limits["source_file_max_chars"]

        remaining_total = self.limits["max_total_chars"] - self.total_chars
        cap = min(cap, max(remaining_total, 0))
        truncated = len(content) > cap
        if truncated:
            content = content[:cap] + f"\n\n…（截断：原文件 {len(content)} 字符，限额 {cap}）"
        self.total_chars += len(content)
        return SampledFile(
            path=path,
            category=category,
            content=content,
            chars=len(content),
            truncated=truncated,
        )

    def reset_budget(self) -> None:
        self.total_chars = 0

    @property
    def tree_stats(self) -> dict:
        return self._last_tree_stats


def is_github_image_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in (
        "raw.githubusercontent.com", "github.com",
        "user-images.githubusercontent.com", "private-user-images.githubusercontent.com",
    )
