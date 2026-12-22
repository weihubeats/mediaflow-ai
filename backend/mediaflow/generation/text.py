"""文本与证据编排辅助：字数统计、内容哈希、证据/档案渲染。"""

from __future__ import annotations

import hashlib
import re

from mediaflow.evidence.models import EvidenceStore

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
    """把证据转成提示词可读清单：带 ID/证据类型/核验状态/定位，模型只能引用这些 ID。"""
    items = store.items
    if evidence_ids is not None:
        wanted = set(evidence_ids)
        items = [item for item in items if item.evidence_id in wanted]
    selected = items[:limit]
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


def render_evidence_digest(store: EvidenceStore, limit: int = 12, chars: int = 160) -> str:
    lines: list[str] = []
    for item in store.items[:limit]:
        lines.append(
            f"- [{item.evidence_id}] {item.evidence_type.value}/{item.verification_status.value}: "
            f"{_clip(item.claim, chars)}"
        )
    return "\n".join(lines) or "（无素材证据）"


def render_outline_text(outline) -> str:
    lines = [f"标题：{getattr(outline, 'working_title', '') or outline.title}"]
    for section in outline.sections:
        lines.append(
            f"{section.index}. {section.section_title}（{section.section_role}，约 {section.estimated_words} 字）\n"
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


def apply_fixed_brand(content: str, author_profile) -> str:
    """作者档案启用时，固定开场/结尾按确定性规则落到终稿，幂等不重复。"""
    if author_profile is None or not getattr(author_profile, "enabled", False):
        return content
    text = content or ""
    opening = str(getattr(author_profile, "fixed_opening", "") or "").strip()
    ending = str(getattr(author_profile, "fixed_ending", "") or "").strip()
    if opening and not text.lstrip().startswith(opening):
        lines = text.splitlines()
        heading_index = next(
            (index for index, line in enumerate(lines) if line.strip().startswith("#")),
            0,
        )
        if lines and lines[heading_index].strip().startswith("#"):
            insert_at = heading_index + 1
            lines[insert_at:insert_at] = ["", opening, ""]
            text = "\n".join(lines)
        else:
            text = f"{opening}\n\n{text}"
    if ending and not text.rstrip().endswith(ending):
        text = f"{text.rstrip()}\n\n{ending}"
    return text
