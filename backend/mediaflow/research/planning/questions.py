"""任务 B：由项目真实内容与用户创作目标动态生成具体研究问题。

机制关注点只使用跨项目通用技术词表做「识别与锚定」；最终输出的每个研究问题都必须
带本次仓库的真实符号、文件路径、依赖或 README 声称作为锚点，绝不把行业模板原文
直接当成研究结果。无源码时退化为「官方声称是否有证据可核验」的显式待核对问题。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from mediaflow.research.planning.context import tokens
from mediaflow.research.planning.models import RepositoryResearchContext, ResearchQuestion
from mediaflow.research.strategy import ResearchStrategy

_WORD_BOUNDARY_RE = re.compile(r"[a-z0-9_]+")


@dataclass(frozen=True)
class _Probe:
    key: str
    label: str
    concern: str
    keywords: tuple[str, ...]
    evidence_types: tuple[str, ...]
    expected: str
    stack_bonus: dict[str, float]
    # 跨项目通用技术概念的中英别名（与 sources/github/research.py 的概念别名同性质）
    aliases: tuple[str, ...] = ()


# 跨项目通用技术机制关注点（仅用于识别与锚定，不直接作为最终研究问题）
_PROBES: tuple[_Probe, ...] = (
    _Probe(
        key="entry_orchestration",
        label="入口与编排",
        concern="完成初始化、调度并把输入路由到核心处理流程",
        keywords=(
            "entry", "main", "bootstrap", "init", "start", "dispatch", "orchestrat",
            "pipeline", "router", "cli", "server", "handler", "create", "run", "app",
        ),
        evidence_types=("source_implementation", "test_evidence"),
        expected="定位入口符号、初始化参数及其到核心模块的调用路径",
        stack_bonus={"rust": 0.8, "go": 0.8, "python": 0.6, "node": 0.6, "typescript": 0.6},
        aliases=("入口", "编排", "初始化", "调度", "调用链", "主流程"),
    ),
    _Probe(
        key="type_schema_contract",
        label="类型与结构契约",
        concern="声明、推导或约束输入/输出的数据结构与类型边界",
        keywords=(
            "type", "schema", "interface", "struct", "trait", "enum", "typescript",
            "jsonschema", "zod", "validator", "validate", "contract", "definition",
            "declare", "model", "signature", "protobuf", "serde",
        ),
        evidence_types=("source_implementation", "test_evidence"),
        expected="核对类型/结构定义的位置、字段约束与生成或校验逻辑",
        stack_bonus={"typescript": 1.5, "node": 1.0, "rust": 1.0, "go": 0.6},
        aliases=("类型", "类型定义", "结构", "契约", "接口", "模式", "schema", "约束"),
    ),
    _Probe(
        key="prompt_model_integration",
        label="模型与 Prompt 集成",
        concern="构建请求上下文/提示词并调用外部推理或模型接口",
        keywords=(
            "prompt", "model", "llm", "completion", "chat", "inference", "token",
            "embedding", "message", "response", "context", "translator", "generate",
        ),
        evidence_types=("source_implementation", "test_evidence", "official_claim"),
        expected="核对上下文/提示词拼装、模型接口调用点与返回内容的处理",
        stack_bonus={"typescript": 0.8, "python": 0.8},
        aliases=("提示词", "模型", "上下文", "推理", "调用模型", "prompt", "llm"),
    ),
    _Probe(
        key="parsing_validation",
        label="解析与校验",
        concern="解析输入/响应并校验格式或结构，给出可定位的校验结果",
        keywords=(
            "parse", "parser", "validat", "verify", "check", "json", "format",
            "deserialize", "lint", "decode", "serialize", "schema",
        ),
        evidence_types=("source_implementation", "test_evidence"),
        expected="定位解析入口、校验规则与失败时的错误信息来源",
        stack_bonus={"typescript": 1.0, "rust": 0.8, "python": 0.6},
        aliases=("解析", "校验", "验证", "反序列化", "格式", "响应"),
    ),
    _Probe(
        key="error_recovery",
        label="错误处理与修复",
        concern="捕获失败、返回错误或在失败路径上重试与修复",
        keywords=(
            "error", "exception", "retry", "fallback", "repair", "recover", "panic",
            "result", "unwrap", "catch", "timeout", "failure", "reprompt", "fix",
        ),
        evidence_types=("source_implementation", "test_evidence"),
        expected="核对失败分支、重试/修复条件、错误 upward 传递与测试中的异常断言",
        stack_bonus={"rust": 1.2, "typescript": 0.7, "go": 0.9},
        aliases=("错误", "异常", "修复", "重试", "容错", "失败", "回退", "repair"),
    ),
    _Probe(
        key="state_storage",
        label="数据读写与索引",
        concern="组织数据写入、索引/查询与持久化一致性",
        keywords=(
            "store", "storage", "database", "sqlite", "postgres", "index", "table",
            "query", "transaction", "cache", "wal", "page", "write", "read",
            "persist", "migration", "commit", "fts", "buffer",
        ),
        evidence_types=("source_implementation", "test_evidence"),
        expected="定位写入与查询路径、索引/事务实现及持久化或缓存边界",
        stack_bonus={"rust": 1.0, "python": 0.8, "go": 0.8},
        aliases=("写入", "存储", "索引", "查询", "事务", "缓存", "读写", "数据", "持久化"),
    ),
    _Probe(
        key="async_concurrency",
        label="并发与异步调度",
        concern="调度异步任务、管理并发访问与资源隔离",
        keywords=(
            "async", "await", "thread", "tokio", "runtime", "scheduler", "worker",
            "queue", "concurrent", "parallel", "lock", "channel", "future", "mutex",
        ),
        evidence_types=("source_implementation", "test_evidence", "benchmark_evidence"),
        expected="核对并发原语、任务生命周期与共享状态保护方式",
        stack_bonus={"rust": 1.3, "go": 1.3, "typescript": 0.7, "python": 0.7},
        aliases=("并发", "异步", "线程", "调度", "锁", "队列", "任务"),
    ),
    _Probe(
        key="tool_plugin_extension",
        label="扩展与集成机制",
        concern="注册并调用外部工具、插件或可扩展能力",
        keywords=(
            "tool", "plugin", "extension", "hook", "registry", "adapter", "provider",
            "middleware", "ffi", "wasm", "call_tool", "integration",
        ),
        evidence_types=("source_implementation", "test_evidence", "official_claim"),
        expected="定位扩展注册点、调用协议与外部能力边界",
        stack_bonus={"typescript": 0.8, "python": 0.7, "rust": 0.7},
        aliases=("工具", "插件", "扩展", "集成", "钩子"),
    ),
    _Probe(
        key="config_dependencies",
        label="配置与依赖边界",
        concern="声明构建依赖、运行配置与外部环境变量",
        keywords=(
            "config", "setting", "env", "option", "dependency", "feature", "flag",
            "cargo", "package", "pyproject", "requirements", "toml", "manifest",
        ),
        evidence_types=("source_implementation", "official_claim"),
        expected="核对依赖清单、关键配置项与入口构建关系",
        stack_bonus={"rust": 0.8, "node": 0.6, "python": 0.6},
        aliases=("配置", "依赖", "构建", "环境"),
    ),
    _Probe(
        key="testing_verification",
        label="测试与验证",
        concern="通过测试用例或断言验证上述机制的真实行为与边界",
        keywords=(
            "test", "spec", "assert", "mock", "fixture", "coverage", "e2e", "bench",
        ),
        evidence_types=("test_evidence", "benchmark_evidence"),
        expected="列出相关测试文件、覆盖的机制与断言所证明/未证明的范围",
        stack_bonus={},
        aliases=("测试", "断言", "用例", "覆盖", "验证"),
    ),
    _Probe(
        key="performance_limits",
        label="性能与资源边界",
        concern="体现性能/资源消耗的可核对口径或明确限制条件",
        keywords=(
            "performance", "benchmark", "latency", "throughput", "memory", "cpu",
            "budget", "limit", "optimize", "fast", "experimental", "deprecated",
        ),
        evidence_types=("benchmark_evidence", "test_evidence", "official_claim"),
        expected="区分基准/测试代码、官方性能数字与明确写出的限制",
        stack_bonus={"rust": 0.7},
        aliases=("性能", "基准", "限制", "资源", "内存", "局限"),
    ),
    _Probe(
        key="usage_documentation",
        label="上手路径与示例",
        concern="提供可复现的安装、示例或最小使用流程",
        keywords=(
            "install", "usage", "example", "demo", "quickstart", "getting", "guide",
            "readme", "sample", "tutorial",
        ),
        evidence_types=("official_claim", "source_implementation", "test_evidence"),
        expected="核对官方上手说明与仓库中真实存在的示例/入口文件",
        stack_bonus={},
        aliases=("上手", "安装", "示例", "教程", "用法", "文档"),
    ),
)


def _keyword_hit(text: str, keyword: str) -> bool:
    lowered = (text or "").lower()
    kw = keyword.lower()
    if not kw:
        return False
    if kw.isascii() and kw.isalnum() and len(kw) <= 5 and keyword in _SHORT_GENERIC_KEYWORDS:
        return any(token == kw or token.startswith(kw) for token in _WORD_BOUNDARY_RE.findall(lowered))
    return kw in lowered


_SHORT_GENERIC_KEYWORDS = {
    "type", "test", "init", "cli", "app", "run", "main", "core",
    "tool", "json", "api", "db", "wal", "fts", "env",
}


def _anchors_for(
    probe: _Probe,
    context: RepositoryResearchContext,
    goal_tokens: set[str],
) -> dict[str, list[str]]:
    symbols: list[str] = []
    paths: list[str] = []
    tests: list[str] = []
    claims: list[str] = []
    deps: list[str] = []
    for path, names in sorted(context.symbols_by_file.items()):
        is_test = context.file_categories.get(path) == "test"
        for name in names:
            if any(_keyword_hit(name, kw) for kw in probe.keywords):
                if is_test:
                    tests.append(name)
                else:
                    symbols.append(name)
    for path in context.sampled_files:
        if any(_keyword_hit(path, kw) for kw in probe.keywords):
            if context.file_categories.get(path) == "test":
                tests.append(path)
            else:
                paths.append(path)
    for claim in context.readme_claims:
        if any(_keyword_hit(claim, kw) for kw in probe.keywords):
            claims.append(claim)
    for dep in context.dependencies:
        if any(_keyword_hit(dep, kw) for kw in probe.keywords):
            deps.append(dep)

    alias_tokens = tokens(" ".join(probe.aliases))
    priority_tokens = goal_tokens | alias_tokens

    def prioritize(items: list[str], limit: int = 3) -> list[str]:
        unique = list(dict.fromkeys(items))
        unique.sort(key=lambda item: (-len(priority_tokens & tokens(item)), len(item), item))
        return unique[:limit]

    return {
        "symbols": prioritize(symbols),
        "paths": prioritize(paths),
        "tests": prioritize(tests, 2),
        "claims": prioritize(claims, 2),
        "deps": prioritize(deps, 2),
    }


def _score_probe(
    probe: _Probe,
    anchors: dict[str, list[str]],
    context: RepositoryResearchContext,
    goal_tokens: set[str],
    strategy: ResearchStrategy,
) -> float:
    if not any(anchors[key] for key in ("symbols", "paths", "tests", "claims", "deps")):
        return 0.0
    score = (
        len(anchors["symbols"]) * 3.0
        + len(anchors["paths"]) * 2.2
        + len(anchors["tests"]) * 2.0
        + len(anchors["claims"]) * 1.8
        + len(anchors["deps"]) * 1.0
    )
    stack_tokens = {s.lower() for s in context.tech_stack} | {s.lower() for s in context.languages}
    score += sum(bonus for stack, bonus in probe.stack_bonus.items() if stack in stack_tokens)
    probe_tokens = tokens(" ".join(probe.keywords)) | tokens(" ".join(probe.aliases))
    anchor_tokens = tokens(" ".join(anchors["symbols"] + anchors["paths"] + anchors["claims"][:1]))
    goal_relevance = (
        len(probe_tokens & goal_tokens)
        + len(anchor_tokens & goal_tokens) * 0.5
    )
    score += goal_relevance * 6.0
    if strategy.depth == "deep":
        if probe.evidence_types[0] in ("source_implementation", "test_evidence", "benchmark_evidence"):
            score += 1.5
    elif strategy.depth in ("brief", "standard"):
        if "official_claim" in probe.evidence_types:
            score += 1.0
    if probe.key == "testing_verification" and not context.has_tests:
        score = 0.0
    if probe.key == "usage_documentation" and not context.has_readme:
        score = 0.0
    if probe.key == "performance_limits" and not (
        context.has_benchmarks or context.has_tests or context.readme_claims
    ):
        score = 0.0
    return score


_PROBE_AREA_PREFERENCE: dict[str, tuple[str, ...]] = {
    "testing_verification": ("tests", "verification"),
    "performance_limits": ("performance", "comparison_data", "performance_cost", "limitations", "pitfalls"),
    "usage_documentation": ("getting_started", "install_setup", "usage", "examples", "workflow_steps"),
    "config_dependencies": ("prerequisites", "install_setup", "getting_started"),
    "error_recovery": ("limitations", "pitfalls", "implementation"),
    "parsing_validation": ("implementation", "call_chains", "core_highlights"),
    "type_schema_contract": ("implementation", "core_highlights", "core_capabilities"),
    "prompt_model_integration": ("implementation", "core_highlights", "workflow_steps"),
    "entry_orchestration": ("architecture", "call_chains", "implementation", "workflow_steps"),
    "state_storage": ("architecture", "implementation", "core_highlights"),
    "async_concurrency": ("architecture", "call_chains", "implementation"),
    "tool_plugin_extension": ("architecture", "core_capabilities", "capabilities"),
}


def _map_area(probe: _Probe, strategy: ResearchStrategy) -> str:
    preferred = _PROBE_AREA_PREFERENCE.get(probe.key, ())
    available = {task.area for task in strategy.tasks}
    for area in preferred:
        if area in available:
            return area
    probe_tokens = tokens(f"{probe.label} {' '.join(probe.keywords)} {probe.concern}")
    best_area = strategy.tasks[0].area if strategy.tasks else "implementation"
    best_score = -1.0
    for template in strategy.tasks:
        text = f"{template.area} {template.area_label} {template.question} {' '.join(template.subquestions)}"
        overlap = len(probe_tokens & tokens(text))
        if overlap > best_score:
            best_score = overlap
            best_area = template.area
    return best_area


def _compose_question(
    probe: _Probe,
    anchors: dict[str, list[str]],
    context: RepositoryResearchContext,
) -> ResearchQuestion:
    anchor_parts: list[str] = []
    if anchors["symbols"]:
        anchor_parts.append("、".join(anchors["symbols"][:3]))
    if anchors["paths"]:
        anchor_parts.append("、".join(anchors["paths"][:3]))
    if anchors["tests"]:
        anchor_parts.append("、".join(anchors["tests"][:2]))
    if anchors["deps"] and not anchor_parts:
        anchor_parts.append("、".join(anchors["deps"][:2]))
    anchor_text = " / ".join(anchor_parts) if anchor_parts else (context.repo_name or "当前素材")

    claim = anchors["claims"][0] if anchors["claims"] else ""
    claim_short = re.sub(r"\s+", " ", claim).strip()[:90]
    if claim_short:
        question = (
            f"{probe.label}：官方声称「{claim_short}」，"
            f"{anchor_text} 如何{probe.concern}？是否有源码或测试证据可核对这一声称？"
        )
    else:
        question = f"{probe.label}：{anchor_text} 如何{probe.concern}？"

    goal = context.content_goal.strip() or context.article_type_label or "本次创作"
    audience = context.target_audience.strip() or "目标读者"
    why = (
        f"围绕创作目标「{goal[:80]}」面向「{audience[:60]}」，"
        f"需要{probe.label}的可定位证据，避免仅转述 README 或套用通用结论。"
    )
    expected: list[str] = [f"{probe.expected}（关注：{anchor_text[:140]}）"]
    if anchors["tests"]:
        expected.append(f"核对 {', '.join(anchors['tests'][:2])} 中对该机制的断言")
    if claim_short:
        expected.append(f"区分「{claim_short}」属于官方声称还是源码/测试已验证事实")

    evidence_types = list(probe.evidence_types)
    source_backed = bool(anchors["symbols"] or anchors["paths"] or context.has_source_code)
    official_only = not source_backed and bool(anchors["claims"] or anchors["deps"])
    if not source_backed:
        evidence_types = ["official_claim", *[e for e in evidence_types if e != "official_claim"]]
        expected.append("当前未采样到对应源码，只能记录官方声称与待核验问题，不得补写实现细节")

    return ResearchQuestion(
        key=probe.key,
        label=probe.label,
        research_question=question,
        why_it_matters=why,
        required_evidence_types=evidence_types,
        expected_findings=expected,
        anchors=list(
            dict.fromkeys(
                anchors["symbols"]
                + anchors["paths"]
                + anchors["tests"]
                + anchors["claims"]
                + anchors["deps"]
            )
        )[:8],
        score=0.0,
        source_backed=source_backed,
        official_only=official_only,
    )


def _readme_only_questions(context: RepositoryResearchContext, limit: int = 4) -> list[ResearchQuestion]:
    """只有 README、缺少源码时：把官方声称转成显式待核验问题，而不是伪造机制分析。"""
    questions: list[ResearchQuestion] = []
    for claim in context.readme_claims[:limit]:
        short = re.sub(r"\s+", " ", claim).strip()[:100]
        if not short:
            continue
        questions.append(
            ResearchQuestion(
                key=f"claim_verification_{len(questions) + 1}",
                label="官方声称待核验",
                research_question=f"官方声称「{short}」是否有对应的源码、测试或官方资料可核验？具体入口与条件是什么？",
                why_it_matters=(
                    f"围绕「{context.content_goal or context.article_type_label or '本次创作'}」，"
                    "缺少源码时必须把官方说法与实现事实严格分开。"
                ),
                required_evidence_types=["official_claim", "source_implementation", "test_evidence"],
                expected_findings=[
                    f"记录「{short}」的原文出处与限定条件",
                    "明确当前采样中缺少可核对实现，禁止补写具体机制",
                ],
                anchors=[short],
                score=1.0,
                source_backed=False,
                official_only=True,
            )
        )
    return questions


def derive_research_questions(
    context: RepositoryResearchContext,
    strategy: ResearchStrategy,
    *,
    limit: int | None = None,
) -> list[ResearchQuestion]:
    """按项目真实技术栈、符号、依赖、README 与用户目标动态生成具体研究问题。"""
    goal_text = " ".join(
        part for part in (context.content_goal, context.custom_instruction, context.target_audience) if part
    )
    goal_tokens = tokens(goal_text)
    if limit is None:
        limit = {"brief": 3, "standard": 4, "practical": 5, "structured": 5, "deep": 6}.get(
            strategy.depth, 4
        )
    limit = max(2, min(8, limit))

    scored: list[tuple[float, ResearchQuestion]] = []
    for probe in _PROBES:
        anchors = _anchors_for(probe, context, goal_tokens)
        score = _score_probe(probe, anchors, context, goal_tokens, strategy)
        if score <= 0:
            continue
        question = _compose_question(probe, anchors, context)
        question.score = round(score, 2)
        question.area = _map_area(probe, strategy)
        scored.append((score, question))

    if not scored or not context.has_source_code:
        fallback = _readme_only_questions(context, limit=limit)
        if fallback:
            for item in fallback:
                item.area = _map_area(
                    _PROBES[0], strategy
                ) if strategy.tasks else "general"
            return fallback[:limit]
        if not scored:
            return []

    scored.sort(key=lambda entry: (-entry[0], entry[1].key))
    selected = [question for _score, question in scored[:limit]]
    if context.has_tests and not any(q.key == "testing_verification" for q in selected):
        test_probe = next((p for p in _PROBES if p.key == "testing_verification"), None)
        if test_probe is not None:
            anchors = _anchors_for(test_probe, context, goal_tokens)
            extra = _compose_question(test_probe, anchors, context)
            extra.area = "tests" if any(t.area == "tests" for t in strategy.tasks) else _map_area(test_probe, strategy)
            extra.score = round(_score_probe(test_probe, anchors, context, goal_tokens, strategy), 2)
            selected[-1] = extra
    return selected[:limit]
