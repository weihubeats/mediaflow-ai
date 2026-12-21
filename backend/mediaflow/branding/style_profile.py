"""结构化写作风格：可执行表达指引、风格合规检查与确定性 Emoji 归一（Phase 2）。

输入统一来自 `branding/style_inheritance.resolve_effective_style()` 的结果：
- `effective_style` / `values`：最终生效的风格字段（类型默认基线 + 作者显式覆盖）；
- `sources`：每个字段来源（type_default / author_explicit / article_override / unset）。

本模块全部为确定性规则，不调用模型，不依赖数据库：
- `render_style_guidance`：把生效风格渲染为可执行约束（≤ 700 字）；
- `style_compliance_checks`：段落长度 / Emoji / 问句小标题 / 口语标记 / 源码路径 / 钩子开头等指标与问题；
- `normalize_emoji`：`emoji_level=none` 时剥离 Emoji，超出上限时裁剪多余 Emoji（只动 Emoji，不动文字）。
"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.pipeline.article_types import STYLE_FIELDS, normalize_article_type, normalize_style_value

# 每个字段每个枚举值的可执行约束（作者显式值覆盖类型默认基线后按此渲染）
STYLE_FIELD_GUIDANCE: dict[str, dict[str, str]] = {
    "colloquial_level": {
        "low": "书面克制：使用规范书面语，少用口语词与语气词，不使用网络梗",
        "medium": "自然书面：以清晰书面语为主，可少量使用自然口语过渡（如「其实」），避免过度口语化",
        "high": "轻松口语：多用「你/其实/说白了/我猜」等口语表达，少用书面连接词，不用网络烂梗",
    },
    "paragraph_length_preference": {
        "short": "短段落：每段 1-3 句，关键判断可独立成段；避免超过 4 行的段落",
        "medium": "中等段落：每段 3-5 句，一个段落聚焦一个信息点",
        "long": "长段落：每段 5 句以上，允许完整展开论证与证据",
    },
    "emoji_level": {
        "none": "全文不使用 Emoji",
        "low": "整篇 0-4 个 Emoji（按主题自然使用，主题不适合时可不用；只放在小标题或要点开头，不放在正文句中）",
        "medium": "每节 0-2 个 Emoji（按主题自然使用，非每段必须；用于小标题或要点提示，不堆砌）",
        "high": "可较多使用 Emoji 点缀小标题与要点，但每段不超过 2 个",
    },
    "heading_style": {
        "statement": "小标题用陈述/判断句，直接概括本节结论",
        "question": "小标题优先用短问句（不超过 14 字），避免每节都用同一句式",
        "numbered": "小标题使用编号式（步骤 1/2/3 或一/二/三），体现操作顺序",
        "mixed": "小标题可混合陈述句与问句，按内容选择，避免连续同句式",
        "minimal": "尽量少用小标题，用短段落与加粗要点分隔内容",
    },
    "metaphor_tendency": {
        "low": "比喻克制：非必要不用比喻，优先直接说明",
        "medium": "比喻适度：按主题自然使用，可在需要解释抽象概念时用 1 个生活化比喻；"
                  "不是每段都必须有比喻，禁止机械套用，比喻不能改变事实含义",
        "high": "可频繁使用生活化类比辅助解释，但不得改变事实、数字与因果含义",
    },
    "rhetorical_question_tendency": {
        "low": "少用反问/设问",
        "medium": "反问适度：按主题自然使用，可在引出下文时用 1 个反问/设问；"
                  "不是每段都必须有反问，禁止机械套用，不要连续追问",
        "high": "可多次使用反问/设问制造节奏，但避免连续追问与空洞设问",
    },
    "opinion_strength": {
        "light": "观点克制：以事实与边界说明为主，只在必要时给出轻判断",
        "moderate": "在适合人群/取舍处给出明确判断，但用「更适合/不太建议」等有边界的措辞",
        "strong": "鲜明表达判断，同时写清依据与适用边界，不把观点写成无证据事实",
    },
    "technical_simplification": {
        "technical": "面向同行：可直接使用专业术语与源码细节，不必逐项解释基础概念",
        "balanced": "术语首次出现时用一句人话解释，兼顾准确与可读",
        "accessible": "通俗解释：术语首次出现用一句人话或类比解释；不假设读者读过源码",
    },
    "title_style_preference": {
        "concrete": "标题具体直给：点明对象与结果，不用虚词",
        "analytical": "标题偏分析：突出机制/原因/代价等分析视角",
        "benefit": "标题突出读者收益或完成结果",
        "hook": "标题制造好奇缺口或反差，但不夸大、不做标题党",
        "judgment": "标题直接给出有边界的判断或立场",
        "scene": "标题带入具体使用场景或体验",
        "concept": "标题点出要解释的概念/原理",
        "comparison": "标题明确对比对象或选择维度",
    },
}

# 面向公众号碎片化阅读的类型（钩子/收尾/短段落检查更严格）
PUBLIC_ACCOUNT_TYPES: frozenset[str] = frozenset(
    {"project_recommendation", "product_experience", "hot_take", "opinion_commentary", "tutorial"}
)

_EMOJI_RE = re.compile(
    "["
    "\U0001F1E0-\U0001F1FF"  # flags
    "\U0001F300-\U0001F5FF"  # symbols & pictographs
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F680-\U0001F6FF"  # transport & map
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "\u2B00-\u2BFF"
    "\uFE0F"
    "]"
)
_FENCE_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
_SOURCE_PATH_RE = re.compile(
    r"(?<![\w/])[\w.-]+(?:/[\w.-]+)+\.(?:py|js|ts|tsx|jsx|go|rs|java|kt|c|cc|cpp|h|hpp|rb|php|cs|swift|md|json|ya?ml|toml|sql|sh)\b"
)
_COLLOQUIAL_MARKERS = (
    "其实", "说白了", "说实话", "你猜", "我猜", "挺", "蛮", "吧", "呢", "嘛", "啊",
    "对吧", "没错", "老实说", "讲真", "别急", "注意看", "先别", "真的", "有点",
)
_HOOK_MARKERS = (
    "你有没有", "如果你", "当你", "是不是", "有没有", "还在", "为什么", "怎么", "如何",
    "别再", "先别", "想象一下", "试想", "假设你", "刚接触", "踩过", "卡在", "遇到过",
)
_VERDICT_MARKERS = (
    "适合", "不适合", "建议", "值得", "不值得", "判断", "结论", "先试", "先验证",
    "可以试", "别急", "推荐", "不推荐", "应该", "不建议", "选择",
)
_LONG_PARAGRAPH_CHARS = 120
_EMOJI_LIMITS = {"none": 0, "low": 4, "medium": 8, "high": 16}


def _extract_values(effective: dict | None) -> dict[str, str]:
    """兼容传入 resolve 结果或直接传 values 字典。"""
    if not isinstance(effective, dict):
        return {}
    source = effective.get("effective_style")
    if not isinstance(source, dict):
        source = effective.get("values") if isinstance(effective.get("values"), dict) else effective
    values: dict[str, str] = {}
    for field in STYLE_FIELDS:
        value = normalize_style_value(field, source.get(field))
        if value:
            values[field] = value
    return values


def _extract_sources(effective: dict | None) -> dict[str, str]:
    if not isinstance(effective, dict):
        return {}
    sources = effective.get("sources")
    return sources if isinstance(sources, dict) else {}


def _extract_emoji_max(effective: dict | None) -> int | None:
    """读取分层配置里的整篇 Emoji 上限；仍受 emoji_level 自带上限约束。"""
    if not isinstance(effective, dict):
        return None
    raw = effective.get("emoji_max")
    if raw is None and isinstance(effective.get("layered_style"), dict):
        raw = effective["layered_style"].get("emoji_max")
    try:
        value = int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None
    return value if value is not None and value >= 0 else None


def render_style_guidance(
    effective: dict | None,
    *,
    author_brand: dict | None = None,
    max_chars: int = 700,
) -> str:
    """把生效风格（类型默认基线 + 作者覆盖）渲染为可执行表达约束。

    - 没有任何生效字段 → 返回空字符串（未配置零影响）；
    - 每条都是可执行约束，不包含事实/数字；
    - 输出长度受 `max_chars` 限制（默认 700 字）。
    """
    values = _extract_values(effective)
    if not values:
        return ""
    sources = _extract_sources(effective)
    lines = ["【本篇表达基线（类型默认 + 作者覆盖）】"]
    for field in STYLE_FIELDS:
        value = values.get(field)
        if not value:
            continue
        guidance = STYLE_FIELD_GUIDANCE.get(field, {}).get(value)
        if not guidance:
            # heading_style 旧自由文本：直接作为约束输出
            guidance = f"小标题风格：{value}"
        origin = ""
        source = sources.get(field)
        if source == "type_default":
            origin = "（类型默认）"
        elif source in ("author_explicit", "article_override"):
            origin = "（作者设定）"
        lines.append(f"- {guidance}{origin}")
    lines.append(
        "【优先级】事实与证据边界 > 文章类型（结构/取舍/深度） > 作者风格（语气/节奏/排版/首尾） > 平台排版。"
        "风格只影响表达，不得改变事实、数字、代码与结论边界。"
    )
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 1].rstrip() + "…"
    return text


def count_emoji(text: str) -> int:
    return len(_EMOJI_RE.findall(text or ""))


def strip_emoji(text: str) -> str:
    """只剥离 Emoji 字符，保留其它文字、标点与代码。"""
    return _EMOJI_RE.sub("", text or "")


def _body_without_code(text: str) -> str:
    return _FENCE_RE.sub("", text or "")


def _paragraphs(body: str) -> list[str]:
    paragraphs: list[str] = []
    for block in re.split(r"\n\s*\n", body or ""):
        lines = [
            line.strip()
            for line in block.splitlines()
            if line.strip()
            and not line.strip().startswith(("#", ":::", "```", "~~~", "|", ">", "- ", "* "))
            and not re.match(r"^\d+[.)、]\s+", line.strip())
        ]
        if lines:
            paragraphs.append(" ".join(lines))
    return paragraphs


def _headings(body: str) -> list[str]:
    return [match.group(2).strip() for match in _HEADING_RE.finditer(body or "")]


def _first_three_sentences(text: str) -> str:
    body = re.sub(r"^#{1,6}\s+.*$", "", text or "", flags=re.MULTILINE)
    parts = re.split(r"(?<=[。！？!?])", body)
    return "".join(part.strip() for part in parts[:3] if part.strip())[:300]


def style_compliance_checks(
    content: str,
    effective: dict | None,
    *,
    article_type: str = "",
) -> dict[str, Any]:
    """确定性风格合规检查：返回指标 + 问题清单 + ok。

    只检查表达层指标（段落长度、Emoji、问句小标题、口语标记、源码路径、钩子开头、观点收尾），
    不评价事实准确性。
    """
    values = _extract_values(effective)
    text = content or ""
    body = _body_without_code(text)
    paragraphs = _paragraphs(body)
    lengths = [len(re.sub(r"\s+", "", p)) for p in paragraphs]
    chars = max(len(re.sub(r"\s+", "", body)), 1)
    per_k = 1000.0 / chars
    headings = _headings(body)
    question_headings = [h for h in headings if "？" in h or "?" in h]
    emoji_count = count_emoji(body)
    colloquial_count = sum(body.count(marker) for marker in _COLLOQUIAL_MARKERS)
    second_person_count = body.count("你")
    source_path_mentions = len(_SOURCE_PATH_RE.findall(body))
    code_block_count = len(re.findall(r"```", text)) // 2
    opening_probe = _first_three_sentences(body)
    hook_opening = bool(
        "？" in opening_probe
        or "?" in opening_probe
        or any(marker in opening_probe for marker in _HOOK_MARKERS)
    )
    tail = paragraphs[-1] if paragraphs else ""
    verdict_ending = any(marker in tail for marker in _VERDICT_MARKERS)
    avg_paragraph_len = round(sum(lengths) / len(lengths), 1) if lengths else 0.0
    long_paragraph_ratio = (
        round(sum(1 for n in lengths if n > _LONG_PARAGRAPH_CHARS) / len(lengths), 2)
        if lengths
        else 0.0
    )

    metrics: dict[str, Any] = {
        "chars": chars,
        "paragraph_count": len(paragraphs),
        "avg_paragraph_len": avg_paragraph_len,
        "max_paragraph_len": max(lengths) if lengths else 0,
        "long_paragraph_ratio": long_paragraph_ratio,
        "emoji_count": emoji_count,
        "emoji_per_k": round(emoji_count * per_k, 2),
        "heading_count": len(headings),
        "question_heading_ratio": (
            round(len(question_headings) / len(headings), 2) if headings else 0.0
        ),
        "colloquial_marker_count": colloquial_count,
        "colloquial_marker_per_k": round(colloquial_count * per_k, 2),
        "second_person_count": second_person_count,
        "source_path_mentions": source_path_mentions,
        "code_block_count": code_block_count,
        "hook_opening": hook_opening,
        "verdict_ending": verdict_ending,
        "subhead_density": round(len(headings) / max(len(paragraphs), 1), 2),
    }

    issues: list[str] = []
    emoji_level = values.get("emoji_level")
    if emoji_level:
        limit = _EMOJI_LIMITS.get(emoji_level, 0)
        configured_max = _extract_emoji_max(effective)
        if configured_max is not None and emoji_level != "none":
            limit = min(limit, configured_max) if limit else configured_max
        if emoji_level == "none" and emoji_count > 0:
            issues.append(f"风格合规：emoji_level=none，但正文出现 {emoji_count} 个 Emoji")
        elif emoji_level != "none" and emoji_count > limit:
            issues.append(
                f"风格合规：emoji_level={emoji_level} 上限约 {limit} 个，正文出现 {emoji_count} 个 Emoji"
            )
    paragraph_pref = values.get("paragraph_length_preference")
    if paragraph_pref == "short" and paragraphs and (avg_paragraph_len > 110 or long_paragraph_ratio > 0.25):
        issues.append(
            f"风格合规：段落偏长（平均 {avg_paragraph_len} 字，超长段占比 {long_paragraph_ratio:.0%}），"
            "与 short 段落偏好不符"
        )
    elif paragraph_pref == "long" and paragraphs and avg_paragraph_len < 40 and len(paragraphs) >= 4:
        issues.append(f"风格合规：段落过碎（平均 {avg_paragraph_len} 字），与 long 段落偏好不符")
    heading_pref = values.get("heading_style")
    if heading_pref == "question" and len(headings) >= 2 and not question_headings:
        issues.append("风格合规：小标题偏好问句，但正文没有问句式小标题")
    colloquial_pref = values.get("colloquial_level")
    if colloquial_pref == "high" and chars >= 300 and colloquial_count * per_k < 3:
        issues.append("风格合规：口语化程度设定为 high，但口语标记偏少")
    if colloquial_pref == "low" and colloquial_count * per_k > 12:
        issues.append("风格合规：口语化程度设定为 low，但口语标记偏多")
    simplification = values.get("technical_simplification")
    if simplification == "accessible" and source_path_mentions >= 3:
        issues.append(
            f"风格合规：技术解释通俗度设定为 accessible，但出现 {source_path_mentions} 处源码路径"
        )
    if article_type in PUBLIC_ACCOUNT_TYPES and chars >= 300:
        if not hook_opening:
            issues.append("风格合规：开头 3 句内缺少场景/痛点/问句钩子")
        if not verdict_ending:
            issues.append("风格合规：结尾缺少明确判断或适合人群")

    return {
        "ok": not issues,
        "article_type": normalize_article_type(article_type) or "",
        "metrics": metrics,
        "issues": issues,
        "values": values,
    }


def normalize_emoji(
    content: str,
    emoji_level: str | None,
    *,
    emoji_max: int | None = None,
) -> str:
    """确定性 Emoji 归一：none 时剥离；超出上限时从后往前裁剪多余 Emoji。

    `emoji_max` 来自分层配置，可进一步收紧 emoji_level 的整篇上限。
    """
    level = normalize_style_value("emoji_level", emoji_level) if emoji_level else ""
    if not level:
        return content or ""
    text = content or ""
    if level == "none":
        return strip_emoji(text)
    limit = _EMOJI_LIMITS.get(level)
    if emoji_max is not None and emoji_max >= 0:
        limit = min(limit, emoji_max) if limit else emoji_max
    if not limit:
        return text
    matches = list(_EMOJI_RE.finditer(text))
    if len(matches) <= limit:
        return text
    # 从后往前删除多余 Emoji（保留靠前的小标题/要点 Emoji）
    result = text
    for match in reversed(matches[limit:]):
        result = result[: match.start()] + result[match.end() :]
    return result


def strip_emoji_from_headings(content: str, emoji_level: str | None) -> str:
    """emoji_level=none 时额外清理标题行残留 Emoji。"""
    if normalize_style_value("emoji_level", emoji_level) != "none":
        return content or ""
    return strip_emoji(content or "")


__all__ = [
    "STYLE_FIELD_GUIDANCE",
    "PUBLIC_ACCOUNT_TYPES",
    "render_style_guidance",
    "style_compliance_checks",
    "count_emoji",
    "strip_emoji",
    "normalize_emoji",
    "strip_emoji_from_headings",
]
