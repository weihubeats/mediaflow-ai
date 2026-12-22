"""源码符号单元提取与预算内选择。

替代「截取文件头部」：
- 识别函数/类/结构体/trait/impl/接口等完整符号单元（覆盖 Python/Rust/TS/JS/Go/Java 等）；
- 每个单元带真实行号、签名、调用名、重要度与用途（entry/core/key_function/test/benchmark/imports）；
- 按预算优先保留完整符号（绝不在函数中间截断）；类过大时退而保留其内部关键方法；
- 返回明确的截断策略（none / symbol_selection / head_truncate）、保留/省略字符数与调用线索。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_DEF_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Python
    ("class", re.compile(r"^\s*class\s+([A-Za-z_]\w*)\b")),
    ("function", re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(")),
    # Rust / Go / Java / C-family
    ("class", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|union)\s+([A-Za-z_]\w*)")),
    ("class", re.compile(r"^\s*(?:pub\s+)?impl(?:\s*<[^>]*>)?\s+(?:[A-Za-z_][\w:<>]*\s+for\s+)?([A-Za-z_][\w:]*)")),
    ("class", re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?(?:class|interface)\s+([A-Za-z_$][\w$]*)")),
    ("class", re.compile(
        r"^\s*(?:public\s+|private\s+|protected\s+)?(?:data\s+|sealed\s+|open\s+)?"
        r"(?:class|interface|enum|record|object)\s+([A-Za-z_]\w*)"
    )),
    ("function", re.compile(
        r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?(?:const\s+)?fn\s+"
        r"([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\("
    )),
    ("function", re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\(")),
    ("function", re.compile(
        r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?"
        r"(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"
    )),
    ("function", re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\(")),
    ("function", re.compile(
        r"^\s*(?:(?:public|private|protected|static|final|synchronized)\s+)*"
        r"(?:[\w<>\[\], ?]+)\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*\{"
    )),
)
_ENTRY_NAMES = {
    "main", "run", "start", "bootstrap", "setup", "create_app", "build_app", "new",
    "init", "handle", "handler", "dispatch", "execute", "serve", "cli", "entry",
    "register", "configure", "middleware", "default", "lib", "app", "open",
}
_CORE_HINTS = (
    "engine", "service", "core", "pipeline", "worker", "client", "provider",
    "repository", "manager", "analyzer", "builder", "router", "server", "store",
    "cache", "queue", "scheduler", "handler", "parser", "render", "index", "search",
    "editor", "workspace", "indexer", "agent", "lsp", "plugin", "terminal", "debug",
    "git", "vcs", "project", "config", "session", "protocol", "runtime",
)
_CALL_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\s*\(")
_IMPORT_RE = re.compile(
    r"^\s*(?:import\s|from\s+\S+\s+import\s|use\s|pub\s+use\s|const\s+\w+\s*=\s*require\(|"
    r"require\s*\(|#include\s|package\s+\w+)"
)
_CONTROL_WORDS = {
    "if", "for", "while", "switch", "catch", "return", "function", "def", "class",
    "new", "else", "elif", "try", "with", "match", "case", "throw", "sizeof", "typeof",
    "await", "async", "yield", "assert", "print", "println", "Some", "Ok", "Err", "None",
    "Self", "self", "super", "this", "fn", "let", "const", "var",
}
_TEST_NAME_RE = re.compile(r"^(test_|should_|it_)|_tests?$|Tests?$", re.IGNORECASE)
_BENCH_NAME_RE = re.compile(r"(bench|benchmark|perf|latency|throughput)", re.IGNORECASE)


@dataclass
class SymbolSlice:
    name: str
    kind: str                  # class | function | unit
    line_start: int
    line_end: int
    text: str
    signature: str = ""
    calls: list[str] = field(default_factory=list)
    importance: float = 0.0
    reason: str = "key_function"
    role: str = "key_function"

    def to_dict(self, *, include_text: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "kind": self.kind,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "signature": self.signature,
            "calls": self.calls,
            "importance": round(self.importance, 3),
            "reason": self.reason,
            "role": self.role,
            "chars": len(self.text),
        }
        if include_text:
            data["text"] = self.text
        return data


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _is_python(path: str) -> bool:
    return str(path or "").lower().endswith((".py", ".pyi"))


def _symbol_end(lines: list[str], start: int, *, python: bool) -> int:
    """返回符号定义的结束行号（0-based 排他边界）。"""
    if start >= len(lines):
        return start + 1
    if python:
        base_indent = _indent(lines[start])
        for idx in range(start + 1, min(len(lines), start + 260)):
            line = lines[idx]
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "//", "/*", "*")):
                continue
            if _indent(line) <= base_indent:
                return idx
        return min(len(lines), start + 200)
    depth = 0
    seen_brace = False
    for idx in range(start, min(len(lines), start + 320)):
        line = lines[idx]
        code = line.split("//", 1)[0].split("#", 1)[0]
        code = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "", code)
        depth += code.count("{") - code.count("}")
        if "{" in code:
            seen_brace = True
        if not seen_brace and idx > start and code.rstrip().endswith(";"):
            return idx + 1
        if seen_brace and depth <= 0 and idx > start:
            return idx + 1
    return min(len(lines), start + 200)


def _role_and_importance(
    name: str, kind: str, calls: list[str], signature: str, file_role: str, line_count: int
) -> tuple[float, str, str]:
    low = name.lower()
    score = 1.0
    reason = "key_function"
    role = "key_function"
    if kind == "class":
        score = 2.2
        reason = "core_class"
        role = "core_class"
        if any(h in low for h in _CORE_HINTS):
            score += 1.3
    if _TEST_NAME_RE.search(name):
        score += 1.6
        reason = "test"
        role = "test"
    if _BENCH_NAME_RE.search(name):
        score += 1.8
        reason = "benchmark"
        role = "benchmark"
    if low in _ENTRY_NAMES or low.startswith(("handle_", "create_", "execute_", "run_", "build_")):
        score += 2.2
        reason = "entry"
        role = "entry"
    if any(h in low for h in _CORE_HINTS):
        score += 1.1
    if file_role == "entry":
        score += 0.8
    if file_role == "core_module":
        score += 0.5
    if name in calls:
        score += 0.3
    if len(signature) > 0 and any(k in signature.lower() for k in ("pub ", "export ", "public ")):
        score += 0.3
    # 极大的单元（超过 1200 行）降低优先级，避免挤占其他关键符号
    if line_count > 400:
        score -= 0.6
    return score, reason, role


def _extract_slices(content: str, path: str, file_role: str = "general") -> list[SymbolSlice]:
    lines = (content or "").splitlines()
    found: list[tuple[int, str, str]] = []
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "//", "/*", "*", "<!--")):
            continue
        for kind, pattern in _DEF_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            name = str(match.group(1) or "").strip()
            if not name or name.lower() in _CONTROL_WORDS:
                continue
            # 避免把注释/字符串中的伪定义当符号
            if stripped.startswith(('"', "'", "`")):
                continue
            found.append((idx, name, kind))
            break

    python = _is_python(path)
    slices: list[SymbolSlice] = []
    for pos, (start, name, kind) in enumerate(found):
        end = _symbol_end(lines, start, python=python)
        end = max(start + 1, end)
        if pos + 1 < len(found):
            nxt = found[pos + 1][0]
            if nxt < end and _indent(lines[nxt]) <= _indent(lines[start]):
                end = nxt
        body = "\n".join(lines[start:end])
        calls: list[str] = []
        for call in _CALL_RE.findall(body):
            if call in _CONTROL_WORDS or call == name or call in calls:
                continue
            calls.append(call)
        signature = re.sub(r"\s+", " ", lines[start]).strip()[:220]
        score, reason, role = _role_and_importance(
            name, kind, calls, signature, file_role, end - start
        )
        slices.append(
            SymbolSlice(
                name=name,
                kind=kind,
                line_start=start + 1,
                line_end=max(start + 1, end),
                text=body,
                signature=signature,
                calls=calls[:12],
                importance=score,
                reason=reason,
                role=role,
            )
        )
    return slices


def _imports_slice(content: str) -> SymbolSlice | None:
    lines = (content or "").splitlines()
    picked: list[tuple[int, str]] = []
    for idx, line in enumerate(lines[:80]):
        if _IMPORT_RE.match(line):
            picked.append((idx + 1, line))
            if len(picked) >= 25:
                break
    if not picked:
        return None
    start, end = picked[0][0], picked[-1][0]
    return SymbolSlice(
        name="<imports>",
        kind="imports",
        line_start=start,
        line_end=end,
        text="\n".join(line for _, line in picked),
        signature="imports / dependencies",
        importance=1.2,
        reason="imports",
        role="config_dependency",
    )


def slice_source(
    content: str,
    path: str,
    *,
    max_chars: int = 12000,
    file_role: str = "general",
) -> dict[str, Any]:
    text = content or ""
    line_count = text.count("\n") + 1 if text else 0
    if not text.strip():
        return {
            "text": "",
            "symbols": [],
            "call_edges": [],
            "original_chars": 0,
            "kept_chars": 0,
            "omitted_chars": 0,
            "covered_chars": 0,
            "truncation_strategy": "none",
            "identified_symbols": 0,
            "selected_symbols": 0,
            "coverage": 0.0,
            "line_count": 0,
        }
    budget = max(1, int(max_chars or 0))
    slices = _extract_slices(text, path, file_role)

    # 原文在预算内：完整保留，不切片；符号元数据保留供证据引擎按行号提取
    if len(text) <= budget:
        kept_symbols = sorted(slices, key=lambda s: (-s.importance, s.line_start))[:60]
        call_edges = _call_edges(kept_symbols)
        return {
            "text": text,
            "symbols": [s.to_dict(include_text=False) for s in kept_symbols],
            "call_edges": call_edges,
            "original_chars": len(text),
            "kept_chars": len(text),
            "omitted_chars": 0,
            "covered_chars": len(text),
            "truncation_strategy": "none",
            "identified_symbols": len(slices),
            "selected_symbols": len(kept_symbols),
            "coverage": round(len(kept_symbols) / max(1, len(slices)), 3),
            "line_count": line_count,
        }

    imports = _imports_slice(text)
    # 构建父子层级：被其他符号范围完全包含的符号视为 nested
    ordered = sorted(slices, key=lambda s: (s.line_start, -s.line_end))
    parent_of: dict[int, int] = {}
    stack: list[int] = []
    for idx, sl in enumerate(ordered):
        while stack and ordered[stack[-1]].line_end < sl.line_start:
            stack.pop()
        if stack:
            parent = stack[-1]
            if ordered[parent].line_start <= sl.line_start and sl.line_end <= ordered[parent].line_end:
                parent_of[idx] = parent
        stack.append(idx)
    top_indices = [i for i in range(len(ordered)) if i not in parent_of]
    children: dict[int, list[int]] = {}
    for child, parent in parent_of.items():
        children.setdefault(parent, []).append(child)

    chosen: list[SymbolSlice] = []
    selected_ids: set[int] = set()
    chosen_text_chars = 0
    header_reserved = 64

    def cost(sl: SymbolSlice) -> int:
        return len(sl.text) + header_reserved

    remaining = budget
    if imports is not None and cost(imports) <= remaining * 0.35:
        chosen.append(imports)
        chosen_text_chars += len(imports.text)
        remaining -= cost(imports)

    def try_add(idx: int) -> bool:
        nonlocal remaining, chosen_text_chars
        sl = ordered[idx]
        if idx in selected_ids:
            return False
        if cost(sl) > remaining:
            return False
        # 不选择与已选范围重叠（除被已选外层完全包含的情况）
        for picked in chosen:
            if picked is imports:
                continue
            if not (sl.line_end < picked.line_start or sl.line_start > picked.line_end):
                return False
        chosen.append(sl)
        selected_ids.add(idx)
        chosen_text_chars += len(sl.text)
        remaining -= cost(sl)
        return True

    # 顶层优先（按重要度）
    for idx in sorted(top_indices, key=lambda i: (-ordered[i].importance, ordered[i].line_start)):
        if try_add(idx):
            continue
        # 外层类/impl 太大放不下：尝试其内部方法/函数
        for child in sorted(
            children.get(idx, []), key=lambda i: (-ordered[i].importance, ordered[i].line_start)
        ):
            if try_add(child):
                continue

    if not [s for s in chosen if s is not imports]:
        # 一个完整符号都放不下：诚实回退头部截断，并明确记录策略
        kept_text = text[:budget]
        return {
            "text": kept_text,
            "symbols": [],
            "call_edges": [],
            "original_chars": len(text),
            "kept_chars": len(kept_text),
            "omitted_chars": max(0, len(text) - len(kept_text)),
            "covered_chars": len(kept_text),
            "truncation_strategy": "head_truncate",
            "identified_symbols": len(slices),
            "selected_symbols": 0,
            "coverage": 0.0,
            "line_count": line_count,
        }

    # 按原始行号顺序输出，保持代码可读性
    chosen.sort(key=lambda s: (s.line_start, s.line_end))
    blocks: list[str] = []
    used = 0
    selected: list[SymbolSlice] = []
    for sl in chosen:
        header = f"␟ {sl.kind} {sl.name} · L{sl.line_start}-{sl.line_end} · {sl.reason}"
        block = f"{header}\n{sl.text}"
        if used + len(block) + (1 if blocks else 0) > budget:
            continue
        blocks.append(block)
        used += len(block) + (1 if len(blocks) > 1 else 0)
        selected.append(sl)
    out = "\n".join(blocks)[:budget]
    selected_call_edges = _call_edges(selected)
    covered = sum(len(sl.text) for sl in selected)
    return {
        "text": out,
        "symbols": [
            sl.to_dict(include_text=True)
            for sl in sorted(selected, key=lambda s: (-s.importance, s.line_start))
            if sl.name != "<imports>"
        ],
        "call_edges": selected_call_edges,
        "original_chars": len(text),
        "kept_chars": len(out),
        "omitted_chars": max(0, len(text) - covered),
        "covered_chars": covered,
        "truncation_strategy": "symbol_selection",
        "identified_symbols": len(slices),
        "selected_symbols": len([s for s in selected if s.name != "<imports>"]),
        "coverage": round(len(selected) / max(1, len(slices)), 3),
        "line_count": line_count,
    }


def _call_edges(symbols: list[SymbolSlice]) -> list[dict[str, Any]]:
    names = {s.name for s in symbols}
    edges: list[dict[str, Any]] = []
    for sl in symbols:
        for callee in sl.calls:
            if callee in names and callee != sl.name:
                edges.append({
                    "caller": sl.name,
                    "callee": callee,
                    "caller_line": sl.line_start,
                    "callee_line": next(
                        (c.line_start for c in symbols if c.name == callee), 0
                    ),
                })
    return edges[:60]


def extract_symbol_metadata(content: str, path: str) -> list[dict[str, Any]]:
    """仅提取符号清单（不截断正文），供配置/结构分析使用。"""
    return [
        sl.to_dict(include_text=False)
        for sl in sorted(
            _extract_slices(content or "", path), key=lambda s: (-s.importance, s.line_start)
        )[:40]
    ]
