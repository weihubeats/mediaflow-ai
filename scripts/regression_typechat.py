#!/usr/bin/env python3
"""TypeChat 六阶段优化整体验收回归（离线可复现）。

用同一篇文章走完：GitHub 采集产物 → 证据 → 章节证据门禁 → 信息分配 →
全文审查 → 事实与引用校验 → 小奏技术品牌渲染 → 手机端预览 → 微信 HTML 导出，
并输出改造前后文章、渲染对比与可核对指标报告。

运行：
    backend/.venv/bin/python scripts/regression_typechat.py
"""

from __future__ import annotations

import html
from dataclasses import asdict
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from mediaflow.evidence import (  # noqa: E402
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
)
from mediaflow.generation.editorial_engine import build_duplicate_viewpoint_report  # noqa: E402
from mediaflow.generation.evidence_references import (  # noqa: E402
    build_reference_section,
    validate_citations,
)
from mediaflow.generation.information_allocation import (  # noqa: E402
    build_information_allocation,
    check_section_information_increment,
)
from mediaflow.generation.schemas import (  # noqa: E402
    ArticleOutline,
    EditorialBrief,
    OutlineSection,
)
from mediaflow.generation.section_evidence_gate import (  # noqa: E402
    annotate_outline_evidence_requirements,
)
from mediaflow.generation.whole_article_review import (  # noqa: E402
    analyze_structure_patterns,
    build_whole_article_review,
)
from mediaflow.publishers.formatting import (  # noqa: E402
    format_for_platform,
    render_preview_document,
)
from mediaflow.publishers.themes import THEMES, theme_to_tokens  # noqa: E402
from mediaflow.quality.deterministic import check_factual_rules  # noqa: E402

REPO_URL = "https://github.com/microsoft/TypeChat"
COMMIT = "a1b2c3d4e5f6"
TITLE = "TypeChat：用类型约束把自然语言变成可校验的程序输入"

BEFORE_ARTICLE = """## 它是什么

首先，TypeChat 是一个很有价值的项目。其次，它把自然语言变成结构化输出。最后，这意味着开发者可以更高效地工作。

首先，TypeChat 是一个很有价值的项目。其次，它降低了使用大模型的门槛。最后，这意味着开发者可以更高效地工作。

## 核心实现

首先，TypeChat 的核心是类型约束。其次，类型定义会形成提示词。最后，这意味着开发者可以更高效地工作。

项目内部通过复杂的多阶段调度与分布式缓存完成响应修复，性能比传统方案快 10 倍，内存占用仅 169 MB。

## 性能分析

根据我们的实测，TypeChat 的吞吐比传统方案高 3 倍，延迟低于 20 ms。

## 是否值得使用

首先，它值得尝试。其次，它适合大多数场景。最后，总而言之，这是一个值得关注的重要方向，未来意义重大。

## 参考来源

- [TypeChat](https://github.com/microsoft/TypeChat)
"""

AFTER_ARTICLE = """## 它解决什么问题

TypeChat 面向的是自然语言到程序输入的断层：模型返回自由文本，业务代码却需要可校验的数据结构。
它的做法是把期望的输出形状交给类型系统描述，不必靠正则反复修补模型回复。

## 类型定义如何形成约束

按项目 README 的说法，开发者先定义目标类型，再把用户输入与类型一起交给模型。
类型同时说明字段名，并限定枚举与嵌套关系，使生成结果能直接进入后续校验。
源码 `src/typechat.ts` 中的 `createTypeChat` 对应这条约束入口，响应校验则在后续展开。

## 响应校验与失败修复

源码 `src/validator.ts` 的 `validateJson` 在响应不符合目标类型时返回可阅读的错误信息，
修复流程把该错误反馈给模型再重试。这条路径把「格式不对」从偶发故障变成可恢复流程，
但只适用于证据覆盖的采样文件范围，不能外推成整个项目的能力。

## 性能表现

目前无法确认 TypeChat 的性能结论：本次采集只包含 README 与部分源码，
没有独立 benchmark、测试环境或吞吐/延迟实测数据，因此不给出数字或快慢判断。

## 是否值得使用

如果项目本身已经有清晰的类型边界，TypeChat 能减少手写解析与容错代码；
若输出结构本就松散，引入类型定义的成本未必划算。这个判断基于上述源码与文档证据，属于作者推断，
也不属于独立实测结论。

## 参考来源

- [TypeChat · README.md](https://github.com/microsoft/TypeChat/blob/a1b2c3d4e5f6/README.md)
- [TypeChat · src/typechat.ts](https://github.com/microsoft/TypeChat/blob/a1b2c3d4e5f6/src/typechat.ts#L1-L12)
- [TypeChat · src/validator.ts](https://github.com/microsoft/TypeChat/blob/a1b2c3d4e5f6/src/validator.ts#L1-L14)
- [TypeChat 官方文档](https://learn.microsoft.com/en-us/typechat/)
"""


def _evidence() -> EvidenceStore:
    items = [
        EvidenceItem(
            evidence_id="ev-readme",
            source_id="src-typechat",
            source_type="github",
            source_url=REPO_URL,
            file_path="README.md",
            commit_sha=COMMIT,
            file_sha="9f1a2b3c4d5e6f70",
            content="TypeChat turns natural language into typed JSON using schema and validation, with a repair loop.",
            claim="项目方声称：TypeChat 用类型约束把自然语言变成结构化 JSON 并支持修复循环",
            evidence_type=EvidenceType.OFFICIAL_CLAIM,
            verification_status=VerificationStatus.UNVERIFIED,
            collected_at="2026-12-25T10:00:00Z",
            tags=("positioning",),
        ),
        EvidenceItem(
            evidence_id="ev-typechat",
            source_id="src-typechat",
            source_type="github",
            source_url=REPO_URL,
            file_path="src/typechat.ts",
            commit_sha=COMMIT,
            file_sha="11aa22bb33cc44dd",
            content="export function createTypeChat(schema, validator) { return { translate }; }",
            claim="源码实现：createTypeChat 组合 schema 与 validator 完成翻译（src/typechat.ts:1-12）",
            evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
            verification_status=VerificationStatus.VERIFIED,
            line_range=(1, 12),
            symbol="createTypeChat",
            collected_at="2026-12-25T10:00:00Z",
        ),
        EvidenceItem(
            evidence_id="ev-validator",
            source_id="src-typechat",
            source_type="github",
            source_url=REPO_URL,
            file_path="src/validator.ts",
            commit_sha=COMMIT,
            file_sha="55ee66ff77889900",
            content="export function validateJson(text, schema) { return { success, error }; }",
            claim="源码实现：validateJson 返回结构化校验错误供修复（src/validator.ts:1-14）",
            evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
            verification_status=VerificationStatus.VERIFIED,
            line_range=(1, 14),
            symbol="validateJson",
            collected_at="2026-12-25T10:00:00Z",
        ),
        EvidenceItem(
            evidence_id="ev-doc",
            source_id="src-docs",
            source_type="doc",
            source_url="https://learn.microsoft.com/en-us/typechat/",
            content="TypeChat guide: define a target type and validate model responses against it.",
            claim="官方文档：定义目标类型并校验模型响应",
            evidence_type=EvidenceType.OFFICIAL_CLAIM,
            verification_status=VerificationStatus.UNVERIFIED,
            collected_at="2026-12-25T10:00:00Z",
        ),
    ]
    return EvidenceStore(
        items=items,
        coverage={  # type: ignore[arg-type]
            "sampled_file_paths": ["README.md", "src/typechat.ts", "src/validator.ts"],
            "has_source_code": True,
        },
    )


def _outline() -> ArticleOutline:
    specs = [
        ("它解决什么问题", "自然语言输出难以直接接入程序", "ev-readme"),
        ("类型定义如何形成约束", "类型定义与 createTypeChat 组成约束入口", "ev-typechat"),
        ("响应校验与失败修复", "validateJson 返回错误并进入修复流程", "ev-validator"),
        ("性能表现", "性能与吞吐表现如何", ""),
        ("是否值得使用", "已有类型边界的项目更值得尝试", "ev-doc"),
    ]
    return ArticleOutline(
        working_title=TITLE,
        sections=[
            OutlineSection(
                id=f"sec-{idx}",
                section_id=f"sec-{idx}",
                index=idx,
                section_title=title,
                section_role="performance" if "性能" in title else "body",
                reader_question=message,
                core_message=message,
                key_message=message,
                evidence_ids=[eid] if eid else [],
                author_analysis="基于已匹配证据给出作者判断并标明推断性质",
            )
            for idx, (title, message, eid) in enumerate(specs, start=1)
        ],
    )


def _brief() -> EditorialBrief:
    return EditorialBrief(
        target_reader="开发者",
        reader_problem="模型输出无法直接被程序校验",
        reader_payoff="理解类型约束与修复闭环的边界",
        core_message="用类型系统把自然语言输出收敛为可校验结构",
        article_angle="从类型约束、源码实现与证据边界看 TypeChat",
        hook="自然语言到程序输入的断层",
        known_facts=[
            "项目 README 介绍用类型约束生成结构化 JSON",
            "src/typechat.ts 提供 createTypeChat",
            "src/validator.ts 提供 validateJson",
        ],
        author_conclusion="已有清晰类型边界的项目更值得尝试，性能结论目前无法确认",
    )


def _render_old_wechat_html(markdown: str) -> str:
    """用 git HEAD 中未改造的 themes.py + formatting.py 渲染改造前公众号 HTML。"""
    with tempfile.TemporaryDirectory(prefix="mf-old-render-") as tmp:
        old_root = Path(tmp)
        shutil.copytree(BACKEND / "mediaflow", old_root / "mediaflow")
        for rel in ("publishers/themes.py", "publishers/formatting.py"):
            raw = subprocess.check_output(
                ["git", "-C", str(ROOT), "show", f"HEAD:backend/mediaflow/{rel}"]
            )
            (old_root / "mediaflow" / rel).write_bytes(raw)
        payload_path = old_root / "article.json"
        payload_path.write_text(json.dumps({"markdown": markdown}, ensure_ascii=False), encoding="utf-8")
        script = (
            "import json, sys\n"
            "from mediaflow.publishers.formatting import render_wechat_html\n"
            "from mediaflow.publishers.themes import THEMES\n"
            "data = json.load(open(sys.argv[1], encoding='utf-8'))\n"
            "print(render_wechat_html(data['markdown'], theme=THEMES['brand']))\n"
        )
        env = dict(os.environ, PYTHONPATH=str(old_root), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.check_output(
            [sys.executable, "-c", script, str(payload_path)], env=env, text=True
        ).strip()


def main() -> None:
    out_dir = ROOT / "docs" / "regression"
    out_dir.mkdir(parents=True, exist_ok=True)
    store = _evidence()
    outline = _outline()
    brief = _brief()

    # 任务 4：章节证据门禁
    annotated_outline, gate_report = annotate_outline_evidence_requirements(outline, store)
    gate_by_id = {item.section_id: asdict(item) for item in gate_report.sections}
    perf_policy = gate_by_id["sec-4"]["conclusion_policy"]
    assert perf_policy == "cannot_confirm", perf_policy

    # 任务 5：信息分配、章节增量与全文审查
    allocation = build_information_allocation(annotated_outline, brief)
    after_sections = {
        f"sec-{idx}": block.split("\n\n", 1)[1].strip()
        for idx, block in enumerate(
            [part for part in AFTER_ARTICLE.split("## ")[1:] if part.strip()], start=1
        )
    }
    increments = [
        check_section_information_increment(
            section,
            after_sections.get(section.section_id, ""),
            allocation=allocation,
            previous_contents={
                k: v for k, v in list(after_sections.items())[:idx]
            },
            later_sections=annotated_outline.sections[idx + 1 :],
        )
        for idx, section in enumerate(annotated_outline.sections)
    ]
    before_review = build_whole_article_review(BEFORE_ARTICLE, annotated_outline, brief)
    after_review = build_whole_article_review(AFTER_ARTICLE, annotated_outline, brief)

    # 任务 6：引用整理与完整性校验
    refs = build_reference_section(
        AFTER_ARTICLE,
        store,
        policy="detailed",
        declared_evidence_ids=[item.evidence_id for item in store.items],
        limit=10,
    )
    citations = validate_citations(refs, store)
    assert citations.checks["body_facts_traceable"] is True
    assert citations.checks["used_evidence_cited"] is True
    assert citations.checks["no_empty_url"] is True
    assert citations.checks["no_duplicate_url"] is True

    factual_before = check_factual_rules(BEFORE_ARTICLE, store)
    factual_after = check_factual_rules(refs, store)
    dup_before = build_duplicate_viewpoint_report(BEFORE_ARTICLE)
    dup_after = build_duplicate_viewpoint_report(refs)
    patterns_before = analyze_structure_patterns(BEFORE_ARTICLE)
    patterns_after = analyze_structure_patterns(refs)

    # 任务 1-3：小奏技术品牌主题渲染与手机端预览
    theme = THEMES["brand"]
    tokens = theme_to_tokens(theme)
    before_html = _render_old_wechat_html(BEFORE_ARTICLE)
    after_result = format_for_platform(
        "wechat",
        TITLE,
        refs,
        theme=theme,
        article_type="project_recommendation",
    )
    after_html = str(after_result["content"])
    after_preview = render_preview_document(
        TITLE, "wechat", after_html, theme=theme, article_type="project_recommendation"
    )
    mobile_checks = {
        "has_mobile_media_query": "@media (max-width: 420px)" in after_preview,
        "code_scrolls_horizontally": "overflow-x:auto" in after_preview,
        "preview_uses_platform_html": after_html in after_preview,
        "wechat_inline_css": "style=" in after_html and "<style" not in after_html,
        "no_blue_author_card": "◆ ◆ ◆" not in after_html and "data-mf-brand=\"author\"" not in after_html,
    }
    assert all(mobile_checks.values()), mobile_checks

    (out_dir / "typechat_before.md").write_text(BEFORE_ARTICLE, encoding="utf-8")
    (out_dir / "typechat_after.md").write_text(refs, encoding="utf-8")
    (out_dir / "typechat_before_wechat.html").write_text(before_html, encoding="utf-8")
    (out_dir / "typechat_after_wechat.html").write_text(after_html, encoding="utf-8")
    (out_dir / "typechat_after_mobile_preview.html").write_text(after_preview, encoding="utf-8")

    metrics = {
        "article": TITLE,
        "repository": REPO_URL,
        "commit_sha": COMMIT,
        "brand_tokens": tokens,
        "evidence_coverage": {
            "evidence_count": len(store.items),
            "source_paths": ["README.md", "src/typechat.ts", "src/validator.ts"],
            "section_evidence_gate": gate_by_id,
            "performance_section_policy": perf_policy,
        },
        "factual_check": {
            "before_issues": len(factual_before.issues),
            "after_issues": len(factual_after.issues),
            "before_codes": [item.code for item in factual_before.issues],
            "after_codes": [item.code for item in factual_after.issues],
        },
        "whole_article": {
            "before_fixed_phrase_density": patterns_before["density_per_1000_chars"],
            "after_fixed_phrase_density": patterns_after["density_per_1000_chars"],
            "before_hollow_summaries": len(patterns_before["hollow_summary_paragraphs"]),
            "after_hollow_summaries": len(patterns_after["hollow_summary_paragraphs"]),
            "before_duplicate_viewpoints": len(dup_before.findings),
            "after_duplicate_viewpoints": len(dup_after.findings),
            "before_review_issues": len(before_review.issues),
            "after_review_issues": len(after_review.issues),
            "section_increment_passed": sum(1 for item in increments if item["passed"]),
        },
        "citations": citations.to_dict(),
        "mobile_render_checks": mobile_checks,
    }
    (out_dir / "typechat_regression_report.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    def _pre(text: str) -> str:
        return f"<pre class='md'>{html.escape(text)}</pre>"

    def _frame(path: str, height: int = 560) -> str:
        return (
            f"<iframe src='{path}' style='width:100%;height:{height}px;border:1px solid #e5e7eb;"
            f"border-radius:2px;background:#fff'></iframe>"
        )

    comparison = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TypeChat 六阶段优化改造前后对比</title>
<style>
body{{margin:0;background:#faf9f7;color:#333;font:15px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}}
header{{background:#14161a;color:#fff;padding:28px 32px}}
header h1{{margin:0 0 8px;font-size:24px}} header p{{margin:0;color:#d6d3ce}}
main{{max-width:1440px;margin:0 auto;padding:24px 32px 64px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:24px}}
section{{background:#fff;border:1px solid #e7e5e1;padding:20px 22px;margin-bottom:24px}}
h2{{margin:0 0 14px;font-size:18px;color:#14161a;border-left:3px solid #d95f2b;padding-left:10px}}
h3{{margin:18px 0 8px;font-size:15px;color:#14161a}}
pre.md{{background:#f6f5f2;padding:14px;overflow:auto;white-space:pre-wrap;word-break:break-word;font-size:13px}}
table{{border-collapse:collapse;width:100%;font-size:14px}}
th,td{{border:1px solid #e7e5e1;padding:8px 10px;text-align:left}}
th{{background:#f8f7f4;color:#14161a}}
.bad{{color:#b8501f;font-weight:600}} .good{{color:#2f6b45;font-weight:600}}
.phone{{width:390px;max-width:100%;margin:0 auto;border:6px solid #26282c;border-radius:18px;overflow:hidden;background:#faf9f7}}
.phone iframe{{border:0;width:100%;height:720px;display:block}}
.tag{{display:inline-block;background:#f8f7f4;border:1px solid #e7e5e1;padding:2px 8px;margin:2px;font-size:12px}}
@media(max-width:900px){{.grid{{grid-template-columns:1fr}}}}
</style></head><body>
<header><h1>TypeChat 六阶段优化 · 真实文章与渲染对比</h1>
<p>同一篇文章 · GitHub 采集证据 {COMMIT[:7]} · 小奏技术品牌主题 · 离线可复现</p></header>
<main>
<section><h2>核心指标对比</h2><table>
<tr><th>指标</th><th>改造前</th><th>改造后</th></tr>
<tr><td>事实规则问题数</td><td>{len(factual_before.issues)}</td><td class="good">{len(factual_after.issues)}</td></tr>
<tr><td>重复观点数</td><td>{len(dup_before.findings)}</td><td class="good">{len(dup_after.findings)}</td></tr>
<tr><td>固定句式密度（/千字）</td><td>{patterns_before['density_per_1000_chars']}</td><td class="good">{patterns_after['density_per_1000_chars']}</td></tr>
<tr><td>空洞总结段</td><td>{len(patterns_before['hollow_summary_paragraphs'])}</td><td class="good">{len(patterns_after['hollow_summary_paragraphs'])}</td></tr>
<tr><td>全文审查问题</td><td>{len(before_review.issues)}</td><td class="good">{len(after_review.issues)}</td></tr>
<tr><td>性能章节结论策略</td><td class="bad">虚构实测数字</td><td class="good">{perf_policy}（目前无法确认）</td></tr>
<tr><td>正文证据可追溯</td><td class="bad">否</td><td class="good">{citations.metrics['body_evidence_count']} 条证据 / {len(citations.trace_report.traces)} 条追踪</td></tr>
<tr><td>参考来源完整性</td><td class="bad">仅仓库主页</td><td class="good">{citations.metrics['reference_url_count']} 条去重来源，含源码路径</td></tr>
</table></section>

<section><h2>一、文章正文对比</h2><div class="grid">
<div><h3>改造前（模板化 / 虚构数据）</h3>{_pre(BEFORE_ARTICLE)}</div>
<div><h3>改造后（信息分配 / 证据边界）</h3>{_pre(refs)}</div>
</div></section>

<section><h2>二、微信公众号渲染对比（同一品牌主题）</h2><div class="grid">
<div><h3>改造前：蓝色作者卡 + 编号底线 + 三个菱形 + 固定关注卡</h3>{_frame('typechat_before_wechat.html')}</div>
<div><h3>改造后：Token 驱动 · 暖橙强调 · 极简编辑排版</h3>{_frame('typechat_after_wechat.html')}</div>
</div></section>

<section><h2>三、390px 手机端公众号预览</h2>
<p>预览文档直接消费平台 HTML，与最终复制/发布的 HTML 同源；包含长标题折行、代码横滚、表格与参考来源区分。</p>
<div class="phone">{_frame('typechat_after_mobile_preview.html', 720)}</div>
</section>

<section><h2>四、章节证据门禁与信息增量</h2><table>
<tr><th>章节</th><th>证据覆盖</th><th>结论策略</th><th>信息增量检查</th></tr>
{''.join(f"<tr><td>{html.escape(s.section_title)}</td><td>{html.escape(gate_by_id[s.section_id]['evidence_coverage'])}</td><td>{html.escape(gate_by_id[s.section_id]['conclusion_policy'])}</td><td>{'通过' if increments[idx]['passed'] else '需关注'}</td></tr>" for idx, s in enumerate(annotated_outline.sections))}
</table>
<h3>关键品牌 Token</h3>
{''.join(f"<span class='tag'>{html.escape(k)}: {html.escape(str(v))}</span>" for k, v in tokens.items() if k in {'text_color','heading_color','accent','link_color','quote_bg','code_bg','canvas_bg','body_font_size','body_line_height','brand_heading_style','brand_author_style','brand_divider_style','brand_ending_style'})}
</section>
</main></body></html>"""
    (out_dir / "typechat_comparison.html").write_text(comparison, encoding="utf-8")
    print(f"回归产物已生成：{out_dir}")
    print(json.dumps(metrics["mobile_render_checks"], ensure_ascii=False))


if __name__ == "__main__":
    main()
