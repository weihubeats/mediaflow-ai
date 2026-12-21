"""文章 Claim（重要结论）模型与事实/推断分离检查。

设计目标（文章事实证据链增强）：
- 每条文章重要结论建立 Claim，并显式区分「已证实事实 / 作者声称 / 实测结果 /
  AI 推断 / 作者观点 / 未知 / 证据冲突」；
- DIRECT_FACT 与 MEASURED_RESULT 必须有可定位的明确证据；关键词命中不等于
  整条结论被证明（「支持手机端连接」≠「手机端完整开发」，
  「使用 Rust」也不能单独证明性能提升完全来自 Rust）；
- 技术结论分级证据边界：性能归因、因果关系、架构优势、资源消耗、数值推导
  必须有源码实现或 Benchmark 原始出处；仅凭文件名/模块注释/crate 拆分不能
  推导并行初始化与性能提升；Preview/实验性 API 不能推导具体内存节省比例；
  CPU/墙钟/内存数值推导需记录计算过程与原始数据来源；技术常识只能作为背景
  解释，不得伪装成本项目实测结果；
- 检测整篇文章的前后矛盾：先未知后确定、同一功能不同状态、数值/单位/对象
  不一致、计划写成已实现、协议能力写成产品能力、相关性写成因果；
- 质量修订与去 AI 味后必须重跑 Claim 检查；证据不足优先删除/降调，禁止新增
  无来源事实；改写不得引入新的未经验证因果/性能/架构结论。

本模块全部为确定性规则，不调用模型，可离线单测。模型输出（quality_review /
quality_revise 的 claims 字段）只作为「候选结论」，类型/状态一律由这里重判。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from mediaflow.deai.snapshot import compare_snapshots, extract_snapshot
from mediaflow.pipeline.fact_evidence import (
    UNCERTAINTY_MARKERS,
    claim_supported_by_text,
    fact_claim_type_hint,
    fact_evidence_provenance,
    fact_evidence_strength,
    fact_has_benchmark_provenance,
    normalize_status,
)
from mediaflow.pipeline.fact_evidence import (
    _keywords as _extract_keywords,
)
from mediaflow.pipeline.technical_fact_rules import (
    TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS,
    TECHNICAL_CLAIM_TYPES,
    check_technical_evidence_requirements,
    classify_technical_claim,
)
from mediaflow.quality.internal_fact_id import INTERNAL_FACT_ID_RE

CLAIM_TYPES = (
    "DIRECT_FACT",
    "MEASURED_RESULT",
    "SOURCE_CLAIM",
    "INFERENCE",
    "OPINION",
    "UNKNOWN",
    "CONFLICT",
)

# 必须由明确证据支撑的结论类型（改型后以 declared_claim_type 判定，避免漏检）
EVIDENCE_REQUIRED_TYPES = ("DIRECT_FACT", "MEASURED_RESULT")

_CLAIM_TYPE_ALIASES = {
    "fact": "DIRECT_FACT", "direct": "DIRECT_FACT", "direct_fact": "DIRECT_FACT",
    # 用户-facing 六类命名：VERIFIED_FACT 与 DIRECT_FACT 同义，避免第二套事实系统
    "verified_fact": "DIRECT_FACT", "verified": "DIRECT_FACT",
    "已验证事实": "DIRECT_FACT", "可靠事实": "DIRECT_FACT",
    "直接事实": "DIRECT_FACT", "确证事实": "DIRECT_FACT",
    "measured": "MEASURED_RESULT", "measured_result": "MEASURED_RESULT",
    "benchmark": "MEASURED_RESULT", "实测结果": "MEASURED_RESULT", "实测": "MEASURED_RESULT",
    "source_claim": "SOURCE_CLAIM", "author_claim": "SOURCE_CLAIM",
    "项目作者声称": "SOURCE_CLAIM", "作者声称": "SOURCE_CLAIM", "声称": "SOURCE_CLAIM",
    "inference": "INFERENCE", "infer": "INFERENCE", "推断": "INFERENCE", "推测": "INFERENCE",
    "opinion": "OPINION", "judgment": "OPINION", "观点": "OPINION", "判断": "OPINION",
    "unknown": "UNKNOWN", "未知": "UNKNOWN", "不确定": "UNKNOWN",
    "conflict": "CONFLICT", "冲突": "CONFLICT", "证据冲突": "CONFLICT",
}

# 不确定性措辞：推断/观点/未知必须使用其中之一，否则属于「把不确定写成确定」
HEDGE_MARKERS = (
    "从现有实现来看", "从现有素材来看", "这可能意味着", "这可能说明", "这可能是",
    "如果", "若", "按设计", "设计上", "理论上", "预计", "推测", "推断", "或许",
    "大概", "可能", "未必", "尚", "未核实", "尚未核实", "待验证", "待核实",
    "不足以确认", "尚不能确定", "仍然是一个待验证", "据称", "据报道", "据项目文档",
    "作者认为", "项目文档称", "README 称", "不同来源", "存在冲突", "当前素材",
)

CERTAINTY_MARKERS = (
    "已经", "已实现", "已支持", "支持", "能够", "可以", "完全", "必然", "确定",
    "显著", "流畅", "稳定运行", "开箱即用", "无疑是", "一定会", "导致", "保证",
)

CAUSAL_MARKERS = (
    "因此", "所以", "由于", "导致", "得益于", "归功于", "带来", "因而", "从而",
    "原因是", "提升源于", "归因为", "这使得", "这让", "使得",
)

PROTOCOL_MARKERS = (
    "协议", "规范", "标准", "RFC", "HTTP", "WebSocket", "gRPC", "MCP",
    "接口定义", "设计上", "理论上", "概念上",
)

PRODUCT_MARKERS = (
    "支持", "能够", "提供", "实现", "可用", "上线", "流畅", "完整", "已经", "已",
)

ROADMAP_MARKERS = (
    "计划", "规划", "路线图", "未来", "将支持", "即将", "预计", "roadmap",
    "待实现", "尚未实现", "后续会", "后续将", "打算",
)

IMPLEMENTED_MARKERS = (
    "已实现", "已经实现", "已支持", "已经支持", "支持", "可用", "上线", "完成",
    "能够", "流畅", "稳定运行",
)

# 证据只支持基础能力时，不能升级为这些强限定结论
OVERREACH_MARKERS = (
    "完整", "流畅", "稳定", "所有", "全部", "任何", "完全", "无缝", "原生",
    "开箱即用", "生产级", "深度集成", "一站式",
)

NEGATIVE_STATUS_MARKERS = (
    "不支持", "尚未支持", "未实现", "尚未实现", "计划", "待实现", "无法", "不能",
    "尚未核实", "未核实", "尚不确定", "不足以确认", "仍待验证",
)

# ---- 技术结论领域与严格证据边界 ----
# 涉及性能归因、因果关系、架构优势、资源消耗的结论需要更强的证据（源码实现或
# Benchmark 原始出处），不能用文件名/模块注释/crate 拆分推导。
PERFORMANCE_DOMAIN_MARKERS = (
    "性能", "速度", "更快", "加速", "提速", "吞吐", "延迟", "耗时", "启动时间",
    "初始化时间", "响应时间", "QPS", "TPS", "IOPS", "带宽",
    "性能提升", "性能优于",
)

RESOURCE_DOMAIN_MARKERS = (
    "内存", "CPU", "墙钟时间", "CPU 时间", "内存占用", "内存消耗", "内存节省",
    "内存泄漏", "占用", "节省", "消耗", "开销", "资源开销",
)

ARCHITECTURE_DOMAIN_MARKERS = (
    "架构", "解耦", "可扩展", "模块化", "拆分", "插件化", "微内核", "分层",
    "模块拆分", "crate 拆分", "可维护", "并行", "并行化", "零拷贝",
)

BENEFIT_MARKERS = (
    "提升", "降低", "减少", "优于", "更稳定", "更好", "加速", "优化", "改善",
    "更快", "更高效", "带来", "得益于", "归功于",
)

DERIVATION_MARKERS = (
    "换算", "折算", "推算", "估算", "推导", "相当于", "等价于", "约为", "约等于",
    "计算得", "算得", "≈",
)

PREVIEW_MARKERS = (
    "preview", "预览", "实验性", "experimental", "beta", "尚未稳定", "不稳定",
    "feature flag", "功能开关", "尚未正式", "未稳定",
)

# 技术常识允许作为背景解释，但不能与「本项目实测」框架混用后伪装成实测结果
COMMON_KNOWLEDGE_MARKERS = (
    "通常", "一般来说", "一般而言", "一般情况下", "普遍", "常见做法", "常规做法",
    "业界", "理论上", "在通用场景", "标准做法", "传统上",
)

PROJECT_MEASURED_MARKERS = (
    "本项目", "该项目", "实测", "我们测得", "我们测试", "我们测", "压测", "跑分",
    "基准测试", "在我们的", "本工具",
)

# ---- 事实分层风险领域（用户六类规则的确定性守卫） ----
# 安全/隔离保证：技术方案（如 WebAssembly 沙箱）不能直接推导「安全保证/让用户放心」
# 这类产品级安全结论，除非有明确的安全审计/测试证据。
SECURITY_GUARANTEE_MARKERS = (
    "安全保证", "安全保障", "安全可靠", "安全无忧", "绝对安全", "完全安全", "值得放心",
    "让用户放心", "用户放心", "放心使用", "安全隔离保证", "保证安全", "确保安全",
    "安全性有保障", "安全不出问题", "不会有安全问题", "隔离保证", "沙箱保证",
)
SECURITY_EVIDENCE_MARKERS = (
    "安全审计", "渗透测试", "security audit", "penetration test", "沙箱逃逸",
    "sandbox escape", "安全测试", "security test", "威胁模型", "threat model",
    "cve-", "漏洞修复", "安全认证", "security review",
)
# 不能由 README/项目自述直接升级为「已实际验证」的措辞
VERIFICATION_CLAIM_MARKERS = (
    "已经过实际验证", "经过实际验证", "实际验证", "实际验证过", "已验证", "验证通过",
    "源码验证", "源码已验证", "实测确认", "源码确认", "已经验证", "已经测试",
    "实际测试", "生产可用", "成熟产品", "可用产品能力", "稳定可用",
    "用户侧验证", "用户验证", "用户实测", "用户已验证", "用户实际使用验证",
)
READINESS_TIME_MARKERS = (
    "就绪时间", "项目就绪", "索引就绪", "索引完成", "索引建立完成", "完成索引",
    "索引构建完成", "项目可用", "可以开始使用", "可开始使用", "可检索时间",
    "启动完成", "可用时间", "即可就绪", "即可使用", "即可检索", "可以检索",
    "开始检索", "可检索", "ready time", "index ready", "ready to search",
)
WINDOW_OPEN_TIME_MARKERS = (
    "窗口启动", "窗口打开", "窗口出现", "项目窗口出现", "窗口显示", "窗口可见",
    "开窗时间", "开窗耗时", "窗口耗时", "打开窗口", "窗口打开耗时",
    "窗口启动耗时", "window launch", "window open", "window appears",
)
# 「复现入口/单项目方案」不能直接推导的普遍性结论
UNIVERSALITY_MARKERS = (
    "普遍性", "普遍适用", "普遍存在", "具有普适", "普适性", "适用于所有",
    "适用于所有项目", "所有项目都", "所有场景都", "行业普遍", "通用结论",
    "可以推广到", "放之四海",
)
# 成熟度升级：把 README/技术方案描述写成「成熟产品能力 / 生产可用 / 经过验证」
MATURITY_MARKERS = (
    "成熟产品", "产品级", "生产可用", "生产级", "已经过验证", "经过实际验证",
    "实际验证过的", "实际验证", "已验证", "成熟可用", "成熟稳定", "稳定可用", "达到生产标准",
    "已是成熟", "成熟可靠", "可用的产品能力", "产品能力", "稳定版本", "正式版",
    "正式可用", "GA 版本", "用户侧验证", "用户验证", "用户实测", "用户已验证",
)
# 稀有性/对比推断：从「提供复现入口」推导「性能声明在开源项目不多见」等跨项目比较
RARITY_MARKERS = (
    "并不多见", "不多见", "少见", "很少见", "罕见", "在开源项目中", "同类项目中",
    "同类产品", "市面上少见", "很少见到", "屈指可数", "为数不多", "领先于", "少有的",
)
# 机制细节补全：无证据的技术解释里补充具体实现（如把「暖缓存」说成「第二次打开」）
MECHANISM_DETAIL_MARKERS = (
    "第二次打开", "第二次启动", "二次打开", "二次启动", "再次打开", "再次启动",
    "内部实现是", "实现原理是", "底层使用了", "具体做法是", "实际上就是",
)


def _conclusion_domains(text: str) -> set[str]:
    """判断结论所属的技术领域（性能/资源/架构/因果/推导），用于分级证据检查。"""
    t = text or ""
    domains: set[str] = set()
    has_number = bool(_numbers(t))
    perf_hit = any(m in t for m in PERFORMANCE_DOMAIN_MARKERS)
    res_hit = any(m in t for m in RESOURCE_DOMAIN_MARKERS)
    arch_hit = any(m in t for m in ARCHITECTURE_DOMAIN_MARKERS)
    causal_hit = any(m in t for m in CAUSAL_MARKERS)
    benefit_hit = any(m in t for m in BENEFIT_MARKERS)
    if causal_hit:
        domains.add("causality")
    if perf_hit and (has_number or causal_hit or benefit_hit):
        domains.add("performance")
    if res_hit and (has_number or benefit_hit):
        domains.add("resource")
    if arch_hit and (causal_hit or benefit_hit or has_number or "并行" in t):
        domains.add("architecture")
    if (
        has_number
        and any(m in t for m in DERIVATION_MARKERS)
        and (perf_hit or res_hit)
    ):
        domains.add("derivation")
    # 事实分层风险领域：安全保证 / 成熟度 / 稀有性 / 机制细节补全
    if any(m in t for m in SECURITY_GUARANTEE_MARKERS):
        domains.add("security")
    if any(m in t for m in MATURITY_MARKERS):
        domains.add("maturity")
    if any(m in t for m in RARITY_MARKERS):
        domains.add("rarity")
    if any(m in t for m in MECHANISM_DETAIL_MARKERS):
        domains.add("mechanism_detail")
    if (
        any(m in t for m in WINDOW_OPEN_TIME_MARKERS)
        and any(m in t for m in READINESS_TIME_MARKERS)
    ) or (any(m in t for m in READINESS_TIME_MARKERS) and has_number):
        domains.add("time_scope")
    if any(m in t for m in VERIFICATION_CLAIM_MARKERS):
        domains.add("verification")
    if any(m in t for m in UNIVERSALITY_MARKERS):
        domains.add("universality")
    return domains


def _downgrade_to_inference(
    result: dict, gaps: list[str], status: str, confidence: float, gap: str, note: str
) -> tuple[str, float]:
    """把结论降级为「明确标注的推断」；CONFLICT 结论保持冲突状态不降级。

    有证据但不足以证实的结论统一标为 INFERENCE（推断），而不是 UNKNOWN；
    完全无证据的结论在主流程里单独落到 UNKNOWN，不走本函数。
    """
    if result.get("claim_type") in ("CONFLICT",):
        return status, confidence
    if result.get("claim_type") not in ("INFERENCE", "OPINION"):
        result["claim_type"] = "INFERENCE"
    status = "UNVERIFIED"
    confidence = min(float(confidence or 0), 0.4)
    result["hedging_required"] = True
    if gap not in gaps:
        gaps.append(gap)
    if not result.get("uncertainty_note"):
        result["uncertainty_note"] = note
    return status, confidence

_SUBJECT_STOPWORDS = {
    "支持", "实现", "能够", "可以", "已经", "目前", "这个", "一个", "该", "我们",
    "文章", "项目", "因此", "所以", "可能", "推断", "观点", "事实", "结论", "能力",
    "具体", "本文", "通过", "使用", "以及", "并且", "并没有", "而是",
}

_NUM_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?(?:%|％|倍|万|亿|ms|QPS|GB|MB|KB|个|条|次|人|倍)?", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")
_MD_HEADING_NUM_RE = re.compile(r"^\s*#{1,6}\s*\d+(?:\.\d+)*\.?\s+", re.MULTILINE)
_MD_LIST_NUM_RE = re.compile(r"^\s*\d+[.、)]\s+", re.MULTILINE)


def _strip_markdown_numbering(text: str) -> str:
    """去掉标题/有序列表编号，避免改写新增列表序号被误判为「新增无来源数字」。"""
    return _MD_LIST_NUM_RE.sub("", _MD_HEADING_NUM_RE.sub("", text or ""))


@dataclass
class Claim:
    """文章重要结论（用户要求的 9 个字段为必选，其余为确定性核查附加信息）。"""

    claim_id: str = ""
    claim_text: str = ""
    claim_type: str = "UNKNOWN"
    evidence_ids: list[str] = field(default_factory=list)   # 关联 FactEvidence.fact_id
    source_ids: list[str] = field(default_factory=list)
    source_paths: list[str] = field(default_factory=list)
    verification_status: str = "UNVERIFIED"
    confidence: float = 0.0
    reasoning: str = ""
    uncertainty_note: str = ""
    # ---- 附加字段 ----
    excerpt: str = ""                 # 正文中的原文片段（用于定位与质量报告）
    position: int = -1                # 在正文中的字符位置（-1 表示未定位）
    declared_claim_type: str = ""     # 模型声明的类型（重判前，用于覆盖率口径）
    evidence_gaps: list[str] = field(default_factory=list)
    hedging_required: bool = False
    conclusion_domain: str = ""       # 性能/资源/架构/因果/推导，用于分级证据检查
    derivation_record: dict[str, Any] = field(default_factory=dict)  # 数值推导的原始数据与计算过程
    background_knowledge: bool = False  # 技术常识背景解释（不得伪装成项目实测）
    # ---- 事实语义限定（防止润色/去 AI 味/压缩改变原意与限定条件） ----
    original_fact: str = ""            # 原始事实文本（优先取关联事实，其次原文）
    fact_source: str = ""              # 事实来源（证据类型 + 文件/README 行号/URL/位置）
    is_readme_claim: bool = False      # 是否属于 README/项目文档自述
    is_measured_result: bool = False   # 是否有可定位的实测/Benchmark 证据
    is_inference: bool = False         # 是否只能作为推断/观点/未知
    test_conditions: list[str] = field(default_factory=list)  # 必要的测试条件（环境/数据/负载等）
    has_test_conditions: bool = False
    unverified_limitations: list[str] = field(default_factory=list)  # 尚未验证的限制
    semantic_qualification: dict[str, Any] = field(default_factory=dict)
    # ---- 跨文章类型统一技术 Claim 分类（technical_fact_rules.py 为唯一来源） ----
    technical_claim_type: str = ""  # 9 类技术 Claim 之一或 NONE

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Claim:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


def normalize_claim_type(value: Any, *, claim_text: str = "") -> str:
    key = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key in _CLAIM_TYPE_ALIASES:
        return _CLAIM_TYPE_ALIASES[key]
    if key in CLAIM_TYPES:
        return key
    text = str(claim_text or "")
    if any(marker in text for marker in CAUSAL_MARKERS) or any(m in text for m in ("推断", "推测", "可能")):
        return "INFERENCE"
    if any(marker in text for marker in UNCERTAINTY_MARKERS):
        return "UNKNOWN"
    return "UNKNOWN"


def _as_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    if value is None:
        return []
    text = str(value).strip()
    return [text] if text else []


def _numbers(text: str) -> set[str]:
    # 内部 fact ID（fact-13）的编号不是事实数字，提取前先屏蔽，避免事实守卫误判丢失/新增。
    masked = INTERNAL_FACT_ID_RE.sub(" ", text or "")
    return {m.group(0) for m in _NUM_TOKEN_RE.finditer(masked)}


def _has_hedge(text: str) -> bool:
    return any(marker in (text or "") for marker in HEDGE_MARKERS)


def _provenance_locator(fact: dict) -> str:
    """返回可定位的证据出处（文件+行号 / README 行号 / 文档 URL / API 数据 / Release）。"""
    prov = fact_evidence_provenance(fact)
    return (
        prov["source_path_lines"]
        or prov["readme_lines"]
        or prov["release"]
        or prov["api_data"]
        or prov["doc_url"]
        or prov["location"]
        or ""
    )


def _subject_keywords(text: str) -> set[str]:
    keywords = _extract_keywords([text or ""])
    return {k for k in keywords if k not in _SUBJECT_STOPWORDS and len(k) >= 2}


def _same_subject(left: dict, right: dict) -> bool:
    a = _subject_keywords(str(left.get("claim_text") or ""))
    b = _subject_keywords(str(right.get("claim_text") or ""))
    if not a or not b:
        return False
    overlap = a & b
    return len(overlap) >= 2 and len(overlap) / min(len(a), len(b)) >= 0.25


def _is_uncertain(claim: dict) -> bool:
    text = f"{claim.get('claim_text') or ''} {claim.get('uncertainty_note') or ''}"
    declared = claim.get("declared_claim_type") or claim.get("claim_type")
    return (
        claim.get("claim_type") in ("UNKNOWN", "INFERENCE")
        or declared in ("UNKNOWN", "INFERENCE")
        or any(marker in text for marker in UNCERTAINTY_MARKERS)
    )


def _has_explicit_negative_status(text: str) -> bool:
    value = str(text or "")
    return any(
        marker in value
        for marker in (
            "不支持", "尚未支持", "未实现", "尚未实现", "待实现", "无法", "不能",
            "尚未核实", "未核实", "尚不确定", "不足以确认", "仍待验证",
            "规划中", "还在规划", "仍在规划", "限制", "暂不支持",
        )
    )


def _is_certain(claim: dict) -> bool:
    text = str(claim.get("claim_text") or "")
    if _has_explicit_negative_status(text):
        return False
    declared = claim.get("declared_claim_type") or claim.get("claim_type")
    # 用声明类型判定「后文把它写成确定结论」，避免核查降调后漏检原文本的表述问题
    is_fact_claim = (
        claim.get("claim_type") in ("DIRECT_FACT", "MEASURED_RESULT")
        or declared in ("DIRECT_FACT", "MEASURED_RESULT")
    )
    return (
        is_fact_claim
        and not _has_hedge(text)
        and any(marker in text for marker in CERTAINTY_MARKERS)
    )


def coerce_claim(raw: Any, index: int, content: str = "") -> dict:
    """把模型/调用方给出的 Claim 片段归一化为 Claim 字典。"""
    raw = raw if isinstance(raw, dict) else {"claim_text": str(raw)}
    claim_text = str(
        raw.get("claim_text") or raw.get("claim") or raw.get("text") or raw.get("conclusion") or ""
    ).strip()
    evidence_raw = raw.get("evidence") if isinstance(raw.get("evidence"), dict) else {}
    evidence_ids = _as_list(
        raw.get("evidence_ids") or raw.get("fact_ids") or raw.get("evidence_id")
        or evidence_raw.get("fact_id") or evidence_raw.get("id")
    )
    excerpt = str(raw.get("excerpt") or raw.get("quote") or claim_text).strip()
    position = int(raw.get("position") or -1)
    if position < 0 and content and excerpt:
        position = content.find(excerpt)
    declared = normalize_claim_type(
        raw.get("declared_claim_type")
        or raw.get("claim_type")
        or raw.get("type")
        or evidence_raw.get("claim_type"),
        claim_text=claim_text,
    )
    claim = Claim(
        claim_id=str(raw.get("claim_id") or raw.get("id") or f"claim-{index}"),
        claim_text=claim_text,
        claim_type=declared,
        evidence_ids=evidence_ids,
        source_ids=_as_list(raw.get("source_ids") or evidence_raw.get("source_ids")),
        source_paths=_as_list(
            raw.get("source_paths") or raw.get("source_path") or evidence_raw.get("source_paths")
        ),
        verification_status=normalize_status(raw.get("verification_status"), "UNVERIFIED"),
        confidence=float(raw.get("confidence") or 0.0),
        reasoning=str(raw.get("reasoning") or raw.get("reason") or ""),
        uncertainty_note=str(raw.get("uncertainty_note") or raw.get("note") or ""),
        excerpt=excerpt,
        position=position,
        declared_claim_type=declared,
        evidence_gaps=_as_list(raw.get("evidence_gaps")),
        hedging_required=bool(raw.get("hedging_required", False)),
        original_fact=str(raw.get("original_fact") or raw.get("source_fact") or "").strip(),
        fact_source=str(raw.get("fact_source") or raw.get("original_source") or "").strip(),
        is_readme_claim=bool(raw.get("is_readme_claim", False)),
        is_measured_result=bool(raw.get("is_measured_result", False)),
        is_inference=bool(raw.get("is_inference", False)),
        test_conditions=_as_list(raw.get("test_conditions")),
        has_test_conditions=bool(raw.get("has_test_conditions", False))
        or bool(_as_list(raw.get("test_conditions"))),
        unverified_limitations=_as_list(raw.get("unverified_limitations")),
        semantic_qualification=(
            dict(raw.get("semantic_qualification") or {})
            if isinstance(raw.get("semantic_qualification"), dict) else {}
        ),
        technical_claim_type=str(raw.get("technical_claim_type") or "").upper(),
    )
    return claim.to_dict()


def _confuses_window_and_readiness(claim_text: str, evidence_full: str) -> bool:
    """窗口打开/启动时间与项目就绪/可检索时间混同。"""
    text = str(claim_text or "")
    if _has_explicit_negative_status(text) or any(
        marker in text for marker in ("不能把", "不能将", "不是", "不等于", "并非", "别把")
    ):
        return False
    claim_ready = any(marker in text for marker in READINESS_TIME_MARKERS)
    claim_window = any(marker in text for marker in WINDOW_OPEN_TIME_MARKERS)
    has_time = bool(_numbers(text))
    evidence = str(evidence_full or "")
    explicit_no_ready = bool(
        re.search(r"(未给出|没有给出|未说明|没有说明|未提供|缺少)[^。；]{0,18}就绪", evidence)
    )
    evidence_ready = any(marker in evidence for marker in READINESS_TIME_MARKERS) and not explicit_no_ready
    evidence_window = any(marker in evidence for marker in WINDOW_OPEN_TIME_MARKERS)
    if claim_ready and claim_window:
        return not evidence_ready
    if claim_ready and has_time and (explicit_no_ready or (evidence_window and not evidence_ready)):
        return True
    return False


_TEST_CONDITION_PATTERNS = (
    re.compile(r"(?:测试|基准|压测|测量|运行|实验)(?:环境|条件|配置|平台|机器|设备|数据|样本|规模)[^。；;\n]{0,80}"),
    re.compile(r"在[^。；;\n]{1,50}?(?:环境|配置|条件|机器|设备|平台|系统|版本)[^。；;\n]{0,50}(?:下|上|中|里)?"),
    re.compile(r"(?:数据集|样本量|样本|数据规模|并发|负载|压力|输入规模|QPS|吞吐)[^。；;\n]{0,50}"),
    re.compile(r"(?:版本|v\d+(?:\.\d+)+|commit|修复前|修复后|默认配置|单机|本地)[^。；;\n]{0,40}"),
)



def _extract_test_conditions(matched_facts: list[dict], existing: list[str] | None = None) -> list[str]:
    conditions: list[str] = []
    for item in existing or []:
        text = str(item or "").strip()
        if text and text not in conditions:
            conditions.append(text[:160])
    for fact in matched_facts or []:
        explicit = fact.get("test_conditions")
        if isinstance(explicit, (list, tuple, set)):
            raw_conditions = [str(x) for x in explicit if str(x).strip()]
        elif explicit:
            raw_conditions = [str(explicit)]
        else:
            raw_conditions = []
        for text in raw_conditions:
            if text.strip() and text.strip() not in conditions:
                conditions.append(text.strip()[:160])
        corpus = " ".join(
            str(fact.get(key) or "")
            for key in ("fact_text", "source_excerpt", "verification_note")
        )
        for pattern in _TEST_CONDITION_PATTERNS:
            for match in pattern.finditer(corpus):
                candidate = re.sub(r"\s+", " ", match.group(0)).strip(" ，,；;。")
                if 4 <= len(candidate) <= 120 and candidate not in conditions:
                    conditions.append(candidate)
                if len(conditions) >= 6:
                    break
            if len(conditions) >= 6:
                break
    return conditions[:6]


def _format_fact_source(fact: dict) -> str:
    prov = fact_evidence_provenance(fact)
    evidence_type = str(prov.get("evidence_type") or "")
    locator = (
        prov.get("source_path_lines")
        or (f"README:{prov['readme_lines']}" if prov.get("readme_lines") else "")
        or prov.get("release")
        or prov.get("doc_url")
        or prov.get("api_data")
        or prov.get("location")
        or ""
    )
    if evidence_type and locator:
        return f"{evidence_type}: {locator}"
    return evidence_type or str(locator or "")


def attach_semantic_qualification(
    claim: dict,
    facts: list[dict] | None = None,
    *,
    sources: list[dict] | None = None,
) -> dict:
    """为 Claim 附加原始事实/来源/README/实测/推断/测试条件/未验证限制（不改变判定）。

    单独抽成公开函数，供 technical_review / final_validation 对已有 Claim 复用，
    避免不同阶段出现两套语义口径。
    """
    result = dict(claim or {})
    facts_list = [f for f in (facts or []) if isinstance(f, dict)]
    by_id = {str(f.get("fact_id") or ""): f for f in facts_list}
    matched: list[dict] = []
    for evidence_id in result.get("evidence_ids") or []:
        fact = by_id.get(str(evidence_id))
        if fact is not None and fact not in matched:
            matched.append(fact)
    claim_text = str(result.get("claim_text") or "")
    # source_paths 只是文件级线索：仅在缺少 evidence_ids 时使用，且只匹配与 Claim 文本
    # 有实际对应的事实，避免把同一 README 下的无关事实（其它测试条件/来源）都挂到该 Claim。
    if not matched:
        path_candidates = [
            fact
            for fact in facts_list
            if str(fact.get("source_file_path") or "")
            and str(fact.get("source_file_path") or "")
            in {str(path) for path in (result.get("source_paths") or [])}
        ]
        scored: list[tuple[float, dict]] = []
        for fact in path_candidates:
            fact_text = str(fact.get("fact_text") or "")
            excerpt = str(fact.get("source_excerpt") or "")
            if claim_supported_by_text(fact, claim_text) or (
                excerpt and (excerpt in claim_text or claim_text in excerpt)
            ):
                scored.append((10.0, fact))
                continue
            overlap = len(
                _subject_keywords(claim_text) & _subject_keywords(f"{fact_text} {excerpt}")
            )
            if overlap:
                scored.append((float(overlap), fact))
        if scored:
            matched.append(max(scored, key=lambda item: item[0])[1])
    claim_type = str(result.get("claim_type") or "UNKNOWN")
    declared = str(result.get("declared_claim_type") or claim_type)
    best = max(
        matched,
        key=lambda f: (
            str(f.get("verification_status") or "") == "VERIFIED",
            fact_evidence_strength(f) == "implementation",
            fact_has_benchmark_provenance(f),
            len(str(f.get("fact_text") or "")),
        ),
        default=None,
    )
    original_fact = (
        str((best or {}).get("fact_text") or (best or {}).get("source_excerpt") or "").strip()
        or str(result.get("original_fact") or "").strip()
        or claim_text
    )
    fact_source = (
        "；".join(
            item for item in dict.fromkeys(_format_fact_source(f) for f in matched)
            if item
        )
        or str(result.get("fact_source") or "").strip()
    )
    evidence_types = {
        str(f.get("evidence_type") or "").upper()
        for f in matched
        if f.get("evidence_type")
    }
    provenance_text = f"{claim_text} {original_fact} {fact_source}"
    is_readme_claim = bool(
        result.get("is_readme_claim")
        or claim_type == "SOURCE_CLAIM"
        or declared == "SOURCE_CLAIM"
        or any(
            fact_claim_type_hint(f) == "SOURCE_CLAIM"
            or str(f.get("evidence_type") or "").upper() in ("README", "DOCUMENTATION", "BLOG")
            for f in matched
        )
        or any(marker in provenance_text for marker in ("README", "项目文档", "项目自述", "项目声称", "官方说明"))
    )
    benchmark_present = any(fact_has_benchmark_provenance(f) for f in matched)
    is_measured_result = bool(
        benchmark_present
        and (claim_type == "MEASURED_RESULT" or declared == "MEASURED_RESULT")
    )
    # README/文档证据即使模型声明 MEASURED_RESULT，没有 benchmark 也不能算实测
    if benchmark_present and claim_type in ("DIRECT_FACT", "MEASURED_RESULT"):
        is_measured_result = True
    is_inference = bool(
        result.get("is_inference")
        or claim_type in ("INFERENCE", "OPINION", "UNKNOWN")
        or result.get("hedging_required")
    )
    existing_conditions = result.get("test_conditions") or []
    test_conditions = _extract_test_conditions(matched, existing_conditions)
    domains = _conclusion_domains(claim_text)
    limitations: list[str] = []
    for gap in result.get("evidence_gaps") or []:
        if str(gap).strip() and str(gap).strip() not in limitations:
            limitations.append(str(gap).strip())
    if is_readme_claim:
        limitations.append("来源为 README/项目文档自述，不等同于用户侧或独立验证")
    if is_inference:
        limitations.append("当前只能作为推断/待验证结论，必须保留不确定性措辞")
    if (
        (is_measured_result or "performance" in domains or "resource" in domains)
        and not benchmark_present
    ):
        limitations.append("缺少可复核的 Benchmark 原始出处")
    if (is_measured_result or "performance" in domains) and not test_conditions:
        limitations.append("素材未记录测试环境、数据规模或负载等测试条件")
    if "security" in domains:
        limitations.append("方案设计不等同于安全审计或安全测试验证")
    if "mechanism_detail" in domains:
        limitations.append("具体机制实现超出当前素材可确认范围")
    if "time_scope" in domains:
        limitations.append("窗口出现/启动时间不等同于索引完成或项目就绪")
    if domains & {"rarity", "universality"}:
        limitations.append("缺少同类项目横向对比，不能推导稀有性或普遍性")
    if result.get("background_knowledge"):
        limitations.append("技术常识仅作为背景，不等同于本项目实测")
    if not matched:
        limitations.append("未定位到可核验的原始事实来源")
    limitations = list(dict.fromkeys(item for item in limitations if item))[:10]
    qualification = {
        "original_fact": original_fact,
        "fact_source": fact_source,
        "is_readme_claim": is_readme_claim,
        "is_source_claim": bool(claim_type == "SOURCE_CLAIM" or is_readme_claim),
        "is_measured_result": is_measured_result,
        "is_inference": is_inference,
        "test_conditions": test_conditions,
        "has_test_conditions": bool(test_conditions),
        "unverified_limitations": limitations,
        "matched_fact_ids": [str(f.get("fact_id") or "") for f in matched],
        "matched_evidence_types": sorted(evidence_types),
    }
    result.update({
        "original_fact": original_fact,
        "fact_source": fact_source,
        "is_readme_claim": is_readme_claim,
        "is_measured_result": is_measured_result,
        "is_inference": is_inference,
        "test_conditions": test_conditions,
        "has_test_conditions": bool(test_conditions),
        "unverified_limitations": limitations,
        "semantic_qualification": qualification,
    })
    return result


def verify_claim(claim: dict, facts: list[dict], *, sources: list[dict] | None = None) -> dict:
    """确定性核查单条 Claim：重判类型/状态，补齐证据来源，记录证据缺口。"""
    result = dict(claim or {})
    claim_text = str(result.get("claim_text") or "")
    declared = str(result.get("declared_claim_type") or result.get("claim_type") or "UNKNOWN")
    ctype = normalize_claim_type(result.get("claim_type") or declared, claim_text=claim_text)
    result["claim_type"] = ctype
    result["declared_claim_type"] = declared
    gaps = list(result.get("evidence_gaps") or [])

    by_id = {str(f.get("fact_id") or ""): f for f in (facts or []) if isinstance(f, dict)}
    matched: list[dict] = []
    for evidence_id in result.get("evidence_ids") or []:
        eid = str(evidence_id)
        fact = by_id.get(eid)
        if fact is None:
            gaps.append(f"证据 {eid} 不在已核验事实清单中")
            continue
        matched.append(fact)

    source_ids = list(result.get("source_ids") or [])
    source_paths = list(result.get("source_paths") or [])
    reasoning_parts: list[str] = []
    for fact in matched:
        prov = fact_evidence_provenance(fact)
        if prov["source_id"] and prov["source_id"] not in source_ids:
            source_ids.append(prov["source_id"])
        for path in prov["source_paths"]:
            if path not in source_paths:
                source_paths.append(path)
        locator = (
            prov["source_path_lines"] or prov["readme_lines"] or prov["release"]
            or prov["api_data"] or prov["doc_url"] or prov["location"]
        )
        if locator:
            reasoning_parts.append(f"{prov['evidence_type']} {locator}")
    result["source_ids"] = source_ids
    result["source_paths"] = source_paths

    supported: list[dict] = []
    partial: list[dict] = []
    for fact in matched:
        fact_text = str(fact.get("fact_text") or "")
        ok, ratio = claim_supported_by_text(claim_text, fact_text)
        fact_status = str(fact.get("verification_status") or "UNVERIFIED")
        if ok and fact_status in ("VERIFIED", "PARTIALLY_VERIFIED"):
            supported.append(fact)
        elif ratio >= 0.4 and fact_status in ("VERIFIED", "PARTIALLY_VERIFIED"):
            partial.append(fact)

    conflicted = [f for f in matched if f.get("verification_status") == "CONFLICTED"]
    status = "UNVERIFIED"
    confidence = 0.0
    note = str(result.get("uncertainty_note") or "")
    reasoning = str(result.get("reasoning") or "")

    if conflicted:
        result["claim_type"] = "CONFLICT"
        status = "CONFLICTED"
        confidence = 0.5
        note = note or "不同来源存在冲突，不能作为确定结论"
        reasoning = f"关联事实存在来源冲突：{conflicted[0].get('fact_text', '')[:60]}"
    elif ctype == "SOURCE_CLAIM":
        # 模型已明确标为项目/README/文档自述：保留 SOURCE_CLAIM，不误降为 UNKNOWN；
        # 有可定位来源时算部分核实，但仍不能当作已验证的独立事实。
        strong = [f for f in matched if f.get("verification_status") == "VERIFIED"]
        if matched and (strong or supported or partial):
            status = "PARTIALLY_VERIFIED" if strong else "UNVERIFIED"
            confidence = 0.55 if status == "PARTIALLY_VERIFIED" else 0.3
            reasoning = "项目/文档自述：" + ("；".join(reasoning_parts[:2]) or "已关联素材中的来源")
            if not strong:
                gaps.append("SOURCE_CLAIM 仅关联到未完全核实的事实来源")
        else:
            status = "UNVERIFIED"
            confidence = 0.2
            note = note or "当前素材不足以确认这条项目/文档自述"
            if matched:
                gaps.append("SOURCE_CLAIM 缺少可定位的已核实来源")
            reasoning = reasoning or "项目/文档自述，尚未定位到可核实来源"
    elif ctype == "MEASURED_RESULT" and matched:
        # 实测结论硬门槛：只要有关联证据就执行（不要求整句完全命中，避免漏判），
        # 源码实现不能充当「测量数据」，只有 Benchmark/Release 原始出处才算实测。
        strong = [f for f in matched if f.get("verification_status") == "VERIFIED"]
        benchmark = [f for f in strong if fact_has_benchmark_provenance(f)]
        if benchmark:
            status = "VERIFIED"
            confidence = 0.85
            reasoning = "实测结论有可定位的 Benchmark 出处：" + "；".join(reasoning_parts[:2])
        else:
            strengths = {fact_evidence_strength(f) for f in matched}
            if "implementation" in strengths:
                # 只有源码实现、没有测量过程/基准出处：属于技术推断，不能伪装成实测
                result["claim_type"] = "INFERENCE"
                status = "UNVERIFIED"
                confidence = 0.4
                note = note or "只有源码实现、没有可定位的测量过程或基准出处，不能作为当前项目实测结果"
                gaps.append("MEASURED_RESULT 缺少 Benchmark 原始出处，仅有源码实现，降级为技术推断")
                result["hedging_required"] = True
                reasoning = "模型声明为实测结果，但证据仅有实现代码、无基准出处，降级为技术推断"
            elif matched and strengths <= {"documentation", "structural"}:
                result["claim_type"] = "SOURCE_CLAIM"
                status = "PARTIALLY_VERIFIED" if strong else "UNVERIFIED"
                confidence = 0.5 if strong else 0.2
                note = note or "当前素材不足以确认实测结论：缺少 Benchmark 原始出处或可定位测量条件"
                gaps.append("MEASURED_RESULT 缺少 Benchmark 原始出处")
                reasoning = "模型声明为实测结果，但证据无可追溯的基准出处，降级为项目/作者声称"
            else:
                result["claim_type"] = "UNKNOWN"
                status = "UNVERIFIED"
                confidence = 0.2
                note = note or "没有可定位的实测证据，不能作为当前项目实测结果"
                gaps.append("MEASURED_RESULT 缺少 Benchmark 原始出处")
                reasoning = "模型声明为实测结果，但没有可定位的测量证据"
    elif supported and ctype == "DIRECT_FACT":
        strong = [f for f in supported if f.get("verification_status") == "VERIFIED"]
        if not strong:
            result["claim_type"] = "UNKNOWN"
            note = note or "当前素材不足以确认这条直接事实"
            gaps.append("DIRECT_FACT 没有 VERIFIED 级直接证据")
            reasoning = "仅部分证据命中，不能按直接事实陈述"
        else:
            direct = [
                f for f in strong
                if fact_claim_type_hint(f) in ("DIRECT_FACT", "MEASURED_RESULT")
            ]
            if not direct:
                result["claim_type"] = "SOURCE_CLAIM"
                status = "PARTIALLY_VERIFIED"
                confidence = 0.55
                note = note or "证据来自 README/文档/作者文章，属于项目作者自己的描述"
                reasoning = "证据仅为项目自述，降级为 SOURCE_CLAIM：" + "；".join(reasoning_parts[:2])
            else:
                status = "VERIFIED"
                confidence = 0.9
                reasoning = "直接证据：" + "；".join(reasoning_parts[:2])
    elif ctype in ("INFERENCE", "OPINION"):
        result["hedging_required"] = True
        status = "UNVERIFIED"
        confidence = min(max(float(result.get("confidence") or 0), 0.2), 0.4)
        reasoning = reasoning or "推断/观点不属于已验证事实，必须明确标注为推断或作者判断"
        if partial:
            reasoning += "；存在部分证据支持但不足以证实"
        if not _has_hedge(f"{claim_text} {note}"):
            gaps.append("推断/观点缺少不确定性措辞")
    else:
        result["claim_type"] = "UNKNOWN"
        status = "UNVERIFIED"
        confidence = min(float(result.get("confidence") or 0), 0.2)
        note = note or "当前素材不足以确认"
        reasoning = reasoning or "没有可定位的明确证据支撑该结论"

    # 证据范围越界：基础能力证据不能证明「完整/流畅/所有」等更强结论
    if declared in EVIDENCE_REQUIRED_TYPES:
        evidence_text = " ".join(str(f.get("source_excerpt") or "") for f in matched)
        overreach = [m for m in OVERREACH_MARKERS if m in claim_text and m not in evidence_text]
        if overreach:
            gaps.append("结论范围超出证据（证据未提及：" + "、".join(overreach[:3]) + "）")
            if status == "VERIFIED":
                result["claim_type"] = "SOURCE_CLAIM"
                status = "PARTIALLY_VERIFIED"
                confidence = min(confidence, 0.55)
                note = note or "证据仅支持基础能力，不足以证明完整/流畅等更强结论"

    # 相关性/归因未经核实：不得把因果写成确定事实
    if any(marker in claim_text for marker in CAUSAL_MARKERS):
        has_causal_evidence = any(
            f.get("fact_type") in ("performance", "numeric")
            and fact_has_benchmark_provenance(f)
            for f in matched
        )
        if not has_causal_evidence:
            gaps.append("相关性/归因缺少 Benchmark 证据，不能写成确定因果")
            if result["claim_type"] in ("DIRECT_FACT", "UNKNOWN"):
                result["claim_type"] = "INFERENCE"
                status = "UNVERIFIED"
                confidence = min(confidence, 0.4)
                note = note or "从现有素材只能看到相关性，因果归因仍待验证"
                result["hedging_required"] = True

    # ---- 技术结论严格证据边界：性能归因/因果关系/架构优势/资源消耗 ----
    domains = _conclusion_domains(claim_text)
    result["conclusion_domain"] = "|".join(sorted(domains)) if domains else ""
    # 技术 Claim 分类只反映结论内容，不反映证据充分性。用「声明类型/原始正文」
    # 计算，避免被前面的证据降级（DIRECT_FACT→UNKNOWN/INFERENCE）误归为推断。
    technical_type = classify_technical_claim(
        {
            "claim_text": claim_text,
            "claim_type": str(result.get("declared_claim_type") or ctype),
            "conclusion_domain": "|".join(sorted(domains)) if domains else "",
            "is_readme_claim": result.get("is_readme_claim"),
        },
        declared=str(result.get("declared_technical_claim_type") or ""),
        facts=matched,
    )
    result["technical_claim_type"] = technical_type
    strengths = [fact_evidence_strength(f) for f in matched]
    benchmark_present = any(fact_has_benchmark_provenance(f) for f in matched)
    evidence_full = " ".join(
        f"{f.get('fact_text') or ''} {f.get('source_excerpt') or ''} {f.get('source_title') or ''}"
        for f in matched
    ).lower()
    preview_evidence = any(m in evidence_full or m in claim_text.lower() for m in PREVIEW_MARKERS)
    background = any(m in claim_text for m in COMMON_KNOWLEDGE_MARKERS)
    result["background_knowledge"] = background
    result["derivation_record"] = {}

    # (a) 仅凭文件名/模块注释/crate 拆分，不能推导性能/并行/架构优势
    if (
        domains & {"performance", "architecture", "resource"}
        and matched
        and strengths
        and all(s in ("structural", "none") for s in strengths)
    ):
        status, confidence = _downgrade_to_inference(
            result, gaps, status, confidence,
            "仅凭文件名/模块注释/crate 拆分不能推导性能、并行或架构优势，需源码实现或实测基准",
            "证据仅为文件/模块/注释层面的结构信息，不能支撑性能、并行或架构结论",
        )
        if reasoning:
            reasoning += "；"
        reasoning += "结构性证据不足以推导性能/架构结论，降级为技术推断"

    # (b) Preview/实验性 API 不能推导具体内存节省比例
    if "resource" in domains and _numbers(claim_text) and preview_evidence:
        status, confidence = _downgrade_to_inference(
            result, gaps, status, confidence,
            "Preview/实验性 API 不能推导具体内存节省比例，需稳定版实测数据",
            "插件 API 尚处 Preview/实验性阶段，无法据其推导具体内存节省数值",
        )

    # (c) 性能结论/资源消耗收益缺少测量数据：实现代码与无证据都不能充当实测
    resource_benefit = "resource" in domains and (
        any(m in claim_text for m in BENEFIT_MARKERS) or "节省" in claim_text or "消耗" in claim_text
    )
    if ("performance" in domains or resource_benefit) and not benchmark_present and (
        _numbers(claim_text)
        or any(m in claim_text for m in BENEFIT_MARKERS)
        or "causality" in domains
    ):
        if result["claim_type"] == "UNKNOWN" or (
            result["claim_type"] in ("DIRECT_FACT", "MEASURED_RESULT")
            and (not matched or "implementation" in strengths)
        ):
            status, confidence = _downgrade_to_inference(
                result, gaps, status, confidence,
                "性能归因/资源消耗结论缺少可定位的测量数据与基准出处，不能作为已证实结论",
                "当前只有实现代码或未定位证据，性能/资源数值只能作为推断，需补充实测数据",
            )
            if "实测数据" not in reasoning and "推断" not in reasoning:
                reasoning = (f"{reasoning}；" if reasoning else "") + "缺少实测数据，降级为技术推断"

    # (d) CPU 时间/墙钟时间/内存等数值推导：记录计算过程与原始数据来源
    if "derivation" in domains:
        raw_sources = [
            locator for f in matched
            for locator in [_provenance_locator(f)]
            if locator
        ]
        calc_text = f"{claim_text} {reasoning}"
        chain_ok = any(m in calc_text for m in DERIVATION_MARKERS) and any(
            m in calc_text for m in ("原始", "数据", "测量", "公式", "计算", "换算", "估算", "推导")
        )
        prov_ok = bool(raw_sources)
        result["derivation_record"] = {
            "raw_data_sources": raw_sources[:6],
            "calculation_process": calc_text.strip()[:240] if chain_ok else "",
            "recorded": bool(prov_ok and chain_ok),
        }
        if not (prov_ok and chain_ok):
            status, confidence = _downgrade_to_inference(
                result, gaps, status, confidence,
                "CPU/墙钟/内存数值推导缺少计算过程与原始数据来源",
                "数值推导必须写明原始测量值、换算步骤与数据出处，否则只能作为推断",
            )
            result["reasoning"] = (
                f"{reasoning}；数值推导需补齐计算过程与原始数据来源"
                if reasoning else "数值推导需补齐计算过程与原始数据来源"
            )
            reasoning = str(result["reasoning"])

    # (e) 技术常识只能作为背景解释，不能伪装成当前项目的实测结果
    if (
        background
        and domains & {"performance", "resource"}
        and any(m in claim_text for m in PROJECT_MEASURED_MARKERS)
        and not benchmark_present
    ):
        status, confidence = _downgrade_to_inference(
            result, gaps, status, confidence,
            "技术常识只能作为背景解释，不能伪装成当前项目的实测结果；需提供本项目实测数据",
            "通用技术常识与本项目实测结论混写，缺少本项目测量数据，降级为技术推断",
        )

    # (f) 安全保证：技术方案（沙箱/隔离/协议）不能直接推导产品级安全结论。
    # 只有明确的安全审计/测试证据（benchmark 出处或 implementation 级源码）才允许保留。
    if "security" in domains:
        has_security_evidence = any(
            marker in evidence_full for marker in SECURITY_EVIDENCE_MARKERS
        )
        if not has_security_evidence:
            status, confidence = _downgrade_to_inference(
                result, gaps, status, confidence,
                "安全/隔离保证缺少安全审计或测试证据，不能由技术方案直接推导产品安全结论",
                "技术方案本身（如沙箱/隔离）不等于产品安全保证，降级为推断，需保留措辞",
            )
            note = note or "方案层设计不能作为产品安全保证，需明确标注为推断并说明边界"

    # (g) 成熟度：README/技术方案描述不能升级成「成熟产品/生产可用/经过实际验证」
    if "maturity" in domains and result["claim_type"] in (
        "DIRECT_FACT", "MEASURED_RESULT", "SOURCE_CLAIM", "UNKNOWN"
    ):
        status, confidence = _downgrade_to_inference(
            result, gaps, status, confidence,
            "成熟度结论缺少独立验证证据，不能把 README/技术方案描述写成成熟产品能力",
            "项目自述或方案描述不等于已验证的产品成熟度，降级为推断",
        )
        note = note or "项目文档/技术方案不能直接证明成熟度或生产可用性"

    # (h) 稀有性/跨项目对比：从复现入口等方案细节推导「同类项目不多见」缺少横向证据
    if "rarity" in domains:
        status, confidence = _downgrade_to_inference(
            result, gaps, status, confidence,
            "跨项目稀有性/领先性比较缺少同类项目横向证据，不能从复现入口等方案细节推导",
            "单一项目的方案细节不能支撑「同类项目少见/领先」结论，降级为推断",
        )
        note = note or "当前素材没有同类项目对比数据，稀有性判断只能作为作者推断"

    # (i) 机制细节补全：即使命中了宽泛事实，没有机制证据也不能补充具体实现
    # （例如素材只说「热缓存窗口启动 0.9 秒」，不能推出「第二次打开」）。
    if "mechanism_detail" in domains:
        mechanism_supported = any(
            marker in evidence_full for marker in MECHANISM_DETAIL_MARKERS
        )
        if not mechanism_supported:
            status, confidence = _downgrade_to_inference(
                result, gaps, status, confidence,
                "无证据的技术解释禁止补充具体实现细节（如把机制名解释成具体行为）",
                "具体机制细节没有证据来源，只能保留现象描述并使用保留措辞，不能当作已证实实现",
            )
            note = note or "当前素材不足以确认这一具体机制实现，请勿补充实现细节"

    # (j) README/项目自述不能升级为「已实际验证/成熟产品能力」
    if any(marker in claim_text for marker in VERIFICATION_CLAIM_MARKERS) and matched:
        documentation_only = all(
            fact_claim_type_hint(f) == "SOURCE_CLAIM"
            or fact_evidence_strength(f) in ("documentation", "structural")
            for f in matched
        )
        if documentation_only and not benchmark_present:
            status, confidence = _downgrade_to_inference(
                result, gaps, status, confidence,
                "README/项目自述不等于实际验证，不能写成已验证或成熟产品能力",
                "项目文档或 README 声称只能作为项目自述，需标注尚未独立验证",
            )
            note = note or "README/项目文档自述不能作为源码验证或实测确认"

    # (k) 窗口出现/打开时间不能直接写成项目索引完成/可检索时间
    if _confuses_window_and_readiness(claim_text, evidence_full) or "time_scope" in domains:
        if "time_scope" not in domains:
            domains.add("time_scope")
            result["conclusion_domain"] = "|".join(sorted(domains))
        if _confuses_window_and_readiness(claim_text, evidence_full) or not _has_explicit_negative_status(claim_text):
            status, confidence = _downgrade_to_inference(
                result, gaps, status, confidence,
                "把窗口出现/打开时间当作项目索引完成或可检索时间，缺少就绪时间证据",
                "窗口出现/启动耗时与索引完成/项目就绪时间不是同一口径，需保留限定或补充就绪测量",
            )
            note = note or "当前素材没有给出项目索引完成/可检索时间，不能与窗口出现时间混同"

    # (l) README/项目自述/用户侧验证声明：没有独立验证证据时不得写成已验证
    if any(marker in claim_text for marker in VERIFICATION_CLAIM_MARKERS):
        independent = any(
            fact_evidence_strength(f) == "implementation"
            or fact_has_benchmark_provenance(f)
            or str(f.get("evidence_type") or "").upper() in ("SOURCE_CODE", "RELEASE", "ISSUE")
            for f in matched
        )
        if not independent:
            status, confidence = _downgrade_to_inference(
                result, gaps, status, confidence,
                "README/项目自述或用户侧验证声明缺少独立源码/测试证据，不能写成已验证",
                "项目自述不等于用户侧实际验证，需标注尚未独立验证或补充验证证据",
            )
            note = note or "README/项目文档自述不能作为用户侧验证或实测确认"

    # (m) 跨文章类型公共技术事实规则：按分类检查证据要求。
    # 这里只补证据缺口与必要的推断措辞要求，不改变既有 claim_type/status
    # 判定；带证据边界（hedge / 否定 / 来源限定）的分析不会被判为错误。
    if technical_type in TECHNICAL_CLAIM_TYPES:
        tech_gaps = check_technical_evidence_requirements(
            result, matched, technical_claim_type=technical_type
        )
        req = TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS[technical_type]
        if tech_gaps:
            message = f"{req['rule']}：{req['message']}"
            if message not in gaps:
                gaps.append(message)
        if "unhedged" in " ".join(tech_gaps) or "unsupported" in " ".join(tech_gaps):
            result["hedging_required"] = True
            if not _has_hedge(f"{claim_text} {note}"):
                note = note or "该技术结论缺少证据边界，需标注为推断/待验证或补充证据"

    result["verification_status"] = status
    result["confidence"] = round(float(confidence), 2)
    result["uncertainty_note"] = note
    result["reasoning"] = reasoning
    result["evidence_gaps"] = list(dict.fromkeys(gaps))
    return attach_semantic_qualification(result, matched, sources=sources)


def _template(text: str) -> str:
    return _NUM_TOKEN_RE.sub("{N}", re.sub(r"\s+", "", text or ""))


def detect_claim_conflicts(
    claims: list[dict], content: str = "", *, facts: list[dict] | None = None
) -> list[dict]:
    """整篇 Claim 矛盾检测：返回带 kind/位置/建议的冲突列表。"""
    ordered = list(claims or [])

    def _position(claim: dict) -> int:
        try:
            value = int(claim.get("position", -1))
        except (TypeError, ValueError):
            return 10**9
        return value if value >= 0 else 10**9

    ordered.sort(key=_position)
    conflicts: list[dict] = []
    seen: set[str] = set()

    def add(kind: str, ids: list[str], message: str, suggestion: str, excerpt: str = "") -> None:
        key = f"{kind}|{'|'.join(ids)}|{message[:40]}"
        if key in seen:
            return
        seen.add(key)
        conflicts.append({
            "kind": kind,
            "claim_ids": ids,
            "message": message,
            "suggestion": suggestion,
            "excerpt": excerpt[:160],
        })

    # 1) 前后结论冲突：先说未知/推断，后面又写成确定；或同一功能不同状态
    for index, earlier in enumerate(ordered):
        for later in ordered[index + 1:]:
            if not _same_subject(earlier, later):
                continue
            ids = [str(earlier.get("claim_id") or ""), str(later.get("claim_id") or "")]
            if _is_uncertain(earlier) and _is_certain(later):
                add(
                    "uncertainty_then_certainty", ids,
                    f"前文「{str(earlier.get('claim_text') or '')[:40]}」标注尚未确认，后文却作为确定结论陈述",
                    "删除后文的具体结论，或降级为「从现有实现来看…仍待验证」",
                    str(later.get("claim_text") or ""),
                )
            e_text = str(earlier.get("claim_text") or "")
            l_text = str(later.get("claim_text") or "")
            e_positive = any(m in e_text for m in IMPLEMENTED_MARKERS)
            e_negative = any(m in e_text for m in NEGATIVE_STATUS_MARKERS)
            l_positive = any(m in l_text for m in IMPLEMENTED_MARKERS)
            l_negative = any(m in l_text for m in NEGATIVE_STATUS_MARKERS)
            if (e_positive and l_negative) or (e_negative and l_positive):
                add(
                    "status_conflict", ids,
                    f"同一对象前后状态描述冲突：{e_text[:36]} / {l_text[:36]}",
                    "统一为同一状态；未核实的能力不得写成已实现",
                    l_text,
                )

    # 2) 数值/单位/对象不一致（同一句式模板但数值不同）
    groups: dict[str, list[dict]] = {}
    for claim in ordered:
        text = str(claim.get("claim_text") or "")
        template = _template(text)
        if "{N}" not in template:
            continue
        groups.setdefault(template, []).append(claim)
    for _template_key, items in groups.items():
        seen_values: dict[str, dict] = {}
        for item in items:
            values = tuple(sorted(_numbers(str(item.get("claim_text") or ""))))
            signature = "|".join(values)
            if not signature:
                continue
            other = seen_values.get(signature)
            if other is None:
                seen_values[signature] = item
                continue
            if str(other.get("claim_id")) == str(item.get("claim_id")):
                continue
            add(
                "value_inconsistency",
                [str(other.get("claim_id") or ""), str(item.get("claim_id") or "")],
                f"同一指标的数值不一致：{str(other.get('claim_text') or '')[:36]} / {str(item.get('claim_text') or '')[:36]}",
                "核对单位与原始出处，统一数值或标注来源差异",
                str(item.get("claim_text") or ""),
            )

    by_id = {str(f.get("fact_id") or ""): f for f in (facts or []) if isinstance(f, dict)}
    for claim in ordered:
        text = str(claim.get("claim_text") or "")
        cid = str(claim.get("claim_id") or "")
        evidence_text = " ".join(
            str(by_id[e].get("source_excerpt") or "")
            for e in (claim.get("evidence_ids") or []) if e in by_id
        )
        evidence_text += " " + " ".join(
            str(by_id[e].get("fact_text") or "")
            for e in (claim.get("evidence_ids") or []) if e in by_id
        )

        # 3) 计划/路线图写成已实现（明确写「规划中/尚未实现/不支持」时不误报）
        if (
            any(m in text for m in ROADMAP_MARKERS)
            and any(m in text for m in IMPLEMENTED_MARKERS)
            and not _has_explicit_negative_status(text)
        ):
            add(
                "roadmap_as_done", [cid],
                f"把计划/路线图内容写成已实现：{text[:50]}",
                "改为「计划支持/尚在路线图中」，不要写成已实现功能",
                text,
            )
        elif any(m in evidence_text for m in ROADMAP_MARKERS) and claim.get("declared_claim_type") in EVIDENCE_REQUIRED_TYPES:
            add(
                "roadmap_as_done", [cid],
                f"证据来自路线图/计划描述，却写成确定结论：{text[:50]}",
                "标注为项目计划，或删除该结论",
                text,
            )

        # 4) 协议/理论能力写成产品能力
        if (
            any(m in text for m in PROTOCOL_MARKERS)
            and any(m in text for m in PRODUCT_MARKERS)
            and not any(str(p).endswith((".py", ".ts", ".tsx", ".js", ".go", ".rs", ".java"))
                        for p in (claim.get("source_paths") or []))
        ):
            add(
                "protocol_as_product", [cid],
                f"把协议/设计能力写成产品已实现能力：{text[:50]}",
                "改写成「协议允许…但当前素材不足以确认产品已实现」，或提供源码证据",
                text,
            )

        # 5) 相关性写成因果；性能解释无出处
        if any(m in text for m in CAUSAL_MARKERS) and not any(
            by_id[e].get("fact_type") in ("performance", "numeric")
            and fact_has_benchmark_provenance(by_id[e])
            for e in (claim.get("evidence_ids") or []) if e in by_id
        ):
            add(
                "correlation_as_causation", [cid],
                f"相关性/归因被写成确定因果，且缺少 Benchmark 原始出处：{text[:50]}",
                "改为「可能相关/仍需验证」，不要给出确定归因",
                text,
            )

        # 6) 推断/观点写成确定结论（明确写限制/规划/不支持的不算确定结论）
        if (
            claim.get("claim_type") in ("INFERENCE", "OPINION", "UNKNOWN")
            and any(m in text for m in CERTAINTY_MARKERS)
            and not _has_hedge(text)
            and not _has_explicit_negative_status(text)
        ):
            add(
                "uncertainty_then_certainty", [cid],
                f"推断/观点缺少不确定性措辞：{text[:50]}",
                "使用「从现有实现来看」「这可能意味着」「仍待验证」等措辞",
                text,
            )

    # 内容未提供 Claim 标注时，仍可对正文做兜底矛盾检测（供质量服务使用）
    if not ordered and content:
        # 兜底只扫前 80 句：长文不在这里做 O(n²) 关键词比对
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(content) if s.strip()][:80]
        for index, earlier in enumerate(sentences):
            for later in sentences[index + 1:]:
                if not any(m in earlier for m in UNCERTAINTY_MARKERS):
                    continue
                if not _same_subject({"claim_text": earlier}, {"claim_text": later}):
                    continue
                if any(m in later for m in CERTAINTY_MARKERS) and not _has_hedge(later):
                    add(
                        "uncertainty_then_certainty", [],
                        f"前文标注未核实，后文却给出确定结论：{later[:50]}",
                        "删除后文具体结论或改为不确定性措辞",
                        later,
                    )
                    break
    return conflicts[:40]


def derive_claims_from_content(content: str, facts: list[dict] | None = None) -> list[dict]:
    """无模型 Claim 标注时的确定性兜底：从正文句子生成候选 Claim。"""
    claims: list[dict] = []
    facts = facts or []
    for line_no, line in enumerate((content or "").split("\n"), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "```", ">", "- [")):
            continue
        for sentence in _SENTENCE_SPLIT_RE.split(stripped):
            sentence = sentence.strip()
            if len(sentence) < 10 or sentence.startswith("```"):
                continue
            has_number = bool(_numbers(sentence))
            has_capability = any(m in sentence for m in CERTAINTY_MARKERS)
            if not (has_number or has_capability):
                continue
            matched: list[dict] = []
            for fact in facts:
                fact_text = str(fact.get("fact_text") or "")
                supported, ratio = claim_supported_by_text(sentence, fact_text)
                if supported or ratio >= 0.6:
                    matched.append(fact)
            best = max(
                matched,
                key=lambda f: (f.get("verification_status") == "VERIFIED", len(str(f.get("fact_text") or ""))),
                default=None,
            )
            declared = fact_claim_type_hint(best) if best else "UNKNOWN"
            claims.append(
                coerce_claim(
                    {
                        "claim_id": f"claim-derived-{len(claims) + 1}",
                        "claim_text": sentence,
                        "claim_type": declared,
                        "evidence_ids": [str(best.get("fact_id") or "")] if best else [],
                        "excerpt": sentence[:120],
                        "reasoning": f"确定性从正文第 {line_no} 行提取（heuristic）",
                    },
                    0,
                    content,
                )
            )
            if len(claims) >= 30:
                return claims
    return claims


def build_claim_report(
    content: str,
    raw_claims: list[dict] | None,
    facts: list[dict] | None = None,
    sources: list[dict] | None = None,
    *,
    derived: bool = False,
) -> dict:
    """核查全部 Claim：覆盖率、未验证结论、冲突检测、措辞违规、告警。"""
    facts = facts or []
    raw = raw_claims or []
    if not raw and derived:
        raw = derive_claims_from_content(content, facts)
    claims = [
        verify_claim(coerce_claim(item, index, content), facts, sources=sources)
        for index, item in enumerate(raw, start=1)
        if isinstance(item, (dict, str))
    ]
    conflicts = detect_claim_conflicts(claims, content, facts=facts)

    important = [c for c in claims if c.get("declared_claim_type") in EVIDENCE_REQUIRED_TYPES]
    evidence_ok = [c for c in important if c.get("verification_status") == "VERIFIED"]
    evidence_coverage = round(len(evidence_ok) / len(important), 3) if important else 1.0
    with_evidence = [
        c for c in claims if c.get("verification_status") in ("VERIFIED", "PARTIALLY_VERIFIED")
    ]
    coverage_ratio = round(len(with_evidence) / len(claims), 3) if claims else 1.0

    unverified: list[dict] = []
    for claim in claims:
        needs = claim.get("declared_claim_type") in EVIDENCE_REQUIRED_TYPES
        insufficient = claim.get("verification_status") != "VERIFIED" and (
            needs or claim.get("claim_type") in ("UNKNOWN", "CONFLICT")
        )
        if not insufficient:
            continue
        reason = "；".join(claim.get("evidence_gaps") or []) or claim.get("reasoning") or "证据不足"
        unverified.append({
            "claim_id": claim.get("claim_id"),
            "claim_text": claim.get("claim_text"),
            "claim_type": claim.get("claim_type"),
            "declared_claim_type": claim.get("declared_claim_type"),
            "verification_status": claim.get("verification_status"),
            "conclusion_domain": claim.get("conclusion_domain") or "",
            "background_knowledge": bool(claim.get("background_knowledge")),
            "derivation_record": claim.get("derivation_record") or {},
            "semantic_qualification": claim.get("semantic_qualification") or {},
            "original_fact": claim.get("original_fact") or "",
            "fact_source": claim.get("fact_source") or "",
            "is_readme_claim": bool(claim.get("is_readme_claim")),
            "is_measured_result": bool(claim.get("is_measured_result")),
            "is_inference": bool(claim.get("is_inference")),
            "test_conditions": list(claim.get("test_conditions") or []),
            "unverified_limitations": list(claim.get("unverified_limitations") or []),
            "reason": reason[:240],
            "source_paths": claim.get("source_paths"),
            "line": (str(claim.get("excerpt") or "")[:80] or claim.get("claim_text") or ""),
        })

    certainty_violations = [
        {
            "claim_id": c.get("claim_id"),
            "claim_text": c.get("claim_text"),
            "claim_type": c.get("claim_type"),
            "reason": "推断/观点/未知结论使用了确定性措辞，或缺少不确定性措辞",
        }
        for c in claims
        if c.get("claim_type") in ("INFERENCE", "OPINION", "UNKNOWN")
        and any(m in str(c.get("claim_text") or "") for m in CERTAINTY_MARKERS)
        and not _has_hedge(str(c.get("claim_text") or ""))
        and not _has_explicit_negative_status(str(c.get("claim_text") or ""))
    ]

    type_counts = Counter(str(c.get("claim_type")) for c in claims)
    status_counts = Counter(str(c.get("verification_status")) for c in claims)
    warnings: list[str] = []
    if important and len(evidence_ok) < len(important):
        warnings.append(
            f"Claim 检查：{len(important) - len(evidence_ok)}/{len(important)} 条重要结论缺少明确证据"
        )
    if conflicts:
        warnings.append(f"Claim 冲突检测：发现 {len(conflicts)} 处前后矛盾/归因问题")
    if certainty_violations:
        warnings.append(f"Claim 表述：{len(certainty_violations)} 处推断或观点未使用不确定性措辞")

    return {
        "claims": claims,
        "claims_total": len(claims),
        "important_claims": len(important),
        "evidence_confirmed_claims": len(evidence_ok),
        "evidence_coverage_ratio": evidence_coverage,
        "coverage_ratio": coverage_ratio,
        "claim_type_counts": dict(type_counts),
        "verification_status_counts": dict(status_counts),
        "unverified_claims": unverified,
        "conflicts": conflicts,
        "certainty_violations": certainty_violations,
        "warnings": warnings,
        "heuristic": bool(derived),
        "summary": (
            f"Claim {len(claims)} 条，重要结论 {len(important)} 条，"
            f"证据覆盖 {len(evidence_ok)}/{len(important)}，"
            f"冲突 {len(conflicts)} 处，未验证重要结论 {len(unverified)} 条"
        ),
    }


def claim_aware_snapshot_check(
    original: str,
    revised: str,
    facts: list[dict],
    claim_report: dict,
) -> tuple[bool, list[str], list[str]]:
    """修订事实保护：放行「证据不足结论」的删除/降调，严格禁止新增无来源事实。

    返回 (是否通过, 失败列表, 警告列表)。
    """
    passed, failures, warnings = compare_snapshots(
        extract_snapshot(original), extract_snapshot(revised)
    )
    droppable: set[str] = set()
    for item in claim_report.get("unverified_claims") or []:
        droppable |= _numbers(str(item.get("claim_text") or ""))
    for fact in facts or []:
        if fact.get("verification_status") in ("UNVERIFIED", "CONFLICTED"):
            droppable |= _numbers(str(fact.get("fact_text") or ""))

    new_failures: list[str] = []
    new_warnings: list[str] = list(warnings)
    for failure in failures:
        if not failure.startswith("数字丢失:"):
            new_failures.append(failure)
            continue
        token = failure.split(":", 1)[-1].strip()
        if token in droppable:
            new_warnings.append(f"按 Claim 检查放行删除无依据数字：{token}")
        else:
            new_failures.append(failure)

    allowed_new: set[str] = set()
    for fact in facts or []:
        allowed_new |= _numbers(
            f"{fact.get('fact_text') or ''} {fact.get('source_excerpt') or ''}"
        )
    allowed_new |= _numbers(original)
    for warning in new_warnings:
        if not warning.startswith("新增数字（请人工确认）:"):
            continue
        added = [
            t.strip()
            for t in re.split(r"[、,，]\s*", warning.split(":", 1)[-1])
            if t.strip()
        ]
        unexpected = [t for t in added if t not in allowed_new]
        # 该条警告整体升级/降级
        new_warnings.remove(warning)
        if unexpected:
            new_failures.append("修订新增无来源事实（数字）：" + "、".join(unexpected[:8]))
        else:
            new_warnings.append("修订新增数字已由事实清单/原文支持：" + "、".join(added[:8]))
    return (not new_failures), new_failures, new_warnings


def recheck_revision_claims(
    *,
    original_content: str,
    revised_content: str,
    before_claims: list[dict] | None,
    revised_claims_raw: list[dict] | None,
    facts: list[dict] | None,
    sources: list[dict] | None,
    before_report: dict | None = None,
    derived: bool = False,
) -> dict:
    """质量修订 / DeAI 后重跑 Claim 检查：禁止新事实，检测回归，返回是否放行。

    `derived=True` 用于模型不产出 Claim 的阶段（如去 AI 味）：从修订后正文
    确定性提取候选结论，捕捉改写过程引入的未验证因果/性能/架构结论。
    """
    facts = facts or []
    before_report = before_report or {}
    if revised_claims_raw:
        after_claims = [coerce_claim(item, i, revised_content) for i, item in enumerate(revised_claims_raw, 1)]
    else:
        # 模型未提供修订后 Claim：按原文片段重新锚定，仍可检测删除/降调与回归
        after_claims = []
        for item in before_claims or []:
            excerpt = str(item.get("excerpt") or item.get("claim_text") or "")
            if excerpt and excerpt in revised_content:
                anchored = coerce_claim(item, len(after_claims) + 1, revised_content)
                anchored["declared_claim_type"] = str(
                    item.get("declared_claim_type") or item.get("claim_type") or "UNKNOWN"
                )
                after_claims.append(anchored)

    report = build_claim_report(revised_content, after_claims, facts, sources, derived=derived)
    original_numbers = _numbers(_strip_markdown_numbering(original_content))
    allowed_numbers = original_numbers.copy()
    for fact in facts:
        allowed_numbers |= _numbers(
            _strip_markdown_numbering(
                f"{fact.get('fact_text') or ''} {fact.get('source_excerpt') or ''}"
            )
        )
    introduced_numbers = sorted(
        _numbers(_strip_markdown_numbering(revised_content)) - allowed_numbers
    )

    introduced_claims: list[dict] = []
    original_sentences = set(re.sub(r"\s+", "", original_content).split("。"))
    for claim in report["claims"]:
        text = str(claim.get("claim_text") or "")
        if not text or re.sub(r"\s+", "", text) in original_sentences:
            continue
        if claim.get("verification_status") not in ("VERIFIED", "PARTIALLY_VERIFIED"):
            introduced_claims.append({
                "claim_id": claim.get("claim_id"),
                "claim_text": text[:160],
                "claim_type": claim.get("claim_type"),
                "uncertainty_note": claim.get("uncertainty_note") or "",
                "conclusion_domain": claim.get("conclusion_domain") or "",
                "reason": "修订后新增的结论未在原文/事实清单中出现",
            })

    # 新增结论里，涉及性能归因/因果/架构/资源/推导的属于高风险：这类结论必须可定位到
    # 证据；若已明确改写为带不确定性措辞的推断，则属于「降级为推断」的合规处理。
    risky_domains = {
        "performance", "architecture", "resource", "causality", "derivation",
        "security", "maturity", "rarity", "mechanism_detail", "time_scope",
        "verification", "universality",
    }
    introduced_risky_claims = [
        item for item in introduced_claims
        if set(str(item.get("conclusion_domain") or "").split("|")) & risky_domains
        and not (
            item.get("claim_type") in ("INFERENCE", "OPINION")
            and _has_hedge(
                f"{item.get('claim_text') or ''} {item.get('uncertainty_note') or ''}"
            )
        )
    ]

    # 修订中被删除的「证据不足」结论：before 报告里已标记为未验证，必须放行删除
    guard_report = dict(report)
    guard_report["unverified_claims"] = list(report.get("unverified_claims") or []) + list(
        before_report.get("unverified_claims") or []
    )
    passed, guard_failures, guard_warnings = claim_aware_snapshot_check(
        original_content, revised_content, facts, guard_report
    )
    before_conflicts = len(before_report.get("conflicts") or [])
    before_unverified = len(before_report.get("unverified_claims") or [])
    regressions: list[str] = []
    if guard_failures:
        regressions.append("事实保护：" + "；".join(guard_failures[:3]))
    if introduced_numbers:
        regressions.append("修订引入新数字：" + "、".join(introduced_numbers[:8]))
    if introduced_risky_claims:
        regressions.append(
            "改写引入未经核实的因果/性能/架构结论："
            + "；".join(str(item.get("claim_text") or "") for item in introduced_risky_claims[:3])
        )
    if len(report["conflicts"]) > before_conflicts:
        regressions.append(f"冲突数由 {before_conflicts} 增至 {len(report['conflicts'])}")
    if len(report["unverified_claims"]) > before_unverified:
        regressions.append(f"未验证结论由 {before_unverified} 增至 {len(report['unverified_claims'])}")

    return {
        "rerun": True,
        "report": report,
        "introduced_claims": introduced_claims[:10],
        "introduced_risky_claims": introduced_risky_claims[:10],
        "introduced_numbers": introduced_numbers[:20],
        "fact_guard_failures": guard_failures,
        "fact_guard_warnings": guard_warnings,
        "regressions": regressions,
        "passed": not regressions,
        "blocked": bool(regressions),
    }


def detect_risky_deai_introductions(
    original: str, revised: str, facts: list[dict] | None = None
) -> dict:
    """去 AI 味单段守卫：检测改写引入的新数字 / 未核实的因果性能架构结论。

    与 FactSnapshot 互补：FactSnapshot 检查「数字是否丢失」，这里检查「改写是否
    新增了原文与事实清单之外的数字，或新增了缺少证据的因果/性能/架构结论」。
    """
    facts = facts or []
    original_clean = _strip_markdown_numbering(original)
    revised_clean = _strip_markdown_numbering(revised)
    allowed_numbers = _numbers(original_clean)
    for fact in facts:
        allowed_numbers |= _numbers(f"{fact.get('fact_text') or ''} {fact.get('source_excerpt') or ''}")
    introduced_numbers = sorted(_numbers(revised_clean) - allowed_numbers)

    original_sentences = [
        re.sub(r"\s+", "", s) for s in _SENTENCE_SPLIT_RE.split(original_clean) if s.strip()
    ]
    original_sentence_set = set(original_sentences)
    risky_domains = {
        "performance", "architecture", "resource", "causality", "derivation",
        # 事实分层：安全/成熟度/稀有性/机制细节/时间口径/验证声明同样属于高风险改写领域
        "security", "maturity", "rarity", "mechanism_detail", "time_scope",
        "verification", "universality",
    }
    original_risky = [
        (sentence, _conclusion_domains(sentence))
        for sentence in original_sentences
        if _conclusion_domains(sentence) & risky_domains
    ]
    introduced_risky: list[dict] = []
    introduced_causal: list[dict] = []
    for sentence in _SENTENCE_SPLIT_RE.split(revised_clean):
        text = sentence.strip()
        if not text:
            continue
        normalized = re.sub(r"\s+", "", text)
        if normalized in original_sentence_set:
            continue
        domains = _conclusion_domains(text)
        if not (domains & risky_domains):
            continue
        sentence_numbers = _numbers(text)
        # 同主题、同数字的口径改写属于润色；只有引入新数字或把原数字挪到新结论时才拦截。
        rephrased = any(
            (domains & original_domains)
            and _same_subject({"claim_text": original_text}, {"claim_text": text})
            and (not sentence_numbers or sentence_numbers <= allowed_numbers)
            for original_text, original_domains in original_risky
        )
        if sentence_numbers:
            if not rephrased or (sentence_numbers - allowed_numbers):
                introduced_risky.append({
                    "sentence": text[:160],
                    "domains": sorted(domains),
                })
            continue
        # 无数字的因果/性能/架构结论：若原文已有同主题句子，视为改写；否则视为新结论
        if not rephrased:
            introduced_causal.append({
                "sentence": text[:160],
                "domains": sorted(domains),
            })

    return {
        "blocked": bool(introduced_numbers or introduced_risky or introduced_causal),
        "introduced_numbers": introduced_numbers[:12],
        "introduced_risky": introduced_risky[:6],
        "introduced_causal": introduced_causal[:6],
    }
