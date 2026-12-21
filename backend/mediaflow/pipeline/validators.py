"""阶段产物校验（第五/六/十节）：JSON 加载、反编造过滤、大纲校验、一致性检查。"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE_RE = re.compile(r"(?:```|~~~)\s*(?:json|JSON)?\s*\n?([\s\S]*?)(?:```|~~~)")


def _balanced_object_at(text: str, start: int) -> tuple[str, bool] | None:
    """从 text[start] 的 `{` 扫描平衡对象：返回 (候选文本, 是否闭合)。"""
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1], True
    return text[start:], False


def _repair_json_candidate(candidate: str) -> str:
    """修复模型 JSON 的常见小问题：字符串内的裸换行/制表符、对象/数组尾逗号。"""
    out: list[str] = []
    in_string = False
    escape = False
    for index, char in enumerate(candidate):
        if in_string:
            if escape:
                escape = False
                out.append(char)
                continue
            if char == "\\":
                escape = True
                out.append(char)
                continue
            if char == '"':
                in_string = False
                out.append(char)
                continue
            if char == "\n":
                out.append("\\n")
                continue
            if char == "\r":
                out.append("\\r")
                continue
            if char == "\t":
                out.append("\\t")
                continue
            out.append(char)
            continue
        if char == '"':
            in_string = True
            out.append(char)
            continue
        if char == ",":
            look = index + 1
            while look < len(candidate) and candidate[look] in " \t\r\n":
                look += 1
            if look < len(candidate) and candidate[look] in "}]":
                continue
        out.append(char)
    return "".join(out)


def _parse_json_object(candidate: str) -> dict[str, Any] | None:
    for text in (candidate, _repair_json_candidate(candidate)):
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _find_json_object(text: str) -> tuple[dict[str, Any] | None, bool]:
    """扫描文本中的所有 `{`，返回 (首个可解析对象, 是否存在未闭合对象)。"""
    index = 0
    saw_unclosed = False
    while True:
        start = text.find("{", index)
        if start == -1:
            return None, saw_unclosed
        found = _balanced_object_at(text, start)
        if found is None:
            return None, saw_unclosed
        candidate, closed = found
        if not closed:
            saw_unclosed = True
            index = start + 1
            continue
        parsed = _parse_json_object(candidate)
        if parsed is not None:
            return parsed, saw_unclosed
        index = start + 1


def load_json_from_llm(text: str) -> dict[str, Any]:
    """从模型输出加载 JSON 对象。

    兼容模型常见输出：Markdown 代码围栏（``` 或 ~~~，可能多个）、解释文字前后缀、
    字符串内的裸换行、尾逗号、全角花括号；按出现顺序取首个可解析的 `{...}` 对象。
    """
    raw = (text or "").strip()
    if not raw:
        raise ValueError("模型输出中没有 JSON 对象")

    # 1) 优先从代码围栏里找（模型常先解释再给围栏 JSON）；多个围栏逐个尝试
    for fenced in _FENCE_RE.finditer(raw):
        inner = fenced.group(1).strip()
        if "{" not in inner:
            continue
        parsed, _ = _find_json_object(inner)
        if parsed is not None:
            return parsed

    # 2) 全文中找首个可解析对象（跳过解释文字/示例代码里的花括号）
    parsed, saw_unclosed = _find_json_object(raw)
    if parsed is not None:
        return parsed

    # 3) 全角花括号容错
    if "{" not in raw and "｛" in raw:
        normalized = raw.replace("｛", "{").replace("｝", "}")
        parsed, saw_unclosed = _find_json_object(normalized)
        if parsed is not None:
            return parsed

    if "{" not in raw and "｛" not in raw:
        raise ValueError("模型输出中没有 JSON 对象")
    if saw_unclosed:
        raise ValueError("JSON 对象未闭合")
    raise ValueError("模型输出中没有可解析的 JSON 对象")


def _distinctive_tokens(value: str) -> list[str]:
    """提取数值/版本号/单位等高辨识度 token（编造检测只看这些）。"""
    return re.findall(r"\d+(?:\.\d+)?(?:%|万|亿|k|K|M|GB|MB|ms|s|x|倍|倍以上)?", value or "")


def filter_fabricated_data(
    key_data: list[dict], material_text: str
) -> tuple[list[dict], list[dict]]:
    """反编造过滤（InkFlow 实证逻辑）：key_data 的数值 token 必须出现在素材原文中。

    返回 (保留列表, 剔除列表)。全部数值缺失原文的条目剔除并告警。
    """
    material = material_text or ""
    kept, dropped = [], []
    for item in key_data or []:
        # 兼容两种条目形态：key_data 用 value/context，facts 用 fact/source_ref
        value = str(item.get("value") or item.get("fact") or "")
        context = str(item.get("context") or item.get("source_ref") or "")
        tokens = _distinctive_tokens(value)
        if not tokens:
            # 非数值型关键事实：按 16 字子串匹配检查
            probe = context[:16] if context else value[:16]
            (kept if probe and probe in material else dropped).append(item)
            continue
        if all(token in material for token in tokens):
            kept.append(item)
        else:
            dropped.append(item)
    return kept, dropped


def validate_understanding(data: dict) -> dict:
    """理解阶段产物归一化：缺字段给默认，保证下游阶段可用。"""
    if not isinstance(data, dict):
        raise ValueError("理解阶段输出不是 JSON 对象")
    summary = str(data.get("summary") or "").strip()
    if not summary:
        raise ValueError("理解阶段缺少 summary")
    return {
        "summary": summary,
        "key_points": [str(k) for k in (data.get("key_points") or []) if str(k).strip()][:12],
        "key_data": [k for k in (data.get("key_data") or []) if isinstance(k, dict)][:30],
        "key_entities": [str(k) for k in (data.get("key_entities") or []) if str(k).strip()][:20],
        "technical_details": [str(k) for k in (data.get("technical_details") or [])][:12],
        "architecture": str(data.get("architecture") or ""),
        "advantages": [str(k) for k in (data.get("advantages") or [])][:10],
        "limitations": [str(k) for k in (data.get("limitations") or [])][:10],
        "recommended_angles": [
            a if isinstance(a, dict) else {"name": str(a), "reason": ""}
            for a in (data.get("recommended_angles") or [])
        ][:8],
        "target_audience": str(data.get("target_audience") or ""),
        "category": str(data.get("category") or ""),
    }


def validate_facts(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("事实提取阶段输出不是 JSON 对象")
    return {
        "facts": [f for f in (data.get("facts") or []) if isinstance(f, dict)][:40],
        "commands": [str(c) for c in (data.get("commands") or [])][:20],
        "code_snippets": [str(c) for c in (data.get("code_snippets") or [])][:10],
        "numbers": [str(n) for n in (data.get("numbers") or [])][:30],
    }


def validate_claims(data: Any) -> list[dict]:
    """Claim 列表结构校验（与 validate_facts 同层）。

    模型只提供候选结论：这里负责把 JSON 产物归一化为 Claim 字典并限制数量，
    类型重判、证据充分性与矛盾检测一律由 pipeline.claims 确定性执行
    （事实/作者声称/实测/推断/观点的证据边界不在校验层放行或改写）。
    """
    from mediaflow.pipeline.claims import coerce_claim

    if isinstance(data, dict):
        raw = data.get("claims") or data.get("items") or []
    elif isinstance(data, list):
        raw = data
    else:
        raw = []
    claims: list[dict] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, (dict, str)):
            continue
        claim = coerce_claim(item, index)
        if not str(claim.get("claim_text") or "").strip():
            continue
        claims.append(claim)
    return claims[:30]


def validate_editorial_brief(data: dict, *, article_type: str = "") -> dict:
    """EditorialBrief 校验与归一化（与 validate_outline 同层）。"""
    from mediaflow.pipeline.editorial import validate_editorial_brief as _validate

    return _validate(data, article_type=article_type)


def _as_text(value: object, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip() or default


def _as_text_list(value: object, limit: int = 6) -> list[str]:
    if isinstance(value, str):
        parts = re.split(r"[\n；;]+", value)
    elif isinstance(value, (list, tuple)):
        parts = [str(item) for item in value]
    else:
        parts = []
    result: list[str] = []
    for part in parts:
        text = str(part).strip()
        if text and text not in result:
            result.append(text[:300])
    return result[:limit]


def validate_outline(
    data: dict, target_words: int, *, min_sections: int = 1, article_type: str = ""
) -> dict:
    """大纲校验与归一化：唯一 section_id、章节研究任务字段、依赖、估算字数与目标对齐。"""
    if not isinstance(data, dict):
        raise ValueError("大纲输出不是 JSON 对象")
    sections = data.get("sections")
    if not isinstance(sections, list) or len(sections) < min_sections:
        raise ValueError(
            f"大纲至少需要 {min_sections} 个章节（收到 {len(sections) if isinstance(sections, list) else 0}）"
        )

    from mediaflow.pipeline.editorial import _normalize_outline_section

    prepared: list[dict] = []
    ids: list[str] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(sections, start=1):
        if not isinstance(raw, dict):
            continue
        section_id = str(raw.get("section_id") or raw.get("id") or f"section-{index}")
        if section_id in seen_ids:
            section_id = f"{section_id}-{index}"
        seen_ids.add(section_id)
        title = str(raw.get("title") or "").strip()
        if not title:
            raise ValueError(f"第 {index} 个章节缺少标题")
        item = dict(raw)
        item["section_id"] = section_id
        item["title"] = title
        prepared.append(item)
        ids.append(section_id)
    if len(prepared) < min_sections:
        raise ValueError(f"大纲至少需要 {min_sections} 个有效章节")

    normalized: list[dict] = []
    total = 0
    for index, raw in enumerate(prepared):
        section = _normalize_outline_section(
            raw, index, len(prepared), ids, article_type=article_type
        )
        estimated = int(raw.get("estimated_length") or 0)
        if estimated <= 0:
            estimated = max(200, target_words // max(1, len(prepared)))
        total += estimated
        normalized.append({
            "section_id": section["section_id"],
            "title": section["title"],
            # purpose 保留兼容旧调用/前端；section_purpose 是章节职责的正式字段
            "purpose": section["section_purpose"],
            "section_purpose": section["section_purpose"],
            "main_question": section["research_question"],
            "research_question": section["research_question"],
            "section_role": section["section_role"],
            "section_role_label": section["section_role_label"],
            "section_role_type": section.get("section_role_type", ""),
            "section_role_type_label": section.get("section_role_type_label", ""),
            # 项目推荐读者字段（reader_question/key_message/reader_payoff/evidence_required）
            "reader_question": section.get("reader_question", ""),
            "key_message": section.get("key_message", ""),
            "reader_payoff": section.get("reader_payoff", ""),
            "evidence_required": _as_text_list(
                raw.get("evidence_required") or section["required_evidence"], 6
            ),
            "key_claims": section["key_claims"],
            "core_message": section["core_message"],
            "necessary_facts": section["necessary_facts"],
            "recommended_expression": section["recommended_expression"],
            "required_evidence": section["required_evidence"],
            "must_study": section["must_study"],
            "allowed_evidence": section["allowed_evidence"],
            "new_information": section["new_information"],
            "information_gain_target": section["information_gain_target"],
            "previous_section_dependency": section["previous_section_dependency"],
            "depends_on": section["depends_on"],
            "avoid_repeating": section["avoid_repeating"],
            "author_analysis": section["author_analysis"],
            # 全文编辑契约字段：模型可显式输出，缺失时由 _finalize_outline_research 派生补齐。
            "core_question": _as_text(raw.get("core_question") or section["research_question"]),
            "new_information_required": _as_text(
                raw.get("new_information_required") or section["information_gain_target"]
            ),
            "reusable_facts": _as_text_list(raw.get("reusable_facts") or raw.get("necessary_facts"), 12),
            "forbidden_repeats": _as_text_list(
                raw.get("forbidden_repeats") or section["avoid_repeating"], 12
            ),
            "neighbor_relation": (
                raw.get("neighbor_relation")
                if isinstance(raw.get("neighbor_relation"), dict)
                else {}
            ),
            "unique_responsibility": _as_text(
                raw.get("unique_responsibility") or section["section_purpose"]
            ),
            "key_points": [str(k) for k in (raw.get("key_points") or []) if str(k).strip()],
            "fact_ids": section["fact_ids"],
            "source_references": [
                str(s) for s in (raw.get("source_references") or []) if str(s).strip()
            ],
            "estimated_length": estimated,
            **(
                {
                    "merged_section_ids": section["merged_section_ids"],
                    "merged_titles": section["merged_titles"],
                }
                if section.get("merged_section_ids")
                else {}
            ),
        })

    # 与目标字数的偏差处理：
    # - 估算明显超出（>2 倍）：按比例缩放，避免目标 800 字却每章写 700 字；
    # - 估算明显偏低（<0.5 倍）：不强行放大估算、不逼模型凑字数，只给出告警。
    drift = ""
    if target_words > 0 and total > 0:
        ratio = total / target_words
        if ratio > 2.0:
            original_total = total
            scaled_total = 0
            for index, section in enumerate(normalized):
                if index == len(normalized) - 1:
                    scaled = max(80, target_words - scaled_total)
                else:
                    scaled = max(
                        80,
                        int(round(section["estimated_length"] * target_words / original_total)),
                    )
                section["estimated_length"] = scaled
                scaled_total += scaled
            total = scaled_total
            drift = (
                f"大纲估算总字数 {original_total} 与目标 {target_words} 偏差较大，"
                f"已按比例缩放为 {total} 字"
            )
        elif ratio < 0.5:
            drift = (
                f"大纲估算总字数 {total} 低于目标 {target_words}；"
                "不强制扩写凑字数，请保持章节信息增量与观点密度"
            )
    target_reader = str(data.get("target_reader") or "").strip()
    return {
        "sections": normalized,
        "estimated_total": total,
        "drift_warning": drift,
        "target_reader": target_reader,
        "article_type": article_type or "",
    }


_EXPERIENCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"我最近(?:在|用|使用|试|测试|折腾|踩过?坑|遇到)"),
    re.compile(r"我(?:亲自)?(?:测试|试|用|跑)了"),
    re.compile(r"我在(?:项目|团队|公司|生产环境|线上)(?:中|里|上)?"),
    re.compile(r"我们(?:团队|项目|公司)(?:使用|用|上线|踩过?坑|遇到)"),
    re.compile(r"我的项目(?:里|中)"),
    re.compile(r"上次我(?:用|试|测试|写)"),
    re.compile(r"我(?:在|用).{0,12}(?:踩坑|翻车|实测)"),
    re.compile(r"我(?:实际|亲自|自己)?(?:测试|实测|试用|体验|尝试)(?:了|过)?"),
    re.compile(r"我(?:实际|亲自|自己)?(?:跑|部署|安装|验证)了"),
    re.compile(r"我(?:实际|亲自|自己)?(?:使用|用)了"),
)


def detect_experience_fabrication(content: str) -> list[str]:
    """检测疑似「虚构个人经历/使用体验」的第一人称表述（只告警，不改写正文）。

    提示词禁止虚构「我最近使用了」「我测试了」；模型仍可能输出，这里给出可核对的线索，
    让作者在发布前确认是否真有依据。
    """
    text = content or ""
    hits: list[str] = []
    for pattern in _EXPERIENCE_PATTERNS:
        for match in pattern.finditer(text):
            start = max(0, match.start() - 10)
            snippet = re.sub(r"\s+", "", text[start : match.end() + 24]).strip()
            if snippet and snippet not in hits:
                hits.append(snippet)
            if len(hits) >= 5:
                return hits
    return hits


def repeated_self_intro_warning(content: str, author_name: str = "") -> str | None:
    """中间章节重复自我介绍检测（Prompt 02：不在每一章重复介绍作者）。"""
    text = content or ""
    markers = ["大家好，我是", "大家好,我是", "我是本文作者"]
    if author_name:
        markers.append(f"我是{author_name}")
        markers.append(f"我是 {author_name}")
    for marker in markers:
        if marker in text:
            return f"检测到章节内自我介绍（“{marker}”）：作者介绍只应出现在第一章"
    return None


def section_overlap_warning(new_content: str, previous_contents: list[str], threshold: float = 0.6) -> str | None:
    """章节重复检测：新章节与前文的最长公共片段比例过高时告警（不阻断）。"""
    new_norm = re.sub(r"\s+", "", new_content)
    if len(new_norm) < 100:
        return None
    for prev in previous_contents:
        prev_norm = re.sub(r"\s+", "", prev)
        # 滑窗粗查：取新章节的多个 80 字采样串，看是否出现在前文
        hits = 0
        probes = max(1, len(new_norm) // 400)
        step = max(1, (len(new_norm) - 80) // probes)
        samples = 0
        for offset in range(0, max(1, len(new_norm) - 80), step):
            samples += 1
            if new_norm[offset : offset + 80] in prev_norm:
                hits += 1
        if samples and hits / samples >= threshold:
            return "检测到与前文大段重复，已保留后写版本并记录告警"
    return None


def normalize_markdown_output(content: str) -> dict[str, Any]:
    """规范化模型输出的 Markdown（修复错误转义/空行/重复参考来源，保留代码/行内代码/公式）。"""
    from mediaflow.publishers.markdown_normalizer import normalize_markdown

    return normalize_markdown(content).to_dict()


def validate_markdown_output(content: str, *, image_context: Any = None) -> dict[str, Any]:
    """规范化 + 结构校验 + 图片校验（与发布预览/渲染/导出共用同一实现）。"""
    from mediaflow.publishers.markdown_validation import analyze_markdown

    return analyze_markdown(content, image_context=image_context)


def final_checks(
    content: str,
    facts: list[dict],
    *,
    target_words: int,
) -> dict:
    """最终校验（确定性，无 AI）：字数对齐 + 数值事实抽查。返回报告。"""
    word_count = len(re.sub(r"\s+", "", content))
    issues: list[str] = []
    if target_words > 0:
        ratio = word_count / target_words
        if ratio < 0.5:
            issues.append(f"正文字数（{word_count}）低于目标的 50%")
        elif ratio > 2.0:
            issues.append(f"正文字数（{word_count}）超过目标的 200%")
    # 数值事实抽查：报告中出现的关键数值是否在正文里被引用（允许部分不引用，仅统计）
    facts_referenced = 0
    for fact in facts:
        value = str(fact.get("fact_text") or fact.get("fact") or fact.get("value") or "")
        tokens = _distinctive_tokens(value)
        if tokens and all(token in content for token in tokens):
            facts_referenced += 1
    return {
        "word_count": word_count,
        "target_words": target_words,
        "issues": issues,
        "facts_total": len(facts),
        "facts_referenced": facts_referenced,
    }


# ---------------------------------------------------------------------------
# 确定性去 AI 味兜底：小模型（flash-lite）常原样返回全文，这里只做保守的
# 句式替换（不改数字/专有名词/代码/链接），保证常见 AI 套话至少被降调。
# ---------------------------------------------------------------------------

_AI_CLICHE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(^|[^，。；\n]*)并非([^，。；\n]{1,30}?)，?\s*而是([^。；\n]{1,60})"), r"\1是\3，并非\2"),
    (re.compile(r"(^|[^，。；\n]*)不是([^，。；\n]{1,30}?)，?\s*而是([^。；\n]{1,60})"), r"\1是\3，并非\2"),
    (re.compile(r"(^|[^，。；\n]*)不是([^，。；\n]{1,20}?)，\s*是([^。；\n]{1,50})"), r"\1是\3，并非\2"),
    (re.compile(r"不仅仅是([^，。；\n]{1,20}?)，?\s*更是([^。；\n]{1,40})"), r"\1，也\2"),
    (re.compile(r"不仅([^，。；\n]{1,20}?)，?\s*而且([^。；\n]{1,40})"), r"\1，也\2"),
    (re.compile(r"真正的([^，。；\n]{1,10}?)(在于|是)"), r"\1\2"),
    (re.compile(r"真正([^，。；\n]{1,14}?)(在于|的是|是)"), r"\1\2"),
    (re.compile(r"值得注意的是[，,]?\s*"), ""),
    (re.compile(r"综上所述[，,]?\s*"), "总的来说，"),
    (re.compile(r"总而言之[，,]?\s*"), "总的来说，"),
    (re.compile(r"核心逻辑在于[：:]?\s*"), "关键在于："),
    (re.compile(r"换句话说[，,]?\s*"), "也就是说，"),
    (re.compile(r"本质上[，,]?\s*"), ""),
]

_PROTECTED_INLINE_RE = re.compile(r"(`[^`\n]*`|https?://\S+|\$[^$\n]+\$)")


_HEADING_CLICHE_RE = re.compile(
    r"^(\s*#{1,6}\s*)不是([^，。；\n]{1,30}?)，?\s*而是([^。；\n]{1,60})$"
)


def _soften_line(line: str) -> str:
    heading = _HEADING_CLICHE_RE.match(line)
    if heading:
        line = f"{heading.group(1)}与其说{heading.group(2)}，不如说{heading.group(3)}"
    parts = _PROTECTED_INLINE_RE.split(line)
    for index in range(0, len(parts), 2):
        segment = parts[index]
        for pattern, replacement in _AI_CLICHE_PATTERNS:
            segment = pattern.sub(replacement, segment)
        parts[index] = segment
    return "".join(parts)


_TRAILING_PUNCT_RE = re.compile(r"[ \t]*[。！？!?；;，,、：:.]+$")
_HEADING_PUNCT_RE = re.compile(r"^(\s*#{1,6}\s+.*?)[。！？!?；;，,、：:.]+[ \t]*$")

REFERENCE_HEADING = "## 参考来源"


def strip_trailing_punctuation(text: str) -> str:
    """去掉文本末尾的句读标点（如「。」），只影响结尾，不改正文中间与数字。"""
    cleaned = (text or "").rstrip()
    while True:
        updated = _TRAILING_PUNCT_RE.sub("", cleaned)
        updated = updated.rstrip()
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def strip_heading_trailing_punctuation(text: str) -> str:
    """去掉 Markdown 标题行末尾的句读标点（代码块内不处理）。"""
    output: list[str] = []
    in_fence = False
    fence_marker = ""
    for line in (text or "").splitlines():
        stripped = line.lstrip()
        if in_fence:
            output.append(line)
            if stripped.startswith(fence_marker) and set(stripped.strip()) == {fence_marker[0]}:
                in_fence = False
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = True
            fence_marker = stripped[:3]
            output.append(line)
            continue
        output.append(_HEADING_PUNCT_RE.sub(r"\1", line))
    return "\n".join(output)


_REFERENCE_HEADING_LINE_RE = re.compile(
    r"(?m)^#{2,4}[ \t]*(?:参考来源|参考资料|参考链接)[ \t]*$"
)


def normalize_article_punctuation(content: str) -> str:
    """收尾规范化：标题行去尾标点；正文末尾（含参考来源之前）去尾标点。"""
    text = strip_heading_trailing_punctuation((content or "").rstrip())
    if not text:
        return text
    matches = list(_REFERENCE_HEADING_LINE_RE.finditer(text))
    if matches:
        index = matches[-1].start()
        body = strip_trailing_punctuation(text[:index].rstrip())
        tail = strip_trailing_punctuation(text[index:].rstrip())
        return f"{body}\n\n{tail}" if body else tail
    return strip_trailing_punctuation(text)


def soften_ai_cliches(content: str) -> str:
    """保守去除 AI 味万能句式：跳过代码块/行内代码/链接，保留全部数字与事实。"""
    text = content or ""
    if not text:
        return text
    output: list[str] = []
    in_fence = False
    fence_marker = ""
    for line in text.splitlines(keepends=False):
        stripped = line.lstrip()
        if in_fence:
            output.append(line)
            if stripped.startswith(fence_marker) and set(stripped.strip()) == {fence_marker[0]}:
                in_fence = False
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = True
            fence_marker = stripped[:3]
            output.append(line)
            continue
        output.append(_soften_line(line))
    result = "\n".join(output)
    if text.endswith("\n"):
        result += "\n"
    return result
