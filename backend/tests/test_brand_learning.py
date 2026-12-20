"""作者品牌与写作习惯持续进化（Prompt 05）测试。

覆盖：
- 多篇终稿重复开头识别（样本文章/原始片段/出现次数/平台/类型/置信度）；
- 只在公众号出现的固定开头 → 平台作用域，采纳只写 platform_overrides；
- 不同文章类型不同结尾 → 类型作用域，采纳只写 article_type_overrides；
- 临时活动文案 / 单篇特殊签名 → 低置信度建议，不自动启用；
- 视觉排版习惯从终稿 Diff 学习（结构变化，不学内容事实/主题词）；
- 用户拒绝后不再重复创建建议；
- 用户手动修改覆盖 AI 学习结果 + 历史版本恢复；
- 历史文章重新分析与学习记录。
"""

from __future__ import annotations

import pytest

# ---- 测试工具 ----


async def _make_final_draft(
    client,
    *,
    title: str,
    content: str,
    platform: str = "wechat",
    article_type: str = "technical",
    ai_content: str | None = None,
    auto_evolve: bool = True,
) -> dict:
    """创建文章并按需写入 AI 初稿版本后确认终稿。"""
    article_resp = await client.post(
        "/api/v1/articles",
        json={"title": title, "content": ai_content if ai_content is not None else content},
    )
    assert article_resp.status_code == 200, article_resp.text
    article = article_resp.json()
    if ai_content is not None:
        version_resp = await client.post(
            f"/api/v1/articles/{article['id']}/versions",
            params={"note": "AI 初稿", "source": "ai"},
        )
        assert version_resp.status_code == 200, version_resp.text
        await client.patch(f"/api/v1/articles/{article['id']}", json={"content": content})
    resp = await client.post(
        "/api/v1/style/final-drafts",
        json={
            "article_id": article["id"],
            "platform": platform,
            "article_type": article_type,
            "auto_evolve": auto_evolve,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _brand_proposals(client, status: str = "PENDING") -> list[dict]:
    resp = await client.get("/api/v1/style/brand/proposals", params={"status": status})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _find(proposals: list[dict], **filters) -> dict:
    for item in proposals:
        if all(item.get(key) == value for key, value in filters.items()):
            return item
    raise AssertionError(f"未找到匹配建议：{filters}；现有：{[(p['kind'], p['value'], p['platform']) for p in proposals]}")


async def _config(client) -> dict:
    resp = await client.get("/api/v1/branding")
    assert resp.status_code == 200
    return resp.json()


# ---- 一、多篇终稿相同开头 ----


async def test_repeated_opening_across_drafts_creates_high_confidence_proposal(client):
    opening = "大家好，我是阿伟，专注后端架构与数据库实践分享。"
    await _make_final_draft(
        client,
        title="SQLite 并发写入实践",
        content=f"{opening}\n\n第一篇文章的正文，讨论 WAL 模式与事务边界。\n\n结尾一各不相同。",
    )
    # 第一篇只有一次出现：作为自我介绍低置信度建议，不形成固定开头模板
    first = await _brand_proposals(client)
    self_intro = _find(first, kind="self_intro")
    assert self_intro["confidence"] < 0.6
    assert self_intro["occurrences"] == 1
    assert all(p["kind"] != "opening" for p in first)

    await _make_final_draft(
        client,
        title="PostgreSQL 索引优化笔记",
        content=f"{opening}\n\n第二篇文章的正文，讨论 B-Tree 与部分索引。\n\n结尾二也各不相同。",
    )
    proposals = await _brand_proposals(client)
    opening_prop = _find(proposals, kind="opening", value=opening)
    assert opening_prop["occurrences"] == 2
    assert opening_prop["confidence"] >= 0.6
    assert opening_prop["low_confidence"] is False
    assert opening_prop["platform"] == ""  # 所有终稿同平台同类型 → 全平台
    assert opening_prop["article_type"] == ""
    assert opening_prop["field"] == "opening_template"
    assert opening_prop["sample_count"] == 2
    titles = {item["article_title"] for item in opening_prop["sample_articles"]}
    assert titles == {"SQLite 并发写入实践", "PostgreSQL 索引优化笔记"}
    assert all(item["excerpt"] == opening for item in opening_prop["sample_articles"])

    # 自动学习只生成建议，不得未经确认修改全局品牌配置
    config = await _config(client)
    assert config["opening_enabled"] is False
    assert config["opening_template"] != opening
    overview = (await client.get("/api/v1/style/brand/overview")).json()
    assert overview["pending_proposals"] >= 1


# ---- 二、只在公众号出现的固定开头 ----


async def test_fixed_opening_only_on_wechat_scoped_to_wechat(client):
    wechat_opening = "公众号的读者朋友们好，我是阿伟，今天聊点后端实战。"
    for index in range(2):
        await _make_final_draft(
            client,
            title=f"公众号文章 {index}",
            content=f"{wechat_opening}\n\n公众号正文 {index}，主题各不相同。\n\n公众号结尾 {index}。",
            platform="wechat",
            article_type="technical",
        )
    for index in range(2):
        await _make_final_draft(
            client,
            title=f"博客文章 {index}",
            content=(
                f"博客开篇第 {index} 种写法，直接从问题背景切入。\n\n"
                f"博客正文 {index}，讨论不同的工程问题。\n\n博客结尾 {index}。"
            ),
            platform="blog",
            article_type="technical",
        )

    proposals = await _brand_proposals(client)
    wechat_prop = _find(proposals, kind="opening", value=wechat_opening)
    assert wechat_prop["platform"] == "wechat"
    assert wechat_prop["article_type"] == ""
    assert wechat_prop["occurrences"] == 2

    approve = await client.post(f"/api/v1/style/brand/proposals/{wechat_prop['id']}/approve")
    assert approve.status_code == 200, approve.text
    body = approve.json()
    assert body["approved"] is True

    config = await _config(client)
    # 全局配置不受影影响，仅写入公众号平台覆盖
    assert config["opening_enabled"] is False
    assert config["opening_template"] != wechat_opening
    wechat_override = config["platform_overrides"]["wechat"]
    assert wechat_override["opening_template"] == wechat_opening
    assert wechat_override["opening_enabled"] is True


# ---- 三、文章类型不同导致不同结尾 ----


async def test_endings_vary_by_article_type_scoped_correctly(client):
    tech_ending = "以上就是这次技术解析的全部内容，我们下篇见。"
    tutorial_ending = "希望这篇教程对你有帮助，欢迎动手实践。"
    for index in range(2):
        await _make_final_draft(
            client,
            title=f"技术解析 {index}",
            content=f"技术解析开篇写法 {index}，直接说明问题。\n\n技术正文 {index}。\n\n{tech_ending}",
            platform="blog",
            article_type="technical",
        )
        await _make_final_draft(
            client,
            title=f"教程 {index}",
            content=f"教程开篇写法 {index}，给出步骤概览。\n\n教程正文 {index}。\n\n{tutorial_ending}",
            platform="blog",
            article_type="tutorial",
        )

    proposals = await _brand_proposals(client)
    tech_prop = _find(proposals, kind="ending", value=tech_ending)
    tutorial_prop = _find(proposals, kind="ending", value=tutorial_ending)
    assert tech_prop["article_type"] == "deep_analysis"
    assert tech_prop["platform"] == ""
    assert tutorial_prop["article_type"] == "tutorial"

    approve = await client.post(f"/api/v1/style/brand/proposals/{tech_prop['id']}/approve")
    assert approve.status_code == 200, approve.text
    config = await _config(client)
    # 全局结尾模板保持不变，仅写入技术解析类型覆盖
    assert config["ending_enabled"] is False
    assert config["ending_template"] != tech_ending
    override = config["article_type_overrides"]["deep_analysis"]
    assert override["ending_template"] == tech_ending
    assert override["ending_enabled"] is True


# ---- 四、临时活动文案与单篇特殊签名 ----


async def test_temporary_campaign_copy_is_low_confidence_suggestion(client):
    campaign_opening = "双十一限时活动开启，今天给大家介绍一套年度优惠方案。"
    await _make_final_draft(
        client,
        title="活动推文",
        content=f"{campaign_opening}\n\n活动正文内容。\n\n活动说明结束。",
    )
    await _make_final_draft(
        client,
        title="普通文章一",
        content="普通文章一的开篇，讨论一个工程问题。\n\n正文内容一。\n\n结尾一。",
    )
    await _make_final_draft(
        client,
        title="普通文章二",
        content="普通文章二的开篇，讨论另一个工程问题。\n\n正文内容二。\n\n结尾二。",
    )

    proposals = await _brand_proposals(client)
    campaign = _find(proposals, kind="opening", value=campaign_opening)
    assert campaign["temporary"] is True
    assert campaign["confidence"] < 0.6
    assert campaign["suggestion_only"] is True
    assert campaign["occurrences"] == 1
    assert "临时" in campaign["description"]
    # 未采纳前配置不变
    config = await _config(client)
    assert config["opening_template"] != campaign_opening
    assert config["opening_enabled"] is False


async def test_single_article_special_signature_is_low_confidence_suggestion(client):
    signature = "作者：老周 | 公众号：老周聊后端"
    await _make_final_draft(
        client,
        title="单篇带特殊签名",
        content=f"单篇开篇直接进入主题。\n\n正文内容。\n\n{signature}",
    )
    await _make_final_draft(
        client,
        title="普通文章",
        content="另一篇的开篇。\n\n正文内容。\n\n普通结尾。",
    )
    proposals = await _brand_proposals(client)
    sig_prop = _find(proposals, kind="signature", value=signature)
    assert sig_prop["temporary"] is True
    assert sig_prop["confidence"] < 0.6
    assert sig_prop["suggestion_only"] is True
    assert sig_prop["occurrences"] == 1
    assert sig_prop["field"] == "signature_template"
    config = await _config(client)
    assert config["signature_enabled"] is False
    assert config["signature_template"] != signature


# ---- 五、视觉排版习惯（终稿 Diff，只学结构不学事实） ----


async def test_visual_habits_learned_from_final_draft_diff_without_content_facts(client):
    unique_fact = "量子纠缠拓扑缓存"
    for index in range(2):
        ai_content = (
            f"第 {index} 篇开篇：{unique_fact} 在系统里解决了问题，这一段很长包含很多内容。\n\n"
            f"第二段继续说明 {unique_fact} 的细节，没有任何小标题也没有引用和提示块，"
            "段落长度明显偏长，读者阅读时需要花较长时间才能抓住重点内容。\n\n"
            "AI 初稿的结尾没有签名。"
        )
        final_content = (
            f"第 {index} 篇开篇：{unique_fact} 解决了问题。\n\n"
            f"## 核心思路 {index}\n\n"
            "短段落一，直接给结论。\n\n"
            "短段落二，补充依据。\n\n"
            "> 引用一句关键判断作为强调。\n\n"
            f"> **提示**：{unique_fact} 的适用边界要注意。\n\n"
            "```python\nprint('demo')\n```\n\n"
            "短段落三，收束全文。\n\n—— 阿伟"
        )
        await _make_final_draft(
            client,
            title=f"视觉习惯样本 {index}",
            content=final_content,
            ai_content=ai_content,
            platform="wechat",
            article_type="technical",
        )

    proposals = await _brand_proposals(client)
    visual = [p for p in proposals if p["kind"] == "visual_habit"]
    assert visual, "应识别出视觉排版习惯建议"
    values = " | ".join(p["value"] for p in visual)
    assert "小标题" in values
    assert "引用块" in values
    assert "重点提示块" in values
    assert "加粗" in values
    assert "短段落" in values
    assert "代码示例" in values
    assert "作者签名" in values
    for proposal in visual:
        assert proposal["field"] == "visual_habits"
        assert proposal["occurrences"] == 2
        assert proposal["confidence"] >= 0.6
        # 只记录结构计量，不把正文主题词写进规则/说明
        assert unique_fact not in proposal["value"]
        assert unique_fact not in proposal["description"]
        assert "excerpt" in proposal["evidence"][0]
        assert "metrics_before" in proposal["evidence"][0]
        assert "metrics_after" in proposal["evidence"][0]

    # 采纳两条视觉习惯 → 合并写入配置 visual_habits
    first, second = visual[0], visual[1]
    r1 = await client.post(f"/api/v1/style/brand/proposals/{first['id']}/approve")
    assert r1.status_code == 200, r1.text
    r2 = await client.post(f"/api/v1/style/brand/proposals/{second['id']}/approve")
    assert r2.status_code == 200, r2.text
    config = await _config(client)
    assert first["value"] in config["visual_habits"]
    assert second["value"] in config["visual_habits"]


# ---- 六、用户拒绝建议后不重复创建 ----


async def test_rejected_brand_proposal_is_not_recreated(client):
    ending = "感谢阅读，我们下篇文章再见。"
    content_one = f"开篇一，介绍背景。\n\n正文一。\n\n{ending}"
    content_two = f"开篇二，介绍另一个背景。\n\n正文二。\n\n{ending}"
    await _make_final_draft(client, title="文章一", content=content_one)
    await _make_final_draft(client, title="文章二", content=content_two)

    proposals = await _brand_proposals(client)
    prop = _find(proposals, kind="ending", value=ending)
    reject = await client.post(f"/api/v1/style/brand/proposals/{prop['id']}/reject")
    assert reject.status_code == 200, reject.text
    assert reject.json()["status"] == "REJECTED"

    run = await client.post("/api/v1/style/brand/learn", json={})
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["proposals_skipped"] >= 1
    pending = await _brand_proposals(client)
    assert all(p["fingerprint"] != prop["fingerprint"] for p in pending)


async def test_disabled_brand_proposal_is_not_recreated(client):
    signature = "—— 阿伟，专注后端"
    for index in range(2):
        await _make_final_draft(
            client,
            title=f"禁用测试 {index}",
            content=f"不同开篇 {index}。\n\n正文 {index}。\n\n{signature}",
        )
    proposals = await _brand_proposals(client)
    prop = _find(proposals, kind="signature", value=signature)
    resp = await client.post(f"/api/v1/style/brand/proposals/{prop['id']}/disable")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "DISABLED"

    run = await client.post("/api/v1/style/brand/learn", json={})
    assert run.status_code == 200
    pending = await _brand_proposals(client)
    assert all(p["fingerprint"] != prop["fingerprint"] for p in pending)


# ---- 七、手动修改覆盖 AI 学习结果 + 历史版本恢复 ----


async def test_manual_override_wins_and_history_can_be_restored(client):
    opening = "大家好，我是阿伟，持续分享技术实践。"
    for index in range(2):
        await _make_final_draft(
            client,
            title=f"手动覆盖测试 {index}",
            content=f"{opening}\n\n正文 {index}。\n\n结尾 {index}。",
        )
    proposals = await _brand_proposals(client)
    prop = _find(proposals, kind="opening", value=opening)
    approve = await client.post(f"/api/v1/style/brand/proposals/{prop['id']}/approve")
    assert approve.status_code == 200, approve.text
    config = await _config(client)
    assert config["opening_template"] == opening
    assert config["opening_enabled"] is True

    # 用户手动修改覆盖 AI 学习结果
    manual_template = "大家好，我是阿伟，这里只写我认可的手动开头。"
    put = await client.put(
        "/api/v1/branding",
        json={"opening_template": manual_template, "opening_enabled": True},
    )
    assert put.status_code == 200, put.text
    assert put.json()["opening_template"] == manual_template

    overview = (await client.get("/api/v1/style/brand/overview")).json()
    assert "opening_template" in overview["manual_fields"]
    meta_by_key = {item["key"]: item for item in overview["field_meta"]}
    assert meta_by_key["|opening_template"]["source"] == "manual"

    # 再次学习不得覆盖手动配置
    run = await client.post("/api/v1/style/brand/learn", json={})
    assert run.status_code == 200, run.text
    assert (await _config(client))["opening_template"] == manual_template

    # 版本历史：初始配置 → 采纳建议 → 手动修改
    revisions = (await client.get("/api/v1/style/brand/revisions")).json()
    actions = [item["action"] for item in revisions]
    assert "baseline" in actions
    assert "approve_proposal" in actions
    assert "manual_update" in actions
    approve_rev = next(item for item in revisions if item["action"] == "approve_proposal")
    assert approve_rev["snapshot"]["opening_template"] == opening

    # 恢复历史版本（采纳建议时的值）
    restore = await client.post(f"/api/v1/style/brand/revisions/{approve_rev['id']}/restore")
    assert restore.status_code == 200, restore.text
    restored_config = (await _config(client))["opening_template"]
    assert restored_config == opening
    revisions_after = (await client.get("/api/v1/style/brand/revisions")).json()
    assert any(item["action"] == "restore" for item in revisions_after)
    # 历史不被删除
    assert any(item["action"] == "manual_update" for item in revisions_after)


async def test_edit_proposal_before_approve(client):
    opening = "大家好啊，我是阿伟，今天继续聊架构。"
    for index in range(2):
        await _make_final_draft(
            client,
            title=f"编辑建议 {index}",
            content=f"{opening}\n\n正文 {index}。\n\n结尾 {index}。",
        )
    proposals = await _brand_proposals(client)
    prop = _find(proposals, kind="opening", value=opening)
    edited_value = "大家好，我是阿伟，手动润色后的固定开头。"
    patch = await client.patch(
        f"/api/v1/style/brand/proposals/{prop['id']}",
        json={"value": edited_value, "description": "手动调整后的建议说明"},
    )
    assert patch.status_code == 200, patch.text
    body = patch.json()
    assert body["value"] == edited_value
    assert body["edited"] is True
    assert body["description"] == "手动调整后的建议说明"

    # 重新学习不会覆盖用户手动编辑过的建议内容
    await client.post("/api/v1/style/brand/learn", json={})
    pending = await _brand_proposals(client)
    same = _find(pending, fingerprint=prop["fingerprint"])
    assert same["value"] == edited_value
    assert same["edited"] is True


# ---- 八、历史文章重新分析与学习记录 ----


async def test_reanalyze_history_aggregates_and_records_runs(client):
    opening = "重新分析历史文章时识别出的固定开头，大家好我是阿伟。"
    for index in range(3):
        await _make_final_draft(
            client,
            title=f"历史终稿 {index}",
            content=f"{opening}\n\n历史正文 {index}。\n\n历史结尾 {index}。",
            auto_evolve=False,
        )
    # 确认终稿时关闭自动进化：此时没有品牌建议
    assert await _brand_proposals(client) == []

    first = await client.post("/api/v1/style/brand/learn", json={"reanalyze_history": True})
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["articles_analyzed"] == 3
    assert result["proposals_created"] >= 1
    assert result["config_changed"] is False
    proposal = _find(await _brand_proposals(client), kind="opening", value=opening)
    assert proposal["occurrences"] == 3
    assert proposal["sample_count"] == 3
    assert proposal["confidence"] > 0.7

    second = await client.post("/api/v1/style/brand/learn", json={"reanalyze_history": True})
    assert second.status_code == 200
    result2 = second.json()
    assert result2["proposals_created"] == 0
    assert result2["proposals_updated"] >= 1
    pending = await _brand_proposals(client)
    matching = [p for p in pending if p["fingerprint"] == proposal["fingerprint"]]
    assert len(matching) == 1
    assert matching[0]["occurrences"] == 3

    runs = (await client.get("/api/v1/style/brand/runs")).json()
    assert len(runs) >= 2
    assert runs[0]["articles_analyzed"] == 3
    assert runs[0]["highlights"]
    highlight = next(h for h in runs[0]["highlights"] if h["kind"] == "opening")
    assert highlight["confidence"] >= 0.6
    assert len(highlight["sample_titles"]) == 3


async def test_online_learning_does_not_write_config_on_confirm(client):
    opening = "自动学习只提案不改配置的固定开头。"
    for index in range(2):
        await _make_final_draft(
            client,
            title=f"自动学习 {index}",
            content=f"{opening}\n\n正文 {index}。\n\n结尾 {index}。",
        )
    config = await _config(client)
    assert config["opening_enabled"] is False
    assert opening not in config["opening_template"]
    # 手动优先：未配置任何品牌字段，全部保持默认关闭
    assert config["author_name"] == ""
    assert config["ending_enabled"] is False
    assert config["signature_enabled"] is False


@pytest.mark.parametrize("platform", ["wechat", "blog"])
async def test_platform_filter_in_learning(client, platform):
    opening = "只有特定平台筛选能看到的重复开头，用于验证平台过滤。"
    for index in range(2):
        await _make_final_draft(
            client,
            title=f"{platform} 过滤 {index}",
            content=f"{opening}\n\n正文 {index}。\n\n结尾 {index}。",
            platform=platform,
            auto_evolve=False,
        )
    result = await client.post("/api/v1/style/brand/learn", json={"platform": platform})
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["articles_analyzed"] == 2
    assert any(item["kind"] == "opening" for item in data["proposals"])
