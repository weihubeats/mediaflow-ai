"""文本与证据编排辅助：字数统计、内容哈希、证据/档案渲染。"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from mediaflow.evidence.models import EvidenceStore
from mediaflow.evidence.ranking import key_decision_facts, rank_evidence_items, rank_store

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")


def count_words(text: str) -> int:
    """中文按字、英文/数字按词计数，作为统一篇幅口径。"""
    return len(_CJK_RE.findall(text or "")) + len(_WORD_RE.findall(text or ""))


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _clip(text: str, limit: int) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if len(clean) <= limit:
        return clean
    return clean[: max(0, limit - 1)] + "…"


def render_evidence_list(
    store: EvidenceStore,
    *,
    evidence_ids: list[str] | None = None,
    limit: int = 80,
    excerpt_chars: int = 360,
) -> str:
    """把证据转成提示词可读清单：带 ID/证据类型/核验状态/定位，模型只能引用这些 ID。

    清单按「读者决策相关度」排序而不是抽取顺序：同样只给 N 条时，先给渠道、排除项、
    覆盖率、成本、安装命令这些事实，而不是构建脚本与 CI 配置。
    """
    items = store.items
    if evidence_ids is not None:
        wanted = set(evidence_ids)
        items = [item for item in items if item.evidence_id in wanted]
    selected = rank_evidence_items(list(items), limit=limit)
    if not selected:
        return "（当前没有可用证据）"
    lines: list[str] = []
    for item in selected:
        locator = item.location or item.source_url or item.source_id or "素材"
        lines.append(
            f"[{item.evidence_id}] ({item.evidence_type.value}/{item.verification_status.value}) {locator}"
        )
        lines.append(f"  陈述：{_clip(item.claim, 220)}")
        lines.append(f"  内容：{_clip(item.content, excerpt_chars)}")
        citation_url = item.citation_url or item.source_url
        if citation_url:
            lines.append(f"  来源链接：{citation_url}")
        if item.source_url and item.citation_url and item.source_url != item.citation_url:
            lines.append(f"  原始来源：{item.source_url}")
    return "\n".join(lines)


def evidence_corpus(store: EvidenceStore) -> str:
    return "\n".join(f"{item.claim}\n{item.content}" for item in store.items)


def render_research_findings(report, *, include_claims: bool = True) -> str:
    """只呈现带证据引用的发现与需要标注的官方声明，绝不把官方声明写成已验证事实。"""
    lines: list[str] = []
    status = getattr(report.status, "value", str(report.status))
    if status != "complete":
        reasons = "；".join(str(reason) for reason in (report.status_reasons or []))
        lines.append(f"- 研究状态：{status}" + (f"（{reasons}）" if reasons else ""))
    for finding in report.findings:
        refs = "、".join(finding.evidence_ids[:6]) or "无"
        if finding.kind in ("source_finding", "test_finding", "benchmark_finding"):
            lines.append(f"- {finding.claim}（证据：{refs}）")
        elif finding.kind == "official_claim":
            lines.append(
                f"- [项目方声称，未验证，不得写成已验证事实] {finding.claim}（证据：{refs}）"
            )
        elif finding.kind == "limitation":
            lines.append(f"- [限制] {finding.claim}（证据：{refs}）")
        elif finding.kind == "inference":
            lines.append(f"- [系统推断，非实证] {finding.claim}（证据：{refs}）")
        else:
            lines.append(f"- [未分类] {finding.claim}（证据：{refs}）")
    if include_claims:
        for claim in report.readme_claims:
            if claim.status != "source_supported":
                lines.append(
                    f"- 项目方声明「{_clip(claim.claim, 100)}」仅有官方声明证据（unverified），"
                    "引用时必须写明是项目方说法"
                )
    from mediaflow.research import render_research_gaps

    gap_text = render_research_gaps(report)
    if gap_text:
        lines.append(gap_text)
    citations = list(getattr(report, "citations", []) or [])
    if citations:
        lines.append("可公开引用来源（正文可自然引用，文末统一列参考来源，不得丢失 URL）：")
        for citation in citations[:8]:
            lines.append(f"- {citation.label}：{citation.url}")
    return "\n".join(lines) or "（没有已验证的源码发现，按证据清单与任务要求写作，不要编造实现细节）"


def _digest_text(item, chars: int) -> str:
    """摘要文本：项目定位条目展示 README 首屏原文（含下载量/基准入口），其余展示 claim。"""
    if (item.metadata or {}).get("positioning"):
        return _clip(item.content, max(chars * 3, chars))
    return _clip(item.claim, chars)


def render_evidence_digest(
    store: EvidenceStore,
    limit: int = 12,
    chars: int = 160,
    *,
    min_source_verified: int = 0,
) -> str:
    """按决策相关度排序的证据摘要（可强制保留源码验证证据，不再按抽取顺序截断）。"""
    lines: list[str] = []
    for item in rank_store(store, limit=limit, min_source_verified=min_source_verified):
        lines.append(
            f"- [{item.evidence_id}] {item.evidence_type.value}/{item.verification_status.value}: "
            f"{_digest_text(item, chars)}"
        )
    return "\n".join(lines) or "（无素材证据）"


def render_key_facts(store: EvidenceStore, *, limit: int = 8, chars: int = 180) -> str:
    """全篇最值得写进文章的决策事实清单：供写作/改写阶段兜底，避免只写源码细节。"""
    facts = key_decision_facts(store, limit=limit)
    if not facts:
        return "（无）"
    lines: list[str] = []
    for item in facts:
        lines.append(
            f"- [{item.evidence_id}] ({item.evidence_type.value}/{item.verification_status.value}) "
            f"{_digest_text(item, chars)}"
        )
    return "\n".join(lines)


def render_outline_text(outline) -> str:
    lines = [f"标题：{getattr(outline, 'working_title', '') or outline.title}"]
    for section in outline.sections:
        budget = f"，约 {section.estimated_words} 字" if section.estimated_words else ""
        lines.append(
            f"{section.index}. {section.section_title}（{section.section_role}{budget}）\n"
            f"   读者问题：{section.reader_question}\n"
            f"   核心信息：{section.key_message}\n"
            f"   写作方向：{section.writing_direction}\n"
            f"   可用证据：{', '.join(section.evidence_ids) or '无'}"
        )
    return "\n".join(lines)


def strip_json_fences(text: str) -> str:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    return raw.strip()


def _normalize_brand_line(line: str) -> str:
    """比较品牌句时忽略引用符号、结尾标点、空行与多余空格。"""
    cleaned = (line or "").strip().lstrip(">").strip()
    return re.sub(r"[\s。！!，,；;：:、~～]+$", "", cleaned)


def _find_brand_line(lines: list[str], target: str) -> int | None:
    expected = _normalize_brand_line(target)
    if not expected:
        return None
    for index, line in enumerate(lines):
        if _normalize_brand_line(line) == expected:
            return index
    return None


def _is_opening_variant(line: str, opening: str) -> bool:
    """模型换措辞重写的开场白（例如加括号、改写后半句）：含同一个人设与关注话术就删掉。"""
    normalized = _normalize_brand_line(line)
    if not normalized or normalized == _normalize_brand_line(opening):
        return False
    keywords = re.findall(r"[\u4e00-\u9fff]{2,6}", opening)
    if not keywords:
        return False
    return ("关注" in normalized or "点赞" in normalized) and any(
        word in normalized for word in keywords
    )


def _opening_line(opening: str) -> str:
    return opening if opening.lstrip().startswith(">") else f"> {opening}"


def _ensure_heading_after_opening(lines: list[str], opening_index: int) -> list[str]:
    """开场白引用块之后必须紧跟标题：若后面是导语段落，把它挪到第一个 ## 标题之下。"""
    probe = opening_index + 1
    while probe < len(lines) and not lines[probe].strip():
        probe += 1
    if probe >= len(lines) or lines[probe].lstrip().startswith("#"):
        return lines
    heading_index = next(
        (
            index
            for index in range(probe, len(lines))
            if lines[index].lstrip().startswith("#")
        ),
        None,
    )
    if heading_index is None:
        return lines
    lead_blocks = [line.strip() for line in lines[probe:heading_index] if line.strip()]
    if not lead_blocks:
        return lines
    lead: list[str] = []
    for block in lead_blocks:
        lead.extend([block, ""])
    rest = lines[heading_index + 1 :]
    return (
        lines[: opening_index + 1]
        + ["", lines[heading_index], ""]
        + lead
        + rest
    )


def apply_fixed_brand(content: str, author_profile) -> str:
    """作者档案启用时，固定开场/结尾按确定性规则落到终稿，幂等不重复。

    开场白以引用块（>）写在全文最前面，紧随其后是第一个标题；模型若已写过相近的开场
    会被替换或删除，避免出现两句“大家好，这里是…”。
    """
    if author_profile is None or not getattr(author_profile, "enabled", False):
        return content
    text = content or ""
    opening = (
        str(getattr(author_profile, "fixed_opening", "") or "").strip()
        if getattr(author_profile, "opening_enabled", True)
        else ""
    )
    ending = (
        str(getattr(author_profile, "fixed_ending", "") or "").strip()
        if getattr(author_profile, "ending_enabled", True)
        else ""
    )
    if opening:
        canonical = _opening_line(opening)
        lines = [
            line for line in text.splitlines() if not _is_opening_variant(line, opening)
        ]
        duplicate_indexes = [
            index
            for index, line in enumerate(lines)
            if _normalize_brand_line(line) == _normalize_brand_line(opening)
        ]
        if duplicate_indexes:
            first = duplicate_indexes[0]
            lines[first] = canonical
            for index in reversed(duplicate_indexes[1:]):
                lines.pop(index)
            lines = _ensure_heading_after_opening(lines, first)
            text = "\n".join(lines)
        else:
            while lines and not lines[0].strip():
                lines.pop(0)
            text = "\n".join([canonical, "", *lines])
            lines = text.splitlines()
            lines = _ensure_heading_after_opening(lines, 0)
            text = "\n".join(lines)
    if ending and _find_brand_line(text.splitlines(), ending) is None:
        text = f"{text.rstrip()}\n\n{ending}"
    return text


def brand_report(content: str, author_profile) -> dict[str, Any]:
    """固定开场/结尾是否真的落到了终稿（供门禁与记录展示，不修改正文）。"""
    if author_profile is None or not getattr(author_profile, "enabled", False):
        return {"enabled": False, "opening": "", "opening_applied": False, "ending_applied": False}
    lines = [(line or "").strip() for line in (content or "").splitlines()]
    opening = (
        str(getattr(author_profile, "fixed_opening", "") or "").strip()
        if getattr(author_profile, "opening_enabled", True)
        else ""
    )
    ending = (
        str(getattr(author_profile, "fixed_ending", "") or "").strip()
        if getattr(author_profile, "ending_enabled", True)
        else ""
    )
    opening_mentions = 0
    if opening:
        expected = _normalize_brand_line(opening)
        opening_mentions = sum(
            1 for line in lines if _normalize_brand_line(line) == expected
        )
    return {
        "enabled": True,
        "opening": opening,
        "opening_applied": bool(opening) and _find_brand_line(lines, opening) is not None,
        "opening_mentions": opening_mentions,
        "ending_applied": bool(ending) and _find_brand_line(lines, ending) is not None,
    }
