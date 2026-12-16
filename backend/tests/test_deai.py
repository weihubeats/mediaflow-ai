"""去 AI 味引擎测试（第九节）。

覆盖：机械连接词/空洞表达检测、技术文章（长代码/图片表格）、事实变化拦截、
代码变化拦截、修订失败回滚、应用/单段接受/拒绝/撤销/重新执行、规则在线配置。
"""

from __future__ import annotations

from mediaflow.deai.analyzer import rule_scan
from mediaflow.deai.rewriter import apply_segments
from mediaflow.deai.rules import DEFAULT_CATALOG
from mediaflow.deai.snapshot import compare_snapshots, extract_snapshot, line_diff

AI_ARTICLE = """## 首先，认识这个工具

首先，这个工具解决了批量处理的痛点。它让处理速度提升了 42%，默认使用 WAL 模式。

值得注意的是，它的安装非常简单：

```bash
pip install demo-tool==2.1.0
```

不仅如此，它还支持 FTS5 全文检索。综上所述，这是一个值得关注的工具。

总而言之，未来可期。你怎么看？欢迎评论区聊聊！
"""

CODE_ARTICLE = """## 数据处理实战

处理命令如下：

```python
import sqlite3
conn = sqlite3.connect("demo.db", timeout=5)
rows = conn.execute("SELECT 1").fetchall()
```

关键参数见 `sqlite3.connect` 的 `timeout=5`。详细说明见 https://docs.example.com/api 。

| 参数 | 含义 |
| --- | --- |
| timeout | 超时秒数 |

综上，配置完成。
"""


async def _create_article(client, title, content):
    resp = await client.post("/api/v1/articles", json={"title": title, "content": content})
    return resp.json()


# ---- 检测 ----


def test_rule_scan_mechanical_connectives():
    issues = rule_scan(AI_ARTICLE)
    keys = [i.rule_key for i in issues]
    assert "mechanical_connectives" in keys
    assert "notice_phrases" in keys
    assert any("首先" in i.excerpt for i in issues if i.rule_key == "mechanical_connectives")


def test_rule_scan_hollow_and_closing():
    issues = rule_scan(AI_ARTICLE)
    keys = [i.rule_key for i in issues]
    assert "hollow_ending" in keys or "ai_boilerplate_close" in keys
    assert "hollow_interactive_ending" in keys  # 你怎么看？欢迎评论区


def test_rule_scan_clean_technical_article():
    """干净的技术文章（代码/表格/链接）不应误报词语类问题。"""
    issues = rule_scan(CODE_ARTICLE)
    wording = [i for i in issues if i.category == "WORDING"]
    # 只剩"综上"一个命中（真实问题），不应有时代开场/赋能类误报
    assert all("赋能" not in i.excerpt for i in wording)


def test_rule_scan_disabled_keys():
    issues = rule_scan(AI_ARTICLE, disabled_keys={"mechanical_connectives"})
    assert "mechanical_connectives" not in [i.rule_key for i in issues]


def test_rule_scan_custom_rule():
    custom = [{"key": "my_jargon", "category": "WORDING", "pattern": "魔法位数",
               "severity": 3, "message": "团队黑话", "suggestion": "换成通用说法"}]
    issues = rule_scan("这个魔法位数很重要。", custom_rules=custom)
    assert any(i.rule_key == "my_jargon" for i in issues)


def test_rules_catalog_seven_categories():
    categories = {rule.category for rule in DEFAULT_CATALOG.rules}
    assert categories == {"WORDING", "SENTENCE", "STRUCTURE", "TONE", "CONTENT", "FORMATTING", "CLOSING"}


# ---- FactSnapshot ----


def test_snapshot_extracts_facts():
    snap = extract_snapshot(AI_ARTICLE)
    assert "42%" in snap.numbers
    # 版本号在代码块内，按代码保护（不进散文数字快照）
    assert snap.code_blocks and "pip install demo-tool==2.1.0" in snap.code_blocks[0]
    assert snap.headings and snap.headings[0].startswith("##")


def test_snapshot_compare_detects_number_change():
    before = extract_snapshot("速度提升 42%，版本 v1.2.3。")
    after = extract_snapshot("速度提升 45%，版本 v1.2.3。")
    passed, failures, _ = compare_snapshots(before, after)
    assert not passed
    assert any("42%" in f for f in failures)


def test_snapshot_compare_detects_code_change():
    before = extract_snapshot(CODE_ARTICLE)
    tampered = CODE_ARTICLE.replace('timeout=5", ', 'timeout=9", ').replace("timeout=5", "timeout=9")
    after = extract_snapshot(tampered)
    passed, failures, _ = compare_snapshots(before, after)
    assert not passed
    assert any("代码块" in f or "行内代码" in f for f in failures)


def test_snapshot_compare_detects_link_loss():
    before = extract_snapshot(CODE_ARTICLE)
    after = extract_snapshot(CODE_ARTICLE.replace("https://docs.example.com/api", "（见官方文档）"))
    passed, failures, _ = compare_snapshots(before, after)
    assert not passed
    assert any("链接" in f for f in failures)


def test_snapshot_compare_passes_on_equivalent():
    before = extract_snapshot(CODE_ARTICLE)
    after = extract_snapshot(CODE_ARTICLE)  # 未变
    passed, failures, _ = compare_snapshots(before, after)
    assert passed and not failures


def test_line_diff_and_partial_apply():
    original = "第一段。\n\n需要改的句子。\n\n第三段。"
    rewritten = "第一段。\n\n改好的句子。\n\n第三段。"
    diff = line_diff(original, rewritten)
    changed = [i for i, seg in enumerate(diff) if seg["op"] != "equal"]
    assert len(changed) == 1
    # 接受修改
    assert apply_segments(diff, changed).strip() == rewritten.strip()
    # 拒绝（未接受任何修改段）→ 原文
    assert apply_segments(diff, []).strip() == original.strip()


# ---- API 全流程 ----


async def test_analyze_only_does_not_modify(client):
    article = await _create_article(client, "检测文章", AI_ARTICLE)
    resp = await client.post(f"/api/v1/deai/articles/{article['id']}/analyze", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ANALYZED"
    assert body["issues"], "应检出 AI 味问题"
    assert body["fact_snapshot_summary"]["numbers"] >= 1
    # 文章未被修改
    after = (await client.get(f"/api/v1/articles/{article['id']}")).json()
    assert after["content"] == AI_ARTICLE
    assert after["current_version_no"] == 0  # 检测不产生版本


async def test_rewrite_apply_undo_cycle(client):
    article = await _create_article(client, "修订文章", AI_ARTICLE)
    analyze = (await client.post(f"/api/v1/deai/articles/{article['id']}/analyze", json={})).json()
    pass_id = analyze["id"]

    rewrite = (await client.post(f"/api/v1/deai/passes/{pass_id}/rewrite")).json()
    assert rewrite["status"] == "REWRITTEN", rewrite.get("error_message")
    assert rewrite["fact_check"]["passed"] is True
    assert rewrite["scores"]["fact_consistency"] == 10
    assert rewrite["scores"]["disclaimer"]
    # Diff 存在且含修改段
    changed = [seg for seg in rewrite["diff"] if seg["op"] != "equal"]
    assert changed, "Mock 修订应产生修改"
    # 应用前文章未变
    mid = (await client.get(f"/api/v1/articles/{article['id']}")).json()
    assert mid["content"] == AI_ARTICLE

    applied = (await client.post(f"/api/v1/deai/passes/{pass_id}/apply")).json()
    assert applied["status"] == "APPLIED"
    assert applied["original_version_no"] and applied["result_version_no"]

    # 应用后文章已变，且原文/结果都是独立版本（第七节）
    after = (await client.get(f"/api/v1/articles/{article['id']}")).json()
    assert after["content"] != AI_ARTICLE
    versions = (await client.get(f"/api/v1/articles/{article['id']}/versions")).json()
    sources = [v["source"] for v in versions]
    assert "manual" in sources and "deai" in sources

    # 撤销 → 回到原文
    undone = (await client.post(f"/api/v1/deai/passes/{pass_id}/undo")).json()
    assert undone["status"] == "UNDONE"
    reverted = (await client.get(f"/api/v1/articles/{article['id']}")).json()
    assert reverted["content"] == AI_ARTICLE


async def test_partial_segment_accept(client):
    article = await _create_article(client, "单段接受", AI_ARTICLE)
    analyze = (await client.post(f"/api/v1/deai/articles/{article['id']}/analyze", json={})).json()
    rewrite = (await client.post(f"/api/v1/deai/passes/{analyze['id']}/rewrite")).json()
    changed = [i for i, seg in enumerate(rewrite["diff"]) if seg["op"] != "equal"]
    # 只接受第一个修改段
    partial = (await client.post(f"/api/v1/deai/passes/{analyze['id']}/apply",
                                 json={"accepted_indexes": changed[:1]})).json()
    assert partial["status"] == "APPLIED"
    after = (await client.get(f"/api/v1/articles/{article['id']}")).json()
    # 未接受的修改段保留原文：原机械词仍部分存在
    assert after["content"] != rewrite["result_preview"]  # 不等于全量修订稿


async def test_reject_discards_pass(client):
    article = await _create_article(client, "拒绝测试", AI_ARTICLE)
    analyze = (await client.post(f"/api/v1/deai/articles/{article['id']}/analyze", json={})).json()
    rejected = (await client.post(f"/api/v1/deai/passes/{analyze['id']}/reject")).json()
    assert rejected["status"] == "REJECTED"
    apply_resp = await client.post(f"/api/v1/deai/passes/{analyze['id']}/apply")
    assert apply_resp.status_code == 409  # REJECTED 状态不能应用


async def test_rerun_after_failure_then_success(client):
    """修订失败（事实变化被拦截）→ 重新执行 → 通过 → 应用（第九节：修订失败回滚）。"""
    article = await _create_article(client, "重跑测试", AI_ARTICLE)
    analyze = (await client.post(f"/api/v1/deai/articles/{article['id']}/analyze", json={})).json()
    pass_id = analyze["id"]

    # 让 Mock 的 rewrite 篡改数字 → 事实保护拦截
    from mediaflow.ai.mock import MockProvider

    async def tampering(prompt: str) -> str:
        text = MockProvider()._deai_rewrite(prompt)
        return text.replace("42%", "45%")

    container = client._transport.app.state.container
    # 直接构造失败路径：注入篡改 provider

    class TamperProvider(MockProvider):
        async def generate(self, request):
            result = await super().generate(request)
            if "[mediaflow-stage:deai_rewrite]" in request.prompt:
                from mediaflow.ai.base import GenerateResult

                return GenerateResult(
                    text=result.text.replace("42%", "45%"),
                    model="mock-1", provider="mock", input_tokens=1, output_tokens=1,
                )
            return result

    original_service = container.deai_service
    tamper_service = TamperProvider()
    # monkeypatch provider 构建
    import mediaflow.deai.service as service_mod

    real_build = service_mod.build_provider

    async def run_tampered():
        service_mod.build_provider = lambda config: tampering and tamper_service
        try:
            return await original_service.rewrite(pass_id)
        finally:
            service_mod.build_provider = real_build

    failed = await run_tampered()
    assert failed["status"] == "FAILED"
    assert failed["fact_check"]["passed"] is False
    assert any("42%" in f for f in failed["fact_check"]["failures"])
    # 文章未被覆盖（第四节：不自动覆盖原始文章）
    after = (await client.get(f"/api/v1/articles/{article['id']}")).json()
    assert after["content"] == AI_ARTICLE

    # 重新执行（恢复正常 provider）→ 通过
    retried = (await client.post(f"/api/v1/deai/passes/{pass_id}/rewrite")).json()
    assert retried["status"] == "REWRITTEN", retried.get("error_message")
    applied = (await client.post(f"/api/v1/deai/passes/{pass_id}/apply")).json()
    assert applied["status"] == "APPLIED"


async def test_light_intensity_only_wording(client):
    article = await _create_article(client, "轻度模式", AI_ARTICLE)
    analyze = (await client.post(f"/api/v1/deai/articles/{article['id']}/analyze",
                                 json={"intensity": "light"})).json()
    rewrite = (await client.post(f"/api/v1/deai/passes/{analyze['id']}/rewrite")).json()
    assert rewrite["status"] == "REWRITTEN"
    # 轻度模式仍通过了事实保护
    assert rewrite["fact_check"]["passed"] is True


async def test_rules_config_endpoints(client):
    listing = (await client.get("/api/v1/deai/rules")).json()
    keys = {r["key"] for r in listing["rules"]}
    assert "mechanical_connectives" in keys
    assert len(listing["categories"]) == 7

    # 停用一条规则
    updated = (await client.put("/api/v1/deai/rules",
                                json={"disabled_keys": ["mechanical_connectives"]})).json()
    assert "mechanical_connectives" in updated["disabled_keys"]
    listing = (await client.get("/api/v1/deai/rules")).json()
    rule = next(r for r in listing["rules"] if r["key"] == "mechanical_connectives")
    assert rule["enabled"] is False

    # 分析时该规则不再命中
    article = await _create_article(client, "规则停用", AI_ARTICLE)
    analyze = (await client.post(f"/api/v1/deai/articles/{article['id']}/analyze", json={})).json()
    rule_keys = {i["rule_key"] for i in analyze["issues"]}
    assert "mechanical_connectives" not in rule_keys

    # 恢复
    await client.put("/api/v1/deai/rules", json={"disabled_keys": []})


async def test_passes_listing(client):
    article = await _create_article(client, "列表测试", AI_ARTICLE)
    await client.post(f"/api/v1/deai/articles/{article['id']}/analyze", json={})
    await client.post(f"/api/v1/deai/articles/{article['id']}/analyze", json={"intensity": "deep"})
    passes = (await client.get(f"/api/v1/deai/articles/{article['id']}/passes")).json()
    assert len(passes) == 2
    assert {p["intensity"] for p in passes} == {"standard", "deep"}


def test_soften_ai_cliches_rewrites_phrases_and_preserves_facts():
    """确定性去 AI 味兜底：改写万能句式但不改数字、代码、行内代码与链接。"""
    from mediaflow.pipeline.validators import soften_ai_cliches

    sample = (
        "### 不是分叉，而是移植仓\n\n"
        "这不是一个模糊的声明，而是清晰的边界，速度提升 42%。值得注意的是，真正决定质量的是 411 个匹配。\n\n"
        "```python\n"
        'x = "不是A，而是B"\n'
        "```\n\n"
        "行内 `不是A，而是B` 与链接 https://example.com/a 不受影响。\n"
    )
    out = soften_ai_cliches(sample)
    assert out.startswith("### 与其说分叉，不如说移植仓")
    assert "并非一个模糊的声明" in out
    assert "42%" in out and "411" in out
    assert "值得注意的是" not in out
    assert 'x = "不是A，而是B"' in out
    assert "行内 `不是A，而是B` 与链接 https://example.com/a 不受影响。" in out
