"""事实分层回归测试：OpenIDEA 换模型后出现的 5 类事实风险。

覆盖用户要求的统一 Claim 分类与写作规则在确定性层的落地：
- VERIFIED_FACT 作为 DIRECT_FACT 别名（复用，不新建第二套系统）
- 暖缓存机制细节、WebAssembly 安全保证、复现入口稀有性、README 成熟度、
  推断确定化 —— 五类风险必须降级为带保留措辞的 INFERENCE。
"""

from __future__ import annotations

from mediaflow.pipeline.claims import (
    coerce_claim,
    detect_risky_deai_introductions,
    normalize_claim_type,
    verify_claim,
)
from mediaflow.pipeline.deai_guard import (
    detect_provenance_or_certainty_upgrade,
)
from mediaflow.pipeline.fact_evidence import (
    compact_facts_for_prompt,
    fact_claim_type_hint,
)


def _verify(text: str, declared: str = "DIRECT_FACT", facts: list | None = None) -> dict:
    claim = coerce_claim(
        {"claim_text": text, "declared_claim_type": declared}, 1, text
    )
    return verify_claim(claim, facts or [])


def test_verified_fact_is_alias_of_direct_fact():
    assert normalize_claim_type("VERIFIED_FACT") == "DIRECT_FACT"
    assert normalize_claim_type("verified_fact") == "DIRECT_FACT"
    assert normalize_claim_type("已验证事实") == "DIRECT_FACT"


def test_case1_warm_cache_mechanism_detail_is_inference():
    """暖缓存=第二次打开：无证据的机制细节必须降级为 INFERENCE 并给出缺口。"""
    result = _verify("暖缓存意味着第二次打开时缓存已命中，启动会更快。")
    assert result["claim_type"] == "INFERENCE"
    assert result.get("hedging_required") is True
    assert "mechanism_detail" in (result.get("conclusion_domain") or "")
    assert any("实现细节" in gap or "机制" in gap for gap in result["evidence_gaps"])


def test_case2_wasm_security_guarantee_is_inference():
    """WebAssembly 沙箱=让用户放心的安全保证：技术方案不能推导产品安全结论。"""
    result = _verify("WebAssembly 沙箱让用户放心，安全性有保障。")
    assert result["claim_type"] == "INFERENCE"
    assert result.get("hedging_required") is True
    assert "security" in (result.get("conclusion_domain") or "")
    assert any("安全" in gap for gap in result["evidence_gaps"])


def test_case3_reproduction_entry_rarity_is_inference():
    """从复现入口推导「同类开源项目不多见」必须降级为 INFERENCE。"""
    result = _verify(
        "项目提供了性能复现入口，这类性能声明在开源项目中并不多见。",
        declared="INFERENCE",
    )
    assert result["claim_type"] == "INFERENCE"
    assert "rarity" in (result.get("conclusion_domain") or "")
    assert any("稀有性" in gap or "跨项目" in gap for gap in result["evidence_gaps"])


def test_case4_readme_claim_not_mature_product():
    """README 声明的功能不能写成「已经是可用的产品能力」。"""
    result = _verify(
        "按 README 的描述，插件 API 已经是可用的产品能力。",
        declared="SOURCE_CLAIM",
    )
    assert result["claim_type"] == "INFERENCE"
    assert result.get("hedging_required") is True
    assert "maturity" in (result.get("conclusion_domain") or "")
    assert any("成熟度" in gap for gap in result["evidence_gaps"])


def test_case5_inference_not_written_as_certain_fact():
    """合理技术推断不能写成确定结论。"""
    result = _verify("从架构设计看，零拷贝带来了显著的性能提升。")
    assert result["claim_type"] == "INFERENCE"
    assert result.get("hedging_required") is True
    assert "performance" in (result.get("conclusion_domain") or "")


def test_readme_evidence_hint_is_source_claim_not_verified():
    """README 来源的事实 hint 必须是 SOURCE_CLAIM，防止写作时升级为事实。"""
    fact = {
        "fact_id": "f1",
        "fact_text": "插件 API 支持扩展",
        "evidence_type": "README",
        "verification_status": "VERIFIED",
        "source_excerpt": "The plugin API supports extensions",
    }
    assert fact_claim_type_hint(fact) == "SOURCE_CLAIM"
    compact = compact_facts_for_prompt([fact])[0]
    assert compact["claim_type_hint"] == "SOURCE_CLAIM"
    assert "evidence_strength" in compact
    assert "has_benchmark_provenance" in compact


def test_polish_guard_blocks_hedge_to_security_guarantee():
    """润色把推断改成安全保证/成熟产品/机制细节时必须被守卫拦截。"""
    original = "从现有实现来看，沙箱可能降低风险，这仍是待验证的假设。"
    revised = "WebAssembly 沙箱是成熟可靠的安全保证，让用户放心，实现原理是第二次打开时校验。"
    guard = detect_provenance_or_certainty_upgrade(original, revised)
    assert guard["blocked"] is True
    assert any("验证" in f or "保证" in f or "确定" in f for f in guard["failures"])


def test_style_polish_risky_domains_include_fact_layers():
    """润色引入新的安全/成熟度/稀有性结论必须被识别为高风险。"""
    original = "插件 API 支持扩展，按项目文档描述用于第三方集成。"
    revised = "插件 API 已是成熟产品能力，安全性有保障，这类设计在开源项目中并不多见。"
    risky = detect_risky_deai_introductions(original, revised, [])
    assert risky["blocked"] is True
    domains = {
        domain
        for item in risky.get("introduced_risky", []) + risky.get("introduced_causal", [])
        for domain in (item.get("domains") or [])
    }
    assert {"security", "maturity", "rarity"} & domains
