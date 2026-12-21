"""独立 Editorial Quality Review：文章编辑质量审查（确定性，无模型调用）。

与 technical_review（事实/证据审查）刻意分离：本模块回答的是「文章作为一篇
技术文章是否站得住」，而不是重复做 claim 事实核验。审查维度：

1. 章节重复：跨章节重复观点/同一结论反复解释，区分合理前后呼应（有回指且带来
   新信息）与无意义重复；给出章节重复度。
2. 信息增量：每章是否带来新事实、源码发现、技术分析或独立判断；只有改写/复述
   的章节判为低信息增量并给出评分。
3. 论证质量：结论论据是否充分、相关性是否被写成因果、推测是否写成事实、是否
   存在未解决的前后矛盾。
4. 文章完整性：未完成句子、未闭合 Markdown 结构、失效/格式错误链接、参考来源
   无法对应正文结论。
5. AI 模板化表达：重复章节开头/转折句/总结句、每章机械观点总结结构、无信息量
   过渡句。
6. 编辑修订：输出定位到段落/行号的 required_revisions（merge/delete/add_info/
   complete/fix_* 等），明确禁止仅做同义词替换、禁止破坏技术准确性。

所有规则确定性可离线单测；报告输出 chapter_repetition_degree、information_increment
score、argumentation、ai_template_expressions、completeness、required_revisions /
must_fix_paragraphs。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any
from urllib.parse import urlparse

from mediaflow.pipeline.article_types import (
    article_type_content_checks,
    article_type_label,
    normalize_article_type,
    quality_review_profile_for,
    review_checklist_for,
)
from mediaflow.pipeline.author_voice import author_style_metrics
from mediaflow.pipeline.claims import CAUSAL_MARKERS, CERTAINTY_MARKERS, HEDGE_MARKERS
from mediaflow.pipeline.platform_style import analyze_platform_reading_experience

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])|\n+")
_FENCE_RE = re.compile(r"^(```+|~~~+)")
_LINK_RE = re.compile(r"(!?)\[([^\]]*)\]\(([^)]*)\)")
_BROKEN_LINK_RE = re.compile(r"\[[^\]\n]{1,120}\]\([^)\n]*$")
_REFERENCE_HEADING_RE = re.compile(r"参考来源|参考资料|References?", re.IGNORECASE)
_NUM_RE = re.compile(
    r"\d+(?:\.\d+)?(?:%|％|倍|ms|毫秒|秒|s|QPS|TPS|GB|MB|KB|个|条|次|人|行)?",
    re.IGNORECASE,
)
_IDENTIFIER_RE = re.compile(
    r"`([^`\n]{2,80})`|([\w./-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|rb|php|sh|yaml|yml|json|toml|md))"
    r"|([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)"
)
_PATH_RE = re.compile(
    r"(?<![\w/])(?:[\w.-]+/)+[\w.-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|rb|php|sh|yaml|yml|json|toml|md)"
)
_CODE_FENCE_LINE_RE = re.compile(r"^(```|~~~)")
_PURE_TRANSITION_RE = re.compile(
    r"^(?:此外|同时|另外|接下来|然后|最后|总的来说|综上所述|总而言之|值得注意的是|"
    r"需要指出的是|不难发现|由此可见|换句话说|也就是说|这意味着|从某种程度上说|"
    r"不可否认|众所周知)[，,。：:；;]*$"
)
_TRANSITION_START_RE = re.compile(
    r"^(?:首先|其次|再次|最后|此外|同时|另外|接下来|然后|与此同时|值得注意的是|"
    r"需要指出的是|不可否认|众所周知|总的来说|综上所述|总而言之|换句话说|也就是说|"
    r"不难发现|由此可见|从[^，。；\n]{1,10}来看|随着[^，。；\n]{1,24}(?:的发展|兴起|普及)|"
    r"在当今|本章将|本节将|下面我们|接下来我们)"
)
_DANGLING_END_RE = re.compile(
    r"(?:[，,、：:；;—\-]|\.\.\.|…|"
    r"(?:例如|比如|包括|以及|和|与|或者?|但是?|然而|因此|所以|从而|其中|如下|"
    r"如下所示|这说明|这表明|这意味着|说明|表明|意味着|证明|待补充|待完善|待确定|"
    r"待续|还需要进一步|需要进一步|将在下一|详见下文|接下来|为了|由于|因为))$"
)
_FIXED_EXPRESSIONS = (
    "首先", "其次", "最后", "综上所述", "总而言之", "总的来说", "值得注意的是",
    "换句话说", "也就是说", "与此同时", "不难发现", "由此可见", "这意味着",
    "核心逻辑在于", "真正的问题是", "需要指出的是", "从某种意义上说",
)
_ANALYSIS_MARKERS = (
    "因为", "由于", "所以", "因此", "意味着", "取决于", "相比", "不同于", "优势",
    "代价", "权衡", "取舍", "边界", "局限", "风险", "实现上", "调用链", "源码",
    "设计", "架构", "性能", "测试", "数据", "函数", "模块", "接口", "问题在于",
    "关键在于", "原因在于",
)
_JUDGMENT_MARKERS = (
    "我认为", "我的判断", "作者认为", "判断", "结论是", "更适合", "不适合",
    "值得", "不值得", "取舍", "应该", "不应该", "取决于", "关键在于", "问题在于",
    "优势在于", "风险在于", "代价是", "本质上",
)
_PROJECT_VALUE_MARKERS = (
    "定位", "解决", "问题", "场景", "适合", "不适合", "值得", "建议", "推荐",
    "亮点", "卖点", "核心能力", "使用", "安装", "上手", "成本", "限制", "边界",
    "先等等", "判断", "对比", "帮你", "找不到", "搜不到", "翻半天", "效率",
)
_STRONG_CONCLUSION_MARKERS = (
    "因此", "所以", "可见", "由此", "这说明", "这表明", "这意味着", "说明",
    "证明", "表明", "结论是", "关键在于", "核心在于", "归根结底", "可以确定",
    "显然", "必然", "一定", "优于", "更适合", "不适合",
)
_EVIDENCE_SUPPORT_MARKERS = (
    "源码中", "源码显示", "源码实现", "源码里", "源代码", "代码中", "代码显示",
    "函数实现", "调用链", "测试结果", "测试显示", "基准测试", "benchmark",
    "实测", "数据显示", "结果显示", "日志", "接口返回", "根据文档", "项目文档",
)
_SPECULATION_MARKERS = (
    "可能", "或许", "似乎", "推测", "推断", "估计", "大概率", "也许", "应该是",
    "想必", "疑似", "看起来",
)
_SPECULATION_CERTAINTY_MARKERS = (
    "一定", "必然", "确定", "显然", "证明", "可见", "肯定", "无疑", "毫无疑问",
    "毋庸置疑", "就是", "说明", "表明",
)
_CALLBACK_MARKERS = (
    "如前文", "前文", "前面", "上文", "上一节", "之前提到", "前面提到", "前文已",
    "回到", "呼应", "正如前", "第", "回顾", "再次提到", "前面讨论",
    "as discussed", "as mentioned", "previously",
)
_CORRELATION_MARKERS = (
    "相关", "关联", "伴随", "随着", "一起", "同步", "正比",
    "correlation", "correlated",
)
_UNFINISHED_WORDS = (
    "例如", "比如", "包括", "以及", "但是", "然而", "因此", "所以", "其中",
    "如下", "这说明", "这表明", "这意味着", "还", "待续", "待补充", "TODO", "TBD",
)
_CONTRADICTION_PAIRS = (
    (
        ("未实现", "尚未实现", "没有实现", "不支持", "尚未支持", "未提供", "无法", "不能"),
        ("已实现", "已经实现", "已支持", "完全支持", "支持所有", "所有场景", "生产可用"),
    ),
    (
        ("仅支持", "只支持", "局限于", "单一"),
        ("支持所有", "全部支持", "任意场景", "任意规模", "所有场景"),
    ),
    (
        ("尚未验证", "未核实", "不确定", "未知", "待验证"),
        ("已经确认", "已证实", "显然", "一定", "确定"),
    ),
)
_STOP_SUBJECTS = {
    "文章", "项目", "系统", "这个", "一个", "我们", "可以", "能够", "已经", "需要",
    "因为", "所以", "因此", "但是", "然而", "如果", "没有", "不是", "只是", "以及",
    "进行", "通过", "使用", "支持", "实现", "功能", "问题", "方面", "情况", "时候",
}

# ---------------------------------------------------------------------------
# 项目推荐专属编辑质量标准（仍属于 Editorial Quality Review，不另起检测系统）
# ---------------------------------------------------------------------------
_PROJECT_PAIN_MARKERS = (
    "痛点", "麻烦", "卡住", "翻半天", "找不到", "搜不到", "散落", "东一块西一块",
    "来回切换", "切换多个", "切半天", "来回找", "存过", "资料一多", "每次找",
    "还在为", "总在", "找不到东西", "手工整理", "整理到崩溃", "费劲", "难受",
    "你有没有", "你有没有这种", "是不是也", "开发者的日常",
)
_PROJECT_POSITIONING_MARKERS = (
    "是一个", "是一款", "定位", "面向", "目标用户", "目标读者", "解决", "用于",
    "致力于", "旨在", "帮你", "开源项目", "知识库", "工具", "平台", "系统",
)
_PROJECT_CAPABILITY_MARKERS = (
    "支持", "多模态", "插件", "API", "搜索", "检索", "索引", "协作", "部署",
    "集成", "分析", "生成", "管理", "同步", "导出", "导入", "架构",
)
_PROJECT_PERF_NUMBER_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|ms|毫秒|秒|s|倍|QPS|TPS|MB|GB|KB)", re.IGNORECASE
)
_PROJECT_QUALIFIER_MARKERS = (
    "readme", "项目自述", "项目文档", "官方说明", "测试集", "节点", "条件下", "口径",
    "实测", "基准", "benchmark", "测量", "测试环境", "样本", "并发", "规模", "热缓存",
    "首次", "限制", "取决于", "约", "据", "称", "仅", "不能直接", "索引",
)
_PROJECT_PERFORMANCE_TITLE_MARKERS = (
    "性能", "速度", "延迟", "快不快", "benchmark", "基准", "测速", "响应", "跑分",
)
_PROJECT_PLUGIN_TITLE_MARKERS = ("插件", "扩展", "生态", "plugin", "extension")
_PROJECT_BOUNDARY_TITLE_MARKERS = (
    "适合", "不适合", "谁适合", "谁先", "先等等", "值不值得", "值得试", "该不该",
    "选不选", "采用", "建议", "结论", "判断", "边界", "最后", "下一步", "不该选", "别选",
)
_PROJECT_USAGE_TITLE_MARKERS = (
    "安装", "上手", "使用", "部署", "接入", "门槛", "贵不贵", "启动", "配置", "运行", "怎么用",
)
_PROJECT_OPENING_TITLE_MARKERS = (
    "解决什么问题", "解决什么问题", "痛点", "麻烦", "为什么", "场景", "资料散", "开头", "问题",
)
_PROJECT_CAPABILITY_TITLE_MARKERS = (
    "能力", "功能", "亮点", "卖点", "核心", "搜索", "多模态", "检索",
)
_PROJECT_PERFORMANCE_CONDITION_MARKERS = (
    "readme", "项目自述", "项目文档", "测试集", "节点", "条件下", "样本", "口径",
    "实测", "基准", "benchmark", "测量", "测试环境", "并发", "规模", "热缓存",
    "首次", "限制", "取决于", "仅在", "只覆盖", "不能直接", "测试条件",
)
_PROJECT_PLUGIN_CAPABILITY_MARKERS = (
    "插件", "扩展", "api", "钩子", "hook", "注册", "第三方", "接入", "扩展点",
)
_PROJECT_PLUGIN_ECOSYSTEM_MARKERS = (
    "生态", "社区", "市场", "成熟", "早期", "限制", "兼容", "文档", "示例", "维护",
    "尚", "还在", "不足", "风险", "成本", "插件数量", "第三方", "开发者",
)
_PROJECT_ADOPTION_MARKERS = (
    "适合", "不适合", "不值得", "值得试", "值得一试", "值得", "先等等", "先别",
    "别急着", "不建议", "建议", "推荐给", "可以采用", "可以试", "先试", "观望",
    "谨慎", "不该选", "别选",
)
_PROJECT_ENDING_ACTION_MARKERS = (
    "适合", "不适合", "谁", "先等等", "先试", "下一步", "核对", "检查", "前提",
    "条件", "边界", "门槛", "成本", "场景", "团队", "用户", "资料", "上线前",
    "采用", "判断", "建议", "别急", "观望",
)
_PROJECT_TITLE_GENERIC_MARKERS = (
    "一文读懂", "一文看懂", "全面解析", "深度解读", "干货满满", "建议收藏",
    "硬核", "重磅", "天花板", "震撼", "神器", "颠覆", "最强", "必看",
    "全网首发", "保姆级", "炸裂", "封神",
)
_PROJECT_TITLE_SPECIFIC_MARKERS = (
    "延迟", "性能", "索引", "插件", "知识库", "部署", "协作", "检索", "多模态",
    "开源", "团队", "本地", "安装", "上手", "成本", "边界", "测试", "搜索",
)


def _as_text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _compact(text: str) -> str:
    value = _as_text(text).lower()
    value = re.sub(r"[`*_>#]+", " ", value)
    value = re.sub(r"\s+", "", value)
    return value


def _normalize(text: str) -> str:
    value = _as_text(text).lower()
    value = replace_links_and_images(value)
    value = re.sub(r"[`*_>#]+", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def replace_links_and_images(text: str) -> str:
    """把 Markdown 图片/链接替换为可读文本，避免 URL 干扰语义比较。"""
    value = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text or "")
    value = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", value)
    return value


def _bigrams(text: str) -> set[str]:
    compact = _compact(text)
    if len(compact) < 2:
        return set()
    return {compact[i : i + 2] for i in range(len(compact) - 1)}


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / max(1, len(left | right))


def _containment(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / max(1, min(len(left), len(right)))


def _numbers(text: str) -> set[str]:
    return {item.lower() for item in _NUM_RE.findall(text or "")}


def _identifiers(text: str) -> set[str]:
    values: set[str] = set()
    for match in _IDENTIFIER_RE.finditer(text or ""):
        token = next((group for group in match.groups() if group), "")
        token = token.strip().strip("`")
        if token:
            values.add(token.lower())
    for match in _PATH_RE.finditer(text or ""):
        values.add(match.group(0).lower())
    return values


def _has_hedge(text: str) -> bool:
    return any(marker in (text or "") for marker in HEDGE_MARKERS)


def _sentences(text: str) -> list[dict]:
    result: list[dict] = []
    cleaned = replace_links_and_images(text or "")
    for part in _SENTENCE_SPLIT_RE.split(cleaned):
        sentence = part.strip().lstrip("-*+0123456789.、) ").strip()
        normalized = _normalize(sentence)
        if len(_compact(sentence)) < 2:
            continue
        result.append({
            "text": sentence[:300],
            "normalized": normalized,
            "grams": _bigrams(sentence),
            "numbers": _numbers(sentence),
            "identifiers": _identifiers(sentence),
        })
    return result


def _join_paragraph_lines(lines: list[str]) -> str:
    """同一段落内的软换行不应把中文句子切断。"""
    if not lines:
        return ""
    result = lines[0].strip()
    for line in lines[1:]:
        piece = line.strip()
        if not piece:
            continue
        if re.search(r"[A-Za-z0-9]$", result) and re.match(r"^[A-Za-z0-9]", piece):
            result += " " + piece
        else:
            result += piece
    return result


def _parse_article(content: str) -> dict:
    """解析正文为章节、段落、参考来源；保留行号供必须修改段落定位。"""
    lines = (content or "").split("\n")
    sections: list[dict] = []
    paragraphs: list[dict] = []
    references: list[dict] = []
    fence_issues: list[dict] = []
    directive_issues: list[dict] = []
    directive_stack: list[tuple[int, str]] = []
    current_section: dict | None = None
    buffer: list[str] = []
    buffer_start = 0
    in_fence = False
    fence_start = 0
    fence_marker = ""
    reference_mode = False
    reference_start = None

    def ensure_section() -> dict:
        nonlocal current_section
        if current_section is None:
            current_section = {
                "section_id": "section-1",
                "title": "正文",
                "level": 0,
                "line_start": 1,
                "line_end": 1,
                "outline": {},
                "main_question": "",
                "key_claims": [],
            }
            sections.append(current_section)
        return current_section

    def flush_paragraph() -> None:
        nonlocal buffer, buffer_start
        if not buffer:
            return
        section = ensure_section()
        text = _join_paragraph_lines(buffer).strip()
        if text:
            section_index = sections.index(section)
            paragraph_no = sum(1 for item in paragraphs if item["section_index"] == section_index) + 1
            paragraph = {
                "paragraph_id": f"sec-{section_index + 1}-p-{paragraph_no}",
                "section_index": section_index,
                "section_id": section["section_id"],
                "section_title": section["title"],
                "line_start": buffer_start,
                "line_end": buffer_start + len(buffer) - 1,
                "text": text,
            }
            paragraph["sentences"] = _sentences(text)
            paragraphs.append(paragraph)
            section["line_end"] = max(int(section.get("line_end") or 1), paragraph["line_end"])
            section.setdefault("paragraph_ids", []).append(paragraph["paragraph_id"])
            section.setdefault("paragraphs", []).append(paragraph)
        buffer = []
        buffer_start = 0

    for line_no, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        fence_match = _CODE_FENCE_LINE_RE.match(stripped)
        if fence_match:
            if not in_fence:
                in_fence = True
                fence_start = line_no
                fence_marker = fence_match.group(1)[:3]
            elif stripped.startswith(fence_marker):
                in_fence = False
                fence_start = 0
            if not reference_mode:
                flush_paragraph()
            continue
        if in_fence:
            continue
        if stripped.startswith(":::"):
            if stripped == ":::":
                if directive_stack:
                    directive_stack.pop()
                else:
                    directive_issues.append({
                        "line_start": line_no,
                        "message": "出现多余的 ::: 闭合标记",
                    })
            else:
                directive_stack.append((line_no, stripped))
            if not reference_mode:
                flush_paragraph()
            continue
        heading = _HEADING_RE.match(stripped)
        if heading:
            flush_paragraph()
            title = heading.group(2).strip()
            if _REFERENCE_HEADING_RE.search(title):
                reference_mode = True
                reference_start = line_no
                current_section = None
                continue
            if reference_mode:
                continue
            current_section = {
                "section_id": f"section-{len(sections) + 1}",
                "title": title,
                "level": len(heading.group(1)),
                "line_start": line_no,
                "line_end": line_no,
                "outline": {},
                "main_question": "",
                "key_claims": [],
                "paragraphs": [],
                "paragraph_ids": [],
            }
            sections.append(current_section)
            continue
        if reference_mode:
            if not stripped:
                continue
            link = _LINK_RE.search(stripped)
            title = ""
            url = ""
            if link:
                title = link.group(2).strip()
                url = link.group(3).strip()
            else:
                title = stripped.lstrip("-*+ ").strip()
            file_match = re.search(
                r"（([^（）]+?\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|rb|php|sh|yaml|yml|json|toml|md)"
                r"(?::\d+(?:-\d+)?)?)）",
                stripped,
            )
            file_path = file_match.group(1) if file_match else ""
            if not file_path:
                path_match = _PATH_RE.search(stripped)
                file_path = path_match.group(0) if path_match else ""
            references.append({
                "reference_id": f"ref-{len(references) + 1}",
                "line_start": line_no,
                "title": title,
                "url": url,
                "file_path": file_path,
                "text": stripped[:240],
            })
            continue
        if not stripped:
            flush_paragraph()
            continue
        if stripped.startswith(("|", "![", "<img", "<!--")):
            flush_paragraph()
            continue
        ensure_section()
        if not buffer:
            buffer_start = line_no
        buffer.append(stripped)
    flush_paragraph()
    if in_fence:
        fence_issues.append({
            "line_start": fence_start,
            "message": "代码围栏未闭合",
        })
    if directive_stack:
        for line_no, raw in directive_stack:
            directive_issues.append({
                "line_start": line_no,
                "message": f"结构化块未闭合：{raw[:40]}",
            })
    for section in sections:
        section["content"] = "\n".join(
            paragraph["text"] for paragraph in section.get("paragraphs", [])
        )
    body_end = reference_start - 1 if reference_start else len(lines)
    return {
        "lines": lines,
        "sections": sections,
        "paragraphs": paragraphs,
        "references": references,
        "reference_start": reference_start,
        "body_text": "\n".join(lines[:body_end]),
        "fence_issues": fence_issues,
        "directive_issues": directive_issues,
    }


def _attach_outline(sections: list[dict], outline_sections: list[dict] | None) -> None:
    outline = [item for item in (outline_sections or []) if isinstance(item, dict)]
    if not outline:
        return
    used: set[int] = set()
    for index, section in enumerate(sections):
        match_index = None
        title_norm = _compact(section.get("title") or "")
        if title_norm:
            for oi, item in enumerate(outline):
                if oi not in used and _compact(item.get("title") or "") == title_norm:
                    match_index = oi
                    break
        if match_index is None and index < len(outline) and index not in used:
            match_index = index
        if match_index is None:
            continue
        used.add(match_index)
        item = outline[match_index]
        section["outline"] = item
        section["section_id"] = str(item.get("section_id") or section["section_id"])
        section["main_question"] = _as_text(
            item.get("research_question") or item.get("main_question") or item.get("question")
        )
        key_claims = item.get("key_claims") or []
        if isinstance(key_claims, str):
            key_claims = [key_claims]
        section["key_claims"] = [_as_text(claim) for claim in key_claims[:8] if _as_text(claim)]


def _fact_text(fact: dict) -> str:
    return _as_text(fact.get("fact_text") or fact.get("fact") or fact.get("value"))


def _fact_matches(fact: dict, text: str) -> bool:
    numbers = _numbers(_fact_text(fact))
    if numbers:
        normalized = _compact(text)
        hits = sum(1 for number in numbers if number in normalized)
        if hits / max(1, len(numbers)) >= 0.5:
            return True
    return _containment(_fact_text(fact) and _bigrams(_fact_text(fact)), _bigrams(text)) >= 0.55


def _is_verified_fact(fact: dict) -> bool:
    return str(fact.get("verification_status") or "").upper() in {
        "VERIFIED", "PARTIALLY_VERIFIED",
    }


def _claim_matches_sentence(claim: dict, sentence: str) -> bool:
    excerpt = _as_text(claim.get("excerpt"))
    text = _as_text(claim.get("claim_text"))
    if excerpt and (excerpt in sentence or _compact(excerpt) in _compact(sentence)):
        return True
    if text and _containment(_bigrams(text), _bigrams(sentence)) >= 0.55:
        return True
    return False


def _claim_verified(claim: dict) -> bool:
    return (
        str(claim.get("verification_status") or "").upper() == "VERIFIED"
        and str(claim.get("claim_type") or "").upper()
        in {"DIRECT_FACT", "MEASURED_RESULT"} - {""}
    )


def _section_sentences(section: dict) -> list[dict]:
    result: list[dict] = []
    for paragraph in section.get("paragraphs", []):
        for sentence in paragraph["sentences"]:
            item = dict(sentence)
            item.update({
                "section_index": section.get("_index", 0),
                "section_id": section.get("section_id", ""),
                "section_title": section.get("title", ""),
                "paragraph_id": paragraph["paragraph_id"],
                "line_start": paragraph["line_start"],
            })
            result.append(item)
    return result


def _sentence_similarity(left: dict, right: dict) -> float:
    if left["normalized"] == right["normalized"]:
        return 1.0
    jac = _jaccard(left["grams"], right["grams"])
    contain = max(
        _containment(left["grams"], right["grams"]),
        _containment(right["grams"], left["grams"]),
    )
    if contain >= 0.78:
        return max(jac, contain)
    return jac


def _is_conclusion_sentence(text: str) -> bool:
    return any(marker in text for marker in _STRONG_CONCLUSION_MARKERS) or bool(
        re.search(r"(?:结论|判断|说明|证明|表明|意味着|取决于|因此|所以|可见)", text)
    )


def _analyze_information_increment(
    sections: list[dict],
    facts: list[dict],
    claims: list[dict],
    *,
    article_type: str = "",
) -> dict:
    seen_numbers: set[str] = set()
    seen_identifiers: set[str] = set()
    seen_fact_ids: set[str] = set()
    seen_sentence_norms: set[str] = set()
    seen_analysis_norms: set[str] = set()
    seen_finding_norms: set[str] = set()
    seen_value_norms: set[str] = set()
    seen_prior_sentences: list[dict] = []
    section_reports: list[dict] = []
    low_sections: list[dict] = []
    canonical_type = normalize_article_type(article_type) if article_type else ""
    is_project = canonical_type == "project_recommendation"

    for index, section in enumerate(sections):
        section["_index"] = index
        sentences = [
            item for item in _section_sentences(section)
            if len(_compact(item["text"])) >= 4
        ]
        section_report: dict[str, Any] = {
            "section_id": section.get("section_id", f"section-{index + 1}"),
            "title": section.get("title", ""),
            "word_count": len(re.sub(r"\s+", "", section.get("content") or "")),
            "sentence_count": len(sentences),
            "new_facts": [],
            "new_numbers": [],
            "new_identifiers": [],
            "new_source_findings": [],
            "new_analysis": [],
            "new_judgments": [],
            "new_value_points": [],
            "novel_sentences": [],
            "paraphrase_overlap": 0,
            "paragraph_ids": section.get("paragraph_ids", []),
        }
        new_numbers: list[str] = []
        new_identifiers: list[str] = []
        new_facts: list[str] = []
        new_source_findings: list[str] = []
        new_analysis: list[str] = []
        new_judgments: list[str] = []
        new_value_points: list[str] = []
        novel_sentences: list[str] = []
        paraphrase_overlap = 0

        for sentence in sentences:
            text = sentence["text"]
            norm = sentence["normalized"]
            numbers = sentence["numbers"]
            identifiers = sentence["identifiers"]
            fresh_numbers = sorted(number for number in numbers if number not in seen_numbers)
            fresh_identifiers = sorted(
                ident for ident in identifiers if ident not in seen_identifiers
            )
            if fresh_numbers:
                new_numbers.extend(fresh_numbers)
                seen_numbers.update(fresh_numbers)
            if fresh_identifiers:
                new_identifiers.extend(fresh_identifiers)
                seen_identifiers.update(fresh_identifiers)

            matched_facts: list[tuple[str, dict]] = []
            for fact in facts:
                if not _fact_matches(fact, section.get("content") or text):
                    continue
                key = _as_text(fact.get("fact_id") or _fact_text(fact))
                if key and key not in seen_fact_ids:
                    matched_facts.append((key, fact))
            for key, _fact in matched_facts:
                seen_fact_ids.add(key)
                new_facts.append(key)

            has_source_marker = bool(
                _PATH_RE.search(text)
                or identifiers
                or any(
                    marker in text
                    for marker in ("源码", "函数", "调用链", "模块", "接口", "代码", "类")
                )
            )
            if has_source_marker and norm not in seen_finding_norms:
                new_source_findings.append(text[:120])
                seen_finding_norms.add(norm)

            if any(marker in text for marker in _ANALYSIS_MARKERS):
                if norm and norm not in seen_analysis_norms:
                    new_analysis.append(text[:120])
                    seen_analysis_norms.add(norm)
            if any(marker in text for marker in _JUDGMENT_MARKERS):
                if norm and norm not in seen_analysis_norms:
                    new_judgments.append(text[:120])
                    seen_analysis_norms.add(norm)
            # 项目推荐的读者问题、项目定位、使用场景与适用边界本身就是有效信息增量，
            # 不能按深度分析要求「必须新增源码发现/技术分析」来算低增量。
            if is_project and any(marker in text for marker in _PROJECT_VALUE_MARKERS):
                if norm and norm not in seen_value_norms:
                    new_value_points.append(text[:120])
                    seen_value_norms.add(norm)

            is_template = _PURE_TRANSITION_RE.match(norm) is not None or bool(
                _TRANSITION_START_RE.match(text) and len(_compact(text)) <= 12
            )
            if norm and norm not in seen_sentence_norms and not is_template:
                novel_sentences.append(text[:120])
                seen_sentence_norms.add(norm)

            if seen_prior_sentences:
                best_sim = max(
                    _sentence_similarity(sentence, prior)
                    for prior in seen_prior_sentences[-80:]
                )
                if best_sim >= 0.55 and not fresh_numbers and not fresh_identifiers:
                    paraphrase_overlap += 1
            seen_prior_sentences.append(sentence)

        # 每个新事实只计一次（同章多个句子命中同一事实不重复计数）
        new_facts = list(dict.fromkeys(new_facts))
        new_numbers = list(dict.fromkeys(new_numbers))
        new_identifiers = list(dict.fromkeys(new_identifiers))
        new_source_findings = list(dict.fromkeys(new_source_findings))
        new_analysis = list(dict.fromkeys(new_analysis))
        new_judgments = list(dict.fromkeys(new_judgments))
        new_value_points = list(dict.fromkeys(new_value_points))
        novel_sentences = list(dict.fromkeys(novel_sentences))

        total_sentences = max(1, len(sentences))
        novel_ratio = len(novel_sentences) / total_sentences
        evidence_points = min(
            40,
            len(new_facts) * 20 + min(20, len(new_numbers) * 10) + min(20, len(new_identifiers) * 10),
        )
        source_points = min(20, len(new_source_findings) * 10)
        analysis_points = min(
            25,
            len(new_analysis) * 10 + len(new_judgments) * 8 + len(new_value_points) * 6,
        )
        novel_points = round(15 * novel_ratio)
        score = min(100, evidence_points + source_points + analysis_points + novel_points)
        no_new_signal = not (
            new_facts or new_numbers or new_identifiers or new_source_findings
            or new_analysis or new_judgments or new_value_points
        )
        if no_new_signal:
            score = min(score, 15 if paraphrase_overlap else 25)
        if not novel_sentences and paraphrase_overlap:
            score = min(score, 20)
        # 只有「完全没有新增事实/源码发现/分析/判断」或「大段改写复述」才判低信息增量；
        # 第一章即使只是铺垫，只要带来新数字/事实/分析也不应被误判。
        low_increment = no_new_signal or (
            score < 30 and paraphrase_overlap >= max(1, len(sentences) // 2)
        )
        reasons: list[str] = []
        if not new_facts and not new_numbers and not new_value_points:
            reasons.append("没有新增事实、可核对数字或读者价值信息")
        if is_project:
            if not new_value_points and not new_judgments and not new_analysis:
                reasons.append("没有新增项目定位、适用边界或作者判断")
        else:
            if not new_source_findings and not new_identifiers:
                reasons.append("没有新增源码发现或技术细节")
            if not new_analysis and not new_judgments:
                reasons.append("没有新增技术分析或独立判断")
        if paraphrase_overlap and not novel_sentences:
            reasons.append("章节内容是对前文的改写/复述")
        section_report.update({
            "new_facts": new_facts,
            "new_numbers": new_numbers,
            "new_identifiers": new_identifiers,
            "new_source_findings": new_source_findings,
            "new_analysis": new_analysis,
            "new_judgments": new_judgments,
            "new_value_points": new_value_points,
            "novel_sentences": novel_sentences,
            "paraphrase_overlap": paraphrase_overlap,
            "score": round(score, 1),
            "level": "high" if score >= 70 else "medium" if score >= 45 else "low",
            "low_increment": low_increment,
            "reasons": reasons,
            "new_fact_count": len(new_facts),
            "new_source_finding_count": len(new_source_findings),
            "new_analysis_count": len(new_analysis) + len(new_judgments) + len(new_value_points),
            "new_value_point_count": len(new_value_points),
            "novel_sentence_count": len(novel_sentences),
        })
        section_reports.append(section_report)
        if low_increment and len(section.get("content") or "") >= 30:
            low_sections.append({
                "section_id": section_report["section_id"],
                "title": section_report["title"],
                "score": section_report["score"],
                "reasons": reasons,
                "paragraph_ids": section.get("paragraph_ids", []),
            })

    scores = [item["score"] for item in section_reports]
    overall = round(sum(scores) / len(scores), 1) if scores else 100.0
    return {
        "score": overall,
        "level": "high" if overall >= 70 else "medium" if overall >= 45 else "low",
        "sections": section_reports,
        "low_increment_sections": low_sections,
        "metrics": {
            "sections": len(section_reports),
            "low_increment_sections": len(low_sections),
            "avg_section_score": overall,
            "total_new_facts": sum(item["new_fact_count"] for item in section_reports),
            "total_new_source_findings": sum(
                item["new_source_finding_count"] for item in section_reports
            ),
            "total_new_analysis": sum(
                item["new_analysis_count"] for item in section_reports
            ),
            "total_novel_sentences": sum(
                item["novel_sentence_count"] for item in section_reports
            ),
        },
    }


def _section_prior_has_new_info(section_report: dict | None) -> bool:
    if not section_report:
        return False
    return bool(
        section_report.get("new_facts")
        or section_report.get("new_source_findings")
        or section_report.get("new_analysis")
        or section_report.get("new_judgments")
        or section_report.get("new_value_points")
        or section_report.get("new_numbers")
        or section_report.get("new_identifiers")
    )


def _analyze_repetition(
    sections: list[dict],
    increment: dict,
) -> tuple[dict, list[dict]]:
    meaningful: list[dict] = []
    for section in sections:
        for sentence in _section_sentences(section):
            if len(_compact(sentence["text"])) >= 8 and sentence["grams"]:
                meaningful.append(sentence)
    # 限制两两比较规模，避免超长文章 O(n^2) 阻塞
    meaningful = meaningful[:360]
    by_section: dict[str, dict] = {
        item["section_id"]: item for item in increment.get("sections") or []
    }
    pairs: list[dict] = []
    meaningless: list[dict] = []
    callbacks: list[dict] = []
    duplicate_ids: set[int] = set()
    for i, left in enumerate(meaningful):
        for j in range(i + 1, len(meaningful)):
            right = meaningful[j]
            if left["section_index"] == right["section_index"]:
                continue
            similarity = _sentence_similarity(left, right)
            if similarity < 0.55:
                continue
            # 语义重复门槛：更高相似度或包含关系；低相似度仅对结论句放宽
            high = similarity >= 0.66 or right["normalized"] == left["normalized"]
            conclusion_like = _is_conclusion_sentence(left["text"]) and _is_conclusion_sentence(
                right["text"]
            )
            if not high and not (conclusion_like and similarity >= 0.55):
                continue
            new_numbers = right["numbers"] - left["numbers"]
            new_identifiers = right["identifiers"] - left["identifiers"]
            later_info = _section_prior_has_new_info(by_section.get(right["section_id"]))
            has_callback = any(
                marker.lower() in right["text"].lower() for marker in _CALLBACK_MARKERS
            ) or any(marker.lower() in left["text"].lower() for marker in _CALLBACK_MARKERS)
            adds_info = bool(new_numbers or new_identifiers or (
                later_info and similarity < 0.98
            ))
            pair = {
                "left_section": left["section_title"],
                "right_section": right["section_title"],
                "left_section_id": left["section_id"],
                "right_section_id": right["section_id"],
                "left_paragraph_id": left["paragraph_id"],
                "right_paragraph_id": right["paragraph_id"],
                "left_line_start": left["line_start"],
                "right_line_start": right["line_start"],
                "left_text": left["text"][:140],
                "right_text": right["text"][:140],
                "similarity": round(similarity, 3),
                "has_callback": has_callback,
                "adds_new_info": adds_info,
                "is_conclusion": conclusion_like or _is_conclusion_sentence(right["text"]),
                "right_sentence": right,
                "left_sentence": left,
            }
            pairs.append(pair)
            if has_callback and adds_info and similarity < 0.99:
                callbacks.append({
                    "from_section": left["section_title"],
                    "to_section": right["section_title"],
                    "excerpt": right["text"][:140],
                    "similarity": pair["similarity"],
                    "reason": "存在明确回指且后文提供了新数字/源码细节或新分析，视为合理前后呼应",
                })
                continue
            pair["repeat_type"] = "meaningless_repetition"
            meaningless.append(pair)
            duplicate_ids.add(id(left))
            duplicate_ids.add(id(right))

    # 同一结论在多个章节反复解释：按跨章节的重复句聚类
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for pair in meaningless:
        if pair["repeat_type"] == "meaningless_repetition":
            union(id(pair["left_sentence"]), id(pair["right_sentence"]))
    groups: dict[int, list[dict]] = {}
    for sentence in meaningful:
        root = find(id(sentence))
        groups.setdefault(root, []).append(sentence)
    repeated_conclusions: list[dict] = []
    for group in groups.values():
        if len(group) < 2:
            continue
        distinct_sections = list(dict.fromkeys(item["section_title"] for item in group))
        if len(distinct_sections) < 2:
            continue
        if not any(_is_conclusion_sentence(item["text"]) for item in group):
            continue
        repeated_conclusions.append({
            "conclusion": group[0]["text"][:140],
            "count": len(group),
            "sections": distinct_sections,
            "examples": [item["text"][:100] for item in group[:3]],
        })
    repeated_conclusions.sort(key=lambda item: item["count"], reverse=True)

    # 章节主题重复：标题/首段高度相似
    section_topic_duplicates: list[dict] = []
    for index, left in enumerate(sections):
        for right in sections[index + 1 :]:
            title_sim = _jaccard(_bigrams(left.get("title") or ""), _bigrams(right.get("title") or ""))
            left_first = (left.get("paragraphs") or [{}])[0].get("text", "") if left.get("paragraphs") else ""
            right_first = (right.get("paragraphs") or [{}])[0].get("text", "") if right.get("paragraphs") else ""
            topic_sim = _jaccard(_bigrams(left_first[:220]), _bigrams(right_first[:220]))
            if title_sim >= 0.65 or topic_sim >= 0.62:
                section_topic_duplicates.append({
                    "left": left.get("title", ""),
                    "right": right.get("title", ""),
                    "left_paragraph_id": left.get("paragraph_ids", [""])[0] if left.get("paragraph_ids") else "",
                    "right_paragraph_id": right.get("paragraph_ids", [""])[0] if right.get("paragraph_ids") else "",
                    "title_similarity": round(title_sim, 3),
                    "topic_similarity": round(topic_sim, 3),
                })

    total_sentences = max(1, len(meaningful))
    ratio = min(1.0, len(duplicate_ids) / total_sentences)
    degree = round(ratio * 100, 1)
    level = "high" if degree >= 30 else "medium" if degree >= 12 else "low"
    issues: list[dict] = []
    for pair in meaningless[:8]:
        issues.append({
            "issue_type": "meaningless_repetition",
            "dimension": "repetition",
            "severity": "major",
            "section": pair["right_section"],
            "paragraph_id": pair["right_paragraph_id"],
            "line_start": pair["right_line_start"],
            "excerpt": pair["right_text"],
            "message": (
                f"章节「{pair['right_section']}」重复表达「{pair['left_section']}」中的观点"
                f"（相似度 {pair['similarity']}）：{pair['right_text'][:50]}"
            ),
            "reason": "两处句子高度相似且后文没有新增信息或明确回指，属于无意义重复",
            "suggestion": "与重复段落合并，只保留一处核心表述并补充新增证据；禁止仅用同义词替换",
            "action": "merge",
            "must_fix": True,
        })
    for item in repeated_conclusions[:5]:
        if any(item["conclusion"][:40] in issue["excerpt"] for issue in issues):
            continue
        issues.append({
            "issue_type": "repeated_conclusion",
            "dimension": "repetition",
            "severity": "major",
            "section": item["sections"][-1],
            "paragraph_id": "",
            "line_start": None,
            "excerpt": item["conclusion"][:120],
            "message": f"同一结论在多个章节反复出现（{item['count']} 次）：{item['conclusion'][:50]}",
            "reason": f"出现在章节：{'、'.join(item['sections'][:4])}",
            "suggestion": "合并重复结论，保留论证最充分的一处，删除其余重复解释",
            "action": "merge",
            "must_fix": True,
        })
    for pair in section_topic_duplicates[:5]:
        issues.append({
            "issue_type": "section_topic_duplicate",
            "dimension": "repetition",
            "severity": "major",
            "section": pair["right"],
            "paragraph_id": pair["right_paragraph_id"],
            "line_start": None,
            "excerpt": f"{pair['left']} / {pair['right']}",
            "message": f"章节主题重复：「{pair['left']}」与「{pair['right']}」内容高度相似，建议合并",
            "reason": "标题或开篇内容高度相似，容易造成整章重复",
            "suggestion": "合并章节或删除重复章节，保留各自独有的证据与判断",
            "action": "merge",
            "must_fix": True,
        })

    metrics = {
        "sections": len(sections),
        "sentences": len(meaningful),
        "meaningless_repetitions": len(meaningless),
        "repeated_conclusions": len(repeated_conclusions),
        "section_topic_duplicates": len(section_topic_duplicates),
        "reasonable_callbacks": len(callbacks),
        "duplicate_sentences": len(duplicate_ids),
        "ratio": round(ratio, 3),
        "chapter_repetition_degree": degree,
        "level": level,
    }
    report = {
        "degree": degree,
        "degree_ratio": round(ratio, 3),
        "level": level,
        "repeated_conclusions": repeated_conclusions[:10],
        "repeated_opinions": [
            {
                "left_section": pair["left_section"],
                "right_section": pair["right_section"],
                "left_text": pair["left_text"],
                "right_text": pair["right_text"],
                "similarity": pair["similarity"],
            }
            for pair in meaningless[:12]
        ],
        "meaningless_repetitions": [
            {
                "left_section": pair["left_section"],
                "right_section": pair["right_section"],
                "left_text": pair["left_text"],
                "right_text": pair["right_text"],
                "right_paragraph_id": pair["right_paragraph_id"],
                "right_line_start": pair["right_line_start"],
                "similarity": pair["similarity"],
            }
            for pair in meaningless[:12]
        ],
        "section_topic_duplicates": section_topic_duplicates[:10],
        "reasonable_callbacks": callbacks[:10],
        "metrics": metrics,
    }
    return report, issues


def _sentence_has_support(
    sentence: dict,
    paragraph: dict,
    section: dict,
    facts: list[dict],
    claims: list[dict],
) -> bool:
    """只把「本句自带证据/同段同主题证据」算作支撑，不能用同段无关句子的源码字样兜底。"""
    text = sentence["text"]
    paragraph_text = paragraph.get("text") or ""
    section_text = section.get("content") or ""
    if sentence["numbers"] or sentence["identifiers"]:
        return True
    if any(_fact_matches(fact, text) and _is_verified_fact(fact) for fact in facts):
        return True
    if any(_claim_matches_sentence(claim, text) and _claim_verified(claim) for claim in claims):
        return True
    if any(marker.lower() in text.lower() for marker in _EVIDENCE_SUPPORT_MARKERS):
        return True
    # 同一段落上一句给出数据/源码/测试，且与本句共享主题，可作为本句论据；
    # 仅仅同段出现「源码」字样不能支撑另一个主题的结论。
    previous_texts = [
        part.strip()
        for part in _SENTENCE_SPLIT_RE.split(paragraph_text)
        if part.strip() and part.strip() != text.strip()
    ]
    support_markers = (
        "源码中", "源码显示", "代码中", "函数实现", "调用链", "测试结果", "测试显示",
        "基准测试", "benchmark", "实测", "数据显示", "结果显示", "接口返回",
    )
    sentence_subjects = _subject_tokens(text)
    for previous in previous_texts:
        if not any(marker.lower() in previous.lower() for marker in support_markers):
            continue
        if len(sentence_subjects & _subject_tokens(previous)) >= 2:
            return True
    if any(_fact_matches(fact, section_text) and _is_verified_fact(fact) for fact in facts):
        return True
    return False


def _subject_tokens(text: str) -> set[str]:
    tokens = set(_identifiers(text))
    tokens.update(word.lower() for word in re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", text or ""))
    compact = _compact(text)
    grams = {compact[i : i + 2] for i in range(max(0, len(compact) - 1))}
    return {token for token in tokens | grams if token not in _STOP_SUBJECTS}


def _is_conditional_sentence(text: str) -> bool:
    return bool(re.search(r"(?:如果|若|假如|假设|当[^。]{1,12}时|在[^。]{1,12}场景|在[^。]{1,12}情况下)", text))


_PROJECT_ADVICE_MARKERS = (
    "值得试", "值得", "不值得", "建议", "推荐", "适合", "不适合", "先等等",
    "先别", "可以先", "别急", "我会", "我认为", "我的判断", "我的建议", "你该",
    "该不该", "下一步", "别把", "不急着", "可以试试", "放心",
)
_PROJECT_HARD_FACT_MARKERS = (
    "README", "支持", "实现", "部署", "版本", "性能", "速度", "内存", "磁盘",
    "成本", "索引", "搜不到", "安装", "命令", "项目地址", "限制", "规划",
)
_TECH_CLAIM_MARKERS = (
    "源码", "实现", "函数", "调用链", "模块", "架构", "机制", "线程", "内存",
    "算法", "接口", "并发", "性能", "延迟", "吞吐", "QPS", "TPS", "测试", "基准",
)


def _is_project_opinion_sentence(text: str) -> bool:
    return any(marker in text for marker in _PROJECT_ADVICE_MARKERS)


def _project_hard_fact_sentence(text: str) -> bool:
    return bool(re.search(r"\d", text)) or any(
        marker.lower() in text.lower() for marker in _PROJECT_HARD_FACT_MARKERS
    )


def _analyze_argumentation(
    sections: list[dict],
    paragraphs: list[dict],
    facts: list[dict],
    claims: list[dict],
    *,
    article_type: str = "",
) -> tuple[dict, list[dict]]:
    issues: list[dict] = []
    sentences_with_context: list[dict] = []
    canonical_type = normalize_article_type(article_type) if article_type else ""
    is_project = canonical_type == "project_recommendation"
    is_deep = canonical_type == "deep_analysis"
    for section in sections:
        for paragraph in section.get("paragraphs", []):
            for sentence in paragraph["sentences"]:
                item = dict(sentence)
                item.update({
                    "section": section,
                    "paragraph": paragraph,
                    "paragraph_id": paragraph["paragraph_id"],
                    "line_start": paragraph["line_start"],
                })
                sentences_with_context.append(item)

    # 1) 结论缺少论据
    for item in sentences_with_context:
        text = item["text"]
        if len(_compact(text)) < 10:
            continue
        has_conclusion = any(marker in text for marker in _STRONG_CONCLUSION_MARKERS)
        if not has_conclusion:
            continue
        # 项目推荐的「适合/建议/先等等」属于作者推荐判断，不按技术结论要求源码/基准论据；
        # 只有同时含硬事实、数字或性能/使用条件时才按事实/因果结论核查。
        if is_project and _is_project_opinion_sentence(text) and not _project_hard_fact_sentence(text):
            continue
        supported = _sentence_has_support(
            item, item["paragraph"], item["section"], facts, claims
        )
        hedged = _has_hedge(text)
        if not supported and not hedged:
            issues.append({
                "issue_type": "insufficient_evidence",
                "dimension": "argumentation",
                "severity": "major",
                "section": item["section"].get("title", ""),
                "paragraph_id": item["paragraph_id"],
                "line_start": item["line_start"],
                "excerpt": text[:140],
                "message": f"结论缺少足够论据：{text[:60]}",
                "reason": "该句给出强结论，但所在段落没有可核对的事实、数据、源码实现或论证依据",
                "suggestion": "补充可核对证据（事实/源码文件与函数/测试数据），或降低结论确定性",
                "action": "add_info",
                "must_fix": True,
            })
            continue
        # Claim 已标为 UNKNOWN/INFERENCE/OPINION 但仍以确定语气表达
        for claim in claims:
            if not _claim_matches_sentence(claim, text):
                continue
            claim_type = str(claim.get("claim_type") or "").upper()
            if claim_type in ("INFERENCE", "OPINION", "UNKNOWN") and not hedged:
                if any(marker in text for marker in CERTAINTY_MARKERS) or any(
                    marker in text for marker in _STRONG_CONCLUSION_MARKERS
                ):
                    issues.append({
                        "issue_type": "speculation_as_fact",
                        "dimension": "argumentation",
                        "severity": "major",
                        "section": item["section"].get("title", ""),
                        "paragraph_id": item["paragraph_id"],
                        "line_start": item["line_start"],
                        "excerpt": text[:140],
                        "message": f"把推断/观点写成确定事实：{text[:60]}",
                        "reason": f"Claim 类型为 {claim_type}，但正文没有使用不确定性措辞",
                        "suggestion": "改为「从现有实现来看可能…」等推断措辞，或补充直接证据；无证据则删除",
                        "action": "hedge",
                        "must_fix": True,
                    })
                    break

    # 1b) 深度分析：带技术结论但缺少可定位源码/测试/事实证据的，单独标出技术推理缺口。
    if is_deep:
        for item in sentences_with_context:
            text = item["text"]
            if len(_compact(text)) < 10 or _is_conditional_sentence(text) or _has_hedge(text):
                continue
            if not any(marker in text for marker in _STRONG_CONCLUSION_MARKERS):
                continue
            if not any(marker in text for marker in _TECH_CLAIM_MARKERS):
                continue
            strong_support = bool(
                _PATH_RE.search(text)
                or any(marker.lower() in text.lower() for marker in _EVIDENCE_SUPPORT_MARKERS)
                or any(
                    _fact_matches(fact, text) and _is_verified_fact(fact)
                    for fact in facts
                )
                or any(
                    _claim_matches_sentence(claim, text) and _claim_verified(claim)
                    for claim in claims
                )
            )
            if strong_support:
                continue
            if any(
                issue.get("paragraph_id") == item["paragraph_id"]
                and issue.get("issue_type") in ("insufficient_evidence", "unsupported_causality")
                for issue in issues
            ):
                continue
            issues.append({
                "issue_type": "technical_reasoning_gap",
                "dimension": "argumentation",
                "severity": "major",
                "section": item["section"].get("title", ""),
                "paragraph_id": item["paragraph_id"],
                "line_start": item["line_start"],
                "excerpt": text[:140],
                "message": f"技术结论缺少可定位的证据链或推理过程：{text[:60]}",
                "reason": "深度分析的技术结论需要源码路径/实现、测试数据或已验证事实支撑，不能只给判断",
                "suggestion": "补充源码路径、函数/调用链、测试口径或已验证事实；无法补充则降为推断措辞",
                "action": "add_info",
                "must_fix": True,
            })

    # 2) 相关性直接写成因果 / 无证据归因
    for item in sentences_with_context:
        text = item["text"]
        if len(_compact(text)) < 10 or _is_conditional_sentence(text):
            continue
        if re.search(r"(?:不等于|不能说明|无法证明|并非因果|相关不等于)", text):
            continue
        if is_project and _is_project_opinion_sentence(text) and not _project_hard_fact_sentence(text):
            continue
        causal = any(marker in text for marker in CAUSAL_MARKERS)
        correlation = any(marker in text for marker in _CORRELATION_MARKERS) or bool(
            re.search(r"越[^，。；]{0,16}越", text)
        )
        supported = _sentence_has_support(
            item, item["paragraph"], item["section"], facts, claims
        )
        hedged = _has_hedge(text)
        if causal and correlation and not hedged:
            issues.append({
                "issue_type": "correlation_as_causation",
                "dimension": "argumentation",
                "severity": "major",
                "section": item["section"].get("title", ""),
                "paragraph_id": item["paragraph_id"],
                "line_start": item["line_start"],
                "excerpt": text[:140],
                "message": f"从相关性直接推导因果关系：{text[:60]}",
                "reason": "句中同时出现相关性表述与因果结论，没有给出机制或排除混杂因素",
                "suggestion": "改为「可能相关/仍需验证」，或补充因果机制与 Benchmark/对照证据",
                "action": "rewrite_claim",
                "must_fix": True,
            })
        elif causal and not supported and not hedged:
            # 无数字/源码/基准支撑的因果句，单独记录为无证据因果
            if not any(
                i["paragraph_id"] == item["paragraph_id"] and i["issue_type"] == "unsupported_causality"
                for i in issues
            ):
                issues.append({
                    "issue_type": "unsupported_causality",
                    "dimension": "argumentation",
                    "severity": "major",
                    "section": item["section"].get("title", ""),
                    "paragraph_id": item["paragraph_id"],
                    "line_start": item["line_start"],
                    "excerpt": text[:140],
                    "message": f"因果关系缺少证据支撑：{text[:60]}",
                    "reason": "使用因果连接词但没有对应实现、测试或基准证据",
                    "suggestion": "补充因果机制与证据，或改为相关性/推断措辞",
                    "action": "add_info",
                    "must_fix": True,
                })

    # 3) 推测写成确定事实（纯文本兜底）
    for item in sentences_with_context:
        text = item["text"]
        if len(_compact(text)) < 10:
            continue
        if re.search(r"(?:不能推断|无法推断|并不意味着|不等于|尚不能)", text):
            continue
        spec_hit = any(marker in text for marker in _SPECULATION_MARKERS)
        certainty_hit = any(marker in text for marker in _SPECULATION_CERTAINTY_MARKERS)
        support = _sentence_has_support(item, item["paragraph"], item["section"], facts, claims)
        certainty_phrase = re.search(
            r"(?:可以确定|可以断定|毫无疑问|毋庸置疑|显然|必然|一定|肯定)",
            text,
        )
        if (spec_hit and certainty_hit and not _has_hedge(text)) or (
            certainty_phrase and not support and not _has_hedge(text)
        ):
            if any(
                issue.get("paragraph_id") == item["paragraph_id"]
                and issue.get("issue_type") == "speculation_as_fact"
                for issue in issues
            ):
                continue
            issues.append({
                "issue_type": "speculation_as_fact",
                "dimension": "argumentation",
                "severity": "major",
                "section": item["section"].get("title", ""),
                "paragraph_id": item["paragraph_id"],
                "line_start": item["line_start"],
                "excerpt": text[:140],
                "message": f"把推测写成确定事实：{text[:60]}",
                "reason": "没有可核对依据却使用确定性/必然性措辞，或推测句直接落到确定结论",
                "suggestion": "删除确定性结论，改为推断措辞；如有关键依据则补充证据",
                "action": "hedge",
                "must_fix": True,
            })

    # 4) 未解决的前后矛盾（同一主题的相反状态）
    for i, left in enumerate(sentences_with_context):
        for right in sentences_with_context[i + 1 :]:
            left_text, right_text = left["text"], right["text"]
            if _is_conditional_sentence(left_text) or _is_conditional_sentence(right_text):
                continue
            subject_left = _subject_tokens(left_text)
            subject_right = _subject_tokens(right_text)
            if len(subject_left & subject_right) < 2:
                continue
            matched = False
            for negative, positive in _CONTRADICTION_PAIRS:
                left_neg = any(marker in left_text for marker in negative)
                right_pos = any(marker in right_text for marker in positive)
                right_neg = any(marker in right_text for marker in negative)
                left_pos = any(marker in left_text for marker in positive)
                if (left_neg and right_pos) or (left_pos and right_neg):
                    matched = True
                    break
            if not matched:
                continue
            if any(
                issue["issue_type"] == "unresolved_contradiction"
                and issue["paragraph_id"] in (left["paragraph_id"], right["paragraph_id"])
                for issue in issues
            ):
                continue
            issues.append({
                "issue_type": "unresolved_contradiction",
                "dimension": "argumentation",
                "severity": "major",
                "section": right["section"].get("title", ""),
                "paragraph_id": right["paragraph_id"],
                "line_start": right["line_start"],
                "excerpt": right_text[:140],
                "message": f"前后结论存在未解决的矛盾：{left_text[:40]} / {right_text[:40]}",
                "reason": (
                    f"「{left['section'].get('title', '')}」与「{right['section'].get('title', '')}」"
                    "对同一主题给出相反结论"
                ),
                "suggestion": "统一前后结论，或明确各自适用条件；未解决前不得保留两种冲突说法",
                "action": "resolve_contradiction",
                "must_fix": True,
            })
            break

    # 限制并计数
    filtered: list[dict] = []
    seen: set[tuple] = set()
    for issue in issues:
        key = (issue["issue_type"], issue.get("paragraph_id"), issue.get("excerpt", "")[:40])
        if key in seen:
            continue
        seen.add(key)
        filtered.append(issue)
    counts = Counter(item["issue_type"] for item in filtered)
    score = max(0, 100 - 12 * counts.get("insufficient_evidence", 0) - 15 * counts.get(
        "correlation_as_causation", 0
    ) - 12 * counts.get("unsupported_causality", 0) - 12 * counts.get(
        "speculation_as_fact", 0
    ) - 15 * counts.get("unresolved_contradiction", 0))
    report = {
        "score": score,
        "issues": filtered[:30],
        "counts": dict(counts),
        "metrics": {
            "issues": len(filtered),
            "insufficient_evidence": counts.get("insufficient_evidence", 0),
            "correlation_as_causation": counts.get("correlation_as_causation", 0),
            "unsupported_causality": counts.get("unsupported_causality", 0),
            "speculation_as_fact": counts.get("speculation_as_fact", 0),
            "unresolved_contradiction": counts.get("unresolved_contradiction", 0),
        },
    }
    return report, filtered


def _valid_link_url(url: str) -> tuple[bool, str]:
    target = (url or "").strip()
    if not target:
        return False, "链接为空"
    if re.search(r"\s", target):
        return False, "链接包含空白字符"
    lowered = target.lower()
    if lowered.startswith(("javascript:", "data:", "file:", "vbscript:")):
        return False, "链接使用不安全/不支持协议"
    if "http//" in lowered or "https//" in lowered:
        return False, "链接协议格式错误"
    if lowered.startswith(("http://", "https://")):
        try:
            parsed = urlparse(target)
            hostname = parsed.hostname
        except ValueError:
            return False, "链接主机名包含非法字符"
        if not hostname:
            return False, "HTTP 链接缺少主机名"
        if hostname in {"", "."} or (
            "." not in hostname
            and hostname != "localhost"
            and not re.match(r"^\d+\.\d+\.\d+\.\d+$", hostname)
        ):
            return False, "HTTP 链接主机名无效"
    if lowered.startswith("www.") or re.match(r"^https?:[^/]", lowered):
        return False, "链接缺少有效协议分隔"
    return True, ""


def _incomplete_end(text: str) -> str:
    value = _as_text(text).rstrip()
    if not value:
        return ""
    cleaned = value.rstrip("`）)]】\"”’'")
    if re.search(r"(?:\.\.\.|…)$", cleaned):
        return "以省略号/未完成标记结尾"
    stripped = cleaned.rstrip("。！？!?")
    if stripped != cleaned:
        # 有完整句末标点；只有明确悬空连接词/未完成短语才判未完成
        base = stripped.rstrip("，,、：:；;—-")
    else:
        base = cleaned
    if base.endswith(("例如", "比如", "包括", "以及", "但是", "然而", "因此", "所以", "其中")):
        return "以悬空连接词/列举词结尾"
    if base.endswith(("这说明", "这表明", "这意味着", "说明", "表明", "意味着", "证明")):
        return "停在未给出结论的推断短语"
    if base.endswith(("还需要进一步", "需要进一步", "将在下一", "详见下文", "待补充", "待完善", "待确定", "待续", "TODO", "TBD")):
        return "结尾明显未完成或待补充"
    if value[-1] in "，,、：:；;—-" or value.endswith("..."):
        return "以逗号/冒号/分号等未完成标点结尾"
    return ""


def _analyze_completeness(
    parsed: dict,
    body_text: str,
    references: list[dict],
    reference_start: int | None,
    article_title: str = "",
) -> tuple[dict, list[dict]]:
    issues: list[dict] = []
    unfinished: list[dict] = []
    unclosed: list[dict] = []
    malformed_links: list[dict] = []
    unmatched_references: list[dict] = []

    paragraphs = parsed.get("paragraphs") or []
    for paragraph in paragraphs:
        sentences = paragraph.get("sentences") or []
        if not sentences:
            continue
        last = sentences[-1]["text"]
        reason = _incomplete_end(last)
        if reason:
            unfinished.append({
                "paragraph_id": paragraph["paragraph_id"],
                "section": paragraph["section_title"],
                "line_start": paragraph["line_start"],
                "excerpt": last[:140],
                "reason": reason,
            })
        # 括号未闭合（排除链接/代码中的括号）
        cleaned = replace_links_and_images(paragraph["text"])
        for left_char, right_char, label in (("（", "）", "中文括号"), ("(", ")", "英文括号")):
            if cleaned.count(left_char) > cleaned.count(right_char):
                unclosed.append({
                    "paragraph_id": paragraph["paragraph_id"],
                    "section": paragraph["section_title"],
                    "line_start": paragraph["line_start"],
                    "excerpt": paragraph["text"][:140],
                    "message": f"{label}未闭合",
                })
        # 未闭合加粗/行内代码
        if cleaned.count("**") % 2 == 1:
            unclosed.append({
                "paragraph_id": paragraph["paragraph_id"],
                "section": paragraph["section_title"],
                "line_start": paragraph["line_start"],
                "excerpt": paragraph["text"][:140],
                "message": "加粗标记 ** 未闭合",
            })
        if cleaned.count("`") % 2 == 1:
            unclosed.append({
                "paragraph_id": paragraph["paragraph_id"],
                "section": paragraph["section_title"],
                "line_start": paragraph["line_start"],
                "excerpt": paragraph["text"][:140],
                "message": "行内代码标记 ` 未闭合",
            })

    for item in parsed.get("fence_issues") or []:
        unclosed.append({
            "paragraph_id": "",
            "section": "",
            "line_start": item.get("line_start"),
            "excerpt": "```",
            "message": item.get("message") or "代码围栏未闭合",
        })
    for item in parsed.get("directive_issues") or []:
        unclosed.append({
            "paragraph_id": "",
            "section": "",
            "line_start": item.get("line_start"),
            "excerpt": ":::",
            "message": item.get("message") or "结构化块未闭合",
        })

    lines = parsed.get("lines") or []
    for index, line in enumerate(lines, start=1):
        for match in _LINK_RE.finditer(line):
            url = match.group(3).strip()
            ok, reason = _valid_link_url(url)
            if not ok:
                malformed_links.append({
                    "line_start": index,
                    "excerpt": match.group(0)[:140],
                    "url": url[:120],
                    "reason": reason,
                })
        if _BROKEN_LINK_RE.search(line):
            malformed_links.append({
                "line_start": index,
                "excerpt": line.strip()[:140],
                "url": "",
                "reason": "Markdown 链接括号未闭合",
            })
        # 裸链接/畸形协议
        if re.search(r"(?:https?//|(?:https?://)\s|(?:https?://)[^\s]*[，。；])", line):
            if not any(item["line_start"] == index for item in malformed_links):
                malformed_links.append({
                    "line_start": index,
                    "excerpt": line.strip()[:140],
                    "url": "",
                    "reason": "裸链接协议格式错误",
                })

    # 参考来源必须能对应正文：标题/文件路径/URL 域名至少有一个能在正文找到线索
    body_lower = f"{article_title or ''}\n{body_text or ''}".lower()
    generic_titles = {
        "原始素材", "原始来源", "来源", "参考来源", "参考资料", "github 源码研究",
    }
    for ref in references:
        title = ref.get("title") or ""
        file_path = ref.get("file_path") or ""
        url = ref.get("url") or ""
        title_clean = re.sub(r"（[^）]*）", "", title).strip()
        if (
            not url
            and not file_path
            and (
                title_clean.lower() in generic_titles
                or re.fullmatch(r"第[一二三四五六七八九十0-9]+[章节部分]", title_clean)
            )
        ):
            # 事实清单里的章节定位不是外部参考链接，不做「无法对应正文」判断
            continue
        tokens = {
            token.lower()
            for token in re.findall(r"[A-Za-z][A-Za-z0-9_.-]{2,}|[\u4e00-\u9fff]{2}", title_clean)
            if token.lower() not in {"github", "source", "repo", "原始", "始素", "素材", "参考"}
        }
        matched = False
        if file_path:
            path_clean = re.sub(r":\d+(?:-\d+)?$", "", file_path)
            if path_clean.lower() in body_lower or Path_basename(path_clean).lower() in body_lower:
                matched = True
        if not matched and tokens and any(token in body_lower for token in tokens):
            matched = True
        if not matched and url:
            try:
                parsed_url = urlparse(url)
                host = (parsed_url.hostname or "").lower().removeprefix("www.")
                path_value = parsed_url.path
            except ValueError:
                host, path_value = "", ""
            if host and host in body_lower:
                matched = True
            if path_value and len(path_value.strip("/")) >= 4:
                segment = path_value.strip("/").split("/")[-1].lower()
                if segment and segment in body_lower:
                    matched = True
        if not matched and not tokens and not file_path and not url:
            continue
        if not matched:
            unmatched_references.append({
                "reference_id": ref.get("reference_id", ""),
                "line_start": ref.get("line_start"),
                "title": title[:120],
                "url": url[:160],
                "file_path": file_path,
                "reason": "参考来源的标题/文件路径/URL 均无法对应正文中的任何结论",
            })

    for item in unfinished:
        issues.append({
            "issue_type": "unfinished_sentence",
            "dimension": "completeness",
            "severity": "major",
            "section": item["section"],
            "paragraph_id": item["paragraph_id"],
            "line_start": item["line_start"],
            "excerpt": item["excerpt"],
            "message": f"存在未完成句子（{item['reason']}）：{item['excerpt'][:50]}",
            "reason": item["reason"],
            "suggestion": "补全句子或删除悬空片段，禁止留下半句话",
            "action": "complete",
            "must_fix": True,
        })
    for item in unclosed:
        issues.append({
            "issue_type": "unclosed_markdown_structure",
            "dimension": "completeness",
            "severity": "major",
            "section": item.get("section", ""),
            "paragraph_id": item.get("paragraph_id", ""),
            "line_start": item.get("line_start"),
            "excerpt": item.get("excerpt", ""),
            "message": f"Markdown 结构未闭合：{item['message']}",
            "reason": item["message"],
            "suggestion": "补齐对应的闭合标记（代码围栏 / ::: 块 / 加粗 / 行内代码 / 括号）",
            "action": "fix_markdown",
            "must_fix": True,
        })
    for item in malformed_links:
        issues.append({
            "issue_type": "malformed_link",
            "dimension": "completeness",
            "severity": "major",
            "section": "",
            "paragraph_id": "",
            "line_start": item["line_start"],
            "excerpt": item["excerpt"],
            "message": f"链接格式错误：{item['reason']}（{item['excerpt'][:50]}）",
            "reason": item["reason"],
            "suggestion": "修正为合法 Markdown 链接与 URL，无法修复则删除链接",
            "action": "fix_link",
            "must_fix": True,
        })
    for item in unmatched_references:
        issues.append({
            "issue_type": "reference_not_corresponding",
            "dimension": "completeness",
            "severity": "major",
            "section": "参考来源",
            "paragraph_id": "",
            "line_start": item.get("line_start"),
            "excerpt": f"{item.get('title', '')} {item.get('url', '')}".strip()[:140],
            "message": f"参考来源无法对应正文结论：{item.get('title') or item.get('url')}",
            "reason": item["reason"],
            "suggestion": "删除无法对应正文的参考来源，或在正文补充对应结论与引用",
            "action": "fix_reference",
            "must_fix": True,
        })

    report = {
        "ok": not issues,
        "issues": issues,
        "unfinished_sentences": unfinished[:20],
        "unclosed_structures": unclosed[:20],
        "malformed_links": malformed_links[:20],
        "unmatched_references": unmatched_references[:12],
        "metrics": {
            "issues": len(issues),
            "unfinished_sentences": len(unfinished),
            "unclosed_structures": len(unclosed),
            "malformed_links": len(malformed_links),
            "unmatched_references": len(unmatched_references),
            "references": len(references),
        },
    }
    return report, issues


def Path_basename(path: str) -> str:
    return str(path or "").replace("\\", "/").rstrip("/").split("/")[-1]


def _opening_pattern(text: str) -> str:
    value = _as_text(text)
    match = re.match(
        r"^(首先|其次|再次|最后|此外|同时|另外|与此同时|值得注意的是|需要指出的是|"
        r"不可否认|众所周知|总的来说|综上所述|总而言之|换句话说|也就是说|不难发现|"
        r"由此可见|从[^，。；\n]{1,10}来看|随着[^，。；\n]{1,24}(?:的发展|兴起|普及)|"
        r"在当今|本章将|本节将|下面我们|接下来我们)",
        value,
    )
    if match:
        return match.group(1)
    first_clause = re.split(r"[，,。；;：:]", value)[0].strip()
    return first_clause[:8] if len(first_clause) <= 12 else ""


def _analyze_template_expressions(
    sections: list[dict],
    paragraphs: list[dict],
    *,
    article_type: str = "",
) -> tuple[dict, list[dict]]:
    issues: list[dict] = []
    all_text = "\n".join(paragraph.get("text", "") for paragraph in paragraphs)
    non_code = re.sub(r"```[\s\S]*?```", "", all_text)
    expression_counts: dict[str, int] = {}
    for marker in _FIXED_EXPRESSIONS:
        count = non_code.count(marker)
        if count:
            expression_counts[marker] = count

    opening_groups: dict[str, list[dict]] = {}
    summary_sections: list[dict] = []
    empty_transitions: list[dict] = []
    transition_start_counts: Counter = Counter()
    for section in sections:
        sec_sentences = _section_sentences(section)
        if not sec_sentences:
            continue
        first = sec_sentences[0]
        pattern = _opening_pattern(first["text"])
        if pattern:
            opening_groups.setdefault(pattern, []).append({
                "section": section.get("title", ""),
                "section_id": section.get("section_id", ""),
                "paragraph_id": first["paragraph_id"],
                "line_start": first["line_start"],
                "text": first["text"][:120],
            })
        last = sec_sentences[-1]
        summary_markers = (
            "综上所述", "总而言之", "总的来说", "总之", "由此可见", "换句话说", "也就是说", "这意味着",
        )
        summary_marker = next(
            (marker for marker in summary_markers if marker in last["text"]),
            "",
        )
        if summary_marker or re.match(r"^(?:通过|从).{1,24}(?:可以|足以|能够)(?:看到|说明|证明|判断)", last["text"]):
            summary_sections.append({
                "section": section.get("title", ""),
                "section_id": section.get("section_id", ""),
                "paragraph_id": last["paragraph_id"],
                "line_start": last["line_start"],
                "marker": summary_marker or "每章固定总结句",
                "text": last["text"][:120],
            })
        for sentence in sec_sentences:
            text = sentence["text"]
            normalized = sentence["normalized"]
            if _PURE_TRANSITION_RE.match(normalized) or (
                _TRANSITION_START_RE.match(text) and len(_compact(text)) <= 12
            ):
                empty_transitions.append({
                    "section": section.get("title", ""),
                    "paragraph_id": sentence["paragraph_id"],
                    "line_start": sentence["line_start"],
                    "text": text[:120],
                })
            match = _TRANSITION_START_RE.match(text)
            if match:
                transition_start_counts[match.group(0)] += 1

    for pattern, items in opening_groups.items():
        if len(items) < 3 and not (len(items) >= 2 and pattern in {"本章将", "本节将", "值得注意的是", "综上所述", "总的来说"}):
            continue
        issues.append({
            "issue_type": "repeated_section_opening",
            "dimension": "ai_template_expressions",
            "severity": "major" if len(items) >= 3 else "minor",
            "section": items[-1]["section"],
            "paragraph_id": items[-1]["paragraph_id"],
            "line_start": items[-1]["line_start"],
            "excerpt": items[-1]["text"],
            "message": f"多个章节机械使用相同开头模板「{pattern}」（{len(items)} 处）",
            "reason": "章节开头重复使用模板化过渡，会削弱结构变化与信息密度",
            "suggestion": "删除重复过渡句，直接从该章特有的问题或新增信息切入；禁止只换同义词",
            "action": "delete",
            "must_fix": len(items) >= 3,
        })

    # 重复转折/过渡句：同一过渡词在同段或多个段落开头出现多次
    for marker, count in transition_start_counts.items():
        if count < 3:
            continue
        if any(issue["issue_type"] == "repeated_section_opening" and marker in issue["message"] for issue in issues):
            continue
        issues.append({
            "issue_type": "repeated_transition",
            "dimension": "ai_template_expressions",
            "severity": "major",
            "section": "",
            "paragraph_id": "",
            "line_start": None,
            "excerpt": f"{marker}（{count} 次）",
            "message": f"过渡句模板「{marker}」重复使用 {count} 次",
            "reason": "大量段落以相同过渡词开头，属于 AI 模板化表达",
            "suggestion": "删除无信息价值的过渡句，或用具体技术细节直接衔接；禁止仅替换同义词",
            "action": "delete",
            "must_fix": True,
        })

    for marker, count in expression_counts.items():
        if count < 3:
            continue
        if any(issue["issue_type"] == "repeated_transition" and marker in issue["message"] for issue in issues):
            continue
        issues.append({
            "issue_type": "fixed_expression_overuse",
            "dimension": "ai_template_expressions",
            "severity": "major",
            "section": "",
            "paragraph_id": "",
            "line_start": None,
            "excerpt": f"{marker}（{count} 次）",
            "message": f"模板化表达「{marker}」过度使用（{count} 次）",
            "reason": "重复的转折/总结/开头句式会形成机械的 AI 文风",
            "suggestion": "删除无信息量的模板句，保留真正推进论证的句子；禁止仅做同义词替换",
            "action": "delete",
            "must_fix": True,
        })

    if len(summary_sections) >= 2 and (
        len(summary_sections) >= max(2, len(sections) // 2 + 1)
        or len({item["marker"] for item in summary_sections}) <= 2
    ):
        last_item = summary_sections[-1]
        issues.append({
            "issue_type": "mechanical_section_summary",
            "dimension": "ai_template_expressions",
            "severity": "major",
            "section": last_item["section"],
            "paragraph_id": last_item["paragraph_id"],
            "line_start": last_item["line_start"],
            "excerpt": " / ".join(item["text"][:40] for item in summary_sections[:3]),
            "message": f"{len(summary_sections)} 个章节机械使用固定的观点总结结构",
            "reason": "多章结尾都以总结/升华句收束，形成固定模板，且部分总结没有新增信息",
            "suggestion": "删除空泛总结句，章节结尾改为具体结论、限制条件或未决问题",
            "action": "delete",
            "must_fix": True,
        })

    is_project = (
        normalize_article_type(article_type) == "project_recommendation"
        if article_type
        else False
    )
    for item in empty_transitions:
        issues.append({
            "issue_type": "empty_transition",
            "dimension": "ai_template_expressions",
            "severity": "minor",
            "section": item["section"],
            "paragraph_id": item["paragraph_id"],
            "line_start": item["line_start"],
            "excerpt": item["text"],
            "message": f"存在没有信息价值的过渡句：{item['text'][:50]}",
            "reason": "句子只承担过渡功能，没有事实、源码发现或判断",
            "suggestion": "删除该过渡句，或补充具体信息后与相邻段落直接衔接；不要用总结句替代",
            "action": "delete",
            # 项目推荐明确要求删除没有信息增量的过渡段，进入 quality_revise 必须修复项。
            "must_fix": is_project,
        })

    unique_issues: list[dict] = []
    seen: set[tuple] = set()
    for issue in issues:
        key = (issue["issue_type"], issue.get("paragraph_id", ""), issue.get("excerpt", "")[:40])
        if key in seen:
            continue
        seen.add(key)
        unique_issues.append(issue)
    penalties = sum(12 if item["severity"] == "major" else 4 for item in unique_issues)
    return {
        "score": max(0, 100 - penalties),
        "issues": unique_issues[:30],
        "expression_counts": expression_counts,
        "opening_template_counts": {key: len(value) for key, value in opening_groups.items()},
        "repeated_opening_patterns": [
            {"pattern": key, "count": len(value), "sections": [item["section"] for item in value]}
            for key, value in opening_groups.items()
            if len(value) >= 2
        ],
        "mechanical_summary_sections": summary_sections,
        "empty_transitions": empty_transitions[:12],
        "metrics": {
            "issues": len(unique_issues),
            "repeated_section_openings": len([i for i in unique_issues if i["issue_type"] == "repeated_section_opening"]),
            "repeated_transitions": len([i for i in unique_issues if i["issue_type"] == "repeated_transition"]),
            "fixed_expression_overuse": len([i for i in unique_issues if i["issue_type"] == "fixed_expression_overuse"]),
            "mechanical_summary": len([i for i in unique_issues if i["issue_type"] == "mechanical_section_summary"]),
            "empty_transitions": len(empty_transitions),
        },
    }, unique_issues


_PROJECT_ROLE_LABELS = {
    "opening": "开头：读者痛点与项目定位",
    "capability": "核心能力/亮点",
    "performance": "性能数据与测试口径",
    "plugin": "插件能力与生态",
    "usage": "安装/使用门槛",
    "boundary": "适用边界与采用判断",
    "other": "其他",
}


def _project_issue(
    issue_type: str,
    message: str,
    *,
    section: str = "",
    paragraph_id: str = "",
    line_start: int | None = None,
    excerpt: str = "",
    reason: str = "",
    suggestion: str = "",
    action: str = "rewrite",
    severity: str = "major",
    must_fix: bool = True,
) -> dict:
    return {
        "issue_type": issue_type,
        "dimension": "project_editorial",
        "severity": severity,
        "section": section,
        "paragraph_id": paragraph_id,
        "line_start": line_start,
        "excerpt": excerpt[:160],
        "message": message,
        "reason": reason,
        "suggestion": suggestion,
        "action": action,
        "must_fix": must_fix,
        "forbid_synonym_rewrite": True,
        "preserve_technical_accuracy": True,
    }


def _project_role_for_section(section: dict, *, is_last: bool = False) -> str:
    title = _as_text(section.get("title"))
    body = _as_text(section.get("content"))
    title_lower = title.lower()
    body_lower = body.lower()

    def title_hit(markers: tuple[str, ...]) -> bool:
        return any(marker.lower() in title_lower for marker in markers)

    if title_hit(_PROJECT_PERFORMANCE_TITLE_MARKERS):
        return "performance"
    if title_hit(_PROJECT_PLUGIN_TITLE_MARKERS):
        return "plugin"
    if title_hit(_PROJECT_BOUNDARY_TITLE_MARKERS):
        return "boundary"
    if title_hit(_PROJECT_USAGE_TITLE_MARKERS):
        return "usage"
    if title_hit(_PROJECT_OPENING_TITLE_MARKERS):
        return "opening"
    if title_hit(_PROJECT_CAPABILITY_TITLE_MARKERS):
        return "capability"

    perf_hits = sum(
        1 for marker in _PROJECT_PERFORMANCE_TITLE_MARKERS if marker.lower() in body_lower
    )
    if perf_hits >= 2 or (
        bool(_PROJECT_PERF_NUMBER_RE.search(body))
        and any(marker in body_lower for marker in _PROJECT_PERFORMANCE_CONDITION_MARKERS)
    ):
        return "performance"
    if any(marker.lower() in body_lower for marker in ("插件", "扩展", "生态", "plugin")):
        return "plugin"
    if any(marker in body for marker in _PROJECT_ADOPTION_MARKERS) and (
        is_last or any(marker in body for marker in ("适合", "不适合", "先等等", "值得") )
    ):
        return "boundary"
    if any(marker.lower() in body_lower for marker in _PROJECT_USAGE_TITLE_MARKERS):
        return "usage"
    if any(marker in body for marker in _PROJECT_CAPABILITY_TITLE_MARKERS):
        return "capability"
    return "other"


def _project_title_analysis(title: str, content: str) -> tuple[dict, list[dict]]:
    value = _as_text(title)
    if not value:
        return {
            "checked": False,
            "title": "",
            "specific": True,
            "generic_markers": [],
            "length": 0,
            "issues": [],
        }, []
    compact = re.sub(r"\s+", "", value)
    generic_markers = [
        marker for marker in _PROJECT_TITLE_GENERIC_MARKERS if marker in value
    ]
    content_lower = (content or "").lower()
    specific_tokens = [
        marker for marker in _PROJECT_TITLE_SPECIFIC_MARKERS if marker.lower() in value.lower()
    ]
    has_number = bool(re.search(r"\d", value))
    has_proper_noun = bool(re.search(r"[A-Za-z][A-Za-z0-9_.-]{1,}", value))
    content_anchor = any(
        token and token in content_lower
        for token in re.findall(r"[A-Za-z][A-Za-z0-9_.-]{2,}", value)
    )
    specific = bool(
        has_number
        or specific_tokens
        or (has_proper_noun and (content_anchor or len(compact) >= 8))
        or (len(compact) >= 14 and content_anchor)
    )
    issues: list[dict] = []
    if generic_markers:
        issues.append(_project_issue(
            "project_title_generic",
            f"标题偏模板化/夸张，缺少具体信息：{value[:60]}",
            excerpt=value,
            reason="标题含「" + "、".join(generic_markers[:4]) + "」等模板或夸张词",
            suggestion="标题具体到项目名、核心能力或关键数据（含必要限定），去掉模板词和营销词",
        ))
    elif not specific:
        issues.append(_project_issue(
            "project_title_not_specific",
            f"标题信息量不足，读者难以判断文章具体讲什么：{value[:60]}",
            excerpt=value,
            reason="标题没有项目名/具体能力/关键数据或可核对主题词",
            suggestion="把标题改具体：项目名 + 一个核心能力或关键数据 + 读者判断对象",
            severity="minor",
            must_fix=False,
        ))
    if len(compact) > 42:
        issues.append(_project_issue(
            "project_title_too_long",
            f"标题偏长（{len(compact)} 字），公众号列表可能被截断：{value[:60]}",
            excerpt=value,
            reason="标题超过移动端列表的舒适阅读长度",
            suggestion="压缩到 15-28 字，保留项目名与一个最有信息量的点",
            severity="minor",
            must_fix=False,
        ))
    return {
        "checked": True,
        "title": value,
        "specific": specific,
        "generic_markers": generic_markers,
        "specific_markers": specific_tokens[:8],
        "has_number": has_number,
        "has_proper_noun": has_proper_noun,
        "length": len(compact),
        "issues": issues,
    }, issues


def _analyze_project_editorial(
    content: str,
    sections: list[dict],
    *,
    facts: list[dict],
    claims: list[dict],
    title: str = "",
    repetition: dict | None = None,
    increment: dict | None = None,
    template_expressions: dict | None = None,
    type_checks: dict | None = None,
) -> tuple[dict, list[dict]]:
    """项目推荐编辑质量：开头/章节职责/压缩/作者风格/标题结尾（复用既有指标）。"""
    total_chars = len(re.sub(r"\s+", "", content or ""))
    assessable = len(sections) >= 2 and total_chars >= 160
    repetition = repetition or {}
    increment = increment or {}
    template_expressions = template_expressions or {}
    type_checks = type_checks or {}
    issues: list[dict] = []
    seen: set[tuple[str, str, str]] = set()

    def add(issue: dict) -> None:
        key = (
            str(issue.get("issue_type") or ""),
            str(issue.get("section") or ""),
            str(issue.get("excerpt") or "")[:40],
        )
        if key in seen:
            return
        seen.add(key)
        issues.append(issue)

    title_report, title_issues = _project_title_analysis(title, content)
    for item in title_issues:
        add(item)

    style_metrics = author_style_metrics(content)
    opening_report: dict = {
        "pain_point_present": True,
        "pain_markers": [],
        "positioning_present": True,
        "positioning_early": True,
        "positioning_paragraph": -1,
        "data_points": [],
        "data_point_count": 0,
        "data_qualified": True,
        "feature_markers": [],
        "feature_dump": False,
    }
    section_reports: list[dict] = []
    performance_sections: list[dict] = []
    plugin_sections: list[dict] = []
    ending_report: dict = {}

    if assessable:
        first = sections[0]
        first_paragraphs = first.get("paragraphs") or []
        # 开头评估只看第一节前两段，不借用下一节内容，避免把后文限定误算成开头。
        early_paragraphs = first_paragraphs[:2]
        opening_text = "\n".join(
            [str(first.get("title") or "")]
            + [str(item.get("text") or "") for item in early_paragraphs]
        )
        opening_lower = opening_text.lower()
        pain_markers = [m for m in _PROJECT_PAIN_MARKERS if m in opening_text]
        pain_point_present = bool(pain_markers) or bool(
            re.search(r"(?:你|团队|开发者).{0,24}(?:有没有|是不是|还在|每次|经常|总在)", opening_text)
        )
        positioning_paragraph = -1
        for index, paragraph in enumerate(early_paragraphs):
            paragraph_text = str(paragraph.get("text") or "")
            if any(marker in paragraph_text for marker in _PROJECT_POSITIONING_MARKERS):
                positioning_paragraph = index
                break
        positioning_early = positioning_paragraph >= 0
        positioning_present = positioning_early or any(
            any(marker in str(p.get("text") or "") for marker in _PROJECT_POSITIONING_MARKERS)
            for p in first_paragraphs
        )
        data_points = list(dict.fromkeys(
            match.group(0).strip() for match in _PROJECT_PERF_NUMBER_RE.finditer(opening_text)
        ))
        data_qualified = bool(data_points) and any(
            marker in opening_lower for marker in _PROJECT_QUALIFIER_MARKERS
        ) or not data_points
        feature_markers = [
            marker for marker in _PROJECT_CAPABILITY_MARKERS
            if marker.lower() in opening_lower
        ]
        feature_dump = len(feature_markers) >= 4 or bool(
            re.search(r"(?:支持|可以|还有)[^。！？]{0,24}(?:、|，|和|与)[^。！？]{0,24}(?:支持|可以|还有)", opening_text)
        )
        opening_report = {
            "pain_point_present": bool(pain_point_present),
            "pain_markers": pain_markers[:8],
            "positioning_present": bool(positioning_present),
            "positioning_early": bool(positioning_early),
            "positioning_paragraph": positioning_paragraph,
            "data_points": data_points[:6],
            "data_point_count": len(data_points),
            "data_qualified": bool(data_qualified),
            "feature_markers": feature_markers[:8],
            "feature_dump": bool(feature_dump),
            "excerpt": opening_text[:240],
        }
        first_pid = (first_paragraphs[0] if first_paragraphs else {}).get("paragraph_id", "")
        first_line = (first_paragraphs[0] if first_paragraphs else {}).get("line_start")
        first_title = str(first.get("title") or "开头")
        if not pain_point_present:
            add(_project_issue(
                "project_opening_pain_missing",
                f"开头「{first_title}」没有从开发者/读者真实痛点切入",
                section=first_title,
                paragraph_id=first_pid,
                line_start=first_line,
                excerpt=opening_text[:140],
                reason="前两段更像项目简介或功能说明，读者难以快速对号入座",
                suggestion="用一个具体的开发/团队麻烦或场景开头（如资料散落、反复切换工具），再引出项目",
                severity="major" if positioning_present else "minor",
                must_fix=bool(positioning_present),
            ))
        if not positioning_early:
            add(_project_issue(
                "project_opening_positioning_late",
                f"开头「{first_title}」没有尽早交代项目定位",
                section=first_title,
                paragraph_id=first_pid,
                line_start=first_line,
                excerpt=opening_text[:140],
                reason="前三段内没有说明项目是什么、面向谁、解决什么问题",
                suggestion="在前两段内用一句话交代项目定位，不要先铺功能或背景",
                severity="major" if positioning_present else "minor",
                must_fix=bool(positioning_present),
            ))
        if feature_dump:
            add(_project_issue(
                "project_opening_feature_dump",
                "开头堆叠了过多功能/能力词，焦点不够集中",
                section=first_title,
                paragraph_id=first_pid,
                line_start=first_line,
                excerpt=opening_text[:140],
                reason="开头出现多个功能卖点：" + "、".join(feature_markers[:5]),
                suggestion="开头只保留读者痛点和项目定位，功能卖点留到各自章节展开",
            ))
        if len(data_points) >= 2:
            add(_project_issue(
                "project_opening_data_overload",
                "开头同时塞入多个性能/结果数据，读者抓不住重点",
                section=first_title,
                paragraph_id=first_pid,
                line_start=first_line,
                excerpt=opening_text[:140],
                reason="开头数据点：" + "、".join(data_points[:4]),
                suggestion="只选一个最有吸引力且证据充分的数据；其他数据放到对应章节说明口径",
            ))
        elif len(data_points) == 1 and not data_qualified:
            add(_project_issue(
                "project_opening_data_unqualified",
                f"开头数据「{data_points[0]}」缺少来源、测试条件或适用边界",
                section=first_title,
                paragraph_id=first_pid,
                line_start=first_line,
                excerpt=opening_text[:140],
                reason="性能数字作为钩子时也需要让读者知道它来自 README/测试集还是实测，以及适用条件",
                suggestion="补来源与条件（如按 README、100 个节点测试集），或把细节移到性能章节再完整说明",
            ))

        # 章节职责：性能、插件、结束判断分别承担唯一主要任务。
        for index, section in enumerate(sections):
            is_last = index == len(sections) - 1
            role = _project_role_for_section(section, is_last=is_last)
            title_value = str(section.get("title") or f"第 {index + 1} 节")
            body = str(section.get("content") or "")
            body_lower = body.lower()
            paragraphs = section.get("paragraphs") or []
            first_paragraph = paragraphs[0] if paragraphs else {}
            report_item = {
                "section_id": str(section.get("section_id") or f"section-{index + 1}"),
                "title": title_value,
                "role": role,
                "role_label": _PROJECT_ROLE_LABELS.get(role, role),
                "is_ending": bool(is_last),
                "issues": [],
            }
            role_issues: list[dict] = []
            if role == "performance":
                performance_sections.append({"title": title_value, "section_id": report_item["section_id"]})
                has_data = bool(_PROJECT_PERF_NUMBER_RE.search(body))
                condition_present = any(
                    marker in body_lower for marker in _PROJECT_PERFORMANCE_CONDITION_MARKERS
                )
                if has_data and not condition_present:
                    role_issues.append(_project_issue(
                        "project_performance_condition_missing",
                        f"性能章节「{title_value}」给了数据，但没有说明测试条件或来源",
                        section=title_value,
                        paragraph_id=str(first_paragraph.get("paragraph_id") or ""),
                        line_start=first_paragraph.get("line_start"),
                        excerpt=body[:140],
                        reason="性能数据脱离测试集、环境、样本、口径或来源，容易被读者当成普遍结论",
                        suggestion="在同一章节写清数据、来源（README/项目自述/实测）、测试集/环境/样本与不能外推的边界",
                    ))
                plugin_hits = [
                    marker for marker in _PROJECT_PLUGIN_CAPABILITY_MARKERS
                    if marker in body_lower
                ]
                if has_data and len(plugin_hits) >= 2:
                    role_issues.append(_project_issue(
                        "project_section_role_mixed",
                        f"性能章节「{title_value}」同时展开插件/生态内容，承担了两个任务",
                        section=title_value,
                        paragraph_id=str(first_paragraph.get("paragraph_id") or ""),
                        line_start=first_paragraph.get("line_start"),
                        excerpt=body[:140],
                        reason="性能章节只负责性能与测试口径；插件能力与生态放到插件章节，避免重复结论",
                        suggestion="把插件/生态判断移出性能章节，只保留与性能数据直接相关的限定",
                    ))
            if role == "plugin":
                plugin_sections.append({"title": title_value, "section_id": report_item["section_id"]})
                capability_present = any(
                    marker in body_lower for marker in _PROJECT_PLUGIN_CAPABILITY_MARKERS
                )
                ecosystem_present = any(
                    marker in body_lower for marker in _PROJECT_PLUGIN_ECOSYSTEM_MARKERS
                )
                if not capability_present and not ecosystem_present:
                    role_issues.append(_project_issue(
                        "project_plugin_scope_missing",
                        f"插件章节「{title_value}」没有讲清插件能力或生态现状",
                        section=title_value,
                        paragraph_id=str(first_paragraph.get("paragraph_id") or ""),
                        line_start=first_paragraph.get("line_start"),
                        excerpt=body[:140],
                        reason="插件章节的读者价值是说明插件能做什么、生态是否成熟、接入代价是什么",
                        suggestion="补插件能力（能扩展什么/怎么接入）与生态边界（成熟度、示例、维护成本）",
                    ))
                elif not ecosystem_present:
                    role_issues.append(_project_issue(
                        "project_plugin_ecosystem_missing",
                        f"插件章节「{title_value}」只讲了能力，没有交代生态/成熟度边界",
                        section=title_value,
                        paragraph_id=str(first_paragraph.get("paragraph_id") or ""),
                        line_start=first_paragraph.get("line_start"),
                        excerpt=body[:140],
                        reason="读者需要知道插件生态是否成熟、是否值得现在投入接入",
                        suggestion="补一句生态现状或限制（现成插件数量、文档示例、维护情况或仍在早期）",
                    ))
            report_item["issues"] = role_issues
            for issue in role_issues:
                add(issue)
            section_reports.append(report_item)

        # 重复职责：多个性能章节或多个插件章节应合并。
        for role_name, items in (("performance", performance_sections), ("plugin", plugin_sections)):
            if len(items) >= 2:
                add(_project_issue(
                    "project_section_responsibility_duplicate",
                    f"有 {len(items)} 个章节都在承担「{_PROJECT_ROLE_LABELS[role_name]}」任务",
                    section=items[-1]["title"],
                    excerpt="、".join(item["title"] for item in items[:4]),
                    reason="同一职责拆成多个章节容易反复解释同一个结论",
                    suggestion="合并为一个章节，保留最完整的性能/插件信息，删除其他章节的重复解释",
                    action="merge",
                ))

        last = sections[-1]
        last_title = str(last.get("title") or "结尾")
        last_body = str(last.get("content") or "")
        last_text = last_title + "\n" + last_body
        adoption_present = any(marker in last_text for marker in _PROJECT_ADOPTION_MARKERS)
        action_present = any(marker in last_text for marker in _PROJECT_ENDING_ACTION_MARKERS)
        ending_repeats = [
            item for item in (repetition.get("repeated_conclusions") or [])
            if isinstance(item, dict) and last_title in (item.get("sections") or [])
        ]
        last_paragraphs = last.get("paragraphs") or []
        last_para = last_paragraphs[0] if last_paragraphs else {}
        ending_report = {
            "section": last_title,
            "adoption_judgment_present": bool(adoption_present),
            "action_or_boundary_present": bool(action_present),
            "repeats_conclusion": bool(ending_repeats),
            "repeated_conclusions": len(ending_repeats),
            "excerpt": last_text[:200],
        }
        if not adoption_present or not action_present:
            missing = []
            if not adoption_present:
                missing.append("明确的采用判断（适合/不适合/先等等/值得试）")
            if not action_present:
                missing.append("采用前要核对的条件或下一步动作")
            add(_project_issue(
                "project_ending_adoption_gap",
                f"结尾「{last_title}」缺少有价值的采用判断：" + "；".join(missing),
                section=last_title,
                paragraph_id=str(last_para.get("paragraph_id") or ""),
                line_start=last_para.get("line_start"),
                excerpt=last_text[:140],
                reason="结尾没有把前文取舍收束成读者可执行的采用判断",
                suggestion="结尾明确谁适合试、谁先等等，并给出采用前要核对的一两个条件或下一步动作；不要复述正文结论",
            ))
        if not style_metrics["explicit_judgment_count"]:
            add(_project_issue(
                "project_author_judgment_missing",
                "全文缺少明确的作者判断，读起来更像资料整理",
                section=last_title,
                excerpt=style_metrics.get("excerpt") or "",
                reason="项目推荐需要作者基于事实给出有边界的取舍/推荐判断",
                suggestion="保留作者判断（例如更适合谁、谁先等等、值得先试哪一步），并说明依据和适用条件",
                action="add_info",
            ))

    # 压缩指标复用已有 Editorial Quality 结果，不重复检测一遍。
    repeated_conclusions = repetition.get("repeated_conclusions") or []
    duplicate_recommendations = sum(
        1 for item in repeated_conclusions
        if isinstance(item, dict)
        and any(marker in str(item.get("conclusion") or "") for marker in _PROJECT_ADOPTION_MARKERS)
    )
    compression = {
        "repeated_conclusions": len(repeated_conclusions),
        "meaningless_repetitions": len(repetition.get("meaningless_repetitions") or []),
        "section_topic_duplicates": len(repetition.get("section_topic_duplicates") or []),
        "empty_transitions": len(template_expressions.get("empty_transitions") or []),
        "low_increment_sections": len(increment.get("low_increment_sections") or []),
        "duplicate_recommendation_judgments": duplicate_recommendations,
        "chapter_repetition_degree": repetition.get("degree", 0),
        "information_increment_score": increment.get("score", 0),
    }

    fact_retention: dict = {
        "checked": bool(facts),
        "facts_total": len(facts),
        "facts_present": 0,
        "ratio": 1.0,
        "missing_fact_ids": [],
        "missing_facts": [],
        "qualifier_markers": [],
        "qualifier_count": 0,
    }
    if facts:
        present = 0
        missing_ids: list[str] = []
        missing_texts: list[str] = []
        for fact in facts:
            if _fact_matches(fact, content or ""):
                present += 1
            else:
                missing_ids.append(_as_text(fact.get("fact_id")))
                missing_texts.append(_fact_text(fact)[:120])
        fact_retention.update({
            "facts_present": present,
            "ratio": round(present / len(facts), 3) if facts else 1.0,
            "missing_fact_ids": missing_ids,
            "missing_facts": missing_texts,
        })
    content_lower = (content or "").lower()
    qualifier_hits = [
        marker for marker in _PROJECT_QUALIFIER_MARKERS if marker in content_lower
    ]
    fact_retention["qualifier_markers"] = qualifier_hits
    fact_retention["qualifier_count"] = len(qualifier_hits)

    penalties = sum(15 if issue.get("must_fix") else 5 for issue in issues)
    score = max(0.0, 100.0 - penalties)
    report = {
        "applicable": True,
        "article_type": "project_recommendation",
        "ok": not any(issue.get("must_fix") for issue in issues),
        "score": round(score, 1),
        "opening": opening_report,
        "sections": section_reports,
        "ending": ending_report,
        "title": title_report,
        "compression": compression,
        "fact_retention": fact_retention,
        "style": style_metrics,
        "issues": issues,
        "metrics": {
            "issues": len(issues),
            "must_fix": sum(1 for issue in issues if issue.get("must_fix")),
            "opening_pain_point_present": bool(opening_report.get("pain_point_present")),
            "opening_positioning_early": bool(opening_report.get("positioning_early")),
            "opening_data_point_count": int(opening_report.get("data_point_count") or 0),
            "opening_feature_dump": bool(opening_report.get("feature_dump")),
            "performance_sections": len(performance_sections),
            "plugin_sections": len(plugin_sections),
            "ending_adoption_present": bool(ending_report.get("adoption_judgment_present")),
            "title_specific": bool(title_report.get("specific")),
            "repeated_conclusions": compression["repeated_conclusions"],
            "empty_transitions": compression["empty_transitions"],
            "low_increment_sections": compression["low_increment_sections"],
            "fact_retention_ratio": fact_retention["ratio"],
            "short_paragraph_ratio": style_metrics.get("short_paragraph_ratio", 0),
            "explicit_judgment_count": style_metrics.get("explicit_judgment_count", 0),
            "marketing_term_count": style_metrics.get("marketing_term_count", 0),
        },
    }
    return report, issues


# ---------------------------------------------------------------------------
# 深度分析专属编辑质量标准（章节职责集中度、Benchmark 重复、结构块密度）
# ---------------------------------------------------------------------------
_DEEP_PERF_TITLE_MARKERS = (
    "性能", "速度", "延迟", "基准", "benchmark", "跑分", "耗时", "启动",
)
_DEEP_MEMORY_TITLE_MARKERS = ("内存", "memory", "USS", "RSS")
_DEEP_ARCH_TITLE_MARKERS = (
    "架构", "内核", "源码", "实现", "设计", "语言支持", "crate", "Rust",
)
_DEEP_PLUGIN_TITLE_MARKERS = ("插件", "plugin", "扩展机制", "沙箱")
_DEEP_ADOPTION_TITLE_MARKERS = (
    "适合", "采用", "值不值", "判断", "边界", "先等等", "该不该", "结论",
    "谁用", "要不要",
)
_DEEP_BENCHMARK_CONTEXT_MARKERS = (
    "测试环境", "warm cache", "热缓存", "中位数", "测试条件", "基准测试", "基准数据",
)
_DEEP_FINAL_NON_ADOPTION_MARKERS = (
    "许可证", "Apache", "LICENSE", "THIRD_PARTY", "安装", "Homebrew", "brew install",
    "Releases", "下载", "Discord", "QQ", "微信群", "CONTRIBUTING", "贡献指引",
    "多语言 README", "社区渠道", "版权",
)
_DEEP_UNIT_TOKEN_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|ms|毫秒|秒|分钟|s|倍|MB|GB|KB|QPS|TPS)",
    re.IGNORECASE,
)
_DEEP_MEMORY_METRIC_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:MB|GB|KB)", re.IGNORECASE)
_DEEP_STRUCTURE_BLOCK_RE = re.compile(r"^\s*:::\s*([A-Za-z][A-Za-z0-9_-]*)?\s*$")
_DEEP_CRATE_PATH_RE = re.compile(r"crates/[A-Za-z0-9_-]+")
_DEEP_TOPIC_LABELS = {
    "performance": "性能/基准数据",
    "memory": "内存数据",
    "architecture": "架构解释",
    "plugin": "插件机制与生态",
}


def _deep_issue(
    issue_type: str,
    message: str,
    *,
    section: str = "",
    paragraph_id: str = "",
    line_start: int | None = None,
    excerpt: str = "",
    reason: str = "",
    suggestion: str = "",
    action: str = "rewrite",
    severity: str = "major",
    must_fix: bool = True,
) -> dict:
    issue = _project_issue(
        issue_type,
        message,
        section=section,
        paragraph_id=paragraph_id,
        line_start=line_start,
        excerpt=excerpt,
        reason=reason,
        suggestion=suggestion,
        action=action,
        severity=severity,
        must_fix=must_fix,
    )
    issue["dimension"] = "deep_analysis_editorial"
    return issue


def _deep_topic_signals(section: dict) -> dict[str, bool]:
    title = _as_text(section.get("title"))
    body = _as_text(section.get("content"))
    title_lower = title.lower()
    body_lower = body.lower()
    tokens = _DEEP_UNIT_TOKEN_RE.findall(body)

    def title_hit(markers: tuple[str, ...]) -> bool:
        return any(marker.lower() in title_lower for marker in markers)

    perf_context = any(
        marker.lower() in body_lower
        for marker in (
            "CPU Ready", "CPU 时间", "窗口显示", "窗口打开", "退出耗时", "退出时间",
            "启动耗时", "启动时间", "延迟",
        )
    )
    performance = title_hit(_DEEP_PERF_TITLE_MARKERS) or bool(
        re.search(r"\d+(?:\.\d+)?\s*(?:秒|ms|毫秒|倍)", title, re.IGNORECASE)
    ) or (perf_context and len(tokens) >= 2)
    memory = title_hit(_DEEP_MEMORY_TITLE_MARKERS) or (
        any(marker in body for marker in ("内存占用", "内存指标", "内存账", "USS", "RSS"))
        and bool(_DEEP_MEMORY_METRIC_RE.search(body))
    )
    plugin = title_hit(_DEEP_PLUGIN_TITLE_MARKERS) or (
        body.count("插件") >= 2
        and any(marker in body for marker in ("WebAssembly", "WASM", "wasm"))
    )
    arch_hits = [
        marker for marker in ("Rust", "JVM", "crate", "Cargo", "源码", "模块", "运行时", "JIT", "编译", "架构", "内核")
        if marker.lower() in body_lower
    ]
    architecture = title_hit(_DEEP_ARCH_TITLE_MARKERS) or len(arch_hits) >= 3
    adoption = title_hit(_DEEP_ADOPTION_TITLE_MARKERS) or (
        any(marker in body for marker in ("适合", "不适合"))
        and any(marker in body for marker in ("采用", "建议", "先等等", "值得"))
    )
    return {
        "performance": performance,
        "memory": memory,
        "architecture": architecture,
        "plugin": plugin,
        "adoption": adoption,
    }


def _deep_title_role(title: str) -> str:
    lowered = _as_text(title).lower()
    if any(marker in lowered for marker in _DEEP_PLUGIN_TITLE_MARKERS):
        return "plugin"
    if any(marker in lowered for marker in _DEEP_MEMORY_TITLE_MARKERS):
        return "memory"
    if any(marker in lowered for marker in _DEEP_PERF_TITLE_MARKERS) or re.search(
        r"\d+(?:\.\d+)?\s*(?:秒|ms|毫秒|倍)", lowered, re.IGNORECASE
    ):
        return "performance"
    if any(marker in lowered for marker in _DEEP_ARCH_TITLE_MARKERS):
        return "architecture"
    if any(marker in lowered for marker in _DEEP_ADOPTION_TITLE_MARKERS):
        return "adoption"
    return ""


def _deep_primary_role(title: str, signals: dict[str, bool]) -> str:
    role = _deep_title_role(title)
    if role:
        return role
    if signals["performance"] and not signals["memory"]:
        return "performance"
    if signals["architecture"]:
        return "architecture"
    if signals["plugin"]:
        return "plugin"
    if signals["adoption"]:
        return "adoption"
    return "other"


def _deep_structure_blocks(content: str, sections: list[dict]) -> list[dict]:
    blocks: list[dict] = []
    title_by_line = {
        int(section.get("line_start") or 0): _as_text(section.get("title"))
        for section in sections
    }
    current_title = ""
    in_block = False
    block_start = 0
    block_type = ""
    for line_no, raw in enumerate((content or "").split("\n"), start=1):
        if line_no in title_by_line:
            current_title = title_by_line[line_no]
        match = _DEEP_STRUCTURE_BLOCK_RE.match(raw.strip())
        if not match:
            continue
        name = (match.group(1) or "").lower()
        if not name:
            if in_block:
                blocks.append({
                    "type": block_type,
                    "section": current_title,
                    "line_start": block_start,
                })
                in_block = False
            continue
        in_block = True
        block_start = line_no
        block_type = name
    if in_block:
        blocks.append({"type": block_type, "section": current_title, "line_start": block_start})
    return blocks


def _deep_repeated_paragraphs(sections: list[dict]) -> list[dict]:
    """跨章节高相似段落（例如重复整段测试环境说明），排除同章内部重复。"""
    items: list[dict] = []
    seen: list[tuple[str, dict, set[str]]] = []
    for section in sections:
        title = _as_text(section.get("title"))
        for paragraph in section.get("paragraphs") or []:
            text = str(paragraph.get("text") or "")
            compact = _compact(text)
            if len(compact) < 50:
                continue
            grams = _bigrams(text)
            for prev_title, prev_paragraph, prev_grams in seen:
                if prev_title == title:
                    continue
                similarity = 0.5 * _containment(grams, prev_grams) + 0.5 * _jaccard(
                    grams, prev_grams
                )
                if similarity >= 0.72:
                    items.append({
                        "section": title,
                        "paragraph_id": paragraph.get("paragraph_id") or "",
                        "line_start": paragraph.get("line_start"),
                        "similar_to_section": prev_title,
                        "similar_to_paragraph_id": prev_paragraph.get("paragraph_id") or "",
                        "similarity": round(similarity, 2),
                        "excerpt": text[:180],
                    })
                    break
            seen.append((title, paragraph, grams))
    return items


def _deep_locate(
    sections: list[dict], excerpt: str
) -> tuple[str, str, int | None]:
    needle = _compact(excerpt)[:24]
    if not needle:
        return "", "", None
    for section in sections:
        for paragraph in section.get("paragraphs") or []:
            if needle in _compact(paragraph.get("text")):
                return (
                    _as_text(section.get("title")),
                    str(paragraph.get("paragraph_id") or ""),
                    paragraph.get("line_start"),
                )
    return "", "", None


def _analyze_deep_analysis_editorial(
    content: str,
    sections: list[dict],
    *,
    facts: list[dict],
    claims: list[dict],
    repetition: dict | None = None,
    increment: dict | None = None,
    template_expressions: dict | None = None,
) -> tuple[dict, list[dict]]:
    """深度分析编辑质量：主题集中度、Benchmark 重复、无依据推演、结构块密度。"""
    text = content or ""
    total_chars = len(re.sub(r"\s+", "", text))
    assessable = len(sections) >= 2 and total_chars >= 160
    repetition = repetition or {}
    increment = increment or {}
    template_expressions = template_expressions or {}
    issues: list[dict] = []
    seen: set[tuple[str, str, str]] = set()

    def add(issue: dict) -> None:
        key = (
            str(issue.get("issue_type") or ""),
            str(issue.get("section") or ""),
            str(issue.get("excerpt") or "")[:48],
        )
        if key in seen:
            return
        seen.add(key)
        issues.append(issue)

    style_metrics = author_style_metrics(text)
    section_reports: list[dict] = []
    topic_sections: dict[str, dict[str, list[str]]] = {
        topic: {"primary": [], "secondary": []}
        for topic in _DEEP_TOPIC_LABELS
    }
    final_report: dict = {}
    repeated_tokens: dict[str, list[str]] = {}
    blocks: list[dict] = []
    summary_sections: list[dict] = []

    if assessable:
        for index, section in enumerate(sections):
            title = _as_text(section.get("title"))
            signals = _deep_topic_signals(section)
            role = _deep_primary_role(title, signals)
            is_last = index == len(sections) - 1
            section_reports.append({
                "section": title,
                "primary_role": role,
                "secondary_topics": [
                    topic for topic in _DEEP_TOPIC_LABELS
                    if signals[topic] and topic != role
                ],
                "is_last": is_last,
            })
            for topic in _DEEP_TOPIC_LABELS:
                if role == topic:
                    topic_sections[topic]["primary"].append(title)
                elif signals[topic]:
                    topic_sections[topic]["secondary"].append(title)
            # 统计章节内的数字指标 token
            body = _as_text(section.get("content"))
            for match in _DEEP_UNIT_TOKEN_RE.findall(body):
                token = re.sub(r"\s+", "", match).lower()
                owners = repeated_tokens.setdefault(token, [])
                if title not in owners:
                    owners.append(title)

        # 1) 同一主题跨章节展开：性能/内存/架构/插件应各自集中在一个章节。
        for topic, label in _DEEP_TOPIC_LABELS.items():
            primary = topic_sections[topic]["primary"]
            secondary = topic_sections[topic]["secondary"]
            involved = list(dict.fromkeys(primary + secondary))
            if len(involved) < 2:
                continue
            if not primary and len(secondary) < 2:
                continue
            # 插件章节内解释沙箱/内核交互属于该章职责，不把插件主章算作架构散落。
            if topic == "architecture":
                plugin_primary = set(topic_sections["plugin"]["primary"])
                secondary = [title for title in secondary if title not in plugin_primary]
                involved = list(dict.fromkeys(primary + secondary))
                if len(involved) < 2:
                    continue
            add(_deep_issue(
                "deep_topic_scattered",
                f"{label}分散在 {len(involved)} 个章节展开（" + "、".join(involved) + "）",
                section=involved[0],
                excerpt=label,
                reason=f"{label}应集中在一个章节完整说明，其他章节只用一句话承接或指向主章节",
                suggestion=(
                    f"选定一个主章节集中给出{label}的完整数据/机制/边界，"
                    "其他章节删除重复解释或改为「详见第 X 章」一句话承接"
                ),
            ))

        # 2) 同一组 Benchmark 指标在多章节重复解释。
        shared_tokens = {
            token: owners for token, owners in repeated_tokens.items() if len(owners) >= 2
        }
        if len(shared_tokens) >= 2:
            top_tokens = sorted(
                shared_tokens, key=lambda token: (-len(shared_tokens[token]), token)
            )[:8]
            sections_involved = list(dict.fromkeys(
                title for token in top_tokens for title in shared_tokens[token]
            ))
            add(_deep_issue(
                "deep_benchmark_repeated_across_sections",
                f"同一组 Benchmark 指标在 {len(sections_involved)} 个章节重复出现："
                + "、".join(top_tokens),
                section=sections_involved[0],
                excerpt="、".join(top_tokens),
                reason="多章节重复给出同一组性能/内存数字，读者会读到重复论证而非新信息",
                suggestion=(
                    "每个指标只在一个章节写完整数值、测试口径与解释；"
                    "其他章节不要再次列出相同数字或重复因果，只承接结论并指向主章节"
                ),
            ))

        # 3) 跨章节重复段落（例如两章各放一遍测试环境说明）。
        duplicates = _deep_repeated_paragraphs(sections)
        for item in duplicates:
            benchmark_context = any(
                marker.lower() in item.get("excerpt", "").lower()
                for marker in _DEEP_BENCHMARK_CONTEXT_MARKERS
            )
            issue_type = (
                "deep_duplicate_benchmark_context"
                if benchmark_context else "deep_duplicate_paragraph"
            )
            add(_deep_issue(
                issue_type,
                f"「{item['section']}」与「{item['similar_to_section']}」段落高度重复"
                f"（相似度 {int(item['similarity'] * 100)}%）",
                section=item["section"],
                paragraph_id=item["paragraph_id"],
                line_start=item["line_start"],
                excerpt=item["excerpt"],
                reason="同一段测试条件/背景说明跨章节重复，属于低信息增量内容",
                suggestion="只在一个章节完整写明测试环境与口径，删除另一处重复段落或改为一句引用",
                action="delete",
            ))

        # 4) 结构块密度：全文不超过 4 处，且同一章节不叠堆多个结构块。
        blocks = _deep_structure_blocks(text, sections)
        block_counts: dict[str, list[str]] = {}
        for block in blocks:
            block_counts.setdefault(block["section"], []).append(block["type"])
        if len(blocks) > 4:
            block_types: dict[str, int] = {}
            for block in blocks:
                block_types[block["type"]] = block_types.get(block["type"], 0) + 1
            add(_deep_issue(
                "deep_structure_blocks_overused",
                f"全文使用 {len(blocks)} 个结构块（"
                + "、".join(f"{name}×{count}" for name, count in block_types.items())
                + "），超过深度分析 2-4 处的上限",
                excerpt=":::",
                reason="结构块用得过密会让文章读起来像结构化报告，而不是公众号技术文章",
                suggestion="只保留 2-4 个真正需要强化的块（关键判断/必要风险），其余改为普通短段落",
                action="delete",
            ))
        for section_title, types in block_counts.items():
            if len(types) < 2:
                continue
            add(_deep_issue(
                "deep_section_block_density",
                f"章节「{section_title}」叠放 {len(types)} 个结构块（{ '、'.join(types) }）",
                section=section_title,
                excerpt=section_title,
                reason="同一章节连续使用 info/takeaway/opinion/warning 会过度分层，破坏阅读节奏",
                suggestion="同一章节最多保留一个结构块，其余信息用短段落直接表达",
                action="delete",
            ))

        # 5) 每章机械总结/收束块。
        for section in sections:
            paragraphs = section.get("paragraphs") or []
            if not paragraphs:
                continue
            last_text = str(paragraphs[-1].get("text") or "")
            last_compact = _compact(last_text)
            if (
                any(marker in last_text for marker in ("核心数据", "架构基础", "关键数据"))
                or any(marker in last_text for marker in ("综合来看", "综上", "总的来说", "总而言之", "由此可见"))
                or last_compact.startswith(("核心数据", "综上"))
            ):
                summary_sections.append({
                    "section": _as_text(section.get("title")),
                    "paragraph_id": paragraphs[-1].get("paragraph_id") or "",
                    "line_start": paragraphs[-1].get("line_start"),
                    "excerpt": last_text[:160],
                })
        if len(sections) >= 3 and len(summary_sections) >= 3 and (
            len(summary_sections) / len(sections) >= 0.5
        ):
            add(_deep_issue(
                "deep_section_summary_overuse",
                f"{len(sections)} 个章节中有 {len(summary_sections)} 个以总结/核心结论收尾，存在每章机械收束",
                section=summary_sections[0].get("section") or "",
                paragraph_id=summary_sections[0].get("paragraph_id") or "",
                line_start=summary_sections[0].get("line_start"),
                excerpt=summary_sections[0].get("excerpt") or "",
                reason="每章末尾都写总结会让文章变成研究报告体，且重复前文信息",
                suggestion="大多数章节直接收在最后一个具体事实/判断上，只保留一处真正需要的总结或数据块",
                action="delete",
            ))

        # 6) 最后一章职责：只做采用判断，不混入安装/许可/社区等说明。
        last_section = sections[-1]
        last_title = _as_text(last_section.get("title"))
        last_body = _as_text(last_section.get("content"))
        adoption_markers = [
            marker for marker in (
                "适合", "不适合", "值得先试", "值得试", "先等等", "采用", "建议", "判断",
                "下一步", "核对",
            )
            if marker in last_body
        ]
        non_adoption_markers = [
            marker for marker in _DEEP_FINAL_NON_ADOPTION_MARKERS
            if marker.lower() in (last_title + "\n" + last_body).lower()
        ]
        last_paragraphs = last_section.get("paragraphs") or []
        last_para = last_paragraphs[-1] if last_paragraphs else {}
        final_report = {
            "section": last_title,
            "adoption_judgment_present": bool(adoption_markers),
            "adoption_markers": adoption_markers[:8],
            "non_adoption_markers": non_adoption_markers[:10],
            "scope_only_adoption": bool(adoption_markers) and not non_adoption_markers,
            "excerpt": last_body[:180],
        }
        if not adoption_markers:
            add(_deep_issue(
                "deep_final_chapter_missing_adoption",
                f"最后一章「{last_title}」没有给出明确的采用判断",
                section=last_title,
                paragraph_id=str(last_para.get("paragraph_id") or ""),
                line_start=last_para.get("line_start"),
                excerpt=last_body[:160],
                reason="深度分析最后一章应回答读者是否/什么条件下值得采用，而不是停在背景说明或资料整理",
                suggestion="结尾明确谁适合试、谁先等等，以及采用前要核对的一两个条件；不要复述前文性能/内存结论",
            ))
        if len(non_adoption_markers) >= 2:
            add(_deep_issue(
                "deep_final_chapter_mixed_scope",
                f"最后一章「{last_title}」混入 " + "、".join(non_adoption_markers[:5])
                + " 等非采用判断内容",
                section=last_title,
                paragraph_id=str(last_para.get("paragraph_id") or ""),
                line_start=last_para.get("line_start"),
                excerpt=last_body[:160],
                reason="最后一章职责只应是采用判断；许可/安装/社区资料应并入前文或删除，避免结尾变成资料罗列",
                suggestion="把许可与安装事实压缩为采用判断的前提（一句话），删掉社区渠道等清单；最后一章只保留适用人群、边界与下一步核对条件",
                action="restructure",
            ))

        # 7) 无依据技术推演/因果/元数据推断：复用既有确定性检测器，不让其只停在 quality_regression。
        from mediaflow.pipeline.benchmark_research import (
            detect_architecture_overreach,
            detect_metric_confusion,
        )
        from mediaflow.pipeline.technical_fact_rules import (
            detect_technical_fact_violations,
        )

        detectors = (
            (detect_technical_fact_violations(text, facts, claims=claims), "technical_fact"),
            (detect_architecture_overreach(text), "architecture_overreach"),
            (detect_metric_confusion(text), "metric_confusion"),
        )
        for violations, source in detectors:
            for violation in violations:
                excerpt = str(violation.get("excerpt") or "")
                rule = str(violation.get("rule") or source)
                section_title, paragraph_id, line_start = _deep_locate(sections, excerpt)
                message = str(violation.get("message") or rule)
                issue = _deep_issue(
                    "deep_unsupported_inference",
                    f"{message}：{excerpt[:120]}",
                    section=section_title,
                    paragraph_id=paragraph_id,
                    line_start=line_start,
                    excerpt=excerpt,
                    reason=f"deterministic_rule={rule}; source={source}",
                    suggestion=(
                        "删除没有源码/测试依据的推演或因果归因；"
                        "若保留则降为明确推断并写清证据边界，不把理论机制写成已实现能力"
                    ),
                )
                issue["rule"] = rule
                issue["detector_source"] = source
                if violation.get("technical_claim_type"):
                    issue["technical_claim_type"] = violation["technical_claim_type"]
                add(issue)

        # 8) crate 清单堆砌：单段罗列 3 个以上 crate 名称却无函数/行号实现证据。
        for section in sections:
            for paragraph in section.get("paragraphs") or []:
                p_text = str(paragraph.get("text") or "")
                crates = list(dict.fromkeys(_DEEP_CRATE_PATH_RE.findall(p_text)))
                has_impl = any(
                    marker in p_text for marker in ("函数", "行号", "调用", "实现细节", "源码")
                ) and bool(_IDENTIFIER_RE.search(p_text))
                if len(crates) >= 3 and not has_impl:
                    add(_deep_issue(
                        "deep_crate_inventory",
                        f"段落罗列 {len(crates)} 个 crate 名称（" + "、".join(crates[:5])
                        + "）并推导模块职责，缺少函数/行号实现证据",
                        section=_as_text(section.get("title")),
                        paragraph_id=str(paragraph.get("paragraph_id") or ""),
                        line_start=paragraph.get("line_start"),
                        excerpt=p_text[:160],
                        reason="crate/目录名称只能说明包边界，不能证明模块具体功能；堆砌 crate 清单会显得像研究报告目录",
                        suggestion="删掉逐 crate 职责清单；只保留与文章结论直接相关、且有函数/调用/行号证据的实现细节",
                        action="delete",
                    ))

    # 事实保留度（与项目推荐同口径，不因压缩删掉唯一承载事实的段落）。
    fact_retention: dict = {
        "checked": bool(facts),
        "facts_total": len(facts),
        "facts_present": 0,
        "ratio": 1.0,
        "missing_fact_ids": [],
        "missing_facts": [],
    }
    if facts:
        present = 0
        missing_ids: list[str] = []
        missing_texts: list[str] = []
        for fact in facts:
            if _fact_matches(fact, text):
                present += 1
            else:
                missing_ids.append(_as_text(fact.get("fact_id")))
                missing_texts.append(_fact_text(fact)[:120])
        fact_retention.update({
            "facts_present": present,
            "ratio": round(present / len(facts), 3) if facts else 1.0,
            "missing_fact_ids": missing_ids,
            "missing_facts": missing_texts,
        })

    repeated_conclusions = repetition.get("repeated_conclusions") or []
    compression = {
        "content_chars": total_chars,
        "repeated_conclusions": len(repeated_conclusions),
        "meaningless_repetitions": len(repetition.get("meaningless_repetitions") or []),
        "section_topic_duplicates": len(repetition.get("section_topic_duplicates") or []),
        "empty_transitions": len(template_expressions.get("empty_transitions") or []),
        "low_increment_sections": len(increment.get("low_increment_sections") or []),
        "chapter_repetition_degree": repetition.get("degree", 0),
        "information_increment_score": increment.get("score", 0),
    }
    penalties = sum(15 if issue.get("must_fix") else 5 for issue in issues)
    score = max(0.0, 100.0 - penalties)
    report = {
        "applicable": True,
        "article_type": "deep_analysis",
        "ok": not any(issue.get("must_fix") for issue in issues),
        "score": round(score, 1),
        "sections": section_reports,
        "topic_concentration": topic_sections,
        "final_chapter": final_report,
        "structure_blocks": {
            "total": len(blocks),
            "by_type": {
                name: count for name, count in (
                    (name, sum(1 for block in blocks if block["type"] == name))
                    for name in dict.fromkeys(block["type"] for block in blocks)
                )
            },
            "per_section": {
                title: count for title, count in (
                    (title, sum(1 for block in blocks if block["section"] == title))
                    for title in dict.fromkeys(block["section"] for block in blocks)
                )
            },
        },
        "style": style_metrics,
        "compression": compression,
        "fact_retention": fact_retention,
        "issues": issues,
        "metrics": {
            "issues": len(issues),
            "must_fix": sum(1 for issue in issues if issue.get("must_fix")),
            "unsupported_inference_issues": sum(
                1 for issue in issues if issue.get("issue_type") == "deep_unsupported_inference"
            ),
            "topic_scatter_issues": sum(
                1 for issue in issues if issue.get("issue_type") == "deep_topic_scattered"
            ),
            "repeated_benchmark_tokens": sum(
                1 for owners in repeated_tokens.values() if len(owners) >= 2
            ) if assessable else 0,
            "structure_blocks": len(blocks),
            "summary_sections": len(summary_sections),
            "final_chapter_adoption_present": bool(final_report.get("adoption_judgment_present")),
            "final_chapter_scope_only_adoption": bool(final_report.get("scope_only_adoption")),
            "fact_retention_ratio": fact_retention["ratio"],
            "content_chars": total_chars,
            "short_paragraph_ratio": style_metrics.get("short_paragraph_ratio", 0),
            "explicit_judgment_count": style_metrics.get("explicit_judgment_count", 0),
            "question_count": style_metrics.get("question_count", 0),
            "metaphor_count": style_metrics.get("metaphor_count", 0),
        },
    }
    return report, issues


def _build_required_revisions(issues: list[dict]) -> list[dict]:
    revisions: list[dict] = []
    seen: set[tuple] = set()
    for issue in sorted(
        issues,
        key=lambda item: (
            0 if item.get("must_fix") else 1,
            0 if item.get("severity") in ("critical", "major") else 1,
            item.get("line_start") or 999999,
        ),
    ):
        key = (issue.get("dimension"), issue.get("issue_type"), issue.get("paragraph_id"), issue.get("excerpt", "")[:40])
        if key in seen:
            continue
        seen.add(key)
        must_fix = bool(issue.get("must_fix") or issue.get("severity") in ("critical", "major"))
        action = issue.get("action") or "add_info"
        revision = {
            "revision_id": f"eq-rev-{len(revisions) + 1}",
            "issue_type": issue.get("issue_type", ""),
            "dimension": issue.get("dimension", ""),
            "section": issue.get("section", ""),
            "paragraph_id": issue.get("paragraph_id", ""),
            "line_start": issue.get("line_start"),
            "excerpt": issue.get("excerpt", ""),
            "message": issue.get("message", ""),
            "reason": issue.get("reason", ""),
            "action": action,
            "priority": "must_fix" if must_fix else "should_fix",
            "must_fix": must_fix,
            "suggestion": issue.get("suggestion", ""),
            "forbid_synonym_rewrite": True,
            "preserve_technical_accuracy": True,
        }
        revisions.append(revision)
    return revisions


def _type_fit_issues(type_checks: dict, content: str) -> list[dict]:
    """把类型特征检查转为可执行的编辑修订项；类型明显不匹配时允许重组章节。"""
    issues: list[dict] = []
    excerpt = (content or "").strip().replace("\n", " ")[:140]
    for gap in type_checks.get("fit_gaps") or []:
        if not isinstance(gap, dict):
            continue
        kind = str(gap.get("kind") or "type_fit_gap")
        mismatch = bool(gap.get("mismatch")) or kind in {
            "type_mismatch", "technical_rigor_loss",
        }
        severity = str(gap.get("severity") or "minor")
        if mismatch:
            action = "restructure"
            suggestion = str(gap.get("suggestion") or "")
            if "重新组织" not in suggestion:
                suggestion = "重新组织章节（增删、合并、调序、改标题/章节职责）后重写受影响段落：" + suggestion
        elif kind in {"exaggeration", "missing_measurement_context"}:
            action = "hedge"
            suggestion = str(gap.get("suggestion") or "补回限定条件、来源或可核对证据")
        else:
            action = "add_info"
            suggestion = str(gap.get("suggestion") or "按本文章类型审查清单补齐对应内容")
        issue_type = "article_type_mismatch" if mismatch else f"article_type_{kind}"
        issues.append({
            "issue_type": issue_type,
            "dimension": "article_type",
            "severity": severity,
            "section": "全文",
            "paragraph_id": "",
            "line_start": None,
            "excerpt": excerpt,
            "message": str(gap.get("message") or "正文特征与当前文章类型不匹配"),
            "reason": (
                "正文特征与当前文章类型不匹配，需要重新组织章节"
                if mismatch else "正文缺少当前文章类型的必要内容特征"
            ),
            "suggestion": suggestion,
            "action": action,
            "must_fix": severity in ("major", "critical"),
        })
    return issues


def _all_issues(
    repetition_issues: list[dict],
    increment: dict,
    argumentation_issues: list[dict],
    completeness_issues: list[dict],
    template_issues: list[dict],
    sections: list[dict],
    type_issues: list[dict] | None = None,
    project_issues: list[dict] | None = None,
    deep_issues: list[dict] | None = None,
    platform_issues: list[dict] | None = None,
) -> list[dict]:
    issues: list[dict] = []
    issues.extend(type_issues or [])
    issues.extend(project_issues or [])
    issues.extend(deep_issues or [])
    issues.extend(platform_issues or [])
    issues.extend(repetition_issues)
    issues.extend(argumentation_issues)
    issues.extend(completeness_issues)
    issues.extend(template_issues)
    # 低信息增量章节 -> 定位到首段；无新增信息时优先合并/删除，有主题但缺证据则补信息
    section_by_id = {section.get("section_id"): section for section in sections}
    for low in increment.get("low_increment_sections") or []:
        section = section_by_id.get(low.get("section_id")) or {}
        paragraphs = section.get("paragraphs") or []
        paragraph = paragraphs[0] if paragraphs else None
        pids = low.get("paragraph_ids") or []
        if paragraph is None:
            continue
        no_new_content = not low.get("reasons") or all(
            "改写" in reason or "没有新增" in reason for reason in low.get("reasons") or []
        )
        action = "delete" if no_new_content and len(paragraphs) <= 1 else "merge"
        if any("没有新增事实" in reason for reason in low.get("reasons") or []) and len(paragraphs) > 1:
            action = "merge"
        issues.append({
            "issue_type": "low_information_increment",
            "dimension": "information_increment",
            "severity": "major",
            "section": low.get("title", ""),
            "paragraph_id": paragraph["paragraph_id"],
            "line_start": paragraph["line_start"],
            "excerpt": paragraph["text"][:140],
            "message": (
                f"章节「{low.get('title', '')}」信息增量过低（{low.get('score')} 分）："
                + "；".join(low.get("reasons") or [])
            ),
            "reason": "；".join(low.get("reasons") or []) or "没有新增事实、源码发现、技术分析或独立判断",
            "suggestion": "补充新的源码发现、可核对事实或独立判断；若无法补充，与相邻章节合并或删除该段",
            "action": action,
            "must_fix": True,
            "section_paragraph_ids": pids,
        })
    return issues


def render_editorial_quality_report(report: dict, limit: int = 8) -> str:
    """把独立编辑质量报告渲染成给日志/告警/人工阅读的简短摘要。"""
    lines = [
        f"编辑质量审查：{report.get('summary', '')}",
        f"- 章节重复度：{report.get('chapter_repetition_degree', 0)}%（"
        f"{report.get('repetition', {}).get('level', 'low')}）",
        f"- 信息增量评分：{report.get('information_increment', {}).get('score', 0)}/100",
        f"- 论证质量：{report.get('argumentation', {}).get('score', 100)}/100，"
        f"问题 {len(report.get('argumentation', {}).get('issues') or [])} 处",
        f"- AI 模板化表达：{report.get('ai_template_expressions', {}).get('score', 100)}/100，"
        f"问题 {len(report.get('ai_template_expressions', {}).get('issues') or [])} 处",
        f"- 文章完整性：{'通过' if report.get('completeness', {}).get('ok') else '存在问题'}",
    ]
    revisions = report.get("must_fix_paragraphs") or []
    if revisions:
        lines.append(f"- 必须修改的段落（{len(revisions)} 处）：")
        for item in revisions[:limit]:
            lines.append(
                f"  · [{item.get('action')}] {item.get('section') or '正文'}"
                f" {item.get('paragraph_id') or ''}: {item.get('message', '')[:80]}"
            )
    return "\n".join(lines)


def build_editorial_quality_review(
    content: str,
    *,
    sections: list[dict] | None = None,
    brief: dict | None = None,
    facts: list[dict] | None = None,
    claims: list[dict] | None = None,
    references: list[dict] | None = None,
    target_words: int = 0,
    title: str = "",
    article_type: str = "",
    review_checklist: list[str] | None = None,
    platform: str = "",
) -> dict:
    """Independent Editorial Quality Review（不调用模型，不与事实审查混同）。

    传入 `article_type` 时追加类型特征的确定性检查与类型审查清单（只提示不阻断）。
    传入 `platform="wechat"` 时追加公众号阅读体验确定性检查（命中问题进入 must_fix）。
    """
    parsed = _parse_article(content or "")
    article_sections = parsed["sections"]
    _attach_outline(article_sections, sections)
    fact_list = [fact for fact in (facts or []) if isinstance(fact, dict)]
    claim_list = [claim for claim in (claims or []) if isinstance(claim, dict)]

    canonical_type = normalize_article_type(article_type) if article_type else ""
    type_checks = (
        article_type_content_checks(content or "", canonical_type)
        if canonical_type
        else {"article_type": "", "label": "", "ok": True, "warnings": [], "fit_gaps": [], "metrics": {}}
    )
    checklist = (
        [str(item) for item in review_checklist if str(item).strip()]
        if review_checklist
        else review_checklist_for(canonical_type)
    )
    increment = _analyze_information_increment(
        article_sections, fact_list, claim_list, article_type=canonical_type
    )
    repetition, repetition_issues = _analyze_repetition(article_sections, increment)
    argumentation, argumentation_issues = _analyze_argumentation(
        article_sections,
        parsed["paragraphs"],
        fact_list,
        claim_list,
        article_type=canonical_type,
    )
    completeness, completeness_issues = _analyze_completeness(
        parsed,
        parsed["body_text"],
        parsed["references"],
        parsed.get("reference_start"),
        article_title=title,
    )
    template_expressions, template_issues = _analyze_template_expressions(
        article_sections,
        parsed["paragraphs"],
        article_type=canonical_type,
    )
    type_issues = _type_fit_issues(type_checks, content or "")
    if canonical_type == "project_recommendation":
        project_editorial, project_issues = _analyze_project_editorial(
            content or "",
            article_sections,
            facts=fact_list,
            claims=claim_list,
            title=title,
            repetition=repetition,
            increment=increment,
            template_expressions=template_expressions,
            type_checks=type_checks,
        )
    else:
        project_editorial = {
            "applicable": False,
            "article_type": canonical_type,
            "ok": True,
            "score": 100.0,
            "issues": [],
            "metrics": {},
        }
        project_issues = []
    if canonical_type == "deep_analysis":
        deep_editorial, deep_issues = _analyze_deep_analysis_editorial(
            content or "",
            article_sections,
            facts=fact_list,
            claims=claim_list,
            repetition=repetition,
            increment=increment,
            template_expressions=template_expressions,
        )
    else:
        deep_editorial = {
            "applicable": False,
            "article_type": canonical_type,
            "ok": True,
            "score": 100.0,
            "issues": [],
            "metrics": {},
        }
        deep_issues = []
    platform_review, platform_issues = analyze_platform_reading_experience(
        content or "",
        platform=platform,
        article_type=canonical_type,
        sections=article_sections,
        repetition=repetition,
    )
    all_issues = _all_issues(
        repetition_issues,
        increment,
        argumentation_issues,
        completeness_issues,
        template_issues,
        article_sections,
        type_issues=type_issues,
        project_issues=project_issues,
        deep_issues=deep_issues,
        platform_issues=platform_issues,
    )
    revisions = _build_required_revisions(all_issues)
    must_fix = [item for item in revisions if item.get("must_fix")]
    issue_messages = [item.get("message", "") for item in all_issues]
    ok = not must_fix and not completeness_issues
    counts = Counter(item.get("issue_type", "") for item in all_issues)
    quality_components = [
        (100 - min(100, repetition["degree"])),
        float(increment.get("score") or 0),
        float(argumentation.get("score") or 0),
        float(template_expressions.get("score") or 0),
        (100 if completeness.get("ok") else max(0.0, 100 - len(completeness_issues) * 15)),
    ]
    if project_editorial.get("applicable"):
        quality_components.append(float(project_editorial.get("score") or 0))
    if deep_editorial.get("applicable"):
        quality_components.append(float(deep_editorial.get("score") or 0))
    if platform_review.get("applicable"):
        quality_components.append(float(platform_review.get("score") or 0))
    overall = round(sum(quality_components) / len(quality_components), 1)
    summary = (
        f"章节重复度 {repetition['degree']}%，信息增量 {increment['score']}/100，"
        f"论证质量 {argumentation['score']}/100，AI 模板化问题 {len(template_issues)} 处，"
        f"完整性错误 {len(completeness_issues)} 处，类型匹配问题 {len(type_issues)} 处，"
        + (
            f"项目推荐编辑问题 {len(project_issues)} 处，"
            if project_editorial.get("applicable") else ""
        )
        + (
            f"深度分析编辑问题 {len(deep_issues)} 处，"
            if deep_editorial.get("applicable") else ""
        )
        + (
            f"平台阅读体验问题 {len(platform_issues)} 处，"
            if platform_review.get("applicable") else ""
        )
        + f"必须修改段落 {len(must_fix)} 处"
    )
    type_warnings = [
        f"文章类型（{type_checks.get('label') or article_type_label(canonical_type)}）：{item}"
        for item in (type_checks.get("warnings") or [])
    ] if canonical_type else []
    return {
        "ok": ok,
        "report_type": "editorial_quality_review",
        "independent_from_fact_review": True,
        "review_scope": "editorial_quality",
        "summary": summary,
        "overall_score": overall,
        "chapter_repetition_degree": repetition["degree"],
        "repetition": repetition,
        "information_increment": increment,
        "information_increment_score": increment["score"],
        "argumentation": argumentation,
        "argumentation_quality": argumentation,
        "completeness": completeness,
        "ai_template_expressions": template_expressions,
        "template_expressions": template_expressions,
        "required_revisions": revisions,
        "must_fix_paragraphs": must_fix,
        "issue_messages": issue_messages[:80],
        "issues": all_issues[:80],
        "issue_counts": dict(counts),
        "revision_rules": [
            "优先合并重复内容、删除无效段落、补充真正缺失的信息",
            "不允许通过简单同义词替换来消除重复",
            "不允许为了降低 AI 痕迹而破坏技术准确性",
        ],
        "metrics": {
            "sections": len(article_sections),
            "paragraphs": len(parsed["paragraphs"]),
            "references": len(parsed["references"]),
            "issues": len(all_issues),
            "must_fix_paragraphs": len(must_fix),
            "required_revisions": len(revisions),
            "chapter_repetition_degree": repetition["degree"],
            "information_increment_score": increment["score"],
            "argumentation_score": argumentation["score"],
            "template_score": template_expressions["score"],
            "completeness_ok": bool(completeness.get("ok")),
            "project_editorial_score": project_editorial.get("score") if project_editorial.get("applicable") else None,
            "project_editorial_issues": len(project_issues) if project_editorial.get("applicable") else 0,
            "deep_analysis_editorial_score": deep_editorial.get("score") if deep_editorial.get("applicable") else None,
            "deep_analysis_editorial_issues": len(deep_issues) if deep_editorial.get("applicable") else 0,
            "deep_topic_scatter_issues": (
                deep_editorial.get("metrics", {}).get("topic_scatter_issues", 0)
                if deep_editorial.get("applicable") else 0
            ),
            "deep_repeated_benchmark_tokens": (
                deep_editorial.get("metrics", {}).get("repeated_benchmark_tokens", 0)
                if deep_editorial.get("applicable") else 0
            ),
            "deep_structure_blocks": (
                deep_editorial.get("metrics", {}).get("structure_blocks", 0)
                if deep_editorial.get("applicable") else 0
            ),
            "platform_reading_experience_score": (
                platform_review.get("score") if platform_review.get("applicable") else None
            ),
            "platform_reading_experience_issues": (
                len(platform_issues) if platform_review.get("applicable") else 0
            ),
            "platform": platform_review.get("platform") or "",
            "target_words": target_words,
        },
        "warnings": [
            f"编辑质量：{item['message']}" for item in must_fix[:12]
        ]
        + type_warnings,
        "brief_focus": _as_text((brief or {}).get("core_question")) if isinstance(brief, dict) else "",
        "article_type": {
            "key": canonical_type,
            "label": article_type_label(canonical_type) if canonical_type else "",
            "content_checks": type_checks,
            "fit_gaps": type_checks.get("fit_gaps") or [],
            "mismatch": bool(type_checks.get("mismatch")),
            "review_checklist": checklist,
            "review_profile": quality_review_profile_for(canonical_type) if canonical_type else {},
        },
        "project_editorial": project_editorial,
        "deep_analysis_editorial": deep_editorial,
        "platform_reading_experience": platform_review,
    }
