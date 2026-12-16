"""作者品牌与写作习惯的确定性学习引擎（Prompt 05）。

只使用可核对的规则与结构统计（不依赖模型）：
- 跨终稿识别固定开头 / 作者自我介绍 / 结尾 / 签名；
- 判断平台隔离（只在公众号出现）、文章类型隔离（不同文章类型不同结尾）；
- 标记活动/一次性等临时表达并压低置信度（只作建议，不自动启用）；
- 从「AI 初稿 → 人工终稿」Diff 中学习视觉排版习惯（小标题/引用/提示块/短段落/代码/签名），
  只统计结构变化，不把内容事实或主题词学成风格规则；
- 学习标题与小标题风格。

输出候选提案（每个都带样本文章、原始片段、出现次数、平台/文章类型、置信度）。
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from typing import Any

# 低置信度阈值：低于此值只作为建议（与风格系统 MIN_INJECT_CONFIDENCE 对齐）
SUGGESTION_CONFIDENCE = 0.6

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
TEMP_WORDS = (
    "双十一", "双11", "双12", "双十二", "618", "周年", "庆典", "活动", "限时",
    "优惠", "折扣", "促销", "抽奖", "福利", "直播", "报名", "训练营", "见面会",
    "发布会", "征文", "打卡", "大赛", "比赛", "招聘", "内推", "特辑", "专题策划",
)
_DATE_RE = re.compile(r"20\d{2}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}")
_CALLOUT_RE = re.compile(
    r"^\s*>\s*(?:\*{1,2}|_{1,2})?(?:\[!(?:NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]"
    r"|【(?:注意|提示|重点|警告|重要)】"
    r"|(?:注意|提示|重点|警告|重要|提示块|TIP|Note|Warning)(?:\*{1,2}|_{1,2})?\s*[:：]"
    r"|[💡⚠️📌✅❗])",
    re.IGNORECASE,
)
_CONTAINER_CALLOUT_RE = re.compile(r"^\s*:::\s*(?:tip|note|warning|info|提示|注意)?", re.IGNORECASE)
_SIGNATURE_LINE_RE = re.compile(
    r"^\s*(?:[>]*\s*)?(?:——|--|—|文\s*[/|｜]|作者\s*[:：]|作者简介\s*[:：]|关于作者\s*[:：]"
    r"|联系作者\s*[:：]|公众号\s*[:：]|@[A-Za-z0-9_]{2,}|©)"
)
_SELF_INTRO_RE = re.compile(
    r"(?:大家好|你好|嗨|哈喽)[，,!\s]*(?:我是|这里是)"
    r"|^(?:我是|笔者是)[\u4e00-\u9fa5A-Za-z0-9_]{1,16}"
)
_NUMBERED_HEADING_RE = re.compile(r"^\s*(?:\d+[.、)）]|[一二三四五六七八九十]+[.、)）])")
_IMAGE_ONLY_RE = re.compile(r"^\s*(?:!\[[^\]]*\]\([^)]*\)|<img[^>]*>)\s*$", re.IGNORECASE)
_PUNCT_RE = re.compile(r"[\s\u3000。，、；：！？!?（）()\[\]【】\"'“”‘’《》<>·~`*_#>|｜/\\-]+")
_TEMPLATE_TOKEN_RE = re.compile(r"\{\{|\}\}|\{%|%\}|\{#|#\}")


def normalize_expression(text: str) -> str:
    """归一化表达：去 markdown 标记/空白/标点并小写，用于跨终稿重复识别。"""
    value = _HTML_COMMENT_RE.sub("", text or "")
    value = re.sub(r"[*_`~>#]+", "", value)
    return _PUNCT_RE.sub("", value).lower()


def has_campaign_marker(text: str) -> bool:
    value = text or ""
    if _DATE_RE.search(value):
        return True
    return any(word in value for word in TEMP_WORDS)


def _is_template_safe(text: str) -> bool:
    """学习出的开头/结尾要写入模板字段，不能包含模板语法片段。"""
    return not _TEMPLATE_TOKEN_RE.search(text or "")


def _clean_block(text: str) -> str:
    lines = [line.rstrip() for line in (text or "").strip().splitlines() if line.strip()]
    return "\n".join(lines).strip()


def extract_paragraph_blocks(content: str) -> list[str]:
    """提取正文段落块（排除代码块、标题行、纯图片行）。"""
    lines = (content or "").replace("\r\n", "\n").split("\n")
    blocks: list[str] = []
    buf: list[str] = []
    in_fence = False
    fence_marker = ""

    def flush() -> None:
        nonlocal buf
        if buf:
            block = _clean_block("\n".join(buf))
            buf = []
            if block and not _HEADING_RE.match(block) and not _IMAGE_ONLY_RE.match(block):
                blocks.append(block)

    for raw_line in lines:
        line = raw_line.strip()
        fence = _FENCE_RE.match(raw_line)
        if fence:
            marker = fence.group(1)
            if not in_fence:
                flush()
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
            continue
        if in_fence:
            continue
        if _HEADING_RE.match(line):
            flush()
            continue
        if not line:
            flush()
            continue
        buf.append(raw_line)
    flush()
    return blocks


def _detect_signature(block: str) -> tuple[str, str]:
    """从结尾段落拆分「结束语」与「作者签名」。返回 (ending, signature)。"""
    block = _clean_block(block)
    if not block:
        return "", ""
    lines = block.splitlines()
    if len(lines) > 1:
        last = lines[-1].strip()
        if _SIGNATURE_LINE_RE.match(last) or (
            len(lines[-1]) <= 80 and _SELF_INTRO_RE.search(last) and "见" in last
        ):
            ending = _clean_block("\n".join(lines[:-1]))
            return ending, last
    if len(block) <= 120 and (
        _SIGNATURE_LINE_RE.match(block)
        or (_SELF_INTRO_RE.search(block) and any(k in block for k in ("关注", "分享", "公众号", "下篇", "见")))
    ):
        return "", block
    return block, ""


def _project_label(kind: str) -> str:
    return {
        "opening": "固定开头",
        "ending": "固定结尾",
        "signature": "作者签名",
        "self_intro": "作者自我介绍",
        "title_style": "标题风格",
        "heading_style": "小标题风格",
        "visual_habit": "视觉排版习惯",
    }.get(kind, kind)


def _field_for_kind(kind: str) -> str:
    return {
        "opening": "opening_template",
        "ending": "ending_template",
        "signature": "signature_template",
        "self_intro": "author_bio",
        "title_style": "title_preference",
        "heading_style": "heading_style",
        "visual_habit": "visual_habits",
    }.get(kind, "visual_habits")


def _suggested_action(kind: str, temporary: bool) -> str:
    if temporary:
        return "临时/一次性表达，仅作建议，请确认后再决定是否启用"
    return {
        "opening": "采纳后设为固定开头模板",
        "ending": "采纳后设为固定结尾模板",
        "signature": "采纳后设为作者签名模板",
        "self_intro": "采纳后写入作者简介",
        "title_style": "采纳后写入标题偏好",
        "heading_style": "采纳后写入小标题风格",
        "visual_habit": "采纳后追加到视觉排版习惯",
    }.get(kind, "采纳后写入作者品牌配置")


def _confidence_for(occurrences: int, total_drafts: int, *, temporary: bool) -> float:
    if temporary:
        return round(min(0.35, 0.24 + 0.03 * max(0, occurrences - 1)), 2)
    if occurrences <= 1:
        return 0.3
    ratio = occurrences / max(1, total_drafts)
    value = 0.5 + 0.12 * (occurrences - 1) + 0.06 * min(1.0, ratio)
    return round(min(0.92, value), 2)


def _fingerprint(kind: str, field: str, value: str, platform: str, article_type: str) -> str:
    raw = "|".join((kind, field, normalize_expression(value) or value.strip().lower(), platform, article_type))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _record_brief(record: dict) -> dict:
    confirmed = record.get("confirmed_at")
    return {
        "draft_id": record.get("draft_id") or "",
        "article_id": record.get("article_id") or "",
        "article_title": record.get("title") or "",
        "platform": record.get("platform") or "generic",
        "article_type": record.get("article_type") or "",
        "confirmed_at": confirmed.strftime("%Y-%m-%dT%H:%M:%SZ") if hasattr(confirmed, "strftime") else (confirmed or ""),
    }


def _detect_repeated_fragments(records: list[dict], total_drafts: int) -> list[dict]:
    """跨终稿识别固定开头/自我介绍/结尾/签名候选。"""
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for record in records:
        content = record.get("content") or ""
        blocks = extract_paragraph_blocks(content)
        if not blocks:
            continue
        opening = blocks[0].strip()
        ending_block = blocks[-1].strip()
        ending, signature = _detect_signature(ending_block)

        entries: list[tuple[str, str]] = []
        if opening and len(opening) <= 300:
            entries.append(("opening", opening))
            match = _SELF_INTRO_RE.search(opening)
            if match:
                entries.append(("self_intro", opening[:200]))
        if ending and len(ending) <= 300:
            entries.append(("ending", ending))
        if signature and len(signature) <= 200:
            entries.append(("signature", signature))

        fixed: set[tuple[str, str]] = set()
        for kind, raw in entries:
            norm = normalize_expression(raw)
            if not norm:
                continue
            if (kind, norm) in fixed:
                continue
            fixed.add((kind, norm))
            grouped[(kind, norm)].append({**record, "raw": _clean_block(raw)})

    all_platforms = {r.get("platform") or "generic" for r in records}
    all_types = {r.get("article_type") or "" for r in records if (r.get("article_type") or "")}
    candidates: list[dict] = []

    for (kind, _norm), hits in grouped.items():
        unique: dict[str, dict] = {}
        for hit in hits:
            key = str(hit.get("draft_id") or hit.get("article_id") or id(hit))
            unique.setdefault(key, hit)
        occurrences = len(unique)
        raw_counter = Counter(hit["raw"] for hit in unique.values())
        value = raw_counter.most_common(1)[0][0]
        platforms = {hit.get("platform") or "generic" for hit in unique.values()}
        types = {hit.get("article_type") or "" for hit in unique.values() if (hit.get("article_type") or "")}
        temporary_words = any(has_campaign_marker(hit["raw"]) for hit in unique.values())

        base_temporary = temporary_words or occurrences == 1
        # 单篇且无临时/签名/自我介绍特征的普通首尾段落不属于固定模板，忽略
        if occurrences == 1 and kind in ("opening", "ending"):
            if not temporary_words:
                continue

        platform_scope = ""
        type_scope = ""
        if len(platforms) == 1:
            only_platform = next(iter(platforms))
            if only_platform and len(all_platforms) > 1:
                platform_scope = only_platform
        if len(types) == 1:
            only_type = next(iter(types))
            if only_type and len(all_types) > 1:
                type_scope = only_type
        # 结尾/签名优先按平台隔离，开头/自我介绍优先按文章类型隔离
        if kind in ("ending", "signature"):
            if platform_scope:
                type_scope = ""
            elif type_scope:
                platform_scope = ""
        else:
            if type_scope:
                platform_scope = ""
            elif platform_scope:
                type_scope = ""

        temporary = base_temporary
        confidence = _confidence_for(occurrences, total_drafts, temporary=temporary)
        field = _field_for_kind(kind)
        if field in ("opening_template", "ending_template", "signature_template"):
            if not _is_template_safe(value):
                continue

        evidence_records = sorted(
            unique.values(), key=lambda item: getattr(item.get("confirmed_at"), "timestamp", lambda: 0)(), reverse=True
        )[:12]
        evidence = [
            {
                **_record_brief(item),
                "excerpt": item["raw"][:200],
                "temporary": bool(temporary_words or occurrences == 1),
            }
            for item in evidence_records
        ]
        scope_bits = []
        if platform_scope:
            scope_bits.append(f"仅平台 {platform_scope}")
        if type_scope:
            scope_bits.append(f"仅文章类型 {type_scope}")
        scope_desc = f"（{'，'.join(scope_bits)}）" if scope_bits else "（全平台/全类型）"
        if temporary:
            description = (
                f"疑似临时/一次性{_project_label(kind)}，仅出现 {occurrences} 篇，低置信度建议"
                if occurrences >= 1
                else _project_label(kind)
            )
        else:
            description = f"{_project_label(kind)}：在 {occurrences} 篇终稿中重复出现{scope_desc}"

        candidates.append({
            "kind": kind,
            "field": field,
            "value": value,
            "description": description,
            "excerpt": value[:200],
            "fingerprint": _fingerprint(kind, field, value, platform_scope, type_scope),
            "confidence": confidence,
            "occurrences": occurrences,
            "platform": platform_scope,
            "article_type": type_scope,
            "temporary": temporary,
            "evidence": evidence,
            "suggested_action": _suggested_action(kind, temporary),
        })
    return candidates


def _detect_title_style(records: list[dict]) -> list[dict]:
    candidates: list[dict] = []
    titles = [(r.get("title") or "").strip() for r in records if (r.get("title") or "").strip()]
    if len(titles) < 2:
        return candidates
    n = len(titles)
    question = sum(1 for t in titles if "？" in t or "?" in t)
    numbered = sum(1 for t in titles if re.search(r"\d", t))
    colon = sum(1 for t in titles if "：" in t or ":" in t)
    avg_len = sum(len(t) for t in titles) / n
    value = ""
    stats = ""
    ratio = 0.0
    if question / n >= 0.5:
        value, ratio, stats = "标题多用疑问句", question / n, f"{question}/{n} 篇"
    elif numbered / n >= 0.5:
        value, ratio, stats = "标题多用数字或数据", numbered / n, f"{numbered}/{n} 篇"
    elif colon / n >= 0.5:
        value, ratio, stats = "标题多用冒号结构", colon / n, f"{colon}/{n} 篇"
    elif avg_len <= 14:
        value, ratio, stats = "标题偏简短", 0.7, f"平均 {avg_len:.1f} 字"
    elif avg_len >= 24:
        value, ratio, stats = "标题偏长句", 0.6, f"平均 {avg_len:.1f} 字"
    if not value:
        return candidates
    confidence = round(min(0.86, 0.46 + 0.3 * ratio + 0.04 * min(n, 4)), 2)
    evidence = [
        {**_record_brief(r), "excerpt": (r.get("title") or "")[:120]}
        for r in records[:12]
    ]
    field = "title_preference"
    candidates.append({
        "kind": "title_style",
        "field": field,
        "value": value,
        "description": f"标题风格：{value}（{stats}）",
        "excerpt": "、".join(titles[:3])[:200],
        "fingerprint": _fingerprint("title_style", field, value, "", ""),
        "confidence": confidence,
        "occurrences": n,
        "platform": "",
        "article_type": "",
        "temporary": False,
        "evidence": evidence,
        "suggested_action": _suggested_action("title_style", False),
    })
    return candidates


def _detect_heading_style(records: list[dict]) -> list[dict]:
    headings: list[str] = []
    with_drafts = 0
    for record in records:
        found: list[str] = []
        in_fence = False
        for line in (record.get("content") or "").splitlines():
            stripped = line.strip()
            if _FENCE_RE.match(stripped):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            match = _HEADING_RE.match(stripped)
            if match and len(match.group(1)) >= 2:
                found.append(match.group(2).strip())
        if found:
            with_drafts += 1
            headings.extend(found)
    if len(headings) < 2:
        return []
    total = len(headings)
    question = sum(1 for h in headings if "？" in h or "?" in h)
    numbered = sum(1 for h in headings if _NUMBERED_HEADING_RE.match(h))
    avg_len = sum(len(h) for h in headings) / total
    value = ""
    stats = ""
    ratio = 0.0
    if question / total >= 0.5:
        value, ratio, stats = "小标题多用疑问句", question / total, f"{question}/{total} 个"
    elif numbered / total >= 0.5:
        value, ratio, stats = "小标题多用编号", numbered / total, f"{numbered}/{total} 个"
    elif avg_len <= 12:
        value, ratio, stats = "小标题偏简短", 0.65, f"平均 {avg_len:.1f} 字"
    if not value:
        return []
    confidence = round(min(0.86, 0.46 + 0.3 * ratio + 0.04 * min(with_drafts, 4)), 2)
    evidence = []
    for record in records:
        if not _any_subheading(record.get("content") or ""):
            continue
        evidence.append({**_record_brief(record), "excerpt": "；".join(_subheadings(record.get("content") or "")[:4])[:200]})
        if len(evidence) >= 12:
            break
    field = "heading_style"
    return [{
        "kind": "heading_style",
        "field": field,
        "value": value,
        "description": f"小标题风格：{value}（{stats}）",
        "excerpt": "、".join(headings[:4])[:200],
        "fingerprint": _fingerprint("heading_style", field, value, "", ""),
        "confidence": confidence,
        "occurrences": with_drafts,
        "platform": "",
        "article_type": "",
        "temporary": False,
        "evidence": evidence,
        "suggested_action": _suggested_action("heading_style", False),
    }]


def _any_subheading(content: str) -> bool:
    for line in content.splitlines():
        match = _HEADING_RE.match(line.strip())
        if match and len(match.group(1)) >= 2:
            return True
    return False


def _subheadings(content: str) -> list[str]:
    out: list[str] = []
    in_fence = False
    for line in content.splitlines():
        stripped = line.strip()
        if _FENCE_RE.match(stripped):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING_RE.match(stripped)
        if match and len(match.group(1)) >= 2:
            out.append(match.group(2).strip())
    return out


def visual_metrics(content: str) -> dict[str, Any]:
    """终稿结构指标（仅统计版式结构，不读取主题词）。"""
    text = content or ""
    lines = text.replace("\r\n", "\n").split("\n")
    in_fence = False
    fence_marker = ""
    headings = quotes = callouts = code_blocks = container_callouts = emphasis = 0
    paragraphs: list[int] = []

    def scan_paragraph(block_lines: list[str]) -> None:
        if not block_lines:
            return
        joined = " ".join(block_lines)
        plain = re.sub(r"[*_`~>#]+", "", joined).strip()
        if not plain or _IMAGE_ONLY_RE.match(joined):
            return
        paragraphs.append(len(re.sub(r"\s+", "", plain)))

    buf: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        fence = _FENCE_RE.match(stripped)
        if fence:
            if not in_fence:
                scan_paragraph(buf)
                buf = []
                in_fence = True
                fence_marker = fence.group(1)
                code_blocks += 1
            elif fence.group(1) == fence_marker:
                in_fence = False
            continue
        if in_fence:
            continue
        emphasis += len(re.findall(r"\*\*[^*\n]+\*\*", raw))
        if not stripped:
            scan_paragraph(buf)
            buf = []
            continue
        heading_match = _HEADING_RE.match(stripped)
        if heading_match or stripped.startswith("#"):
            scan_paragraph(buf)
            buf = []
            if heading_match and len(heading_match.group(1)) >= 2:
                headings += 1
            continue
        if _CONTAINER_CALLOUT_RE.match(stripped):
            scan_paragraph(buf)
            buf = []
            container_callouts += 1
            continue
        if stripped.startswith(">"):
            scan_paragraph(buf)
            buf = []
            if _CALLOUT_RE.match(stripped):
                callouts += 1
            else:
                quotes += 1
            continue
        buf.append(raw)
    scan_paragraph(buf)

    last_block = ""
    blocks = extract_paragraph_blocks(text)
    if blocks:
        last_block = blocks[-1]
    _, signature = _detect_signature(last_block)
    has_signature = bool(signature) or bool(_SIGNATURE_LINE_RE.match(last_block))
    short_ratio = (
        round(sum(1 for n in paragraphs if n <= 80) / len(paragraphs), 2) if paragraphs else 0.0
    )
    avg_para = round(sum(paragraphs) / len(paragraphs), 1) if paragraphs else 0.0
    return {
        "headings": headings,
        "quotes": quotes,
        "callouts": callouts + container_callouts,
        "code_blocks": code_blocks,
        "emphasis": emphasis,
        "paragraphs": len(paragraphs),
        "avg_paragraph_len": avg_para,
        "short_paragraph_ratio": short_ratio,
        "has_signature": has_signature,
    }


_VISUAL_HABITS: tuple[tuple[str, str, str], ...] = (
    ("heading_added", "headings", "倾向用小标题拆分长段落"),
    ("quote_added", "quotes", "倾向用引用块强调内容"),
    ("callout_added", "callouts", "倾向使用重点提示块"),
    ("emphasis_added", "emphasis", "倾向用加粗标记重点"),
    ("code_added", "code_blocks", "倾向补充代码示例"),
    ("signature_added", "has_signature", "倾向在结尾增加作者签名"),
    ("short_paragraph", "short_paragraph", "偏好短段落"),
)


def _detect_visual_habits(records: list[dict]) -> list[dict]:
    """从人工终稿 Diff 学习视觉排版习惯（只比较结构指标）。"""
    compared: list[dict] = []
    for record in records:
        final_content = record.get("content") or ""
        ai_content = record.get("ai_content") or ""
        if not ai_content.strip() or final_content.strip() == ai_content.strip():
            continue
        before = visual_metrics(ai_content)
        after = visual_metrics(final_content)
        compared.append({**record, "before_metrics": before, "after_metrics": after})
    if not compared:
        return []
    total = len(compared)
    verdicts: dict[str, list[dict]] = defaultdict(list)
    for item in compared:
        before = item["before_metrics"]
        after = item["after_metrics"]
        flags = {
            "heading_added": after["headings"] > before["headings"],
            "quote_added": after["quotes"] > before["quotes"],
            "callout_added": after["callouts"] > before["callouts"],
            "emphasis_added": after["emphasis"] > before["emphasis"],
            "code_added": after["code_blocks"] > before["code_blocks"],
            "signature_added": after["has_signature"] and not before["has_signature"],
        }
        short_para = False
        if before["avg_paragraph_len"] > 0 and after["avg_paragraph_len"] > 0:
            shorter = after["avg_paragraph_len"] < before["avg_paragraph_len"] * 0.88
            more_short = after["short_paragraph_ratio"] >= before["short_paragraph_ratio"] + 0.15
            short_para = bool(shorter or more_short)
        flags["short_paragraph"] = short_para
        for signal, hit in flags.items():
            if hit:
                verdicts[signal].append(item)

    candidates: list[dict] = []
    for signal, _metric_key, label in _VISUAL_HABITS:
        hits = verdicts.get(signal) or []
        count = len(hits)
        if count == 0:
            continue
        if count >= 2:
            confidence = round(min(0.9, 0.52 + 0.12 * (count - 1) + 0.06 * min(1.0, count / total)), 2)
        else:
            confidence = 0.35  # 单篇信号只作低置信度建议
        value = label
        evidence = []
        for hit in hits[:12]:
            before = hit["before_metrics"]
            after = hit["after_metrics"]
            if signal == "short_paragraph":
                detail = (
                    f"平均段长 {before['avg_paragraph_len']}→{after['avg_paragraph_len']} 字，"
                    f"短段落占比 {before['short_paragraph_ratio']}→{after['short_paragraph_ratio']}"
                )
            elif signal == "signature_added":
                detail = "AI 初稿无结尾签名 → 终稿新增作者签名"
            else:
                key = dict((s, m) for s, m, _ in _VISUAL_HABITS)[signal]
                detail = f"{key} {before[key]} → {after[key]}"
            evidence.append({**_record_brief(hit), "excerpt": detail, "metrics_before": before, "metrics_after": after})
        field = "visual_habits"
        candidates.append({
            "kind": "visual_habit",
            "field": field,
            "value": value,
            "description": (
                f"{label}：在 {count}/{total} 篇终稿的修改中出现"
                "（仅统计结构变化，不包含内容事实/主题词）"
            ),
            "excerpt": evidence[0]["excerpt"],
            "fingerprint": _fingerprint("visual_habit", field, value, "", ""),
            "confidence": confidence,
            "occurrences": count,
            "platform": "",
            "article_type": "",
            "temporary": False,
            "evidence": evidence,
            "suggested_action": _suggested_action("visual_habit", False),
            "signal": signal,
        })
    return candidates


def analyze_brand_signals(records: list[dict]) -> dict[str, Any]:
    """对一组终稿做完整品牌学习分析。

    records: [{draft_id, article_id, title, content, platform, article_type,
               ai_content(optional), confirmed_at(optional)}]
    返回 {drafts_analyzed, candidates, low_confidence_count}。
    """
    total = len(records)
    candidates: list[dict] = []
    candidates.extend(_detect_repeated_fragments(records, total))
    candidates.extend(_detect_title_style(records))
    candidates.extend(_detect_heading_style(records))
    candidates.extend(_detect_visual_habits(records))
    # 同指纹去重（保留较高置信度）
    dedup: dict[str, dict] = {}
    for item in candidates:
        fp = item["fingerprint"]
        if fp not in dedup or item["confidence"] > dedup[fp]["confidence"]:
            dedup[fp] = item
    ordered = sorted(
        dedup.values(),
        key=lambda item: (item["confidence"], item["occurrences"]),
        reverse=True,
    )
    return {
        "drafts_analyzed": total,
        "candidates": ordered,
        "low_confidence_count": sum(1 for item in ordered if item["confidence"] < SUGGESTION_CONFIDENCE),
    }
