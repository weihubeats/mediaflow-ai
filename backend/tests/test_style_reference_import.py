"""公众号文章范文导入与个人写作风格提取测试。

覆盖：单篇导入、多篇导入与规则聚合、URL 抓取失败不伪造成功、HTML→Markdown、
图片/小标题/引用/特殊排版块/作者/来源保留、重复范文、低置信度过滤、
不同文章类型/平台隔离、风格试写（原始/风格化/差异说明/应用与未应用规则）、
删除引用样本后的规则证据关系（不改动其他来源已确认规则与历史记录）。
"""

from __future__ import annotations

import httpx
import respx

from mediaflow.style.common import (
    MIN_INJECT_CONFIDENCE,
    normalize_article_type,
    reference_confidence,
    rule_fingerprint,
)
from mediaflow.style.html_markdown import convert_html_to_markdown, normalize_text_to_markdown
from mediaflow.style.reference_analyzer import parse_reference_markdown

ARTICLE_A = """# 为什么你的 SQLite 查询总是慢半拍？

你有没有发现，数据量一上来，接口就开始变慢？

很多人第一反应是换数据库。其实问题往往不在数据库本身，而在索引和查询写法。

## 索引到底解决什么问题？

索引不是越多越好。每多一个索引，写入就多一份成本。我见过一个项目，单表建了 12 个索引，写入性能直接掉了一半。

> 先测量，再优化；没有基线数据的优化都是猜测。

:::callout
关键判断：先看执行计划，再决定加不加索引。
:::

```python
EXPLAIN QUERY PLAN SELECT * FROM orders WHERE user_id = 1;
```

具体可以按下面的顺序排查：

- 用 EXPLAIN QUERY PLAN 看是否走索引
- 检查 WHERE 条件是否破坏索引最左前缀
- 对比优化前后的 P95 延迟

## 为什么覆盖索引这么快？

覆盖索引把查询需要的列都放进索引里。就像查字典时直接看目录，不用再翻正文。

我测试过一张 300 万行的表，覆盖索引把查询从 420ms 降到 18ms。

## 什么时候不该加索引？

如果这张表以写入为主，索引越多越慢。我反对不加测量就堆索引。

![索引优化前后对比](https://mmbiz.qpic.cn/mmbiz_png/demo1.png)

所以，先跑 EXPLAIN，再看数据。大部分慢查询，不需要换数据库，只需要把索引建对。

你怎么看？欢迎在评论区说说你的踩坑经历。我是老周，关注公众号「后端手记」。
"""

ARTICLE_B = """# 为什么缓存总是一上就出问题？

你有没有遇到过，刚加上缓存，脏数据就来了？

很多人觉得缓存就是加一层 Redis。其实缓存的核心不是快，而是一致性。

## 缓存到底该放在哪一层？

缓存不是越多越好。每多一层缓存，就多一份失效逻辑。我见过一个服务，三层缓存叠在一起，排查问题花了三天。

> 先定义失效策略，再谈缓存命中率。

:::takeaway
关键判断：没有失效策略的缓存，都是定时炸弹。
:::

```python
cache.set(key, value, ttl=60)
```

排查顺序可以按下面来：

- 先确认缓存 key 的粒度
- 再检查失效和更新顺序
- 最后对比命中率与数据库压力

## 为什么本地缓存也会出问题？

本地缓存把数据放在进程内存里。就像把常用文件放在手边，取起来快，但容易过期。

我测试过一个接口，加本地缓存后 QPS 从 800 涨到 2400。

## 什么时候不该用缓存？

如果数据强一致要求高，缓存只会放大问题。我反对为了性能牺牲正确性。

![缓存分层示意](https://mmbiz.qpic.cn/mmbiz_png/demo2.png)

所以，先想清楚失效策略，再决定要不要加缓存。大部分缓存问题，不是技术选型，而是边界没想清楚。

你怎么看？欢迎在评论区聊聊。我是老周，关注公众号「后端手记」。
"""

# 与 A/B 风格明显不同：数据型长句开头、长段落、无小标题、纯文字、总结式结尾
ARTICLE_C = (
    "# 数据库选型的一次复盘\n\n"
    "2025 年我们团队对订单库做了一次完整选型。最终把单表 1.2 亿行、峰值 QPS 8000 的核心链路迁移到分库分表方案。"
    "整体 P95 延迟从 380 毫秒下降到 96 毫秒。迁移期间通过双写校验与灰度切流，把数据不一致率控制在十万分之一以内，"
    "并且保留了完整的回滚路径。\n\n"
    "选型过程中我们对比了三种方案在写入吞吐、跨分片查询、运维复杂度与故障恢复时间上的差异。"
    "最终选择对业务改造成本最低、团队最熟悉的一种，而不是纸面参数最漂亮的一种。"
    "这次复盘想说明一个结论：数据库选型不是寻找理论上最优的架构，而是在业务约束、团队能力与长期维护成本之间"
    "找到可持续的平衡点，并且用可验证的数据支撑每一个关键决策。\n\n"
    "总而言之，先把业务约束写清楚，再用数据验证方案，最后为回滚留好路径，这比追逐新架构更重要。"
)

WECHAT_HTML = """<html><head><title>公众号测试文章</title>
<meta property="og:title" content="公众号测试文章：HTML 转 Markdown">
</head><body>
<h1 id="activity-name">公众号测试文章：HTML 转 Markdown</h1>
<a id="js_name">作者小林</a>
<div id="js_content">
  <p>你有没有发现，很多工具的文章排版比内容还重要？</p>
  <h2>为什么图片位置很重要？</h2>
  <p>第一段正文，包含<strong>加粗重点</strong>与<code>inline_code</code>。</p>
  <img data-src="https://mmbiz.qpic.cn/mmbiz_png/abc.png" alt="架构图">
  <blockquote>先保留结构，再谈分析。</blockquote>
  <pre><code class="language-python">print("hello")</code></pre>
  <section class="callout"><p>关键提示：不要丢掉图片位置。</p></section>
  <ul><li>第一点</li><li>第二点</li></ul>
  <p>结尾抛出问题：你怎么看？</p>
</div>
</body></html>
"""


async def _import(client, **body):
    resp = await client.post("/api/v1/style/import", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _pending_imported(client, platform="wechat", article_type="technical"):
    proposals = (await client.get(
        "/api/v1/style/proposals", params={"status": "PENDING"}
    )).json()
    return [
        item for item in proposals
        if item["source"] == "imported_article"
        and item["platform"] == platform
        and normalize_article_type(item["article_type"]) == normalize_article_type(article_type)
    ]


# ---- 单元：置信度、作用域指纹、HTML→Markdown、结构解析 ----


def test_reference_confidence_and_scoped_fingerprint():
    assert reference_confidence(1) == 0.45
    assert reference_confidence(1) < MIN_INJECT_CONFIDENCE
    assert reference_confidence(2) == 0.60
    assert reference_confidence(3) == 0.75
    assert reference_confidence(20) == 0.90
    # 单篇低置信度，多篇重复才提升
    assert reference_confidence(1) < reference_confidence(2) < reference_confidence(4)

    base = rule_fingerprint("正文以短句为主")
    assert rule_fingerprint("正文以短句为主", platform="wechat", article_type="technical") != base
    assert rule_fingerprint(
        "正文以短句为主", platform="wechat", article_type="technical"
    ) != rule_fingerprint("正文以短句为主", platform="wechat", article_type="opinion")
    assert rule_fingerprint(
        "正文以短句为主", platform="wechat", article_type="technical"
    ) == rule_fingerprint("正文以短句为主", platform="wechat", article_type="技术文章")
    assert normalize_article_type("技术文章") == "deep_analysis"
    assert normalize_article_type("项目介绍") == "project_recommendation"
    assert normalize_article_type("观点文章") == "opinion_commentary"


def test_html_to_markdown_preserves_structure_images_author_and_blocks():
    converted = convert_html_to_markdown(WECHAT_HTML, base_url="https://mp.weixin.qq.com/s/abc")
    markdown = converted["markdown"]
    assert converted["title"] == "公众号测试文章：HTML 转 Markdown"
    assert converted["author"] == "作者小林"
    assert "## 为什么图片位置很重要？" in markdown
    assert "**加粗重点**" in markdown
    assert "`inline_code`" in markdown
    assert "![架构图](https://mmbiz.qpic.cn/mmbiz_png/abc.png)" in markdown
    assert "> 先保留结构，再谈分析。" in markdown
    assert "```python" in markdown and 'print("hello")' in markdown
    assert ":::callout" in markdown and "关键提示：不要丢掉图片位置。" in markdown
    assert "- 第一点" in markdown and "- 第二点" in markdown

    structure = parse_reference_markdown(markdown, title=converted["title"], author=converted["author"])
    assert structure["subheadings"] and structure["subheadings"][0]["text"] == "为什么图片位置很重要？"
    assert structure["images"] and structure["images"][0]["url"].endswith("abc.png")
    assert structure["quotes"] and "先保留结构" in structure["quotes"][0]["text"]
    assert structure["blocks"] and structure["blocks"][0]["variant"] == "callout"
    assert structure["code_blocks"] == 1
    assert structure["list_items"] == 2
    # 图片在文档中的位置被保留（位于正文段落之后）
    assert structure["images"][0]["position"] > structure["paragraphs"][1]["position"]


def test_normalize_text_to_markdown_paragraphs():
    text = "第一段第一句。第一段第二句。\n\n第二段内容。\n第三段内容。"
    markdown = normalize_text_to_markdown(text)
    assert markdown == "第一段第一句。第一段第二句。\n\n第二段内容。\n\n第三段内容。"


async def test_import_markdown_and_txt_files(client):
    markdown_file = (
        "# 文件范文标题\n\n作者：文件作者\n\n## 小标题为什么重要？\n\n"
        "这是第一段。这里有两个句子。\n\n这是第二段。\n"
    )
    txt_file = "TXT 范文标题\n\n第一段内容。第一段第二句。\n第二段内容。\n"
    result = await _import(
        client,
        files=[
            {"filename": "sample.md", "content": markdown_file},
            {"filename": "note.txt", "content": txt_file},
        ],
        platform="wechat",
        article_type="项目介绍",
    )
    assert result["imported_count"] == 2
    by_title = {article["title"]: article for article in result["articles"]}
    md_article = by_title["文件范文标题"]
    assert md_article["source_kind"] == "markdown"
    assert md_article["author"] == "文件作者"
    assert md_article["article_type"] == "project_recommendation"
    assert md_article["analysis"]["structure"]["subheadings"][0]["text"] == "小标题为什么重要？"

    txt_article = by_title["TXT 范文标题"]
    assert txt_article["source_kind"] == "txt"
    detail = (await client.get(f"/api/v1/style/imported/{txt_article['id']}")).json()
    assert "第一段内容。" in detail["content"]
    assert "第二段内容。" in detail["content"]
    assert "\n\n" in detail["content"]


# ---- 单篇导入：六维画像、证据、代表样本、低置信度 ----


async def test_single_reference_import_profile_evidence_and_low_confidence(client):
    result = await _import(
        client,
        articles=[{
            "title": "为什么你的 SQLite 查询总是慢半拍？",
            "author": "老周",
            "content": ARTICLE_A,
            "source_kind": "paste",
        }],
        platform="wechat",
        article_type="技术文章",
    )
    assert result["imported_count"] == 1
    assert result["duplicates"] == []
    assert result["proposals_created"] >= 5
    assert result["articles"][0]["usage"] == "style_reference"
    assert result["articles"][0]["article_type"] == "deep_analysis"

    article = result["articles"][0]
    analysis = article["analysis"]
    # 六个维度都有画像与可核对摘要
    for key in ("opening", "body", "subheadings", "opinion", "ending", "formatting"):
        dimension = analysis["dimensions"][key]
        assert dimension["summary"]
        assert dimension["traits"], f"{key} 维度应有习惯提炼"
        assert dimension["evidence"], f"{key} 维度应有证据片段"
        for evidence in dimension["evidence"]:
            assert evidence["excerpt"]
            assert evidence["imported_article_id"] == article["id"]
            assert evidence["usage"] == "style_reference"

    # 开头为提问、小标题多为问句、排版保留引用/卡片/图片/代码/列表
    opening_rules = [t["rule"] for t in analysis["dimensions"]["opening"]["traits"]]
    assert any("提问" in rule for rule in opening_rules)
    heading_rules = [t["rule"] for t in analysis["dimensions"]["subheadings"]["traits"]]
    assert any("问句" in rule for rule in heading_rules)
    formatting_rules = [t["rule"] for t in analysis["dimensions"]["formatting"]["traits"]]
    assert any("引用块" in rule for rule in formatting_rules)
    assert any("callout" in rule for rule in formatting_rules)
    assert any("代码" in rule for rule in formatting_rules)
    assert any("列表" in rule for rule in formatting_rules)
    assert any("图文" in rule for rule in formatting_rules)

    # 每条规则建议都有证据片段与低置信度（单篇 < 0.60）
    proposals = analysis["rule_proposals"]
    assert proposals
    for proposal in proposals:
        assert proposal["confidence"] == 0.45
        assert proposal["confidence"] < MIN_INJECT_CONFIDENCE
        assert proposal["low_confidence"] is True
        assert proposal["evidence"]
        assert proposal["evidence"][0]["excerpt"]
        assert proposal["evidence"][0]["imported_article_id"] == article["id"]
    assert result["low_confidence_proposals"] == len(proposals)

    # 代表样本
    samples = analysis["representative_samples"]
    for key in ("opening", "subheadings", "opinion", "ending", "formatting"):
        assert samples[key], f"缺少 {key} 代表样本"
    assert "数据量" in samples["opening"][0]["text"]
    assert samples["subheadings"][0]["text"] == "索引到底解决什么问题？"

    # 风格画像（聚合 profile）
    profile = result["profile"]
    assert profile["total_articles"] == 1
    assert profile["total_rules"] >= 5
    assert profile["low_confidence_rules"] == profile["total_rules"]
    assert profile["high_confidence_rules"] == 0
    assert profile["dimensions"]["opening"]["items"]
    assert profile["representative_samples"]["opening"]

    # 范文只作为 style_reference 保存，不进入终稿语料库，也不修改终稿历史
    imported_list = (await client.get("/api/v1/style/imported")).json()
    assert len(imported_list) == 1
    assert imported_list[0]["usage"] == "style_reference"
    assert imported_list[0]["author"] == "老周"
    assert imported_list[0]["analysis_summary"]["rule_count"] == len(proposals)
    assert imported_list[0]["analysis_summary"]["image_count"] == 1
    assert imported_list[0]["analysis_summary"]["subheading_count"] == 3
    drafts = (await client.get("/api/v1/style/final-drafts")).json()
    assert drafts == []

    # 详情接口
    detail = (await client.get(f"/api/v1/style/imported/{article['id']}")).json()
    assert detail["profile"]["title"] == article["title"]
    assert detail["rule_proposals"]
    assert detail["representative_samples"]["opening"]

    # 待审核提案：来源 imported_article、平台与文章类型正确
    pending = await _pending_imported(client, platform="wechat", article_type="technical")
    assert len(pending) == len(proposals)
    assert all(item["confidence"] < MIN_INJECT_CONFIDENCE for item in pending)
    assert all(item["low_confidence"] for item in pending)


# ---- 多篇导入与规则聚合（单篇低置信度 → 多篇提高） ----


async def test_multi_article_import_aggregates_rules_and_raises_confidence(client):
    first = await _import(
        client,
        articles=[{"title": "SQLite 慢查询", "author": "老周", "content": ARTICLE_A}],
        platform="wechat",
        article_type="technical",
    )
    assert first["imported_count"] == 1
    pending_after_first = await _pending_imported(client)
    assert pending_after_first
    assert all(item["occurrences"] == 1 for item in pending_after_first)
    assert all(item["confidence"] == 0.45 for item in pending_after_first)

    second = await _import(
        client,
        articles=[{"title": "缓存一致性", "author": "老周", "content": ARTICLE_B}],
        platform="wechat",
        article_type="technical",
    )
    assert second["imported_count"] == 1
    assert second["proposals_updated"] >= 1

    pending = await _pending_imported(client)
    aggregated = [item for item in pending if item["occurrences"] >= 2]
    assert aggregated, "多篇范文重复出现的习惯应聚合提升置信度"
    for item in aggregated:
        assert item["confidence"] >= MIN_INJECT_CONFIDENCE
        assert item["low_confidence"] is False
        imported_ids = {
            ev.get("imported_article_id") for ev in item["evidence"] if isinstance(ev, dict)
        }
        assert len(imported_ids) >= 2
        assert all(ev.get("excerpt") for ev in item["evidence"])

    # 找到「短句」规则：两篇都具备 → 置信度 0.60；单篇独有规则仍为低置信度
    short_sentence = next(item for item in pending if "短句" in item["rule"])
    assert short_sentence["occurrences"] == 2
    assert short_sentence["confidence"] == 0.60

    profile = (await client.get(
        "/api/v1/style/reference-profile",
        params={"platform": "wechat", "article_type": "technical"},
    )).json()
    assert profile["total_articles"] == 2
    assert profile["high_confidence_rules"] >= 1
    assert profile["low_confidence_rules"] >= 1
    high_rules = [item for item in profile["rules"] if not item["low_confidence"]]
    assert high_rules and all(item["occurrences"] >= 2 for item in high_rules)
    assert profile["by_article_type"]["deep_analysis"] == 2


async def test_different_style_article_does_not_merge_unrelated_rules(client):
    await _import(
        client,
        articles=[{"title": "SQLite 慢查询", "content": ARTICLE_A}],
        platform="wechat",
        article_type="technical",
    )
    await _import(
        client,
        articles=[{"title": "数据库选型复盘", "content": ARTICLE_C}],
        platform="wechat",
        article_type="technical",
    )
    pending = await _pending_imported(client)
    # C 的「长句/长段落/无小标题/数据开头/总结结尾」不会与 A 的短句/提问开头合并
    long_sentence = next(item for item in pending if "句子偏长" in item["rule"])
    assert long_sentence["occurrences"] == 1
    assert long_sentence["confidence"] == 0.45
    short_sentence = next(item for item in pending if "短句" in item["rule"])
    assert short_sentence["occurrences"] == 1
    assert short_sentence["confidence"] == 0.45
    data_opening = next(item for item in pending if "数据" in item["rule"] and "开头" in item["rule"])
    assert data_opening["occurrences"] == 1


# ---- URL 抓取：HTML→Markdown 成功 / 抓取失败不伪造成功 ----


async def test_wechat_url_import_converts_html_and_preserves_images(client):
    url = "https://mp.weixin.qq.com/s/abc123"
    with respx.mock:
        respx.get(url).mock(
            return_value=httpx.Response(200, content=WECHAT_HTML.encode("utf-8"))
        )
        result = await _import(
            client,
            urls=[url],
            article_type="technical",
        )
    assert result["imported_count"] == 1
    assert result["fetch_errors"] == []
    article = result["articles"][0]
    assert article["source_kind"] == "wechat_url"
    assert article["platform"] == "wechat"
    assert article["title"] == "公众号测试文章：HTML 转 Markdown"
    assert article["author"] == "作者小林"
    assert article["url"] == url
    detail = (await client.get(f"/api/v1/style/imported/{article['id']}")).json()
    assert detail["url"] == url
    assert detail["author"] == "作者小林"
    content = detail["content"]
    assert "## 为什么图片位置很重要？" in content
    assert "![架构图](https://mmbiz.qpic.cn/mmbiz_png/abc.png)" in content
    assert "> 先保留结构，再谈分析。" in content
    assert ":::callout" in content
    structure = detail["analysis"]["structure"]
    assert structure["images"][0]["url"].endswith("abc.png")
    assert structure["subheadings"][0]["text"] == "为什么图片位置很重要？"
    assert structure["quotes"]
    assert structure["blocks"][0]["variant"] == "callout"


async def test_wechat_url_fetch_failure_is_honest_and_manual_fallback_works(client):
    url = "https://mp.weixin.qq.com/s/fail-case"
    with respx.mock:
        respx.get(url).mock(return_value=httpx.Response(403, content=b"verify"))
        respx.get(f"https://r.jina.ai/{url}").mock(
            return_value=httpx.Response(500, content=b"reader error")
        )
        respx.get(
            "https://archive.org/wayback/available?url=https%3A%2F%2Fmp.weixin.qq.com%2Fs%2Ffail-case"
        ).mock(return_value=httpx.Response(404, content=b"not found"))
        result = await _import(client, urls=[url], article_type="technical")

    assert result["imported_count"] == 0
    assert result["manual_required"] is True
    assert len(result["fetch_errors"]) == 1
    error = result["fetch_errors"][0]
    assert error["url"] == url
    assert error["source_kind"] == "wechat_url"
    assert error["manual_required"] is True
    assert "粘贴" in error["guidance"]
    assert "Reader API" in error["guidance"]
    assert error["attempts"]
    imported = (await client.get("/api/v1/style/imported")).json()
    assert imported == []
    pending = await _pending_imported(client)
    assert pending == []

    # 失败后用户粘贴全文，仍可正常导入分析
    fallback = await _import(
        client,
        articles=[{
            "title": "手动粘贴的公众号文章",
            "author": "老周",
            "content": ARTICLE_A,
            "url": url,
            "source_kind": "paste",
        }],
        platform="wechat",
        article_type="technical",
    )
    assert fallback["imported_count"] == 1
    assert fallback["fetch_errors"] == []
    assert fallback["articles"][0]["url"] == url
    assert fallback["proposals_created"] >= 1


# ---- 重复范文 ----


async def test_duplicate_reference_is_skipped_without_fake_import(client):
    body = {
        "articles": [{"title": "SQLite 慢查询", "content": ARTICLE_A}],
        "platform": "wechat",
        "article_type": "technical",
    }
    first = await _import(client, **body)
    assert first["imported_count"] == 1
    first_pending = await _pending_imported(client)

    second = await _import(client, **body)
    assert second["imported_count"] == 0
    assert len(second["duplicates"]) == 1
    duplicate = second["duplicates"][0]
    assert duplicate["reason"] == "content_duplicate"
    assert duplicate["existing_id"] == first["articles"][0]["id"]
    assert second["proposals_created"] == 0
    assert second["proposals_updated"] == 0

    imported = (await client.get("/api/v1/style/imported")).json()
    assert len(imported) == 1
    pending_after = await _pending_imported(client)
    assert len(pending_after) == len(first_pending)


# ---- 不同文章类型 / 平台隔离 ----


async def test_article_type_and_platform_scope_isolation(client):
    tech = await _import(
        client,
        articles=[{"title": "SQLite 慢查询", "content": ARTICLE_A}],
        platform="wechat",
        article_type="technical",
    )
    opinion = await _import(
        client,
        articles=[{"title": "SQLite 慢查询", "content": ARTICLE_A}],
        platform="wechat",
        article_type="opinion",
    )
    assert tech["imported_count"] == 1
    assert opinion["imported_count"] == 1, "同一篇文章归入不同文章类型应允许（作用域不同）"

    tech_pending = await _pending_imported(client, platform="wechat", article_type="technical")
    opinion_pending = await _pending_imported(client, platform="wechat", article_type="opinion")
    assert tech_pending and opinion_pending
    assert {item["fingerprint"] for item in tech_pending}.isdisjoint(
        {item["fingerprint"] for item in opinion_pending}
    )
    # 类型内单篇仍为低置信度，不跨类型聚合
    assert all(item["occurrences"] == 1 for item in tech_pending)
    assert all(item["occurrences"] == 1 for item in opinion_pending)
    assert all(item["confidence"] == 0.45 for item in opinion_pending)

    # 采纳技术文章提案 → 规则只在 technical 作用域生效
    target = next(item for item in tech_pending if "短句" in item["rule"])
    approve = (await client.post(f"/api/v1/style/proposals/{target['id']}/approve")).json()
    rule = approve["rule"]
    assert rule["article_type"] == "deep_analysis"
    assert rule["platform"] == "wechat"
    assert rule["injectable"] is True

    tech_rules = (await client.get(
        "/api/v1/style/rules", params={"platform": "wechat", "article_type": "technical"}
    )).json()
    opinion_rules = (await client.get(
        "/api/v1/style/rules", params={"platform": "wechat", "article_type": "opinion"}
    )).json()
    assert any(item["id"] == rule["id"] for item in tech_rules)
    assert all(item["id"] != rule["id"] for item in opinion_rules)

    tech_ctx = (await client.get(
        "/api/v1/style/context-preview",
        params={"platform": "wechat", "article_type": "technical"},
    )).json()
    opinion_ctx = (await client.get(
        "/api/v1/style/context-preview",
        params={"platform": "wechat", "article_type": "opinion"},
    )).json()
    assert target["rule"] in tech_ctx["rendered"]
    assert target["rule"] not in opinion_ctx["rendered"]

    # 平台隔离：同规则文本在 blog 平台不会复用 wechat 已确认规则
    blog = await _import(
        client,
        articles=[{"title": "SQLite 慢查询", "content": ARTICLE_A}],
        platform="blog",
        article_type="technical",
    )
    blog_pending = await _pending_imported(client, platform="blog", article_type="technical")
    blog_target = next(item for item in blog_pending if "短句" in item["rule"])
    assert blog_target["id"] != target["id"]
    assert blog_target["fingerprint"] != target["fingerprint"]
    assert blog_target["confidence"] == 0.45
    assert blog["imported_count"] == 1

    # 画像按作用域过滤
    tech_profile = (await client.get(
        "/api/v1/style/reference-profile",
        params={"platform": "wechat", "article_type": "technical"},
    )).json()
    opinion_profile = (await client.get(
        "/api/v1/style/reference-profile",
        params={"platform": "wechat", "article_type": "opinion"},
    )).json()
    assert tech_profile["total_articles"] == 1
    assert opinion_profile["total_articles"] == 1
    assert tech_profile["by_article_type"] == {"deep_analysis": 1}
    assert opinion_profile["by_article_type"] == {"opinion_commentary": 1}


# ---- 风格试写：选历史范文 + 新主题 ----


async def test_style_trial_with_reference_article(client):
    imported = await _import(
        client,
        articles=[{
            "title": "为什么你的 SQLite 查询总是慢半拍？",
            "author": "老周",
            "content": ARTICLE_A,
        }],
        platform="wechat",
        article_type="technical",
    )
    article = imported["articles"][0]

    resp = await client.post("/api/v1/style/ab/run", json={
        "topic": "SQLite 索引优化",
        "reference_article_id": article["id"],
    })
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["mode"] == "reference"
    assert result["reference_article_id"] == article["id"]
    assert result["reference_title"] == article["title"]
    assert result["platform"] == "wechat"
    assert result["article_type"] == "deep_analysis"
    assert result["plain"] != result["styled"]
    assert "先说结论" in result["styled"]

    applied = result["applied_rules"]
    assert applied, "风格试写应实际应用参考范文规则"
    assert all(item["rule"] and item["source"] in ("reference_sample", "style_rule") for item in applied)
    assert all("matched" in item for item in applied)

    unapplied = result["unapplied_rules"]
    assert unapplied, "应列出未应用规则及原因"
    assert all(item.get("reason") for item in unapplied)
    # 固定签名/关注引导不套用到新主题
    assert any("签名" in item["reason"] or "模板" in item["reason"] for item in unapplied)

    explanation = result["diff_explanation"]
    assert explanation["summary"]
    assert explanation["applied_count"] == len(applied)
    assert explanation["unapplied_count"] == len(unapplied)
    assert result["comparison"]["mode"] == "reference"
    assert result["comparison"]["style_context_text"]
    assert article["title"] in result["comparison"]["style_context_text"]
    assert result["style_context"]["reference"]["article_id"] == article["id"]
    assert result["disclaimer"]

    # 试写记录持久化，可查询历史与详情
    history = (await client.get("/api/v1/style/ab/history")).json()
    assert history and history[0]["id"] == result["id"]
    assert history[0]["reference_article_id"] == article["id"]
    detail = (await client.get(f"/api/v1/style/ab/{result['id']}")).json()
    assert detail["reference_title"] == article["title"]
    assert detail["applied_rules"]


async def test_style_trial_reports_global_unapplied_rules_with_reasons(client):
    imported = await _import(
        client,
        articles=[{"title": "SQLite 慢查询", "content": ARTICLE_A}],
        platform="wechat",
        article_type="technical",
    )
    article = imported["articles"][0]
    # 一条被禁用的全局规则 + 一条低置信度规则（手工创建后禁用/低置信度）
    disabled = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE",
        "rule": "禁用规则：每段都要加表情",
        "platform": "wechat",
        "article_type": "technical",
        "confidence": 0.9,
    })).json()["rule"]
    await client.patch(f"/api/v1/style/rules/{disabled['id']}", json={"enabled": False})
    low = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE",
        "rule": "低置信度规则：每段开头用问号",
        "platform": "wechat",
        "article_type": "technical",
        "confidence": 0.5,
    })).json()["rule"]

    result = (await client.post("/api/v1/style/ab/run", json={
        "topic": "SQLite 索引优化",
        "reference_article_id": article["id"],
    })).json()
    unapplied = {item["rule"]: item for item in result["unapplied_rules"]}
    assert "禁用规则：每段都要加表情" in unapplied
    assert unapplied["禁用规则：每段都要加表情"]["reason"] == "规则已禁用"
    assert "低置信度规则：每段开头用问号" in unapplied
    assert "低于自动注入阈值" in unapplied["低置信度规则：每段开头用问号"]["reason"]
    assert low["confidence"] == 0.5


# ---- 删除引用样本：规则证据关系清理，不改动其他来源已确认规则与历史记录 ----


async def test_delete_reference_updates_evidence_links_and_keeps_confirmed_history(client):
    # 1. 手动确认的规则（非范文来源）与历史记录必须保持不变
    manual = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE",
        "rule": "手动确认规则：先给结论再展开",
        "platform": "wechat",
        "article_type": "technical",
        "confidence": 0.9,
    })).json()["rule"]
    manual_before = (await client.get("/api/v1/style/rules")).json()
    manual_before = next(item for item in manual_before if item["id"] == manual["id"])
    evolutions_before = (await client.get("/api/v1/style/evolution/history")).json()
    drafts_before = (await client.get("/api/v1/style/final-drafts")).json()

    # 2. 导入两篇共享习惯的范文
    first = await _import(
        client,
        articles=[{"title": "SQLite 慢查询", "author": "老周", "content": ARTICLE_A}],
        platform="wechat",
        article_type="technical",
    )
    second = await _import(
        client,
        articles=[{"title": "缓存一致性", "author": "老周", "content": ARTICLE_B}],
        platform="wechat",
        article_type="technical",
    )
    article_a = first["articles"][0]["id"]
    article_b = second["articles"][0]["id"]

    pending = await _pending_imported(client)
    shared = next(
        item for item in pending if "短句" in item["rule"] and item["occurrences"] == 2
    )
    # 采纳共享提案 → 生成 imported_article 来源规则，证据包含两篇范文
    approved = (await client.post(f"/api/v1/style/proposals/{shared['id']}/approve")).json()
    rule = approved["rule"]
    assert rule["source"] == "imported_article"
    evidence_ids = {
        ev.get("imported_article_id") for ev in rule["evidence"] if isinstance(ev, dict)
    }
    assert {article_a, article_b} <= evidence_ids

    # 3. 删除第一篇引用样本
    delete_result = (await client.delete(f"/api/v1/style/imported/{article_a}")).json()
    assert delete_result["deleted"] == article_a
    assert delete_result["rules_updated"] >= 1
    assert delete_result["proposals_removed"] >= 1 or delete_result["proposals_updated"] >= 1

    # 规则证据只保留剩余样本 B，不再引用已删除样本 A
    rules_after = (await client.get("/api/v1/style/rules")).json()
    rule_after = next(item for item in rules_after if item["id"] == rule["id"])
    remaining_ids = {
        ev.get("imported_article_id")
        for ev in rule_after["evidence"] if isinstance(ev, dict)
    }
    assert article_a not in remaining_ids
    assert article_b in remaining_ids
    assert rule_after["confidence"] == rule["confidence"]  # 已确认规则置信度不因删除证据被改写

    # 仅属于 A 的 PENDING 提案被清理，不再残留指向 A 的证据
    pending_after = await _pending_imported(client)
    for item in pending_after:
        for ev in item["evidence"]:
            assert ev.get("imported_article_id") != article_a
    assert all(item["id"] != shared["id"] for item in pending_after)  # 已采纳提案保留为历史

    # 手动规则与其他来源历史记录完全不变
    manual_after = next(
        item for item in rules_after if item["id"] == manual["id"]
    )
    assert manual_after["confidence"] == manual_before["confidence"]
    assert manual_after["evidence"] == manual_before["evidence"]
    assert manual_after["updated_at"] == manual_before["updated_at"]
    assert (await client.get("/api/v1/style/evolution/history")).json() == evolutions_before
    assert (await client.get("/api/v1/style/final-drafts")).json() == drafts_before

    # 4. 删除最后一篇引用样本 B：范文来源规则因证据全部失效被移除
    delete_last = (await client.delete(f"/api/v1/style/imported/{article_b}")).json()
    assert delete_last["rules_removed"] >= 1
    rules_final = (await client.get("/api/v1/style/rules")).json()
    assert all(item["id"] != rule["id"] for item in rules_final)
    assert any(item["id"] == manual["id"] for item in rules_final)
    assert (await client.get("/api/v1/style/imported")).json() == []


async def test_delete_reference_keeps_shared_rule_with_remaining_evidence(client):
    """删除一篇样本后，共享规则证据减少但置信度按剩余样本数重算，提案不丢证据。"""
    first = await _import(
        client,
        articles=[{"title": "SQLite 慢查询", "content": ARTICLE_A}],
        platform="wechat",
        article_type="technical",
    )
    second = await _import(
        client,
        articles=[{"title": "缓存一致性", "content": ARTICLE_B}],
        platform="wechat",
        article_type="technical",
    )
    # 再导入第三篇同风格文章，使共享规则置信度为 0.75
    third_article = ARTICLE_A.replace("SQLite", "PostgreSQL").replace("慢半拍", "慢三拍")
    third = await _import(
        client,
        articles=[{"title": "PostgreSQL 慢查询", "content": third_article}],
        platform="wechat",
        article_type="technical",
    )
    assert third["imported_count"] == 1
    pending = await _pending_imported(client)
    shared = next(item for item in pending if "短句" in item["rule"])
    assert shared["occurrences"] == 3
    assert shared["confidence"] == 0.75

    deleted_id = first["articles"][0]["id"]
    result = (await client.delete(f"/api/v1/style/imported/{deleted_id}")).json()
    assert result["proposals_updated"] >= 1
    pending_after = await _pending_imported(client)
    shared_after = next(item for item in pending_after if "短句" in item["rule"])
    assert shared_after["id"] == shared["id"]
    assert shared_after["occurrences"] == 2
    assert shared_after["confidence"] == 0.60
    assert all(
        ev.get("imported_article_id") != deleted_id for ev in shared_after["evidence"]
    )
    remaining = {
        ev.get("imported_article_id") for ev in shared_after["evidence"] if isinstance(ev, dict)
    }
    assert second["articles"][0]["id"] in remaining
    assert third["articles"][0]["id"] in remaining
