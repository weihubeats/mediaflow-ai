"""发布平台表达风格：与文章体裁（article_type）正交的阅读体验层。

职责边界（解耦约定）：
- 文章体裁（article_type）决定：技术深度、论证严谨程度、章节结构、证据标准、内容覆盖范围；
- 发布平台（platform）决定：段落长度、语言风格、标题节奏、开头和结尾方式、Emoji 使用、
  术语解释与整体阅读体验；
- 两者不得互相覆盖：deep_analysis + wechat 仍必须保留源码证据、数据口径与技术推理，
  只改变表达方式与阅读节奏；wechat 不得把任何体裁强行改成项目推荐。

本模块只做确定性配置与确定性检查，不调用模型、不依赖其他 pipeline 模块（避免循环导入）。
"""

from __future__ import annotations

import re
from typing import Any

PLATFORM_GENERIC = "generic"
PLATFORM_WECHAT = "wechat"
PLATFORM_TWITTER = "twitter"
PLATFORM_WORDPRESS = "wordpress"

_PLATFORM_ALIASES: dict[str, str] = {
    "": PLATFORM_GENERIC,
    "generic": PLATFORM_GENERIC,
    "default": PLATFORM_GENERIC,
    "all": PLATFORM_GENERIC,
    "wechat": PLATFORM_WECHAT,
    "weixin": PLATFORM_WECHAT,
    "wx": PLATFORM_WECHAT,
    "mp": PLATFORM_WECHAT,
    "公众号": PLATFORM_WECHAT,
    "微信公众号": PLATFORM_WECHAT,
    "twitter": PLATFORM_TWITTER,
    "x": PLATFORM_TWITTER,
    "wordpress": PLATFORM_WORDPRESS,
    "wp": PLATFORM_WORDPRESS,
    "blog": PLATFORM_WORDPRESS,
}


def normalize_platform(raw: str | None) -> str:
    """平台 key 归一化；未知/空值回落到 generic（不套用任何平台风格）。"""
    key = str(raw or "").strip().lower()
    return _PLATFORM_ALIASES.get(key, key or PLATFORM_GENERIC)


def is_wechat_platform(raw: str | None) -> bool:
    return normalize_platform(raw) == PLATFORM_WECHAT


_WECHAT_STYLE: dict[str, Any] = {
    "key": PLATFORM_WECHAT,
    "label": "微信公众号",
    "dimension": "expression_and_reading_experience",
    "does_not_change": [
        "技术深度",
        "论证严谨程度",
        "章节结构职责",
        "证据标准",
        "内容覆盖范围",
    ],
    "paragraph": {
        "max_chars": 120,
        "hard_long_chars": 200,
        "consecutive_long_chars": 150,
        "consecutive_long_limit": 3,
        "short_paragraph_ratio": 0.6,
    },
    "opening": {
        "hook_paragraphs": 3,
        "required": True,
    },
    "ending": {
        "requires_judgment_and_action": True,
    },
    "emoji": {
        "level": "moderate",
        "rule": "适量点缀（小标题或重点处少量使用），不堆砌、不替代事实表达",
    },
    "terminology": "面向普通技术读者，专业术语首次出现用一句话解释，不假设读者熟悉源码",
    "title_style": "小标题具体、有信息量、有画面感（6-16 字），避免「实现分析/源码分析/调用链」式审计标题",
    "must_fix_checks": [
        "开头是否有钩子（前 3 段内出现具体场景、痛点、反常识、问题或核心结论）",
        "是否出现连续超长段落（单段超过 200 字或连续多段超过 150 字）",
        "是否过度使用源码路径/行号/函数符号，读起来像代码审计报告",
        "是否出现无意义的「素材不足/证据缺失」表述（应改为明确边界或直接删除）",
        "是否重复论述同一观点或同一限制",
        "是否明确写出读者收益（读者读完能判断/能做什么）",
        "是否有作者自己的判断，而不是中性资料复述",
        "结尾是否给出明确观点与行动建议（谁适合、谁先等等、下一步做什么）",
    ],
    "polish_allowed_actions": [
        "合并重复章节",
        "拆分长段落与长句",
        "调整章节顺序",
        "修改小标题（具体、有信息量）",
        "增加自然过渡",
        "调整开头与结尾表达",
        "删除重复结论与无信息量过渡段",
    ],
    "polish_protected": [
        "不得修改事实、数字、版本号、许可证、项目链接、图片、代码块、命令与行内代码",
        "不得修改证据边界、测量口径与适用条件",
        "不得把 README/项目自述写成源码已验证或实测确认",
        "不得把推断写成确定事实，不得虚构作者个人体验或新数据",
        "作者 :::opinion 观点块与唯一承载事实的段落不得删除",
    ],
}

_GENERIC_STYLE: dict[str, Any] = {
    "key": PLATFORM_GENERIC,
    "label": "通用（不限定平台风格）",
    "dimension": "expression_and_reading_experience",
    "does_not_change": [
        "技术深度",
        "论证严谨程度",
        "章节结构职责",
        "证据标准",
        "内容覆盖范围",
    ],
    "paragraph": {},
    "opening": {},
    "ending": {},
    "emoji": {},
    "terminology": "",
    "title_style": "",
    "must_fix_checks": [],
    "polish_allowed_actions": [],
    "polish_protected": [],
}

_PLATFORM_PROFILES: dict[str, dict[str, Any]] = {
    PLATFORM_GENERIC: _GENERIC_STYLE,
    PLATFORM_WECHAT: _WECHAT_STYLE,
    PLATFORM_TWITTER: {
        **_GENERIC_STYLE,
        "key": PLATFORM_TWITTER,
        "label": "X / Twitter",
        "terminology": "短句为主，每条只讲一个点；链接与话题标签不要堆砌",
        "title_style": "不使用长标题；开头直接给结论或钩子",
        "emoji": {"level": "light", "rule": "可少量使用，不堆砌"},
        "must_fix_checks": ["是否适合拆成单条或推文串（每条一个要点）"],
        "polish_allowed_actions": ["拆分推文串", "压缩长句"],
        "polish_protected": list(_WECHAT_STYLE["polish_protected"]),
    },
    PLATFORM_WORDPRESS: {
        **_GENERIC_STYLE,
        "key": PLATFORM_WORDPRESS,
        "label": "WordPress",
        "terminology": "面向博客读者，术语首次出现可简短解释",
        "title_style": "保留清晰的小标题层级，可保留技术细节",
        "emoji": {"level": "light", "rule": "少量或不使用"},
        "must_fix_checks": ["开头是否交代文章要解决的问题", "结尾是否给出结论或下一步"],
        "polish_allowed_actions": ["调整小标题表达", "拆分长段落", "增加过渡句"],
        "polish_protected": list(_WECHAT_STYLE["polish_protected"]),
    },
}


def platform_style_profile_for(raw: str | None) -> dict[str, Any]:
    """返回平台表达风格配置（深拷贝，避免调用方修改共享配置）。"""
    key = normalize_platform(raw)
    base = _PLATFORM_PROFILES.get(key, _GENERIC_STYLE)
    profile = {
        **base,
        "key": key,
        "applies_to_prompt": key != PLATFORM_GENERIC,
        "platform": key,
    }
    for field in ("does_not_change", "must_fix_checks", "polish_allowed_actions", "polish_protected"):
        profile[field] = list(base.get(field) or [])
    for field in ("paragraph", "opening", "ending", "emoji"):
        profile[field] = dict(base.get(field) or {})
    return profile


def _article_type_note(article_type: str) -> str:
    key = str(article_type or "").strip().lower()
    if key == "deep_analysis":
        return (
            "- 与文章体裁的关系：本文字体裁为深度分析，平台风格只改变阅读体验，"
            "不得删除源码路径、函数/调用链、Benchmark 测量条件、技术推理与证据边界；"
            "复杂技术细节可以拆段、加比喻、先给结论再解释，但不得改写成项目推荐或营销文，"
            "也不得删减技术论证。\n"
        )
    if key == "project_recommendation":
        return (
            "- 与文章体裁的关系：本文字体裁为项目推荐，平台风格与推荐判断一致："
            "每章只承担一个读者价值点，不堆砌源码细节，保留适用边界与明确推荐判断。\n"
        )
    if key:
        return (
            f"- 与文章体裁的关系：文章体裁（{key}）决定技术深度、论证严谨度、章节结构、"
            "证据标准与内容覆盖；平台风格只决定段落长度、语言风格、标题节奏、开头结尾、"
            "Emoji 与阅读体验，不得互相覆盖。\n"
        )
    return (
        "- 与文章体裁的关系：文章体裁决定技术深度、论证严谨度、章节结构、证据标准与内容覆盖；"
        "平台风格只决定段落长度、语言风格、标题节奏、开头结尾、Emoji 与阅读体验。\n"
    )


def render_platform_style_guidance(raw: str | None, *, article_type: str = "") -> str:
    """渲染给写作/策划/审查/润色 Prompt 的平台风格指导；generic 返回空串。"""
    profile = platform_style_profile_for(raw)
    if not profile["applies_to_prompt"]:
        return ""
    key = profile["key"]
    if key == PLATFORM_WECHAT:
        lines = [
            "【发布平台表达风格：微信公众号（只约束阅读体验与表达方式，不改变文章体裁的技术深度、证据标准与内容覆盖）】",
            "- 读者与语气：用第二人称「你」；" + profile["terminology"] + "。",
            "- 段落与节奏：短段落，每段 1-3 句（建议不超过 120 字），段落之间留空行；避免连续大段文字。",
            "- 语言风格：自然口语，允许适量比喻、设问/反问、短句与具体场景；不要写成代码审计报告或论文。",
            "- 标题与小标题：" + profile["title_style"] + "。",
            "- 开头：前 3 段内用具体痛点、场景、反常识或核心问题抓住读者，尽早交代文章要解决什么；"
            "不要以测量口径、素材边界、证据缺口开篇。",
            "- 结尾：给出明确观点与行动建议（谁适合、谁先等等、下一步做什么），不要空泛升华。",
            "- Emoji：" + profile["emoji"]["rule"] + "。",
            "- 作者风格：保留用户显式设置的表达习惯与固定开头/结尾，平台风格不得覆盖用户主动设置的作者风格。",
            _article_type_note(article_type).rstrip("\n"),
        ]
        return "\n".join(line for line in lines if line)
    lines = [
        f"【发布平台表达风格：{profile['label']}（只约束阅读体验，不改变文章体裁的技术深度、证据标准与内容覆盖）】",
    ]
    if profile["terminology"]:
        lines.append("- 表达：" + profile["terminology"] + "。")
    if profile["title_style"]:
        lines.append("- 标题：" + profile["title_style"] + "。")
    if profile["emoji"].get("rule"):
        lines.append("- Emoji：" + profile["emoji"]["rule"] + "。")
    lines.append(_article_type_note(article_type).rstrip("\n"))
    return "\n".join(line for line in lines if line)


def render_platform_quality_checks(raw: str | None) -> str:
    """质量审查 Prompt 的平台阅读体验检查清单；generic 返回空串。"""
    profile = platform_style_profile_for(raw)
    checks = profile.get("must_fix_checks") or []
    if not checks:
        return ""
    lines = [
        f"【发布平台阅读体验检查（{profile['label']}）：发现问题必须写入 must_fix_issues，不能只写建议】",
    ]
    lines.extend(f"- {item}" for item in checks)
    lines.append(
        "- 平台阅读体验问题属于 must_fix（必须修复），但不能借平台风格删除事实、证据边界、"
        "源码路径、技术推理或作者显式风格；修复只改表达、节奏、结构与开头结尾。"
    )
    return "\n".join(lines)


def platform_style_polish_overlay(raw: str | None, *, article_type: str = "") -> dict[str, Any]:
    """平台对 style_polish 的结构性授权覆盖（微信允许结构优化，即使 deep_analysis）。"""
    profile = platform_style_profile_for(raw)
    if not profile["applies_to_prompt"]:
        return {}
    key = profile["key"]
    if key == PLATFORM_WECHAT:
        deep = str(article_type or "").strip().lower() == "deep_analysis"
        guidance = (
            "先做一次整体结构规划，再按规划分块润色。微信公众号阅读优化允许：合并重复章节、"
            "拆分长段落与长句、调整章节顺序、修改小标题、增加自然过渡、调整开头与结尾表达。"
            "但不得修改任何事实、数字、证据边界、测量口径与适用条件；不得删除源码路径、函数/调用链、"
            "Benchmark 条件、技术推理或作者 :::opinion 观点块。"
        )
        if deep:
            guidance += (
                " 本文是深度分析 + 公众号：保留技术深度与证据链，只把组织与表达改得更好读，"
                "不要把深度分析改写成项目推荐或营销文。"
            )
        else:
            guidance += " 章节调整必须服务公众号阅读逻辑，不能为了短而删除唯一事实、数据或项目链接。"
        return {
            "platform": key,
            "structure_policy": "restructure",
            "restructure_allowed": True,
            "allowed_actions": list(profile["polish_allowed_actions"]),
            "protected": list(profile["polish_protected"]),
            "guidance": guidance,
        }
    if key in (PLATFORM_TWITTER, PLATFORM_WORDPRESS):
        return {
            "platform": key,
            "allowed_actions": list(profile["polish_allowed_actions"]),
            "protected": list(profile["polish_protected"]),
            "guidance": f"按 {profile['label']} 阅读体验优化表达，不改变事实、证据边界与章节核心论证。",
        }
    return {}


# ---------------------------------------------------------------------------
# 确定性检查：微信公众号阅读体验（进入 must_fix，不只是 warning）
# ---------------------------------------------------------------------------

_SOURCE_PATH_RE = re.compile(
    r"(?:[\w.-]+/)+[\w.-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|rb|c|cc|cpp|h|hpp|md|json|ya?ml|toml)\b",
    re.IGNORECASE,
)
_LINE_REF_RE = re.compile(r"\bL\d+(?:\s*[-~]\s*L?\d+)?\b")
_SYMBOL_RE = re.compile(r"\b[a-z_][a-z0-9_]{2,}\(\)")
_CODE_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*$")

_HOOK_SIGNALS = (
    "？", "?", "！", "!", "你", "是不是", "有没有", "想象", "每次", "当你", "如果你",
    "以前", "昨天", "最近", "痛点", "麻烦", "问题", "为什么", "真相", "反常识", "其实",
    "别再", "还在", "注意", "先别",
)
_PAYOFF_MARKERS = (
    "适合", "不适合", "建议", "下一步", "先试", "你可以", "值得", "试试",
    "记住", "行动", "核对", "先看", "谁适合", "谁先", "拿去用", "照着做",
)
_JUDGMENT_MARKERS = (
    "我认为", "我的判断", "在我看来", "说实话", "坦白说", "其实", "更值得", "不值得",
    "不推荐", "我更倾向", "我建议", "别急", "我反而", "真正值得", "我的结论", "我更看好",
    "我会", "不值得试", "先等等",
)
_ENDING_ACTION_MARKERS = (
    "所以", "建议", "适合", "不适合", "值得", "别急", "下一步", "你可以", "记住",
    "判断", "行动", "试试", "别忘", "结论", "先跑", "先试", "先看", "核对",
)
_MATERIAL_GAP_PATTERNS = (
    re.compile(r"(?:素材|资料|材料)(?:不足|缺失|有限|中没有|未提供|无法支撑|不够)"),
    re.compile(r"证据不足[，,]?\s*(?:无法|不能|难以)"),
    re.compile(r"无法(?:根据|从)现有(?:素材|资料|材料)"),
    re.compile(r"(?:由于|因为)(?:素材|资料|材料)(?:不足|有限|缺失)"),
)
_LIMITATION_MARKERS = (
    "限制", "局限", "不足", "门槛", "不支持", "不能", "风险", "边界", "注意",
    "约束", "不适合", "代价", "缺点", "问题在于",
)
_AUDIT_HEADING_MARKERS = ("实现分析", "源码分析", "代码审计", "调用链", "源码剖析", "代码级")
_BRAND_LIKE_RE = re.compile(
    r"^(?:大家好|我是|——|关注|点赞|点个赞|下篇见|这里是小奏|觉得文章不错)",
)


def _strip_code_fences(content: str) -> tuple[str, str]:
    """返回（去掉代码块后的正文, 代码块文本）。"""
    lines = (content or "").splitlines()
    prose: list[str] = []
    code: list[str] = []
    in_fence = False
    for line in lines:
        if _CODE_FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            code.append(line)
        else:
            prose.append(line)
    return "\n".join(prose), "\n".join(code)


def _prose_paragraphs(content: str, *, min_chars: int = 12) -> list[dict[str, Any]]:
    """提取正文段落（排除标题、代码块、表格、图片、:::` 块、引用块与品牌块）。"""
    prose, _ = _strip_code_fences(content)
    paragraphs: list[dict[str, Any]] = []
    buffer: list[str] = []
    start_line = 1
    in_fence = False
    for index, line in enumerate(prose.splitlines(), start=1):
        stripped = line.strip()
        if _CODE_FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not stripped:
            if buffer:
                paragraphs.append({"text": " ".join(buffer).strip(), "line_start": start_line})
                buffer = []
            continue
        if (
            in_fence
            or stripped.startswith(("#", "|", "![", ">", ":::", "<"))
            or re.match(r"^[-*+]\s", stripped)
            or re.match(r"^\d+[.、]\s", stripped)
        ):
            if buffer:
                paragraphs.append({"text": " ".join(buffer).strip(), "line_start": start_line})
                buffer = []
            continue
        if not buffer:
            start_line = index
        buffer.append(stripped)
    if buffer:
        paragraphs.append({"text": " ".join(buffer).strip(), "line_start": start_line})
    cleaned: list[dict[str, Any]] = []
    for item in paragraphs:
        text = item["text"]
        if len(text) < min_chars:
            continue
        if _BRAND_LIKE_RE.match(text):
            continue
        cleaned.append(item)
    return cleaned


def _headings(content: str) -> list[str]:
    prose, _ = _strip_code_fences(content)
    return [match.group(1).strip() for line in prose.splitlines() if (match := _HEADING_RE.match(line))]


def _json_safe_sections(sections: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把章节解析结果压成可 JSON 序列化的纯量摘要。

    原始解析结果里的 sentence 带 set（grams/numbers/identifiers），直接塞进
    StageRun/报告会导致 stage_outputs 落库时 JSON 序列化失败（set is not JSON serializable）。
    """
    summaries: list[dict[str, Any]] = []
    for section in sections or []:
        if not isinstance(section, dict):
            continue
        paragraphs = [p for p in (section.get("paragraphs") or []) if isinstance(p, dict)]
        sentence_count = sum(len(p.get("sentences") or []) for p in paragraphs)
        line_start = section.get("line_start")
        line_end = section.get("line_end")
        summaries.append({
            "section_id": str(section.get("section_id") or ""),
            "title": str(section.get("title") or ""),
            "line_start": line_start if isinstance(line_start, int) else None,
            "line_end": line_end if isinstance(line_end, int) else None,
            "paragraph_count": len(paragraphs),
            "sentence_count": sentence_count,
        })
    return summaries


def _wechat_issue(
    issue_type: str,
    message: str,
    *,
    section: str = "",
    excerpt: str = "",
    line_start: int | None = None,
    reason: str = "",
    suggestion: str = "",
    action: str = "rewrite",
    severity: str = "major",
    must_fix: bool = True,
) -> dict[str, Any]:
    return {
        "issue_type": issue_type,
        "dimension": "platform_reading_experience",
        "severity": severity,
        "section": section,
        "paragraph_id": "",
        "line_start": line_start,
        "excerpt": (excerpt or "")[:160],
        "message": message,
        "reason": reason,
        "suggestion": suggestion,
        "action": action,
        "must_fix": must_fix,
        "forbid_synonym_rewrite": False,
        "preserve_technical_accuracy": True,
    }


def _paragraph_has_hook(paragraphs: list[dict[str, Any]], limit: int = 3) -> tuple[bool, str]:
    """开头钩子：前 3 个正文段落内出现场景/痛点/反常识/问题/核心结论。

    源码路径列表与「素材不足」类说明不算钩子。
    """
    candidates: list[str] = []
    for item in paragraphs[:limit]:
        text = str(item.get("text") or "")
        if len(_SOURCE_PATH_RE.findall(text)) >= 2:
            continue
        if any(pattern.search(text) for pattern in _MATERIAL_GAP_PATTERNS):
            continue
        cleaned = _LINE_REF_RE.sub("", _SOURCE_PATH_RE.sub("", text)).strip()
        if cleaned:
            candidates.append(cleaned)
    blob = " ".join(candidates)
    if not blob:
        return False, ""
    if re.search(r"\d", blob):
        return True, blob[:140]
    if any(signal in blob for signal in _HOOK_SIGNALS):
        return True, blob[:140]
    return False, blob[:140]


def _last_content_paragraph(content: str) -> str:
    """最后一个正文段落（排除品牌结尾/签名）。"""
    paragraphs = _prose_paragraphs(content, min_chars=4)
    for item in reversed(paragraphs):
        text = str(item.get("text") or "").strip()
        if text and not _BRAND_LIKE_RE.match(text) and not text.startswith("——"):
            return text
    return ""


def analyze_platform_reading_experience(
    content: str,
    *,
    platform: str | None,
    article_type: str = "",
    sections: list[dict[str, Any]] | None = None,
    repetition: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """微信公众号阅读体验确定性检查；generic/其他平台返回空报告。

    所有命中的问题 `must_fix=True`：公众号阅读体验不是可选建议，必须修复才能通过编辑质量审查。
    但修复只改表达与结构，不修改事实、证据边界与技术深度。
    """
    key = normalize_platform(platform)
    if key != PLATFORM_WECHAT:
        return {
            "applicable": False,
            "platform": key,
            "article_type": str(article_type or ""),
            "ok": True,
            "score": 100.0,
            "issues": [],
            "metrics": {},
            "checks": {},
        }, []

    text = content or ""
    profile = platform_style_profile_for(key)
    paragraph_cfg = profile["paragraph"]
    hard_long = int(paragraph_cfg.get("hard_long_chars") or 200)
    consecutive_long = int(paragraph_cfg.get("consecutive_long_chars") or 150)
    consecutive_limit = int(paragraph_cfg.get("consecutive_long_limit") or 3)
    paragraphs = _prose_paragraphs(text)
    lengths = [len(str(item["text"])) for item in paragraphs]
    issues: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}

    total_prose_chars = max(1, len(_strip_code_fences(text)[0]))
    _, code_text = _strip_code_fences(text)
    code_ratio = round(len(code_text) / max(1, len(text)), 3)

    # 1) 开头钩子
    hook_ok, hook_excerpt = _paragraph_has_hook(paragraphs, int(profile["opening"].get("hook_paragraphs") or 3))
    checks["opening_hook"] = {"present": hook_ok, "excerpt": hook_excerpt}
    if paragraphs and not hook_ok:
        issues.append(_wechat_issue(
            "wechat_opening_hook_missing",
            "公众号开头缺少钩子：前 3 段没有具体场景、痛点、反常识、问题或核心结论",
            section="开头",
            excerpt=hook_excerpt or str(paragraphs[0]["text"])[:140],
            line_start=paragraphs[0].get("line_start"),
            reason="开头像摘要或资料说明，读者难以在前几秒判断与自己有关",
            suggestion="前 3 段内用具体痛点场景、反常识结论或一个读者关心的问题切入，尽早交代文章要解决什么",
        ))

    # 2) 超长段落 / 连续长段落
    long_items = [item for item in paragraphs if len(str(item["text"])) > hard_long]
    max_run = 0
    current_run = 0
    for length in lengths:
        if length > consecutive_long:
            current_run += 1
            max_run = max(max_run, current_run)
        else:
            current_run = 0
    checks["paragraphs"] = {
        "count": len(paragraphs),
        "max_chars": max(lengths) if lengths else 0,
        "avg_chars": round(sum(lengths) / len(lengths), 1) if lengths else 0,
        "long_count": len(long_items),
        "max_consecutive_long": max_run,
    }
    if long_items:
        longest = max(long_items, key=lambda item: len(str(item["text"])))
        issues.append(_wechat_issue(
            "wechat_long_paragraph",
            f"公众号存在 {len(long_items)} 个超长段落（最长 {len(str(longest['text']))} 字，建议单段不超过 120 字）",
            section="正文",
            excerpt=str(longest["text"])[:140],
            line_start=longest.get("line_start"),
            reason="移动端长段落阅读压力大，容易滑走",
            suggestion="把超长段落按语义拆成 1-3 句一段的短段落，保留全部事实与限定",
        ))
    if max_run >= consecutive_limit:
        issues.append(_wechat_issue(
            "wechat_consecutive_long_paragraphs",
            f"公众号连续 {max_run} 段超过 {consecutive_long} 字，缺少阅读停顿",
            section="正文",
            excerpt="（连续长段落）",
            reason="连续长段落会让文章读起来像文档而不是公众号文章",
            suggestion="拆分长段落、插入小标题或短句过渡，保持信息不变",
        ))

    # 3) 源码路径/代码审计报告感
    path_hits = _SOURCE_PATH_RE.findall(text)
    line_refs = _LINE_REF_RE.findall(text)
    symbol_hits = _SYMBOL_RE.findall(text)
    source_mentions = len(path_hits) + len(line_refs) + len(symbol_hits)
    per_1000 = round(source_mentions / max(1.0, total_prose_chars / 1000), 2)
    audit_headings = [title for title in _headings(text) if any(marker in title for marker in _AUDIT_HEADING_MARKERS)]
    checks["code_audit_tone"] = {
        "source_path_mentions": len(path_hits),
        "line_refs": len(line_refs),
        "symbol_mentions": len(symbol_hits),
        "per_1000_chars": per_1000,
        "code_block_ratio": code_ratio,
        "audit_headings": audit_headings,
    }
    if len(path_hits) >= 10 or (len(path_hits) >= 5 and per_1000 >= 3.0) or (source_mentions >= 12 and per_1000 >= 4.0):
        issues.append(_wechat_issue(
            "wechat_source_path_overuse",
            f"公众号过度使用源码路径/行号/函数符号（源码路径 {len(path_hits)} 处、"
            f"行号 {len(line_refs)} 处、符号 {len(symbol_hits)} 处），读起来像代码审计报告",
            section="正文",
            excerpt="、".join(path_hits[:3])[:140],
            reason="普通技术读者不需要密集源码定位；技术深度应通过结论、证据与解释体现",
            suggestion="把源码路径/行号集中到必要的证据处或附录，正文改用「哪个模块做了什么、为什么重要」解释；保留关键证据不删除",
        ))
    if code_ratio >= 0.35 or len(audit_headings) >= 2:
        issues.append(_wechat_issue(
            "wechat_code_audit_tone",
            "公众号正文代码块占比过高或小标题偏源码审计风格，像代码审计报告",
            section="结构",
            excerpt=" / ".join(audit_headings[:3]) or f"代码块占比 {code_ratio}",
            reason="公众号阅读场景不适合大段代码和审计式标题",
            suggestion="压缩非必要代码块（保留关键片段与说明），小标题改成读者能看懂的问题或结论；不得删除关键证据",
        ))

    # 4) 无意义的「素材不足/证据缺失」
    gap_phrases: list[str] = []
    for pattern in _MATERIAL_GAP_PATTERNS:
        for match in pattern.finditer(text):
            snippet = match.group(0)
            if snippet not in gap_phrases:
                gap_phrases.append(snippet)
    checks["material_gap_phrases"] = gap_phrases
    if gap_phrases:
        issues.append(_wechat_issue(
            "wechat_material_gap_phrase",
            "公众号出现无意义的「素材不足/证据缺失」表述：" + "、".join(gap_phrases[:3]),
            section="正文",
            excerpt=gap_phrases[0],
            reason="这类表述对读者没有价值，应改为明确的能力边界或直接删除",
            suggestion="把素材不足改成读者能理解的限制说明（如「官方未公布测试条件」），或删除无信息量的缺口描述",
        ))

    # 5) 读者收益
    ending_region = text[-max(200, int(len(text) * 0.25)):] if text else ""
    payoff_hit = any(marker in ending_region for marker in _PAYOFF_MARKERS) or any(
        marker in text for marker in ("适合", "不适合", "下一步", "先试", "你可以")
    )
    checks["reader_payoff"] = {"present": payoff_hit}
    if text and not payoff_hit:
        issues.append(_wechat_issue(
            "wechat_reader_payoff_missing",
            "公众号没有明确写出读者收益：读者读完不知道该判断什么或下一步做什么",
            section="结尾",
            excerpt=ending_region[:140],
            reason="公众号文章需要让读者拿到具体判断、方法或行动建议",
            suggestion="在结尾或关键章节明确写出读者能拿走的判断（谁适合、什么时候用、下一步核对什么）",
        ))

    # 6) 作者自己的判断
    judgment_hit = any(marker in text for marker in _JUDGMENT_MARKERS)
    checks["author_judgment"] = {"present": judgment_hit}
    if text and not judgment_hit:
        issues.append(_wechat_issue(
            "wechat_author_judgment_missing",
            "公众号缺少作者自己的判断，读起来像中性资料复述",
            section="全文",
            excerpt=paragraphs[0]["text"][:140] if paragraphs else text[:140],
            reason="公众号读者期待作者给出明确判断，而不是只罗列信息",
            suggestion="在关键结论处写出作者判断（值得/不值得、适合谁、先等等），并说明依据；不得编造素材外事实",
        ))

    # 7) 重复观点
    repetition = repetition or {}
    degree = float(repetition.get("degree") or 0)
    repeated_conclusions = repetition.get("repeated_conclusions") or []
    checks["repetition"] = {"degree": degree, "repeated_conclusions": len(repeated_conclusions)}
    if degree >= 45 or len(repeated_conclusions) >= 2:
        first_conclusion = (
            (repeated_conclusions[0] or {}).get("text")
            if repeated_conclusions and isinstance(repeated_conclusions[0], dict)
            else ""
        )
        issues.append(_wechat_issue(
            "wechat_repeated_points",
            f"公众号重复观点偏多（章节重复度 {degree}%，重复结论 {len(repeated_conclusions)} 处）",
            section="全文",
            excerpt=str(first_conclusion)[:140],
            reason="同一观点反复出现会降低阅读体验与信息密度",
            suggestion="合并重复论述，每个观点只在一处讲透；保留唯一承载事实的段落",
        ))

    # 8) 结尾是否有明确观点与行动建议
    last_paragraph = _last_content_paragraph(text)
    ending_ok = bool(last_paragraph) and any(marker in last_paragraph for marker in _ENDING_ACTION_MARKERS)
    checks["ending"] = {"ok": ending_ok, "excerpt": last_paragraph[:140]}
    if text and last_paragraph and not ending_ok:
        issues.append(_wechat_issue(
            "wechat_ending_weak",
            "公众号结尾缺少明确观点或行动建议",
            section="结尾",
            excerpt=last_paragraph[:140],
            reason="结尾停在事实或资料说明上，读者不知道下一步做什么",
            suggestion="结尾明确给出观点与行动建议（谁适合、谁先等等、下一步核对什么），不要空泛升华",
        ))

    penalty = sum(15 if issue.get("must_fix") else 5 for issue in issues)
    score = round(max(0.0, 100.0 - penalty), 1)
    metrics = {
        "paragraph_count": len(paragraphs),
        "max_paragraph_chars": max(lengths) if lengths else 0,
        "long_paragraph_count": len(long_items),
        "max_consecutive_long": max_run,
        "source_path_mentions": len(path_hits),
        "code_block_ratio": code_ratio,
        "material_gap_phrases": len(gap_phrases),
        "hook_present": hook_ok,
        "payoff_present": payoff_hit,
        "judgment_present": judgment_hit,
        "ending_ok": ending_ok,
        "issues": len(issues),
        "must_fix": sum(1 for issue in issues if issue.get("must_fix")),
    }
    report = {
        "applicable": True,
        "platform": key,
        "platform_label": profile["label"],
        "article_type": str(article_type or ""),
        "independent_from_fact_review": True,
        "ok": not any(issue.get("must_fix") for issue in issues),
        "score": score,
        "issues": issues,
        "metrics": metrics,
        "checks": checks,
        "sections": _json_safe_sections(sections),
    }
    return report, issues


__all__ = [
    "PLATFORM_GENERIC",
    "PLATFORM_WECHAT",
    "PLATFORM_TWITTER",
    "PLATFORM_WORDPRESS",
    "normalize_platform",
    "is_wechat_platform",
    "platform_style_profile_for",
    "render_platform_style_guidance",
    "render_platform_quality_checks",
    "platform_style_polish_overlay",
    "analyze_platform_reading_experience",
]
