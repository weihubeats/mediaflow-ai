"""两个生成 Run 的确定性对比：质量指标、配置差异与正文逐段 Diff。"""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Any

from mediaflow.generation.text import count_words
from mediaflow.publishers.markdown_validation import validate_markdown_references

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)\s]+)\)")
_INLINE_CITATION_RE = re.compile(r"\[(\d+)\]")
_SENTENCE_RE = re.compile(r"[。！？!?]+|(?<=\.)\s+")


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _content(job: dict[str, Any]) -> str:
    artifacts = _as_dict(job.get("artifacts"))
    final = _as_dict(artifacts.get("final_article"))
    if final.get("content"):
        return str(final.get("content"))
    revision = _as_dict(artifacts.get("editorial_revision"))
    if revision.get("content"):
        return str(revision.get("content"))
    draft = _as_dict(artifacts.get("article_drafting"))
    return str(draft.get("content") or "")


def _title(job: dict[str, Any]) -> str:
    artifacts = _as_dict(job.get("artifacts"))
    final = _as_dict(artifacts.get("final_article"))
    revision = _as_dict(artifacts.get("editorial_revision"))
    outline = _as_dict(artifacts.get("outline_generation"))
    return str(final.get("title") or revision.get("title") or outline.get("title") or "")


def _quality(job: dict[str, Any]) -> dict[str, Any]:
    artifacts = _as_dict(job.get("artifacts"))
    report = _as_dict(artifacts.get("final_quality_gate"))
    if not report:
        report = _as_dict(job.get("validation"))
    return report


def _paragraphs(content: str) -> list[str]:
    text = (content or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    return [block.strip() for block in re.split(r"\n\s*\n+", text) if block.strip()]


def _headings(content: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    in_code = False
    for line in (content or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code = not in_code
            continue
        if in_code:
            continue
        match = _HEADING_RE.match(stripped)
        if match:
            out.append({"level": len(match.group(1)), "text": match.group(2).strip()})
    return out


def _paragraph_stats(paragraphs: list[str]) -> dict[str, Any]:
    body = [p for p in paragraphs if not _HEADING_RE.match(p.strip().splitlines()[0])]
    lengths = [len(re.sub(r"\s+", "", p)) for p in body if p.strip()]
    if not lengths:
        return {"count": 0, "avg_chars": 0, "max_chars": 0, "min_chars": 0}
    return {
        "count": len(lengths),
        "avg_chars": round(sum(lengths) / len(lengths), 1),
        "max_chars": max(lengths),
        "min_chars": min(lengths),
    }


def _repetition(content: str, paragraphs: list[str]) -> dict[str, Any]:
    normalized_paras = [
        re.sub(r"\s+", "", p).lower() for p in paragraphs if len(re.sub(r"\s+", "", p)) >= 20
    ]
    para_counter = Counter(normalized_paras)
    duplicate_paras = sum(count - 1 for count in para_counter.values() if count > 1)
    sentences: list[str] = []
    for paragraph in paragraphs:
        for raw in _SENTENCE_RE.split(paragraph):
            sentence = re.sub(r"\s+", "", raw).lower()
            if len(sentence) >= 12:
                sentences.append(sentence)
    sentence_counter = Counter(sentences)
    duplicate_sentences = sum(count - 1 for count in sentence_counter.values() if count > 1)
    para_rate = duplicate_paras / max(1, len(normalized_paras))
    sentence_rate = duplicate_sentences / max(1, len(sentences))
    return {
        "rate": round(max(para_rate, sentence_rate), 4),
        "paragraph_count": len(normalized_paras),
        "duplicate_paragraphs": duplicate_paras,
        "sentence_count": len(sentences),
        "duplicate_sentences": duplicate_sentences,
    }


def _citation_stats(content: str) -> dict[str, Any]:
    references = validate_markdown_references(content)
    issues = [item for item in _as_list(references.get("issues")) if isinstance(item, dict)]
    blockers = sum(
        1
        for item in issues
        if str(item.get("severity") or item.get("level") or "").upper() in ("BLOCKER", "ERROR")
    )
    warnings = sum(
        1
        for item in issues
        if str(item.get("severity") or item.get("level") or "").upper() == "WARNING"
    )
    inline_citations = _INLINE_CITATION_RE.findall(content or "")
    links = _LINK_RE.findall(content or "")
    entries = _as_list(references.get("entries"))
    score = max(0, 100 - blockers * 30 - warnings * 10)
    if inline_citations and not entries:
        score = max(0, score - 10)
    return {
        "score": score,
        "reference_count": len(entries),
        "inline_citation_count": len(inline_citations),
        "link_count": len(links),
        "blockers": blockers,
        "warnings": warnings,
        "issues": issues[:20],
        "checked": references.get("checked", 0),
    }


def _image_stats(content: str) -> dict[str, Any]:
    matches = _IMAGE_RE.findall(content or "")
    urls = [str(url) for _, url in matches]
    remote = [url for url in urls if re.match(r"^https?://", url, re.IGNORECASE)]
    local = [url for url in urls if url not in remote]
    return {
        "count": len(matches),
        "local_count": len(local),
        "remote_count": len(remote),
        "missing_alt_count": sum(1 for alt, _ in matches if not str(alt).strip()),
        "urls": urls[:20],
    }


def _layer_counts(report: dict[str, Any], layer: str) -> tuple[int, int]:
    layer_data = _as_dict(report.get(layer))
    issues = [item for item in _as_list(layer_data.get("issues")) if isinstance(item, dict)]
    blockers = sum(1 for item in issues if str(item.get("severity") or "") == "blocker")
    warnings = sum(1 for item in issues if str(item.get("severity") or "") == "warning")
    return blockers, warnings


def _quality_metric(
    job: dict[str, Any], layer: str, *, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    report = _quality(job)
    layer_data = _as_dict(report.get(layer))
    blockers, warnings = _layer_counts(report, layer)
    if report:
        score = max(0, 100 - blockers * 40 - warnings * 8)
        status = str(layer_data.get("passed") and "PASSED" or (report.get("status") or "UNKNOWN"))
        if str(report.get("status") or "") == "UNKNOWN":
            status = "UNKNOWN"
    else:
        score = None
        status = "UNKNOWN"
    data = {
        "layer": layer,
        "status": status,
        "score": score,
        "blockers": blockers if report else 0,
        "warnings": warnings if report else 0,
        "issue_count": blockers + warnings if report else 0,
        "quality_status": str(report.get("status") or "UNKNOWN") if report else "UNKNOWN",
    }
    if extra:
        data.update(extra)
    return data


def _style_metric(job: dict[str, Any]) -> dict[str, Any]:
    artifacts = _as_dict(job.get("artifacts"))
    style = _as_dict(job.get("style"))
    resolution = _as_dict(style.get("resolution")) or _as_dict(artifacts.get("style_resolution"))
    author = _as_dict(style.get("author_profile")) or _as_dict(artifacts.get("author_profile"))
    platform = _as_dict(style.get("platform_profile")) or _as_dict(artifacts.get("platform_profile"))
    conflicts = _as_list(resolution.get("conflicts"))
    report = _quality(job)
    editorial_blockers, editorial_warnings = _layer_counts(report, "editorial")
    platform_blockers, platform_warnings = _layer_counts(report, "platform")
    issue_penalty = (editorial_blockers + platform_blockers) * 25 + (
        editorial_warnings + platform_warnings
    ) * 5
    score = max(0, 100 - min(100, len(conflicts) * 15) - min(100, issue_penalty))
    return {
        "score": score if report or resolution else None,
        "author_name": str(author.get("name") or ""),
        "platform": str(job.get("platform") or ""),
        "platform_label": str(platform.get("label") or ""),
        "article_type": str(job.get("article_type") or ""),
        "conflict_count": len(conflicts),
        "conflicts": conflicts[:10],
        "summary": str(resolution.get("summary") or ""),
        "effective": _as_dict(resolution.get("effective")),
        "editorial_issues": editorial_blockers + editorial_warnings,
        "platform_issues": platform_blockers + platform_warnings,
    }


def _metric(
    key: str,
    label: str,
    left_value: Any,
    right_value: Any,
    *,
    left: Any = None,
    right: Any = None,
    winner: str = "tie",
    delta: Any = None,
    note: str = "",
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "left_value": left_value,
        "right_value": right_value,
        "left": left if left is not None else left_value,
        "right": right if right is not None else right_value,
        "delta": delta,
        "winner": winner,
        "note": note,
    }


def _winner_for_lower(left: float | None, right: float | None) -> str:
    if left is None or right is None:
        return "incomparable"
    if abs(left - right) < 1e-9:
        return "tie"
    return "left" if left < right else "right"


def _winner_for_higher(left: float | None, right: float | None) -> str:
    if left is None or right is None:
        return "incomparable"
    if abs(left - right) < 1e-9:
        return "tie"
    return "left" if left > right else "right"


def _brief_data(job: dict[str, Any]) -> dict[str, Any]:
    brief = _as_dict(_as_dict(job.get("artifacts")).get("editorial_brief"))
    return {
        "reader_problem": str(brief.get("reader_problem") or ""),
        "reader_payoff": str(brief.get("reader_payoff") or ""),
        "desired_reader_action": str(brief.get("desired_reader_action") or ""),
        "core_message": str(brief.get("core_message") or ""),
    }


def _summary(job: dict[str, Any]) -> dict[str, Any]:
    report = _quality(job)
    return {
        "id": job.get("id"),
        "status": job.get("status"),
        "quality_status": str(report.get("status") or "UNKNOWN") if report else "UNKNOWN",
        "title": _title(job),
        "article_type": job.get("article_type"),
        "platform": job.get("platform"),
        "model": job.get("model") or _as_dict(job.get("config")).get("model") or "",
        "created_at": job.get("created_at"),
        "article_id": job.get("article_id"),
    }


def _config_value(job: dict[str, Any], key: str) -> Any:
    config = _as_dict(job.get("config"))
    if key in config:
        return config.get(key)
    if key == "model":
        return job.get("model") or config.get("model") or ""
    return job.get(key)


def compare_runs(left_job: dict[str, Any], right_job: dict[str, Any]) -> dict[str, Any]:
    """比较两个持久化 Job（get_job 返回结构）的配置、指标与正文逐段 Diff。"""
    left_content = _content(left_job)
    right_content = _content(right_job)
    left_paras = _paragraphs(left_content)
    right_paras = _paragraphs(right_content)
    left_title = _title(left_job)
    right_title = _title(right_job)
    left_headings = _headings(left_content)
    right_headings = _headings(right_content)
    left_para_stats = _paragraph_stats(left_paras)
    right_para_stats = _paragraph_stats(right_paras)
    left_repeat = _repetition(left_content, left_paras)
    right_repeat = _repetition(right_content, right_paras)
    left_cite = _citation_stats(left_content)
    right_cite = _citation_stats(right_content)
    left_images = _image_stats(left_content)
    right_images = _image_stats(right_content)
    left_words = count_words(left_content)
    right_words = count_words(right_content)

    left_editorial = _quality_metric(
        left_job, "editorial", extra={"brief": _brief_data(left_job)}
    )
    right_editorial = _quality_metric(
        right_job, "editorial", extra={"brief": _brief_data(right_job)}
    )
    left_factual = _quality_metric(left_job, "factual")
    right_factual = _quality_metric(right_job, "factual")
    left_style = _style_metric(left_job)
    right_style = _style_metric(right_job)

    metrics = [
        _metric(
            "title",
            "标题",
            left_title,
            right_title,
            winner="tie" if left_title == right_title else "different",
            note="标题文本是否变化",
        ),
        _metric(
            "length",
            "文章长度",
            left_words,
            right_words,
            left={
                "word_count": left_words,
                "char_count": len(left_content),
                "target_words": left_job.get("target_words"),
                "word_mode": _config_value(left_job, "word_mode"),
                "word_min": _config_value(left_job, "word_min"),
                "word_max": _config_value(left_job, "word_max"),
            },
            right={
                "word_count": right_words,
                "char_count": len(right_content),
                "target_words": right_job.get("target_words"),
                "word_mode": _config_value(right_job, "word_mode"),
                "word_min": _config_value(right_job, "word_min"),
                "word_max": _config_value(right_job, "word_max"),
            },
            delta=right_words - left_words,
            winner=_winner_for_higher(left_words, right_words),
        ),
        _metric(
            "section_structure",
            "章节结构",
            len(left_headings),
            len(right_headings),
            left={"heading_count": len(left_headings), "headings": left_headings},
            right={"heading_count": len(right_headings), "headings": right_headings},
            delta=len(right_headings) - len(left_headings),
            note="标题层级与章节数量",
        ),
        _metric(
            "paragraph_length",
            "段落长度",
            left_para_stats.get("avg_chars"),
            right_para_stats.get("avg_chars"),
            left=left_para_stats,
            right=right_para_stats,
            delta=round(
                float(right_para_stats.get("avg_chars") or 0)
                - float(left_para_stats.get("avg_chars") or 0),
                1,
            ),
            note="段落平均字数、最大/最小段落",
        ),
        _metric(
            "reader_value",
            "读者价值",
            left_editorial.get("score"),
            right_editorial.get("score"),
            left=left_editorial,
            right=right_editorial,
            delta=(
                None
                if left_editorial.get("score") is None or right_editorial.get("score") is None
                else right_editorial["score"] - left_editorial["score"]
            ),
            winner=_winner_for_higher(left_editorial.get("score"), right_editorial.get("score")),
            note="基于编辑质量审查与 Brief 的读者问题/收益/行动",
        ),
        _metric(
            "factual_accuracy",
            "事实准确度",
            left_factual.get("score"),
            right_factual.get("score"),
            left=left_factual,
            right=right_factual,
            delta=(
                None
                if left_factual.get("score") is None or right_factual.get("score") is None
                else right_factual["score"] - left_factual["score"]
            ),
            winner=_winner_for_higher(left_factual.get("score"), right_factual.get("score")),
            note="事实质量层阻断/警告扣分，分数越高越准确",
        ),
        _metric(
            "style_conformity",
            "风格符合度",
            left_style.get("score"),
            right_style.get("score"),
            left=left_style,
            right=right_style,
            delta=(
                None
                if left_style.get("score") is None or right_style.get("score") is None
                else right_style["score"] - left_style["score"]
            ),
            winner=_winner_for_higher(left_style.get("score"), right_style.get("score")),
            note="风格冲突裁决 + 编辑/平台质量问题扣分，并列出作者/平台快照",
        ),
        _metric(
            "repetition_rate",
            "重复率",
            left_repeat.get("rate"),
            right_repeat.get("rate"),
            left=left_repeat,
            right=right_repeat,
            delta=round(
                float(right_repeat.get("rate") or 0) - float(left_repeat.get("rate") or 0), 4
            ),
            winner=_winner_for_lower(left_repeat.get("rate"), right_repeat.get("rate")),
            note="重复段落/句子比例，越低越好",
        ),
        _metric(
            "citation_completeness",
            "引用完整性",
            left_cite.get("score"),
            right_cite.get("score"),
            left=left_cite,
            right=right_cite,
            delta=(
                None
                if left_cite.get("score") is None or right_cite.get("score") is None
                else right_cite["score"] - left_cite["score"]
            ),
            winner=_winner_for_higher(left_cite.get("score"), right_cite.get("score")),
            note="参考来源校验 + 正文引用/参考条目对应",
        ),
        _metric(
            "image_usage",
            "图片使用",
            left_images.get("count"),
            right_images.get("count"),
            left=left_images,
            right=right_images,
            delta=right_images.get("count", 0) - left_images.get("count", 0),
            note="图片数量、本地/远程与 alt 缺失情况",
        ),
    ]

    matcher = SequenceMatcher(None, left_paras, right_paras, autojunk=False)
    ops: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        left_slice = left_paras[i1:i2]
        right_slice = right_paras[j1:j2]
        similarity = round(matcher.ratio(), 4) if tag == "equal" else None
        if tag == "replace":
            similarity = round(
                SequenceMatcher(None, "\n".join(left_slice), "\n".join(right_slice)).ratio(), 4
            )
        ops.append(
            {
                "type": tag,
                "left_start": i1,
                "left_end": i2,
                "right_start": j1,
                "right_end": j2,
                "left": left_slice,
                "right": right_slice,
                "similarity": similarity,
            }
        )

    diff_fields: list[dict[str, Any]] = []
    labels = {
        "article_type": "文章类型",
        "platform": "平台",
        "source_ids": "Source",
        "model": "模型",
        "model_parameters": "模型参数",
        "author_profile": "作者档案",
        "prompt_overrides": "Prompt 覆盖",
        "target_words": "目标字数",
        "custom_instruction": "创作要求",
    }
    for field, label in labels.items():
        left_val = _config_value(left_job, field)
        right_val = _config_value(right_job, field)
        if left_val != right_val:
            diff_fields.append(
                {
                    "field": field,
                    "label": label,
                    "left": left_val,
                    "right": right_val,
                }
            )

    return {
        "left": _summary(left_job),
        "right": _summary(right_job),
        "differences": diff_fields,
        "same_source": _config_value(left_job, "source_ids")
        == _config_value(right_job, "source_ids"),
        "metrics": metrics,
        "paragraph_diff": {
            "left_paragraph_count": len(left_paras),
            "right_paragraph_count": len(right_paras),
            "similarity": round(
                SequenceMatcher(
                    None, "\n".join(left_paras), "\n".join(right_paras), autojunk=False
                ).ratio(),
                4,
            ),
            "ops": ops,
        },
        "summary": {
            "changed_fields": [item["field"] for item in diff_fields],
            "left_quality_status": _summary(left_job)["quality_status"],
            "right_quality_status": _summary(right_job)["quality_status"],
            "left_word_count": left_words,
            "right_word_count": right_words,
        },
    }
