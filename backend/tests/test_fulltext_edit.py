"""全文编辑与结构优化回归测试（OpenIDEA 本次/上一版文章特征）。

覆盖：
- Outline 每章唯一职责契约字段；
- 写作完成后语义重复分析：同一事实、同一结论、机械过渡、结尾复述；
- 合理重复引用：开头钩子 + 正文完整分析、深度分析保留性能口径；
- 项目推荐与深度分析采用不同的精简策略；
- 修复策略以合并/删除/重写为主，不通过新增总结段落消除重复。
"""

from __future__ import annotations

from mediaflow.pipeline.fulltext_edit import (
    apply_section_edit_contracts,
    build_fulltext_edit_plan,
    render_fulltext_edit_plan,
)
from mediaflow.pipeline.whole_article import build_whole_article_review
from tests.test_editorial_planning import (
    OPENIDEA_FACTS,
    _clean_openidea_article,
    _openidea_brief,
    _openidea_outline,
)


def _repetitive_openidea_article() -> str:
    """模拟上一版：开头、正文、结尾反复讲同一卖点/限制/数据。"""
    return (
        "## 先看性能\n\n"
        "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，这个数字很亮眼。"
        "插件 API 也有扩展能力，但生态还不成熟。\n\n"
        "## 性能分析\n\n"
        "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms。"
        "因此它的性能承诺在开源项目中并不多见，插件 API 的生态限制也不容忽视。\n\n"
        "## 插件生态\n\n"
        "插件 API 支持扩展，但生态还不成熟，这是限制。\n\n"
        "此外，OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms。"
        "综上所述，插件 API 生态还不成熟。\n\n"
        "## 总结\n\n"
        "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，插件 API 生态还不成熟。"
        "因此选择前需要谨慎。\n"
    )


def test_outline_sections_carry_unique_edit_contract():
    outline = apply_section_edit_contracts(_openidea_outline())
    contracts = outline["edit_contracts"]
    assert len(contracts) == len(outline["sections"])
    first = contracts[0]
    assert first["core_question"]
    assert first["new_information_required"]
    assert first["unique_responsibility"]
    assert first["reusable_facts"]
    assert first["forbidden_repeats"]
    assert first["neighbor_relation"]["next"] == "索引层的代价"
    assert "section-1" == outline["sections"][0]["section_id"]


def test_clean_openidea_article_passes_fulltext_edit_plan():
    plan = build_fulltext_edit_plan(
        _clean_openidea_article(),
        outline_sections=_openidea_outline()["sections"],
        facts=OPENIDEA_FACTS,
        brief=_openidea_brief(),
        article_type="project_recommendation",
    )
    assert plan["ok"] is True, plan["issues"]
    assert plan["must_fix"] == []
    assert any(item["type"] == "opening_hook_reuse" for item in plan["allowed_reuse"])


def test_repetitive_openidea_article_is_located_and_has_merge_delete_rewrite_strategy():
    plan = build_fulltext_edit_plan(
        _repetitive_openidea_article(),
        outline_sections=_openidea_outline()["sections"],
        facts=OPENIDEA_FACTS,
        brief=_openidea_brief(),
        article_type="project_recommendation",
    )
    types = {item["issue_type"] for item in plan["issues"]}
    assert "repeated_fact_display" in types
    assert "repeated_conclusion" in types
    assert plan["must_fix"]
    assert plan["actions"]["merge_sections"]
    assert plan["actions"]["rewrite_sections"]
    assert all(
        issue["action"] in {"merge", "delete", "rewrite"}
        for issue in plan["issues"]
    )
    rendered = render_fulltext_edit_plan(plan)
    assert "优先合并/删除/重写" in rendered
    assert "不通过增加总结段落" in rendered


def test_project_recommendation_and_deep_analysis_use_different_rules():
    article = _repetitive_openidea_article()
    project = build_fulltext_edit_plan(
        article,
        outline_sections=_openidea_outline()["sections"],
        facts=OPENIDEA_FACTS,
        article_type="project_recommendation",
    )
    deep = build_fulltext_edit_plan(
        article,
        outline_sections=_openidea_outline()["sections"],
        facts=OPENIDEA_FACTS,
        article_type="deep_analysis",
    )
    assert "删除低价值技术细节" in project["article_type_note"]
    assert "保留必要论证、证据与性能口径" in deep["article_type_note"]
    assert "删除低价值技术细节" not in deep["article_type_note"]


def test_whole_article_flags_repeated_fixed_transitions_without_asking_to_add_transitions():
    article = (
        "## 性能\n\n首先看 OpenIDEA 的性能指标。\n\n"
        "## 架构\n\n其次看采集层、索引层与服务层。\n\n"
        "## 边界\n\n最后看适用边界。\n"
    )
    report = build_whole_article_review(article)
    edit_types = {item["issue_type"] for item in report["edits"]}
    assert "repeated_cross_section_transition" in edit_types
    assert "weak_cross_section_flow" not in edit_types
    for item in report["edits"]:
        assert "增加章节之间的逻辑承接" not in item.get("suggestion", "")
