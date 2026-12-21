"""跨文章类型公共技术事实规则（确定性，无模型调用）。

单一事实来源：无论文章类型（project_recommendation / deep_analysis /
github_deep_dive / technical / tutorial / 未知类型），以下 10 条技术事实边界、
9 类技术 Claim 分类与证据要求都生效；文章类型专属的结构、编辑与 Claim 数量
策略仍由 article_types.py / 各阶段 Prompt 分支负责，不在这里重复。

本模块提供：
- `COMMON_TECHNICAL_FACT_RULES`：10 条公共规则（id / 标题 / 检查点 / 风险措辞）；
- `TECHNICAL_CLAIM_TYPES`：9 类技术 Claim 及每类的证据要求；
- `render_common_technical_rules()`：注入所有审查 / 修订 Prompt 的可复用片段；
- `classify_technical_claim()`：把 Claim 确定性归类到 9 类之一；
- `check_technical_evidence_requirements()`：按类型检查证据要求，返回证据缺口；
- `detect_technical_fact_violations()`：从正文检测 10 条规则的典型违规。

设计约束：
- 不把全部推断判为错误：带 hedge / 明确否定 / 已有对应证据的技术分析必须放行；
- 只用确定性规则，离线可单测；
- 不 import pipeline.claims / technical_review，避免循环依赖。
"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.pipeline.fact_evidence import (
    fact_evidence_strength,
    fact_has_benchmark_provenance,
)

# ---------------------------------------------------------------------------
# 一、10 条跨文章类型公共技术事实规则
# ---------------------------------------------------------------------------

COMMON_TECHNICAL_FACT_RULES: tuple[dict[str, str], ...] = (
    {
        "id": "R1",
        "title": "技术架构推断必须有证据",
        "check": "技术架构/分层/模块/插件化等推断是否有源码、官方文档或实现证据，"
                 "不能只凭目录名、crate 拆分、依赖声明或命名推断架构能力",
        "violation": "用文件夹名/依赖名/命名推断架构，却没有源码或文档落点",
    },
    {
        "id": "R2",
        "title": "性能数据必须被正确解释",
        "check": "性能数字是否保留指标定义、测试环境、负载/样本条件，"
                 "不同口径（冷启动/热缓存、峰值/均值、CPU 时间/墙钟）不能混为一谈",
        "violation": "把某口径的性能数字解释成另一口径的结论",
    },
    {
        "id": "R3",
        "title": "测试指标不能混淆",
        "check": "CPU Ready / CPU 时间 / 墙钟时间 / 窗口出现时间 / 索引就绪时间"
                 "是否保持各自定义，不能互相替代或等同",
        "violation": "把 CPU Ready 说成索引/分析/插件初始化全部完成，"
                     "或把 CPU 时间直到 Ready 说成双方完成了同样的工作",
    },
    {
        "id": "R4",
        "title": "单次 Benchmark 不能推导普遍性能结论",
        "check": "是否从单次/单场景 Benchmark 推导「所有场景」「普遍」「必然」的性能结论；"
                 "跨规模、跨设备、跨版本的推广必须标注为推断",
        "violation": "从一个测试样本推出普遍性能优势或必然的性能瓶颈",
    },
    {
        "id": "R5",
        "title": "README 自述不是独立验证事实",
        "check": "是否把项目 README / 作者自述 / 文档声称写成已独立验证的事实；"
                 "来源限定必须保留",
        "violation": "README 声称被写成「已验证」「实测确认」「成熟产品能力」",
    },
    {
        "id": "R6",
        "title": "技术设计不等于安全/稳定性/成熟度保证",
        "check": "是否把沙箱、隔离、协议设计、模块拆分直接推导为安全性、稳定性或成熟度保证；"
                 "这类结论需要权限/隔离/运行时实现或审计证据",
        "violation": "WebAssembly 沙箱保证插件崩溃不会影响宿主；设计上稳定所以成熟可靠",
    },
    {
        "id": "R7",
        "title": "理论推测不能写成实际实现",
        "check": "是否把「理论上」「按设计」「如果实现」的机制写成项目已经实现的确定性描述；"
                 "机制名不能在没有证据时被解释成具体实现",
        "violation": "把「暖缓存」直接解释成「第二次打开」，把设计意图写成已落地实现",
    },
    {
        "id": "R8",
        "title": "单实例数据不能线性外推",
        "check": "是否把单个实例/单台设备的 USS、内存、CPU 占用直接线性乘以多开项目数或低配设备；"
                 "外推必须有共享开销、缓存、缩放模型或实测依据",
        "violation": "单个 IDE 实例的 USS 直接乘以多开项目数量",
    },
    {
        "id": "R9",
        "title": "语言/运行时/内存管理机制不能被错误解释",
        "check": "是否误读编程语言、运行时与内存管理：例如「Rust 没有 GC，因此所有内存分配都在编译期确定」；"
                 "GC 缺席不等于所有分配静态确定，JVM 也不是所有性能差距的唯一原因",
        "violation": "从「无 GC」推导「全部内存分配在编译期确定」，"
                     "把 JVM 说成所有性能差距的主要原因",
    },
    {
        "id": "R10",
        "title": "元数据不能证明架构能力",
        "check": "是否从 GitHub Topics、目录名称、依赖声明推导未经证实的架构能力；"
                 "Topics 是标签，不是实现证据",
        "violation": "GitHub Topics 可以证明项目使用某种具体架构",
    },
)

# ---------------------------------------------------------------------------
# 二、9 类技术 Claim 分类与证据要求
# ---------------------------------------------------------------------------

TECHNICAL_CLAIM_TYPES: tuple[str, ...] = (
    "BENCHMARK_METRIC",
    "ARCHITECTURE_FACT",
    "SOURCE_CODE_FACT",
    "DOCUMENTATION_CLAIM",
    "TECHNICAL_INFERENCE",
    "PERFORMANCE_CAUSALITY",
    "SECURITY_CLAIM",
    "RESOURCE_EXTRAPOLATION",
    "AUTHOR_OPINION",
)

# 用于 Prompt 的中文说明（每类一条，供片段渲染）
TECHNICAL_CLAIM_TYPE_LABELS: dict[str, str] = {
    "BENCHMARK_METRIC": "Benchmark 指标/测试口径结论（CPU Ready、延迟、吞吐、QPS 等）",
    "ARCHITECTURE_FACT": "架构事实（分层、插件化、模块职责、调用链）",
    "SOURCE_CODE_FACT": "源码事实（具体文件/函数/实现行为）",
    "DOCUMENTATION_CLAIM": "文档/项目自述声称（README、官方文档、作者说法）",
    "TECHNICAL_INFERENCE": "技术分析/推断（基于证据的推断，必须标注不确定性）",
    "PERFORMANCE_CAUSALITY": "性能因果（A 导致 B 性能变化）",
    "SECURITY_CLAIM": "安全/隔离/稳定性结论",
    "RESOURCE_EXTRAPOLATION": "资源外推（单实例→多实例/低配设备）",
    "AUTHOR_OPINION": "作者观点/判断（无证据要求，但不得伪装成事实）",
}

# 每类证据要求：required=必须满足的证据信号；rule=未满足时的缺口代码
TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS: dict[str, dict[str, Any]] = {
    "BENCHMARK_METRIC": {
        "required": ("指标定义", "测试环境", "测试条件/负载/样本"),
        "rule": "benchmark_context_missing",
        "message": "Benchmark 指标必须保留指标定义、测试环境与测试条件（负载/样本/口径）",
    },
    "ARCHITECTURE_FACT": {
        "required": ("具体源码路径或官方文档",),
        "rule": "architecture_evidence_missing",
        "message": "架构事实必须能对应具体源码或文档，不能只凭 Topics/目录名/依赖声明",
    },
    "SOURCE_CODE_FACT": {
        "required": ("源码文件路径 + 行号 + 逐字摘录",),
        "rule": "source_code_locator_missing",
        "message": "源码事实必须给出具体文件路径、行号与逐字摘录",
    },
    "DOCUMENTATION_CLAIM": {
        "required": ("来源限定（README/文档/作者声称）",),
        "rule": "documentation_claim_upgraded",
        "message": "文档自述必须保留来源限定，不能写成已独立验证的事实",
    },
    "TECHNICAL_INFERENCE": {
        "required": ("不确定性措辞",),
        "rule": "technical_inference_unhedged",
        "message": "技术推断允许保留，但必须明确标注为推测并说明证据边界",
    },
    "PERFORMANCE_CAUSALITY": {
        "required": ("实现证据或实验/实测依据",),
        "rule": "performance_causality_unsupported",
        "message": "性能因果必须有实现或实验依据，不能由语言/运行时/命名直接推导",
    },
    "SECURITY_CLAIM": {
        "required": ("权限/隔离/运行时实现证据或安全审计",),
        "rule": "security_claim_unsupported",
        "message": "安全性结论必须有权限、隔离和运行时实现证据，设计本身不等于保证",
    },
    "RESOURCE_EXTRAPOLATION": {
        "required": ("缩放模型/共享开销说明或实测依据",),
        "rule": "resource_extrapolation_unsupported",
        "message": "单实例资源数据不能线性外推到多实例或低配设备，需给出依据",
    },
    "AUTHOR_OPINION": {
        "required": ("明确标为作者判断",),
        "rule": "author_opinion_as_fact",
        "message": "作者观点可以保留，但不得包装成已验证事实",
    },
}

# ---------------------------------------------------------------------------
# 确定性检测信号
# ---------------------------------------------------------------------------

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")

# 8 条 OpenIDEA 固定样例对应的违规检测：每组内 marker 全部命中才触发。
_VIOLATION_PATTERNS: tuple[dict[str, Any], ...] = (
    {
        "rule": "runtime_memory_allocation_misinterpretation",
        "technical_claim_type": "TECHNICAL_INFERENCE",
        "message": "「没有 GC」不等于所有内存分配都在编译期确定，属于运行时/内存管理机制误读",
        "groups": (
            ("Rust", "rust", "没有 GC", "无 GC", "无垃圾回收", "no gc"),
            ("编译期", "所有内存分配", "全部内存分配", "都在编译期", "静态确定"),
        ),
    },
    {
        "rule": "performance_causality_overreach",
        "technical_claim_type": "PERFORMANCE_CAUSALITY",
        "message": "把 JVM / 语言运行时说成所有性能差距的主要原因缺少实现或实验依据",
        "groups": (
            ("JVM", "jvm", "Java 虚拟机"),
            ("所有性能差距", "全部性能差距", "性能差距的主要", "主要原因", "根本原因是"),
        ),
    },
    {
        "rule": "benchmark_metric_confusion",
        "technical_claim_type": "BENCHMARK_METRIC",
        "message": "CPU Ready / CPU 时间是特定指标，不能等同于索引、分析、插件初始化完成或双方工作量相同",
        "groups": (
            ("CPU Ready", "cpu ready", "CPU 时间", "cpu time"),
            ("代表", "意味着", "等于", "说明", "直到"),
            ("索引", "分析", "插件", "初始化", "全部完成", "同样的工作", "相同的工作"),
        ),
    },
    {
        "rule": "sandbox_security_guarantee_without_evidence",
        "technical_claim_type": "SECURITY_CLAIM",
        "message": "WebAssembly / 沙箱是隔离机制，不等于保证插件崩溃不会影响宿主",
        "groups": (
            ("WebAssembly", "wasm", "沙箱", "sandbox"),
            ("保证", "确保", "不会影响", "不会导致", "不会崩溃", "不会波及", "限制在", "被限制在"),
            ("插件", "宿主", "崩溃", "安全", "内核进程"),
        ),
    },
    {
        "rule": "sandbox_resource_cost_claim",
        "technical_claim_type": "PERFORMANCE_CAUSALITY",
        "message": "插件沙箱的加载/执行资源成本需要测量或实现证据，不能写成「相对可控」",
        "groups": (
            ("WebAssembly", "wasm", "沙箱", "sandbox"),
            ("资源成本", "资源消耗", "内存占用", "cpu 占用", "开销", "成本"),
            ("可控", "更低", "很小", "忽略", "可以接受", "更省"),
        ),
    },
    {
        "rule": "device_memory_extrapolation",
        "technical_claim_type": "RESOURCE_EXTRAPOLATION",
        "message": "把单实例资源数据推演到多开项目/笔记本可用内存属于无测量依据的资源外推",
        "groups": (
            ("2011 MB", "169 MB", "内存上限", "交换分区", "逼近内存", "可用内存", "同时打开"),
            ("同时打开", "个项目", "项目就会", "多个实例", "多开"),
            ("内存", "MB", "GB", "交换"),
        ),
    },
    {
        "rule": "low_spec_device_memory_inference",
        "technical_claim_type": "RESOURCE_EXTRAPOLATION",
        "message": "把单实例内存占用推演到低配设备/4GB 机器是否流畅，缺少低配设备实测依据",
        "groups": (
            ("低配设备", "低配机器", "低配", "4 GB", "4GB", "这类设备"),
            ("2011 MB", "169 MB", "内存", "USS"),
            ("GC 停顿", "交换", "只剩", "流畅", "卡顿", "一半"),
        ),
    },
    {
        "rule": "unsupported_performance_causality_direct_result",
        "technical_claim_type": "PERFORMANCE_CAUSALITY",
        "message": "把 CPU/退出耗时/内存差距说成「架构差异的直接结果」缺少实现或实验依据",
        "groups": (
            ("直接结果", "直接原因", "根本原因", "主要原因", "唯一原因"),
            ("架构差异", "语言选择", "Rust", "JVM", "原生编译", "运行时"),
            ("性能", "耗时", "CPU", "内存", "退出", "启动"),
        ),
    },
    {
        "rule": "unsupported_performance_origin_claim",
        "technical_claim_type": "PERFORMANCE_CAUSALITY",
        "message": "把性能/资源效率优势归因于语言或架构选择，缺少可追溯的 Benchmark 或实验依据",
        "groups": (
            ("性能优势", "性能提升", "速度优势", "资源效率优势", "快的原因", "性能差距"),
            ("来自", "源于", "归功于", "归因于", "主要是因为", "都是", "直接结果"),
            ("Rust", "JVM", "架构", "内核", "运行时", "语言"),
        ),
    },
    {
        "rule": "runtime_overhead_attribution",
        "technical_claim_type": "PERFORMANCE_CAUSALITY",
        "message": "把 JVM/JIT/GC 等运行时开销写成启动性能差距的主要原因/大头，缺少实测归因依据",
        "groups": (
            ("JVM", "JIT", "类加载", "GC", "垃圾回收", "运行时开销"),
            ("大头", "主要来源", "根源", "决定性", "全部原因", "主要原因"),
            ("启动", "性能", "内存", "CPU", "耗时", "资源", "差距"),
        ),
    },
    {
        "rule": "topics_as_architecture_evidence",
        "technical_claim_type": "ARCHITECTURE_FACT",
        "message": "GitHub Topics 是项目标签，不能揭示技术栈组成、架构或实现依赖",
        "groups": (
            ("Topics", "topics", "GitHub 标签", "GitHub Topics"),
            ("揭示", "说明", "表明", "意味着", "证明", "看出", "反映"),
            ("架构", "技术栈", "混合特征", "组成", "依赖", "生态"),
        ),
    },
    {
        "rule": "plugin_performance_causality_unsupported",
        "technical_claim_type": "PERFORMANCE_CAUSALITY",
        "message": "「插件通信必然产生明显性能瓶颈」缺少实现或实测依据，应标为推断",
        "groups": (
            ("插件通信", "WebAssembly", "wasm", "插件"),
            ("必然", "一定", "肯定", "无可避免"),
            ("性能瓶颈", "瓶颈", "性能开销", "性能损失"),
        ),
    },
    {
        "rule": "resource_linear_extrapolation",
        "technical_claim_type": "RESOURCE_EXTRAPOLATION",
        "message": "单实例 USS 不能直接乘以多开项目数量，需要缩放模型或实测依据",
        "groups": (
            ("USS", "RSS", "PSS", "单个实例", "单实例", "单个 IDE"),
            ("乘以", "直接乘", "线性", "外推", "倍增"),
            ("多开", "多个项目", "项目数量", "实例数", "低配"),
        ),
    },
    {
        "rule": "architecture_from_metadata",
        "technical_claim_type": "ARCHITECTURE_FACT",
        "message": "GitHub Topics / 标签 / 目录名不是架构实现证据，不能证明项目使用某种具体架构",
        "groups": (
            ("Topics", "topics", "标签", "目录名称", "依赖声明"),
            ("证明", "说明", "表明", "可以看出", "意味着"),
            ("架构", "微内核", "插件化", "分层", "解耦"),
        ),
    },
)

# hedge / 否定 / 来源限定：命中任一即视为「有证据边界的分析」，不判违规。
_HEDGE_MARKERS = (
    "可能", "推测", "推断", "如果", "若", "按设计", "设计上", "理论上", "预计",
    "未必", "尚", "未核实", "待验证", "待核实", "不足以确认", "尚不能确定",
    "从现有", "据称", "据项目", "作者认为", "不一定", "不代表", "不等于",
    "不能把", "不能将", "不应", "不可", "并非", "不是", "无法确认", "无法据此",
    "不能据此", "并不能", "尚未", "未验证", "不能证明", "区分", "没有证据",
    "缺少", "仍需", "仍待", "有待", "取决于", "通常", "一般来说",
)

# 正向证据：命中时说明正文已给出对应证据，放行。
_POSITIVE_EVIDENCE_MARKERS = (
    "安全审计", "渗透测试", "sandbox escape", "沙箱逃逸", "威胁模型", "threat model",
    "权限隔离", "运行时隔离", "capability", "seccomp", "namespace",
    "Benchmark", "benchmark", "基准测试", "测试环境", "实测数据", "缩放模型",
    "共享开销", "横向对比", "源码实现", "逐字摘录", "调用链",
)

# 指标定义 / 环境 / 条件的判定信号
_METRIC_NAME_MARKERS = (
    "延迟", "吞吐", "QPS", "TPS", "CPU 时间", "CPU Ready", "墙钟", "启动时间",
    "响应时间", "P95", "P99", "耗时", "ms", "秒", "倍", "%",
)
_ENVIRONMENT_MARKERS = (
    "测试环境", "机器", "核", "单机", "集群", "节点", "版本", "commit", "数据集",
    "样本", "100 个节点", "8 核", "数据规模", "平台",
)
_CONDITION_MARKERS = (
    "热缓存", "冷启动", "预热", "条件", "负载", "并发", "默认配置", "样本量",
    "两次", "第二次", "首次", "预热", "压力下", "输入规模",
)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _has_any(text: str, markers: tuple[str, ...] | list[str] | set[str]) -> bool:
    lowered = str(text or "").lower()
    compact = re.sub(r"\s+", "", lowered)
    for marker in markers:
        value = str(marker).lower()
        if value in lowered or re.sub(r"\s+", "", value) in compact:
            return True
    return False


def _sentences(content: str) -> list[str]:
    result: list[str] = []
    for part in _SENTENCE_SPLIT_RE.split(str(content or "")):
        text = part.strip().strip("#*- ").strip()
        if len(text) >= 8:
            result.append(text)
    return result


# ---------------------------------------------------------------------------
# 可复用 Prompt 片段
# ---------------------------------------------------------------------------

def render_common_technical_rules() -> str:
    """渲染注入所有审查/修订 Prompt 的公共技术事实规则片段。

    返回纯文本（非 Jinja 模板），由 stages.py 通过 ``common_technical_rules``
    变量传入 quality_review / quality_revise 模板。所有文章类型使用同一片段，
    类型专属结构与 Claim 数量策略仍由各自的 Prompt 分支决定。
    """
    lines = [
        "【跨文章类型公共技术事实规则（所有文章类型都适用，不因类型从简而豁免）】",
        "先按以下 10 条检查技术事实边界，再把违反项写进 issues；"
        "本段规则对所有文章类型共同生效，类型专属的结构与编辑要求见后文。",
    ]
    for rule in COMMON_TECHNICAL_FACT_RULES:
        lines.append(f"{rule['id']} {rule['title']}：{rule['check']}。")
    lines.append("")
    lines.append("【技术 Claim 分类（跨文章类型统一，写入每条 Claim 的 technical_claim_type）】")
    for ctype in TECHNICAL_CLAIM_TYPES:
        lines.append(f"- {ctype}：{TECHNICAL_CLAIM_TYPE_LABELS[ctype]}")
    lines.append("- NONE：不属于技术结论（如纯编辑/结构问题）")
    lines.append("")
    lines.append("【各类 Claim 的证据要求】")
    for ctype in TECHNICAL_CLAIM_TYPES:
        req = TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS[ctype]
        lines.append(f"- {ctype}：{req['message']}；必需：{'、'.join(req['required'])}。")
    lines.extend([
        "",
        "【判定边界（不要把所有推断都判为错误）】",
        "- 有源码/文档/实测证据、或使用「从现有实现来看/可能/按设计/仍待验证」等不确定性措辞的技术分析，"
        "允许保留为 TECHNICAL_INFERENCE，只需写清证据边界，不要求删除；",
        "- 明确否定或划清边界的表述（如「不能把 CPU Ready 当成索引完成」「README 未给出就绪时间」）不算违规；",
        "- 作者观点标为 AUTHOR_OPINION，个人判断可以保留，但不得包装成已验证事实；",
        "- 同一条技术事实边界不因文章类型是项目推荐、深度分析或教程而放宽。",
    ])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Claim 分类与证据要求
# ---------------------------------------------------------------------------

def classify_technical_claim(
    claim: dict,
    *,
    declared: str = "",
    facts: list[dict] | None = None,
) -> str:
    """把 Claim 确定性归类到 9 类技术 Claim 之一，NONE 表示非技术结论。

    模型声明只作为提示：声明值合法且不与正文/证据明显冲突时保留；否则按
    正文与证据信号重判。纯推断/观点优先于结构关键词，避免把「推断某架构」
    误标成 ARCHITECTURE_FACT。
    """
    text = str(claim.get("claim_text") or "")
    claim_type = str(claim.get("claim_type") or "")
    declared = str(declared or claim.get("technical_claim_type") or "").upper()
    domain = str(claim.get("conclusion_domain") or "")
    domains = set(domain.split("|"))
    facts_list = [f for f in (facts or []) if isinstance(f, dict)]

    # 1) 显式声明且合法：保留（模型声明 + 领域不冲突）。
    type_signals = {
        "BENCHMARK_METRIC": ("benchmark", "指标", "延迟", "吞吐", "QPS", "CPU 时间", "CPU Ready"),
        "ARCHITECTURE_FACT": (
            "架构", "分层", "模块", "插件化", "解耦", "微内核", "调用链",
            "采集层", "索引层", "服务层", "层组成", "层与", "层之间",
        ),
        "SOURCE_CODE_FACT": ("源码", "函数", "调用", "实现", ".py", ".ts", ".go", ".rs"),
        "DOCUMENTATION_CLAIM": ("README", "文档", "项目声称", "作者声称", "官方"),
        "TECHNICAL_INFERENCE": ("推断", "推测", "可能", "如果", "从现有", "按设计"),
        "PERFORMANCE_CAUSALITY": ("因此", "导致", "归功于", "主要", "性能提升", "性能下降"),
        "SECURITY_CLAIM": ("安全", "隔离", "沙箱", "稳定", "成熟", "保证"),
        "RESOURCE_EXTRAPOLATION": ("USS", "内存", "乘以", "多开", "外推", "线性", "低配"),
        "AUTHOR_OPINION": ("我认为", "作者认为", "值得", "建议", "读者"),
    }
    if declared in TECHNICAL_CLAIM_TYPES:
        if declared in ("AUTHOR_OPINION", "TECHNICAL_INFERENCE") or _has_any(
            text, type_signals[declared]
        ):
            return declared
    # 模型声明的 claim_type 为 DIRECT_FACT 时，按正文内容信号分类（不受证据
    # 降级影响）：一条「沙箱保证」结论即使因缺证据被降为 INFERENCE，内容仍是安全结论。
    if claim_type in ("DIRECT_FACT", "MEASURED_RESULT", "UNKNOWN", "INFERENCE", "") and declared in (
        "DIRECT_FACT", "MEASURED_RESULT", "UNKNOWN", "INFERENCE", ""
    ):
        pass  # 继续按下面的正文/领域信号判定，不提前用状态型分支拦截

    # 2) 状态型 Claim 优先：文档声称 / 推断 / 观点。
    if claim_type == "OPINION" or _has_any(text, ("作者认为", "我认为", "个人判断", "值得试")):
        return "AUTHOR_OPINION"
    if (
        claim_type in ("INFERENCE", "UNKNOWN")
        or _has_any(text, ("推断", "推测", "可能", "从现有", "按设计", "理论上"))
        or "causality" in domains
        and not _has_any(text, ("必然", "一定", "证明"))
    ):
        return "TECHNICAL_INFERENCE"
    if claim.get("is_readme_claim") or claim_type == "SOURCE_CLAIM" or _has_any(
        text, ("README", "项目文档", "项目自述", "作者声称", "官方文档")
    ):
        return "DOCUMENTATION_CLAIM"

    # 3) 领域与正文信号。
    if "security" in domains or _has_any(text, type_signals["SECURITY_CLAIM"]):
        return "SECURITY_CLAIM"
    if "resource" in domains or _has_any(text, type_signals["RESOURCE_EXTRAPOLATION"]):
        return "RESOURCE_EXTRAPOLATION"
    # 显式因果措辞：即使没有 benchmark 指标词，也属于性能因果类。
    if _has_any(text, ("因此", "导致", "归功于", "主要原因", "性能瓶颈")) and _has_any(
        text, ("性能", "速度", "延迟", "吞吐", "快", "提升", "下降", "瓶颈", "40%")
    ):
        return "PERFORMANCE_CAUSALITY"
    if "performance" in domains or _has_any(text, type_signals["BENCHMARK_METRIC"]):
        if _has_any(text, ("因此", "导致", "归功于", "主要原因", "性能提升", "性能下降", "瓶颈")):
            return "PERFORMANCE_CAUSALITY"
        return "BENCHMARK_METRIC"
    if "architecture" in domains or _has_any(text, type_signals["ARCHITECTURE_FACT"]):
        return "ARCHITECTURE_FACT"
    # 源码事实必须有源码信号；仅凭 fact 带路径不足以归类（README 也带路径）。
    if _has_any(text, type_signals["SOURCE_CODE_FACT"]):
        return "SOURCE_CODE_FACT"
    if any(
        str(f.get("source_file_path") or "").lower().endswith(
            (".py", ".ts", ".tsx", ".js", ".go", ".rs", ".java", ".cpp", ".c")
        )
        for f in facts_list
    ) and claim_type in ("DIRECT_FACT", "MEASURED_RESULT"):
        return "SOURCE_CODE_FACT"
    return "NONE"


def check_technical_evidence_requirements(
    claim: dict,
    facts: list[dict] | None,
    *,
    technical_claim_type: str = "",
) -> list[str]:
    """按技术 Claim 类型检查证据要求，返回缺口代码列表（不修改 Claim）。"""
    ctype = str(
        technical_claim_type or claim.get("technical_claim_type") or ""
    ).upper()
    if ctype not in TECHNICAL_CLAIM_TYPES:
        return []
    text = str(claim.get("claim_text") or "")
    facts_list = [f for f in (facts or []) if isinstance(f, dict)]
    claim_type = str(claim.get("claim_type") or "")
    status = str(claim.get("verification_status") or "")
    gaps: list[str] = []

    if ctype == "BENCHMARK_METRIC":
        if not _has_any(text, _METRIC_NAME_MARKERS) and not any(
            fact_has_benchmark_provenance(f) for f in facts_list
        ):
            gaps.append("benchmark_metric_definition_missing")
        if not _has_any(text, _ENVIRONMENT_MARKERS) and not any(
            _has_any(
                f"{f.get('fact_text') or ''} {f.get('source_excerpt') or ''}",
                _ENVIRONMENT_MARKERS,
            )
            for f in facts_list
        ):
            gaps.append("benchmark_environment_missing")
        if not _has_any(text, _CONDITION_MARKERS) and not any(
            _has_any(
                f"{f.get('fact_text') or ''} {f.get('source_excerpt') or ''}",
                _CONDITION_MARKERS,
            )
            for f in facts_list
        ):
            gaps.append("benchmark_conditions_missing")

    elif ctype == "ARCHITECTURE_FACT":
        has_locator = any(
            str(f.get("source_file_path") or "")
            and fact_evidence_strength(f) in ("implementation", "structural")
            for f in facts_list
        ) or any(
            str(f.get("source_url") or "")
            and str(f.get("evidence_type") or "").upper() in ("DOCUMENTATION", "RELEASE")
            for f in facts_list
        )
        if not has_locator and not _has_any(text, ("源码", "实现", "行号", "调用链")):
            gaps.append("architecture_evidence_missing")

    elif ctype == "SOURCE_CODE_FACT":
        if not any(
            str(f.get("source_file_path") or "") and str(f.get("source_excerpt") or "")
            for f in facts_list
        ):
            gaps.append("source_code_locator_missing")

    elif ctype == "DOCUMENTATION_CLAIM":
        if claim_type in ("DIRECT_FACT", "MEASURED_RESULT") and status == "VERIFIED":
            gaps.append("documentation_claim_upgraded")
        if not _has_any(text, ("README", "文档", "自述", "声称", "据项目", "官方")):
            gaps.append("documentation_source_qualifier_missing")

    elif ctype == "TECHNICAL_INFERENCE":
        if not _has_any(text, _HEDGE_MARKERS) and not claim.get("hedging_required"):
            gaps.append("technical_inference_unhedged")

    elif ctype == "PERFORMANCE_CAUSALITY":
        has_evidence = any(
            fact_has_benchmark_provenance(f) or fact_evidence_strength(f) == "implementation"
            for f in facts_list
        )
        if not has_evidence and not _has_any(text, _HEDGE_MARKERS):
            gaps.append("performance_causality_unsupported")

    elif ctype == "SECURITY_CLAIM":
        has_evidence = any(
            _has_any(
                f"{f.get('fact_text') or ''} {f.get('source_excerpt') or ''}",
                ("权限", "隔离", "运行时", "安全审计", "渗透", "capability", "seccomp"),
            )
            for f in facts_list
        )
        if not has_evidence and not _has_any(text, _HEDGE_MARKERS):
            gaps.append("security_claim_unsupported")

    elif ctype == "RESOURCE_EXTRAPOLATION":
        has_basis = any(
            _has_any(
                f"{f.get('fact_text') or ''} {f.get('source_excerpt') or ''}",
                ("缩放模型", "共享开销", "多实例实测", "线性", "实测"),
            )
            for f in facts_list
        )
        if not has_basis and not _has_any(text, _HEDGE_MARKERS):
            gaps.append("resource_extrapolation_unsupported")

    elif ctype == "AUTHOR_OPINION":
        if claim_type in ("DIRECT_FACT", "MEASURED_RESULT") and status == "VERIFIED":
            gaps.append("author_opinion_as_fact")
    return gaps


# ---------------------------------------------------------------------------
# 正文违规检测（10 条规则的典型违规）
# ---------------------------------------------------------------------------

def detect_technical_fact_violations(
    content: str,
    facts: list[dict] | None = None,
    *,
    claims: list[dict] | None = None,
) -> list[dict[str, Any]]:
    """从正文句子检测跨文章类型技术事实违规，返回可定位问题列表。

    带 hedge / 否定 / 来源限定 / 正向证据的句子视为「有证据边界的分析」而放行；
    同一句命中多条规则时全部返回，但按 (rule, excerpt) 去重。
    """
    facts_list = [f for f in (facts or []) if isinstance(f, dict)]
    evidence_corpus = " ".join(
        f"{f.get('fact_text') or ''} {f.get('source_excerpt') or ''}" for f in facts_list
    )
    issues: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(rule: str, ctype: str, message: str, sentence: str, position: int) -> None:
        excerpt = sentence[:240]
        key = (rule, _normalize(excerpt))
        if key in seen:
            return
        seen.add(key)
        issues.append({
            "rule": rule,
            "code": rule,
            "technical_claim_type": ctype,
            "message": message,
            "excerpt": excerpt,
            "position": position,
            "source": "technical_fact_rules",
        })

    for position, sentence in enumerate(_sentences(content)):
        normalized = _normalize(sentence)
        # 有证据边界的分析：明确否定 / hedge / 来源限定 / 正向证据，一律放行。
        if _has_any(sentence, _HEDGE_MARKERS):
            continue
        if _has_any(evidence_corpus, _POSITIVE_EVIDENCE_MARKERS) and _has_any(
            sentence, ("Benchmark", "benchmark", "实测", "源码", "审计")
        ):
            continue
        for pattern in _VIOLATION_PATTERNS:
            if all(
                _has_any(normalized, group) for group in pattern["groups"]
            ):
                add(
                    pattern["rule"],
                    pattern["technical_claim_type"],
                    pattern["message"],
                    sentence,
                    position,
                )

    # Claim 级补充：已分类 Claim 若缺证据要求，也写入问题（含无正文命中的情况）。
    for claim in claims or []:
        if not isinstance(claim, dict):
            continue
        ctype = str(claim.get("technical_claim_type") or "")
        if ctype not in TECHNICAL_CLAIM_TYPES:
            continue
        gaps = check_technical_evidence_requirements(claim, facts_list)
        first_gap = next(
            (
                TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS[ctype]["rule"]
                for gap in gaps
                if gap.startswith(TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS[ctype]["rule"])
            ),
            None,
        )
        if first_gap and not _has_any(str(claim.get("claim_text") or ""), _HEDGE_MARKERS):
            add(
                f"{ctype.lower()}_{first_gap}",
                ctype,
                TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS[ctype]["message"],
                str(claim.get("claim_text") or ""),
                int(claim.get("position") or 0),
            )
    return issues
