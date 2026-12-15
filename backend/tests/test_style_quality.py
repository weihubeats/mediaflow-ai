"""Prompt 04 风格质量升级测试。

覆盖：
- Diff 分析增强：段落重排、技术细节补充、空洞结论删除、事实修正隔离；
- 规则字段与置信度：supporting/contradicting_examples、last_confirmed_at、
  低置信度不自动注入、反例降低置信度、冲突检测（方向冲突/语义相近）与处理；
- 多篇终稿重复模式提升置信度与证据；进化撤销恢复证据字段；
- 平台隔离（微信/博客互不污染、通用规则全局生效）与通用终稿语料跨平台可用；
- 可读风格画像基于终稿证据（语言/结构/技术深度/观点/标题/排版/平台差异）；
- 风格 A/B 试写对比、选择 B 追加支持证据、选择 A 记录反例；
- 文章使用了哪些风格规则追溯。
"""

from __future__ import annotations

import asyncio

from mediaflow.style.diff_service import analyze_paragraph_diff, extract_excerpts

AI_DRAFT = """## 首先，认识这个工具

首先，这个工具解决了批量处理的痛点。它让处理速度提升了 37%，默认使用 WAL 模式。

值得注意的是，它的安装非常简单。总而言之，这是一个值得关注的工具。
"""

FINAL_DRAFT = """## 这个工具解决的是什么问题？

这个工具解决了批量处理的痛点。它让处理速度提升了 37%，默认使用 WAL 模式。

它的安装非常简单。这是一个值得关注的工具，建议后端开发者上手试试。
"""


async def _make_article(client, title, content):
    resp = await client.post("/api/v1/articles", json={"title": title, "content": content})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


async def _make_ai_version(client, article_id, ai_content):
    await client.patch(f"/api/v1/articles/{article_id}", json={"content": ai_content})
    return (await client.post(
        f"/api/v1/articles/{article_id}/versions",
        params={"note": "AI 初稿", "source": "ai"},
    )).json()


async def _confirm_final(client, article_id, **kwargs):
    resp = await client.post("/api/v1/style/final-drafts", json={"article_id": article_id, **kwargs})
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---- 一、Diff 分析增强 ----


def test_diff_detects_moved_paragraphs():
    before = (
        "## 第一章\n\n甲段落内容，说明第一个问题。\n\n"
        "## 第二章\n\n乙段落内容，说明第二个问题。"
    )
    after = (
        "## 第二章\n\n乙段落内容，说明第二个问题。\n\n"
        "## 第一章\n\n甲段落内容，说明第一个问题。"
    )
    analysis = analyze_paragraph_diff(before, after)
    assert analysis["stats"].get("moved", 0) >= 1
    assert analysis["paragraph_moves"], "应输出段落重排详情"
    assert "style_relevant" in analysis["ops"][0]


def test_diff_detects_technical_detail_added():
    before = "默认使用 WAL 模式。"
    after = "默认使用 WAL 模式，详见 `src/db.py` 的初始化代码。"
    analysis = analyze_paragraph_diff(before, after)
    assert analysis["stats"].get("technical_detail_added", 0) >= 1
    assert analysis["technical_additions"]


def test_diff_detects_hollow_conclusion_deleted():
    before = "## 正文\n\n具体内容。\n\n综上所述，这个工具值得关注。"
    after = "## 正文\n\n具体内容。"
    analysis = analyze_paragraph_diff(before, after)
    assert analysis["stats"].get("hollow_conclusion_deleted", 0) >= 1
    assert analysis["hollow_removals"]


def test_fact_corrections_excluded_from_style_excerpts():
    before = "速度提升 37%，默认 WAL 模式。\n\n首先，我们来安装。"
    after = "速度提升 41%，默认 WAL 模式。\n\n我们来安装。"
    analysis = analyze_paragraph_diff(before, after)
    assert analysis["stats"].get("fact_correction", 0) >= 1
    assert analysis["summary"]["fact_corrections_excluded"] >= 1

    style_types = [op["type"] for op in extract_excerpts(analysis)]
    assert "fact_correction" not in style_types, "事实修正不能进入风格学习片段"
    assert "tone_adjustment" in style_types

    all_types = [op["type"] for op in extract_excerpts(analysis, include_non_style=True)]
    assert "fact_correction" in all_types


# ---- 二、规则质量字段与低置信度不注入 ----


async def test_rule_quality_fields_and_low_confidence_not_injected(client):
    low = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "低置信度规则：偶尔用感叹号", "confidence": 0.45,
    })).json()["rule"]
    assert low["supporting_examples"] == []
    assert low["contradicting_examples"] == []
    assert low["last_confirmed_at"]
    assert low["injectable"] is False

    high = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "高置信度规则：先给结论", "confidence": 0.9,
    })).json()["rule"]
    assert high["injectable"] is True

    context = (await client.get("/api/v1/style/context-preview", params={"platform": "generic"})).json()
    assert "低置信度规则" not in context["rules_text"]
    assert "高置信度规则" in context["rules_text"]
    assert context["skipped_low_confidence"] >= 1
    assert high["id"] in context["rule_ids"]
    assert context["rule_snapshots"][0]["rule"] == "高置信度规则：先给结论"


async def test_rule_contradiction_lowers_confidence_and_stops_injection(client):
    rule = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "每段结尾用总结句收束", "confidence": 0.9,
    })).json()["rule"]
    updated = (await client.post(
        f"/api/v1/style/rules/{rule['id']}/contradiction", json={"note": "这篇结尾直接给行动建议"}
    )).json()
    assert updated["confidence"] == 0.82
    assert len(updated["contradicting_examples"]) == 1
    assert updated["injectable"] is True

    await client.post(
        f"/api/v1/style/rules/{rule['id']}/contradiction",
        json={"note": "又一次不需要总结句", "penalty": 0.3},
    )
    dropped = (await client.post(
        f"/api/v1/style/rules/{rule['id']}/contradiction",
        json={"note": "第三次反例", "penalty": 0.3},
    )).json()
    assert dropped["confidence"] < 0.6
    assert dropped["injectable"] is False
    assert len(dropped["contradicting_examples"]) == 3

    context = (await client.get("/api/v1/style/context-preview", params={"platform": "generic"})).json()
    assert "每段结尾用总结句收束" not in context["rules_text"]
    assert context["skipped_low_confidence"] >= 1


async def test_conflict_detection_contradiction_and_similarity_and_merge(client):
    rule_a = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "开头避免使用首先", "platform": "generic",
    })).json()["rule"]
    rule_b = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "开头优先使用首先", "platform": "generic",
    })).json()["rule"]
    await client.post("/api/v1/style/rules", json={
        "category": "TITLE", "rule": "小标题用问题形式，直接抛出读者关心的问题",
    })
    await client.post("/api/v1/style/rules", json={
        "category": "TITLE", "rule": "小标题用问题形式抛出读者问题",
    })

    conflicts = (await client.get("/api/v1/style/conflicts")).json()
    contradiction = next(
        (
            item for item in conflicts
            if {item["rule_a"]["id"], item["rule_b"]["id"]} == {rule_a["id"], rule_b["id"]}
        ),
        None,
    )
    assert contradiction is not None, "方向相反的规则应被识别为冲突"
    assert contradiction["kind"] == "contradiction"
    assert contradiction["reason"]
    assert any(item["kind"] == "similar" for item in conflicts), "语义相近规则应被识别"

    merged = (await client.post(
        f"/api/v1/style/rules/{rule_a['id']}/merge/{rule_b['id']}"
    )).json()
    assert merged["id"] == rule_a["id"]
    assert merged["evidence_count"] == 2
    rules = (await client.get("/api/v1/style/rules")).json()
    assert all(item["id"] != rule_b["id"] for item in rules), "被合并规则应删除"


# ---- 三、多篇终稿提升置信度与证据；进化撤销 ----


async def test_multiple_drafts_boost_confidence_and_supporting_examples(client):
    article1 = await _make_article(client, "终稿一", AI_DRAFT)
    await _make_ai_version(client, article1["id"], AI_DRAFT)
    await client.patch(f"/api/v1/articles/{article1['id']}", json={"content": FINAL_DRAFT})
    await _confirm_final(client, article1["id"], platform="blog", article_type="tech_share")

    proposals = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    target = next(p for p in proposals if "首先" in p["rule"])
    approved = (await client.post(f"/api/v1/style/proposals/{target['id']}/approve")).json()
    rule_id = approved["rule"]["id"]
    assert approved["rule"]["confidence"] >= 0.65
    assert len(approved["rule"]["supporting_examples"]) == 1
    assert approved["rule"]["last_confirmed_at"]

    article2 = await _make_article(client, "终稿二", AI_DRAFT)
    await _make_ai_version(client, article2["id"], AI_DRAFT)
    await client.patch(f"/api/v1/articles/{article2['id']}", json={"content": FINAL_DRAFT})
    await _confirm_final(client, article2["id"], platform="blog", article_type="tech_share")

    rules = (await client.get("/api/v1/style/rules")).json()
    rule = next(item for item in rules if item["id"] == rule_id)
    assert rule["evidence_count"] == 2
    assert rule["confidence"] > approved["rule"]["confidence"]
    assert len(rule["supporting_examples"]) >= 2
    assert all(example.get("article_title") for example in rule["supporting_examples"])


async def test_evolution_undo_restores_supporting_examples(client):
    rule_text = "避免机械开场词「首先」开场或过渡，直接进入正题"
    created = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": rule_text, "confidence": 0.9,
    })).json()["rule"]
    assert created["supporting_examples"] == []

    article = await _make_article(client, "进化撤销", AI_DRAFT)
    await _make_ai_version(client, article["id"], AI_DRAFT)
    await client.patch(f"/api/v1/articles/{article['id']}", json={"content": FINAL_DRAFT})
    await _confirm_final(client, article["id"], auto_evolve=False)

    result = (await client.post("/api/v1/style/evolution/run", json={"limit": 5})).json()
    assert result["rules_boosted"] >= 1
    boosted = next(
        item for item in (await client.get("/api/v1/style/rules")).json()
        if item["id"] == created["id"]
    )
    assert boosted["confidence"] > 0.9
    assert boosted["evidence_count"] == 2
    assert len(boosted["supporting_examples"]) == 1

    history = (await client.get("/api/v1/style/evolution/history")).json()
    assert history[0]["changes"], "进化记录应包含可撤销的变更明细"

    undo = (await client.post(f"/api/v1/style/evolution/{result['evolution_id']}/undo")).json()
    assert undo["undone"] is True
    restored = next(
        item for item in (await client.get("/api/v1/style/rules")).json()
        if item["id"] == created["id"]
    )
    assert restored["confidence"] == 0.9
    assert restored["evidence_count"] == 1
    assert restored["supporting_examples"] == []


# ---- 四、平台隔离与通用规则/语料 ----


async def test_platform_isolation_and_generic_rules(client):
    await client.post("/api/v1/style/rules", json={
        "category": "FORMATTING", "rule": "微信专属规则：段落短", "platform": "wechat",
    })
    await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "通用规则：先给结论", "platform": "generic",
    })
    await client.post("/api/v1/style/rules", json={
        "category": "STRUCTURE", "rule": "博客专属规则：长文分节", "platform": "blog",
    })

    wechat = (await client.get("/api/v1/style/context-preview", params={"platform": "wechat"})).json()
    assert "微信专属规则" in wechat["rules_text"]
    assert "通用规则" in wechat["rules_text"]
    assert "博客专属规则" not in wechat["rules_text"]

    blog = (await client.get("/api/v1/style/context-preview", params={"platform": "blog"})).json()
    assert "博客专属规则" in blog["rules_text"]
    assert "通用规则" in blog["rules_text"]
    assert "微信专属规则" not in blog["rules_text"]

    generic = (await client.get("/api/v1/style/context-preview", params={"platform": "generic"})).json()
    assert "通用规则" in generic["rules_text"]
    assert "微信专属规则" not in generic["rules_text"]
    assert "博客专属规则" not in generic["rules_text"]


async def test_corpus_platform_isolation_and_generic_shared(client):
    wechat_article = await _make_article(client, "微信终稿", "微信平台专属语料内容，讨论公众号排版。")
    await _confirm_final(client, wechat_article["id"], platform="wechat", auto_evolve=False)
    generic_article = await _make_article(client, "通用终稿", "通用平台语料内容，讨论技术写作。")
    await _confirm_final(client, generic_article["id"], platform="generic", auto_evolve=False)

    blog_hits = (await client.get(
        "/api/v1/style/corpus/search", params={"q": "专属语料", "platform": "blog"}
    )).json()
    assert all("微信终稿" != hit["title"] for hit in blog_hits), "微信终稿不应被博客平台检索到"

    wechat_hits = (await client.get(
        "/api/v1/style/corpus/search", params={"q": "专属语料", "platform": "wechat"}
    )).json()
    assert any(hit["title"] == "微信终稿" for hit in wechat_hits)

    shared_hits = (await client.get(
        "/api/v1/style/corpus/search", params={"q": "通用平台", "platform": "wechat"}
    )).json()
    assert any(hit["title"] == "通用终稿" for hit in shared_hits), "通用终稿语料应跨平台可用"


# ---- 五、可读风格画像 ----


async def test_profile_is_evidence_based(client):
    draft1 = await _make_article(
        client,
        "如何用 SQLite 做本地缓存？",
        "## 为什么选择 SQLite？\n\n"
        "我认为本地优先的关键是可靠性。我们可能不需要分布式数据库。\n\n"
        "```python\nimport sqlite3\nconn = sqlite3.connect('app.db')\n```\n\n"
        "- 要点一：WAL 模式\n- 要点二：索引优化\n\n"
        "实际上，这个方案尚未证实适合所有场景，但我的判断是值得一试。",
    )
    await _confirm_final(client, draft1["id"], platform="wechat", auto_evolve=False)

    draft2 = await _make_article(
        client,
        "SQLite 缓存实践",
        "## 背景\n\n先说结论：WAL 模式能把写入吞吐提升 2 倍。\n\n"
        "## 实现\n\n我们用 Python 写了 3 个脚本：\n\n"
        "```bash\nsqlite3 app.db \"PRAGMA journal_mode=WAL;\"\n```\n\n"
        "需要注意的是，方案在并发写入时可能退化，需进一步验证。\n\n"
        "综上所述，这是一个值得关注的方案。",
    )
    await _confirm_final(client, draft2["id"], platform="blog", auto_evolve=False)

    await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "结论先行，段落短", "platform": "generic",
    })

    profile = (await client.get("/api/v1/style/profile")).json()
    assert profile["evidence"]["final_drafts"] == 2
    assert "确定性统计" in profile["summary"]
    assert "不包含 AI 对性格的推测" in profile["summary"]

    for key in ("language", "structure", "technical_depth", "opinion", "title", "formatting", "platforms"):
        dimension = profile["dimensions"][key]
        assert dimension["label"]
        assert dimension["items"], f"{key} 维度应有基于证据的条目"
        for item in dimension["items"]:
            assert item["text"]
            assert item["evidence"], f"{key} 的画像条目必须带依据"
            assert "性格" not in item["text"], "画像不允许凭空描述性格"

    language_text = " ".join(item["text"] for item in profile["dimensions"]["language"]["items"])
    assert "平均句长" in language_text
    assert "结论先行，段落短" in language_text

    structure_text = " ".join(item["text"] for item in profile["dimensions"]["structure"]["items"])
    assert "开头类型分布" in structure_text
    assert "空洞总结式结尾占比" in structure_text

    tech_text = " ".join(item["text"] for item in profile["dimensions"]["technical_depth"]["items"])
    assert "代码块" in tech_text

    opinion_text = " ".join(item["text"] for item in profile["dimensions"]["opinion"]["items"])
    assert "个人判断标记" in opinion_text

    platform_diffs = profile["platform_differences"]
    assert {row["platform"] for row in platform_diffs} == {"wechat", "blog"}
    assert all(row["drafts"] == 1 for row in platform_diffs)
    assert any(item["source"] == "corpus" for item in profile["dimensions"]["platforms"]["items"])


async def test_profile_without_drafts_uses_rules_only(client):
    await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "先给结论再解释", "confidence": 0.9,
    })
    profile = (await client.get("/api/v1/style/profile")).json()
    assert profile["evidence"]["final_drafts"] == 0
    assert profile["dimensions"]["language"]["items"]
    assert all(item["source"] == "rule" for item in profile["dimensions"]["language"]["items"])
    assert "0 篇已确认终稿" in profile["summary"]


# ---- 六、风格 A/B 试写 ----


async def test_ab_run_compare_and_choose_b(client):
    rule = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "先说结论，短句为主", "platform": "generic",
    })).json()["rule"]

    resp = await client.post("/api/v1/style/ab/run", json={
        "topic": "SQLite 性能调优", "platform": "generic",
    })
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["plain"] != result["styled"]
    assert result["test_id"]

    comparison = result["comparison"]
    for key in ("structure", "sentence", "language", "information_density", "title", "rule_hits"):
        assert key in comparison, f"A/B 对比缺少 {key}"
    assert comparison["rule_hit_summary"]["total"] >= 1
    assert comparison["rule_hits"], "应返回规则命中详情"
    hit = next(item for item in comparison["rule_hits"] if item["rule_id"] == rule["id"])
    assert hit["hit"] is True
    assert hit["evidence"]
    assert comparison["highlights"]

    chosen = (await client.post(
        f"/api/v1/style/ab/{result['test_id']}/choose", json={"choice": "B"}
    )).json()
    assert chosen["test"]["chosen"] == "B"
    assert chosen["updated_rules"]
    updated_rule = next(item for item in chosen["updated_rules"] if item["id"] == rule["id"])
    assert any(example.get("source") == "ab_test" for example in updated_rule["supporting_examples"])
    assert updated_rule["confidence"] > rule["confidence"]

    # 已选择后不可重复更改
    again = await client.post(
        f"/api/v1/style/ab/{result['test_id']}/choose", json={"choice": "A"}
    )
    assert again.status_code == 409

    history = (await client.get("/api/v1/style/ab/history")).json()
    assert any(item["id"] == result["test_id"] and item["chosen"] == "B" for item in history)


async def test_ab_choose_a_records_contradiction(client):
    rule = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "先说结论，短句为主", "platform": "generic",
    })).json()["rule"]
    result = (await client.post("/api/v1/style/ab/run", json={
        "topic": "本地优先工具", "platform": "generic",
    })).json()
    chosen = (await client.post(
        f"/api/v1/style/ab/{result['test_id']}/choose", json={"choice": "A"}
    )).json()
    assert chosen["test"]["chosen"] == "A"
    updated_rule = next(item for item in chosen["updated_rules"] if item["id"] == rule["id"])
    assert updated_rule["contradicting_examples"]
    assert updated_rule["confidence"] < rule["confidence"]


async def test_ab_without_rules_warns(client):
    result = (await client.post("/api/v1/style/ab/run", json={
        "topic": "没有规则的试写", "platform": "generic",
    })).json()
    assert result["warning"]
    assert result["comparison"]["rule_hits"] == []
    assert result["comparison"]["rule_hit_summary"]["total"] == 0
    assert result["plain"] == result["styled"]


# ---- 七、文章使用规则追溯 ----


async def test_article_style_rules_usage(client, scripted_provider):
    rule_text = "最终验收标记：每章开头用一句话结论"
    rule = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": rule_text,
    })).json()["rule"]

    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": "关于某工具的素材：速度提升 42%，默认 WAL 模式。",
        "target_words": 800,
    })
    run_id = resp.json()["run"]["id"]
    run = {}
    for _ in range(100):
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED"):
            break
    assert run["status"] == "SUCCESS", run.get("error_message")
    article_id = run["article_id"]
    assert article_id

    usage = (await client.get(f"/api/v1/style/articles/{article_id}/rules")).json()
    assert usage["used_style"] is True
    assert usage["rule_count"] >= 1
    assert any(item["rule"] == rule_text for item in usage["rules"])
    assert any(item["id"] == rule["id"] for item in usage["rules"])
    assert rule_text in usage["style_context"]

    # 没有生成记录的文章
    empty_article = await _make_article(client, "无生成记录", "人工写的正文。")
    empty_usage = (await client.get(f"/api/v1/style/articles/{empty_article['id']}/rules")).json()
    assert empty_usage["rule_count"] == 0
    assert empty_usage["message"]
