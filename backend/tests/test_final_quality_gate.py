"""Task 6：最终确定性审计、分项质量报告、发布门禁与固定回归实验测试。"""

from __future__ import annotations

import json

from mediaflow.branding.config import AUTHOR_BRAND_DEFAULTS
from mediaflow.branding.service import (
    apply_brand_to_content_detailed,
    validate_brand_application,
)
from mediaflow.pipeline.fact_evidence import validate_reference_quality
from mediaflow.publishers.markdown_validation import analyze_markdown
from mediaflow.quality.deterministic import run_deterministic_checks
from mediaflow.quality.final_audit import (
    QUALITY_SECTION_KEYS,
    build_quality_report_sections,
    check_admonitions,
    check_brand_positions,
    check_heading_hierarchy,
    check_line_number_ranges,
    check_table_format,
    detect_bad_escapes,
    detect_internal_fact_ids,
    run_final_audit,
    summarize_quality_sections,
)
from mediaflow.quality.publish_gate import (
    GATE_BLOCKED,
    GATE_PASSED,
    TIER_SUGGESTION,
    TIER_WARNING,
    classify_quality_issue,
    evaluate_publish_quality_gate,
)
from mediaflow.quality.regression_experiment import (
    RegressionHistoryStore,
    answer_acceptance_questions,
    build_regression_record,
    compare_regression_records,
)

# ---------------------------------------------------------------------------
# 一、确定性检查
# ---------------------------------------------------------------------------


def test_internal_fact_id_detection_ignores_code_urls_and_inline_code():
    content = (
        "## 机制\n\n"
        "正文里出现了 fact-7 与 FACT_12，这是内部标识。\n\n"
        "行内代码 `fact-9` 不算；链接 https://example.com/fact-8 不算。\n\n"
        "```python\nfact-3 = 1\n```\n\n"
        "公式 $fact-4$ 不算。\n"
    )
    issues = detect_internal_fact_ids(content)
    tokens = {issue["evidence"]["token"] for issue in issues}
    assert tokens == {"fact-7", "FACT_12"}
    assert all(issue["severity"] == "critical" for issue in issues)
    assert all(issue["line"] == 3 for issue in issues)
    assert all(issue["location"].startswith("第 3 行") for issue in issues)
    assert all(issue["status"] == "open" for issue in issues)


def test_heading_hierarchy_detects_jump_h1_duplicate_and_missing_space():
    content = (
        "# 文章标题\n\n"
        "正文。\n\n"
        "## 第一节\n\n"
        "### 正常子节\n\n"
        "##### 直接跳到五级\n\n"
        "## 第一节\n\n"
        "###\n\n"
        "##缺少空格\n"
    )
    issues = check_heading_hierarchy(content)
    codes = {issue["code"] for issue in issues}
    assert {"heading_h1", "heading_level_jump", "duplicate_heading", "empty_heading", "heading_missing_space"} <= codes
    jump = next(issue for issue in issues if issue["code"] == "heading_level_jump")
    assert "H3 → H5" in jump["message"]
    assert jump["line"] == 9
    # 代码块中的 # 不识别为标题
    fenced = "## 正常\n\n```bash\n# 注释\n##### 不是标题\n```\n"
    assert check_heading_hierarchy(fenced) == []


def test_bad_escapes_detected_without_false_positives():
    bad = (
        "\\### 被转义标题\n\n"
        "\\[链接\\](https://example.com)\n\n"
        "\\!\\[图\\](https://example.com/a.png)\n\n"
        "\\*\\*加粗\\*\\*\n\n"
        "正文出现 \\的 与 \\n 无效转义，还有 \\\\\\# 多余反斜杠。\n"
    )
    issues = detect_bad_escapes(bad)
    codes = {issue["code"] for issue in issues}
    assert {"escaped_heading", "escaped_link", "escaped_image", "escaped_bold", "invalid_escape"} <= codes
    assert any(issue["code"] == "repeated_backslash" for issue in issues)

    good = (
        "## 正常标题\n\n"
        "正常转义：\\*星号\\*、\\[方括号\\]、\\`反引号\\`、\\\\ 双反斜杠。\n\n"
        "行内代码 `\\### 不是标题` 与链接 https://example.com/\\*x 不算。\n\n"
        "```markdown\n\\### code\n\\*\\*bold\\*\\*\n```\n\n"
        "公式 $\\frac{a}{b}$ 与 $x\\_y$ 不算。\n\n"
        "Windows 路径 C:\\Users\\demo 不算错误转义。\n"
    )
    good_issues = detect_bad_escapes(good)
    assert good_issues == [], [(i["code"], i["line"], i["message"]) for i in good_issues]


def test_table_format_checks_separator_columns_and_missing_separator():
    bad = (
        "## 表格\n\n"
        "| 列1 | 列2 |\n"
        "| -- | -- |\n"
        "| a | b | c |\n\n"
        "| 没有分隔行 | 第二列 |\n"
        "| 数据 | 数据 |\n"
    )
    issues = check_table_format(bad)
    codes = [issue["code"] for issue in issues]
    assert "table_separator_invalid" in codes
    assert "table_column_mismatch" in codes
    assert "table_missing_separator" in codes
    assert any(issue["severity"] == "major" for issue in issues if issue["code"] == "table_separator_invalid")

    good = (
        "## 表格\n\n"
        "| 列1 | 列2 |\n"
        "| --- | :---: |\n"
        "| a | b |\n"
        "| `x|y` | c |\n\n"
        "```markdown\n| 代码块 | 不检查 |\n| -- | -- |\n```\n"
    )
    assert check_table_format(good) == []


def test_admonition_conversion_checks():
    bad = (
        ":::\n\n"
        ":::warning\n未闭合内容\n\n"
        ":::note 自定义\n内容\n:::\n\n"
        "> [!NOTE]\n> GitHub 风格提示\n\n"
        "{% hint style=\"tip\" %}\n内容\n{% endhint %}\n"
    )
    issues = check_admonitions(bad)
    codes = {issue["code"] for issue in issues}
    assert {
        "unclosed_admonition",
        "unsupported_admonition",
        "stray_directive_close",
        "unconverted_admonition",
    } <= codes
    assert any(issue["code"] == "unclosed_admonition" and issue["severity"] == "critical" for issue in issues)

    good = (
        ":::info\n提示内容\n:::\n\n"
        ":::callout type=\"important\"\n重点\n:::\n\n"
        "```markdown\n:::unknown\n代码块内不检查\n:::\n```\n"
    )
    assert check_admonitions(good) == []


def test_invalid_reference_detection_uses_quality_and_placeholder_urls():
    content = (
        "## 正文\n\n正文内容。\n\n"
        "## 参考来源\n\n"
        "- 占位来源：https://example.com/demo\n"
        "- 真实来源：https://github.com/acme/demo/blob/abc1234/src/main.py#L1-L5\n"
    )
    ref_quality = validate_reference_quality(
        content,
        [
            {
                "title": "伪造分析报告",
                "url": "https://github.com/acme/demo",
                "source_type": "github",
            }
        ],
    )
    audit = run_final_audit(content, reference_quality=ref_quality)
    issues = audit["checks"]["references"]["issues"]
    codes = {issue["code"] for issue in issues}
    assert "pseudo_source" in codes
    assert "placeholder_reference_url" in codes
    assert any(issue["severity"] == "critical" for issue in issues)


def test_line_number_range_validation_for_refs_facts_and_inline_citations():
    sources = [
        {
            "id": "s1",
            "url": "https://github.com/acme/demo",
            "source_type": "github",
            "content": "x",
            "metadata": {
                "repo_url": "https://github.com/acme/demo",
                "commit_sha": "abc1234",
                "analysis": {
                    "repo_url": "https://github.com/acme/demo",
                    "commit_sha": "abc1234",
                    "sampling": {
                        "files": [
                            {"path": "src/main.py", "line_count": 100},
                            {"path": "README.md", "line_count": 40},
                        ]
                    },
                },
            },
        }
    ]
    content = (
        "## 实现\n\n"
        "关键逻辑在 src/main.py:120-130，另见 src/main.py:10-20。\n\n"
        "参考 https://github.com/acme/demo/blob/abc1234/src/main.py#L150-L160。\n"
    )
    references = [
        {
            "title": "demo main",
            "url": "https://github.com/acme/demo/blob/abc1234/src/main.py",
            "file_path": "src/main.py",
            "line_start": 90,
            "line_end": 120,
        }
    ]
    facts = [
        {
            "fact_id": "fact-1",
            "fact_text": "函数入口",
            "source_file_path": "src/main.py",
            "source_line_start": 1,
            "source_line_end": 50,
        },
        {
            "fact_id": "fact-2",
            "fact_text": "越界事实",
            "source_file_path": "src/main.py",
            "source_line_start": 95,
            "source_line_end": 130,
        },
    ]
    issues = check_line_number_ranges(
        content, facts=facts, sources=sources, references=references
    )
    codes = {issue["code"] for issue in issues}
    assert "line_out_of_range" in codes
    assert "citation_line_out_of_range" in codes
    assert "fact_line_out_of_range" in codes
    # 有效引用（src/main.py:10-20、README 40 行内）不报错
    valid = "## 实现\n\n见 src/main.py:10-20 与 README.md:35。\n"
    valid_issues = check_line_number_ranges(valid, sources=sources)
    assert valid_issues == []
    # 没有来源元数据时不伪造校验结果
    assert check_line_number_ranges(content) == []


def _brand_config() -> dict:
    return {
        **AUTHOR_BRAND_DEFAULTS,
        "author_name": "小奏",
        "author_signature": "小奏技术",
        "opening_enabled": True,
        "opening_template": "大家好，这里是小奏技术，觉得文章不错可以点个赞和关注",
        "ending_enabled": True,
        "ending_template": "我是{{author_name}}，我们下篇见。",
        "signature_enabled": True,
        "signature_template": "—— {{author_signature}}",
    }


def test_brand_positions_fixed_opening_and_ending_validation():
    config = _brand_config()
    opening = "大家好，这里是小奏技术，觉得文章不错可以点个赞和关注"
    applied = apply_brand_to_content_detailed(
        "### 第一节\n\n正文内容。\n\n### 第二节\n\n更多内容。", config
    )
    validation = validate_brand_application(applied["content"], config)
    assert validation["ok"] is True
    assert check_brand_positions(
        applied["content"], brand_config=config, brand_validation=validation
    ) == []

    # 固定开头被放到标题之后 → 位置校验失败
    bad_content = (
        "### 第一节\n\n"
        f"{opening}\n\n"
        "正文内容。\n\n"
        "我是小奏，我们下篇见。\n\n"
        "结尾之后还有多余段落。\n"
    )
    bad_validation = validate_brand_application(bad_content, config)
    issues = check_brand_positions(
        bad_content, brand_config=config, brand_validation=bad_validation
    )
    codes = {issue["code"] for issue in issues}
    assert "fixed_opening_position" in codes
    assert "fixed_ending_position" in codes
    assert all(issue["category"] == "brand" for issue in issues)
    # 无品牌配置时跳过，不误报
    assert check_brand_positions(bad_content) == []


# ---------------------------------------------------------------------------
# 二、分项质量报告（8 项）
# ---------------------------------------------------------------------------


def _sample_audit() -> dict:
    content = (
        "## 标题\n\n"
        "正文出现 fact-7，并且 \\[链接\\](https://example.com) 与表格：\n\n"
        "| 列1 | 列2 |\n| -- | -- |\n| a | b |\n\n"
        "## 参考来源\n\n- 占位：https://example.com/a\n"
    )
    return run_final_audit(content)


def test_quality_report_sections_cover_eight_dimensions_with_location_and_status():
    audit = _sample_audit()
    editorial_quality = {
        "overall_score": 62.0,
        "chapter_repetition_degree": 0.42,
        "information_increment_score": 55.0,
        "argumentation_score": 70.0,
        "ai_template_expressions": {
            "score": 50.0,
            "issues": [{"message": "模板化表达过多"}],
        },
        "completeness_ok": True,
        "article_type": {"ok": False, "article_type": "deep_analysis"},
        "deep_analysis_editorial": {
            "applicable": True,
            "score": 55.0,
            "issues": [
                {
                    "issue_type": "deep_no_tradeoff",
                    "message": "缺少技术权衡分析",
                    "severity": "major",
                    "line_start": 20,
                    "excerpt": "该方案性能很好",
                }
            ],
        },
        "platform_reading_experience": {
            "applicable": True,
            "platform": "wechat",
            "score": 70.0,
            "ok": False,
            "issues": [
                {
                    "issue_type": "wechat_long_paragraph",
                    "message": "段落过长，超过 200 字",
                    "severity": "major",
                    "line_start": 12,
                    "section": "开头",
                    "excerpt": "很长的段落",
                    "suggestion": "拆分为短段落",
                }
            ],
            "metrics": {"paragraph_count": 5},
        },
        "must_fix_paragraphs": [
            {
                "dimension": "repetition",
                "issue_type": "duplicate_point",
                "message": "第二章重复第一章观点",
                "severity": "major",
                "line_start": 18,
                "excerpt": "重复观点",
            }
        ],
        "required_revisions": [
            {
                "issue_type": "merge_section",
                "message": "合并重复章节",
                "severity": "major",
                "line_start": 30,
            }
        ],
        "metrics": {"section_count": 4},
    }
    claims = {
        "conflicts": [{"claim_text": "吞吐量提升 10 倍"}],
        "unverified_claims": [
            {"claim_text": "支持百万并发", "conclusion_domain": "performance"}
        ],
        "conflicts_count": 1,
        "unverified_claims_count": 1,
    }
    fact_coverage = {
        "facts_total": 4,
        "facts_referenced": 2,
        "coverage_ratio": 0.5,
        "unsupported_claims_count": 1,
        "unsupported_claims": [
            {"sentence": "延迟降低 90%", "numbers": ["90%"]}
        ],
    }
    style_checks = {
        "ok": False,
        "issues": ["风格合规：开头 3 句内缺少场景/痛点/问句钩子"],
        "metrics": {
            "paragraph_count": 5,
            "avg_paragraph_len": 80,
            "emoji_count": 0,
            "source_path_mentions": 4,
        },
    }
    markdown_analysis = {
        "structure": {
            "issues": [
                {
                    "code": "table_column_mismatch",
                    "severity": "warning",
                    "message": "表格各行列数不一致",
                    "line": 6,
                    "category": "table",
                }
            ],
            "counts": {
                "headings": 3,
                "tables": 1,
                "code_blocks": 2,
                "images": 2,
                "links": 1,
            },
        },
        "normalization": {
            "changes": [
                {
                    "kind": "heading_escape",
                    "line": 4,
                    "before": "\\### 标题",
                    "after": "### 标题",
                    "message": "修复被错误转义的标题标记",
                }
            ]
        },
        "errors": ["排版：表格分隔行格式错误"],
        "warnings": [],
        "image_report": {
            "findings": [
                {
                    "code": "image_missing_alt",
                    "severity": "warning",
                    "message": "图片缺少说明文字",
                    "line": 10,
                    "url": "images/a.png",
                    "alt": "",
                }
            ],
            "count": 2,
        },
    }
    reference_quality = {"checked": 3, "blockers": 1, "warnings": 1}
    sections = build_quality_report_sections(
        "## 标题\n\n正文。\n",
        audit=audit,
        claims=claims,
        fact_coverage=fact_coverage,
        editorial_quality=editorial_quality,
        style_checks=style_checks,
        markdown_analysis=markdown_analysis,
        reference_quality=reference_quality,
        image_report=markdown_analysis["image_report"],
        article_type="deep_analysis",
        platform="wechat",
    )
    assert [item["key"] for item in sections] == [key for key, _ in QUALITY_SECTION_KEYS]
    assert [item["label"] for item in sections] == [label for _, label in QUALITY_SECTION_KEYS]
    by_key = {item["key"]: item for item in sections}

    # 每项问题都带具体问题、原文位置、处理状态
    for section in sections:
        assert "ok" in section and "summary" in section and "metrics" in section
        for issue in section["issues"]:
            assert issue["message"]
            assert set(issue["location"].keys()) == {"line", "section", "excerpt"}
            assert issue["location_label"]
            assert issue["status"] in ("open", "fixed", "resolved", "acknowledged")

    assert by_key["factual_accuracy"]["issues"]
    assert any(i["severity"] == "critical" for i in by_key["factual_accuracy"]["issues"])
    assert by_key["evidence_completeness"]["issues"]
    assert any(i["code"] == "placeholder_reference_url" for i in by_key["evidence_completeness"]["issues"])
    assert any(i["code"] == "deep_no_tradeoff" for i in by_key["technical_depth"]["issues"])
    assert any(i["code"] == "style_compliance" for i in by_key["author_style"]["issues"])
    assert by_key["wechat_reading_experience"]["applicable"] is True
    assert any(i["code"] == "wechat_long_paragraph" for i in by_key["wechat_reading_experience"]["issues"])
    assert by_key["article_structure"]["issues"]
    assert by_key["markdown_format"]["issues"]
    assert any(
        i["status"] == "fixed" for i in by_key["markdown_format"]["issues"]
    ), "规范化自动修复的问题应标记为 fixed"
    assert by_key["image_usage"]["issues"]
    assert by_key["image_usage"]["metrics"]["image_count"] == 2

    summary = summarize_quality_sections(sections)
    assert summary["total"] == 8
    assert summary["open_issue_count"] >= 1
    assert summary["fixed_issue_count"] >= 1
    assert summary["failed_keys"]

    # generic 平台：公众号阅读体验标记不适用，而不是伪造问题
    generic = build_quality_report_sections(
        "## 标题\n\n正文。\n",
        editorial_quality={
            "platform_reading_experience": {
                "applicable": False,
                "platform": "generic",
                "ok": True,
                "issues": [],
                "score": 100,
                "metrics": {},
            }
        },
        platform="generic",
    )
    generic_wechat = next(item for item in generic if item["key"] == "wechat_reading_experience")
    assert generic_wechat["applicable"] is False
    assert generic_wechat["ok"] is True
    assert generic_wechat["issues"] == []


def test_deterministic_checks_include_final_audit_and_quality_sections_without_changing_scores():
    content = "## 标题\n\n正文出现 fact-7，这里还有一个有效段落用于测试评分不被审计问题影响。\n"
    report = run_deterministic_checks(content, article_type="project_recommendation")
    assert "final_audit" in report
    assert "quality_sections" in report
    assert len(report["quality_sections"]) == 8
    assert report["final_audit"]["counts"]["critical"] >= 1
    # 审计问题只进入独立审计/分项报告，不混入十个维度评分问题列表
    assert all(issue["issue_type"] != "internal_fact_id" for issue in report["issues"])


# ---------------------------------------------------------------------------
# 三、发布门禁
# ---------------------------------------------------------------------------


def _valid_state(issues: list[dict] | None = None) -> dict:
    return {
        "state": "valid",
        "report": {"id": "r1", "overall_score": 88.0, "grade": "B", "version_no": 1},
        "report_body": {
            "overall_score": 88.0,
            "grade": "B",
            "issues": list(issues or []),
        },
    }


def test_publish_gate_blocks_internal_fact_id_markdown_and_invalid_reference():
    base_state = {"state": "missing"}
    fact_gate = evaluate_publish_quality_gate(
        creation_source="manual",
        report_state=base_state,
        content="## 标题\n\n正文提到内部标识 fact-7。\n",
    )
    assert fact_gate["status"] == GATE_BLOCKED
    assert any(item["code"] == "internal_fact_id_leak" for item in fact_gate["blockers"])

    fence_gate = evaluate_publish_quality_gate(
        creation_source="manual",
        report_state=base_state,
        content="## 标题\n\n正文。\n\n```python\nprint(1)\n",
    )
    assert fence_gate["blocked"] is True
    assert any(item["code"] == "markdown_unrenderable" for item in fence_gate["blockers"])

    escape_gate = evaluate_publish_quality_gate(
        creation_source="manual",
        report_state=base_state,
        content="## 标题\n\n\\### 被转义标题\n\n正文。\n",
    )
    assert escape_gate["blocked"] is True
    assert any(item["code"] == "markdown_unrenderable" for item in escape_gate["blockers"])

    ref_gate = evaluate_publish_quality_gate(
        creation_source="manual",
        report_state=base_state,
        content=(
            "## 正文\n\n内容。\n\n## 参考来源\n\n"
            "- 占位来源：https://example.com/demo\n"
        ),
    )
    assert ref_gate["blocked"] is True
    assert any(item["code"] == "invalid_reference" for item in ref_gate["blockers"])

    severe_fact = evaluate_publish_quality_gate(
        creation_source="manual",
        report_state=_valid_state([
            {
                "issue_id": "i1",
                "dimension": "factual_accuracy",
                "severity": "major",
                "issue_type": "fact_conflicted",
                "message": "事实与来源冲突",
            }
        ]),
    )
    assert severe_fact["status"] == GATE_BLOCKED
    assert severe_fact["blockers"][0]["code"] == "severe_fact_issue"


def test_publish_gate_allows_style_suggestions_and_wechat_soft_issues():
    # 普通风格偏好永远只是建议，不阻断发布
    style_issue = {
        "issue_id": "s1",
        "dimension": "style_consistency",
        "severity": "major",
        "issue_type": "style_preference_gap",
        "message": "没有使用问句小标题",
    }
    assert classify_quality_issue(style_issue) == TIER_SUGGESTION
    # 公众号阅读体验：major 需确认、minor 仅建议，都不阻断发布
    wechat_major = {
        "issue_id": "w1",
        "dimension": "platform_reading_experience",
        "severity": "major",
        "issue_type": "wechat_long_paragraph",
        "message": "段落过长",
        "need_regenerate": False,
    }
    wechat_minor = {
        "issue_id": "w2",
        "dimension": "platform_reading_experience",
        "severity": "minor",
        "issue_type": "wechat_emoji_none",
        "message": "少量 Emoji 缺失",
    }
    assert classify_quality_issue(wechat_major) == TIER_WARNING
    assert classify_quality_issue(wechat_minor) == TIER_SUGGESTION
    gate = evaluate_publish_quality_gate(
        creation_source="manual",
        report_state=_valid_state([style_issue, wechat_major, wechat_minor]),
        content="## 标题\n\n正文内容正常，没有内部标识或格式问题。\n",
    )
    assert gate["blocked"] is False
    assert gate["blockers"] == []
    assert gate["can_publish"] is True
    assert gate["requires_confirmation"] is True  # 仅 major 阅读体验问题需人工确认
    assert any(item["code"] == "quality_suggestion" for item in gate["suggestions"])

    # 只有普通风格建议 + 无严重问题时可以直接发布
    clean_gate = evaluate_publish_quality_gate(
        creation_source="manual",
        report_state=_valid_state([style_issue, wechat_minor]),
        content="## 标题\n\n正文内容正常，没有内部标识或格式问题。\n",
    )
    assert clean_gate["status"] == GATE_PASSED
    assert clean_gate["publishable"] is True


# ---------------------------------------------------------------------------
# 四、固定回归实验：记录字段、历史持久化、版本对比与验收问答
# ---------------------------------------------------------------------------


def _fake_sources(commit: str = "abc1234", content: str = "OpenIDEA 素材内容") -> list[dict]:
    return [
        {
            "id": "src-openidea",
            "url": "https://github.com/acme/OpenIDEA",
            "source_type": "github",
            "content": content,
            "markdown_content": content,
            "metadata": {"repo_url": "https://github.com/acme/OpenIDEA", "commit_sha": commit},
            "analysis": {"repo_url": "https://github.com/acme/OpenIDEA", "commit_sha": commit},
        }
    ]


def _record_kwargs(*, score: float = 80.0, audit_major: int = 2, commit: str = "abc1234") -> dict:
    evaluation = {
        "overall_score": score,
        "grade": "B",
        "dimensions": {
            "factual_accuracy": {"score": score},
            "structure": {"score": score - 2},
            "reader_value": {"score": score - 3},
            "author_style": {"score": score - 1},
            "markdown_correctness": {"score": score + 2},
            "reference_correctness": {"score": score},
        },
        "metrics": {"word_count": 2400, "char_count": 2600, "paragraph_count": 22, "section_count": 5, "unsupported_claims": 1},
    }
    final_validation = {
        "content": "## 标题\n\n正文",
        "title": "OpenIDEA 深度解读",
        "word_count": 2400,
        "final_audit": {
            "ok": audit_major == 0,
            "summary": f"确定性检查 {audit_major} 项问题",
            "counts": {"critical": 0, "major": audit_major, "minor": 1, "total": audit_major + 1},
            "checks": {"internal_fact_id": {"ok": True, "issue_count": 0}},
            "issues": [
                {
                    "code": "escaped_link",
                    "severity": "major",
                    "message": "链接括号被错误转义",
                    "location": "第 8 行",
                    "line": 8,
                    "status": "open",
                }
            ][:audit_major],
        },
        "quality_sections": [
            {
                "key": "markdown_format",
                "label": "Markdown 格式",
                "ok": audit_major == 0,
                "issue_count": audit_major,
                "severity_counts": {"major": audit_major},
                "metrics": {"findings": 0},
                "issues": [
                    {
                        "code": "escaped_link",
                        "message": "链接括号被错误转义",
                        "severity": "major",
                        "location_label": "第 8 行",
                        "line": 8,
                        "excerpt": "\\[链接\\]",
                        "status": "open",
                    }
                ][:audit_major],
            },
            {
                "key": "image_usage",
                "label": "图片使用情况",
                "ok": True,
                "issue_count": 0,
                "severity_counts": {},
                "metrics": {"findings": 0},
                "issues": [],
            },
        ],
        "editorial_quality": {
            "overall_score": score - 5,
            "chapter_repetition_degree": 0.2,
            "information_increment_score": score - 10,
            "ai_template_expressions_score": score - 15,
            "platform_reading_experience": {"score": score - 4, "ok": True, "issues": []},
            "issue_counts": {"major": audit_major},
        },
        "claim_coverage": {
            "claims_total": 12,
            "evidence_coverage_ratio": 0.75,
            "unverified_claims_count": 2,
            "conflicts_count": 0,
        },
        "markdown_validation": {
            "errors": ["排版：表格错误"] if audit_major else [],
            "warnings": [],
            "normalization": {"changed": bool(audit_major)},
        },
        "reference_quality": {"blockers": 0, "warnings": 1, "checked": 4},
        "quality_regression": {
            "summary": "阶段 6 个，问题 2 个，未关闭 1 个",
            "stages": [
                {
                    "stage": "writing",
                    "introduced_codes": ["escaped_link"],
                    "fixed_codes": [],
                    "prompt": {"template_key": "article", "template_version": "v3", "prompt_hash": "hash-w"},
                }
            ],
            "open_issues": [
                {
                    "code": "escaped_link",
                    "severity": "major",
                    "message": "链接括号被错误转义",
                    "first_seen_stage": "writing",
                    "reintroduced_stages": [],
                    "status": "open",
                }
            ],
            "prompt_provenance": {
                "writing": {"template_key": "article", "template_version": "v3", "prompt_hash": "hash-w"}
            },
        },
        "context_report": [
            {
                "stage": "writing",
                "label": "第1章素材",
                "truncated": True,
                "budget": 6000,
                "original_chars": 9000,
                "final_chars": 6000,
            },
            {"stage": "understand", "label": "素材", "truncated": False},
        ],
        "editorial_brief": {"core_question": "OpenIDEA 解决了什么真实问题"},
        "article_type_plan": {"article_type": "deep_analysis", "source": "explicit"},
        "narrative_plan": {"narrative_type": "technical_deep_dive"},
        "style": {"metrics": {"paragraph_count": 22}},
        "material_source": {"source_id": "src-openidea", "material_chars": 12000},
    }
    return {
        "run_id": f"run-{commit}-{int(score)}",
        "profile": {
            "run_id": f"run-{commit}-{int(score)}",
            "model": "deepseek-chat",
            "provider_name": "openai_compatible",
            "provider_label": "DeepSeek",
            "prompt_versions": {"writing": {"template": "article", "version": "v2"}},
            "tokens": {"input": 12000, "output": 4000},
            "duration_ms": 45000,
            "retry_count": 0,
            "config_snapshot": {
                "article_type": "deep_analysis",
                "platform": "wechat",
                "effective_style": {"emoji_level": "low", "paragraph_length": "short"},
                "author_brand_snapshot": {"author_name": "小奏"},
                "use_style": True,
                "source_ids": ["src-openidea"],
                "target_words": 3000,
            },
        },
        "evaluation": evaluation,
        "final_validation": final_validation,
        "config_snapshot": {
            "article_type": "deep_analysis",
            "platform": "wechat",
            "effective_style": {"emoji_level": "low", "paragraph_length": "short"},
            "author_brand_snapshot": {"author_name": "小奏"},
            "use_style": True,
            "source_ids": ["src-openidea"],
            "target_words": 3000,
            "instruction": "写一篇面向开发者的深度解读",
            "budgets": {"material_for_writing": 12000, "section_source_evidence": 6000},
        },
        "stage_prompts": [
            {
                "stage_key": "writing",
                "template_key": "article",
                "template_version": "v3",
                "prompt_hash": "hash-w",
                "model": "deepseek-chat",
                "attempt": 1,
            }
        ],
        "sources": _fake_sources(commit),
        "fixture": {
            "fixture_id": "openidea",
            "name": "OpenIDEA",
            "repo_url": "https://github.com/acme/OpenIDEA",
            "commit_sha": commit,
        },
        "manual_evaluation": {
            "overall": 82,
            "dimensions": {"factual_accuracy": 88, "reading_experience": 80},
            "notes": "技术细节准确，开头可再直接",
            "reviewer": "tester",
        },
        "notes": "Task 6 固定回归",
    }


def test_regression_record_captures_all_required_fields_and_fixture_commit():
    record = build_regression_record(**_record_kwargs(score=80.0, audit_major=2))
    assert record["run_id"].startswith("run-abc1234")
    assert record["fixture"]["fixture_id"] == "openidea"
    assert record["fixture"]["commit_sha"] == "abc1234"
    assert record["fixture"]["commit_verified"] is True
    assert record["fixture_signature"]
    assert record["prompt_versions"]["writing"]["template_version"] == "v3"
    assert record["prompt_versions"]["provenance"]["writing"]["prompt_hash"] == "hash-w"
    assert record["model"]["name"] == "deepseek-chat"
    assert record["platform"] == "wechat"
    assert record["article_type"] == "deep_analysis"
    assert record["author_style"]["effective_style"]["emoji_level"] == "low"
    assert record["context_budget"]["budgets"]["material_for_writing"] == 12000
    assert record["context_budget"]["truncation_count"] == 1
    assert record["article_length"]["word_count"] == 2400
    assert record["quality_metrics"]["overall_score"] == 80.0
    assert record["quality_metrics"]["final_audit"]["counts"]["major"] == 2
    assert record["quality_metrics"]["quality_sections"]["open_issue_count"] == 1
    assert record["manual_evaluation"]["overall"] == 82
    assert record["manual_evaluation"]["notes"] == "技术细节准确，开头可再直接"
    assert record["traceability"]["why"]["instruction"] == "写一篇面向开发者的深度解读"
    assert record["traceability"]["open_issues"]


def test_regression_history_persists_compares_versions_and_answers_questions(tmp_path):
    store = RegressionHistoryStore(tmp_path / "history.jsonl")
    first = store.append(build_regression_record(**_record_kwargs(score=76.0, audit_major=3)))
    second = store.append(build_regression_record(**_record_kwargs(score=88.0, audit_major=0)))

    records = store.list_records(fixture_id="openidea")
    assert [item["record_id"] for item in records] == [first["record_id"], second["record_id"]]
    assert store.latest("openidea")["record_id"] == second["record_id"]

    comparison = store.compare(fixture_id="openidea")
    assert comparison["comparable"] is True
    assert comparison["fixture_same"] is True
    assert comparison["verdict"] == "improved"
    assert comparison["counts"]["improved"] >= 1
    assert comparison["counts"]["regressed"] == 0
    metrics_by_key = {item["key"]: item for item in comparison["metrics"]}
    assert metrics_by_key["overall_score"]["direction"] == "improved"
    assert metrics_by_key["overall_score"]["delta"] == 12.0
    assert metrics_by_key["audit_major"]["direction"] == "improved"
    assert metrics_by_key["open_quality_issues"]["direction"] == "improved"
    # 配置变化可追溯（Prompt 版本未变，模型未变）
    changed_fields = {item["field"] for item in comparison["config_changes"]}
    assert "model" not in changed_fields

    # 人工评价可更新并持久化
    updated = store.update_manual_evaluation(
        second["record_id"],
        {"overall": 90, "notes": "第二版开头更直接", "reviewer": "tester"},
    )
    assert updated["manual_evaluation"]["overall"] == 90
    assert store.get(second["record_id"])["manual_evaluation"]["notes"] == "第二版开头更直接"

    answers = answer_acceptance_questions(store.get(second["record_id"]), first)
    assert set(answers.keys()) == {
        "why_written_this_way",
        "problem_stage",
        "prompts_used",
        "materials_not_entered_model",
        "unfixed_quality_issues",
        "improved_vs_previous",
    }
    assert "wechat" in answers["why_written_this_way"]["answer"]
    assert "writing" in answers["prompts_used"]["details"]
    assert answers["materials_not_entered_model"]["details"]["truncations"]
    assert answers["improved_vs_previous"]["details"]["verdict"] == "improved"

    # 不同 commit 的记录不可直接比较，避免把不同素材的变化当作版本改善
    other = store.append(
        build_regression_record(**_record_kwargs(score=95.0, audit_major=0, commit="def5678"))
    )
    cross = compare_regression_records(second, other)
    assert cross["comparable"] is False
    assert cross["fixture_same"] is False
    assert cross["verdict"] == "not_comparable"
    assert "commit" in " ".join(cross["comparable_reasons"])


def test_quality_gate_report_serializable_and_final_audit_contract():
    audit = run_final_audit(
        "## 标题\n\n正文 fact-7 与 \\[链接\\](https://example.com)。\n",
        platform="wechat",
        article_type="deep_analysis",
    )
    json.dumps(audit, ensure_ascii=False)
    assert audit["ok"] is False
    assert set(audit["checks"].keys()) >= {
        "internal_fact_id",
        "heading_hierarchy",
        "escapes",
        "table_format",
        "admonitions",
        "references",
        "line_ranges",
        "brand_positions",
    }
    assert audit["counts"]["critical"] >= 1
    assert audit["platform"] == "wechat"
    assert audit["article_type"] == "deep_analysis"
    assert audit["content_hash"]

    # 真实 Markdown 分析结果可直接作为分项报告输入
    analysis = analyze_markdown("## 标题\n\n正文。\n")
    sections = build_quality_report_sections(
        "## 标题\n\n正文。\n",
        markdown_analysis=analysis,
        image_report=analysis["image_report"],
    )
    assert len(sections) == 8
    assert all(item["ok"] for item in sections if item["key"] not in ("wechat_reading_experience",))


async def _seed_regression_run(
    app,
    article_id: str,
    *,
    content: str,
    model: str,
    prompt_version: str,
    commit_sha: str,
) -> str:
    from mediaflow.db.base import new_uuid
    from mediaflow.models.pipeline import GenerationRun, StageRun
    from mediaflow.models.source import Source

    container = app.state.container
    async with container.session_factory() as session:
        source = Source(
            url="https://github.com/acme/OpenIDEA",
            url_hash=new_uuid(),
            source_type="github",
            fetch_status="FETCHED",
            title="OpenIDEA",
            content="OpenIDEA 固定回归素材内容",
            markdown_content="OpenIDEA 固定回归素材内容",
            metadata_json={
                "repo_url": "https://github.com/acme/OpenIDEA",
                "commit_sha": commit_sha,
            },
            analysis={
                "repo_url": "https://github.com/acme/OpenIDEA",
                "commit_sha": commit_sha,
            },
        )
        session.add(source)
        await session.flush()
        final_validation = {
            "content": content,
            "title": "OpenIDEA 深度解读",
            "word_count": len(content.replace(" ", "").replace("\n", "")),
            "final_audit": {
                "ok": True,
                "summary": "确定性检查 0 项问题",
                "counts": {"critical": 0, "major": 0, "minor": 0, "total": 0},
                "checks": {"internal_fact_id": {"ok": True, "issue_count": 0}},
                "issues": [],
            },
            "quality_sections": [
                {
                    "key": "markdown_format",
                    "label": "Markdown 格式",
                    "ok": True,
                    "issue_count": 0,
                    "severity_counts": {},
                    "metrics": {"tables": 0},
                    "issues": [],
                }
            ],
            "editorial_quality": {
                "overall_score": 85.0,
                "chapter_repetition_degree": 0.1,
                "information_increment_score": 80.0,
                "ai_template_expressions_score": 82.0,
                "platform_reading_experience": {"score": 84.0, "ok": True, "issues": []},
                "issue_counts": {},
            },
            "claim_coverage": {
                "claims_total": 6,
                "evidence_coverage_ratio": 0.9,
                "unverified_claims_count": 0,
                "conflicts_count": 0,
            },
            "markdown_validation": {"errors": [], "warnings": [], "normalization": {"changed": False}},
            "reference_quality": {"blockers": 0, "warnings": 0, "checked": 2},
            "quality_regression": {
                "summary": "阶段 5 个，问题 0 个，未关闭 0 个",
                "stages": [
                    {
                        "stage": "writing",
                        "introduced_codes": [],
                        "fixed_codes": [],
                        "prompt": {
                            "template_key": "article",
                            "template_version": prompt_version,
                            "prompt_hash": f"hash-{prompt_version}",
                        },
                    }
                ],
                "open_issues": [],
                "prompt_provenance": {
                    "writing": {
                        "template_key": "article",
                        "template_version": prompt_version,
                        "prompt_hash": f"hash-{prompt_version}",
                    }
                },
            },
            "context_report": [
                {
                    "stage": "writing",
                    "label": "第1章素材",
                    "truncated": True,
                    "budget": 6000,
                    "original_chars": 9000,
                    "final_chars": 6000,
                }
            ],
            "editorial_brief": {"core_question": "OpenIDEA 解决了什么问题"},
            "article_type_plan": {"article_type": "deep_analysis", "source": "explicit"},
            "narrative_plan": {"narrative_type": "technical_deep_dive"},
            "style": {"metrics": {"paragraph_count": 4}},
            "material_source": {"source_id": source.id, "material_chars": 200},
        }
        run = GenerationRun(
            article_id=article_id,
            source_id=source.id,
            mode="creative",
            status="SUCCESS",
            stage_outputs={"final_validation": final_validation},
            config_snapshot={
                "article_type": "deep_analysis",
                "platform": "wechat",
                "effective_style": {"emoji_level": "low", "paragraph_length": "short"},
                "author_brand_snapshot": {"author_name": "小奏"},
                "use_style": True,
                "source_ids": [source.id],
                "target_words": 3000,
                "instruction": "写一篇深度解读",
                "model": model,
                "provider_name": "openai_compatible",
                "budgets": {"material_for_writing": 12000},
            },
            prompt_versions={
                "writing": {"template": "article", "version": prompt_version}
            },
            model=model,
            provider_name="openai_compatible",
            target_words=3000,
            extra={},
        )
        session.add(run)
        await session.flush()
        stage = StageRun(
            run_id=run.id,
            stage_key="writing",
            status="SUCCESS",
            template_key="article",
            template_version=prompt_version,
            model=model,
            provider_name="openai_compatible",
            prompt_hash=f"hash-{prompt_version}",
        )
        session.add(stage)
        await session.commit()
        return run.id


async def test_regression_api_records_history_compare_and_explain(app, client):
    article_resp = await client.post(
        "/api/v1/articles",
        json={"title": "OpenIDEA 回归", "content": "## 标题\n\n正文。\n"},
    )
    assert article_resp.status_code == 200, article_resp.text
    article_id = article_resp.json()["id"]
    content = (
        "## 核心机制\n\nOpenIDEA 把复杂配置收敛成一条命令，读者可以快速判断它是否适合自己。\n\n"
        "## 适合谁\n\n个人开发者可以先试用，团队规模化使用前需要评估限制。\n"
    )
    run_id = await _seed_regression_run(
        app,
        article_id,
        content=content,
        model="model-a",
        prompt_version="v2",
        commit_sha="abc1234",
    )
    fixture = {
        "fixture_id": "openidea",
        "name": "OpenIDEA",
        "repo_url": "https://github.com/acme/OpenIDEA",
        "commit_sha": "abc1234",
    }
    resp = await client.post(
        f"/api/v1/pipeline/runs/{run_id}/regression-record",
        json={
            "fixture": fixture,
            "manual_evaluation": {"overall": 80, "notes": "首版", "reviewer": "tester"},
            "notes": "回归基线",
        },
    )
    assert resp.status_code == 200, resp.text
    first = resp.json()["record"]
    assert first["run_id"] == run_id
    assert first["fixture"]["commit_sha"] == "abc1234"
    assert first["prompt_versions"]["writing"]["template_version"] == "v2"
    assert first["model"]["name"] == "model-a"
    assert first["platform"] == "wechat"
    assert first["article_type"] == "deep_analysis"
    assert first["author_style"]["effective_style"]["emoji_level"] == "low"
    assert first["context_budget"]["truncation_count"] == 1
    assert first["article_length"]["word_count"] > 0
    assert first["quality_metrics"]["overall_score"] is not None
    assert first["manual_evaluation"]["overall"] == 80

    # 第二个 run：同素材同 commit、更好模型/Prompt
    run2 = await _seed_regression_run(
        app,
        article_id,
        content=content + "\n## 限制\n\n当前只支持 macOS 本地运行。\n",
        model="model-b",
        prompt_version="v3",
        commit_sha="abc1234",
    )
    resp2 = await client.post(
        f"/api/v1/pipeline/runs/{run2}/regression-record",
        json={"fixture": fixture},
    )
    assert resp2.status_code == 200, resp2.text
    second = resp2.json()["record"]

    history = await client.get("/api/v1/pipeline/regression/history?fixture_id=openidea")
    assert history.status_code == 200
    assert history.json()["count"] == 2
    assert history.json()["records"][0]["record_id"] == first["record_id"]

    compare = await client.post(
        "/api/v1/pipeline/regression/compare",
        json={"before_id": first["record_id"], "after_id": second["record_id"]},
    )
    assert compare.status_code == 200, compare.text
    comparison = compare.json()
    assert comparison["comparable"] is True
    assert comparison["fixture_same"] is True
    changed = {item["field"] for item in comparison["config_changes"]}
    assert "model" in changed and "prompt_versions" in changed

    explain = await client.get(
        f"/api/v1/pipeline/regression/records/{second['record_id']}/explain"
    )
    assert explain.status_code == 200
    answers = explain.json()["answers"]
    assert set(answers.keys()) == {
        "why_written_this_way",
        "problem_stage",
        "prompts_used",
        "materials_not_entered_model",
        "unfixed_quality_issues",
        "improved_vs_previous",
    }
    assert answers["improved_vs_previous"]["details"]["comparable"] is True

    update = await client.put(
        f"/api/v1/pipeline/regression/records/{second['record_id']}/manual-evaluation",
        json={"overall": 91, "notes": "第二版更完整", "reviewer": "tester"},
    )
    assert update.status_code == 200, update.text
    assert update.json()["record"]["manual_evaluation"]["overall"] == 91

    run_explain = await client.get(f"/api/v1/pipeline/runs/{run_id}/regression-explain")
    assert run_explain.status_code == 200, run_explain.text
    assert run_explain.json()["answers"]["prompts_used"]["details"]["writing"]["template_version"] == "v2"
