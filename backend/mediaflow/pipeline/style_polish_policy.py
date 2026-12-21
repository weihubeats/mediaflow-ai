"""style_polish 类型权限、结构规划执行与确定性指标。

项目推荐可以重组章节；深度分析默认只做语言润色。结构规划只改变章节容器与顺序，
不生成新事实；执行后再由 FactSnapshot / 事实复核统一验证。
"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.deai.snapshot import extract_snapshot
from mediaflow.pipeline.article_types import article_type_label, normalize_article_type
from mediaflow.pipeline.platform_style import platform_style_polish_overlay

_STYLE_PROFILES: dict[str, dict[str, Any]] = {
    "project_recommendation": {
        "structure_policy": "restructure",
        "restructure_allowed": True,
        "allowed_actions": [
            "调整章节标题",
            "合并重复章节",
            "删除没有读者价值的章节或技术细节",
            "调整章节顺序",
            "合并过长段落",
            "拆分复杂段落",
            "增强开头吸引力",
            "强化项目亮点",
            "优化结尾推荐判断",
            "删除重复结论、无信息量过渡段和重复推荐判断",
            "重写开头：真实痛点 → 尽早定位 → 一个证据充分的数据",
            "重写结尾：明确采用判断、适用人群与下一步检查项",
        ],
        "protected": [
            "全部事实、数字、性能数据、版本号、许可证、项目链接、图片、代码块、命令与行内代码原样保留",
            "README/项目自述仍然只能写成项目自述，不得改写成源码已验证或实测确认",
            "推断、估计、尚未核实的信息必须保留不确定性措辞，不得写成确定事实",
            "不得虚构作者个人体验、测试经历、对比数据、新事实或新结论",
            "作者 :::opinion 观点块和必要事实限定不得删除",
            "唯一承载事实的段落不得删除；性能数字的测试条件/来源口径不得为压缩丢失",
        ],
        "guidance": (
            "先做一次整体结构规划，再按规划分块润色。优先保留项目定位、核心卖点、读者问题、"
            "使用方式、适用人群、限制与推荐判断；删除重复章节、无信息量段落和没有读者价值的技术细节。"
            "每章只承担一个主要任务：性能章节只讲性能与测试口径，插件章节只讲插件能力与生态，"
            "结尾给出采用判断；开头从真实痛点切入并尽早交代定位，只选一个最有吸引力的证据数据，"
            "不在开头堆功能清单。保留短段落和自然口语，允许适量比喻、反问、Emoji 与明确个人判断，"
            "不要机械套用固定开头/转折/结尾，不要改成营销软文，不强制每节写总结。"
            "章节调整必须服务公众号阅读逻辑，不能为了短而删除唯一事实、性能数字、版本号、许可证或项目链接，"
            "也不能删掉测试条件、来源或适用边界。"
        ),
    },
    "deep_analysis": {
        "structure_policy": "preserve",
        "restructure_allowed": False,
        "allowed_actions": [
            "调整句式、段落节奏与口语化程度",
            "改善小标题表达但保持章节职责与顺序",
            "删除重复、机械或空泛表达",
            "优化开头钩子与结尾落点的表达",
        ],
        "protected": [
            "核心论证链路、证据与结论对应关系、技术章节结构",
            "源码路径、函数/调用链、Benchmark 与测量条件、技术推理细节",
            "全部事实、数字、版本号、许可证、项目链接、代码块、命令、图片与行内代码",
            "推断与事实的区分、必要事实限定、作者 :::opinion 观点块",
            "不得虚构作者个人体验、新数据或新结论",
        ],
        "guidance": (
            "默认保留核心论证链路、证据关系和技术章节结构。只做语言与节奏润色，"
            "不得删除关键证据、源码路径、技术推理或数据口径；适度口语化不得牺牲技术严谨性。"
        ),
    },
}

_DEFAULT_STYLE_PROFILE: dict[str, Any] = {
    "structure_policy": "preserve",
    "restructure_allowed": False,
    "allowed_actions": [
        "调整句式、段落节奏与表达方式",
        "删除重复、机械或空泛表达",
        "优化开头钩子与结尾落点的表达",
    ],
    "protected": [
        "全部事实、数字、版本号、许可证、项目链接、代码块、命令、图片与行内代码",
        "原有章节结构、关键论证与必要事实限定",
        "推断与事实的区分、作者 :::opinion 观点块",
        "不得虚构作者个人体验、新数据或新结论",
    ],
    "guidance": "默认只改善表达与节奏，保留原有章节结构、关键论证和证据，不新增事实或结论。",
}

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def style_polish_profile_for(raw: str | None, *, platform: str | None = None) -> dict[str, Any]:
    """返回文章类型 + 发布平台的 style_polish 权限配置；未知类型使用保守默认值。

    平台与体裁解耦：微信公众号允许结构性调整（合并重复章节、拆分长段落、调序、改小标题、
    加过渡、调整开头结尾），即使文章类型是 deep_analysis；但事实、数字与证据边界不可修改。
    不传 platform 时保持原有仅按文章类型授权的行为。
    """
    canonical = normalize_article_type(raw or "") if raw else ""
    base = _STYLE_PROFILES.get(canonical, _DEFAULT_STYLE_PROFILE)
    profile = {
        "article_type": canonical,
        "label": article_type_label(canonical) if canonical else "",
        **base,
        "allowed_actions": list(base.get("allowed_actions") or []),
        "protected": list(base.get("protected") or []),
    }
    overlay = platform_style_polish_overlay(platform, article_type=canonical)
    if overlay:
        profile["platform"] = overlay.get("platform") or ""
        if overlay.get("structure_policy"):
            profile["structure_policy"] = overlay["structure_policy"]
        if "restructure_allowed" in overlay:
            profile["restructure_allowed"] = bool(overlay["restructure_allowed"])
        # 合并动作与保护项（去重保序），不丢弃文章类型原有权限
        profile["allowed_actions"] = list(dict.fromkeys(
            list(profile["allowed_actions"]) + list(overlay.get("allowed_actions") or [])
        ))
        profile["protected"] = list(dict.fromkeys(
            list(profile["protected"]) + list(overlay.get("protected") or [])
        ))
        if overlay.get("guidance"):
            profile["guidance"] = str(profile.get("guidance") or "") + "\n【平台补充】" + str(overlay["guidance"])
        profile["platform_reading_experience"] = True
    else:
        profile["platform"] = str(platform or "")
        profile["platform_reading_experience"] = False
    return profile


def render_style_polish_guidance(
    raw: str | None, *, max_chars: int = 1500, platform: str | None = None
) -> str:
    profile = style_polish_profile_for(raw, platform=platform)
    label = profile["label"] or "通用文章"
    lines = [
        "【本文章类型的 style_polish 权限】",
        f"文章类型：{label}（{profile['article_type'] or 'generic'}）",
        (
            f"发布平台：{profile['platform']}（平台只约束阅读体验，不改变体裁的技术深度与证据标准）"
            if profile.get("platform") and profile.get("platform") != "generic"
            else ""
        ),
        f"结构策略：{'允许重组章节' if profile['restructure_allowed'] else '保留原有章节结构与论证链路'}",
        "允许动作：",
        *[f"- {item}" for item in profile["allowed_actions"]],
        "必须保留：",
        *[f"- {item}" for item in profile["protected"]],
        f"执行边界：{profile['guidance']}",
    ]
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 1].rstrip() + "…"
    return text


def parse_article_sections(content: str) -> dict[str, Any]:
    """按 Markdown 标题拆分文章；代码围栏内的 # 不识别为标题。"""
    text = content or ""
    lines = text.splitlines()
    preamble: list[str] = []
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    in_fence = False
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        match = None if in_fence else _HEADING_RE.match(line.strip())
        if match:
            if current is not None:
                sections.append(current)
            level = len(match.group(1))
            title = match.group(2).strip()
            current = {
                "index": len(sections) + 1,
                "level": level,
                "title": title,
                "heading": f"{'#' * level} {title}",
                "body_lines": [],
            }
            continue
        if current is None:
            preamble.append(line)
        else:
            current["body_lines"].append(line)
    if current is not None:
        sections.append(current)
    for section in sections:
        section["body"] = "\n".join(section.pop("body_lines")).strip()
        section["text"] = section["heading"] + ("\n\n" + section["body"] if section["body"] else "")
    return {
        "preamble": "\n".join(preamble).strip(),
        "sections": sections,
    }


def render_section_outline(content: str, *, max_section_chars: int = 220) -> str:
    parsed = parse_article_sections(content)
    sections = parsed["sections"]
    if not sections:
        return "（正文没有 Markdown 章节标题）"
    lines: list[str] = []
    for section in sections:
        snippet = re.sub(r"\s+", " ", section["body"]).strip()
        if len(snippet) > max_section_chars:
            snippet = snippet[: max_section_chars - 1].rstrip() + "…"
        lines.append(
            f"{section['index']}. {section['heading']}（正文 {len(section['body'])} 字）"
            + (f"\n   摘要：{snippet}" if snippet else "")
        )
    return "\n".join(lines)


def _token_map(text: str) -> dict[str, set[str]]:
    snapshot = extract_snapshot(text or "")
    return {
        "numbers": set(snapshot.numbers),
        "versions": set(snapshot.versions),
        "dates": set(snapshot.dates),
        "urls": set(snapshot.urls),
        "images": set(snapshot.images),
        "code_blocks": set(snapshot.code_blocks),
        "inline_code": set(snapshot.inline_code),
        "commands": set(snapshot.commands),
        "licenses": {item.lower() for item in snapshot.licenses},
    }


def _union_tokens(parts: list[str]) -> dict[str, set[str]]:
    union: dict[str, set[str]] = {
        "numbers": set(),
        "versions": set(),
        "dates": set(),
        "urls": set(),
        "images": set(),
        "code_blocks": set(),
        "inline_code": set(),
        "commands": set(),
        "licenses": set(),
    }
    for part in parts:
        for category, values in _token_map(part).items():
            union[category] |= values
    return union


def _section_has_opinion_block(section: dict[str, Any]) -> bool:
    return bool(re.search(r"^\s*:::\s*opinion\b", section.get("text") or "", re.MULTILINE))


_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?(?:%|％|ms|毫秒|秒|s|倍|MB|GB|KB|QPS|TPS)?", re.IGNORECASE)


def _clean_fact_text(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _fact_bigrams(text: str) -> set[str]:
    clean = _clean_fact_text(text)
    return {clean[i : i + 2] for i in range(len(clean) - 1)} if len(clean) >= 2 else set()


def _fact_text(fact: dict[str, Any]) -> str:
    return str(fact.get("fact_text") or fact.get("fact") or fact.get("value") or "").strip()


def _fact_in_text(fact: dict[str, Any], text: str) -> bool:
    fact_text = _fact_text(fact)
    if not fact_text:
        return False
    numbers = set(_NUMBER_RE.findall(fact_text))
    if numbers:
        compact = _clean_fact_text(text)
        hits = sum(1 for number in numbers if _clean_fact_text(number) in compact)
        if hits / max(1, len(numbers)) >= 0.5:
            return True
    left, right = _fact_bigrams(fact_text), _fact_bigrams(text)
    if not left or not right:
        return False
    return len(left & right) / max(1, min(len(left), len(right))) >= 0.55


def apply_style_structure_plan(
    content: str,
    plan: dict[str, Any] | None,
    *,
    facts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """确定性执行项目推荐的章节结构规划。

    - 标题重命名、删除、合并、调序由程序按计划执行，模型不直接重写全文；
    - 删除章节前检查 FactSnapshot 保护 token（数字/版本/许可证/链接/代码/命令/图片）与
      `:::opinion`；如果章节含有只在此处出现的保护事实，则拒绝删除并保留该章节；
    - 合并章节保留原正文，后续分块润色再按规划压缩重复表述；
    - 计划非法或无法解析时返回原文，由 stage 记录告警并继续按类型权限润色。
    """
    original = content or ""
    parsed = parse_article_sections(original)
    sections = parsed["sections"]
    if not isinstance(plan, dict) or not sections:
        return {
            "content": original,
            "applied": False,
            "changed": False,
            "plan": {},
            "warnings": ["结构规划为空或正文没有可识别章节，保留原结构"],
            "changes": {},
            "sections_before": [
                {"index": s["index"], "heading": s["heading"]} for s in sections
            ],
            "sections_after": [
                {"index": s["index"], "heading": s["heading"]} for s in sections
            ],
        }

    raw_actions = plan.get("sections") if isinstance(plan.get("sections"), list) else []
    by_index: dict[int, dict[str, Any]] = {}
    warnings: list[str] = []
    for item in raw_actions:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if idx < 1 or idx > len(sections):
            warnings.append(f"结构规划忽略越界章节 index={idx}")
            continue
        by_index[idx] = item

    actions: dict[int, str] = {}
    for section in sections:
        item = by_index.get(section["index"]) or {}
        action = str(item.get("action") or "keep").strip().lower()
        if action in ("rename", "merge", "delete", "move"):
            if action == "move":
                actions[section["index"]] = "keep"
            else:
                actions[section["index"]] = action
        else:
            actions[section["index"]] = "keep"

    by_id = {section["index"]: section for section in sections}
    # 先处理删除候选：用「所有非删除候选章节」的联合 token 判断是否唯一，
    # 再逐个确认；这样两个待删章节共享同一 token 时也不会把事实一起删掉。
    delete_candidates = {
        idx for idx, action in actions.items() if action == "delete"
    }
    remaining_delete = set(delete_candidates)
    deleted: set[int] = set()
    merge_into: dict[int, int] = {}
    for idx in sorted(delete_candidates):
        remaining_delete.discard(idx)
        kept_tokens = _union_tokens([
            s["text"] for s in sections if s["index"] not in remaining_delete and s["index"] != idx
        ])
        own_tokens = _token_map(by_id[idx]["text"])
        unique = {
            category: sorted(values - kept_tokens.get(category, set()))
            for category, values in own_tokens.items()
            if values - kept_tokens.get(category, set())
        }
        remaining_text = "\n".join(
            s["text"] for s in sections
            if s["index"] not in remaining_delete and s["index"] != idx
        )
        unique_facts = [
            fact for fact in (facts or [])
            if isinstance(fact, dict)
            and _fact_in_text(fact, by_id[idx]["text"])
            and not _fact_in_text(fact, remaining_text)
        ]
        if _section_has_opinion_block(by_id[idx]) or unique or unique_facts:
            actions[idx] = "keep"
            if _section_has_opinion_block(by_id[idx]):
                reason = "包含作者 :::opinion 观点块"
            elif unique:
                reason = (
                    "包含只在本文章出现的受保护事实（"
                    + "、".join(f"{k}:{v[0]}" for k, v in unique.items() if v)
                    + "）"
                )
            else:
                reason = (
                    "包含唯一承载事实的段落（"
                    + "、".join(_fact_text(fact)[:40] for fact in unique_facts[:2])
                    + "）"
                )
            warnings.append(f"结构规划尝试删除第 {idx} 节但被事实保护拦截：{reason}")
        else:
            deleted.add(idx)
    for idx, action in list(actions.items()):
        if action != "merge" or idx in deleted:
            continue
        item = by_index.get(idx) or {}
        try:
            target = int(item.get("merge_into"))
        except (TypeError, ValueError):
            target = -1
        if target not in by_id or target == idx or target in deleted:
            warnings.append(f"结构规划第 {idx} 节 merge_into 无效（{target}），按保留处理")
            actions[idx] = "keep"
        else:
            merge_into[idx] = target

    # 合并来源本身不能作为另一个合并目标
    for idx, target in list(merge_into.items()):
        if target in merge_into or target in deleted:
            warnings.append(f"结构规划第 {idx} 节合并目标无效，按保留处理")
            merge_into.pop(idx, None)
            actions[idx] = "keep"
    surviving = [s["index"] for s in sections if s["index"] not in deleted and s["index"] not in merge_into]
    if not surviving:
        return {
            "content": original,
            "applied": False,
            "changed": False,
            "plan": plan,
            "warnings": warnings + ["结构规划会删除全部章节，已保留原文"],
            "changes": {},
            "sections_before": [
                {"index": s["index"], "heading": s["heading"]} for s in sections
            ],
            "sections_after": [
                {"index": s["index"], "heading": s["heading"]} for s in sections
            ],
        }

    # 章节顺序：优先使用显式 order，必须恰好覆盖所有保留章节；否则保持原顺序
    requested_order = plan.get("order")
    order: list[int] = []
    if isinstance(requested_order, list):
        try:
            candidate = [int(x) for x in requested_order]
        except (TypeError, ValueError):
            candidate = []
        if len(candidate) == len(set(candidate)) and set(candidate) == set(surviving):
            order = candidate
        elif candidate:
            warnings.append("结构规划 order 不是保留章节的完整排列，已按原有顺序输出")
    if not order:
        order = [idx for idx in surviving if idx in by_id]

    # 应用标题改名与正文合并
    merged_bodies: dict[int, list[str]] = {idx: [by_id[idx]["body"]] for idx in surviving}
    for source_idx, target_idx in merge_into.items():
        source_body = by_id[source_idx]["body"].strip()
        if source_body:
            merged_bodies.setdefault(target_idx, []).append(source_body)
    heading_changes: list[dict[str, Any]] = []
    renamed_titles: dict[int, str] = {}
    for idx, action in actions.items():
        item = by_index.get(idx) or {}
        new_title = str(item.get("new_title") or item.get("title") or "").strip()
        new_title = re.sub(r"^#{1,4}\s*", "", new_title).strip()
        if new_title and len(new_title) > 80:
            new_title = new_title[:79].rstrip() + "…"
        if action == "rename" and idx in surviving and new_title and new_title != by_id[idx]["title"]:
            renamed_titles[idx] = new_title
            heading_changes.append({
                "index": idx,
                "from": by_id[idx]["heading"],
                "to": f"{'#' * by_id[idx]['level']} {new_title}",
            })
    output_sections: list[dict[str, str]] = []
    for new_index, idx in enumerate(order, start=1):
        section = by_id[idx]
        title = renamed_titles.get(idx, section["title"])
        heading = f"{'#' * section['level']} {title}"
        body = "\n\n".join(part.strip() for part in merged_bodies.get(idx, []) if part.strip())
        output_sections.append({
            "index": new_index,
            "source_index": idx,
            "heading": heading,
            "body": body,
        })

    content_parts: list[str] = []
    if parsed["preamble"].strip():
        content_parts.append(parsed["preamble"].strip())
    for item in output_sections:
        block = item["heading"]
        if item["body"]:
            block += "\n\n" + item["body"]
        content_parts.append(block)
    applied_content = "\n\n".join(content_parts).strip() + ("\n" if content_parts else "")
    original_surviving_order = [s["index"] for s in sections if s["index"] in set(surviving)]
    reordered = order != original_surviving_order
    applied = bool(deleted or merge_into or renamed_titles or reordered)
    changed = applied_content != original
    changes = {
        "deleted_sections": [
            {"index": idx, "heading": by_id[idx]["heading"]}
            for idx in sorted(deleted)
        ],
        "merged_sections": [
            {"from": src, "into": target, "from_heading": by_id[src]["heading"], "into_heading": by_id[target]["heading"]}
            for src, target in sorted(merge_into.items())
        ],
        "renamed_headings": heading_changes,
        "reordered": reordered,
        "order_before": original_surviving_order,
        "order_after": order,
        "sections_before": len(sections),
        "sections_after": len(output_sections),
    }
    return {
        "content": applied_content if applied and applied_content.strip() else original,
        "applied": applied,
        "changed": changed,
        "plan": plan,
        "warnings": list(dict.fromkeys(warnings)),
        "changes": changes,
        "sections_before": [
            {"index": s["index"], "heading": s["heading"]} for s in sections
        ],
        "sections_after": [
            {"index": s["index"], "heading": s["heading"]} for s in output_sections
        ],
    }


def render_structure_plan_summary(plan_report: dict[str, Any] | None) -> str:
    """把已执行的结构规划压缩成给分块润色 Prompt 的简短说明。"""
    if not isinstance(plan_report, dict) or not plan_report.get("plan"):
        return ""
    plan = plan_report.get("plan") or {}
    changes = plan_report.get("changes") or {}
    lines = ["【已执行的整体结构规划】"]
    summary = str(plan.get("summary") or "").strip()
    if summary:
        lines.append(summary[:300])
    if changes:
        lines.append(
            f"章节数：{changes.get('sections_before', 0)} → {changes.get('sections_after', 0)}"
        )
        if changes.get("deleted_sections"):
            lines.append("已删除章节：" + "、".join(
                str(item.get("heading") or "") for item in changes["deleted_sections"][:5]
            ))
        if changes.get("merged_sections"):
            lines.append("已合并章节：" + "；".join(
                f"{item.get('from_heading')} → {item.get('into_heading')}"
                for item in changes["merged_sections"][:5]
            ))
        if changes.get("renamed_headings"):
            lines.append("已调整标题：" + "；".join(
                f"{item.get('from')} → {item.get('to')}"
                for item in changes["renamed_headings"][:5]
            ))
    opening = str(plan.get("opening_instruction") or "").strip()
    ending = str(plan.get("ending_instruction") or "").strip()
    if opening:
        lines.append("开头调整：" + opening[:260])
    if ending:
        lines.append("结尾调整：" + ending[:260])
    lines.append("执行要求：按以上结构规划润色；不要恢复已删除章节，不要跨段挪动正文，不要新增事实。")
    return "\n".join(lines)[:1600]


def duplicate_text_metrics(content: str) -> dict[str, Any]:
    """轻量确定性重复内容指标：重复句子/段落数量与占比。"""
    text = content or ""
    sentences = [
        re.sub(r"\s+", "", part)
        for part in re.split(r"(?<=[。！？!?；;])|\n+|(?<=：)", text)
        if len(re.sub(r"\s+", "", part)) >= 12
    ]
    paragraphs = [
        re.sub(r"\s+", "", block)
        for block in re.split(r"\n\s*\n", text)
        if len(re.sub(r"\s+", "", block)) >= 24
    ]

    def _dupes(items: list[str]) -> tuple[int, float]:
        if not items:
            return 0, 0.0
        seen: set[str] = set()
        duplicate_count = 0
        for item in items:
            if item in seen:
                duplicate_count += 1
            else:
                seen.add(item)
        return duplicate_count, round(duplicate_count / len(items), 3)

    dup_sentences, sentence_ratio = _dupes(sentences)
    dup_paragraphs, paragraph_ratio = _dupes(paragraphs)
    return {
        "sentence_count": len(sentences),
        "duplicate_sentences": dup_sentences,
        "duplicate_sentence_ratio": sentence_ratio,
        "paragraph_count": len(paragraphs),
        "duplicate_paragraphs": dup_paragraphs,
        "duplicate_paragraph_ratio": paragraph_ratio,
    }


__all__ = [
    "style_polish_profile_for",
    "render_style_polish_guidance",
    "parse_article_sections",
    "render_section_outline",
    "apply_style_structure_plan",
    "render_structure_plan_summary",
    "duplicate_text_metrics",
]
