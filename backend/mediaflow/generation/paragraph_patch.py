"""安全的段落级 Patch 机制：稳定 paragraph_id、结构保护、失败回滚。

设计原则：

- 模型只能修改指定段落（`paragraph_id` + `operation` + `after`），不能重写全文；
- paragraph_id 由原文块序号生成（p-001…），在一次编辑生命周期内保持稳定，
  不依赖段落文本相似度去猜对应关系；
- 应用前逐条校验，应用后做结构校验；结构校验失败整批拒绝并保留原文；
- 单条无关紧要的失败（不存在的 id、空内容）只记录并跳过，不影响其他段落。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from mediaflow.generation.fact_ledger import join_blocks, split_blocks

PARAGRAPH_ID_PREFIX = "p-"
HEADING_RE = re.compile(r"^(#{1,6})\s+")
LIST_RE = re.compile(r"^([-*+]|\d+[.)])\s+")
IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")

REPLACE_OPS = {"replace", "rewrite", "rewrite_paragraph"}
INSERT_OPS = {"insert", "insert_after", "insert_before"}
DELETE_OPS = {"delete", "remove"}
HEADING_OPS = {"rewrite_heading", "update_heading"}
NOOP_OPS = {"no_change", "keep", "none"}
REORDER_OPS = {"reorder_sections", "reorder"}
ALLOWED_OPS = (
    REPLACE_OPS | INSERT_OPS | DELETE_OPS | HEADING_OPS | NOOP_OPS | REORDER_OPS
)

MIN_DUPLICATE_LENGTH = 20
MAX_SHRINK_RATIO = 0.6
# 单次 Patch 允许删除的正文比例上限：超出预算的删除一律拒绝（保留原文）
MAX_DELETE_RATIO = 0.15
MAX_DELETE_BLOCK_RATIO = 0.1
MIN_DELETE_BLOCK_BUDGET = 3


class PatchRejected(Exception):
    """整批 Patch 被拒绝（结构保护失败），原文保持不变。"""


@dataclass(frozen=True)
class ParagraphNode:
    paragraph_id: str
    index: int
    text: str
    kind: str
    level: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "paragraph_id": self.paragraph_id,
            "index": self.index,
            "kind": self.kind,
            "level": self.level,
            "preview": re.sub(r"\s+", " ", self.text)[:120],
        }


@dataclass
class PatchIssue:
    code: str
    message: str
    paragraph_id: str = ""
    location: str = ""
    severity: str = "error"

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "message": self.message,
            "paragraph_id": self.paragraph_id,
            "location": self.location,
            "severity": self.severity,
        }


@dataclass
class PatchResult:
    content: str
    accepted: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[PatchIssue] = field(default_factory=list)
    issues: list[PatchIssue] = field(default_factory=list)
    rolled_back: bool = False
    snapshot: str = ""
    paragraph_ids: list[str] = field(default_factory=list)

    @property
    def applied_count(self) -> int:
        return len(self.accepted)

    @property
    def ok(self) -> bool:
        return not self.rolled_back

    def to_dict(self) -> dict[str, Any]:
        return {
            "rolled_back": self.rolled_back,
            "applied_count": self.applied_count,
            "accepted": self.accepted,
            "rejected": [item.to_dict() for item in self.rejected],
            "issues": [item.to_dict() for item in self.issues],
            "paragraph_ids": self.paragraph_ids,
        }


def paragraph_id_for(index: int) -> str:
    return f"{PARAGRAPH_ID_PREFIX}{index + 1:03d}"


def classify_block(text: str) -> tuple[str, int]:
    block = (text or "").strip()
    if block.startswith("```"):
        return "code", 0
    if block.startswith(":::"):
        return "callout", 0
    heading = HEADING_RE.match(block)
    if heading:
        return "heading", len(heading.group(1))
    if block.startswith("!["):
        return "image", 0
    if block.startswith(">"):
        return "quote", 0
    if block.startswith("|"):
        return "table", 0
    if LIST_RE.match(block):
        return "list", 0
    if block and set(block) <= set("-*_ "):
        return "hr", 0
    return "paragraph", 0


def index_paragraphs(content: str) -> list[ParagraphNode]:
    nodes: list[ParagraphNode] = []
    for index, block in enumerate(split_blocks(content)):
        kind, level = classify_block(block)
        nodes.append(
            ParagraphNode(
                paragraph_id=paragraph_id_for(index),
                index=index,
                text=block,
                kind=kind,
                level=level,
            )
        )
    return nodes


def paragraph_outline(content: str) -> list[dict[str, Any]]:
    return [node.to_dict() for node in index_paragraphs(content)]


def _normalize_op(raw: dict[str, Any]) -> str:
    return str(
        raw.get("operation") or raw.get("action") or raw.get("op") or "replace"
    ).strip().lower()


def _after_text(raw: dict[str, Any]) -> str:
    for key in ("after", "revised_text", "text", "new_text", "new_content", "content"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _heading_levels(blocks: list[str]) -> list[int]:
    levels: list[int] = []
    for block in blocks:
        kind, level = classify_block(block)
        if kind == "heading":
            levels.append(level)
    return levels


def _block_signature(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _duplicates(blocks: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for block in blocks:
        signature = _block_signature(block)
        if len(signature) < MIN_DUPLICATE_LENGTH:
            continue
        counts[signature] = counts.get(signature, 0) + 1
    return counts


def _heading_signature(text: str) -> str:
    return re.sub(r"^#{1,6}\s*", "", _block_signature(text))


def _heading_signatures(blocks: list[str]) -> list[str]:
    return [
        _heading_signature(block)
        for block in blocks
        if classify_block(block)[0] == "heading"
    ]


def _shifted_heading_edits(
    edits: list[Any],
    node_by_id: dict[str, ParagraphNode],
) -> list[tuple[int, int]]:
    """检测「标题改写整体错位」：after 命中后面另一条标题原文。

    模型批量改写小标题时如果把 after 写成下一条标题的文案，逐条应用不会报错，
    但会把整篇的标题与正文错开一格。这里用高相似度配对识别这种系统性错位。
    """
    sequence: list[tuple[int, str, str]] = []
    for edit_index, raw in enumerate(edits, start=1):
        if not isinstance(raw, dict) or _normalize_op(raw) not in HEADING_OPS:
            continue
        paragraph_id = str(raw.get("paragraph_id") or raw.get("id") or "").strip()
        node = node_by_id.get(paragraph_id)
        after = _after_text(raw)
        if node is None or not after:
            continue
        sequence.append((edit_index, node.text, after))
    if len(sequence) < 3:
        return []
    shifted: list[tuple[int, int]] = []
    for position in range(len(sequence) - 1):
        edit_index, before_text, after_text = sequence[position]
        after_key = _heading_signature(after_text)
        before_key = _heading_signature(before_text)
        if not after_key or after_key == before_key:
            continue
        for later in range(position + 1, len(sequence)):
            later_key = _heading_signature(sequence[later][1])
            if not later_key:
                continue
            if difflib.SequenceMatcher(None, after_key, later_key).ratio() >= 0.9:
                shifted.append((edit_index, sequence[later][0]))
                break
    return shifted


def validate_patch_structure(
    before: str,
    after: str,
    *,
    edited_ids: set[str] | None = None,
    deleted_ids: set[str] | None = None,
) -> list[PatchIssue]:
    """结构保护：标题层级/段落丢失/重复段落/图片与引用/代码围栏/篇幅骤降。"""
    edited_ids = edited_ids or set()
    deleted_ids = deleted_ids or set()
    issues: list[PatchIssue] = []
    before_blocks = split_blocks(before)
    after_blocks = split_blocks(after)

    before_levels = _heading_levels(before_blocks)
    after_levels = _heading_levels(after_blocks)
    if len(after_levels) < len(before_levels):
        issues.append(
            PatchIssue(
                code="heading_removed",
                message=f"Patch 删除了 Markdown 标题（{len(before_levels)} → {len(after_levels)}）",
                severity="blocker",
            )
        )
    elif after_levels != before_levels:
        issues.append(
            PatchIssue(
                code="heading_level_changed",
                message="Patch 改变了标题层级或顺序（禁止通过改写正文改动 ## 结构）",
                severity="blocker",
            )
        )

    before_nodes = index_paragraphs(before)
    after_signatures = [_block_signature(block) for block in after_blocks]
    missing: list[str] = []
    cursor = 0
    for node in before_nodes:
        signature = _block_signature(node.text)
        if node.paragraph_id in deleted_ids:
            continue
        if node.paragraph_id in edited_ids:
            continue
        probe = cursor
        while probe < len(after_signatures) and after_signatures[probe] != signature:
            probe += 1
        if probe >= len(after_signatures):
            missing.append(node.paragraph_id)
        else:
            cursor = probe + 1
    if missing:
        issues.append(
            PatchIssue(
                code="paragraph_lost",
                message=f"Patch 导致未声明的段落丢失：{', '.join(missing[:6])}",
                paragraph_id=missing[0],
                severity="blocker",
            )
        )

    before_duplicates = _duplicates(before_blocks)
    after_duplicates = _duplicates(after_blocks)
    new_duplicates = [
        text
        for text, count in after_duplicates.items()
        if count >= 2 and count > before_duplicates.get(text, 0)
    ]
    if new_duplicates:
        issues.append(
            PatchIssue(
                code="duplicate_paragraph",
                message=f"Patch 产生重复段落：{new_duplicates[0][:60]}",
                severity="blocker",
            )
        )

    # 标题重复不看字数阈值：小标题普遍只有十几个字，必须逐条检查唯一性
    before_headings = _heading_signatures(before_blocks)
    after_headings = _heading_signatures(after_blocks)
    duplicated_headings = sorted(
        {
            heading
            for heading in after_headings
            if after_headings.count(heading) >= 2
            and after_headings.count(heading) > before_headings.count(heading)
        }
    )
    if duplicated_headings:
        issues.append(
            PatchIssue(
                code="duplicate_heading",
                message=f"Patch 产生重复标题：{duplicated_headings[0][:60]}",
                severity="blocker",
            )
        )

    for pattern, code, label in (
        (IMAGE_RE, "image_marker_lost", "图片标记"),
        (LINK_RE, "reference_lost", "链接/引用"),
    ):
        before_markers = set(pattern.findall(before))
        after_markers = set(pattern.findall(after))
        lost = sorted(before_markers - after_markers)
        if lost:
            issues.append(
                PatchIssue(
                    code=code,
                    message=f"Patch 破坏了{label}：{lost[0][:120]}",
                    severity="blocker",
                )
            )

    if after.count("```") % 2 != 0 or after.count("```") != before.count("```"):
        issues.append(
            PatchIssue(
                code="code_fence_broken",
                message="Patch 破坏了代码围栏配对",
                severity="blocker",
            )
        )

    if before_blocks and len(after) < len(before) * MAX_SHRINK_RATIO:
        issues.append(
            PatchIssue(
                code="content_shrunk",
                message=(
                    f"Patch 后正文大幅缩短（{len(before)} → {len(after)} 字），"
                    "疑似整段被删除"
                ),
                severity="blocker",
            )
        )
    return issues


def _reorder_blocks(blocks: list[str], section_order: list[str]) -> list[str]:
    """按标题顺序重排章节（章节标题必须仍存在于文中）。"""
    sections: list[tuple[str, list[str]]] = []
    titles: list[str] = []
    current: list[str] = []
    for block in blocks:
        heading = HEADING_RE.match(block.strip())
        if heading:
            if current:
                sections.append((titles[-1] if titles else "", current))
            current = [block]
            titles.append(heading.group(2).strip())
        else:
            current.append(block)
    if current:
        sections.append((titles[-1] if titles else "", current))
    if not sections:
        return blocks
    lookup = {title: items for title, items in sections}
    ordered: list[list[str]] = []
    used: set[str] = set()
    for wanted in section_order:
        for title in titles:
            if title in used:
                continue
            if wanted in title or title in wanted:
                ordered.append(lookup[title])
                used.add(title)
                break
    for title in titles:
        if title not in used:
            ordered.append(lookup[title])
            used.add(title)
    return [block for section in ordered for block in section]


def apply_paragraph_patch(
    before_content: str,
    payload: dict[str, Any],
    *,
    task: str = "",
) -> PatchResult:
    """应用 paragraph_id Patch：逐条校验 → 应用 → 结构校验 → 失败整批回滚。"""
    snapshot = (before_content or "").replace("\r\n", "\n")
    nodes = index_paragraphs(snapshot)
    ids_in_order = [node.paragraph_id for node in nodes]
    node_by_id = {node.paragraph_id: node for node in nodes}
    id_by_text = {node.text: node.paragraph_id for node in nodes}
    working: list[dict[str, Any]] = [
        {"id": node.paragraph_id, "text": node.text} for node in nodes
    ]
    accepted: list[dict[str, Any]] = []
    rejected: list[PatchIssue] = []
    edited_ids: set[str] = set()
    deleted_ids: set[str] = set()
    reordered = False
    edits = payload.get("edits")
    if not isinstance(edits, list) or not edits:
        return PatchResult(
            content=snapshot,
            rejected=[PatchIssue(code="no_edits", message="模型未返回任何局部编辑，原文保持不变")],
            snapshot=snapshot,
            paragraph_ids=ids_in_order,
        )

    def _find(paragraph_id: str) -> int:
        return next(
            (index for index, item in enumerate(working) if item["id"] == paragraph_id),
            -1,
        )

    shifted = _shifted_heading_edits(edits, node_by_id)
    if len(shifted) >= 2:
        issue = PatchIssue(
            code="heading_edits_shifted",
            message=(
                "标题改写整体错位：第 "
                + "、".join(f"{first} 条 after 命中第 {other} 条标题原文" for first, other in shifted[:3])
                + "，标题会与正文错开，整批拒绝"
            ),
            severity="blocker",
        )
        return PatchResult(
            content=snapshot,
            accepted=[],
            rejected=[issue],
            issues=[issue],
            rolled_back=True,
            snapshot=snapshot,
            paragraph_ids=ids_in_order,
        )

    total_chars = sum(len(block) for block in split_blocks(snapshot))
    delete_char_budget = int(total_chars * MAX_DELETE_RATIO)
    delete_block_budget = max(
        MIN_DELETE_BLOCK_BUDGET, int(len(nodes) * MAX_DELETE_BLOCK_RATIO)
    )
    deleted_chars = 0
    deleted_blocks = 0
    duplicate_signatures = _duplicates(split_blocks(snapshot))

    seen_ids: dict[str, int] = {}
    for edit_index, raw_edit in enumerate(edits, start=1):
        if not isinstance(raw_edit, dict):
            rejected.append(
                PatchIssue(
                    code="invalid_edit",
                    message=f"第 {edit_index} 条编辑不是对象，已跳过",
                    location=f"编辑 {edit_index}",
                )
            )
            continue
        operation = _normalize_op(raw_edit)
        paragraph_id = str(
            raw_edit.get("paragraph_id") or raw_edit.get("id") or ""
        ).strip()
        after = _after_text(raw_edit)
        reason = str(raw_edit.get("reason") or "").strip()

        if operation not in ALLOWED_OPS:
            rejected.append(
                PatchIssue(
                    code="invalid_operation",
                    message=f"不支持的编辑操作：{operation}",
                    paragraph_id=paragraph_id,
                )
            )
            continue
        if operation in NOOP_OPS:
            accepted.append(
                {
                    "operation": "no_change",
                    "paragraph_id": paragraph_id,
                    "reason": reason or "无需修改",
                }
            )
            continue
        if operation in REORDER_OPS:
            order = raw_edit.get("section_order") or raw_edit.get("sections") or []
            if isinstance(order, str):
                order = [item.strip() for item in re.split(r"[,，>→/]", order) if item.strip()]
            if not isinstance(order, list) or not order:
                rejected.append(
                    PatchIssue(
                        code="missing_section_order",
                        message="章节重排缺少 section_order，未应用",
                    )
                )
                continue
            blocks = [item["text"] for item in working]
            reordered_blocks = _reorder_blocks(blocks, [str(item) for item in order])
            if reordered_blocks != blocks:
                reordered = True
                accepted.append(
                    {
                        "operation": "reorder_sections",
                        "paragraph_id": "",
                        "reason": reason or "调整章节顺序",
                    }
                )
            working = [
                {"id": id_by_text.get(block), "text": block} for block in reordered_blocks
            ]
            continue

        if operation in INSERT_OPS:
            anchor_id = paragraph_id or str(
                raw_edit.get("anchor_paragraph_id") or ""
            ).strip()
            if not after:
                rejected.append(
                    PatchIssue(
                        code="empty_content",
                        message="插入操作缺少 after 内容，已跳过",
                        paragraph_id=anchor_id,
                    )
                )
                continue
            position = (
                "before"
                if operation == "insert_before"
                or str(raw_edit.get("position") or "").lower() == "before"
                else "after"
            )
            if anchor_id:
                anchor = _find(anchor_id)
                if anchor < 0:
                    rejected.append(
                        PatchIssue(
                            code="unknown_paragraph",
                            message=f"插入锚点 {anchor_id} 不存在，已跳过",
                            paragraph_id=anchor_id,
                        )
                    )
                    continue
                insert_at = anchor if position == "before" else anchor + 1
            else:
                insert_at = len(working)
            new_blocks = [
                part.strip() for part in re.split(r"\n\s*\n+", after) if part.strip()
            ]
            if not new_blocks:
                rejected.append(
                    PatchIssue(
                        code="empty_content",
                        message="插入内容为空，已跳过",
                        paragraph_id=anchor_id,
                    )
                )
                continue
            if any(classify_block(block)[0] == "heading" for block in new_blocks):
                rejected.append(
                    PatchIssue(
                        code="insert_heading_rejected",
                        message="不允许通过插入操作新增 Markdown 标题，已跳过",
                        paragraph_id=anchor_id,
                    )
                )
                continue
            for offset, block in enumerate(new_blocks):
                working.insert(insert_at + offset, {"id": None, "text": block})
            accepted.append(
                {
                    "operation": "insert",
                    "paragraph_id": anchor_id,
                    "position": position,
                    "after": after,
                    "reason": reason,
                }
            )
            continue

        # replace / delete / rewrite_heading：必须指向已存在的段落
        if not paragraph_id:
            rejected.append(
                PatchIssue(
                    code="missing_paragraph_id",
                    message="缺少 paragraph_id，无法定位目标段落，已跳过",
                )
            )
            continue
        if paragraph_id in seen_ids:
            return PatchResult(
                content=snapshot,
                accepted=[],
                rejected=[
                    *rejected,
                    PatchIssue(
                        code="duplicate_paragraph_edit",
                        message=(
                            f"同一段落 {paragraph_id} 被重复编辑"
                            f"（编辑 {seen_ids[paragraph_id]} 与 {edit_index}），整批回滚"
                        ),
                        paragraph_id=paragraph_id,
                        severity="blocker",
                    ),
                ],
                issues=[
                    PatchIssue(
                        code="duplicate_paragraph_edit",
                        message=f"同一段落 {paragraph_id} 被重复编辑，拒绝本次 Patch",
                        paragraph_id=paragraph_id,
                        severity="blocker",
                    )
                ],
                rolled_back=True,
                snapshot=snapshot,
                paragraph_ids=ids_in_order,
            )
        target = _find(paragraph_id)
        if target < 0:
            rejected.append(
                PatchIssue(
                    code="unknown_paragraph",
                    message=f"段落 {paragraph_id} 不存在，已跳过",
                    paragraph_id=paragraph_id,
                )
            )
            continue
        seen_ids[paragraph_id] = edit_index
        node = node_by_id[paragraph_id]
        current_text = working[target]["text"]

        if node.kind == "heading" and operation not in HEADING_OPS:
            rejected.append(
                PatchIssue(
                    code="heading_protected",
                    message=(
                        f"{paragraph_id} 是 Markdown 标题，只能用 rewrite_heading 改写标题文本，"
                        "不允许改写/删除标题块"
                    ),
                    paragraph_id=paragraph_id,
                )
            )
            continue

        if operation in DELETE_OPS:
            if node.kind in {"heading", "code"}:
                rejected.append(
                    PatchIssue(
                        code="protected_block_delete",
                        message=f"不允许删除 {node.kind} 块（{paragraph_id}）",
                        paragraph_id=paragraph_id,
                    )
                )
                continue
            # 删除预算：真正的重复段落允许删除，其他删除受字数/条数预算限制
            signature = _block_signature(current_text)
            is_duplicate = duplicate_signatures.get(signature, 0) >= 2
            # 图片/引用段落不走删除预算：交给结构校验直接整批回滚
            carries_marker = bool(IMAGE_RE.search(current_text) or LINK_RE.search(current_text))
            if not is_duplicate and not carries_marker and (
                deleted_chars + len(current_text) > delete_char_budget
                or deleted_blocks + 1 > delete_block_budget
            ):
                rejected.append(
                    PatchIssue(
                        code="delete_budget_exceeded",
                        message=(
                            f"删除量超出单次预算（已删 {deleted_blocks} 段 / {deleted_chars} 字，"
                            f"上限 {delete_block_budget} 段 / {delete_char_budget} 字），"
                            f"保留段落 {paragraph_id}"
                        ),
                        paragraph_id=paragraph_id,
                    )
                )
                continue
            if not is_duplicate:
                deleted_chars += len(current_text)
                deleted_blocks += 1
            working.pop(target)
            deleted_ids.add(paragraph_id)
            accepted.append(
                {
                    "operation": "delete",
                    "paragraph_id": paragraph_id,
                    "before": current_text,
                    "reason": reason,
                }
            )
            continue

        if not after:
            rejected.append(
                PatchIssue(
                    code="empty_content",
                    message=f"段落 {paragraph_id} 的 after 为空，拒绝把段落清空",
                    paragraph_id=paragraph_id,
                )
            )
            continue
        if operation in HEADING_OPS:
            new_heading = HEADING_RE.match(after)
            if not new_heading:
                rejected.append(
                    PatchIssue(
                        code="heading_level_changed",
                        message="rewrite_heading 的 after 必须是同样层级的 Markdown 标题",
                        paragraph_id=paragraph_id,
                    )
                )
                continue
            if len(new_heading.group(1)) != node.level:
                rejected.append(
                    PatchIssue(
                        code="heading_level_changed",
                        message=(
                            f"标题层级从 {'#' * node.level} 变成 {new_heading.group(1)}，"
                            "不允许改变标题层级"
                        ),
                        paragraph_id=paragraph_id,
                    )
                )
                continue
            working[target] = {"id": paragraph_id, "text": after}
            edited_ids.add(paragraph_id)
            accepted.append(
                {
                    "operation": "rewrite_heading",
                    "paragraph_id": paragraph_id,
                    "before": current_text,
                    "after": after,
                    "reason": reason,
                }
            )
            continue

        new_blocks = [part.strip() for part in re.split(r"\n\s*\n+", after) if part.strip()]
        if not new_blocks:
            rejected.append(
                PatchIssue(
                    code="empty_content",
                    message=f"段落 {paragraph_id} 的修改内容为空，已跳过",
                    paragraph_id=paragraph_id,
                )
            )
            continue
        if any(classify_block(block)[0] == "heading" for block in new_blocks):
            rejected.append(
                PatchIssue(
                    code="heading_insert_rejected",
                    message="正文修改不允许夹带新的 Markdown 标题",
                    paragraph_id=paragraph_id,
                )
            )
            continue
        working[target : target + 1] = [{"id": paragraph_id, "text": block} for block in new_blocks]
        edited_ids.add(paragraph_id)
        accepted.append(
            {
                "operation": "split" if len(new_blocks) > 1 else "replace",
                "paragraph_id": paragraph_id,
                "before": current_text,
                "after": after,
                "reason": reason,
            }
        )

    content = join_blocks([item["text"] for item in working])
    issues = validate_patch_structure(
        snapshot,
        content,
        edited_ids=edited_ids,
        deleted_ids=deleted_ids,
    )
    if reordered:
        # 章节重排是显式授权操作：标题顺序可变，但层级与数量必须一致
        issues = [
            issue
            for issue in issues
            if issue.code not in {"heading_level_changed", "paragraph_lost"}
        ]
        before_sorted = sorted(_heading_levels(split_blocks(snapshot)))
        after_sorted = sorted(_heading_levels(split_blocks(content)))
        if before_sorted != after_sorted:
            issues.append(
                PatchIssue(
                    code="heading_removed",
                    message="章节重排不得删除或改变标题层级",
                    severity="blocker",
                )
            )
    blockers = [issue for issue in issues if issue.severity == "blocker"]
    if blockers:
        return PatchResult(
            content=snapshot,
            accepted=[],
            rejected=[*rejected, *blockers],
            issues=blockers,
            rolled_back=True,
            snapshot=snapshot,
            paragraph_ids=ids_in_order,
        )
    return PatchResult(
        content=content,
        accepted=accepted,
        rejected=rejected,
        issues=issues,
        rolled_back=False,
        snapshot=snapshot,
        paragraph_ids=[node.paragraph_id for node in index_paragraphs(content)],
    )


def changed_paragraph_ids(before: str, after: str) -> tuple[set[str], set[str]]:
    """按块级 diff 推断「被改写」与「被解释掉」的段落 id。

    旧协议（返回整篇 content）没有逐段声明，只能在块级对比里找变化：
    - 被改写/替换的段落 → edited；
    - 消失的段落只有在同一批改动里存在改写时才算「有意删除」，
      否则保留在 paragraph_lost 里拒绝（防止整段被静默吞掉）。
    """
    before_nodes = index_paragraphs(before)
    before_signatures = [_block_signature(node.text) for node in before_nodes]
    after_signatures = [_block_signature(block) for block in split_blocks(after)]
    matcher = difflib.SequenceMatcher(
        a=before_signatures, b=after_signatures, autojunk=False
    )
    edited: set[str] = set()
    deleted: set[str] = set()
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        ids = {before_nodes[index].paragraph_id for index in range(i1, i2)}
        if tag == "replace":
            edited |= ids
        elif tag == "delete":
            deleted |= ids
    explained = deleted if edited else set()
    return edited, explained
