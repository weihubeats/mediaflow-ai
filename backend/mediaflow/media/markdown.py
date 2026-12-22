"""Markdown 块切分工具（发布/图片校验共用）。"""

from __future__ import annotations


def split_markdown_blocks(text: str) -> list[str]:
    """按空行切分 Markdown 块，代码块/引用块作为整体保留（用于按章节选素材）。"""
    lines = (text or "").splitlines()
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    fence_char = ""

    def flush() -> None:
        if current:
            block = "\n".join(current).strip()
            if block:
                blocks.append(block)
            current.clear()

    for line in lines:
        stripped = line.strip()
        if in_fence:
            current.append(line)
            if (
                stripped.startswith(fence_char)
                and len(stripped) >= 3
                and set(stripped) == {fence_char}
            ):
                in_fence = False
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush()
            in_fence = True
            fence_char = stripped[0]
            current.append(line)
            continue
        if not stripped:
            flush()
        else:
            current.append(line)
    flush()
    return blocks
