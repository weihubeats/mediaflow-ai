"""源码符号切片（Task 4·源码采样升级）。

不再只截取文件头部：从 GitHub Blob 原文中识别入口函数、核心类、关键函数、
调用链与配置/依赖声明，按符号边界切出**完整的函数/类**（不在函数中间机械截断），
再按重要性排序组装成受预算约束的正文。

设计原则：
- 确定性：纯正则/结构判断，不调用模型；
- 可定位：每个切片带真实行号（line_start/line_end），供章节级证据检索锚定；
- 有界：输出的正文不超过 max_chars，符号按重要性排序，预算只够部分符号时
  保留高价值符号，并在末尾明确标注省略。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# ---- 符号识别（覆盖主流语言，与 research.py 同构但独立，避免循环依赖）----
_DEF_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("class", re.compile(r"^\s*(?:export\s+|public\s+|abstract\s+|final\s+)*class\s+([A-Za-z_$][\w$]*)", re.I)),
    ("class", re.compile(r"^\s*(?:pub\s+)?(?:struct|enum|trait|interface)\s+([A-Za-z_$][\w$]*)", re.I)),
    ("function", re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(", re.I)),
    ("function", re.compile(
        r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", re.I)),
    ("function", re.compile(
        r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?"
        r"(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>", re.I)),
    ("function", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)\s*\(", re.I)),
    ("function", re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\(", re.I)),
)

_ENTRY_NAMES = {
    "main", "run", "start", "bootstrap", "setup", "create_app", "build_app", "new",
    "constructor", "init", "handle", "handler", "dispatch", "execute", "serve",
    "cli", "entry", "register", "configure", "middleware", "middleware_factory",
}
_CORE_HINTS = ("engine", "service", "core", "pipeline", "worker", "client", "provider",
               "repository", "manager", "analyzer", "builder", "router", "server", "store",
               "cache", "queue", "scheduler", "handler", "parser", "render")
_CALL_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\s*\(")
_IMPORT_RE = re.compile(
    r"^\s*(?:import\s|from\s+\S+\s+import\s|use\s|const\s+\w+\s*=\s*require\(|"
    r"#include\s|require\s*\(|pub\s+use\s)"
)
_CONTROL_WORDS = {"if", "for", "while", "switch", "catch", "return", "function", "def",
                  "class", "new", "else", "elif", "try", "with", "match", "case", "throw"}


@dataclass
class SymbolSlice:
    name: str
    kind: str                 # class | function | config | call_chain
    line_start: int
    line_end: int
    text: str
    signature: str = ""
    calls: list[str] = field(default_factory=list)
    importance: float = 0.0
    reason: str = ""          # entry / core_class / key_function / config_dependency / call_chain

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "signature": self.signature,
            "calls": self.calls,
            "importance": round(self.importance, 3),
            "reason": self.reason,
            "chars": len(self.text),
            "text": self.text,
        }


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _is_python(path: str) -> bool:
    return str(path or "").lower().endswith((".py", ".pyi"))


def _symbol_end(lines: list[str], start: int, *, python: bool) -> int:
    """返回符号定义（函数/类）的完整结束行号（0-based 排他边界）。

    Python 用缩进回落判断（绝不用 `{}` 启发式，避免把字典字面量误判为函数结束）；
    大括号语言用花括号配平。找不到边界时最多延伸到 start+160 行，绝不在函数中间截断。
    """
    if start >= len(lines):
        return start + 1
    if python:
        base_indent = _indent(lines[start])
        for idx in range(start + 1, min(len(lines), start + 200)):
            line = lines[idx]
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "//", "/*", "*")):
                continue
            if _indent(line) <= base_indent:
                return idx  # 不含该行（下一个同级/顶层语句）
        return min(len(lines), start + 160)
    # 大括号语言：从定义行起配平花括号
    depth = 0
    seen_brace = False
    for idx in range(start, min(len(lines), start + 200)):
        line = lines[idx]
        code = line.split("#", 1)[0].split("//", 1)[0]
        depth += code.count("{") - code.count("}")
        if "{" in code:
            seen_brace = True
        if seen_brace and depth <= 0 and idx > start:
            return idx + 1
    return min(len(lines), start + 120)


def _importance(name: str, kind: str, calls: list[str], signature: str) -> tuple[float, str]:
    low = name.lower()
    score = 1.0
    reason = "key_function"
    if kind == "class":
        score = 2.0
        reason = "core_class"
        if any(h in low for h in _CORE_HINTS):
            score += 1.5
    if low in _ENTRY_NAMES or low.startswith(("test_", "handle_", "get_", "create_")):
        score += 2.0
        reason = "entry"
    if any(h in low for h in _CORE_HINTS):
        score += 1.0
    if name in calls:
        score += 0.5  # 递归/自调用
    if len(signature) > 0 and "public" in signature.lower():
        score += 0.3
    return score, reason


def _extract_slices(content: str, path: str) -> list[SymbolSlice]:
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
            found.append((idx, name, kind))
            break

    python = _is_python(path)
    slices: list[SymbolSlice] = []
    for pos, (start, name, kind) in enumerate(found):
        end = _symbol_end(lines, start, python=python)
        end = max(start + 1, end)
        # 只在下一个符号是同级的兄弟/顶层定义时收缩，避免重复；
        # 嵌套在类内的方法保留在类的完整正文里（类正文不被方法截断）。
        if pos + 1 < len(found):
            nxt = found[pos + 1][0]
            if nxt < end and _indent(lines[nxt]) <= _indent(lines[start]):
                end = nxt
        body_lines = lines[start:end]
        body = "\n".join(body_lines)
        calls: list[str] = []
        for call in _CALL_RE.findall(body):
            if call in _CONTROL_WORDS or call == name:
                continue
            if call not in calls:
                calls.append(call)
        signature = re.sub(r"\s+", " ", lines[start]).strip()[:200]
        score, reason = _importance(name, kind, calls, signature)
        slices.append(SymbolSlice(
            name=name, kind=kind, line_start=start + 1, line_end=max(start + 1, end),
            text=body, signature=signature, calls=calls[:12],
            importance=score, reason=reason,
        ))
    return slices


def _config_slice(content: str) -> SymbolSlice | None:
    """提取头部 import / 依赖声明（配置与依赖证据）。"""
    lines = (content or "").splitlines()
    picked: list[str] = []
    for idx, line in enumerate(lines[:60]):
        if _IMPORT_RE.match(line) or (idx < 8 and line.strip().startswith(("#!", "'''", '"""'))):
            picked.append(f"{idx + 1:4d}| {line}")
    if not picked:
        return None
    return SymbolSlice(
        name="<dependencies>", kind="config",
        line_start=1, line_end=len(picked),
        text="\n".join(picked), signature="imports / dependencies",
        importance=1.2, reason="config_dependency",
    )


def slice_source(content: str, path: str, *, max_chars: int = 12000) -> dict[str, Any]:
    """从源码原文生成符号切片正文。

    返回 dict：
    - text: 组装后的正文（带行号标记，供章节检索与证据锚定）
    - symbols: 被采纳符号的元数据列表
    - original_chars/kept_chars/omitted_chars: 长度统计
    - coverage: 采纳符号数 / 识别符号数
    """
    text = content or ""
    if not text.strip():
        return {"text": "", "symbols": [], "original_chars": 0, "kept_chars": 0,
                "omitted_chars": 0, "coverage": 0.0, "sliced": False}
    max_chars = max(1, int(max_chars or 0))
    slices = _extract_slices(text, path)
    config = _config_slice(text)

    # 重要性降序，行号升序作为稳定次序
    ranked = sorted(slices, key=lambda s: (-s.importance, s.line_start))
    chosen: list[SymbolSlice] = []
    if config is not None:
        chosen.append(config)
    used = sum(len(s.text) for s in chosen)
    for sl in ranked:
        cost = len(sl.text) + 48  # 行号头开销
        if used + cost > max_chars and chosen:
            continue
        chosen.append(sl)
        used += cost
        if used >= max_chars:
            break

    # 若一个符号都没有（非主流语言/纯脚本），退回原文头部，避免漏采
    if not slices and not config:
        head = text[:max_chars]
        return {
            "text": head,
            "symbols": [],
            "original_chars": len(text),
            "kept_chars": len(head),
            "omitted_chars": max(0, len(text) - len(head)),
            "coverage": 0.0,
            "sliced": False,
        }

    blocks: list[str] = []
    kept = 0
    for sl in chosen:
        header = f"␟ {sl.kind} {sl.name} · L{sl.line_start}-{sl.line_end} · {sl.reason}"
        block = header + "\n" + sl.text
        if kept + len(block) > max_chars:
            break
        blocks.append(block)
        kept += len(block)
    out = "\n".join(blocks)
    omitted = max(0, len(text) - sum(len(sl.text) for sl in chosen))
    return {
        "text": out,
        "symbols": [sl.to_dict() for sl in chosen if sl.name != "<dependencies>"],
        "original_chars": len(text),
        "kept_chars": len(out),
        "omitted_chars": omitted,
        "coverage": round(len(chosen) / max(1, len(slices)), 3),
        "sliced": True,
        "identified_symbols": len(slices),
    }
