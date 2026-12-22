"""Editorial Revision 的独立编辑任务定义。

每个任务只做一件事，独立调用模型并返回修改范围与原因；
修订失败时只回退破坏事实的段落，不回退整篇文章。
"""

from __future__ import annotations

from typing import Any

EDITORIAL_TASKS: tuple[dict[str, str], ...] = (
    {
        "key": "structure_optimization",
        "label": "结构优化",
        "instruction": (
            "只优化章节内部与章节之间的逻辑结构、过渡和论证顺序；保留所有 ## 小标题及章节顺序，"
            "不新增或删除章节。必须返回每个修改的段落/范围与原因。"
        ),
    },
    {
        "key": "language_polish",
        "label": "语言润色",
        "instruction": (
            "只润色语言：删除官话套话、模板化转折和审稿式语言，让句子更像作者对读者说话；"
            "不得改变事实、数字、单位、比较对象、来源限定、结论强度或否定语义。"
        ),
    },
    {
        "key": "deduplication",
        "label": "重复内容清理",
        "instruction": (
            "删除重复解释同一个问题的句子和段落，合并重复结论；保留包含关键事实的段落，"
            "不要为了去重删除数字、证据或来源限定。"
        ),
    },
    {
        "key": "title_optimization",
        "label": "标题优化",
        "instruction": (
            "优化文章标题与各章节小标题，使其更具体、更有阅读吸引力且不做标题党；"
            "不得包含正文和证据之外的新数字或新事实。返回修改后的 title 以及标题修改范围与原因。"
        ),
    },
    {
        "key": "paragraph_splitting",
        "label": "段落拆分",
        "instruction": (
            "按平台阅读习惯拆分过长段落，让每段聚焦一个要点；不改变事实与章节顺序，"
            "不删除任何关键事实句。返回段落拆分范围与原因。"
        ),
    },
    {
        "key": "author_style_application",
        "label": "作者风格应用",
        "instruction": (
            "按作者档案与已批准范文规则调整表达（语气、自称、句长、常用词、标题习惯等）；"
            "严格遵守风格优先级和冲突诊断；不得改动事实与证据限定。"
        ),
    },
    {
        "key": "platform_formatting",
        "label": "平台排版",
        "instruction": (
            "按目标平台规范调整标题层级、段落长度、Emoji、Markdown 格式与移动端阅读体验；"
            "不改变文章事实、作者口吻和章节结构。"
        ),
    },
)


def task_by_key(key: str) -> dict[str, str] | None:
    return next((task for task in EDITORIAL_TASKS if task["key"] == key), None)


def task_history_text(task_results: list[Any]) -> str:
    if not task_results:
        return "（尚无已完成任务）"
    lines: list[str] = []
    for item in task_results:
        task = getattr(item, "task", "") or (item.get("task") if isinstance(item, dict) else "")
        label = getattr(item, "label", "") or (item.get("label") if isinstance(item, dict) else "")
        status = getattr(item, "status", "") or (
            item.get("status") if isinstance(item, dict) else ""
        )
        lines.append(f"- {label or task}（{task}）：{status}")
    return "\n".join(lines)
