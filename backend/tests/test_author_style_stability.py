"""作者风格稳定性、模板复用检测与 AI 套话识别回归测试。

覆盖用户反馈的典型模板化表达（「我的判断是」「这也是我把它放在……的原因」
「这并不表示现在不能用」「下一步很具体」「现阶段把它当作」「说白了」「值得注意的是」）：
- 单次出现不判问题（不是关键词黑名单）；
- 同一篇内重复使用才提示；
- 近期多篇文章反复出现相同开头/过渡句/结尾/句式框架时提示；
- 稳定表达习惯只从多篇终稿学习，单篇/低频不固化；
- 网络热词与夸张表达单独护栏，不删除技术判断；
- DeAI 规则扫描集成新规则且干净技术文章不误报。
"""

from __future__ import annotations

from mediaflow.deai.analyzer import rule_scan
from mediaflow.style.expression_habits import (
    extract_stable_expression_habits,
    render_stable_habits,
)
from mediaflow.style.template_reuse import (
    build_style_guard_report,
    detect_cross_article_reuse,
    detect_repeated_sentence_patterns,
    detect_slang_exaggeration,
    detect_template_expressions,
    extract_article_voice_profile,
    render_recent_patterns_guidance,
    render_style_guard_guidance,
    summarize_recent_patterns,
)

TEMPLATE_ARTICLE = """# OpenIDEA 值不值得试

我的判断是，OpenIDEA 适合想把项目推荐做成稳定栏目的人。

这也是我把它放在推荐清单前面的原因。这并不表示现在不能用，只是插件生态还需要时间。

说白了，先把读者最关心的问题讲清楚。值得注意的是，性能数据要写清测试口径。

我的判断是，这个项目值得先试，再决定是否扩大使用。

下一步很具体：先跑通官方示例。现阶段把它当作一个内容生产助手更合适。
"""

CLEAN_ARTICLE = """# 队列写入为什么快了 42%

`src/core.py` 把写入队列拆成 3 个分区，批量提交减少了系统调用。测试条件是单机、顺序写、WAL 模式。

随机写的代价更高，因为每个分区都要维护独立索引。现有基准没有覆盖高并发场景，这部分结论仍待验证。

如果团队主要处理顺序日志，可以先在测试环境跑一遍 bench/ 下的脚本，再决定是否切换。
"""


def test_single_template_expression_is_not_flagged_but_repeat_is():
    single = "我的判断是，这个项目适合小团队先试。"
    report = detect_template_expressions(single)
    assert report["hits"], "应记录句式框架命中"
    assert report["issues"] == [], "单次出现属于正常表达，不应判问题"

    repeated = detect_template_expressions(TEMPLATE_ARTICLE)
    kinds = {(i["kind"], i.get("pattern_key")) for i in repeated["issues"]}
    assert ("within_article_template_reuse", "judgment_announcement") in kinds
    # 其余用户点名的表达只出现一次，不应单独成为问题
    keys = {i.get("pattern_key") for i in repeated["issues"]}
    assert "reason_placement" not in keys
    assert "soft_negation" not in keys
    assert "next_step_frame" not in keys
    assert "stage_positioning" not in keys
    assert "notice_filler" not in keys


def test_template_frames_match_variable_slots_not_only_keywords():
    hits = {h["key"] for h in detect_template_expressions(TEMPLATE_ARTICLE)["hits"]}
    assert {
        "judgment_announcement",
        "reason_placement",
        "soft_negation",
        "next_step_frame",
        "stage_positioning",
        "filler_opener",
        "notice_filler",
    } <= hits
    # 槽位内容变化仍然命中同一框架
    variant = "这也是我把它排在后面的原因。这并不表示它不适合小团队。"
    variant_keys = {h["key"] for h in detect_template_expressions(variant)["hits"]}
    assert {"reason_placement", "soft_negation"} <= variant_keys


def test_within_article_repeated_sentence_openings_detected():
    article = (
        "这个项目把队列拆成 3 个分区。这个项目默认开启 WAL 模式。\n\n"
        "这个项目提供了命令行脚本。这个项目附带 bench 基准。"
    )
    report = detect_repeated_sentence_patterns(article)
    kinds = {item["kind"] for item in report["issues"]}
    assert "repeated_sentence_opening" in kinds
    assert report["issues"][0]["count"] >= 3
    clean = detect_repeated_sentence_patterns(CLEAN_ARTICLE)
    assert clean["issues"] == []


def test_recent_article_opening_transition_ending_reuse():
    recent = [
        (
            "为什么小团队总在内容生产上卡住？先把选题和事实核对分开看。\n\n"
            "接下来看具体实现：队列拆成 3 个分区。\n\n"
            "读完后先核对你的写入场景，再决定是否采用。"
        )
        for _ in range(3)
    ]
    current = (
        "为什么小团队总在内容生产上卡住？这篇换个角度聊 OpenIDEA。\n\n"
        "接下来看具体实现：插件接口和素材过滤。\n\n"
        "读完后先核对你的写入场景，再决定是否采用。"
    )
    report = detect_cross_article_reuse(current, recent_contents=recent)
    kinds = {item["kind"] for item in report["issues"]}
    assert {"opening_reuse", "transition_reuse", "ending_reuse"} <= kinds
    by_kind = {item["kind"]: item for item in report["issues"]}
    assert by_kind["opening_reuse"]["count"] >= 2
    assert by_kind["ending_reuse"]["count"] >= 2
    assert by_kind["transition_reuse"]["count"] >= 1

    varied = (
        "OpenIDEA 的插件接口还在早期，先看它已经稳定的部分。\n\n"
        "源码里的素材过滤把推广段落排除了。\n\n"
        "上线前建议核对三件事：许可、依赖版本和维护频率。"
    )
    varied_report = detect_cross_article_reuse(varied, recent_contents=recent)
    assert varied_report["ok"] is True


def test_recent_patterns_guidance_is_abstract_and_never_copies_history():
    recent = [
        "为什么小团队总在内容生产上卡住？先把选题和事实核对分开看。\n\n说白了，先把问题写清楚。\n\n读完后先核对你的写入场景，再决定是否采用。"
        for _ in range(3)
    ]
    summary = summarize_recent_patterns(recent)
    guidance = render_recent_patterns_guidance(summary)
    assert "问题/疑问式" in guidance
    assert "填充式口语开头" in guidance
    # 不复制历史文章原句
    for sentence in ("为什么小团队总在内容生产上卡住", "读完后先核对你的写入场景"):
        assert sentence not in guidance
    assert guidance.count("近期") >= 1


def test_style_guard_report_combines_all_checks_and_renders_guidance():
    report = build_style_guard_report(TEMPLATE_ARTICLE)
    assert report["ok"] is False
    assert report["metrics"]["within_article_template_issues"] >= 1
    assert report["metrics"]["repeated_sentence_issues"] >= 1
    guidance = render_style_guard_guidance(report)
    assert "判断宣告式" in guidance
    assert "不改事实" in guidance
    assert "不要为了口语化加入网络热词" in guidance

    clean = build_style_guard_report(CLEAN_ARTICLE)
    assert clean["ok"] is True
    assert render_style_guard_guidance(clean) == ""


def test_slang_and_exaggeration_guard_keeps_technical_judgment():
    report = detect_slang_exaggeration("这个性能优化简直炸裂，直接封神，yyds。")
    assert report["ok"] is False
    terms = report["issues"][0]["terms"]
    assert {"炸裂", "封神", "yyds"} <= set(terms)
    assert "具体事实" in report["issues"][0]["suggestion"]
    assert "技术" in report["issues"][0]["suggestion"]

    clean = detect_slang_exaggeration(CLEAN_ARTICLE)
    assert clean["ok"] is True


def test_deai_rule_scan_integrates_template_and_cross_article_rules():
    issues = rule_scan(TEMPLATE_ARTICLE)
    keys = {issue.rule_key for issue in issues}
    assert "template_expression_reuse" in keys
    assert "repeated_sentence_patterns" in keys

    recent = [
        "为什么小团队总在内容生产上卡住？先把选题和事实核对分开看。\n\n"
        "接下来看具体实现：队列拆成 3 个分区。\n\n"
        "读完后先核对你的写入场景，再决定是否采用。"
        for _ in range(3)
    ]
    current = (
        "为什么小团队总在内容生产上卡住？这篇换个角度聊 OpenIDEA。\n\n"
        "接下来看具体实现：插件接口和素材过滤。\n\n"
        "读完后先核对你的写入场景，再决定是否采用。"
    )
    cross_issues = rule_scan(current, recent_contents=recent)
    assert any(i.rule_key == "cross_article_voice_reuse" for i in cross_issues)

    slang_issues = rule_scan("这个工具的性能简直炸裂。")
    assert any(i.rule_key == "slang_exaggeration" for i in slang_issues)

    # 干净技术文章不误报新增规则
    clean_issues = rule_scan(CLEAN_ARTICLE)
    new_keys = {
        "template_expression_reuse",
        "repeated_sentence_patterns",
        "cross_article_voice_reuse",
        "slang_exaggeration",
    }
    assert not (new_keys & {i.rule_key for i in clean_issues})


def test_stable_habits_require_multiple_final_drafts_and_resist_single_outlier():
    base_drafts = [
        {
            "title": f"文章{i}",
            "content": (
                "为什么这个项目值得关注？先看 42% 的性能数据。\n\n"
                f"第{i}篇：`src/core.py` 说明了关键取舍。然而测试条件仍然有限，因此这个结论需要验证。\n\n"
                "读完后先核对你的写入场景，再决定是否采用。"
            ),
        }
        for i in range(6)
    ]
    habits = extract_stable_expression_habits(base_drafts)
    categories = {item["category"] for item in habits}
    assert {"opening", "ending", "judgment", "uncertainty", "evidence", "rhetoric", "transition"} <= categories
    assert all(item["stable"] and item["evidence_count"] >= 2 for item in habits)
    # 抽象描述，不含终稿原句
    traits = " ".join(item["trait"] for item in habits)
    assert "为什么这个项目值得关注" not in traits
    assert "src/core.py" not in traits

    # 单篇风格不同的新终稿不能改变主导画像，也不能把新风格固化成规则
    outlier = {
        "title": "新文章",
        "content": (
            "OpenIDEA 是一款内容工具。\n\n"
            "它有素材库和写作流程。\n\n"
            "你可以先试用。"
        ),
    }
    updated = extract_stable_expression_habits([*base_drafts, outlier])
    updated_categories = {item["category"] for item in updated}
    assert "opening" in updated_categories
    opening = next(item for item in updated if item["category"] == "opening")
    assert "问题" in opening["trait"], "单篇新风格不应改变主导开头习惯"
    assert "开头倾向直接给出判断" not in " ".join(item["trait"] for item in updated)

    # 多篇支持比两篇支持置信度更高
    two = extract_stable_expression_habits(base_drafts[:2])
    six = extract_stable_expression_habits(base_drafts)
    two_conf = next(item["confidence"] for item in two if item["category"] == "opening")
    six_conf = next(item["confidence"] for item in six if item["category"] == "opening")
    assert six_conf > two_conf

    # 单篇终稿不产生稳定习惯
    assert extract_stable_expression_habits(base_drafts[:1]) == []

    rendered = render_stable_habits(habits)
    assert "禁止照抄" in rendered
    assert "允许作者在不同类型中调整表达强度" in rendered


def test_habits_extract_rhetoric_metaphor_and_low_frequency_not_promoted():
    drafts = [
        {
            "title": f"文章{i}",
            "content": (
                "为什么队列会变慢？先看测试数据。\n\n"
                "这就像一条只有一个出口的路，队列堵住时所有写入都要排队。\n\n"
                "不过测试只覆盖顺序写，随机写的代价还需要验证。"
            ),
        }
        for i in range(3)
    ]
    habits = extract_stable_expression_habits(drafts)
    by_cat = {item["category"]: item for item in habits}
    assert "rhetoric" in by_cat
    assert "metaphor" in by_cat
    assert "transition" in by_cat
    assert "生活化比喻" in by_cat["metaphor"]["trait"]

    # 低频表达（仅 1/6 篇出现比喻）不应被固化成稳定习惯
    mostly_plain = [
        {"title": f"平铺{i}", "content": "这个工具默认开启 WAL 模式。\n\n写入速度提升 42%。"}
        for i in range(5)
    ] + [drafts[0]]
    plain_habits = extract_stable_expression_habits(mostly_plain)
    assert "metaphor" not in {item["category"] for item in plain_habits}


def test_voice_profile_is_serializable_and_contains_no_full_sentence_body():
    profile = extract_article_voice_profile(CLEAN_ARTICLE)
    assert profile["opening"]["frame"]
    assert profile["ending"]["frame"]
    assert isinstance(profile["template_keys"], list)
    assert "avg_sentence_len" in profile
    # 骨架已屏蔽数字/代码/英文标识符
    assert "42%" not in profile["opening"]["frame"]
    assert "src/core.py" not in profile["opening"]["frame"]
