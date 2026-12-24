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
            "按段落优化文章结构：可调整章节顺序、合并重复章节内容、重写开头与结尾、优化章节标题，"
            "让文章从场景/问题进入、用证据支撑判断、以明确结论收束；不得删除关键事实或新增事实。"
            "优先用 edits 按段落返回修改，并在每条 edit 中写清修改范围与原因；每次修改记录 before/after。"
        ),
    },
    {
        "key": "language_polish",
        "label": "语言润色",
        "instruction": (
            "按段落润色语言：删除官话套话、模板化转折、审稿式语言和机械重复的“项目方声称/据项目方称/"
            "未经独立验证”；按分层来源策略自然交代来源（项目 README 介绍、源码显示等），"
            "同一来源连续引用依托上下文，不改变事实、数字、单位、比较对象、来源归属、结论强度或否定语义。"
        ),
    },
    {
        "key": "deduplication",
        "label": "重复内容清理",
        "instruction": (
            "按段落删除重复观点、重复结论和重复 caveat，合并重复解释同一问题的段落；"
            "保留包含关键事实的段落，不要为了去重删除数字、证据或来源归属；"
            "同一观点在多个章节出现时只保留信息增量最高的一处。"
        ),
    },
    {
        "key": "title_optimization",
        "label": "标题优化",
        "instruction": (
            "优化文章标题与各章节小标题（可改写、合并或重排小标题），使其更具体、更有阅读吸引力且不做标题党；"
            "不得包含正文和证据之外的新数字或新事实。返回修改后的 title 以及标题修改范围与原因。"
        ),
    },
    {
        "key": "paragraph_splitting",
        "label": "段落拆分",
        "instruction": (
            "按平台阅读习惯拆分过长段落，让每段聚焦一个要点；允许合并过短的重复段落，"
            "但不改变事实与来源归属，不删除任何关键事实句。返回段落拆分范围与原因与 before/after。"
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


QUICK_TAKE_TASKS: tuple[dict[str, str], ...] = (
    {
        "key": "structure_cohesion",
        "label": "结构收束",
        "instruction": (
            "全文通读后收束结构：合并内容重复或只有一句话的小节，删除“上一章/下一章/本章/我会放到"
            "下一章讲/往下看”这类结构说明句，让每个小节都有独立信息量；不得删除数字、事实与来源归属，"
            "不得新增事实。只用 edits 提交需要修改的段落。"
        ),
    },
    {
        "key": "density_language",
        "label": "密度与语言",
        "instruction": (
            "把每个段落压到 1-2 句、优先短句；删除堆叠的来源限定（同一来源只保留首次交代）、"
            "模板化转折与审稿口吻，改用具体事实、动作与判断；不得改变数字、单位、比较对象与结论强度。"
        ),
    },
    {
        "key": "title_hook",
        "label": "标题与开头结尾",
        "instruction": (
            "只优化文章标题、第一段与最后一段：标题具体有信息量、不做标题党；开头三行内给出读者痛点"
            "与本文要回答的问题；结尾给出明确判断与适用边界。不得改写正文小节标题，不得新增事实。"
        ),
    },
)


def tasks_for_profile(profile_key: str) -> tuple[dict[str, str], ...]:
    if (profile_key or "").strip().lower() == "quick_take":
        return QUICK_TAKE_TASKS
    return EDITORIAL_TASKS
