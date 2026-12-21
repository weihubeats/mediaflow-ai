"""章节级源码证据检索与注入（writing 阶段）。

职责（与 stages.py / context_diagnostics.py 解耦）：
- 把 GitHub 仓库分析报告里的 `evidence_index` + `sampling.files` 归一化为可检索的
  源码证据候选（保留 evidence_id / path / evidence_type / line_start / line_end /
  commit_sha / claim_summary / relevance / 实际源码正文）；
- 按章节字段（title / purpose / key_points / key_claims / required_evidence）检索并
  排序相关候选；
- 对高相关候选读取并注入**实际源码摘录**（不是只有路径与摘要），并为源码摘录设置
  独立预算；因预算未注入的候选显式记录，绝不把未注入内容当作模型已阅读；
- 输出每章实际进入 Prompt 的证据 ID、来源路径、行号与摘录，供章节审计持久化。

本模块只做确定性检索与摘录，不调用模型、不访问数据库。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_LANG_BY_EXT = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript", ".go": "go",
    ".rs": "rust", ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".scala": "scala",
    ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".hpp": "cpp", ".cs": "csharp",
    ".rb": "ruby", ".php": "php", ".swift": "swift", ".m": "objectivec", ".sh": "shell",
    ".bash": "shell", ".zsh": "shell", ".sql": "sql", ".vue": "vue", ".svelte": "svelte",
    ".dart": "dart", ".lua": "lua", ".r": "r", ".jl": "julia", ".zig": "zig",
    ".toml": "toml", ".yaml": "yaml", ".yml": "yaml", ".json": "json", ".md": "markdown",
    ".rst": "rst", ".txt": "text",
}


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _parse_relevance(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number > 1.0:
        number = number / 100.0 if number <= 100.0 else 1.0
    return round(min(1.0, max(0.0, number)), 3)


def _keywords(texts: list[Any]) -> set[str]:
    """从文本提取检索关键词（英文 token + 中文 2-gram），与 stages._keywords 同构。"""
    tokens: set[str] = set()

    def _feed(value: Any) -> None:
        if isinstance(value, (list, tuple)):
            for item in value:
                _feed(item)
            return
        if isinstance(value, dict):
            for item in value.values():
                _feed(item)
            return
        text = str(value or "")
        for match in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]{1,}", text):
            tokens.add(match.lower())
        for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
            if len(run) <= 4:
                tokens.add(run)
            for index in range(len(run) - 1):
                tokens.add(run[index : index + 2])

    _feed(texts)
    return {token for token in tokens if len(token) >= 2}


def _default_relevance(
    evidence_type: str, path: str, claim_summary: str, line_start: int | None
) -> float:
    score = 0.50
    etype = str(evidence_type or "").upper()
    if etype == "SOURCE_CODE":
        score += 0.15
    elif etype == "README":
        score += 0.10
    elif etype == "DOCUMENTATION":
        score += 0.08
    if line_start is not None:
        score += 0.10
    if claim_summary:
        score += 0.10
    basename = str(path or "").lower().rsplit("/", 1)[-1]
    if any(
        token in basename
        for token in ("main", "index", "app", "core", "engine", "router", "server", "cli", "api")
    ):
        score += 0.05
    return round(min(1.0, max(0.0, score)), 3)


def _parse_path(item: dict[str, Any]) -> str:
    return str(item.get("path") or item.get("file_path") or item.get("source_path") or "").strip()


def _location_path(item: dict[str, Any]) -> str:
    location = str(item.get("location") or "").strip()
    if not location:
        return ""
    path = re.sub(r":\d+(?:-\d+)?$", "", location).strip()
    return path


def _language_hint(path: str) -> str:
    suffix = "." + path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    return _LANG_BY_EXT.get(suffix, "")


@dataclass
class SourceEvidenceCandidate:
    evidence_id: str
    path: str
    evidence_type: str
    category: str
    commit_sha: str
    line_start: int | None
    line_end: int | None
    claim_summary: str
    relevance: float
    content: str
    excerpt: str
    url: str = ""
    source_line_start: int | None = None
    source_line_end: int | None = None
    keywords: set[str] = field(default_factory=set)

    def to_meta(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "path": self.path,
            "evidence_type": self.evidence_type,
            "category": self.category,
            "commit_sha": self.commit_sha,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "claim_summary": self.claim_summary,
            "relevance": self.relevance,
        }


@dataclass
class InjectedSourceEvidence:
    evidence_id: str
    path: str
    evidence_type: str
    commit_sha: str
    line_start: int | None
    line_end: int | None
    claim_summary: str
    relevance: float
    excerpt: str
    excerpt_chars: int
    excerpt_start_line: int | None
    excerpt_end_line: int | None
    excerpt_truncated: bool
    url: str = ""
    source_line_start: int | None = None
    source_line_end: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "path": self.path,
            "evidence_type": self.evidence_type,
            "commit_sha": self.commit_sha,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "source_line_start": self.source_line_start,
            "source_line_end": self.source_line_end,
            "claim_summary": self.claim_summary,
            "relevance": self.relevance,
            "excerpt": self.excerpt,
            "excerpt_chars": self.excerpt_chars,
            "excerpt_start_line": self.excerpt_start_line,
            "excerpt_end_line": self.excerpt_end_line,
            "excerpt_truncated": self.excerpt_truncated,
            "url": self.url,
        }


@dataclass
class OmittedSourceEvidence:
    evidence_id: str
    path: str
    relevance: float
    reason: str
    claim_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "path": self.path,
            "relevance": self.relevance,
            "reason": self.reason,
            "claim_summary": self.claim_summary,
        }


@dataclass
class SectionEvidenceSelection:
    section_id: str
    section_index: int
    section_title: str
    query: str
    budget: int
    per_evidence_chars: int
    injected: list[InjectedSourceEvidence] = field(default_factory=list)
    omitted_by_budget: list[OmittedSourceEvidence] = field(default_factory=list)
    unavailable: list[OmittedSourceEvidence] = field(default_factory=list)
    used_chars: int = 0
    omitted_chars: int = 0

    @property
    def injected_ids(self) -> list[str]:
        return [item.evidence_id for item in self.injected]

    @property
    def injected_paths(self) -> list[str]:
        return _dedupe(item.path for item in self.injected)

    @property
    def omitted_ids(self) -> list[str]:
        return [item.evidence_id for item in self.omitted_by_budget]

    @property
    def omitted_paths(self) -> list[str]:
        return _dedupe(item.path for item in self.omitted_by_budget)

    @property
    def unavailable_ids(self) -> list[str]:
        return [item.evidence_id for item in self.unavailable]

    @property
    def unavailable_paths(self) -> list[str]:
        return _dedupe(item.path for item in self.unavailable)

    @property
    def prompt_text(self) -> str:
        if not self.injected:
            return ""
        blocks = [_render_injected_block(item) for item in self.injected]
        not_injected = [*self.omitted_by_budget, *self.unavailable]
        if not_injected:
            preview = "、".join(
                f"{item.evidence_id}({item.path})" for item in not_injected[:12]
            )
            more = f" 等共 {len(not_injected)} 条" if len(not_injected) > 12 else ""
            blocks.append(
                "[系统提示：以下相关证据因本章证据预算或缺少正文未注入 Prompt，"
                "不得视为模型已阅读，也不得引用其行号或内容："
                f"{preview}{more}]"
            )
        return "\n\n".join(blocks)


def _render_injected_block(item: InjectedSourceEvidence) -> str:
    label = (
        "文档证据"
        if str(item.evidence_type or "").upper() in ("README", "DOCUMENTATION")
        else "源码证据"
    )
    header = f"[{label} {item.evidence_id}] `{item.path}`"
    meta: list[str] = []
    if item.evidence_type:
        meta.append(item.evidence_type)
    if item.commit_sha:
        meta.append(f"commit={item.commit_sha}")
    # 符号切片证据展示原始文件真实行号；普通证据展示摘录行号
    shown_start = item.source_line_start or item.line_start
    shown_end = item.source_line_end or item.line_end
    if shown_start is not None:
        line = str(shown_start)
        if shown_end is not None and shown_end != shown_start:
            line += f"-{shown_end}"
        meta.append(f"行 {line}")
    if meta:
        header += f"（{'；'.join(meta)}）"
    if item.claim_summary:
        header += f"\n证据摘要：{_clean(item.claim_summary)}"
    lang = _language_hint(item.path)
    suffix = ""
    if item.excerpt_truncated:
        what = "文档摘录" if label == "文档证据" else "源码摘录"
        suffix = f"\n（{what}已按预算截断，仅注入前 {item.excerpt_chars} 字符，未注入部分不得视为已阅读）"
    return f"{header}\n```{lang}\n{item.excerpt}\n```{suffix}"


def _injected_block_size(item: InjectedSourceEvidence) -> int:
    return len(_render_injected_block(item)) + 2


def _dedupe(values: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def extract_source_excerpt(
    content: str,
    *,
    line_start: int | None = None,
    line_end: int | None = None,
    max_chars: int = 2400,
) -> tuple[str, int | None, int | None, bool]:
    """从源码正文读取有界的实际摘录（优先锚定证据行号，绝不超过 max_chars）。

    返回 (excerpt, 实际起始行, 实际结束行, 是否截断)。内容为空返回空摘录。
    """
    text = str(content or "")
    if not text.strip():
        return "", None, None, False
    lines = text.split("\n")
    start_idx = 0
    if line_start is not None and line_start >= 1:
        start_idx = min(max(0, int(line_start) - 1), len(lines) - 1)
    # 证据行号优先；行号缺失时从文件开头读取。
    end_hint = None
    if line_end is not None and line_end >= 1:
        end_hint = min(int(line_end), len(lines))

    # 若证据行号范围很小但文件还有更多内容，仍以证据行号锚定起点，向上界扩展，
    # 保证注入的是「实际源码正文」而不是只有几行的索引摘录。
    picked: list[str] = []
    used = 0
    max_chars = max(1, int(max_chars or 0))
    for line in lines[start_idx:]:
        cost = len(line) + 1
        if picked and used + cost > max_chars:
            break
        picked.append(line)
        used += cost
        if end_hint is not None and (start_idx + len(picked)) >= end_hint and used >= min(max_chars, 400):
            # 已覆盖声明的证据行号且已读到有意义的长度；继续读满预算会稀释定位，
            # 因此覆盖行号区间后不再继续扩展。
            break
    excerpt = "\n".join(picked)
    truncated = (start_idx + len(picked)) < len(lines)
    actual_start = start_idx + 1 if picked else None
    actual_end = start_idx + len(picked) if picked else None
    return excerpt, actual_start, actual_end, truncated


class SectionEvidenceIndex:
    """从仓库分析报告构建的可检索源码证据索引（章节循环外只构建一次）。"""

    def __init__(self, analysis: Any, profile: dict[str, Any] | None = None):
        self.candidates: list[SourceEvidenceCandidate] = []
        self.by_id: dict[str, SourceEvidenceCandidate] = {}
        self.profile: dict[str, Any] = profile or {}
        self._build(analysis)

    def _build(self, analysis: Any) -> None:
        if not isinstance(analysis, dict) or not analysis:
            return
        sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
        raw_files = sampling.get("files") if isinstance(sampling.get("files"), list) else []
        content_by_path: dict[str, str] = {}
        file_meta_by_path: dict[str, dict[str, Any]] = {}
        for raw in raw_files:
            if not isinstance(raw, dict):
                continue
            path = _parse_path(raw)
            if not path:
                continue
            content = str(raw.get("content") or raw.get("excerpt") or "")
            content_by_path.setdefault(path, content)
            file_meta_by_path.setdefault(
                path,
                {
                    "category": str(raw.get("category") or ""),
                    "evidence_type": str(raw.get("evidence_type") or ""),
                    "commit_sha": str(raw.get("commit_sha") or ""),
                    "excerpt": str(raw.get("excerpt") or ""),
                },
            )

        commit_sha = str(analysis.get("commit_sha") or "")
        evidence_index = analysis.get("evidence_index")
        if isinstance(evidence_index, list) and evidence_index:
            for index, raw in enumerate(evidence_index, start=1):
                if not isinstance(raw, dict):
                    continue
                path = _parse_path(raw) or _location_path(raw)
                if not path:
                    continue
                evidence_id = str(
                    raw.get("evidence_id") or raw.get("ev_id") or raw.get("id") or f"e{index}"
                )
                file_meta = file_meta_by_path.get(path) or {}
                evidence_type = str(raw.get("evidence_type") or file_meta.get("evidence_type") or "")
                if not evidence_type:
                    evidence_type = _infer_evidence_type(path, file_meta.get("category") or "")
                category = str(raw.get("category") or file_meta.get("category") or "")
                line_start = _to_int(raw.get("line_start"))
                line_end = _to_int(raw.get("line_end"))
                sha = str(raw.get("commit_sha") or file_meta.get("commit_sha") or commit_sha)
                summary = str(
                    raw.get("claim_summary") or raw.get("summary") or raw.get("excerpt") or ""
                )
                relevance = _parse_relevance(raw.get("relevance"))
                if relevance is None:
                    relevance = _default_relevance(evidence_type, path, summary, line_start)
                # 符号级证据自带符号正文（真实行号头），优先于整份切片正文；
                # 这样章节级检索注入的是相关函数/类本身，而不是整份文件的头部。
                content = (
                    str(raw.get("content") or "")
                    or content_by_path.get(path)
                    or str(raw.get("excerpt") or "")
                )
                excerpt = str(raw.get("excerpt") or content or "")
                self._add_candidate(
                    SourceEvidenceCandidate(
                        evidence_id=evidence_id,
                        path=path,
                        evidence_type=evidence_type,
                        category=category,
                        commit_sha=sha,
                        line_start=line_start,
                        line_end=line_end,
                        claim_summary=_clean(summary),
                        relevance=relevance,
                        content=content,
                        excerpt=excerpt,
                        url=str(raw.get("url") or ""),
                        source_line_start=_to_int(raw.get("source_line_start")),
                        source_line_end=_to_int(raw.get("source_line_end")),
                    )
                )
            return

        # 旧格式：没有 evidence_index 时从 sampling.files 合成候选（路径+摘录+正文）。
        for index, raw in enumerate(raw_files, start=1):
            if not isinstance(raw, dict):
                continue
            path = _parse_path(raw)
            if not path:
                continue
            evidence_type = str(raw.get("evidence_type") or _infer_evidence_type(path, raw.get("category") or ""))
            category = str(raw.get("category") or "")
            line_start = _to_int(raw.get("line_start"))
            line_end = _to_int(raw.get("line_end"))
            content = content_by_path.get(path) or str(raw.get("excerpt") or "")
            summary = str(raw.get("claim_summary") or raw.get("excerpt") or "")
            relevance = _parse_relevance(raw.get("relevance"))
            if relevance is None:
                relevance = _default_relevance(evidence_type, path, summary, line_start)
            self._add_candidate(
                SourceEvidenceCandidate(
                    evidence_id=str(raw.get("evidence_id") or f"file-{index}"),
                    path=path,
                    evidence_type=evidence_type,
                    category=category,
                    commit_sha=str(raw.get("commit_sha") or commit_sha),
                    line_start=line_start,
                    line_end=line_end,
                    claim_summary=_clean(summary),
                    relevance=relevance,
                    content=content,
                    excerpt=str(raw.get("excerpt") or ""),
                    url=str(raw.get("url") or ""),
                )
            )

    def _add_candidate(self, candidate: SourceEvidenceCandidate) -> None:
        blob = " ".join(
            [
                candidate.path,
                candidate.claim_summary,
                candidate.category,
                candidate.evidence_type,
                (candidate.content or candidate.excerpt)[:4000],
            ]
        )
        candidate.keywords = _keywords([blob])
        self.candidates.append(candidate)
        self.by_id[candidate.evidence_id] = candidate

    def has_evidence(self) -> bool:
        return bool(self.candidates)

    def select_for_section(
        self,
        section: dict[str, Any],
        *,
        section_index: int = 1,
        section_total: int = 1,
        budget: int = 6000,
        per_evidence_chars: int = 2400,
        max_items: int | None = None,
        evidence_type_priority: tuple[str, ...] | list[str] | None = None,
    ) -> SectionEvidenceSelection | None:
        """为单个章节检索、排序并按独立预算注入源码摘录。"""
        if not self.candidates:
            return None
        section_id = str(section.get("section_id") or f"section-{section_index}")
        query = _section_query(section)
        type_priority = evidence_type_priority or tuple(
            self.profile.get("evidence_type_priority") or ()
        )
        ranked = self._rank(query, evidence_type_priority=type_priority)
        if max_items is None:
            max_items = int(self.profile.get("section_evidence_max_items") or 0)
        selection = SectionEvidenceSelection(
            section_id=section_id,
            section_index=section_index,
            section_title=str(section.get("title") or section_id),
            query=query,
            budget=max(0, int(budget or 0)),
            per_evidence_chars=max(1, int(per_evidence_chars or 2400)),
        )
        remaining = selection.budget
        for candidate in ranked:
            if max_items and len(selection.injected) >= int(max_items):
                break
            excerpt, start_line, end_line, truncated = extract_source_excerpt(
                candidate.content or candidate.excerpt,
                line_start=candidate.line_start,
                line_end=candidate.line_end,
                max_chars=selection.per_evidence_chars,
            )
            if not excerpt.strip():
                selection.unavailable.append(
                    OmittedSourceEvidence(
                        evidence_id=candidate.evidence_id,
                        path=candidate.path,
                        relevance=candidate.relevance,
                        reason="no_content",
                        claim_summary=candidate.claim_summary,
                    )
                )
                continue
            injected_item = InjectedSourceEvidence(
                evidence_id=candidate.evidence_id,
                path=candidate.path,
                evidence_type=candidate.evidence_type,
                commit_sha=candidate.commit_sha,
                line_start=candidate.line_start,
                line_end=candidate.line_end,
                claim_summary=candidate.claim_summary,
                relevance=candidate.relevance,
                excerpt=excerpt,
                excerpt_chars=len(excerpt),
                excerpt_start_line=start_line,
                excerpt_end_line=end_line,
                excerpt_truncated=truncated,
                url=candidate.url,
                source_line_start=candidate.source_line_start,
                source_line_end=candidate.source_line_end,
            )
            # 预算按实际注入的完整文本块（含证据头/代码围栏）计，不只按摘录字符，
            # 否则摘录很短但元数据很多时 Prompt 会超出独立源码预算。
            cost = _injected_block_size(injected_item)
            if selection.injected and remaining - cost < 0:
                selection.omitted_by_budget.append(
                    OmittedSourceEvidence(
                        evidence_id=candidate.evidence_id,
                        path=candidate.path,
                        relevance=candidate.relevance,
                        reason="budget",
                        claim_summary=candidate.claim_summary,
                    )
                )
                selection.omitted_chars += cost
                continue
            selection.injected.append(injected_item)
            selection.used_chars += cost
            remaining -= cost
        return selection

    def _rank(
        self,
        query: str,
        *,
        evidence_type_priority: tuple[str, ...] | list[str] | None = None,
    ) -> list[SourceEvidenceCandidate]:
        query_keywords = _keywords([query])
        type_order = {
            str(name): index
            for index, name in enumerate(evidence_type_priority or ())
        }

        def _type_rank(item: SourceEvidenceCandidate) -> int:
            return type_order.get(str(item.evidence_type).upper(), len(type_order))

        if not query_keywords:
            return sorted(
                self.candidates,
                key=lambda item: (_type_rank(item), -float(item.relevance), item.path),
            )
        source_deep = str(self.profile.get("mode") or "source_deep") == "source_deep"
        if source_deep:
            # 深度分析保持源码优先：类型优先级在前，相关度在同类证据内部排序。
            scored_deep: list[tuple[int, float, float, str, SourceEvidenceCandidate]] = []
            for candidate in self.candidates:
                overlap = len(query_keywords & candidate.keywords)
                matched = 1.0 if overlap > 0 else 0.0
                score = overlap * 3 + float(candidate.relevance)
                scored_deep.append(
                    (_type_rank(candidate), -matched, -score, candidate.path, candidate)
                )
            scored_deep.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
            return [item[4] for item in scored_deep]
        # 文档优先类型：证据类型只作为加权偏好，章节问题相关度更高的证据优先，
        # 避免无关 README 挤掉真正回答章节问题的源码/文档证据。
        scored_doc: list[tuple[float, int, int, str, SourceEvidenceCandidate]] = []
        type_bonus = {0: 0.8, 1: 0.4, 2: 0.15}
        for candidate in self.candidates:
            overlap = len(query_keywords & candidate.keywords)
            rank = _type_rank(candidate)
            score = overlap * 3 + float(candidate.relevance) + type_bonus.get(rank, 0.0)
            scored_doc.append((-score, rank, candidate.path, candidate))
        scored_doc.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[3] for item in scored_doc]


def _section_query(section: dict[str, Any]) -> str:
    parts: list[Any] = [
        section.get("title"),
        section.get("purpose"),
        section.get("section_purpose"),
        section.get("main_question"),
        section.get("research_question"),
        section.get("new_information"),
        section.get("information_gain_target"),
        section.get("key_points"),
        section.get("key_claims"),
        section.get("must_study"),
        section.get("required_evidence"),
        section.get("allowed_evidence"),
        section.get("source_references"),
    ]
    return " ".join(str(part or "") for part in parts)


def _infer_evidence_type(path: str, category: str = "") -> str:
    lowered = path.lower()
    if category == "readme" or lowered.rsplit("/", 1)[-1] in ("readme.md", "readme.rst", "readme"):
        return "README"
    if category == "doc" or lowered.endswith((".md", ".rst", ".txt")):
        return "DOCUMENTATION"
    return "SOURCE_CODE"


def build_section_evidence_index(
    analysis: Any, *, profile: dict[str, Any] | None = None
) -> SectionEvidenceIndex | None:
    """构建章节级证据索引；没有可用分析时返回 None。"""
    if not isinstance(analysis, dict) or not analysis:
        return None
    index = SectionEvidenceIndex(analysis, profile=profile)
    return index if index.has_evidence() else None
