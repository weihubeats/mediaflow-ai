"""作者表达模板复用与 AI 套话模式检测（确定性，不依赖关键词黑名单）。

设计目标（对应「作者风格学习与写作润色机制优化」）：
- 识别的是**句式框架**而不是单个词：例如「这也是我把它放在……的原因」「我的判断是……」
  「现阶段把它当作……」等带槽位的句式，单次出现属于正常表达，不判问题；
- 同一篇文章内重复使用同一句式框架 / 同一句首 / 同一句尾，才提示「篇内重复」；
- 近期多篇文章反复出现相同开头、过渡句、结尾或句式框架，才提示「跨篇复用」；
- 只输出位置、重复次数与改写建议，不自动删除或改写内容；去 AI 味 / 风格润色阶段由模型
  结合上下文处理，且不得删除事实、数字、代码与作者原有技术判断；
- 另设网络热词 / 夸张表达检查，防止为了口语化把技术文章写成营销软文。

历史文章只用于比较「模式是否重复」，渲染给 Prompt 的提醒不包含任何历史文章原句。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

# ---- 句式框架目录（带槽位，不是纯关键词黑名单） ----

TEMPLATE_FRAMES: tuple[dict[str, str], ...] = (
    {
        "key": "judgment_announcement",
        "label": "判断宣告式（我的判断是/我的看法是）",
        "category": "SENTENCE",
        "pattern": r"我的(?:判断|看法|观点|结论|建议|理解)是",
        "suggestion": "直接写判断本身，不必先宣告「我的判断是」",
    },
    {
        "key": "reason_placement",
        "label": "归因强调式（这也是我把它放在……的原因）",
        "category": "SENTENCE",
        "pattern": r"这也是我(?:把它|把它放|把它留|把它排|会把它)?[^。！？!?\n]{0,20}的原因",
        "suggestion": "直接说明原因或适用条件，不必用「这也是我把它放在……的原因」收束",
    },
    {
        "key": "soft_negation",
        "label": "否定缓冲式（这并不表示……不能用）",
        "category": "SENTENCE",
        "pattern": (
            r"这并不(?:表示|代表|意味|说明)[^。！？!?\n]{0,18}"
            r"(?:不能用|不可用|没用|不行|不适合|不好|不能做|不重要)"
        ),
        "suggestion": "直接写清限制条件与仍然适用的场景，不必先否定再缓冲",
    },
    {
        "key": "next_step_frame",
        "label": "下一步宣告式（下一步很具体/很简单）",
        "category": "SENTENCE",
        "pattern": r"下一步[^。！？!?\n]{0,10}(?:很具体|很简单|很清晰|很清楚|并不复杂|其实很清楚)",
        "suggestion": "直接给出下一步动作，不用先评价「下一步很具体」",
    },
    {
        "key": "stage_positioning",
        "label": "阶段定位式（现阶段把它当作……）",
        "category": "SENTENCE",
        "pattern": r"现阶段(?:把|可以|先|更适合|不妨)?[^。！？!?\n]{0,14}(?:当作|看成|视为|定位成|当成)",
        "suggestion": "直接说明当前阶段能做什么、边界在哪，不必套用「现阶段把它当作……」",
    },
    {
        "key": "filler_opener",
        "label": "填充式口语开头（说白了/老实说/讲真）",
        "category": "WORDING",
        "pattern": r"(?:说白了|老实说|讲真|说实在的|坦白讲|直白地说)[，,：:]?",
        "suggestion": "删掉填充词直接说内容；同一篇不要反复用同一个口语开头",
    },
    {
        "key": "notice_filler",
        "label": "提示语（值得注意的是/不难发现）",
        "category": "WORDING",
        "pattern": r"(?:值得注意的是|值得一提的是|不难发现|由此可见|毋庸置疑)",
        "suggestion": "直接删掉提示语，让事实和依据自己说话",
    },
    {
        "key": "essence_frame",
        "label": "本质/换言句式（真正的……是/本质上/换句话说）",
        "category": "SENTENCE",
        "pattern": r"(?:真正的[^。！？!?\n]{1,12}(?:是|在于)|本质上[，,是]|核心逻辑在于|换句话说|归根结底)",
        "suggestion": "直接陈述机制或结论，少用「本质上/换句话说」反复转述",
    },
    {
        "key": "contrast_frame",
        "label": "对仗转折式（不是……而是/与其说……不如说）",
        "category": "SENTENCE",
        "pattern": (
            r"(?:不是[^。！？!?\n]{1,16}而是|与其说[^。！？!?\n]{1,16}不如说|"
            r"不仅[^。！？!?\n]{1,16}更是|并不在于[^。！？!?\n]{1,12}而在于)"
        ),
        "suggestion": "改成直接陈述；同一篇文章不要反复使用对仗转折句",
    },
    {
        "key": "takeaway_frame",
        "label": "要点提示式（这里的关键在于/更准确地说）",
        "category": "SENTENCE",
        "pattern": r"(?:这里(?:的|有个)?(?:关键|重点|问题|核心)在于|更准确地说|坦率地讲|客观地说)",
        "suggestion": "直接写关键点或判断，不必用提示式开场",
    },
)

_COMPILED_FRAMES = tuple(
    (item, re.compile(item["pattern"])) for item in TEMPLATE_FRAMES
)

# 无意义网络热词 / 夸张表达（仅安全护栏，不是 AI 套话的主要识别方式）
SLANG_EXAGGERATION_TERMS: tuple[str, ...] = (
    "绝绝子", "yyds", "YYDS", "awsl", "xswl", "泰裤辣", "尊嘟假嘟",
    "炸裂", "王炸", "封神", "逆天", "爆杀", "杀疯了", "狠狠拿捏", "直接起飞",
    "天花板", "吊打", "秒杀全场", "遥遥领先", "史上最强", "颠覆一切",
)

_HEADING_RE = re.compile(r"^#{1,6}\s+")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_URL_RE = re.compile(r"https?://[^\s)\]}>\"']+")
_ENTITY_RE = re.compile(
    r"\d[\d,]*(?:\.\d+)?(?:%|万|亿|GB|MB|KB|ms|s|倍|元)?"
    r"|[A-Za-z][A-Za-z0-9_./:-]{2,}"
    r"|[“\"「『][^”\"」』\n]{1,20}[”\"」』]"
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])")
_LEADING_CONNECTIVE_RE = re.compile(
    r"^(?:不过|但是|然而|其实|所以|因此|而且|另外|同时|接下来|换句话说|更重要的是|"
    r"除此之外|另一方面|与此同时|说到底|总之|综上|首先|其次|最后)[，,：:]?"
)
_TRANSITION_OPENERS = (
    "接下来", "下面", "先看", "再看", "不过", "但是", "然而", "所以", "因此",
    "换句话说", "更重要的是", "除此之外", "另一方面", "与此同时", "说到这里",
    "回到", "先从", "先看", "总之", "综上", "说到底",
)
_OPENING_TYPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("question", re.compile(r"[？?]")),
    ("data", re.compile(r"\d")),
    ("scenario", re.compile(r"最近|当.{1,16}时|如果你|场景|在使用|面对|我在|你是不是")),
    ("judgment", re.compile(r"我认为|我的判断|我更倾向|问题在于|关键在于|值得|不值得|适合|不适合")),
)
_ENDING_TYPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("question", re.compile(r"[？?]")),
    ("outlook", re.compile(r"下一步|未来|接下来|值得观察|继续观察|仍待|待验证|尚未|上线前")),
    ("summary", re.compile(r"总之|综上|总的来说|归根结底|总的来说")),
    ("judgment", re.compile(r"适合|不适合|建议|判断|取舍|边界|更值得|先试|先验证|取决于")),
)


# ---------------------------------------------------------------------------
# 基础文本工具
# ---------------------------------------------------------------------------


def _iter_prose_lines(content: str) -> list[tuple[int, str]]:
    """返回非代码块、非标题、非 ::: 标记的正文行 (line_no, text)。"""
    lines: list[tuple[int, str]] = []
    in_fence = False
    fence_marker = ""
    for idx, raw in enumerate((content or "").splitlines(), start=1):
        stripped = raw.strip()
        if in_fence:
            if stripped.startswith(fence_marker) and set(stripped) == {fence_marker[0]}:
                in_fence = False
            continue
        if _FENCE_RE.match(raw):
            in_fence = True
            fence_marker = raw.strip()[:3]
            continue
        if not stripped or _HEADING_RE.match(stripped) or stripped.startswith(":::"):
            continue
        lines.append((idx, raw))
    return lines


def _iter_sentences(content: str) -> list[dict[str, Any]]:
    """按行拆分句子并保留行号（跳过代码块/标题/围栏标记）。"""
    result: list[dict[str, Any]] = []
    for line_no, line in _iter_prose_lines(content):
        text = line.strip()
        if not text:
            continue
        # 列表/引用前缀去掉后再判断句式
        cleaned = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)、]\s+|>\s*)", "", text)
        for part in _SENTENCE_SPLIT_RE.split(cleaned):
            sentence = part.strip()
            if len(re.sub(r"\s+", "", sentence)) >= 6:
                result.append({"line": line_no, "text": sentence})
    return result


def _paragraphs(content: str) -> list[tuple[int, str]]:
    """正文段落（含起始行号），用于开头/结尾/段落首句分析。"""
    result: list[tuple[int, str]] = []
    buffer: list[str] = []
    start_line = 0
    in_fence = False
    fence_marker = ""

    def flush() -> None:
        nonlocal buffer
        text = " ".join(buffer).strip()
        if text:
            result.append((start_line, text))
        buffer = []

    for idx, raw in enumerate((content or "").splitlines(), start=1):
        stripped = raw.strip()
        if in_fence:
            if stripped.startswith(fence_marker) and set(stripped) == {fence_marker[0]}:
                in_fence = False
            continue
        if _FENCE_RE.match(raw):
            flush()
            in_fence = True
            fence_marker = raw.strip()[:3]
            continue
        if not stripped:
            flush()
            continue
        if _HEADING_RE.match(stripped) or stripped.startswith(":::"):
            flush()
            continue
        if not buffer:
            start_line = idx
        buffer.append(stripped)
    flush()
    return result


def mask_entities(text: str) -> str:
    """把数字、英文标识符、代码、URL、引号内容替换为占位符，保留中文骨架。"""
    value = _URL_RE.sub("§U", text or "")
    value = _INLINE_CODE_RE.sub("§C", value)
    value = _ENTITY_RE.sub("§E", value)
    value = re.sub(r"[，,。！？!?；;：:、（）()\[\]【】《》“”\"'「」『』\s]", "", value)
    return value


def _unify_placeholders(text: str) -> str:
    value = re.sub(r"§[EUC]", "§", text or "")
    return re.sub(r"(?:这个|那个|这款|那款|这种|那种|这些|那些|它|他们|她们)", "§示", value)


def _frame_key(sentence: str, width: int = 6) -> str:
    """句首骨架：去实体 + 去连接词后取前 width 个字符。"""
    skeleton = _unify_placeholders(mask_entities(sentence))
    skeleton = _LEADING_CONNECTIVE_RE.sub("", skeleton)
    return skeleton[:width] if len(skeleton) >= width else ""


def _sentence_skeleton(sentence: str) -> str:
    skeleton = _unify_placeholders(mask_entities(sentence))
    skeleton = _LEADING_CONNECTIVE_RE.sub("", skeleton)
    return skeleton


def _bigrams(text: str) -> set[str]:
    clean = re.sub(r"\s+", "", text or "")
    return {clean[i : i + 2] for i in range(len(clean) - 1)}


def _similar(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if left == right:
        return True
    if min(len(left), len(right)) < 6:
        return False
    a, b = _bigrams(left), _bigrams(right)
    if not a or not b:
        return False
    return len(a & b) / min(len(a), len(b)) >= 0.72


# ---------------------------------------------------------------------------
# 1. 句式框架（篇内 / 跨篇复用）
# ---------------------------------------------------------------------------


def find_template_frames(content: str) -> list[dict[str, Any]]:
    """扫描带槽位的句式框架命中（单次命中只是事实记录，不直接判问题）。"""
    hits: list[dict[str, Any]] = []
    for sentence in _iter_sentences(content):
        text = sentence["text"]
        for item, pattern in _COMPILED_FRAMES:
            match = pattern.search(text)
            if not match:
                continue
            hits.append({
                "key": item["key"],
                "label": item["label"],
                "category": item["category"],
                "suggestion": item["suggestion"],
                "line": sentence["line"],
                "excerpt": match.group(0)[:60],
                "sentence": text[:120],
            })
    return hits


def detect_template_expressions(
    content: str,
    *,
    recent_profiles: list[dict[str, Any]] | None = None,
    min_recent_reuse: int = 2,
) -> dict[str, Any]:
    """句式框架重复检测：单次出现不判问题，篇内重复 / 近期多篇复用才提示。"""
    hits = find_template_frames(content)
    by_key: dict[str, list[dict[str, Any]]] = {}
    for hit in hits:
        by_key.setdefault(hit["key"], []).append(hit)
    recent_total = len(recent_profiles or [])
    recent_key_counts: Counter[str] = Counter()
    for profile in recent_profiles or []:
        if not isinstance(profile, dict):
            continue
        for key in profile.get("template_keys") or []:
            recent_key_counts[str(key)] += 1

    issues: list[dict[str, Any]] = []
    for key, items in by_key.items():
        first = items[0]
        count = len(items)
        recent_count = recent_key_counts.get(key, 0)
        if count >= 2:
            issues.append({
                "kind": "within_article_template_reuse",
                "pattern_key": key,
                "label": first["label"],
                "category": first["category"],
                "count": count,
                "recent_count": recent_count,
                "lines": [item["line"] for item in items],
                "excerpts": [item["excerpt"] for item in items][:4],
                "severity": 2,
                "message": (
                    f"同一句式框架「{first['label']}」在本文重复出现 {count} 次，"
                    "读起来像固定模板"
                ),
                "suggestion": first["suggestion"],
            })
        if recent_count >= min_recent_reuse:
            issues.append({
                "kind": "cross_article_template_reuse",
                "pattern_key": key,
                "label": first["label"],
                "category": first["category"],
                "count": count,
                "recent_count": recent_count,
                "recent_total": recent_total,
                "lines": [item["line"] for item in items],
                "excerpts": [item["excerpt"] for item in items][:2],
                "severity": 2,
                "message": (
                    f"句式框架「{first['label']}」在近期 {recent_count}/{recent_total} 篇文章中"
                    "反复出现，已接近固定口头禅"
                ),
                "suggestion": first["suggestion"],
            })
    return {
        "hits": hits,
        "issues": issues,
        "pattern_counts": {key: len(items) for key, items in by_key.items()},
        "recent_template_counts": dict(recent_key_counts),
        "ok": not issues,
    }


# ---------------------------------------------------------------------------
# 2. 篇内重复句式（句首 / 句尾 / 整体骨架）
# ---------------------------------------------------------------------------


def detect_repeated_sentence_patterns(
    content: str,
    *,
    min_openers: int = 2,
    min_skeletons: int = 2,
) -> dict[str, Any]:
    """检测同一篇文章内部重复使用的句首、句尾与整体句式骨架。

    不依赖固定词表：先把数字/英文/代码/引号内容屏蔽成占位符，再比较骨架。
    过短或常见的句首（如「这个方法」）不判问题，避免把正常中文表达当模板。
    """
    sentences = _iter_sentences(content)
    opening_counts: dict[str, list[dict[str, Any]]] = {}
    ending_counts: dict[str, list[dict[str, Any]]] = {}
    skeleton_counts: dict[str, list[dict[str, Any]]] = {}
    for sentence in sentences:
        text = sentence["text"]
        compact = re.sub(r"\s+", "", text)
        if len(compact) < 12:
            continue
        opening = _frame_key(text, 4)
        if opening:
            opening_counts.setdefault(opening, []).append(sentence)
        skeleton = _sentence_skeleton(text)
        if len(skeleton) >= 10:
            skeleton_counts.setdefault(skeleton, []).append(sentence)
        masked = mask_entities(text)
        if len(masked) >= 12:
            ending_counts.setdefault(masked[-6:], []).append(sentence)

    issues: list[dict[str, Any]] = []
    for opening, items in opening_counts.items():
        if len(items) < min_openers:
            continue
        issues.append({
            "kind": "repeated_sentence_opening",
            "frame": opening,
            "count": len(items),
            "lines": [item["line"] for item in items],
            "excerpts": [item["text"][:50] for item in items][:3],
            "severity": 2,
            "message": f"有 {len(items)} 个句子使用相同句首结构（骨架「{opening}」）",
            "suggestion": "变换句首或直接切入事实，避免每段都从同一种句式起手",
        })
    for skeleton, items in skeleton_counts.items():
        if len(items) < min_skeletons:
            continue
        issues.append({
            "kind": "repeated_sentence_skeleton",
            "frame": skeleton[:20],
            "count": len(items),
            "lines": [item["line"] for item in items],
            "excerpts": [item["text"][:50] for item in items][:3],
            "severity": 2,
            "message": f"有 {len(items)} 个句子结构几乎完全相同（屏蔽实体后骨架一致）",
            "suggestion": "只保留一句最合适的，其余改成不同的句式或直接陈述",
        })
    for ending, items in ending_counts.items():
        if len(items) < 3:
            continue
        issues.append({
            "kind": "repeated_sentence_ending",
            "frame": ending,
            "count": len(items),
            "lines": [item["line"] for item in items],
            "excerpts": [item["text"][-40:] for item in items][:3],
            "severity": 1,
            "message": f"有 {len(items)} 个句子使用相同句尾结构（「{ending}」）",
            "suggestion": "换一种收束方式，避免句尾反复落在同一个短语上",
        })
    # 按严重度与重复次数排序，限制输出量
    issues.sort(key=lambda item: (item["severity"], item["count"]), reverse=True)
    return {
        "sentence_count": len(sentences),
        "issues": issues[:8],
        "ok": not issues,
    }


# ---------------------------------------------------------------------------
# 3. 近期文章开头 / 过渡 / 结尾复用
# ---------------------------------------------------------------------------


def _first_sentence(paragraph: str) -> str:
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(paragraph or "") if p.strip()]
    return parts[0] if parts else ""


def _last_sentence(paragraph: str) -> str:
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(paragraph or "") if p.strip()]
    return parts[-1] if parts else ""


def _classify_opening_type(sentence: str) -> str:
    text = (sentence or "")[:120]
    for kind, pattern in _OPENING_TYPES:
        if pattern.search(text):
            return kind
    return "statement"


def _classify_ending_type(sentence: str) -> str:
    text = (sentence or "")[-160:]
    for kind, pattern in _ENDING_TYPES:
        if pattern.search(text):
            return kind
    return "statement"


def _is_transition_sentence(sentence: str) -> bool:
    text = (sentence or "").strip()
    if not text:
        return False
    if any(text.startswith(opener) for opener in _TRANSITION_OPENERS):
        return True
    return bool(
        re.match(
            r"^(?:首先|其次|再次|最后|此外|同时|另外|接下来|然后|不过|但是|然而|所以|因此)",
            text,
        )
    )


def extract_article_voice_profile(content: str) -> dict[str, Any]:
    """抽取用于跨篇比较的轻量表达画像（只保留骨架，不保存历史文章原句）。"""
    paragraphs = _paragraphs(content)
    text = content or ""
    opening_sentence = _first_sentence(paragraphs[0][1]) if paragraphs else ""
    ending_sentence = _last_sentence(paragraphs[-1][1]) if paragraphs else ""
    transitions: list[str] = []
    for _line, paragraph in paragraphs:
        first = _first_sentence(paragraph)
        if _is_transition_sentence(first):
            skeleton = _unify_placeholders(mask_entities(first))[:8]
            if skeleton:
                transitions.append(skeleton)
    # 章节/段落首句也常承担过渡作用：记录每段首句骨架，用于检测「每段同一种起手」
    paragraph_openings: list[str] = []
    for _line, paragraph in paragraphs:
        skeleton = _sentence_skeleton(_first_sentence(paragraph))[:36]
        if len(skeleton) >= 6:
            paragraph_openings.append(skeleton)
    headings = [
        line.strip() for line in text.splitlines() if _HEADING_RE.match(line.strip())
    ]
    sentences = _iter_sentences(content)
    sentence_lengths = [
        len(re.sub(r"\s+", "", item["text"])) for item in sentences if item["text"]
    ]
    paragraph_lengths = [
        len(re.sub(r"\s+", "", paragraph)) for _line, paragraph in paragraphs
    ]
    template_keys = sorted({hit["key"] for hit in find_template_frames(content)})
    return {
        "opening": {
            "type": _classify_opening_type(opening_sentence),
            "frame": _sentence_skeleton(opening_sentence)[:48],
        },
        "ending": {
            "type": _classify_ending_type(ending_sentence),
            "frame": _sentence_skeleton(ending_sentence)[:48],
        },
        "transitions": transitions[:8],
        "paragraph_openings": paragraph_openings[:12],
        "template_keys": template_keys,
        "heading_question_ratio": (
            round(sum(1 for h in headings if "？" in h or "?" in h) / len(headings), 2)
            if headings
            else 0.0
        ),
        "avg_sentence_len": (
            round(sum(sentence_lengths) / len(sentence_lengths), 1)
            if sentence_lengths
            else 0.0
        ),
        "avg_paragraph_len": (
            round(sum(paragraph_lengths) / len(paragraph_lengths), 1)
            if paragraph_lengths
            else 0.0
        ),
    }


def _normalize_profiles(
    recent_profiles: list[dict[str, Any]] | None,
    recent_contents: list[str] | None,
) -> list[dict[str, Any]]:
    profiles: list[dict[str, Any]] = []
    for item in recent_profiles or []:
        if isinstance(item, dict) and item.get("opening"):
            profiles.append(item)
    for content in recent_contents or []:
        if isinstance(content, str) and content.strip():
            profiles.append(extract_article_voice_profile(content))
    return profiles


def detect_cross_article_reuse(
    content: str | None = None,
    *,
    current_profile: dict[str, Any] | None = None,
    recent_profiles: list[dict[str, Any]] | None = None,
    recent_contents: list[str] | None = None,
    min_recent: int = 2,
) -> dict[str, Any]:
    """检测当前文章是否与近期文章过度复用相同开头、过渡句或结尾。

    只在「近期至少 2 篇文章」都出现相同模式时判为复用；历史文章只用于比较，
    结果中不返回历史原句。
    """
    profile = current_profile or extract_article_voice_profile(content or "")
    recent = _normalize_profiles(recent_profiles, recent_contents)
    recent_total = len(recent)
    issues: list[dict[str, Any]] = []
    if recent_total < min_recent:
        return {
            "ok": True,
            "issues": [],
            "recent_total": recent_total,
            "current_profile": profile,
        }

    def _shared_count(getter) -> tuple[int, list[int]]:
        matched: list[int] = []
        for index, item in enumerate(recent):
            if _similar(getter(profile), getter(item)):
                matched.append(index)
        return len(matched), matched

    opening_count, _ = _shared_count(
        lambda p: (p.get("opening") or {}).get("frame", "")
    )
    if opening_count >= min_recent:
        issues.append({
            "kind": "opening_reuse",
            "count": opening_count,
            "recent_total": recent_total,
            "severity": 2,
            "message": (
                f"开头句式与近期 {opening_count}/{recent_total} 篇文章高度相似"
                f"（开头类型：{(profile.get('opening') or {}).get('type', 'statement')}）"
            ),
            "suggestion": "换一种开头切入方式（场景/问题/数据/判断任选其一，但不要沿用近期同一套起手句）",
        })
    ending_count, _ = _shared_count(
        lambda p: (p.get("ending") or {}).get("frame", "")
    )
    if ending_count >= min_recent:
        issues.append({
            "kind": "ending_reuse",
            "count": ending_count,
            "recent_total": recent_total,
            "severity": 2,
            "message": f"结尾句式与近期 {ending_count}/{recent_total} 篇文章高度相似",
            "suggestion": "换一种收束方式（具体检查项/新的取舍判断/适用边界），不要机械复用近期同一句总结",
        })
    # 过渡句：当前每个过渡骨架在近期文章中出现于 >=2 篇
    transition_hits: list[dict[str, Any]] = []
    seen_frames: set[str] = set()
    for frame in profile.get("transitions") or []:
        if frame in seen_frames:
            continue
        seen_frames.add(frame)
        count = sum(
            1 for item in recent
            if any(_similar(frame, other) for other in (item.get("transitions") or []))
        )
        if count >= min_recent:
            transition_hits.append({"frame": frame, "count": count})
    if transition_hits:
        issues.append({
            "kind": "transition_reuse",
            "count": len(transition_hits),
            "recent_total": recent_total,
            "severity": 1,
            "message": (
                f"有 {len(transition_hits)} 处过渡句与近期文章重复出现相同套路"
            ),
            "suggestion": "删掉固定过渡句，直接用每节要回答的问题或新事实推进",
        })
    # 段落起手句跨篇复用（每段开头都用同一种骨架）
    opening_frame_reuse = 0
    for frame in profile.get("paragraph_openings") or []:
        count = sum(
            1 for item in recent
            if any(_similar(frame, other) for other in (item.get("paragraph_openings") or []))
        )
        if count >= min_recent:
            opening_frame_reuse += 1
    if opening_frame_reuse >= max(2, min_recent):
        issues.append({
            "kind": "paragraph_opening_reuse",
            "count": opening_frame_reuse,
            "recent_total": recent_total,
            "severity": 1,
            "message": (
                f"有 {opening_frame_reuse} 个段落起手句与近期文章结构相似，段落组织可能过于固定"
            ),
            "suggestion": "调整段落组织：有的段落直接给事实，有的段落先给判断，不要每段都同一种起手",
        })
    return {
        "ok": not issues,
        "issues": issues,
        "recent_total": recent_total,
        "current_profile": profile,
    }


# ---------------------------------------------------------------------------
# 4. 网络热词 / 夸张表达护栏
# ---------------------------------------------------------------------------


def detect_slang_exaggeration(content: str) -> dict[str, Any]:
    """检测无意义网络热词与夸张表达（只提示，不自动删除技术判断）。"""
    occurrences: list[dict[str, Any]] = []
    for sentence in _iter_sentences(content):
        text = sentence["text"]
        for term in SLANG_EXAGGERATION_TERMS:
            if term in text:
                occurrences.append({
                    "term": term,
                    "line": sentence["line"],
                    "excerpt": text[:80],
                })
    issues: list[dict[str, Any]] = []
    if occurrences:
        terms = list(dict.fromkeys(item["term"] for item in occurrences))
        issues.append({
            "kind": "slang_exaggeration",
            "terms": terms,
            "count": len(occurrences),
            "lines": [item["line"] for item in occurrences][:8],
            "excerpts": [item["excerpt"] for item in occurrences][:3],
            "severity": 2,
            "message": "出现网络热词或夸张表达：" + "、".join(terms[:5]),
            "suggestion": "换成具体事实、数据或克制的判断；保留作者原有技术表达能力，不要用热词制造口语化",
        })
    return {"ok": not issues, "issues": issues, "occurrences": occurrences[:12]}


# ---------------------------------------------------------------------------
# 5. 汇总报告与 Prompt 渲染
# ---------------------------------------------------------------------------


def build_style_guard_report(
    content: str,
    *,
    recent_profiles: list[dict[str, Any]] | None = None,
    recent_contents: list[str] | None = None,
    article_type: str = "",
) -> dict[str, Any]:
    """组合篇内模板复用、重复句式、跨篇复用、热词夸张检查。"""
    profiles = _normalize_profiles(recent_profiles, recent_contents)
    template_report = detect_template_expressions(content, recent_profiles=profiles)
    repeated_report = detect_repeated_sentence_patterns(content)
    reuse_report = detect_cross_article_reuse(
        content, recent_profiles=profiles
    )
    slang_report = detect_slang_exaggeration(content)

    issues: list[dict[str, Any]] = []
    for item in template_report.get("issues") or []:
        issues.append(item)
    for item in repeated_report.get("issues") or []:
        issues.append(item)
    for item in reuse_report.get("issues") or []:
        issues.append(item)
    for item in slang_report.get("issues") or []:
        issues.append(item)
    # 按严重度稳定排序
    issues.sort(key=lambda item: int(item.get("severity") or 1), reverse=True)
    return {
        "ok": not issues,
        "article_type": article_type or "",
        "issues": issues,
        "template_expressions": template_report,
        "repeated_sentence_patterns": repeated_report,
        "cross_article_reuse": reuse_report,
        "slang_exaggeration": slang_report,
        "metrics": {
            "issue_count": len(issues),
            "within_article_template_issues": sum(
                1 for i in template_report.get("issues") or []
                if i.get("kind") == "within_article_template_reuse"
            ),
            "cross_article_template_issues": sum(
                1 for i in template_report.get("issues") or []
                if i.get("kind") == "cross_article_template_reuse"
            ),
            "repeated_sentence_issues": len(repeated_report.get("issues") or []),
            "cross_article_voice_issues": len(reuse_report.get("issues") or []),
            "slang_issues": len(slang_report.get("issues") or []),
            "recent_articles_checked": reuse_report.get("recent_total", 0),
        },
    }


def render_style_guard_guidance(report: dict[str, Any] | None, *, max_chars: int = 900) -> str:
    """把检查结果渲染成 Prompt 可读的改写提醒（不包含历史文章原句）。"""
    if not isinstance(report, dict) or not report.get("issues"):
        return ""
    lines = [
        "【模板化表达与近期复用提醒（只调整重复句式，不改事实、数字、代码与作者原有技术判断）】"
    ]
    for issue in (report.get("issues") or [])[:8]:
        message = str(issue.get("message") or "").strip()
        suggestion = str(issue.get("suggestion") or "").strip()
        if not message:
            continue
        lines.append(f"- {message}；处理：{suggestion or '换一种更直接的说法'}")
    lines.append(
        "注意：这些表达单次出现本身没有问题，只有重复/近期复用才需要改写；"
        "不要为了口语化加入网络热词或夸张表达，也不要删除作者的技术判断与限定。"
    )
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 1].rstrip() + "…"
    return text


def summarize_recent_patterns(
    recent_contents: list[str] | None = None,
    *,
    recent_profiles: list[dict[str, Any]] | None = None,
    min_reuse: int = 2,
) -> dict[str, Any]:
    """汇总近期文章常见开头/结尾/过渡/句式框架（写作前避免复用，不保存原句）。"""
    profiles = _normalize_profiles(recent_profiles, recent_contents)
    total = len(profiles)
    opening_types = Counter(
        str((p.get("opening") or {}).get("type") or "statement") for p in profiles
    )
    ending_types = Counter(
        str((p.get("ending") or {}).get("type") or "statement") for p in profiles
    )
    template_counts: Counter[str] = Counter()
    for profile in profiles:
        for key in profile.get("template_keys") or []:
            template_counts[str(key)] += 1
    label_map = {item["key"]: item["label"] for item in TEMPLATE_FRAMES}
    repeated_templates = [
        {
            "key": key,
            "label": label_map.get(key, key),
            "count": count,
        }
        for key, count in template_counts.most_common()
        if count >= min_reuse
    ]
    repeated_openings = [
        {"type": kind, "count": count}
        for kind, count in opening_types.most_common()
        if count >= min_reuse
    ]
    repeated_endings = [
        {"type": kind, "count": count}
        for kind, count in ending_types.most_common()
        if count >= min_reuse
    ]
    return {
        "recent_total": total,
        "repeated_templates": repeated_templates,
        "repeated_opening_types": repeated_openings,
        "repeated_ending_types": repeated_endings,
    }


_OPENING_TYPE_LABELS = {
    "question": "问题/疑问式",
    "data": "数据/事实式",
    "scenario": "场景/处境式",
    "judgment": "判断/观点式",
    "statement": "陈述背景式",
}
_ENDING_TYPE_LABELS = {
    "question": "开放问题式",
    "outlook": "后续观察式",
    "summary": "总结式",
    "judgment": "判断/边界式",
    "statement": "事实结论式",
}


def render_recent_patterns_guidance(summary: dict[str, Any] | None, *, max_chars: int = 600) -> str:
    """把近期文章重复模式渲染为「避免复用」提醒；只描述模式类型，不引用原句。"""
    if not isinstance(summary, dict) or int(summary.get("recent_total") or 0) < 2:
        return ""
    total = int(summary.get("recent_total") or 0)
    lines: list[str] = []
    for item in summary.get("repeated_opening_types") or []:
        label = _OPENING_TYPE_LABELS.get(item.get("type"), item.get("type"))
        lines.append(
            f"- 近期 {total} 篇中有 {item.get('count')} 篇使用「{label}」开头；"
            "本篇换一种切入方式，不要沿用同一套开头句式"
        )
    for item in summary.get("repeated_ending_types") or []:
        label = _ENDING_TYPE_LABELS.get(item.get("type"), item.get("type"))
        lines.append(
            f"- 近期 {total} 篇中有 {item.get('count')} 篇使用「{label}」结尾；"
            "本篇换一种收束方式（新的取舍判断或具体检查项），不要机械复述"
        )
    if summary.get("repeated_templates"):
        labels = "、".join(
            f"{item.get('label')}（{item.get('count')}/{total} 篇）"
            for item in summary["repeated_templates"][:6]
        )
        lines.append(
            "- 近期反复使用的句式框架：" + labels
            + "；本篇全文每个框架最多用一次，能不用就不用"
        )
    if not lines:
        return ""
    text = (
        "【近期文章表达复用提醒（只避免重复套路，禁止照抄历史文章原句）】\n"
        + "\n".join(lines)
        + "\n以上只限制「套用同一模板」，不限制作者正常的表达习惯；当前文章类型与内容优先。"
    )
    if len(text) > max_chars:
        text = text[: max_chars - 1].rstrip() + "…"
    return text


__all__ = [
    "TEMPLATE_FRAMES",
    "SLANG_EXAGGERATION_TERMS",
    "find_template_frames",
    "detect_template_expressions",
    "detect_repeated_sentence_patterns",
    "extract_article_voice_profile",
    "detect_cross_article_reuse",
    "detect_slang_exaggeration",
    "build_style_guard_report",
    "render_style_guard_guidance",
    "summarize_recent_patterns",
    "render_recent_patterns_guidance",
    "mask_entities",
]
