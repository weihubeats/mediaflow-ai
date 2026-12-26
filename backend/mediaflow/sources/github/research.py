"""GitHub 仓库源码研究（确定性部分）。

原则：
- 研究过程不靠堆 README 摘要：先从采样源码中抽取模块、符号、调用关系、测试/基准、
  扩展点与关键设计信号，再据此生成研究任务和待验证的 README 声称；
- 每个结论都必须能落到具体源码文件与行号；源码无法验证的 README 声称只能保留为
  `readme_only`，不能当成已实现；
- 本模块不调用 LLM、不访问数据库；模型回答与最终核验由 pipeline.research / stages 完成。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from mediaflow.research.strategy import repository_research_inputs, strategy_for_article_type

# 研究维度固定为 7 类；每篇文章都必须覆盖这些维度，但只深入与选题相关的模块。
RESEARCH_AREAS: tuple[dict[str, str], ...] = (
    {
        "key": "positioning_features",
        "label": "项目定位和功能",
        "focus": "项目解决什么问题、README 声称的功能哪些有源码支撑",
    },
    {
        "key": "stack_architecture",
        "label": "技术栈和系统架构",
        "focus": "语言/依赖、入口、模块边界、实际调用链与架构",
    },
    {
        "key": "core_modules",
        "label": "核心模块实现",
        "focus": "与文章选题最相关的模块、函数/类与实现流程",
    },
    {
        "key": "key_design",
        "label": "关键技术设计",
        "focus": "并发、缓存、存储、网络、安全等关键设计及其代价",
    },
    {
        "key": "performance_tests",
        "label": "性能和测试数据",
        "focus": "源码中的 Benchmark/测试是否存在、数字与测量口径是否可核对",
    },
    {
        "key": "extension_mechanism",
        "label": "插件与扩展机制",
        "focus": "插件、钩子、中间件、注册表等扩展接口及其实现位置",
    },
    {
        "key": "maturity_limitations",
        "label": "项目成熟度和已知限制",
        "focus": "版本/提交/issue、测试覆盖与已知限制的可验证证据",
    },
)
AREA_LABELS: dict[str, str] = {item["key"]: item["label"] for item in RESEARCH_AREAS}
AREA_FOCUS: dict[str, str] = {item["key"]: item["focus"] for item in RESEARCH_AREAS}

_CODE_EXTENSIONS = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs",
    ".java", ".kt", ".kts", ".scala", ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp",
    ".cs", ".rb", ".php", ".swift", ".m", ".mm", ".sh", ".bash", ".zsh", ".sql",
    ".vue", ".svelte", ".dart", ".lua", ".r", ".jl", ".ex", ".exs", ".clj",
    ".zig", ".nim", ".sol", ".groovy", ".gradle", ".ps1", ".proto",
}
_LANG_BY_EXT = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".jsx": "javascript", ".ts": "typescript",
    ".tsx": "typescript", ".go": "go", ".rs": "rust", ".java": "java",
    ".kt": "kotlin", ".kts": "kotlin", ".scala": "scala", ".c": "c", ".h": "c",
    ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".cs": "csharp",
    ".rb": "ruby", ".php": "php", ".swift": "swift", ".m": "objectivec",
    ".sh": "shell", ".bash": "shell", ".zsh": "shell", ".sql": "sql",
    ".vue": "vue", ".svelte": "svelte", ".dart": "dart", ".lua": "lua",
    ".r": "r", ".jl": "julia", ".zig": "zig",
}

_DEF_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("function", re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(", re.I)),
    ("class", re.compile(r"^\s*class\s+([A-Za-z_]\w*)", re.I)),
    ("function", re.compile(
        r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", re.I
    )),
    ("function", re.compile(
        r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?"
        r"(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>", re.I
    )),
    ("class", re.compile(r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)", re.I)),
    ("function", re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\(", re.I)),
    ("function", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)\s*\(", re.I)),
    ("class", re.compile(
        r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|interface)\s+([A-Za-z_]\w*)", re.I
    )),
    ("class", re.compile(
        r"^\s*(?:public|private|protected|internal|abstract|final|sealed|data|\s)*"
        r"(?:class|interface|enum|record)\s+([A-Za-z_]\w*)", re.I
    )),
    ("function", re.compile(
        r"^\s*(?:public|private|protected|internal|static|final|virtual|override|async|"
        r"synchronized|inline|\s)+[\w<>\[\],?.\s]+\s+([A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{\s*$",
        re.I,
    )),
)
_CONTROL_WORDS = {
    "if", "for", "while", "switch", "catch", "return", "function", "def", "class",
    "new", "else", "elif", "try", "with", "match", "case", "throw", "using", "sizeof",
}

_CALL_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\s*\(")
_IMPORT_PATTERNS = (
    re.compile(r"^\s*import\s+(?:[\w.,*{}\s]+\s+from\s+)?['\"]?([\w@./-]+)['\"]?", re.M),
    re.compile(r"^\s*from\s+([\w.]+)\s+import\s+", re.M),
    re.compile(r"^\s*use\s+([\w:]+)", re.M),
    re.compile(r"^\s*#include\s+[<\"]([^>\"]+)[>\"]", re.M),
    re.compile(r"require\(\s*['\"]([^'\"]+)['\"]\s*\)"),
)
_ROUTE_RE = re.compile(
    r"(@\w+\.(?:route|get|post|put|delete|patch|websocket)\(|"
    r"\b(?:app|router|server|api)\.(?:get|post|put|delete|patch|all|use)\s*\(|"
    r"\bHandleFunc\s*\(|@(?:Get|Post|Put|Delete|Request)Mapping|"
    r"\bpath\s*\(\s*['\"])",
    re.I,
)
_HOOK_RE = re.compile(
    r"\b([A-Za-z_][\w]*(?:plugin|hook|extension|middleware|register|entry_point|"
    r"registry|loader)[\w]*)\b",
    re.I,
)
_TEST_DEF_RE = re.compile(
    r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(|^\s*(?:it|test)\s*\(\s*['\"]|"
    r"^\s*func\s+(Test\w+)\s*\(|^\s*#\[test\]",
    re.I,
)
_BENCH_RE = re.compile(
    r"\b(benchmark|bench_|criterion|timeit|perf_counter|pytest\.mark\.benchmark|"
    r"benchmark_result|ops/sec|latency|throughput)\b|性能测试|基准测试|压测",
    re.I,
)
_ASSERT_RE = re.compile(r"\b(assert\w*|expect\(|should\b|pytest\.raises|assertEquals|assert_eq!)\b")
_NUMBER_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(ms|s|µs|us|ns|%|MB|GB|KB|x|倍)?\b")
_ROADMAP_MARKERS = (
    "计划", "规划", "路线图", "未来", "将支持", "即将", "预计", "roadmap",
    "待实现", "尚未实现", "后续会", "后续将", "打算",
)
_LIMITATION_MARKERS = (
    "limitation", "limitations", "known issue", "known issues", "局限", "限制", "不足",
    "不支持", "not support", "does not support", "currently not", "尚未支持",
)
_DESIGN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("cache", re.compile(r"lru_cache|OrderedDict|LRUCache|cache|ttl|evict|expire", re.I)),
    ("async_concurrency", re.compile(
        r"asyncio|ThreadPool|ProcessPool|create_task|Worker|Queue|Lock|Mutex|"
        r"goroutine|go func|tokio|spawn|semaphore", re.I
    )),
    ("storage", re.compile(
        r"sqlite|postgres|mysql|redis|mongo|wal|fsync|checkpoint|journal|leveldb|rocksdb", re.I
    )),
    ("network_http", re.compile(r"httpx|requests\.|axios|fetch\(|urllib|okhttp|http\.Client|grpc", re.I)),
    ("security", re.compile(r"sandbox|allowlist|permission|escape|sanitize|validate|csrf|jwt|oauth", re.I)),
    ("serialization", re.compile(r"json|protobuf|msgpack|serialize|deserialize|schema|pydantic", re.I)),
)
# 中文选题/README 概念与英文源码标识符之间的最小映射（用于检索与声称核验，不用于推断结论）
_CONCEPT_ALIASES: dict[str, tuple[str, ...]] = {
    "缓存": ("cache", "lru", "ttl", "evict", "redis"),
    "插件": ("plugin", "extension", "hook", "registry"),
    "扩展": ("extension", "plugin", "hook", "middleware", "registry"),
    "性能": ("benchmark", "bench", "perf", "latency", "throughput", "async"),
    "基准": ("benchmark", "bench", "criterion", "latency", "throughput"),
    "测试": ("test", "spec", "assert", "unittest", "pytest"),
    "架构": ("architecture", "router", "server", "engine", "core", "pipeline", "worker"),
    "路由": ("router", "route", "endpoint", "handler"),
    "存储": ("storage", "database", "sqlite", "wal", "persist", "repository"),
    "并发": ("async", "concurrency", "worker", "queue", "thread", "lock", "semaphore"),
    "安全": ("auth", "security", "token", "permission", "sanitize", "validate"),
    "网络": ("http", "client", "request", "fetch", "axios"),
    "配置": ("config", "setting", "env", "option"),
    "调度": ("scheduler", "schedule", "queue", "worker", "cron"),
    "解析": ("parser", "parse", "analyzer", "decode"),
    "接口": ("api", "router", "endpoint", "interface"),
}
# README 中常见的限定能力词：若源码中找不到对应概念，不能因为命中“缓存/功能”等泛词就判为已验证
_QUALIFIER_ALIASES: dict[str, tuple[str, ...]] = {
    "分布式": ("distributed", "cluster", "replica", "shard", "raft", "gossip"),
    "集群": ("cluster", "replica", "raft", "node"),
    "持久化": ("persist", "disk", "fsync", "sqlite", "wal", "journal", "storage"),
    "高可用": ("ha", "failover", "replica", "quorum"),
    "多租户": ("tenant", "multitenant"),
    "加密": ("encrypt", "cipher", "tls", "ssl", "aes"),
    "事务": ("transaction", "commit", "rollback", "acid"),
    "实时": ("realtime", "stream", "streaming", "websocket"),
    "并发": ("concurrent", "async", "lock", "semaphore", "thread", "goroutine"),
    "跨平台": ("crossplatform", "windows", "linux", "macos", "darwin"),
}
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your", "you", "are",
    "支持", "提供", "可以", "使用", "通过", "功能", "项目", "一个", "以及", "进行",
    "快速", "实现", "基于", "用于", "包括", "能够", "已经", "非常",
}
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-/]{1,}|[\u4e00-\u9fff]{2,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


@dataclass
class ResearchSymbol:
    name: str
    kind: str
    line_start: int
    line_end: int
    signature: str = ""
    calls: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "signature": self.signature,
            "calls": self.calls,
        }


def _field(item: Any, name: str, default: Any = "") -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _language(path: str) -> str:
    suffix = PurePosixPath(str(path or "")).suffix.lower()
    return _LANG_BY_EXT.get(suffix, "")


def _is_source_file(path: str, category: str = "") -> bool:
    if str(category or "").lower() in ("readme", "doc", "config", "dependency"):
        return False
    suffix = PurePosixPath(str(path or "")).suffix.lower()
    return suffix in _CODE_EXTENSIONS


def _is_test_path(path: str) -> bool:
    lowered = str(path or "").lower()
    parts = PurePosixPath(lowered).parts
    name = parts[-1] if parts else lowered
    return (
        any(part in ("tests", "test", "__tests__", "spec", "e2e") for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith(("_test.py", "_test.go", "_test.rs", ".test.js", ".test.ts", ".spec.ts"))
        or "benchmark" in name
        or "bench" in name
    )


def _tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for match in _WORD_RE.findall(str(text or "")):
        lowered = match.lower()
        if lowered in _STOPWORDS:
            continue
        if _CJK_RE.search(lowered):
            if len(lowered) <= 4:
                tokens.add(lowered)
            for index in range(len(lowered) - 1):
                tokens.add(lowered[index : index + 2])
        elif len(lowered) >= 3:
            tokens.add(lowered)
    return tokens


def _extract_imports(content: str) -> list[str]:
    found: list[str] = []
    for pattern in _IMPORT_PATTERNS:
        for match in pattern.finditer(content or ""):
            value = str(match.group(1) or "").strip()
            if value and value not in found:
                found.append(value)
    return found[:20]


def _extract_symbols(path: str, content: str) -> list[ResearchSymbol]:
    lines = (content or "").splitlines()
    raw_symbols: list[tuple[int, str, str]] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "//", "/*", "*", "<!--")):
            continue
        matched = False
        for kind, pattern in _DEF_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            name = str(match.group(1) or "").strip()
            if not name or name.lower() in _CONTROL_WORDS:
                continue
            # 避免把普通函数调用误判为定义（要求行首缩进较浅或包含明确关键字）
            if kind == "function" and "def " not in line and "function " not in line \
                    and "fn " not in line and "func " not in line \
                    and not re.search(r"\b(const|let|var)\b", line) \
                    and not re.search(r"\)\s*\{\s*$", line):
                continue
            raw_symbols.append((index + 1, name, kind))
            matched = True
            break
        if matched:
            continue

    symbols: list[ResearchSymbol] = []
    for pos, (start, name, kind) in enumerate(raw_symbols):
        next_start = raw_symbols[pos + 1][0] if pos + 1 < len(raw_symbols) else len(lines) + 1
        end = max(start, min(next_start - 1, start + 120, len(lines)))
        # 向前修剪尾部空行
        while end > start and not lines[end - 1].strip():
            end -= 1
        body = "\n".join(lines[start - 1 : end])
        calls: list[str] = []
        for call in _CALL_RE.findall(body):
            if call in _CONTROL_WORDS or call == name:
                continue
            if call not in calls:
                calls.append(call)
        symbols.append(
            ResearchSymbol(
                name=name,
                kind=kind,
                line_start=start,
                line_end=end,
                signature=_clean(lines[start - 1])[:180],
                calls=calls[:12],
            )
        )
    return symbols[:80]


def _extract_signal_lines(path: str, content: str) -> dict[str, list[dict[str, Any]]]:
    lines = (content or "").splitlines()
    routes: list[dict[str, Any]] = []
    hooks: list[dict[str, Any]] = []
    tests: list[dict[str, Any]] = []
    benchmarks: list[dict[str, Any]] = []
    design: list[dict[str, Any]] = []
    for index, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "//", "/*", "*", "<!--")):
            continue
        if _ROUTE_RE.search(stripped):
            routes.append({"line": index, "text": stripped[:180]})
        hook_match = _HOOK_RE.search(stripped)
        if hook_match and not stripped.startswith(("import ", "from ", "use ", "#include")):
            # 只记录看起来是声明/注册/接口的行，避免把普通注释或调用文本当扩展点
            if any(
                token in stripped
                for token in ("def ", "class ", "function ", "fn ", "func ", "=", "(", ":", "interface", "trait", "struct")
            ):
                hooks.append({"line": index, "text": stripped[:180], "name": hook_match.group(1)})
        if _TEST_DEF_RE.search(line):
            tests.append({"line": index, "text": stripped[:180]})
        if _BENCH_RE.search(stripped):
            benchmarks.append({
                "line": index,
                "text": stripped[:180],
                "numbers": _NUMBER_RE.findall(stripped),
            })
        for label, pattern in _DESIGN_PATTERNS:
            if pattern.search(stripped):
                design.append({"kind": label, "line": index, "text": stripped[:180]})
                break
    return {
        "routes": routes[:30],
        "hooks": hooks[:30],
        "tests": tests[:60],
        "benchmarks": benchmarks[:30],
        "design": design[:60],
    }


def _build_excerpt(lines: list[str], focus_ranges: list[tuple[int, int]], max_chars: int = 1500) -> str:
    """按重点行号区间生成带行号的源码摘录（不复制整文件）。"""
    if not lines:
        return ""
    selected: list[int] = []
    for start, end in focus_ranges:
        start = max(1, int(start or 1))
        end = max(start, int(end or start))
        for number in range(start, min(end, start + 30) + 1):
            if number not in selected:
                selected.append(number)
    if not selected:
        selected = list(range(1, min(len(lines), 40) + 1))
    selected = sorted(selected)[:80]
    chunks: list[str] = []
    previous = 0
    used = 0
    for number in selected:
        if number > len(lines):
            break
        if previous and number > previous + 1:
            chunks.append("…")
            used += 2
        line = f"{number:4d}| {lines[number - 1]}"
        if used + len(line) + 1 > max_chars and chunks:
            chunks.append("…（摘录按预算截断）")
            break
        chunks.append(line)
        used += len(line) + 1
        previous = number
    return "\n".join(chunks)


def _summarize_module(
    path: str,
    content: str,
    symbols: list[ResearchSymbol],
    imports: list[str],
    signals: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    language = _language(path)
    loc = len(content.splitlines()) if content else 0
    kinds = Counter(symbol.kind for symbol in symbols)
    calls = _call_edges(symbols, path)
    parts = [f"{path}（{language or '源码'}，{loc} 行"]
    if symbols:
        parts.append(
            f"，{len(symbols)} 个符号："
            + "、".join(f"{symbol.kind} {symbol.name}@{symbol.line_start}" for symbol in symbols[:6])
        )
    if imports:
        parts.append(f"，导入 {len(imports)} 个模块（{', '.join(imports[:3])}）")
    if calls:
        parts.append(f"，{len(calls)} 条本地调用边")
    if signals.get("tests"):
        parts.append(f"，{len(signals['tests'])} 个测试入口")
    if signals.get("benchmarks"):
        parts.append(f"，{len(signals['benchmarks'])} 处性能/基准信号")
    if signals.get("hooks"):
        parts.append(f"，{len(signals['hooks'])} 处扩展点候选")
    if signals.get("routes"):
        parts.append(f"，{len(signals['routes'])} 处路由/入口")
    return {
        "path": path,
        "language": language,
        "loc": loc,
        "symbol_count": len(symbols),
        "symbol_kind_counts": dict(kinds),
        "symbols": [symbol.to_dict() for symbol in symbols[:60]],
        "imports": imports[:20],
        "calls": calls[:60],
        "routes": signals.get("routes") or [],
        "hooks": signals.get("hooks") or [],
        "tests": signals.get("tests") or [],
        "benchmarks": signals.get("benchmarks") or [],
        "design_signals": signals.get("design") or [],
        "keywords": sorted(_module_keywords(path, content, symbols, signals))[:80],
        "summary": "".join(parts) + "）",
        "excerpt": _build_excerpt(content.splitlines(), _module_focus_ranges(symbols, signals)),
    }


def _module_focus_ranges(
    symbols: list[ResearchSymbol],
    signals: dict[str, list[dict[str, Any]]],
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for symbol in symbols[:12]:
        ranges.append((symbol.line_start, min(symbol.line_end, symbol.line_start + 20)))
    for key in ("routes", "hooks", "tests", "benchmarks", "design"):
        for item in (signals.get(key) or [])[:8]:
            line = int(item.get("line") or 0)
            if line > 0:
                ranges.append((max(1, line - 2), line + 3))
    if not ranges:
        ranges.append((1, 40))
    return ranges


def _call_edges(symbols: list[ResearchSymbol], path: str) -> list[dict[str, Any]]:
    by_name = {symbol.name: symbol for symbol in symbols}
    edges: list[dict[str, Any]] = []
    for symbol in symbols:
        for call in symbol.calls:
            target = by_name.get(call)
            if target is None or target.name == symbol.name:
                continue
            edges.append({
                "from": symbol.name,
                "from_path": path,
                "from_line": symbol.line_start,
                "to": target.name,
                "to_path": path,
                "to_line": target.line_start,
            })
    return edges[:100]


def _module_keywords(
    path: str,
    content: str,
    symbols: list[ResearchSymbol],
    signals: dict[str, list[dict[str, Any]]],
) -> set[str]:
    pieces = [path, " ".join(symbol.name for symbol in symbols), " ".join(signature.signature for signature in symbols)]
    for key in ("hooks", "routes", "benchmarks", "design"):
        pieces.extend(str(item.get("text") or "") for item in (signals.get(key) or [])[:20])
    pieces.append((content or "")[:4000])
    tokens = _tokens(" ".join(pieces))
    haystack = " ".join([path, content[:4000], " ".join(symbol.name for symbol in symbols)]).lower()
    for zh, aliases in _CONCEPT_ALIASES.items():
        if any(alias in haystack or alias in tokens for alias in aliases):
            tokens.add(zh)
            tokens.update(aliases)
    return tokens


def _extract_modules(sampled: list[Any]) -> list[dict[str, Any]]:
    modules: list[dict[str, Any]] = []
    for raw in sampled or []:
        path = str(_field(raw, "path", "") or "").strip()
        category = str(_field(raw, "category", "") or "")
        if not path or not _is_source_file(path, category):
            continue
        content = str(_field(raw, "content", "") or "")
        if not content.strip():
            continue
        symbols = _extract_symbols(path, content)
        imports = _extract_imports(content)
        signals = _extract_signal_lines(path, content)
        # 无任何代码结构且内容不像源码的采样文件不进入模块列表
        if not symbols and not signals["routes"] and not signals["hooks"] and not signals["benchmarks"] \
                and not signals["design"] and len(content.strip()) < 80:
            continue
        module = _summarize_module(path, content, symbols, imports, signals)
        module["is_test"] = _is_test_path(path)
        modules.append(module)
    # 源文件优先，稳定排序
    modules.sort(key=lambda item: (item.get("is_test", False), -item.get("symbol_count", 0), item["path"]))
    return modules


def _extract_design_signals(modules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    signals: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    for module in modules:
        path = str(module.get("path") or "")
        for item in module.get("design_signals") or []:
            key = (path, str(item.get("kind") or ""), int(item.get("line") or 0))
            if key in seen:
                continue
            seen.add(key)
            signals.append({
                "kind": item.get("kind") or "design",
                "path": path,
                "line": int(item.get("line") or 0),
                "text": str(item.get("text") or ""),
            })
    return signals[:120]


def _extract_call_graph(modules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    edges: list[dict[str, Any]] = []
    for module in modules:
        for edge in module.get("calls") or []:
            edges.append(edge)
    # 补全跨文件调用：按符号名匹配到其他文件（仅保留唯一目标，避免误连）
    by_name: dict[str, list[tuple[str, int]]] = {}
    for module in modules:
        for symbol in module.get("symbols") or []:
            by_name.setdefault(str(symbol.get("name") or ""), []).append(
                (str(module.get("path") or ""), int(symbol.get("line_start") or 0))
            )
    seen = {
        (item.get("from_path"), int(item.get("from_line") or 0), item.get("to_path"), int(item.get("to_line") or 0))
        for item in edges
    }
    for module in modules:
        path = str(module.get("path") or "")
        for symbol in module.get("symbols") or []:
            for call in symbol.get("calls") or []:
                targets = by_name.get(call) or []
                if len(targets) != 1:
                    continue
                target_path, target_line = targets[0]
                if target_path == path:
                    continue
                key = (path, int(symbol.get("line_start") or 0), target_path, target_line)
                if key in seen:
                    continue
                seen.add(key)
                edges.append({
                    "from": str(symbol.get("name") or ""),
                    "from_path": path,
                    "from_line": int(symbol.get("line_start") or 0),
                    "to": call,
                    "to_path": target_path,
                    "to_line": target_line,
                })
    return edges[:200]


def _find_line(content: str, needle: str, *, start_line: int = 1) -> int:
    if not needle:
        return start_line
    lowered = needle.lower()
    for index, line in enumerate((content or "").splitlines(), start=1):
        if index >= start_line and lowered in line.lower():
            return index
    return start_line


def _extract_readme_claims(
    readme: str,
    sections: list[dict] | None = None,
) -> list[dict[str, Any]]:
    text = str(readme or "")
    if not text.strip():
        return []
    claims: list[dict[str, Any]] = []
    seen: set[str] = set()
    area = "positioning_features"
    lines = text.splitlines()
    in_code = False
    for index, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if stripped.startswith(("```", "~~~")):
            in_code = not in_code
            continue
        if in_code or not stripped:
            continue
        heading = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if heading:
            title = heading.group(2).lower()
            if any(token in title for token in ("performance", "benchmark", "性能", "基准", "测试")):
                area = "performance_tests"
            elif any(token in title for token in ("plugin", "extension", "hook", "插件", "扩展")):
                area = "extension_mechanism"
            elif any(token in title for token in ("architecture", "design", "架构", "设计")):
                area = "stack_architecture"
            elif any(token in title for token in ("limitation", "known issue", "roadmap", "局限", "限制", "已知")):
                area = "maturity_limitations"
            elif any(token in title for token in ("feature", "功能", "特性", "overview", "简介")):
                area = "positioning_features"
            continue
        if stripped.startswith(("![", "[![", "<img", "<a ")):
            continue
        candidate = ""
        if stripped.startswith(("- ", "* ", "+ ")) or re.match(r"^\d+[.)]\s+", stripped):
            candidate = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", stripped).strip()
        elif len(stripped) <= 160 and not stripped.startswith((">", "|", "```")):
            candidate = stripped
        if not candidate or len(candidate) < 6:
            continue
        candidate = _clean(candidate)[:220]
        key = candidate.lower()
        if key in seen:
            continue
        seen.add(key)
        claims.append({
            "claim_id": f"readme-claim-{len(claims) + 1}",
            "text": candidate,
            "area": area,
            "readme_line": index,
            "origin": "README_CLAIM",
        })
        if len(claims) >= 24:
            break
    return claims


def _match_claim_evidence(
    claim: dict[str, Any],
    modules: list[dict[str, Any]],
    files_by_path: dict[str, str],
) -> dict[str, Any]:
    text = str(claim.get("text") or "")
    area = str(claim.get("area") or "positioning_features")
    claim_tokens = _tokens(text)
    # 英文标识符/缩写/数字是更强的可验证信号
    explicit_ids = {
        token for token in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b", text)
        if token.lower() not in _STOPWORDS
    }
    numbers = [match.group(0) for match in _NUMBER_RE.finditer(text)]
    best: list[dict[str, Any]] = []
    best_score = 0.0
    for module in modules:
        path = str(module.get("path") or "")
        content = files_by_path.get(path, "")
        module_tokens = set(module.get("keywords") or [])
        overlap = claim_tokens & module_tokens
        id_hits = {token for token in explicit_ids if token.lower() in content.lower()}
        score = len(overlap) * 1.0 + len(id_hits) * 2.0
        if module.get("is_test") and area == "performance_tests":
            score += 1.0
        if area == "extension_mechanism" and module.get("hooks"):
            score += 1.5
        if area == "performance_tests" and module.get("benchmarks"):
            score += 1.5
        if score <= 0:
            continue
        matched_lines: list[dict[str, Any]] = []
        lines = content.splitlines()
        # 优先找包含英文标识符/数字/关键中文词的行
        needles = list(id_hits)[:3]
        needles.extend(number[0] for number in numbers[:2] if number)
        for token in list(overlap):
            aliases = _CONCEPT_ALIASES.get(token)
            if aliases:
                needles.extend(aliases[:2])
        needles.extend(sorted(overlap, key=len, reverse=True)[:3])
        for needle in needles:
            for line_no, line in enumerate(lines, start=1):
                if needle and needle.lower() in line.lower():
                    matched_lines.append({
                        "path": path,
                        "line_start": line_no,
                        "line_end": line_no,
                        "excerpt": line.strip()[:220],
                    })
                    break
            if len(matched_lines) >= 3:
                break
        if not matched_lines:
            # 找到模块内最相关的一行
            line_no = _find_line(content, next(iter(id_hits or overlap), ""))
            if line_no and lines:
                matched_lines.append({
                    "path": path,
                    "line_start": line_no,
                    "line_end": line_no,
                    "excerpt": lines[line_no - 1].strip()[:220],
                })
        if matched_lines and score > best_score:
            best_score = score
            best = matched_lines
    verified_numbers = []
    if area == "performance_tests" and numbers:
        for module in modules:
            content = files_by_path.get(str(module.get("path") or ""), "")
            if not (_is_test_path(str(module.get("path") or "")) or module.get("benchmarks")):
                continue
            for number in numbers:
                if number and number in content:
                    verified_numbers.append(number)
    status = "readme_only"
    matched_excerpt_text = " ".join(item.get("excerpt") or "" for item in best).lower()
    all_source_text = " ".join(
        [
            str(module.get("path") or "") + " " + str(module.get("summary") or "")
            + " " + str(files_by_path.get(str(module.get("path") or "")) or "")
            for module in modules
        ]
    ).lower()
    absent_qualifiers = [
        qualifier
        for qualifier, aliases in _QUALIFIER_ALIASES.items()
        if qualifier in text and not any(alias in all_source_text for alias in aliases)
    ]
    alias_hit = any(
        alias.lower() in matched_excerpt_text
        for token in claim_tokens
        for alias in _CONCEPT_ALIASES.get(token, ())
        if len(alias) >= 4
    )
    if area == "performance_tests":
        if verified_numbers:
            status = "test_verified"
        elif numbers:
            # README 给出性能数字但测试/基准中找不到对应数字：只能保持 README 自述
            status = "readme_only"
        elif best and (best_score >= 2.0 or alias_hit):
            status = "partial_source_evidence"
    elif best and (best_score >= 2.0 or alias_hit or any(
        token.lower() in matched_excerpt_text for token in explicit_ids
    )):
        status = "source_verified"
    elif best and best_score >= 1.0:
        status = "partial_source_evidence"
    if absent_qualifiers:
        # README 写了源码里完全不存在的限定能力（如“分布式/持久化/高可用”），
        # 即使泛词命中也不能判为已验证。
        status = "readme_only"
    return {
        **claim,
        "verification_status": status,
        "evidence": best if status != "readme_only" else [],
        "matched_score": round(best_score, 2),
        "verified_numbers": verified_numbers,
        "absent_qualifiers": absent_qualifiers,
        "note": (
            "README 自述包含源码未体现的限定能力："
            + "、".join(absent_qualifiers)
            if absent_qualifiers
            else "README 自述，采样源码中未找到对应实现证据"
            if status == "readme_only"
            else "源码中出现相关实现痕迹，但不等于 README 声称已完整实现"
            if status in ("source_verified", "partial_source_evidence")
            else "测试/基准文件中出现可核对数值"
        ),
    }


def _area_status(area: str, modules: list[dict[str, Any]], claims: list[dict], repo: dict, doc_files: list) -> str:
    if area == "positioning_features":
        if any(claim.get("verification_status") in ("source_verified", "test_verified") for claim in claims):
            return "source_supported"
        if modules:
            return "partial_source_evidence"
        return "readme_only" if claims else "unknown"
    if area == "stack_architecture":
        if any(module.get("imports") or module.get("calls") for module in modules):
            return "source_supported"
        if modules or doc_files or repo.get("language"):
            return "partial_source_evidence"
        return "unknown"
    if area == "core_modules":
        if any(module.get("symbols") for module in modules):
            return "source_supported"
        return "partial_source_evidence" if modules else "unknown"
    if area == "key_design":
        if any(module.get("design_signals") for module in modules):
            return "source_supported"
        return "partial_source_evidence" if modules else "unknown"
    if area == "performance_tests":
        if any(module.get("benchmarks") for module in modules):
            return "source_supported"
        if any(module.get("is_test") and module.get("tests") for module in modules):
            return "partial_source_evidence"
        return "unknown"
    if area == "extension_mechanism":
        if any(module.get("hooks") for module in modules):
            return "source_supported"
        return "unknown"
    if area == "maturity_limitations":
        if repo.get("created_at") or repo.get("pushed_at") or repo.get("open_issues_count") is not None:
            return "source_supported"
        return "readme_only" if any(claim.get("area") == area for claim in claims) else "unknown"
    return "unknown"


def _area_evidence(
    area: str,
    modules: list[dict[str, Any]],
    claims: list[dict],
    files_by_path: dict[str, str],
) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    if area == "performance_tests":
        for module in modules:
            path = str(module.get("path") or "")
            for item in (module.get("benchmarks") or [])[:4]:
                evidence.append({
                    "path": path,
                    "line_start": int(item.get("line") or 1),
                    "line_end": int(item.get("line") or 1),
                    "excerpt": str(item.get("text") or ""),
                    "kind": "benchmark",
                })
            if module.get("is_test"):
                for item in (module.get("tests") or [])[:4]:
                    evidence.append({
                        "path": path,
                        "line_start": int(item.get("line") or 1),
                        "line_end": int(item.get("line") or 1),
                        "excerpt": str(item.get("text") or ""),
                        "kind": "test",
                    })
    elif area == "extension_mechanism":
        for module in modules:
            path = str(module.get("path") or "")
            for item in (module.get("hooks") or [])[:6]:
                evidence.append({
                    "path": path,
                    "line_start": int(item.get("line") or 1),
                    "line_end": int(item.get("line") or 1),
                    "excerpt": str(item.get("text") or ""),
                    "kind": "hook",
                })
    elif area == "key_design":
        for module in modules:
            path = str(module.get("path") or "")
            for item in (module.get("design_signals") or [])[:6]:
                evidence.append({
                    "path": path,
                    "line_start": int(item.get("line") or 1),
                    "line_end": int(item.get("line") or 1),
                    "excerpt": str(item.get("text") or ""),
                    "kind": str(item.get("kind") or "design"),
                })
    elif area == "core_modules":
        for module in modules[:8]:
            path = str(module.get("path") or "")
            for symbol in (module.get("symbols") or [])[:4]:
                evidence.append({
                    "path": path,
                    "line_start": int(symbol.get("line_start") or 1),
                    "line_end": int(symbol.get("line_end") or symbol.get("line_start") or 1),
                    "excerpt": str(symbol.get("signature") or ""),
                    "kind": "symbol",
                    "symbol": symbol.get("name"),
                })
    elif area == "stack_architecture":
        for module in modules[:8]:
            path = str(module.get("path") or "")
            for edge in (module.get("calls") or [])[:3]:
                evidence.append({
                    "path": path,
                    "line_start": int(edge.get("from_line") or 1),
                    "line_end": int(edge.get("from_line") or 1),
                    "excerpt": f"{edge.get('from')} -> {edge.get('to')}",
                    "kind": "call",
                })
    if not evidence:
        for claim in claims:
            if claim.get("area") == area and claim.get("evidence"):
                for item in claim["evidence"][:2]:
                    evidence.append({**item, "kind": "readme_claim"})
    return evidence


def _build_findings(
    modules: list[dict[str, Any]],
    call_graph: list[dict[str, Any]],
    claims: list[dict],
    repo: dict,
    files_by_path: dict[str, str],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(area: str, statement: str, why: str, evidence: list[dict], confidence: float = 0.75) -> None:
        statement = _clean(statement)
        if not statement or statement in seen:
            return
        if not evidence:
            return
        seen.add(statement)
        findings.append({
            "finding_id": f"source-finding-{len(findings) + 1}",
            "area": area,
            "statement": statement,
            "why_it_matters": why,
            "evidence": evidence[:4],
            "confidence": confidence,
            "origin": "deterministic_source_analysis",
            "claim_category": "source_implementation",
        })

    for edge in call_graph[:8]:
        _add(
            "core_modules",
            f"调用链：`{edge.get('from')}`（{edge.get('from_path')}:{edge.get('from_line')}）"
            f"调用 `{edge.get('to')}`（{edge.get('to_path')}:{edge.get('to_line')}）",
            "调用链说明控制流实际经过哪些模块与函数，比 README 的功能列表更能验证实现路径",
            [{
                "path": edge.get("from_path"),
                "line_start": edge.get("from_line"),
                "line_end": edge.get("from_line"),
                "excerpt": (
                    (files_by_path.get(str(edge.get("from_path"))) or "").splitlines()[
                        max(0, int(edge.get("from_line") or 1) - 1)
                    ].strip()[:220]
                    if files_by_path.get(str(edge.get("from_path")))
                    and len((files_by_path.get(str(edge.get("from_path"))) or "").splitlines())
                    >= int(edge.get("from_line") or 1) > 0
                    else str(edge.get("from") or "")
                ),
            }],
        )
        if len(findings) >= 8:
            break
    design_by_kind: dict[str, list[dict]] = {}
    for module in modules:
        for item in module.get("design_signals") or []:
            design_by_kind.setdefault(str(item.get("kind") or "design"), []).append({
                "path": module.get("path"),
                "line_start": int(item.get("line") or 1),
                "line_end": int(item.get("line") or 1),
                "excerpt": str(item.get("text") or "")[:220],
            })
    design_labels = {
        "cache": "缓存/过期机制",
        "async_concurrency": "异步/并发控制",
        "storage": "存储/持久化",
        "network_http": "网络请求",
        "security": "安全边界/校验",
        "serialization": "序列化/协议",
    }
    for kind, evidence in design_by_kind.items():
        if not evidence:
            continue
        _add(
            "key_design",
            f"源码中可定位到{design_labels.get(kind, kind)}实现：`{evidence[0]['path']}:{evidence[0]['line_start']}`",
            "设计信号来自实际代码行，可用于判断实现取舍与代价，而不是复述 README",
            evidence,
            0.7,
        )
    tests = [module for module in modules if module.get("is_test") and (module.get("tests") or module.get("benchmarks"))]
    source_modules = [module for module in modules if not module.get("is_test")]
    if tests:
        paths = "、".join(str(module.get("path")) for module in tests[:3])
        test_count = sum(len(module.get("tests") or []) for module in tests)
        benchmark_count = sum(len(module.get("benchmarks") or []) for module in tests)
        _add(
            "performance_tests",
            f"采样到测试/基准文件 {paths}，包含 {test_count} 个测试入口、{benchmark_count} 处性能/基准信号",
            "测试与基准是判断实现是否被验证的依据；有测试不等于覆盖了 README 的全部功能",
            [{
                "path": tests[0].get("path"),
                "line_start": int((tests[0].get("tests") or tests[0].get("benchmarks") or [{}])[0].get("line") or 1),
                "line_end": int((tests[0].get("tests") or tests[0].get("benchmarks") or [{}])[0].get("line") or 1),
                "excerpt": str((tests[0].get("tests") or tests[0].get("benchmarks") or [{}])[0].get("text") or ""),
            }],
            0.8,
        )
    elif source_modules:
        _add(
            "performance_tests",
            "采样源码中存在实现模块，但未采样到测试/基准文件，性能与功能完整性无法由测试验证",
            "缺少测试证据时，文章只能说明实现存在，不能把 README 声称的性能或完整性当成已验证事实",
            [{
                "path": source_modules[0].get("path"),
                "line_start": 1,
                "line_end": 1,
                "excerpt": str(
                    (source_modules[0].get("symbols") or [{}])[0].get("signature")
                    or source_modules[0].get("summary")
                    or ""
                )[:220],
            }],
            0.65,
        )
    unverified = [claim for claim in claims if claim.get("verification_status") == "readme_only"]
    if unverified:
        claim = unverified[0]
        _add(
            "positioning_features",
            f"README 声称「{claim.get('text')}」，但采样源码中未找到对应实现证据",
            "区分 README 宣传与源码实现，避免把项目自述写成已验证功能",
            [{
                "path": "README.md",
                "line_start": int(claim.get("readme_line") or 1),
                "line_end": int(claim.get("readme_line") or 1),
                "excerpt": str(claim.get("text") or "")[:220],
            }],
            0.6,
        )
    hooks = [
        {
            "path": module.get("path"),
            "line_start": int(hook.get("line") or 1),
            "line_end": int(hook.get("line") or 1),
            "excerpt": str(hook.get("text") or ""),
        }
        for module in modules
        for hook in (module.get("hooks") or [])[:2]
    ]
    if hooks:
        _add(
            "extension_mechanism",
            f"源码中存在扩展点候选 `{hooks[0]['path']}:{hooks[0]['line_start']}`：{hooks[0]['excerpt']}",
            "扩展机制需要接口/注册代码支撑，单凭 README 的插件描述不能确认",
            hooks,
            0.7,
        )
    if not findings and modules:
        # 至少保留一条可定位到源码符号的确定性发现；避免研究报告只剩 README 功能罗列
        fallback_module = next(
            (module for module in modules if module.get("symbols")),
            modules[0],
        )
        fallback_symbol = (fallback_module.get("symbols") or [{}])[0]
        fallback_path = str(fallback_module.get("path") or "")
        if fallback_symbol.get("name"):
            statement = (
                f"源码解析在 `{fallback_path}:{fallback_symbol.get('line_start')}` 定位到"
                f" {fallback_symbol.get('kind') or 'symbol'} `{fallback_symbol.get('name')}`，"
                "应以此为入口核对 README 功能声称的实际实现"
            )
            evidence = [{
                "path": fallback_path,
                "line_start": int(fallback_symbol.get("line_start") or 1),
                "line_end": int(fallback_symbol.get("line_end") or fallback_symbol.get("line_start") or 1),
                "excerpt": str(fallback_symbol.get("signature") or fallback_symbol.get("name") or "")[:220],
            }]
        else:
            statement = (
                f"采样源码模块 `{fallback_path}` 可定位到实现文件，但未解析到公开符号；"
                "其实际职责需要更细的源码证据确认"
            )
            evidence = [{
                "path": fallback_path,
                "line_start": 1,
                "line_end": 1,
                "excerpt": str(fallback_module.get("summary") or "")[:220],
            }]
        _add(
            "core_modules",
            statement,
            "把 README 功能主张落到具体源码文件与符号，作为后续研究任务的源码入口",
            evidence,
            0.55,
        )
    if not findings and not modules:
        _add(
            "maturity_limitations",
            "当前未采样到可分析的源码文件，无法形成源码级技术发现",
            "证据不足时必须标注未知，不能用猜测填充",
            [{"path": "README.md", "line_start": 1, "line_end": 1, "excerpt": "未采样到源码文件"}],
            0.3,
        )
    return findings


_AUXILIARY_DIR_RE = re.compile(
    r"(?:^|/)(?:tests?|examples?|samples?|docs?|scripts?|fixtures?|benchmarks?|experimental|experiments)(?:/|$)",
    re.IGNORECASE,
)


def _is_core_source_path(path: str, module: dict[str, Any] | None = None) -> bool:
    """通用判定：位于浅层源码目录、非测试/示例/文档/脚本的模块视为核心实现。"""
    if not path or (module or {}).get("is_test"):
        return False
    return path.count("/") <= 3 and not _AUXILIARY_DIR_RE.search(path)


def select_research_modules(
    modules: list[dict[str, Any]],
    topic_text: str = "",
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """根据文章选题动态选择需要深入研究的源码模块（不要求分析全部模块）。"""
    candidates = [module for module in modules or [] if isinstance(module, dict) and module.get("path")]
    if not candidates:
        return []
    topic_tokens = _tokens(topic_text or "")
    if not topic_tokens:
        # 没有选题信息：优先核心源码目录，再按结构丰富度选少量模块，而不是全仓展开
        ranked = sorted(
            candidates,
            key=lambda item: (
                not _is_core_source_path(str(item.get("path") or ""), item),
                bool(item.get("is_test")),
                -int(item.get("symbol_count") or 0),
                item.get("path") or "",
            ),
        )
        selected = ranked[: max(1, min(limit, 4))]
        return [
            {**module, "selection_score": 0.0, "selection_reason": "未指定选题，选择核心源码中结构最丰富的模块"}
            for module in selected
        ]
    scored: list[tuple[float, str, dict[str, Any], list[str]]] = []
    for module in candidates:
        module_tokens = set(module.get("keywords") or [])
        overlap = topic_tokens & module_tokens
        score = float(len(overlap))
        reasons: list[str] = []
        path = str(module.get("path") or "")
        # 选题关键词直接命中路径/符号/摘要时加分
        path_hits = [token for token in topic_tokens if token in path.lower()]
        symbol_hits = [
            token
            for token in topic_tokens
            if any(token in str(symbol.get("name") or "").lower() for symbol in module.get("symbols") or [])
        ]
        if path_hits:
            score += 3.0
            reasons.append("路径匹配选题：" + "、".join(path_hits[:3]))
        if symbol_hits:
            score += 3.0
            reasons.append("符号匹配选题：" + "、".join(symbol_hits[:3]))
        if overlap:
            reasons.append("模块内容与选题共享关键词：" + "、".join(sorted(overlap)[:4]))
        if _is_core_source_path(path, module):
            score += 1.0
            reasons.append("核心源码目录")
        elif _AUXILIARY_DIR_RE.search(path):
            score -= 0.5
        if module.get("benchmarks"):
            score += 0.8
        if module.get("is_test"):
            score -= 0.3
        if module.get("hooks"):
            score += 0.3
        if score <= 0:
            continue
        scored.append((score, path, module, reasons))
    if not scored:
        # 没有关键词命中时退回结构最丰富的核心模块（有限数量）
        return select_research_modules(candidates, "", limit=limit)
    scored.sort(key=lambda item: (-item[0], -int(item[2].get("symbol_count") or 0), item[1]))
    selected = scored[: max(1, limit)]
    # 避免选题关键词只命中示例/文档目录，导致核心实现完全缺席
    if not any(_is_core_source_path(str(item[2].get("path") or ""), item[2]) for item in selected):
        for entry in scored:
            if _is_core_source_path(str(entry[2].get("path") or ""), entry[2]):
                selected[-1] = entry
                break
    return [
        {
            **module,
            "selection_score": round(score, 2),
            "selection_reason": "；".join(reasons) or "与选题相关",
        }
        for score, _path, module, reasons in selected
    ]


def build_research_tasks(
    modules: list[dict[str, Any]],
    claims: list[dict[str, Any]],
    selected_modules: list[dict[str, Any]],
    *,
    topic_text: str = "",
    areas: list[dict[str, Any]] | None = None,
    task_templates: dict[str, tuple[Any, ...]] | None = None,
    dimension_keys: list[str] | tuple[str, ...] | None = None,
    dimension_limit: int | None = None,
    evidence_per_task: int = 4,
) -> list[dict[str, Any]]:
    """把选题转化为必须先回答的研究任务（按维度，而非文件摘要）。

    `areas/task_templates/dimension_keys` 由文章类型策略注入：project_recommendation/
    tutorial 等文档优先类型使用面向文档与实操的维度，deep_analysis 继续使用默认 7 个
    源码维度。预算在任务生成阶段生效（维度数、候选模块数、证据要求），不是靠事后截断。
    """
    selected_paths = [str(module.get("path")) for module in selected_modules or []]
    module_paths = [str(module.get("path")) for module in modules or []]
    top_claim = ""
    if claims:
        top_claim = str(claims[0].get("text") or "")
    tasks: list[dict[str, Any]] = []
    required_evidence_by_policy = {
        "source": "源码文件路径 + 行号 + 实际代码/配置摘录（README 只能作为待验证声称）",
        "documentation": (
            "README/官方文档/Release/Demo 的可定位原文位置与摘录；"
            "源码只在解释核心卖点确有必要且已采样时补充，README 声称不能写成源码验证"
        ),
        "mixed": (
            "文档原文/Release/Demo 或源码路径+行号；必须标明证据类型，"
            "README 声称不能写成源码验证"
        ),
    }

    def _paths_for(area: str) -> list[str]:
        scored = []
        for module in selected_modules or []:
            path = str(module.get("path") or "")
            text = json.dumps(module, ensure_ascii=False).lower()
            score = 0
            if area == "performance_tests":
                score += 3 if (module.get("benchmarks") or module.get("is_test")) else 0
            elif area == "extension_mechanism":
                score += 3 if module.get("hooks") else 0
            elif area == "key_design":
                score += 2 if module.get("design_signals") else 0
            elif area == "core_modules":
                score += 2 if module.get("symbols") else 0
            elif area == "stack_architecture":
                score += 2 if (module.get("imports") or module.get("calls")) else 0
            if topic_text and any(token in text for token in _tokens(topic_text)):
                score += 1
            if score > 0:
                scored.append((score, path))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [path for _score, path in scored[: max(1, evidence_per_task)]]

    default_templates: dict[str, tuple[str, str]] = {
        "positioning_features": (
            f"README 声称的功能（例如「{top_claim or '核心功能'}」）在所选源码中由哪些文件、函数或接口实现？"
            "哪些声称没有源码证据？",
            "明确哪些功能是源码已验证，哪些只是 README 自述",
        ),
        "stack_architecture": (
            "根据所选模块的导入、入口与调用关系，系统实际的架构分层和关键调用链是什么？",
            "用源码调用关系而非 README 架构图说明架构",
        ),
        "core_modules": (
            f"所选核心模块（{', '.join(selected_paths[:3]) or '见候选模块'}）的"
            "关键函数/类如何实现核心流程？给出调用链与代码证据。",
            "把功能描述落到具体模块实现与控制流",
        ),
        "key_design": (
            "源码中实际采用了哪些关键技术设计（并发、缓存、存储、网络、安全等），其代价或适用边界是什么？",
            "从实现细节提炼设计取舍，而不是复述功能",
        ),
        "performance_tests": (
            "源码或测试中是否存在可核对的性能测量/测试数据？具体数字、测试方法或缺失证据是什么？",
            "没有 Benchmark 时不能把性能声称写成实测结论",
        ),
        "extension_mechanism": (
            "源码是否提供插件、钩子、中间件或注册机制？接口、入口与实现位置在哪里？如果不存在请明确标注未知。",
            "验证 README 的插件/扩展声称是否有实现支撑",
        ),
        "maturity_limitations": (
            "结合仓库元数据、测试覆盖、issue/release 与源码中的限制，项目成熟度和已知限制有哪些可验证结论？",
            "把成熟度判断建立在测试/issue/实现边界上",
        ),
    }
    base_areas = list(areas or RESEARCH_AREAS)
    if dimension_keys:
        by_key = {str(item.get("key")): item for item in base_areas if isinstance(item, dict)}
        selected_areas: list[dict[str, Any]] = []
        for key in dimension_keys:
            key = str(key)
            if key in by_key:
                selected_areas.append(by_key[key])
            elif key in AREA_LABELS or key in (task_templates or {}):
                selected_areas.append({
                    "key": key,
                    "label": AREA_LABELS.get(key, key),
                    "focus": AREA_FOCUS.get(key, ""),
                })
    else:
        selected_areas = base_areas
    if dimension_limit is not None:
        selected_areas = selected_areas[: max(1, int(dimension_limit))]
    for area in selected_areas:
        key = str(area.get("key") or "")
        if not key:
            continue
        template = (task_templates or {}).get(key) or default_templates.get(key)
        if not template:
            continue
        policy = "source"
        if len(template) >= 3:
            question, why, policy = template[0], template[1], str(template[2])
        else:
            question, why = template[0], template[1]
        if policy not in required_evidence_by_policy:
            policy = "source"
        candidate_modules = (
            _paths_for(key) or selected_paths[: max(1, evidence_per_task)]
        ) if policy in ("source", "mixed") else []
        tasks.append({
            "task_id": f"task-{len(tasks) + 1}",
            "area": key,
            "area_label": str(area.get("label") or AREA_LABELS.get(key, key)),
            "question": question,
            "why_it_matters": why,
            "evidence_policy": policy,
            "required_evidence": required_evidence_by_policy[policy],
            "candidate_modules": candidate_modules[: max(1, evidence_per_task)],
            "all_module_candidates": module_paths[: max(4, evidence_per_task * 2)],
            "importance": (
                "high" if policy == "source"
                or key in ("performance_tests", "maturity_limitations", "usage_steps", "setup_prerequisites")
                else "medium"
            ),
            "status": "pending",
        })
    return tasks


def _doc_source_items(
    doc_files: list[Any] | None,
    readme: str = "",
) -> list[tuple[str, str, str]]:
    """归一化 README/文档文件为 (path, evidence_type, content)。"""
    items: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    if str(readme or "").strip():
        items.append(("README.md", "README", str(readme)))
        seen.add("README.md")
    for raw in doc_files or []:
        if isinstance(raw, dict):
            path = str(raw.get("path") or "")
            content = str(raw.get("content") or "")
            category = str(raw.get("category") or "")
        else:
            path = str(getattr(raw, "path", "") or "")
            content = str(getattr(raw, "content", "") or "")
            category = str(getattr(raw, "category", "") or "")
        if not path or not content.strip() or path in seen:
            continue
        lowered = path.lower()
        evidence_type = (
            "README"
            if category == "readme" or lowered.rsplit("/", 1)[-1] in ("readme.md", "readme.rst", "readme")
            else "DOCUMENTATION"
        )
        items.append((path, evidence_type, content))
        seen.add(path)
    return items


def _doc_area_keywords(area: dict[str, Any]) -> tuple[str, ...]:
    key = str(area.get("key") or "")
    focus = str(area.get("focus") or "")
    label = str(area.get("label") or "")
    base = {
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
    }.get(key, ())
    terms = list(base)
    for token in _tokens(f"{label} {focus}"):
        if len(token) >= 2:
            terms.append(token)
    return tuple(dict.fromkeys(terms))


def _doc_area_evidence(
    area: dict[str, Any],
    doc_sources: list[tuple[str, str, str]],
    claims: list[dict],
    limit: int = 4,
) -> list[dict[str, Any]]:
    """从 README/文档中为文档型研究维度定位可核对的原文行。"""
    keywords = _doc_area_keywords(area)
    evidence: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for path, evidence_type, content in doc_sources:
        for line_no, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith(("```", "~~~", "![", "[![")):
                continue
            lowered = stripped.lower()
            if any(keyword and keyword in lowered for keyword in keywords):
                key = (path, line_no)
                if key in seen:
                    continue
                seen.add(key)
                evidence.append({
                    "path": path,
                    "line_start": line_no,
                    "line_end": line_no,
                    "excerpt": stripped[:220],
                    "kind": "readme_claim" if evidence_type == "README" else "documentation",
                    "evidence_type": evidence_type,
                })
                if len(evidence) >= limit:
                    return evidence
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        text = str(claim.get("text") or "")
        if not text:
            continue
        lowered = text.lower()
        if keywords and not any(keyword and keyword in lowered for keyword in keywords):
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
        if len(evidence) >= limit:
            break
    return evidence


def _documentation_area_entry(
    area: dict[str, Any],
    modules: list[dict[str, Any]],
    claims: list[dict],
    repo: dict,
    doc_sources: list[tuple[str, str, str]],
    call_graph: list[dict[str, Any]],
    design_signals: list[dict[str, Any]],
) -> dict[str, Any]:
    key = str(area.get("key") or "")
    doc_evidence = _doc_area_evidence(area, doc_sources, claims)
    if key in ("adoption_usage", "setup_prerequisites", "usage_steps", "troubleshooting_examples"):
        status = "readme_only" if (doc_evidence or claims) else "unknown"
        summary = (
            f"README/文档中定位到 {len(doc_evidence)} 条相关说明；"
            f"这是文档自述，未经源码/实测验证（状态：{status}）"
            if status != "unknown"
            else f"{area.get('label') or key}：文档中没有足够证据（状态：unknown）"
        )
        unknowns = [] if status != "unknown" else [f"{area.get('label') or key}：README/文档中没有足够证据"]
        return {
            "key": key,
            "label": str(area.get("label") or AREA_LABELS.get(key, key)),
            "focus": str(area.get("focus") or AREA_FOCUS.get(key, "")),
            "status": status,
            "summary": summary,
            "evidence": doc_evidence[:8],
            "unknowns": unknowns,
        }
    status = _area_status(key, modules, claims, repo, [item[0] for item in doc_sources])
    if status == "unknown" and (doc_evidence or claims):
        status = "readme_only"
    files_for_area = {path: content for path, _etype, content in doc_sources}
    files_for_area.update({str(module.get("path") or ""): "" for module in modules})
    evidence = _area_evidence(key, modules, claims, files_for_area)
    if not evidence and doc_evidence:
        evidence = doc_evidence
    unknowns: list[str] = []
    if status == "unknown":
        unknowns.append(f"{area.get('label') or key}：采样源码中没有足够证据")
    if key == "performance_tests" and not any(module.get("benchmarks") for module in modules):
        unknowns.append(
            "性能与测试：未发现可核对的 Benchmark/性能测量代码，不得把 README 性能数字写成实测结论"
        )
    if key == "extension_mechanism" and not any(module.get("hooks") for module in modules):
        unknowns.append("插件与扩展：未发现插件/钩子/中间件实现证据，README 的扩展能力声称需保持待验证")
    if key == "maturity_limitations":
        limitations = [
            claim["text"] for claim in claims
            if claim.get("area") == "maturity_limitations"
            or any(marker in claim.get("text", "").lower() for marker in _LIMITATION_MARKERS)
        ]
        if limitations:
            unknowns.append("已知限制（README 自述，需与源码/issue 交叉核验）：" + "；".join(limitations[:3]))
        roadmap = [
            claim["text"] for claim in claims
            if any(marker in claim.get("text", "").lower() for marker in _ROADMAP_MARKERS)
        ]
        if roadmap:
            unknowns.append("路线图/计划内容不得写成已实现：" + "；".join(roadmap[:3]))
    return {
        "key": key,
        "label": str(area.get("label") or AREA_LABELS.get(key, key)),
        "focus": str(area.get("focus") or AREA_FOCUS.get(key, "")),
        "status": status,
        "summary": _area_summary(key, status, modules, claims, repo, call_graph, design_signals, evidence),
        "evidence": evidence[:8],
        "unknowns": unknowns,
    }


def build_repository_research(
    repo: dict | None = None,
    readme: str = "",
    sampled: list[Any] | None = None,
    sections: list[dict] | None = None,
    releases: list[dict] | None = None,
    commits: list[dict] | None = None,
    issues: list[dict] | None = None,
    *,
    doc_files: list[Any] | None = None,
    tree_stats: dict | None = None,
    topic_text: str = "",
    areas: list[dict[str, Any]] | None = None,
    task_templates: dict[str, tuple[Any, ...]] | None = None,
    dimension_keys: list[str] | tuple[str, ...] | None = None,
    dimension_limit: int | None = None,
    evidence_per_task: int = 4,
    module_limit: int | None = None,
    article_type: str = "",
) -> dict[str, Any]:
    """从仓库采样源码构建确定性研究报告（默认 7 维；可按文章类型策略替换研究任务与预算）。"""
    repo = dict(repo or {})
    strategy = strategy_for_article_type(article_type) if article_type else None
    if strategy is not None and not areas and not dimension_keys:
        policy = repository_research_inputs(strategy.article_type)
        areas = policy["areas"]
        task_templates = {**policy["task_templates"], **(task_templates or {})}
        dimension_keys = policy["dimension_keys"]
    effective_module_limit = (
        module_limit
        if module_limit is not None
        else (strategy.module_budget if strategy is not None else 5)
    )
    if releases is not None:
        repo["releases"] = list(releases)
    if commits is not None:
        repo["commits"] = list(commits)
    if issues is not None:
        repo["issues"] = list(issues)
    modules = _extract_modules(list(sampled or []))
    files_by_path = {
        str(_field(raw, "path", "")): str(_field(raw, "content", "") or "")
        for raw in (sampled or []) if str(_field(raw, "path", ""))
    }
    claims = _extract_readme_claims(readme, sections)
    for claim in claims:
        claim.update(_match_claim_evidence(claim, modules, files_by_path))
    call_graph = _extract_call_graph(modules)
    design_signals = _extract_design_signals(modules)
    selected_modules = select_research_modules(
        modules, topic_text, limit=max(1, int(effective_module_limit or 5))
    )

    requested_areas = list(areas) if areas else list(RESEARCH_AREAS)
    if dimension_keys:
        by_key = {str(item.get("key")): item for item in requested_areas if isinstance(item, dict)}
        ordered: list[dict[str, Any]] = []
        for key in dimension_keys:
            key = str(key)
            if key in by_key:
                ordered.append(by_key[key])
            elif key in AREA_LABELS or key in (task_templates or {}):
                ordered.append({
                    "key": key,
                    "label": AREA_LABELS.get(key, key),
                    "focus": AREA_FOCUS.get(key, ""),
                })
        requested_areas = ordered
    if dimension_limit is not None:
        requested_areas = requested_areas[: max(1, int(dimension_limit))]

    tasks = build_research_tasks(
        modules,
        claims,
        selected_modules,
        topic_text=topic_text,
        areas=requested_areas,
        task_templates=task_templates,
        dimension_keys=dimension_keys,
        dimension_limit=dimension_limit,
        evidence_per_task=evidence_per_task,
    )
    findings = _build_findings(modules, call_graph, claims, repo, files_by_path)

    doc_sources = _doc_source_items(doc_files, readme)
    area_entries: list[dict[str, Any]] = []
    for area in requested_areas:
        key = str(area.get("key") or "")
        if not key:
            continue
        area_entries.append(
            _documentation_area_entry(
                area, modules, claims, repo, doc_sources, call_graph, design_signals
            )
        )

    evidence_entries: list[dict[str, Any]] = []
    seen_evidence: set[tuple[str, int, int, str]] = set()
    for module in modules:
        path = str(module.get("path") or "")
        content = files_by_path.get(path, "")
        lines = content.splitlines()
        for symbol in (module.get("symbols") or [])[:12]:
            start = int(symbol.get("line_start") or 1)
            end = int(symbol.get("line_end") or start)
            excerpt = "\n".join(lines[start - 1 : min(end, start + 8)]).strip()[:500]
            key = (path, start, end, symbol.get("name") or "")
            if key in seen_evidence:
                continue
            seen_evidence.add(key)
            evidence_entries.append({
                "evidence_id": f"src-{path}-{start}-{symbol.get('name')}",
                "path": path,
                "kind": "file",
                "evidence_type": "SOURCE_CODE",
                "category": "source",
                "line_start": start,
                "line_end": end,
                "location": f"{path}:{start}-{end}",
                "excerpt": excerpt,
                "claim_summary": f"{symbol.get('kind', 'symbol')} {symbol.get('name')} 实现",
                "relevance": 0.86 if symbol.get("kind") == "function" else 0.8,
                "symbol": symbol.get("name"),
            })
        for key_prefix, items in (("route", module.get("routes") or []), ("hook", module.get("hooks") or []),
                                  ("test", module.get("tests") or []), ("bench", module.get("benchmarks") or [])):
            for item in items[:6]:
                line_no = int(item.get("line") or 1)
                excerpt = str(
                    lines[line_no - 1] if 0 < line_no <= len(lines) else item.get("text") or ""
                ).strip()[:300]
                key = (path, line_no, line_no, key_prefix)
                if key in seen_evidence:
                    continue
                seen_evidence.add(key)
                label = {
                    "test": "测试",
                    "hook": "扩展点",
                    "route": "入口",
                    "bench": "性能/基准信号",
                }.get(key_prefix, "源码观察")
                evidence_entries.append({
                    "evidence_id": f"src-{path}-{line_no}-{key_prefix}",
                    "path": path,
                    "kind": "file",
                    "evidence_type": "SOURCE_CODE",
                    "category": "source" if key_prefix != "test" else "test",
                    "line_start": line_no,
                    "line_end": line_no,
                    "location": f"{path}:{line_no}",
                    "excerpt": excerpt,
                    "claim_summary": f"{label}：{item.get('text') or ''}"[:160],
                    "relevance": 0.84 if key_prefix != "test" else 0.78,
                })

    return {
        "topic": topic_text,
        "areas": area_entries,
        "modules": modules,
        "selected_modules": [str(module.get("path")) for module in selected_modules],
        "selected_module_details": [
            {
                "path": module.get("path"),
                "selection_score": module.get("selection_score"),
                "selection_reason": module.get("selection_reason"),
            }
            for module in selected_modules
        ],
        "call_graph": call_graph,
        "design_signals": design_signals,
        "readme_claims": claims,
        "findings": findings,
        "tasks": tasks,
        "coverage": {
            "sampled_source_files": len(modules),
            "research_selected_modules": len(selected_modules),
            "research_dimension_count": len(requested_areas),
            "analyzed_symbols": sum(len(module.get("symbols") or []) for module in modules),
            "call_edges": len(call_graph),
            "test_files": sum(1 for module in modules if module.get("is_test")),
            "benchmark_signals": sum(len(module.get("benchmarks") or []) for module in modules),
            "readme_claims": len(claims),
            "readme_claims_unverified": sum(1 for claim in claims if claim.get("verification_status") == "readme_only"),
            "areas_with_source_evidence": sum(1 for area in area_entries if area["status"] == "source_supported"),
            "areas_unknown": sum(1 for area in area_entries if area["status"] == "unknown"),
        },
        "evidence_entries": evidence_entries,
        "article_type": strategy.article_type if strategy is not None else "",
        "research_strategy": (
            {
                "mode": strategy.mode,
                "depth": strategy.depth,
                "module_budget": strategy.module_budget,
                "selected_modules": len(selected_modules),
            }
            if strategy is not None
            else {}
        ),
        "gaps": [
            {
                "kind": (
                    "unanswered_question"
                    if area["status"] == "unknown"
                    else "official_only"
                    if area["status"] in ("readme_only", "partial_source_evidence")
                    else "unverified_implementation"
                ),
                "area": area["key"],
                "question": area.get("summary") or area.get("label") or area["key"],
                "reason": "；".join(area.get("unknowns") or []) or "当前仓库采样证据不足",
                "severity": "warning",
                "should_not_publish": area["status"] == "unknown" or bool(area.get("unknowns")),
            }
            for area in area_entries
            if area["status"] != "source_supported"
        ],
        "notes": [
            "研究任务必须由证据回答；README 声称与源码实现分开标注。",
            "未在采样源码中找到证据的结论一律标记 unknown，不得编造实现细节。",
            "文档优先类型以 README/官方文档/Release/Demo 为主，源码只解释核心卖点所需的实现细节。",
        ],
        "claims": {
            claim["claim_id"]: {
                "verification_status": claim.get("verification_status"),
                "note": claim.get("note"),
            }
            for claim in claims
        },
    }


def _area_summary(
    area: str,
    status: str,
    modules: list[dict],
    claims: list[dict],
    repo: dict,
    call_graph: list[dict],
    design_signals: list[dict],
    evidence: list[dict],
) -> str:
    if area == "positioning_features":
        verified = [c for c in claims if c.get("verification_status") in ("source_verified", "test_verified")]
        unverified = [c for c in claims if c.get("verification_status") == "readme_only"]
        return (
            f"README 声称 {len(claims)} 条；源码/测试可核对 {len(verified)} 条，"
            f"仅 README 自述 {len(unverified)} 条（状态：{status}）"
        )
    if area == "stack_architecture":
        return (
            f"采样源码模块 {len(modules)} 个，本地/跨文件调用边 {len(call_graph)} 条；"
            f"主语言 {repo.get('language') or '未知'}（状态：{status}）"
        )
    if area == "core_modules":
        symbols = sum(len(module.get("symbols") or []) for module in modules)
        return f"采样源码模块 {len(modules)} 个，解析符号 {symbols} 个，可定位实现 {len(evidence)} 条（状态：{status}）"
    if area == "key_design":
        kinds = sorted({str(item.get("kind") or "") for item in design_signals if item.get("kind")})
        return f"识别设计信号 {len(design_signals)} 条，类型：{', '.join(kinds) or '无'}（状态：{status}）"
    if area == "performance_tests":
        tests = sum(len(module.get("tests") or []) for module in modules)
        benches = sum(len(module.get("benchmarks") or []) for module in modules)
        return f"测试入口 {tests} 个，性能/基准信号 {benches} 处（状态：{status}）"
    if area == "extension_mechanism":
        hooks = sum(len(module.get("hooks") or []) for module in modules)
        return f"扩展点候选 {hooks} 处（状态：{status}）"
    if area == "maturity_limitations":
        return (
            f"仓库元数据/issue/测试证据可用；发布 {len(repo.get('releases') or [])} 条"
            f"（状态：{status}）"
        )
    return f"（状态：{status}）"
