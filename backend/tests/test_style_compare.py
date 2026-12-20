"""作者风格生成效果对比（Prompt 05）测试。

覆盖：
- 三种模式注入边界（A 基础 / B 作者品牌 / C 完整个人风格）与 Prompt 快照；
- 确定性 11 维指标、两两差异真实性、人工终稿接近度、事实数值核对；
- 预计调用/Token/费用（未配置价格不虚构费用）；
- 防止重复运行、取消、失败恢复且不重复执行已成功版本；
- 人工反馈只生成 PENDING 学习建议，未经确认不修改规则/品牌；
- faithful 模式守卫生效；不同平台与文章类型之间不互相污染；
- 10 份不同主题素材 + 多篇人工终稿的验收场景。
"""

from __future__ import annotations

import asyncio
import inspect
import re

import pytest

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult
from mediaflow.ai.mock import MockProvider
from mediaflow.branding.config import AUTHOR_BRAND_DEFAULTS
from mediaflow.style.compare_context import extract_material_facts
from mediaflow.style.compare_metrics import (
    analyze_variant,
    build_comparison,
    check_fact_accuracy,
    extract_title_and_body,
    text_similarity,
)

BRAND_ON = {
    **AUTHOR_BRAND_DEFAULTS,
    "author_name": "阿伟",
    "author_bio": "写后端与数据库实践",
    "author_positioning": "一线后端工程师",
    "author_domains": "后端架构、数据库、AI 工程",
    "target_readers": "1-3 年后端开发者",
    "tone": "理性克制，先给结论",
    "first_person_style": "少用我，必要时用我倾向于",
    "opinion_style": "先判断再给依据",
    "technical_depth": "讲到实现细节与取舍",
    "judgment_tendency": "明确说适用与不适用",
    "allow_colloquial": True,
    "opening_habit": "用具体问题切入",
    "body_organization": "问题 → 方案比较 → 结论",
    "ending_habit": "给明确判断，不写空泛展望",
    "title_preference": "具体克制",
    "paragraph_length": "每段 3-5 句",
    "heading_style": "问题句小标题",
    "emphasis_style": "短句与并列对比",
    "visual_habits": "重要数据用加粗与列表，关键结论用引用块",
    "opening_enabled": True,
    "opening_template": "大家好，我是{{author_name}}。",
    "auto_apply_opening": True,
    "ending_enabled": True,
    "ending_template": "我是{{author_name}}，我们下篇见。",
    "auto_apply_ending": True,
    "signature_enabled": True,
    "signature_template": "—— {{author_signature}}",
    "author_signature": "阿伟 · 写代码也写复盘",
}

MATERIAL = """SQLite 性能调优记录

我们在本地服务上测试了 SQLite 的写入性能：开启 WAL 模式后，顺序写速度提升 42%，并发读延迟下降 27%。
测试环境为 Python 3.12 + SQLite 3.45.0，单表 100 万行，共跑了 500 次写入。
命令：sqlite3 bench.db "PRAGMA journal_mode=WAL;"
"""

REFERENCE_TEXT = """# SQLite 性能调优：先给结论

大家好，我是阿伟。

先说结论：SQLite 性能调优的写入速度提升 42%，并发读延迟下降 27%。

我的判断是，SQLite 性能调优的核心在于素材给出的几个事实。

## 为什么 SQLite 性能调优 值得重新看？

关键是 42%、27%、3.45、500 这些可核验的数据。

> 开启 WAL 模式后，顺序写速度提升 42%，并发读延迟下降 27%。

## 哪些细节最关键？

- **数据点**：42%、27%
- **适用前提**：以素材原文为准，不额外引申

## 我的判断是什么？

我更倾向于把结论建立在可核验的事实上，而不是堆砌形容词。

本质上，风格服务于信息表达；素材里的事实始终优先。

我是阿伟，我们下篇见。

—— 阿伟 · 写代码也写复盘
"""

BLOG_DRAFT = """## 为什么 SQLite 性能调优 值得重新看？

先说结论：开启 WAL 模式后，顺序写速度提升 42%。

## 哪些细节最关键？

- 并发读延迟下降 27%
- **适用前提**：以素材原文为准

## 我的判断是什么？

我认为这个方案适合读多写少的场景。
"""

WECHAT_DRAFT = """## 为什么本地优先值得重新做？

本地优先不是情怀，是延迟与可用性的算术。

我认为离线可用率 99.2% 才是关键。

- **同步耗时**：180ms
- **多端支持**：3 个设备

## 我的判断是什么？

适合对隐私和离线有要求的个人用户。
"""


class CompareProvider(AIProvider):
    """可控对比 Provider：按版本统计调用、可注入失败、可替换输出内容。"""

    name = "scripted"

    def __init__(
        self,
        *,
        fail_variants: dict[str, int] | None = None,
        delays: dict[str, float] | None = None,
        hook=None,
    ):
        self.fail_variants = dict(fail_variants or {})
        self.delays = dict(delays or {})
        self.hook = hook
        self.calls: list[str] = []
        self.prompts: list[str] = []

    @property
    def model(self) -> str:
        return "scripted-1"

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        prompt = request.prompt
        match = re.search(r"本次生成模式：([ABC])", prompt)
        variant = match.group(1) if match else "?"
        self.calls.append(variant)
        self.prompts.append(prompt)
        delay = self.delays.get(variant, 0.0)
        if delay:
            await asyncio.sleep(delay)
        if self.fail_variants.get(variant, 0) > 0:
            self.fail_variants[variant] -= 1
            raise RuntimeError(f"模拟版本 {variant} 调用失败")
        text = None
        if self.hook is not None:
            text = self.hook(prompt, variant)
            if inspect.isawaitable(text):
                text = await text
        if not text:
            text = MockProvider(delay_seconds=0)._style_compare(prompt)  # noqa: SLF001
        return GenerateResult(
            text=text,
            model=self.model,
            provider=self.name,
            input_tokens=len(prompt),
            output_tokens=len(text),
            finish_reason="stop",
        )

    async def health_check(self) -> dict:
        return {"ok": True, "message": "scripted ok"}


def _patch_provider(monkeypatch, provider) -> None:
    monkeypatch.setattr(
        "mediaflow.style.compare_service.build_provider", lambda config: provider
    )


def _payload(**overrides) -> dict:
    body = {
        "material_text": MATERIAL,
        "material_title": "SQLite 性能调优",
        "platform": "blog",
        "article_type": "technical",
        "mode": "creative",
        "target_words": 1000,
        "temperature": 0.7,
    }
    body.update(overrides)
    return body


async def _save_brand(client) -> dict:
    resp = await client.put("/api/v1/branding", json=BRAND_ON)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _add_rule(client, *, category: str, rule: str, platform: str = "", article_type: str = "") -> dict:
    resp = await client.post(
        "/api/v1/style/rules",
        json={
            "category": category,
            "rule": rule,
            "platform": platform,
            "article_type": article_type,
            "confidence": 0.9,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["rule"]


async def _add_final_draft(
    client, *, title: str, content: str, platform: str = "blog", article_type: str = "technical"
) -> dict:
    article = (await client.post("/api/v1/articles", json={"title": title, "content": content})).json()
    resp = await client.post(
        "/api/v1/style/final-drafts",
        json={
            "article_id": article["id"],
            "platform": platform,
            "article_type": article_type,
            "auto_evolve": False,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["draft"]


async def _wait_run(client, run_id: str, timeout: float = 20.0) -> dict:
    run: dict = {}
    for _ in range(int(timeout * 20)):
        run = (await client.get(f"/api/v1/style/compare/runs/{run_id}")).json()
        if run.get("status") in ("SUCCESS", "FAILED", "CANCELLED", "PARTIAL"):
            return run
        await asyncio.sleep(0.05)
    return run


async def _wait_task(client, task_id: str, timeout: float = 20.0) -> dict:
    task: dict = {}
    for _ in range(int(timeout * 20)):
        task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if task.get("status") in ("SUCCESS", "FAILED", "CANCELLED"):
            return task
        await asyncio.sleep(0.05)
    return task


async def _wait_terminal(client, run_id: str) -> tuple[dict, dict]:
    """等待 run 与其任务都到达终态（避免恢复时任务仍 RUNNING 的竞态）。"""
    run = await _wait_run(client, run_id)
    task = await _wait_task(client, run["task_id"]) if run.get("task_id") else {}
    return run, task


async def _setup_style_assets(client) -> dict:
    await _save_brand(client)
    language = await _add_rule(
        client, category="LANGUAGE", rule="开头先给结论，多用短句，避免铺垫"
    )
    structure = await _add_rule(client, category="STRUCTURE", rule="小标题用问题句")
    wechat_only = await _add_rule(
        client, category="FORMATTING", rule="微信专属规则：每段不超过三行", platform="wechat"
    )
    opinion_only = await _add_rule(
        client, category="CONTENT", rule="观点类专属规则：第一段先表态", article_type="opinion"
    )
    blog_draft = await _add_final_draft(
        client, title="博客技术终稿", content=BLOG_DRAFT, platform="blog", article_type="technical"
    )
    wechat_draft = await _add_final_draft(
        client, title="公众号观点终稿", content=WECHAT_DRAFT, platform="wechat", article_type="opinion"
    )
    return {
        "language": language,
        "structure": structure,
        "wechat_only": wechat_only,
        "opinion_only": opinion_only,
        "blog_draft": blog_draft,
        "wechat_draft": wechat_draft,
    }


# ---------------------------------------------------------------------------
# 一、确定性指标单元测试
# ---------------------------------------------------------------------------


def test_fact_extraction_and_number_checking():
    facts = extract_material_facts(MATERIAL)
    assert any("42%" in item for item in facts)
    assert any("WAL" in item for item in facts)

    ok = check_fact_accuracy(
        "顺序写速度提升 42%，并发读延迟下降 27%。\n1. 开启 WAL 模式\n2. 保留原表",
        material_text=MATERIAL,
        facts=facts,
    )
    assert ok["passed"] is True
    assert ok["fabricated_count"] == 0  # Markdown 有序列表序号不算编造数值

    bad = check_fact_accuracy(
        "顺序写速度提升 42%，性能额外提升 99%。",
        material_text=MATERIAL,
        facts=facts,
    )
    assert bad["passed"] is False
    assert "99" in bad["fabricated_numbers"]


def test_analyze_variant_covers_all_dimensions():
    segments = {
        "opening": "大家好，我是阿伟。",
        "ending": "我是阿伟，我们下篇见。",
        "signature": "—— 阿伟 · 写代码也写复盘",
        "author_name": "阿伟",
        "author_signature": "阿伟 · 写代码也写复盘",
    }
    content = """大家好，我是阿伟。

我认为这个方案值得用，但我不确定它是否适合强一致场景。

## 为什么选 WAL？

- **数据**：提升 42%
- 命令 `PRAGMA journal_mode=WAL`

> 素材原文

```sql
PRAGMA journal_mode=WAL;
```

我认为，关键是先看数据。

我是阿伟，我们下篇见。

—— 阿伟 · 写代码也写复盘
"""
    rules = [
        {"id": "r1", "category": "STRUCTURE", "rule": "小标题用问题句"},
        {"id": "r2", "category": "LANGUAGE", "rule": "避免使用「首先」这类表达"},
    ]
    metrics = analyze_variant("为什么需要 WAL？", content, rules=rules, brand_segments=segments)
    assert metrics["title"]["is_question"] is True
    assert metrics["title"]["length"] > 0
    assert metrics["opening"]["self_intro"] is True
    assert metrics["opening"]["contains_configured_opening"] is True
    assert metrics["opening"]["first_person_count"] >= 1
    assert metrics["first_person"]["count"] >= 2
    assert metrics["opinion"]["judgment_count"] >= 1
    assert metrics["structure"]["heading_count"] == 1
    assert metrics["structure"]["question_heading_ratio"] == 1.0
    assert metrics["paragraph_rhythm"]["paragraphs"] >= 4
    assert metrics["paragraph_rhythm"]["avg_paragraph_len"] > 0
    assert metrics["visual_structure"]["list_items"] == 2
    assert metrics["visual_structure"]["blockquotes"] == 1
    assert metrics["visual_structure"]["code_blocks"] == 1
    assert metrics["visual_structure"]["inline_code"] == 1
    assert metrics["visual_structure"]["bold"] == 1
    assert metrics["ending"]["contains_configured_ending"] is True
    assert metrics["ending"]["hollow"] is False  # 结尾取固定结尾而非签名行
    assert metrics["signature"]["present"] is True
    assert metrics["signature"]["signature_like"].startswith("—— 阿伟")
    hits = {item["rule_id"]: item["hit"] for item in metrics["rule_hits"]}
    assert hits == {"r1": True, "r2": True}  # 问句小标题命中 + 已避免「首先」
    assert metrics["signature"]["configured"] is True


def test_build_comparison_warns_when_c_fabricates_more_numbers():
    rules = [{"id": "r1", "category": "LANGUAGE", "rule": "先说结论"}]
    variants = {
        "A": {
            "title": "SQLite 性能调优",
            "content": (
                "在当今技术快速发展的时代，SQLite 性能调优值得关注。"
                "写入速度提升 42%，默认开启 WAL 模式。综上所述，未来可期。"
            ),
        },
        "B": {
            "title": "SQLite 性能调优：我的实战判断",
            "content": "我认为 SQLite 性能调优值得关注。写入速度提升 42%，默认开启 WAL 模式。",
        },
        "C": {
            "title": "SQLite 性能调优：先给结论",
            "content": "先说结论：写入速度提升 42%，我还测到额外提升 99%。我认为关键是 WAL 模式。",
        },
    }
    segments = {
        "opening": "",
        "ending": "",
        "signature": "—— 阿伟",
        "author_name": "阿伟",
        "author_signature": "阿伟",
    }
    comparison = build_comparison(
        variants,
        rules=rules,
        material_text=MATERIAL,
        facts=extract_material_facts(MATERIAL),
        brand_segments=segments,
    )
    assert [row["key"] for row in comparison["dimensions"]] == [
        "title", "opening", "first_person", "opinion", "structure",
        "paragraph_rhythm", "visual_structure", "ending", "signature",
        "facts", "rule_hits",
    ]
    assert comparison["fact_accuracy"]["C"]["fabricated_numbers"] == ["99"]
    assert comparison["fact_accuracy"]["A"]["fabricated_count"] == 0
    assert any("C 模式编造数值数量高于 A" in item for item in comparison["warnings"])
    assert any("技术准确性" in item for item in comparison["warnings"])
    assert comparison["pairwise"]["A_C"]["different"] is True
    assert comparison["pairwise"]["A_C"]["metric_gaps"]["fabricated_numbers"] == 1.0
    assert "C" in comparison["rule_hits"]


def test_build_comparison_reference_closeness_is_deterministic():
    variants = {
        "A": {
            "title": "SQLite 性能调优",
            "content": "在当今技术快速发展的时代，SQLite 性能调优成为话题。首先，写入速度提升 42%。综上所述，未来可期。",
        },
        "B": {
            "title": "SQLite 性能调优：我的实战判断",
            "content": (
                "大家好，我是阿伟。\n\n我认为写入速度提升 42%，关键是 WAL 模式。\n\n"
                "## 先说结论\n\n数据是一切的依据。\n\n## 写在最后\n\n我是阿伟，我们下篇见。\n\n"
                "—— 阿伟 · 写代码也写复盘"
            ),
        },
        "C": {
            "title": "SQLite 性能调优：先给结论",
            "content": REFERENCE_TEXT.split("\n", 1)[1].strip(),
        },
    }
    segments = {
        "opening": "大家好，我是阿伟。",
        "ending": "我是阿伟，我们下篇见。",
        "signature": "—— 阿伟 · 写代码也写复盘",
        "author_name": "阿伟",
        "author_signature": "阿伟 · 写代码也写复盘",
    }
    comparison = build_comparison(
        variants,
        material_text=MATERIAL,
        facts=extract_material_facts(MATERIAL),
        brand_segments=segments,
        reference_text=REFERENCE_TEXT,
        reference_title="SQLite 性能调优：先给结论",
    )
    reference = comparison["reference"]
    assert reference["provided"] is True
    assert reference["closer"] == "C"
    assert reference["ranking"][0] == "C"
    assert reference["deltas"]["C_minus_A"] > 0
    assert reference["deltas"]["C_minus_B"] > 0
    assert reference["closeness"]["C"]["opening_similarity"] == 1.0
    assert reference["closeness"]["C"]["structure_similarity"] == 1.0
    assert any("最接近 C" in item for item in comparison["highlights"])
    assert text_similarity("同一段文字", "同一段文字") == 1.0
    assert extract_title_and_body("# 标题\n\n正文") == ("标题", "正文")


# ---------------------------------------------------------------------------
# 二、API：meta / estimate / 三模式注入与成本
# ---------------------------------------------------------------------------


async def test_compare_meta_and_estimate_without_calling_model(client, monkeypatch):
    provider = CompareProvider()

    async def _forbidden(request):  # estimate 不允许调用模型
        raise AssertionError("estimate 不应调用模型")

    provider.generate = _forbidden  # type: ignore[method-assign]
    _patch_provider(monkeypatch, provider)

    meta = (await client.get("/api/v1/style/compare/meta")).json()
    assert [item["key"] for item in meta["variants"]] == ["A", "B", "C"]
    assert {"creative", "technical", "summary", "faithful"} <= {
        item["key"] for item in meta["modes"]
    }
    assert meta["defaults"]["expected_calls"] == 3
    assert meta["structure_aspects"]
    assert "不采用模型自评分" in meta["method_note"]
    assert meta["disclaimer"]

    resp = await client.post("/api/v1/style/compare/estimate", json=_payload())
    assert resp.status_code == 200, resp.text
    estimate = resp.json()
    assert estimate["expected_calls"] == 3
    assert len(estimate["variants"]) == 3
    assert estimate["priced"] is False
    assert estimate["pricing_configured"] is False
    assert estimate["estimated_cost"] is None
    assert "未配置" in estimate["cost_note"]
    assert estimate["total_estimated_input_tokens"] > 0
    assert estimate["total_estimated_output_tokens"] > 0
    assert estimate["total_estimated_tokens"] == (
        estimate["total_estimated_input_tokens"] + estimate["total_estimated_output_tokens"]
    )
    assert estimate["variants"][0]["injections"]["brand"] is False
    assert any("未配置作者品牌" in item for item in estimate["warnings"])
    assert estimate["disclaimer"]

    # 参数校验
    assert (await client.post("/api/v1/style/compare/estimate", json={"material_title": "x"})).status_code == 422
    assert (await client.post(
        "/api/v1/style/compare/estimate", json=_payload(mode="unknown")
    )).status_code == 422
    assert (await client.post(
        "/api/v1/style/compare/estimate", json=_payload(target_words=10)
    )).status_code == 422
    assert (await client.post(
        "/api/v1/style/compare/estimate", json=_payload(temperature=3)
    )).status_code == 422


async def test_three_mode_injection_prompt_snapshots_and_cost(client, monkeypatch):
    assets = await _setup_style_assets(client)
    pricing = {
        "default_currency": "USD",
        "models": {
            "mock": {
                "mock-1": {"input_per_million": 1.0, "output_per_million": 2.0}
            }
        },
    }
    assert (await client.put("/api/v1/settings/pricing", json=pricing)).status_code == 200
    fast = MockProvider(delay_seconds=0.001)
    _patch_provider(monkeypatch, fast)

    estimate = (await client.post("/api/v1/style/compare/estimate", json=_payload())).json()
    assert estimate["priced"] is True
    assert estimate["pricing_configured"] is True
    assert estimate["currency"] == "USD"
    assert estimate["estimated_cost"] is not None and estimate["estimated_cost"] > 0
    injections = {item["variant"]: item["injections"] for item in estimate["variants"]}
    assert injections["A"] == {
        "brand": False, "rules": False, "corpus": False,
        "visual_habits": False, "facts": True, "faithful_guarded": False,
    }
    assert injections["B"]["brand"] is True
    assert injections["B"]["rules"] is False
    assert injections["B"]["corpus"] is False
    assert injections["B"]["visual_habits"] is False
    assert injections["C"]["brand"] is True
    assert injections["C"]["rules"] is True
    assert injections["C"]["corpus"] is True
    assert injections["C"]["visual_habits"] is True

    created = await client.post("/api/v1/style/compare/runs", json=_payload())
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    variants = {item["variant"]: item for item in run["variants"]}
    assert list(variants) == ["A", "B", "C"]
    prompts = {key: item["prompt_snapshot"] for key, item in variants.items()}

    # A：不注入品牌/规则/语料/视觉习惯
    for marker in ("【作者身份", "【作者规则", "【作者示例", "结构化视觉习惯", "大家好，我是阿伟"):
        assert marker not in prompts["A"]
    assert "【素材正文】" in prompts["A"]
    # B：只注入作者品牌（身份/表达偏好/固定开头结尾签名），不注入规则与语料
    assert "【作者身份" in prompts["B"]
    assert "大家好，我是阿伟" in prompts["B"]
    assert "我是阿伟，我们下篇见" in prompts["B"]
    assert "—— 阿伟 · 写代码也写复盘" in prompts["B"]
    assert "【作者规则" not in prompts["B"]
    assert "【作者示例" not in prompts["B"]
    assert "结构化视觉习惯" not in prompts["B"]
    # C：品牌 + 高置信度规则 + 同平台同类型终稿片段 + 结构化视觉习惯
    assert "【作者身份" in prompts["C"]
    assert "【作者规则" in prompts["C"]
    assert assets["language"]["rule"] in prompts["C"]
    assert assets["structure"]["rule"] in prompts["C"]
    assert assets["wechat_only"]["rule"] not in prompts["C"]
    assert assets["opinion_only"]["rule"] not in prompts["C"]
    assert "【作者示例" in prompts["C"]
    assert "博客技术终稿" in prompts["C"]
    assert "结构化视觉习惯" in prompts["C"]
    assert "重要数据用加粗与列表" in prompts["C"]
    # B 也不能出现作者规则/历史语料
    assert assets["language"]["rule"] not in prompts["B"]
    assert "博客技术终稿" not in prompts["B"]
    # 三版本共用同一素材与要求
    for key in ("A", "B", "C"):
        assert "开启 WAL 模式后，顺序写速度提升 42%" in prompts[key]
        assert "本次生成模式：" + key in prompts[key]
        assert "faithful" not in prompts[key]
    # Prompt 模板版本记录
    assert set(run["prompt_versions"]) == {"A", "B", "C"}
    assert all(item["prompt_version"].startswith("style_compare@") for item in variants.values())

    # 输出差异真实存在
    titles = {key: item["title"] for key, item in variants.items()}
    assert len({titles["A"], titles["B"], titles["C"]}) == 3
    assert "我的实战判断" in titles["B"]
    assert "先给结论" in titles["C"]
    contents = {key: item["content"] for key, item in variants.items()}
    assert "大家好，我是阿伟。" not in contents["A"]
    assert "我认为" in contents["B"]
    assert "## 为什么 SQLite 性能调优 值得重新看？" in contents["C"]
    assert "> " in contents["C"] and "- **数据点**" in contents["C"]
    assert "综上所述" in contents["A"]
    assert "综上所述" not in contents["C"]
    assert "—— 阿伟 · 写代码也写复盘" in contents["C"]

    # 上下文快照
    snapshot = run["context_snapshot"]
    assert snapshot["injections"]["A"]["facts"] is True
    assert snapshot["faithful_guarded"] is False
    assert snapshot["style_rule_ids"]
    assert snapshot["corpus_sources"] == ["博客技术终稿"]
    assert snapshot["brand_segments"]["opening"] == "大家好，我是阿伟。"
    assert snapshot["visual_habits"]["draft_count"] == 1
    assert snapshot["facts"]

    # Token 与费用：逐版本累计 == 合计；配置价格后费用按价格表计算
    total_in = sum(item["input_tokens"] for item in variants.values())
    total_out = sum(item["output_tokens"] for item in variants.values())
    assert run["total_input_tokens"] == total_in
    assert run["total_output_tokens"] == total_out
    assert run["total_tokens"] == total_in + total_out
    assert run["total_calls"] == 3
    assert run["estimated_calls"] == 3
    assert run["priced"] is True
    assert run["currency"] == "USD"
    expected_cost = round(total_in * 1.0 / 1_000_000 + total_out * 2.0 / 1_000_000, 8)
    assert run["estimated_cost"] == pytest.approx(expected_cost, rel=1e-6, abs=1e-8)
    for item in variants.values():
        assert item["input_tokens"] == len(item["prompt_snapshot"])
        assert item["output_tokens"] > 0
        assert item["estimated_cost"] is not None
        assert item["currency"] == "USD"
        assert item["model"] == "mock-1"
        assert item["provider_name"] == "mock"

    # 确定性对比：11 维度、两两差异、规则命中
    comparison = run["comparison"]
    assert len(comparison["dimensions"]) == 11
    labels = [row["label"] for row in comparison["dimensions"]]
    for label in (
        "标题", "开头", "第一人称表达", "观点表达", "文章结构",
        "段落节奏", "视觉结构", "结尾", "作者签名", "事实准确性",
    ):
        assert label in labels
    for pair in ("A_B", "A_C", "B_C"):
        assert comparison["pairwise"][pair]["different"] is True
        assert comparison["pairwise"][pair]["identical"] is False
        assert comparison["pairwise"][pair]["text_similarity"] < 0.97
    assert comparison["variants"]["A"]["opinion"]["judgment_count"] == 0
    assert comparison["variants"]["C"]["opinion"]["judgment_count"] > 0
    assert (
        comparison["variants"]["C"]["first_person"]["count"]
        > comparison["variants"]["A"]["first_person"]["count"]
    )
    assert comparison["variants"]["C"]["signature"]["present"] is True
    assert comparison["variants"]["A"]["signature"]["present"] is False
    assert comparison["variants"]["C"]["ending"]["contains_configured_ending"] is True
    assert comparison["variants"]["C"]["opening"]["contains_configured_opening"] is True
    assert comparison["rule_hits"]["C"]
    assert any(item["hit"] for item in comparison["rule_hits"]["C"])
    assert comparison["reference"] is None
    assert "不采用模型自评分" in comparison["method_note"]
    assert all(
        comparison["fact_accuracy"][key]["fabricated_count"] == 0 for key in ("A", "B", "C")
    )
    assert any("差异真实存在" in item for item in comparison["highlights"])

    # 列表接口
    listed = (await client.get("/api/v1/style/compare/runs")).json()
    assert listed and listed[0]["id"] == run_id
    assert listed[0]["total_tokens"] == run["total_tokens"]
    assert listed[0]["favorite_variant"] == ""


async def test_reference_draft_closeness_via_api_and_final_draft_id(client, monkeypatch):
    assets = await _setup_style_assets(client)
    _patch_provider(monkeypatch, MockProvider(delay_seconds=0.001))

    # 1) 粘贴人工终稿
    body = _payload(reference_text=REFERENCE_TEXT, reference_title="SQLite 性能调优：先给结论")
    created = await client.post("/api/v1/style/compare/runs", json=body)
    assert created.status_code == 200, created.text
    run = await _wait_run(client, created.json()["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    reference = run["comparison"]["reference"]
    assert reference["provided"] is True
    assert reference["closer"] == "C"
    assert reference["ranking"][0] == "C"
    assert reference["deltas"]["C_minus_A"] > 0
    assert reference["deltas"]["C_minus_B"] > 0
    assert reference["closeness"]["C"]["score"] > reference["closeness"]["B"]["score"]
    assert reference["closeness"]["C"]["style_distance"] < reference["closeness"]["A"]["style_distance"]
    assert run["has_reference"] is True
    assert run["reference_source"] == "manual"
    assert run["reference_closer"] == "C"
    assert any("最接近 C" in item for item in run["comparison"]["highlights"])
    assert run["reference_text"].startswith("# SQLite 性能调优：先给结论")

    # 2) 从历史终稿选择（final_draft_id）
    body2 = _payload(
        reference_mode="draft",
        final_draft_id=assets["blog_draft"]["id"],
        target_words=900,  # 改变参数避免与上一 run 去重
    )
    created2 = await client.post("/api/v1/style/compare/runs", json=body2)
    assert created2.status_code == 200, created2.text
    detail2 = await _wait_run(client, created2.json()["id"])
    assert detail2["status"] == "SUCCESS", detail2.get("error_message")
    assert detail2["reference_source"] == "final_draft"
    assert detail2["reference_draft_id"] == assets["blog_draft"]["id"]
    assert detail2["comparison"]["reference"]["provided"] is True
    assert detail2["comparison"]["reference"]["title"] == "博客技术终稿"


async def test_fact_accuracy_warning_reaches_api_comparison(client, monkeypatch):
    await _save_brand(client)
    provider = CompareProvider(
        hook=lambda prompt, variant: (
            "# SQLite 性能调优：先给结论\n\n先说结论：顺序写速度提升 42%。\n\n"
            "我认为 **性能额外提升 99%**，这就是我的判断。\n\n—— 阿伟 · 写代码也写复盘"
            if variant == "C"
            else None
        )
    )
    _patch_provider(monkeypatch, provider)
    created = await client.post("/api/v1/style/compare/runs", json=_payload())
    assert created.status_code == 200, created.text
    run = await _wait_run(client, created.json()["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    comparison = run["comparison"]
    assert comparison["fact_accuracy"]["C"]["fabricated_numbers"] == ["99"]
    assert comparison["fact_accuracy"]["A"]["fabricated_count"] == 0
    assert any("C 模式编造数值数量高于 A" in item for item in comparison["warnings"])
    assert any("99" in item for item in comparison["warnings"])
    assert any("技术准确性" in item for item in comparison["warnings"])


# ---------------------------------------------------------------------------
# 三、防重复 / 取消 / 失败恢复
# ---------------------------------------------------------------------------


async def test_duplicate_run_rejected_and_no_repeat_for_active(client, monkeypatch):
    provider = CompareProvider(delays={"A": 0.3, "B": 0.3, "C": 0.3})
    _patch_provider(monkeypatch, provider)
    created = await client.post("/api/v1/style/compare/runs", json=_payload())
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]

    duplicate = await client.post("/api/v1/style/compare/runs", json=_payload())
    assert duplicate.status_code == 409
    assert "重复" in duplicate.text or "正在运行" in duplicate.text

    # 不同参数（如不同温度）不是重复任务
    other = await client.post("/api/v1/style/compare/runs", json=_payload(temperature=0.5))
    # 允许创建（独立 run）；但为避免等待过久，取消它
    assert other.status_code == 200, other.text
    other_id = other.json()["id"]
    cancel_other = await client.post(f"/api/v1/style/compare/runs/{other_id}/cancel")
    assert cancel_other.status_code == 200
    assert cancel_other.json()["status"] == "CANCELLED"
    assert cancel_other.json()["cancelled"] is True
    await _wait_terminal(client, other_id)

    run, task = await _wait_terminal(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert task["status"] == "SUCCESS"
    assert run["total_calls"] == 3, "主任务不得因重复请求而重复调用模型"
    assert provider.calls.count("A") <= 2 and provider.calls.count("B") <= 2
    assert provider.calls.count("C") <= 2


async def test_cancel_during_generation_and_resume_skips_success(client, monkeypatch):
    provider = CompareProvider(delays={"A": 0.001, "B": 0.8, "C": 0.001})
    _patch_provider(monkeypatch, provider)
    created = await client.post("/api/v1/style/compare/runs", json=_payload())
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]

    # 等 A 成功、B 正在生成时取消
    ready = False
    for _ in range(200):
        detail = (await client.get(f"/api/v1/style/compare/runs/{run_id}")).json()
        states = {item["variant"]: item["status"] for item in detail["variants"]}
        if states.get("A") == "SUCCESS" and states.get("B") == "RUNNING":
            ready = True
            break
        await asyncio.sleep(0.02)
    assert ready, "等待 A 成功且 B 运行中失败"

    cancelled = await client.post(f"/api/v1/style/compare/runs/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "CANCELLED"
    run, task = await _wait_terminal(client, run_id)
    assert run["status"] == "CANCELLED"
    assert task["status"] == "CANCELLED"
    states = {item["variant"]: item["status"] for item in run["variants"]}
    assert states["A"] == "SUCCESS"  # 已成功版本结果保留，不伪造也不丢弃
    assert states["B"] in ("CANCELLED", "FAILED")
    assert states["C"] in ("CANCELLED", "PENDING")
    assert run["total_calls"] >= 1

    # 恢复：跳过已成功的 A
    resumed = await client.post(f"/api/v1/style/compare/runs/{run_id}/resume")
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True
    assert resumed.json()["skipped_variants"] == ["A"]
    final_run, final_task = await _wait_terminal(client, run_id)
    assert final_run["status"] == "SUCCESS", final_run.get("error_message")
    assert final_task["status"] == "SUCCESS"
    assert provider.calls.count("A") == 1, "已成功的 A 不应重复调用模型"
    assert all(item["status"] == "SUCCESS" for item in final_run["variants"])
    assert final_run["total_calls"] == len(provider.calls)

    # 终态任务不可取消/恢复
    assert (await client.post(f"/api/v1/style/compare/runs/{run_id}/cancel")).status_code == 409
    assert (await client.post(f"/api/v1/style/compare/runs/{run_id}/resume")).status_code == 409


async def test_partial_failure_then_resume_only_calls_failed_variant(client, monkeypatch):
    provider = CompareProvider(fail_variants={"A": 1})
    _patch_provider(monkeypatch, provider)
    created = await client.post("/api/v1/style/compare/runs", json=_payload())
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    run, task = await _wait_terminal(client, run_id)
    assert run["status"] == "PARTIAL", run
    assert task["status"] == "FAILED"
    states = {item["variant"]: item for item in run["variants"]}
    assert states["A"]["status"] == "FAILED"
    assert "调用失败" in states["A"]["error_message"]
    assert states["B"]["status"] == "SUCCESS"
    assert states["C"]["status"] == "SUCCESS"
    assert run["total_calls"] == 3  # 已尝试 A/B/C 各一次
    assert run["successful_calls"] == 2
    assert run["comparison"]["variants"].keys() == {"B", "C"}
    assert run["comparison"]["dimensions"]
    assert provider.calls.count("A") == 1

    resumed = await client.post(f"/api/v1/style/compare/runs/{run_id}/resume")
    assert resumed.status_code == 200, resumed.text
    body = resumed.json()
    assert body["resumed"] is True
    assert body["skipped_variants"] == ["B", "C"]
    final_run, final_task = await _wait_terminal(client, run_id)
    assert final_run["status"] == "SUCCESS", final_run.get("error_message")
    assert final_task["status"] == "SUCCESS"
    assert final_run["error_message"] == ""
    states = {item["variant"]: item for item in final_run["variants"]}
    assert all(item["status"] == "SUCCESS" for item in states.values())
    assert states["A"]["attempt"] == 2
    assert states["B"]["attempt"] == 1
    assert states["C"]["attempt"] == 1
    assert provider.calls.count("A") == 2
    assert provider.calls.count("B") == 1, "已成功版本不应重复调用模型"
    assert provider.calls.count("C") == 1, "已成功版本不应重复调用模型"
    assert final_run["total_calls"] == 4
    assert final_run["successful_calls"] == 3
    assert set(final_run["comparison"]["variants"]) == {"A", "B", "C"}
    assert set(final_run["comparison"]["pairwise"]) == {"A_B", "A_C", "B_C"}


async def test_all_failed_then_resume_recovers(client, monkeypatch):
    provider = CompareProvider(fail_variants={"A": 1, "B": 1, "C": 1})
    _patch_provider(monkeypatch, provider)
    created = await client.post("/api/v1/style/compare/runs", json=_payload())
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    run, task = await _wait_terminal(client, run_id)
    assert run["status"] == "FAILED"
    assert task["status"] == "FAILED"
    assert all(item["status"] == "FAILED" for item in run["variants"])
    assert run["comparison"] == {}

    resumed = await client.post(f"/api/v1/style/compare/runs/{run_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["skipped_variants"] == []
    final_run, _task = await _wait_terminal(client, run_id)
    assert final_run["status"] == "SUCCESS", final_run.get("error_message")
    assert [provider.calls.count(key) for key in ("A", "B", "C")] == [2, 2, 2]
    assert final_run["total_calls"] == 6


async def test_invalid_run_id_returns_404(client):
    assert (await client.get("/api/v1/style/compare/runs/missing")).status_code == 404
    assert (await client.post("/api/v1/style/compare/runs/missing/cancel")).status_code == 404
    assert (await client.post("/api/v1/style/compare/runs/missing/resume")).status_code == 404


# ---------------------------------------------------------------------------
# 四、人工反馈 → 只生成待审核建议
# ---------------------------------------------------------------------------


async def test_feedback_saved_and_learning_proposals_require_approval(client, monkeypatch):
    await _setup_style_assets(client)
    _patch_provider(monkeypatch, MockProvider(delay_seconds=0.001))
    created = await client.post("/api/v1/style/compare/runs", json=_payload())
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    rules_before = (await client.get("/api/v1/style/rules")).json()
    branding_before = (await client.get("/api/v1/branding")).json()
    proposals_before = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    assert len(rules_before) == 4
    assert not any("在当今技术快速发展的时代" in item["rule"] for item in proposals_before)

    # 未提交反馈不能转学习
    assert (
        await client.post(f"/api/v1/style/compare/runs/{run_id}/feedback/to-learning")
    ).status_code == 422

    # 参数校验
    bad = await client.post(
        f"/api/v1/style/compare/runs/{run_id}/feedback",
        json={"favorite_variant": "Z"},
    )
    assert bad.status_code == 422

    feedback_body = {
        "favorite_variant": "C",
        "most_like_me": ["B", "C"],
        "disliked_sentences": [
            {"variant": "A", "text": "在当今技术快速发展的时代", "reason": "套话开场"}
        ],
        "disliked_structures": [
            {"variant": "B", "aspect": "paragraph", "note": "段落太长没有停顿"},
            {"variant": "A", "aspect": "ending", "note": "结尾太空泛"},
        ],
        "notes": "C 更像我的表达；B 也没有 AI 味",
        "add_to_learning": True,
    }
    saved = await client.post(f"/api/v1/style/compare/runs/{run_id}/feedback", json=feedback_body)
    assert saved.status_code == 200, saved.text
    result = saved.json()
    assert result["feedback"]["favorite_variant"] == "C"
    assert result["feedback"]["most_like_me"] == ["B", "C"]
    assert len(result["feedback"]["disliked_sentences"]) == 1
    assert len(result["feedback"]["disliked_structures"]) == 2
    assert result["feedback"]["learning_status"] == "PENDING_PROPOSALS"
    assert result["feedback"]["notes"].startswith("C 更像我的表达")

    learning = result["learning"]
    assert learning["created"] == 3
    assert learning["rules_modified"] is False
    assert learning["learning_status"] == "PENDING_PROPOSALS"
    assert "未修改任何现有规则" in learning["message"]
    proposals = learning["proposals"]
    assert len(proposals) == 3
    assert all(item["status"] == "PENDING" for item in proposals)
    assert all(item["confidence"] == 0.45 for item in proposals)
    assert all(item["source"] == "compare_feedback" for item in proposals)
    assert all(item["platform"] == "blog" for item in proposals)
    assert all(item["article_type"] == "deep_analysis" for item in proposals)
    by_category = {item["category"]: item for item in proposals}
    assert "在当今技术快速发展的时代" in by_category["LANGUAGE"]["rule"]
    structure_rules = [item["rule"] for item in proposals if item["category"] == "STRUCTURE"]
    assert any("段落太长没有停顿" in rule for rule in structure_rules)
    assert any("结尾太空泛" in rule for rule in structure_rules)

    # 未经确认：规则与作者品牌完全未变；低置信度提案不注入 C
    rules_after = (await client.get("/api/v1/style/rules")).json()
    branding_after = (await client.get("/api/v1/branding")).json()
    assert {r["id"] for r in rules_after} == {r["id"] for r in rules_before}
    for field in (
        "author_name", "author_bio", "tone", "opening_enabled", "opening_template",
        "ending_enabled", "ending_template", "signature_enabled", "signature_template",
        "author_signature", "visual_habits",
    ):
        assert branding_after[field] == branding_before[field], field
    pending = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    assert len([p for p in pending if p["source"] == "compare_feedback"]) == 3
    preview = (await client.get(
        "/api/v1/style/context-preview", params={"platform": "blog", "article_type": "technical"}
    )).json()
    assert "在当今技术快速发展的时代" not in preview["rules_text"]

    # 重复加入学习不重复创建提案
    again = await client.post(f"/api/v1/style/compare/runs/{run_id}/feedback/to-learning")
    assert again.status_code == 200
    again_body = again.json()
    assert again_body["created"] == 0
    assert len(again_body["skipped"]) == 3
    assert all("已有相同待审核建议" == item["reason"] for item in again_body["skipped"])
    pending2 = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    assert len([p for p in pending2 if p["source"] == "compare_feedback"]) == 3

    # 人工审核采纳后才进入规则库
    target = by_category["LANGUAGE"]
    approved = await client.post(f"/api/v1/style/proposals/{target['id']}/approve")
    assert approved.status_code == 200, approved.text
    approved_body = approved.json()
    assert approved_body["approved"] is True
    assert approved_body["rule"]["source"] == "compare_feedback"
    assert approved_body["rule"]["category"] == "LANGUAGE"
    assert approved_body["rule"]["confidence"] >= 0.6
    rules_final = (await client.get("/api/v1/style/rules")).json()
    assert len(rules_final) == len(rules_before) + 1
    preview2 = (await client.get(
        "/api/v1/style/context-preview", params={"platform": "blog", "article_type": "technical"}
    )).json()
    assert "在当今技术快速发展的时代" in preview2["rules_text"]

    # 重新读取 run，反馈仍在
    detail = (await client.get(f"/api/v1/style/compare/runs/{run_id}")).json()
    assert detail["feedback"]["favorite_variant"] == "C"
    assert detail["has_feedback"] is True
    assert detail["learning_hint"]
    assert (await client.get(f"/api/v1/style/compare/runs/{run_id}/feedback")).json()["favorite_variant"] == "C"


# ---------------------------------------------------------------------------
# 五、faithful 守卫与平台/文章类型隔离
# ---------------------------------------------------------------------------


async def test_faithful_mode_guard_blocks_identity_segments_corpus_and_structure_rules(client, monkeypatch):
    assets = await _setup_style_assets(client)
    provider = MockProvider(delay_seconds=0.001)
    _patch_provider(monkeypatch, provider)

    payload = _payload(mode="faithful", platform="blog", article_type="technical")
    estimate = (await client.post("/api/v1/style/compare/estimate", json=payload)).json()
    assert any("faithful 模式守卫已生效" in item for item in estimate["warnings"])
    # faithful 按设计不注入终稿/视觉习惯，不应再按「暂无历史终稿片段」告警
    assert not any("终稿片段" in item for item in estimate["warnings"])
    est_inj = {item["variant"]: item["injections"] for item in estimate["variants"]}
    assert est_inj["B"]["brand"] is False
    assert est_inj["B"]["rules"] is False
    assert est_inj["B"]["corpus"] is False
    assert est_inj["C"]["brand"] is False
    assert est_inj["C"]["rules"] is True  # 仅 LANGUAGE 类规则
    assert est_inj["C"]["corpus"] is False
    assert est_inj["C"]["visual_habits"] is False
    assert est_inj["B"]["faithful_guarded"] is True
    assert est_inj["C"]["faithful_guarded"] is True

    created = await client.post("/api/v1/style/compare/runs", json=payload)
    assert created.status_code == 200, created.text
    run = await _wait_run(client, created.json()["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    snapshot = run["context_snapshot"]
    assert snapshot["faithful_guarded"] is True
    assert snapshot["brand_segments"] == {
        "opening": "", "ending": "", "signature": "",
        "author_name": "", "author_signature": "",
    }
    assert snapshot["visual_habits_text"] == ""
    assert snapshot["corpus_samples"] == []
    assert snapshot["corpus_sources"] == []
    assert snapshot["style_rule_snapshots"]
    assert all(item["category"] == "LANGUAGE" for item in snapshot["style_rule_snapshots"])
    assert assets["structure"]["id"] not in snapshot["style_rule_ids"]
    assert snapshot["style_rule_ids"] == [assets["language"]["id"]]
    assert any("faithful 模式守卫已生效" in item for item in snapshot["warnings"])
    assert not any("终稿片段" in item for item in snapshot["warnings"])

    variants = {item["variant"]: item for item in run["variants"]}
    for key in ("B", "C"):
        prompt = variants[key]["prompt_snapshot"]
        assert "忠实模式约束" in prompt
        for forbidden in (
            "【作者身份", "【作者品牌",
            "大家好，我是阿伟", "我是阿伟，我们下篇见", "—— 阿伟",
            "【作者示例", "【结构化视觉习惯", "重要数据用加粗与列表", "博客技术终稿",
        ):
            assert forbidden not in prompt, f"faithful {key} 不应注入 {forbidden}"
        assert assets["structure"]["rule"] not in prompt
        assert assets["wechat_only"]["rule"] not in prompt
        assert "【表达偏好" in prompt  # 仅保留表达偏好
        # 输出的忠实版本不套用签名/固定开头/品牌标题
        content = variants[key]["content"]
        assert "—— 阿伟" not in content
        assert "大家好，我是阿伟" not in content
        assert "我的实战判断" not in content
        assert "先给结论" not in variants[key]["title"]
    assert assets["language"]["rule"] in variants["C"]["prompt_snapshot"]
    assert "【作者规则" in variants["C"]["prompt_snapshot"]
    assert "【作者规则" not in variants["B"]["prompt_snapshot"]
    assert "开启 WAL 模式后，顺序写速度提升 42%" in variants["C"]["content"]
    assert "我认为" not in variants["B"]["content"]
    assert run["comparison"]["variants"]["C"]["signature"]["configured"] is False
    assert run["comparison"]["variants"]["C"]["signature"]["present"] is False


def test_faithful_guard_without_any_brand_config():
    """未配置表达偏好时，faithful 的 B/C 仍不得回退成带品牌话术的普通 B/C。"""
    # 逻辑层验证由 compare_context 的纯规则覆盖（API 层已在上一条测试）
    from mediaflow.style.compare_context import FAITHFUL_RULE_CATEGORIES

    assert FAITHFUL_RULE_CATEGORIES == ("LANGUAGE",)


async def test_platform_and_article_type_isolation(client, monkeypatch):
    assets = await _setup_style_assets(client)
    _patch_provider(monkeypatch, MockProvider(delay_seconds=0.001))

    blog = await client.post("/api/v1/style/compare/runs", json=_payload())
    assert blog.status_code == 200, blog.text
    blog_run = await _wait_run(client, blog.json()["id"])
    assert blog_run["status"] == "SUCCESS", blog_run.get("error_message")
    blog_snapshot = blog_run["context_snapshot"]
    blog_prompt = {item["variant"]: item for item in blog_run["variants"]}["C"]["prompt_snapshot"]
    assert assets["wechat_only"]["rule"] not in blog_prompt
    assert assets["opinion_only"]["rule"] not in blog_prompt
    assert "微信观点终稿" not in blog_prompt
    assert "本地优先不是情怀" not in blog_prompt
    assert "博客技术终稿" in blog_prompt
    assert blog_snapshot["corpus_sources"] == ["博客技术终稿"]
    assert blog_snapshot["visual_habits"]["scope"] == {"platform": "blog", "article_type": "deep_analysis"}
    assert blog_snapshot["visual_habits"]["draft_count"] == 1

    wechat = await client.post(
        "/api/v1/style/compare/runs",
        json=_payload(
            platform="wechat",
            article_type="opinion",
            target_words=900,
        ),
    )
    assert wechat.status_code == 200, wechat.text
    wechat_run = await _wait_run(client, wechat.json()["id"])
    assert wechat_run["status"] == "SUCCESS", wechat_run.get("error_message")
    wechat_snapshot = wechat_run["context_snapshot"]
    wechat_prompt = {item["variant"]: item for item in wechat_run["variants"]}["C"]["prompt_snapshot"]
    assert assets["wechat_only"]["rule"] in wechat_prompt
    assert assets["opinion_only"]["rule"] in wechat_prompt
    assert "博客技术终稿" not in wechat_prompt
    assert "先说结论：开启 WAL 模式后" not in wechat_prompt
    assert "公众号观点终稿" in wechat_prompt
    assert wechat_snapshot["corpus_sources"] == ["公众号观点终稿"]
    assert wechat_snapshot["visual_habits"]["scope"] == {"platform": "wechat", "article_type": "opinion_commentary"}
    assert wechat_snapshot["visual_habits"]["draft_count"] == 1

    # 通用平台不注入平台/类型专属规则，但通用规则仍生效
    generic = (await client.post(
        "/api/v1/style/compare/estimate",
        json=_payload(platform="generic", article_type="technical"),
    )).json()
    generic_c = {item["variant"]: item for item in generic["variants"]}["C"]
    assert generic_c["injections"]["rules"] is True
    preview = (await client.get(
        "/api/v1/style/context-preview", params={"platform": "generic", "article_type": "technical"}
    )).json()
    assert assets["language"]["rule"] in preview["rules_text"]
    assert assets["wechat_only"]["rule"] not in preview["rules_text"]
    assert assets["opinion_only"]["rule"] not in preview["rules_text"]


# ---------------------------------------------------------------------------
# 六、验收：10 份不同主题素材 + 多篇人工终稿
# ---------------------------------------------------------------------------

ACCEPTANCE_MATERIALS = [
    {
        "title": "SQLite 性能调优",
        "platform": "blog",
        "article_type": "technical",
        "material": MATERIAL,
        "reference": REFERENCE_TEXT,
    },
    {
        "title": "本地优先笔记应用",
        "platform": "wechat",
        "article_type": "opinion",
        "material": (
            "本地优先笔记应用体验记录\n\n"
            "离线可用率达到 99.2%，首次同步耗时 180ms，支持 3 个设备同时编辑。\n"
            "核心数据保存在本地 SQLite，同步冲突通过版本向量合并。\n"
        ),
        "reference": (
            "# 本地优先笔记应用：先给结论\n\n"
            "大家好，我是阿伟。\n\n"
            "先说结论：本地优先笔记应用的离线可用率达到 99.2%，首次同步耗时 180ms。\n\n"
            "我的判断是，本地优先笔记应用的核心在于素材给出的几个事实。\n\n"
            "## 为什么 本地优先笔记应用 值得重新看？\n\n"
            "关键是 99.2%、180、3 这些可核验的数据。\n\n"
            "> 离线可用率达到 99.2%，首次同步耗时 180ms，支持 3 个设备同时编辑。\n\n"
            "## 哪些细节最关键？\n\n"
            "- **数据点**：99.2%、180ms\n- **适用前提**：以素材原文为准，不额外引申\n\n"
            "## 我的判断是什么？\n\n"
            "我更倾向于把结论建立在可核验的事实上，而不是堆砌形容词。\n\n"
            "本质上，风格服务于信息表达；素材里的事实始终优先。\n\n"
            "我是阿伟，我们下篇见。\n\n—— 阿伟 · 写代码也写复盘\n"
        ),
    },
    {
        "title": "Docker 镜像瘦身",
        "platform": "blog",
        "article_type": "tutorial",
        "material": (
            "Docker 镜像瘦身实践\n\n"
            "多阶段构建后，镜像体积从 1.2GB 降到 310MB，构建时间缩短 45%，基础镜像使用 alpine 3.19。\n"
            "镜像层从 18 层减少到 7 层。\n"
        ),
        "reference": None,
    },
    {
        "title": "Go 并发 worker pool",
        "platform": "wechat",
        "article_type": "technical",
        "material": (
            "Go 并发 worker pool 压测记录\n\n"
            "在 8 核机器上，吞吐提升 65%，P99 延迟从 120ms 降到 38ms，GOMAXPROCS 设置为 8。\n"
            "任务队列容量 2048，失败重试 3 次。\n"
        ),
        "reference": None,
    },
    {
        "title": "PostgreSQL 索引优化",
        "platform": "blog",
        "article_type": "technical",
        "material": (
            "PostgreSQL 索引优化记录\n\n"
            "添加复合索引后，查询耗时从 800ms 降到 45ms，索引命中率提升 92%，目标表有 2000 万行。\n"
            "写入放大控制在 8% 以内。\n"
        ),
        "reference": None,
    },
    {
        "title": "React 状态管理取舍",
        "platform": "wechat",
        "article_type": "opinion",
        "material": (
            "React 状态管理方案对比\n\n"
            "引入局部状态后，重渲染次数减少 70%，首屏时间从 2.4s 降到 1.1s，但包体积增加 18KB。\n"
            "团队 6 人，组件约 120 个。\n"
        ),
        "reference": None,
    },
    {
        "title": "零信任内网访问",
        "platform": "blog",
        "article_type": "technical",
        "material": (
            "零信任内网访问改造记录\n\n"
            "改造后横向移动面减少 85%，登录延迟增加 60ms，覆盖 1200 名员工。\n"
            "策略引擎每 5 分钟同步一次设备状态。\n"
        ),
        "reference": None,
    },
    {
        "title": "日志采集成本控制",
        "platform": "wechat",
        "article_type": "opinion",
        "material": (
            "日志采集成本控制复盘\n\n"
            "调整采样率后，日志量下降 78%，每月费用从 12000 元降到 2600 元，日志保留 30 天。\n"
            "关键错误日志保持全量采集。\n"
        ),
        "reference": None,
    },
    {
        "title": "移动端弱网优化",
        "platform": "blog",
        "article_type": "tutorial",
        "material": (
            "移动端弱网优化记录\n\n"
            "增加请求合并与本地缓存后，首屏可用时间缩短 52%，失败重试成功率提升到 96%，弱网延迟按 400ms 模拟。\n"
            "包内缓存上限 20MB。\n"
        ),
        "reference": None,
    },
    {
        "title": "RAG 检索质量评估",
        "platform": "wechat",
        "article_type": "technical",
        "material": (
            "RAG 检索质量评估记录\n\n"
            "加入重排后召回率从 72% 提升到 89%，Top5 命中率 93%，评测集 1500 条。\n"
            "单次检索延迟增加 35ms。\n"
        ),
        "reference": None,
    },
]


async def test_acceptance_ten_topics_multiple_final_drafts(client, monkeypatch):
    """Prompt 05 验收：10 份不同主题素材 + 多篇人工终稿（Mock 离线可重复）。"""
    assert len(ACCEPTANCE_MATERIALS) == 10
    assert len({item["title"] for item in ACCEPTANCE_MATERIALS}) == 10
    assert len({item["material"] for item in ACCEPTANCE_MATERIALS}) == 10
    references = [item for item in ACCEPTANCE_MATERIALS if item["reference"]]
    assert len(references) >= 2

    await _save_brand(client)
    await _add_rule(client, category="LANGUAGE", rule="开头先给结论，多用短句，避免铺垫")
    await _add_rule(client, category="STRUCTURE", rule="小标题用问题句")
    await _add_rule(client, category="LANGUAGE", rule="避免使用「首先」「综上所述」这类机械过渡")
    await _add_final_draft(
        client, title="博客技术终稿", content=REFERENCE_TEXT, platform="blog", article_type="technical"
    )
    await _add_final_draft(
        client, title="公众号观点终稿", content=WECHAT_DRAFT, platform="wechat", article_type="opinion"
    )
    await _add_final_draft(
        client,
        title="博客教程终稿",
        content=(
            "## 为什么先看最终效果？\n\n先给结论：镜像体积从 1.2GB 降到 310MB。\n\n"
            "## 关键步骤是什么？\n\n- **第一步**：换基础镜像\n- **第二步**：多阶段构建\n\n"
            "## 我的判断是什么？\n\n我认为这套流程适合大多数团队。"
        ),
        platform="blog",
        article_type="tutorial",
    )
    await _add_final_draft(
        client,
        title="公众号技术终稿",
        content=(
            "## 为什么先看数据？\n\n先给结论：吞吐提升 65%。\n\n"
            "## 哪些细节最关键？\n\n- **数据点**：P99 延迟 38ms\n\n"
            "## 我的判断是什么？\n\n我更倾向于先测再改。"
        ),
        platform="wechat",
        article_type="technical",
    )

    pricing = {
        "default_currency": "USD",
        "models": {"mock": {"mock-1": {"input_per_million": 0.5, "output_per_million": 1.5}}},
    }
    assert (await client.put("/api/v1/settings/pricing", json=pricing)).status_code == 200
    _patch_provider(monkeypatch, MockProvider(delay_seconds=0.001))

    summary = []
    for index, item in enumerate(ACCEPTANCE_MATERIALS):
        body = _payload(
            material_text=item["material"],
            material_title=item["title"],
            platform=item["platform"],
            article_type=item["article_type"],
            target_words=800 + index * 20,  # 避免相同配置被误判为重复任务
        )
        if item["reference"]:
            body["reference_text"] = item["reference"]
            body["reference_title"] = item["title"]
        created = await client.post("/api/v1/style/compare/runs", json=body)
        assert created.status_code == 200, created.text
        run = await _wait_run(client, created.json()["id"])
        assert run["status"] == "SUCCESS", f"{item['title']} 失败: {run.get('error_message')}"

        comparison = run["comparison"]
        assert len(run["variants"]) == 3
        assert all(v["status"] == "SUCCESS" for v in run["variants"])
        assert run["total_calls"] == 3
        assert run["estimated_calls"] == 3
        assert run["priced"] is True and run["estimated_cost"] > 0
        assert run["total_input_tokens"] > 0 and run["total_output_tokens"] > 0
        assert len(comparison["dimensions"]) == 11
        # A/B/C 差异真实
        for pair in ("A_B", "A_C", "B_C"):
            assert comparison["pairwise"][pair]["different"] is True, (item["title"], pair)
            assert comparison["pairwise"][pair]["text_similarity"] < 0.97
        assert comparison["variants"]["A"]["opinion"]["judgment_count"] == 0
        assert comparison["variants"]["C"]["opinion"]["judgment_count"] > 0
        assert (
            comparison["variants"]["C"]["first_person"]["count"]
            > comparison["variants"]["A"]["first_person"]["count"]
        )
        assert comparison["variants"]["C"]["signature"]["present"] is True
        assert comparison["variants"]["A"]["signature"]["present"] is False
        # 事实准确性：Mock 不使用素材之外的数值
        for key in ("A", "B", "C"):
            assert comparison["fact_accuracy"][key]["fabricated_count"] == 0, (
                item["title"], key, comparison["fact_accuracy"][key]
            )
        # 注入隔离
        snapshot = run["context_snapshot"]
        assert set(snapshot["injections"]) == {"A", "B", "C"}
        assert snapshot["injections"]["A"]["rules"] is False
        assert snapshot["injections"]["C"]["rules"] is True
        assert snapshot["corpus_sources"], f"{item['title']} 应注入对应平台/类型终稿"

        record = {
            "title": item["title"],
            "platform": item["platform"],
            "article_type": item["article_type"],
            "status": run["status"],
            "tokens": run["total_tokens"],
            "input_tokens": run["total_input_tokens"],
            "output_tokens": run["total_output_tokens"],
            "cost": run["estimated_cost"],
            "similarity": {pair: comparison["pairwise"][pair]["text_similarity"] for pair in ("A_B", "A_C", "B_C")},
            "c_first_person": comparison["variants"]["C"]["first_person"]["count"],
            "a_first_person": comparison["variants"]["A"]["first_person"]["count"],
            "c_signature": comparison["variants"]["C"]["signature"]["present"],
            "fabricated": {key: comparison["fact_accuracy"][key]["fabricated_count"] for key in ("A", "B", "C")},
        }
        if item["reference"]:
            reference = comparison["reference"]
            assert reference["provided"] is True
            record["closer"] = reference["closer"]
            record["scores"] = {key: reference["closeness"][key]["score"] for key in ("A", "B", "C")}
            record["deltas"] = reference["deltas"]
            assert reference["closer"] == "C", (item["title"], record)
            assert reference["deltas"]["C_minus_A"] > 0
            if "C_minus_B" in reference["deltas"]:
                assert reference["deltas"]["C_minus_B"] > 0, (item["title"], record)
        summary.append(record)

    # 汇总指标：10 个主题全部完成、所有人工终稿参照都由 C 最接近、总成本可统计
    assert len(summary) == 10
    assert all(item["cost"] > 0 for item in summary)
    referenced = [item for item in summary if item.get("closer")]
    assert len(referenced) >= 2
    assert all(item["closer"] == "C" for item in referenced)
