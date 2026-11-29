"""风格系统测试（第十二节）。

覆盖：单篇/多篇终稿分析、重复规则合并、规则冲突、低置信度过滤、用户拒绝、
禁用规则、分类/平台隔离、上下文长度限制、下一次生成确实应用已确认规则。
"""

from __future__ import annotations

import asyncio

from mediaflow.style.diff_service import analyze_paragraph_diff, chapter_reorg_detected

AI_DRAFT = """## 首先，认识这个工具

首先，这个工具解决了批量处理的痛点。它让处理速度提升了 37%，默认使用 WAL 模式。

值得注意的是，它的安装非常简单。总而言之，这是一个值得关注的工具。
"""

FINAL_DRAFT = """## 这个工具解决的是什么问题？

这个工具解决了批量处理的痛点。它让处理速度提升了 37%，默认使用 WAL 模式。

它的安装非常简单。这是一个值得关注的工具，建议后端开发者上手试试。
"""


async def _make_article(client, title, content):
    return (await client.post("/api/v1/articles", json={"title": title, "content": content})).json()


async def _make_ai_version(client, article_id, ai_content):
    """模拟管线生成过一版 AI 初稿（打 source=ai 版本标记）。"""
    await client.patch(f"/api/v1/articles/{article_id}", json={"content": ai_content})
    return (await client.post(
        f"/api/v1/articles/{article_id}/versions",
        params={"note": "AI 初稿", "source": "ai"},
    )).json()


async def _confirm_final(client, article_id, **kwargs):
    resp = await client.post("/api/v1/style/final-drafts", json={"article_id": article_id, **kwargs})
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---- Diff 分析 ----


def test_diff_paragraph_level_classification():
    analysis = analyze_paragraph_diff(AI_DRAFT, FINAL_DRAFT)
    stats = analysis["stats"]
    assert stats.get("heading_change", 0) >= 1      # 标题修改
    assert stats.get("tone_adjustment", 0) >= 1     # 语气调整（机械词删除）
    assert "fact_correction" not in stats           # 数字 37% 保留 → 非事实修正


def test_diff_detects_fact_correction():
    before = "速度提升 37%，WAL 模式。"
    after = "速度提升 41%，WAL 模式。"
    analysis = analyze_paragraph_diff(before, after)
    assert analysis["stats"].get("fact_correction", 0) >= 1


def test_diff_detects_chapter_reorg():
    before = "## A\n\n内容。\n\n## B\n\n内容。\n\n## C\n\n内容。"
    after = "## B\n\n内容。\n\n## A\n\n内容。\n\n## C\n\n内容。"
    assert chapter_reorg_detected(before, after)
    assert not chapter_reorg_detected(before, before)


# ---- 终稿确认与提案 ----


async def test_single_final_draft_creates_proposals(client):
    article = await _make_article(client, "终稿测试", AI_DRAFT)
    await _make_ai_version(client, article["id"], AI_DRAFT)
    await client.patch(f"/api/v1/articles/{article['id']}", json={"content": FINAL_DRAFT})

    result = await _confirm_final(client, article["id"], platform="blog", article_type="tech_share",
                                  note="第一篇终稿")
    assert result["proposals_created"] >= 1
    draft = result["draft"]
    assert draft["version_no"] >= 1
    assert draft["platform"] == "blog"

    proposals = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    assert proposals, "终稿确认应自动创建待审核提案"
    for proposal in proposals:
        assert proposal["source"] == "final_draft"
        assert proposal["confidence"] >= 0.4  # 低置信度已被过滤


async def test_single_edit_does_not_become_mandatory(client):
    """第三节：不能仅凭一次修改就固化为强制规则——提案置信度 < 0.9，需用户确认。"""
    article = await _make_article(client, "单次修改", AI_DRAFT)
    await _make_ai_version(client, article["id"], AI_DRAFT)
    await client.patch(f"/api/v1/articles/{article['id']}", json={"content": FINAL_DRAFT})
    result = await _confirm_final(client, article["id"])
    assert result["proposals_created"] >= 1
    proposals = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    assert proposals, "应有待审核提案"
    assert all(p["status"] == "PENDING" for p in proposals)
    assert not (await client.get("/api/v1/style/rules")).json(), "确认终稿不直接产生生效规则"


async def test_multiple_drafts_aggregate_confidence(client):
    """多篇终稿出现相同修改模式 → 提案置信度提升（指纹聚合）。"""
    for index in range(2):
        article = await _make_article(client, f"终稿{index}", AI_DRAFT)
        await _make_ai_version(client, article["id"], AI_DRAFT)
        await client.patch(f"/api/v1/articles/{article['id']}", json={"content": FINAL_DRAFT})
        await _confirm_final(client, article["id"])

    proposals = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    by_fingerprint: dict[str, list] = {}
    for proposal in proposals:
        by_fingerprint.setdefault(proposal["fingerprint"], []).append(proposal)
    assert any(len(items) >= 2 for items in by_fingerprint.values()), "同指纹提案应出现多次"

    # 第二次确认时，已有同指纹规则被跳过 → 无（这是提案阶段）；approve 后走合并路径
    first = proposals[0]
    approved = (await client.post(f"/api/v1/style/proposals/{first['id']}/approve")).json()
    assert approved["approved"] is True


async def test_approve_merges_duplicate_rules(client):
    """重复规则合并：同指纹两次 approve → 单条规则 evidence_count=2（第四节）。"""
    article = await _make_article(client, "合并测试", AI_DRAFT)
    await _make_ai_version(client, article["id"], AI_DRAFT)
    await client.patch(f"/api/v1/articles/{article['id']}", json={"content": FINAL_DRAFT})
    await _confirm_final(client, article["id"], auto_evolve=False)

    rule_text = "开头直接抛问题，不用机械开场词"
    await client.post("/api/v1/style/rules", json={"category": "LANGUAGE", "rule": rule_text})
    await client.post("/api/v1/style/rules", json={"category": "LANGUAGE", "rule": rule_text + "。"})

    rules = (await client.get("/api/v1/style/rules")).json()
    matching = [r for r in rules if "开头直接抛问题" in r["rule"]]
    assert len(matching) == 1, "同指纹规则应合并为一条"
    assert matching[0]["evidence_count"] == 2
    assert matching[0]["confidence"] > 0.9  # merge_confidence 提升


async def test_reject_and_disabled_rules(client):
    article = await _make_article(client, "拒绝测试", AI_DRAFT)
    await _make_ai_version(client, article["id"], AI_DRAFT)
    await client.patch(f"/api/v1/articles/{article['id']}", json={"content": FINAL_DRAFT})
    await _confirm_final(client, article["id"])
    proposals = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    assert proposals

    # 拒绝第一条
    rejected = (await client.post(f"/api/v1/style/proposals/{proposals[0]['id']}/reject")).json()
    assert rejected["status"] == "REJECTED"

    # 用户手动创建规则再禁用
    rule = (await client.post("/api/v1/style/rules", json={
        "category": "STRUCTURE", "rule": "每章不超过三个要点",
    })).json()
    disabled = (await client.patch(f"/api/v1/style/rules/{rule['rule']['id']}", json={"enabled": False})).json()
    assert disabled["enabled"] is False

    # 禁用规则不出现在上下文里（第十二节：用户禁用规则）
    context = (await client.get("/api/v1/style/context-preview", params={"platform": "generic"})).json()
    assert "每章不超过三个要点" not in context["rules_text"]


async def test_category_and_platform_isolation(client):
    """分类/平台隔离：platform 过滤的规则不出现在其他平台上下文。"""
    await client.post("/api/v1/style/rules", json={
        "category": "FORMATTING", "rule": "微信排版：两空行分段", "platform": "wechat",
    })
    context_blog = (await client.get("/api/v1/style/context-preview", params={"platform": "blog"})).json()
    assert "两空行分段" not in context_blog["rules_text"]
    context_wechat = (await client.get("/api/v1/style/context-preview", params={"platform": "wechat"})).json()
    assert "两空行分段" in context_wechat["rules_text"]

    # 分类隔离：TITLE 类规则注入后按 category 可查
    await client.post("/api/v1/style/rules", json={
        "category": "TITLE", "rule": "标题用疑问句", "platform": "",
    })
    title_rules = (await client.get("/api/v1/style/rules", params={"category": "TITLE"})).json()
    assert any("疑问句" in r["rule"] for r in title_rules)


async def test_context_length_limit(client):
    """第九节：不能把历史文章整篇塞进上下文——规则与语料都有预算。"""
    for index in range(15):
        await client.post("/api/v1/style/rules", json={
            "category": "LANGUAGE",
            "rule": f"风格规则第 {index} 条：" + "细节描述" * 20,
        })
    context = (await client.get("/api/v1/style/context-preview", params={"platform": "generic"})).json()
    assert context["rule_count"] <= 12
    assert context["total_chars"] <= 1200 + 1500 + 50  # 双预算
    assert len(context["rendered"]) < 4000


async def test_corpus_search(client):
    article = await _make_article(client, "FTS5 语料检索", "关于 SQLite 全文检索的终稿内容。WAL 模式。")
    await _confirm_final(client, article["id"], auto_evolve=False)
    hits = (await client.get("/api/v1/style/corpus/search", params={"q": "全文检索"})).json()
    assert hits, "FTS5 应命中终稿语料"
    assert "全文检索" in hits[0]["snippet"] or "SQLite" in hits[0]["snippet"]


async def test_evolution_history_and_undo(client):
    """第十一节：进化历史记录 + 撤销（不删历史终稿）。"""
    # 预创建与 Mock 偏好同指纹的规则（Mock 会把「首先」删除模式转成该规则）
    rule_text = "避免机械开场词「首先」开场或过渡，直接进入正题"
    await client.post("/api/v1/style/rules", json={"category": "LANGUAGE", "rule": rule_text})
    rules_before = {r["rule"]: r for r in (await client.get("/api/v1/style/rules")).json()}
    confidence_before = rules_before[rule_text]["confidence"]

    article = await _make_article(client, "进化测试", AI_DRAFT)
    await _make_ai_version(client, article["id"], AI_DRAFT)
    await client.patch(f"/api/v1/articles/{article['id']}", json={"content": FINAL_DRAFT})
    await _confirm_final(client, article["id"], auto_evolve=False)

    result = (await client.post("/api/v1/style/evolution/run", json={"limit": 5})).json()
    assert result["articles_analyzed"] == 1
    assert result["rules_boosted"] >= 1  # 相同修改行为再次出现 → 置信度提升（第六节）
    evolution_id = result["evolution_id"]

    rules_mid = {r["rule"]: r for r in (await client.get("/api/v1/style/rules")).json()}
    assert rules_mid[rule_text]["confidence"] > confidence_before

    history = (await client.get("/api/v1/style/evolution/history")).json()
    assert history[0]["id"] == evolution_id
    assert history[0]["articles_analyzed"] == 1

    # 撤销进化：boost 回滚
    undo = (await client.post(f"/api/v1/style/evolution/{evolution_id}/undo")).json()
    assert undo["undone"] is True
    rules_after = {r["rule"]: r for r in (await client.get("/api/v1/style/rules")).json()}
    assert rules_after[rule_text]["confidence"] == confidence_before
    # 历史终稿仍在（不能删除历史终稿）
    drafts = (await client.get("/api/v1/style/final-drafts")).json()
    assert len(drafts) >= 1


async def test_import_articles_creates_proposals(client):
    """第七节：范文导入 → 提案（source=imported_article），不进用户语料库。"""
    resp = await client.post("/api/v1/style/import", json={
        "markdowns": [{"title": "范文一", "content": "这是一篇非常优秀的范文，风格犀利，短句为主，直接给结论。"}],
        "platform": "blog",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["proposals_created"] >= 1

    proposals = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    imported = [p for p in proposals if p["source"] == "imported_article"]
    assert imported, "导入应产生 imported_article 来源提案"

    # 范文不进用户终稿语料库
    drafts = (await client.get("/api/v1/style/final-drafts")).json()
    assert all("范文一" != d["title"] for d in drafts)
    imported_list = (await client.get("/api/v1/style/imported")).json()
    assert any(item["usage"] == "style_reference" for item in imported_list)


async def test_style_test_side_by_side(client):
    """第十节：风格试写——普通生成 vs 应用风格。"""
    await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE", "rule": "先说结论，短句为主", "platform": "generic",
    })
    resp = await client.post("/api/v1/style/test", json={"topic": "本地优先工具", "platform": "generic"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["plain"] != body["styled"]  # Mock：styled 回显风格画像，plain 是 AI 味文本
    assert "先说结论" in body["styled"]
    assert body["disclaimer"]


async def test_next_generation_applies_confirmed_rules(client, scripted_provider):
    """核心验收：下一次生成确实应用已确认规则（写作 prompt 包含规则文本）。"""
    # 1. 确认一条风格规则
    rule_text = "最终验收标记：每章开头用一句话结论"
    await client.post("/api/v1/style/rules", json={"category": "LANGUAGE", "rule": rule_text})

    # 2. 发起生成
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": "关于某工具的素材：速度提升 42%，默认 WAL 模式。",
        "target_words": 800,
    })
    run_id = resp.json()["run"]["id"]
    for _ in range(80):
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED"):
            break
    assert run["status"] == "SUCCESS", run.get("error_message")

    # 3. 写作 prompt 包含已确认规则（第九节：注入 AI Prompt）
    writing_prompts = scripted_provider.prompts.get("writing", [])
    assert writing_prompts, "应有写作阶段调用"
    assert rule_text in writing_prompts[0]
    assert "个人写作风格画像" in writing_prompts[0]



