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
    "min_source_budget_chars": 40000,      # 源码池最低预留：README/文档不得挤占
    "source_fetch_max_chars": 60000,       # 单文件原文拉取上限（符号切片需要文件头以外的正文）
    "max_file_size_bytes": 400 * 1024,     # 超过直接跳过
    "max_tree_entries": 20000,             # 超大仓库树条目上限
}

# 采集状态：只有 sampled / truncated 算成功采集；skipped 绝不进 evidence_index。
STATUS_SAMPLED = "sampled"
STATUS_TRUNCATED = "truncated"
STATUS_SKIPPED = "skipped"

# 跳过原因（可追溯）
SKIP_BUDGET_EXHAUSTED = "budget_exhausted"
SKIP_EMPTY_CONTENT = "empty_content"
SKIP_FILE_TOO_LARGE = "file_too_large"
SKIP_FETCH_FAILED = "fetch_failed"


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
    # ---- 采集可追溯字段 ----
    original_chars: int = 0      # 原文长度（截断/符号切片之前）
    omitted_chars: int = 0       # 因预算/切片省略的字符数
    skip_reason: str = ""        # 空=未跳过；否则见 SKIP_*
    status: str = STATUS_SAMPLED  # sampled | truncated | skipped
    symbols: list[dict] = field(default_factory=list)  # 符号切片（入口/类/关键函数…）

    @property
    def collected(self) -> bool:
        """是否算作成功采集（跳过文件不得计入成功率/证据索引）。"""
        return self.status in (STATUS_SAMPLED, STATUS_TRUNCATED) and bool(self.content.strip())

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "category": self.category,
            "chars": self.chars,
            "original_chars": self.original_chars,
            "omitted_chars": self.omitted_chars,
            "truncated": self.truncated,
            "skip_reason": self.skip_reason,
            "status": self.status,
            "symbols": self.symbols,
        }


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
        # README 与源码预算分开记账：README 独占 readme 池，源码/文档/配置/依赖共享 source 池。
        # 源码池必须先预留 min_source_budget_chars，任何情况下不得被 README 挤占。
        self.total_chars = 0
        self.readme_chars = 0
        self.source_chars = 0
        self._last_tree_stats: dict = {}

    # ---- 预算池 ----
    @property
    def source_reserve(self) -> int:
        """源码最低预留额度（不超过总预算）。"""
        return max(0, min(int(self.limits["min_source_budget_chars"] or 0),
                          int(self.limits["max_total_chars"] or 0)))

    @property
    def readme_pool(self) -> int:
        """README 可用预算：最多 readme_max_chars，且必须给源码留出 reserve。"""
        total = int(self.limits["max_total_chars"] or 0)
        return max(0, min(int(self.limits["readme_max_chars"] or 0), total - self.source_reserve))

    @property
    def source_pool(self) -> int:
        """源码池预算：总预算扣掉 README 已用量，且不低于预留。"""
        total = int(self.limits["max_total_chars"] or 0)
        return max(self.source_reserve, total - self.readme_chars)

    def budget_report(self) -> dict:
        """给诊断面板用的预算分配快照。"""
        return {
            "max_total_chars": int(self.limits["max_total_chars"] or 0),
            "readme_pool": self.readme_pool,
            "readme_used": self.readme_chars,
            "readme_remaining": max(0, self.readme_pool - self.readme_chars),
            "source_reserve": self.source_reserve,
            "source_pool": self.source_pool,
            "source_used": self.source_chars,
            "source_remaining": max(0, self.source_pool - self.source_chars),
            "total_used": self.total_chars,
        }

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

    def truncate(self, path: str, category: str, content: str) -> SampledFile | None:
        """按分类预算截断正文。

        规则（Task 4）：
        - readme 走 readme 池，其余走 source 池；两池分开且源码有最低预留；
        - 预算耗尽（可用额度 <= 0）或正文为空时直接返回 None，绝不创建 0 字符空壳证据；
        - 记录 original_chars/kept_chars/omitted_chars 与 status，供证据索引与诊断使用。
        """
        original_chars = len(content or "")
        if not content or not content.strip():
            return None  # 空内容不进入后续分析，也不占预算

        is_readme = category == "readme"
        if is_readme:
            per_file_cap = int(self.limits["readme_max_chars"] or 0)
            used, pool = self.readme_chars, self.readme_pool
        elif category == "doc":
            per_file_cap = int(self.limits["doc_file_max_chars"] or 0)
            used, pool = self.source_chars, self.source_pool
        else:
            per_file_cap = int(self.limits["source_file_max_chars"] or 0)
            used, pool = self.source_chars, self.source_pool

        remaining = max(0, pool - used)
        # 全局硬上限同样约束（防止两个池的软上限叠加超过 max_total_chars）
        remaining = min(remaining, max(0, int(self.limits["max_total_chars"] or 0) - self.total_chars))
        cap = min(per_file_cap, remaining)
        if cap <= 0:
            return None  # 预算耗尽：跳过，不创建空壳

        truncated = original_chars > cap
        if truncated:
            kept = content[:cap]
            omitted = original_chars - len(kept)
            out = kept + f"\n\n…（截断：原文件 {original_chars} 字符，限额 {cap}）"
        else:
            out = content
            omitted = 0

        if is_readme:
            self.readme_chars += len(out)
        else:
            self.source_chars += len(out)
        self.total_chars += len(out)
        return SampledFile(
            path=path,
            category=category,
            content=out,
            chars=len(out),
            truncated=truncated,
            original_chars=original_chars,
            omitted_chars=omitted,
            status=STATUS_TRUNCATED if truncated else STATUS_SAMPLED,
        )

    @staticmethod
    def skipped(path: str, category: str, reason: str, original_chars: int = 0) -> SampledFile:
        """构造一个明确标记跳过的记录（不进 evidence_index，不算成功采集）。"""
        return SampledFile(
            path=path,
            category=category,
            content="",
            chars=0,
            truncated=False,
            original_chars=original_chars,
            omitted_chars=original_chars,
            skip_reason=reason,
            status=STATUS_SKIPPED,
        )

    def reset_budget(self) -> None:
        self.total_chars = 0
        self.readme_chars = 0
        self.source_chars = 0

    @property
    def tree_stats(self) -> dict:
        return self._last_tree_stats


def is_github_image_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in (
        "raw.githubusercontent.com", "github.com",
        "user-images.githubusercontent.com", "private-user-images.githubusercontent.com",
    )
