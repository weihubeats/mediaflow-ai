"""profile_service（Prompt 04 第四节）：基于终稿证据的可读个人写作画像。

原则：
- 只使用已确认终稿的确定性统计 + 规则及其证据；
- 不使用 AI 凭空描述用户性格；
- 每个画像条目都带 evidence（样本量/统计口径/规则证据数）。
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.style.common import MIN_INJECT_CONFIDENCE

_HOLLOW_PHRASES = (
    "综上所述", "总而言之", "由此可见", "总的来说", "不难发现", "值得注意的是",
    "让我们一起", "未来可期", "相信在不久的将来", "值得关注的是", "毋庸置疑", "众所周知",
)
_UNCERTAINTY_MARKERS = ("可能", "或许", "大概率", "不确定", "尚不清楚", "待验证", "未必", "据称", "尚未证实")
_JUDGMENT_MARKERS = ("我认为", "我的判断", "在我看来", "更准确地说", "关键是", "本质上", "实际上", "我更倾向")
_FIRST_PERSON = ("我们", "我", "笔者")
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_HEADING_RE = re.compile(r"^#{1,6}\s+")
_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)、])\s+")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;\n]+")

_CATEGORY_DIMENSIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("language", "语言风格", ("LANGUAGE",)),
    ("structure", "结构习惯", ("STRUCTURE",)),
    ("technical_depth", "技术深度", ("CONTENT",)),
    ("opinion", "观点表达", ("CONTENT", "LANGUAGE")),
    ("title", "标题习惯", ("TITLE",)),
    ("formatting", "排版习惯", ("FORMATTING",)),
    ("platforms", "平台差异", ("PLATFORM",)),
)

_SOURCE_LABELS = {
    "manual": "手动创建",
    "final_draft": "终稿学习",
    "evolution": "自动进化",
    "imported_article": "范文导入",
}


def _non_space_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _split_paragraphs(text: str) -> list[str]:
    body = _CODE_FENCE_RE.sub("\n\n", text or "")
    return [
        part.strip()
        for part in re.split(r"\n\s*\n", body)
        if part.strip() and not _HEADING_RE.match(part.strip())
    ]


def _split_sentences(text: str) -> list[str]:
    body = _CODE_FENCE_RE.sub("\n", text or "")
    return [part.strip() for part in _SENTENCE_SPLIT_RE.split(body) if part.strip()]


def analyze_draft_metrics(title: str, content: str) -> dict:
    """单篇终稿的确定性风格指标（不依赖模型）。"""
    text = content or ""
    body = _CODE_FENCE_RE.sub(" ", text)
    paragraphs = _split_paragraphs(text)
    sentences = _split_sentences(text)
    lengths = [_non_space_len(sentence) for sentence in sentences]
    chars = _non_space_len(text)
    headings = [
        line.strip() for line in text.split("\n") if _HEADING_RE.match(line.strip())
    ]
    question_headings = [h for h in headings if "？" in h or "?" in h]
    code_blocks = len(re.findall(r"```", text)) // 2
    inline_code = len(re.findall(r"`[^`\n]+`", body))
    list_items = len([line for line in text.split("\n") if _LIST_RE.match(line)])

    opening = paragraphs[0] if paragraphs else ""
    ending = paragraphs[-1] if paragraphs else ""
    if "？" in opening or "?" in opening:
        opening_type = "question"
    elif _NUMBER_RE.search(opening):
        opening_type = "data"
    elif opening:
        opening_type = "statement"
    else:
        opening_type = "none"

    return {
        "chars": chars,
        "paragraphs": len(paragraphs),
        "avg_paragraph_len": round(
            sum(_non_space_len(p) for p in paragraphs) / len(paragraphs), 1
        ) if paragraphs else 0.0,
        "sentences": len(sentences),
        "avg_sentence_len": round(sum(lengths) / len(lengths), 1) if lengths else 0.0,
        "short_sentence_ratio": round(
            len([n for n in lengths if n <= 15]) / len(lengths), 2
        ) if lengths else 0.0,
        "question_sentence_ratio": round(
            len([s for s in sentences if "？" in s or "?" in s]) / len(sentences), 2
        ) if sentences else 0.0,
        "headings": len(headings),
        "question_heading_ratio": round(
            len(question_headings) / len(headings), 2
        ) if headings else 0.0,
        "title_question": bool("？" in (title or "") or "?" in (title or "")),
        "code_blocks": code_blocks,
        "inline_code": inline_code,
        "list_items": list_items,
        "numbers": len(_NUMBER_RE.findall(body)),
        "first_person": sum(body.count(word) for word in _FIRST_PERSON),
        "uncertainty": sum(body.count(word) for word in _UNCERTAINTY_MARKERS),
        "judgment": sum(body.count(word) for word in _JUDGMENT_MARKERS),
        "opening_type": opening_type,
        "ending_hollow": any(phrase in ending for phrase in _HOLLOW_PHRASES),
    }


def _aggregate(metrics: list[dict]) -> dict:
    if not metrics:
        return {
            "drafts": 0,
            "avg_sentence_len": 0.0,
            "short_sentence_ratio": 0.0,
            "avg_paragraph_len": 0.0,
            "question_heading_ratio": 0.0,
            "question_sentence_ratio": 0.0,
            "code_blocks_per_1000": 0.0,
            "list_items_per_1000": 0.0,
            "numbers_per_1000": 0.0,
            "first_person": 0,
            "uncertainty": 0,
            "judgment": 0,
            "hollow_ending_ratio": 0.0,
            "title_question_ratio": 0.0,
            "opening_types": {},
        }
    count = len(metrics)
    total_chars = max(sum(m["chars"] for m in metrics), 1)
    openings = Counter(m["opening_type"] for m in metrics)
    return {
        "drafts": count,
        "avg_sentence_len": round(sum(m["avg_sentence_len"] for m in metrics) / count, 1),
        "short_sentence_ratio": round(sum(m["short_sentence_ratio"] for m in metrics) / count, 2),
        "avg_paragraph_len": round(sum(m["avg_paragraph_len"] for m in metrics) / count, 1),
        "question_heading_ratio": round(
            sum(m["question_heading_ratio"] for m in metrics) / count, 2
        ),
        "question_sentence_ratio": round(
            sum(m["question_sentence_ratio"] for m in metrics) / count, 2
        ),
        "code_blocks_per_1000": round(
            sum(m["code_blocks"] for m in metrics) / total_chars * 1000, 2
        ),
        "list_items_per_1000": round(
            sum(m["list_items"] for m in metrics) / total_chars * 1000, 2
        ),
        "numbers_per_1000": round(
            sum(m["numbers"] for m in metrics) / total_chars * 1000, 2
        ),
        "first_person": sum(m["first_person"] for m in metrics),
        "uncertainty": sum(m["uncertainty"] for m in metrics),
        "judgment": sum(m["judgment"] for m in metrics),
        "hollow_ending_ratio": round(
            len([m for m in metrics if m["ending_hollow"]]) / count, 2
        ),
        "title_question_ratio": round(
            len([m for m in metrics if m["title_question"]]) / count, 2
        ),
        "opening_types": dict(openings),
    }


def _rule_item(rule: dict) -> dict:
    examples = list(rule.get("supporting_examples") or [])
    excerpt = ""
    if examples:
        first = examples[-1]
        excerpt = str(
            first.get("excerpt") or first.get("note") or first.get("article_title") or ""
        )[:120]
    source_label = _SOURCE_LABELS.get(rule.get("source", ""), rule.get("source", ""))
    evidence = (
        f"{source_label} · 证据 {rule.get('evidence_count', 1)} 次 · 置信度 "
        f"{rule.get('confidence', 0):.2f}"
    )
    if excerpt:
        evidence += f" · 例：{excerpt}"
    return {
        "text": str(rule.get("rule") or ""),
        "evidence": evidence,
        "source": "rule",
        "rule_id": rule.get("id"),
        "confidence": rule.get("confidence", 0),
        "injectable": rule.get("injectable", False),
    }


def _corpus_item(text: str, evidence: str) -> dict:
    return {"text": text, "evidence": evidence, "source": "corpus"}


def _platform_label(platform: str) -> str:
    return {"wechat": "公众号", "x": "X", "blog": "博客", "generic": "通用"}.get(platform, platform)


def _opinion_rule(rule: dict) -> bool:
    text = str(rule.get("rule") or "")
    markers = ("判断", "观点", "认为", "立场", "不确定", "可能", "猜测", "结论", "看法", "倾向")
    return any(marker in text for marker in markers)


async def build_style_profile(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    rules: list[dict],
) -> dict:
    """生成可读个人写作画像（兼容旧字段 by_category / platforms）。"""
    from mediaflow.style.models import FinalDraft

    async with session_factory() as session:
        drafts = (await session.execute(
            select(FinalDraft).order_by(FinalDraft.confirmed_at.desc()).limit(200)
        )).scalars().all()
        draft_rows = [(row.title, row.content, row.platform, row.article_type) for row in drafts]

    per_draft = [analyze_draft_metrics(title, content) for title, content, _, _ in draft_rows]
    overall = _aggregate(per_draft)
    avg_paragraphs = (
        round(sum(m["paragraphs"] for m in per_draft) / len(per_draft), 1)
        if per_draft else 0.0
    )

    by_platform: dict[str, list[dict]] = {}
    for (_, _, platform, _), metrics in zip(draft_rows, per_draft, strict=False):
        by_platform.setdefault(platform or "generic", []).append(metrics)
    platform_differences = []
    for platform, metrics_list in sorted(
        by_platform.items(), key=lambda item: (-len(item[1]), item[0])
    ):
        agg = _aggregate(metrics_list)
        platform_differences.append({
            "platform": platform,
            "platform_label": _platform_label(platform),
            "drafts": agg["drafts"],
            "avg_sentence_len": agg["avg_sentence_len"],
            "short_sentence_ratio": agg["short_sentence_ratio"],
            "avg_paragraph_len": agg["avg_paragraph_len"],
            "question_heading_ratio": agg["question_heading_ratio"],
            "code_blocks_per_1000": agg["code_blocks_per_1000"],
            "opening_types": agg["opening_types"],
            "hollow_ending_ratio": agg["hollow_ending_ratio"],
        })

    enabled_rules = [rule for rule in rules if rule.get("enabled")]
    injectable_rules = [rule for rule in enabled_rules if rule.get("injectable")]
    low_confidence_rules = [
        rule for rule in enabled_rules if rule.get("confidence", 0) < MIN_INJECT_CONFIDENCE
    ]
    rule_sample = f"{overall['drafts']} 篇终稿" if overall["drafts"] else "暂无终稿语料"
    corpus_evidence = f"基于 {rule_sample}统计"

    dimensions: dict[str, dict] = {}
    for key, label, categories in _CATEGORY_DIMENSIONS:
        items: list[dict] = []
        category_rules = [rule for rule in enabled_rules if rule.get("category") in categories]
        if key == "opinion":
            category_rules = [rule for rule in category_rules if _opinion_rule(rule)]
        elif key == "technical_depth":
            category_rules = [rule for rule in category_rules if not _opinion_rule(rule)]
        category_rules.sort(
            key=lambda r: (r.get("weight", 1.0) * r.get("confidence", 0)), reverse=True
        )
        for rule in category_rules[:6]:
            items.append(_rule_item(rule))

        if overall["drafts"] > 0:
            if key == "language":
                items.append(_corpus_item(
                    f"平均句长 {overall['avg_sentence_len']} 字，短句（≤15 字）占比 "
                    f"{int(overall['short_sentence_ratio'] * 100)}%，问句占比 "
                    f"{int(overall['question_sentence_ratio'] * 100)}%",
                    corpus_evidence,
                ))
                if overall["uncertainty"] or overall["first_person"]:
                    items.append(_corpus_item(
                        f"不确定措辞出现 {overall['uncertainty']} 次，第一人称出现 "
                        f"{overall['first_person']} 次",
                        corpus_evidence,
                    ))
            elif key == "structure":
                openings = "、".join(
                    f"{name} {count} 篇"
                    for name, count in sorted(
                        overall["opening_types"].items(), key=lambda item: -item[1]
                    )
                ) or "无"
                items.append(_corpus_item(
                    f"平均每篇 {avg_paragraphs} 段，"
                    f"问句小标题占比 {int(overall['question_heading_ratio'] * 100)}%，"
                    f"开头类型分布：{openings}",
                    corpus_evidence,
                ))
                items.append(_corpus_item(
                    f"空洞总结式结尾占比 {int(overall['hollow_ending_ratio'] * 100)}%",
                    corpus_evidence,
                ))
            elif key == "technical_depth":
                items.append(_corpus_item(
                    f"每千字代码块 {overall['code_blocks_per_1000']} 个、列表项 "
                    f"{overall['list_items_per_1000']} 个、数字/参数 {overall['numbers_per_1000']} 处",
                    corpus_evidence,
                ))
            elif key == "opinion":
                items.append(_corpus_item(
                    f"个人判断标记出现 {overall['judgment']} 次，不确定措辞出现 "
                    f"{overall['uncertainty']} 次",
                    corpus_evidence,
                ))
            elif key == "title":
                items.append(_corpus_item(
                    f"疑问句标题占比 {int(overall['title_question_ratio'] * 100)}%",
                    corpus_evidence,
                ))
            elif key == "formatting":
                items.append(_corpus_item(
                    f"平均段长 {overall['avg_paragraph_len']} 字，每千字列表项 "
                    f"{overall['list_items_per_1000']} 个、代码块 {overall['code_blocks_per_1000']} 个",
                    corpus_evidence,
                ))
            elif key == "platforms" and platform_differences:
                for item in platform_differences[:4]:
                    items.append(_corpus_item(
                        f"{item['platform_label']}（{item['drafts']} 篇）：平均句长 "
                        f"{item['avg_sentence_len']} 字、问句小标题占比 "
                        f"{int(item['question_heading_ratio'] * 100)}%、每千字代码块 "
                        f"{item['code_blocks_per_1000']} 个",
                        f"基于 {item['platform_label']} {item['drafts']} 篇终稿统计",
                    ))

        dimensions[key] = {
            "key": key,
            "label": label,
            "rule_count": len([rule for rule in category_rules if rule.get("enabled")]),
            "items": items,
        }

    by_category: dict[str, dict] = {}
    for rule in rules:
        bucket = by_category.setdefault(rule["category"], {
            "total": 0, "enabled": 0, "avg_confidence": 0.0, "rules": [],
        })
        bucket["total"] += 1
        if rule.get("enabled"):
            bucket["enabled"] += 1
        bucket["rules"].append(rule)
    for bucket in by_category.values():
        confidences = [r["confidence"] for r in bucket["rules"]]
        bucket["avg_confidence"] = (
            round(sum(confidences) / len(confidences), 2) if confidences else 0.0
        )

    platforms = sorted(
        {rule.get("platform") or "generic" for rule in rules}
        | set(by_platform.keys())
    )
    return {
        "total_rules": len(rules),
        "enabled_rules": len(enabled_rules),
        "injectable_rules": len(injectable_rules),
        "low_confidence_rules": len(low_confidence_rules),
        "by_category": by_category,
        "platforms": platforms,
        "summary": (
            f"基于 {overall['drafts']} 篇已确认终稿与 {len(enabled_rules)} 条启用规则"
            f"（其中 {len(injectable_rules)} 条达到自动注入阈值）的确定性统计生成；"
            "画像只陈述可核对的写作证据，不包含 AI 对性格的推测。"
        ),
        "dimensions": dimensions,
        "platform_differences": platform_differences,
        "evidence": {
            "final_drafts": overall["drafts"],
            "enabled_rules": len(enabled_rules),
            "injectable_rules": len(injectable_rules),
            "low_confidence_rules": len(low_confidence_rules),
            "platforms": sorted(by_platform.keys()),
            "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    }
