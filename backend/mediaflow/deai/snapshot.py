"""FactSnapshot（第四节）：事实保护。

提取文章中的数字/日期/版本号/代码/命令/链接/图片/标题结构/引用，
修订后比对——任何数据丢失、数字变化、链接变化、代码变化都标记失败，
不自动覆盖原始文章。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from mediaflow.quality.internal_fact_id import INTERNAL_FACT_ID_RE

_NUMBER_RE = re.compile(
    r"(?<![\w.])(\d[\d,]*(?:\.\d+)?(?:%|万|亿|k|K|M|GB|MB|KB|ms|s|min|h|x|倍|元|美元)?)"
)
_VERSION_RE = re.compile(r"\bv\d+(?:\.\d+)+\b")
_DATE_RE = re.compile(r"\b\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?\b")
_URL_RE = re.compile(r"https?://[^\s)>\]\"']+")
# 许可证是硬事实：不能把 MIT 改成 Apache，也不能在润色时凭空加入许可证。
_LICENSE_RE = re.compile(
    r"(?<![A-Za-z])(?:MIT|Apache(?:[- ]2\.0)?|GPL-?[23](?:\.\d)?|LGPL-?[23](?:\.\d)?|"
    r"AGPL-?3(?:\.\d)?|BSD-[23]-Clause|MPL-2\.0|ISC|Unlicense|CC-BY-(?:4\.0|SA-4\.0))(?![A-Za-z])",
    re.IGNORECASE,
)


def _split_code_blocks(text: str) -> tuple[list[str], str]:
    """拆出 ``` 围栏代码块（原样保留），返回 (代码块列表, 剩余文本)。"""
    blocks: list[str] = []

    def _collect(match: re.Match) -> str:
        blocks.append(match.group(2).rstrip())
        return "\n"

    remaining = re.sub(r"```(\w*)\n([\s\S]*?)```", _collect, text or "")
    return blocks, remaining


@dataclass
class FactSnapshot:
    numbers: list[str] = field(default_factory=list)          # 有序去重
    versions: list[str] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    code_blocks: list[str] = field(default_factory=list)
    inline_code: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    licenses: list[str] = field(default_factory=list)
    headings: list[str] = field(default_factory=list)          # 含层级（## x）
    tables: int = 0
    blockquotes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> FactSnapshot:
        return cls(
            numbers=list(data.get("numbers") or []),
            versions=list(data.get("versions") or []),
            dates=list(data.get("dates") or []),
            urls=list(data.get("urls") or []),
            images=list(data.get("images") or []),
            code_blocks=list(data.get("code_blocks") or []),
            inline_code=list(data.get("inline_code") or []),
            commands=list(data.get("commands") or []),
            licenses=list(data.get("licenses") or []),
            headings=list(data.get("headings") or []),
            tables=int(data.get("tables") or 0),
            blockquotes=list(data.get("blockquotes") or []),
        )


def extract_snapshot(text: str) -> FactSnapshot:
    text = text or ""
    code_blocks, remaining = _split_code_blocks(text)

    numbers: list[str] = []
    # 内部 fact ID（fact-13）里的数字不是事实数据，提取数字前先屏蔽，避免被当作硬数字保护。
    numeric_text = INTERNAL_FACT_ID_RE.sub(" ", remaining)
    for match in _NUMBER_RE.finditer(numeric_text):
        token = match.group(1)
        if token and token not in numbers and not re.fullmatch(r"\d", token):
            numbers.append(token)

    inline_code = []
    for match in re.finditer(r"`([^`\n]+)`", remaining):
        token = match.group(1).strip()
        if token and token not in inline_code:
            inline_code.append(token)

    headings = [
        line.strip()
        for line in remaining.split("\n")
        if re.match(r"^#{1,4}\s+\S", line.strip())
    ]

    tables = len(
        [
            block
            for block in re.findall(r"(?:^\|.*\|\s*$\n?)+", remaining, re.MULTILINE)
            if block.count("\n") >= 1 or "|" in block
        ]
    )

    blockquotes = [
        line[2:].strip()[:120]
        for line in remaining.split("\n")
        if line.strip().startswith("> ")
    ][:20]

    images = re.findall(r"!\[[^\]]*\]\((https?://[^)]+)\)", remaining)

    return FactSnapshot(
        numbers=numbers[:200],
        versions=[m.group(0) for m in _VERSION_RE.finditer(remaining)][:50],
        dates=[m.group(0) for m in _DATE_RE.finditer(remaining)][:50],
        urls=[m.group(0) for m in _URL_RE.finditer(remaining)][:100],
        images=images[:50],
        code_blocks=code_blocks[:50],
        inline_code=inline_code[:150],
        commands=[
            line.removeprefix("$ ").strip()
            for line in remaining.split("\n")
            if line.strip().startswith("$ ")
        ][:30],
        licenses=list(dict.fromkeys(
            re.sub(r"\s+", " ", match.group(0)).strip()
            for match in _LICENSE_RE.finditer(remaining)
        ))[:30],
        headings=headings[:80],
        tables=tables,
        blockquotes=blockquotes,
    )


def compare_snapshots(
    before: FactSnapshot,
    after: FactSnapshot,
    *,
    allow_structure: bool = False,
    allow_tables: bool = False,
    allow_blockquotes: bool = False,
) -> tuple[bool, list[str], list[str]]:
    """比对修订前后快照。返回 (是否通过, 失败列表, 警告列表)。

    默认严格保护标题层级/表格/引用；项目推荐的整体结构重组可显式允许这些结构变化，
    但数字、版本号、许可证、链接、图片、代码与命令等事实始终严格比对。
    """
    failures: list[str] = []
    warnings: list[str] = []

    def _missing(label: str, before_list: list[str], after_list: list[str]) -> None:
        after_set = set(after_list)
        for item in before_list:
            if item not in after_set:
                failures.append(f"{label}丢失: {item[:80]}")

    _missing("数字", before.numbers, after.numbers)
    _missing("版本号", before.versions, after.versions)
    _missing("日期", before.dates, after.dates)
    _missing("链接", before.urls, after.urls)
    _missing("图片", before.images, after.images)
    _missing("代码块", before.code_blocks, after.code_blocks)
    _missing("行内代码", before.inline_code, after.inline_code)
    _missing("命令", before.commands, after.commands)
    before_licenses = {item.lower() for item in before.licenses}
    after_licenses = {item.lower() for item in after.licenses}
    for item in before.licenses:
        if item.lower() not in after_licenses:
            failures.append(f"许可证丢失或变化: {item[:80]}")
    for item in after.licenses:
        if item.lower() not in before_licenses:
            failures.append(f"新增或改变许可证: {item[:80]}")
    if not allow_blockquotes:
        _missing("引用内容", before.blockquotes, after.blockquotes)

    if not allow_tables and before.tables != after.tables:
        failures.append(f"表格数量变化: {before.tables} -> {after.tables}")

    # 标题层级保护（第五节）：各级数量一致、顺序非空；重组模式可显式放行
    if not allow_structure:
        before_levels: dict[int, int] = {}
        after_levels: dict[int, int] = {}
        for heading in before.headings:
            level = len(heading) - len(heading.lstrip("#"))
            before_levels[level] = before_levels.get(level, 0) + 1
        for heading in after.headings:
            level = len(heading) - len(heading.lstrip("#"))
            after_levels[level] = after_levels.get(level, 0) + 1
        if before_levels != after_levels:
            failures.append(f"标题层级结构变化: {before_levels} -> {after_levels}")

    # 新增数字告警（AI 不应新增数据；放宽为警告而非失败——改写可能合理展开）
    before_set = set(before.numbers)
    added = [token for token in after.numbers if token not in before_set]
    if added:
        warnings.append(f"新增数字（请人工确认）: {', '.join(added[:8])}")
    if len(after.code_blocks) > len(before.code_blocks):
        warnings.append("新增了代码块（请人工确认）")

    return (not failures), failures, warnings


def line_diff(before: str, after: str) -> list[dict]:
    """分段 Diff（difflib 行级 opcodes），供前端渲染修改前后对照。

    equal 段不压缩——apply 单段修改时按分段无歧义重建。
    """
    import difflib

    before_lines = (before or "").split("\n")
    after_lines = (after or "").split("\n")
    matcher = difflib.SequenceMatcher(a=before_lines, b=after_lines, autojunk=False)
    segments: list[dict] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        segments.append({
            "op": tag,
            "before": before_lines[i1:i2],
            "after": after_lines[j1:j2],
        })
    return segments


class FactGuardError(Exception):
    """事实保护检查失败：携带比对详情与修订稿（不自动应用）。

    前端展示差异后由用户决定（拒绝或人工处理）。
    """

    def __init__(self, fact_check: dict, rewritten: str):
        self.fact_check = fact_check
        self.rewritten = rewritten
        summary = "；".join(fact_check.get("failures", [])[:5])
        super().__init__(f"事实保护检查未通过：{summary}")
