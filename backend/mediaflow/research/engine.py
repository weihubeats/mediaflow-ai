"""Research Engine：按类型生成研究任务、分析研究缺口、整理公开引用并注入参考来源。

本模块只做确定性的研究编排与校验，不调用模型：
- 研究任务由 ``strategy_for_article_type`` 给出，源码模块按选题与类型预算选择；
- 研究缺口由实际覆盖状态、README 声明核验和证据类型确定性推导；
- 引用只来自 EvidenceStore 中真实存在且允许公开引用的证据，原始 URL 永不丢失；
- 最终参考来源只追加可追溯 URL，不生成不存在的链接。
"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.evidence.citations import build_citation_url, is_http_url, source_title_from_url
from mediaflow.evidence.models import EvidenceItem, EvidenceStore, EvidenceType
from mediaflow.research.models import ResearchCitation, ResearchGap, ResearchTask
from mediaflow.research.strategy import (
    REQUIRED_EVIDENCE_BY_POLICY,
    ResearchStrategy,
    strategy_for_article_type,
)

_SOURCE_TYPES = (
    EvidenceType.SOURCE_IMPLEMENTATION,
    EvidenceType.TEST_EVIDENCE,
    EvidenceType.BENCHMARK_EVIDENCE,
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{1,}")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|ms|s\b|MB|GB|KB|倍|x\b|秒)?", re.IGNORECASE)
_PATH_HINT_RE = re.compile(r"(?:^|/)[\w.-]+\.[A-Za-z0-9]{1,8}$|/")
_RAW_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_:/])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+"
    r"\.(?:py|pyi|js|jsx|ts|tsx|rs|go|java|kt|rb|php|c|cc|cpp|h|hpp|cs|swift|sh|json|toml|yaml|yml|md|mdx))"
    r"(?::\d+(?:-\d+)?)?"
)
_REFERENCE_HEADINGS = ("参考来源", "参考资料", "参考链接")
_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)\s*#*\s*$")
# 核心源码目录与辅助目录的通用判定（禁止写死任何具体项目名或仓库布局）
_CORE_SOURCE_DIR_RE = re.compile(
    r"(?:^|/)(?:src|lib|app|pkg|core|internal|packages|crates|modules|runtime|engine|"
    r"compiler|validator|client|server)(?:/|$)",
    re.IGNORECASE,
)
_AUXILIARY_DIR_RE = re.compile(
    r"(?:^|/)(?:examples?|demo|demos|tests?|spec|docs?|site|website|scripts?|tools?|"
    r"\.github|notebooks?|experimental|benchmarks?|fixtures?|assets?|static|config|configs)(?:/|$)",
    re.IGNORECASE,
)


def _is_core_source_module(key: str) -> bool:
    """判定模块是否承载项目核心实现，而非示例/文档/工具脚本等辅助目录。"""
    normalized = (key or "").strip().strip("/")
    if not normalized or _AUXILIARY_DIR_RE.search(normalized):
        return False
    return bool(_CORE_SOURCE_DIR_RE.search(normalized))


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _tokens(text: str) -> set[str]:
    lowered = (text or "").lower()
    tokens = {word for word in _WORD_RE.findall(lowered) if len(word) >= 2}
    cjk = _CJK_RE.findall(lowered)
    tokens.update(cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1))
    return tokens


def _numbers(text: str) -> set[str]:
    """提取可比较的数字 token；忽略路径行号/表格序号这类单个裸数字。"""
    result: set[str] = set()
    for match in _NUMBER_RE.finditer(text or ""):
        token = match.group(0).replace(" ", "")
        digits = re.sub(r"[^0-9.]", "", token)
        if not digits:
            continue
        if "." in digits or len(digits) >= 2 or token != digits:
            result.add(token)
    return result


def _module_key(item: EvidenceItem) -> str:
    module = str(item.metadata.get("module") or "").strip().strip("/")
    if module and module != ".":
        return module
    parts = [part for part in (item.file_path or "").strip("/").split("/") if part]
    if len(parts) <= 1:
        return "."
    return "/".join(parts[:2]) if len(parts) > 2 else parts[0]


def _module_candidates(store: EvidenceStore) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for item in store.items:
        if item.evidence_type not in _SOURCE_TYPES or not item.file_path:
            continue
        key = _module_key(item)
        entry = grouped.setdefault(
            key,
            {
                "key": key,
                "files": set(),
                "evidence_ids": [],
                "tokens": set(),
                "source_count": 0,
                "test_count": 0,
                "benchmark_count": 0,
            },
        )
        entry["files"].add(item.file_path)
        entry["evidence_ids"].append(item.evidence_id)
        entry["tokens"].update(_tokens(f"{item.file_path} {item.claim} {item.content[:800]}"))
        if item.evidence_type == EvidenceType.TEST_EVIDENCE:
            entry["test_count"] += 1
        elif item.evidence_type == EvidenceType.BENCHMARK_EVIDENCE:
            entry["benchmark_count"] += 1
        else:
            entry["source_count"] += 1
    return sorted(grouped.values(), key=lambda item: item["key"])


def select_research_modules(
    store: EvidenceStore,
    strategy: ResearchStrategy,
    *,
    topic_text: str = "",
    context: Any = None,
    questions: list[Any] | None = None,
    collection: Any = None,
    config: Any = None,
) -> list[str]:
    """按类型预算与选题相关性选择模块；提供研究问题/上下文时改用问题驱动评分。"""
    if context is not None or questions is not None:
        from mediaflow.research.planning import (
            ModuleIndex,
            build_repository_context,
            derive_research_questions,
            select_modules_for_questions,
        )

        resolved_context = context or build_repository_context(
            store, collection=collection, config=config
        )
        resolved_questions = questions or derive_research_questions(resolved_context, strategy)
        index = ModuleIndex(resolved_context, store)
        return select_modules_for_questions(index, resolved_questions, strategy)
    candidates = _module_candidates(store)
    if not candidates:
        return []
    topic_tokens = _tokens(topic_text)
    ranked: list[tuple[float, str, dict[str, Any]]] = []
    for candidate in candidates:
        score = 0.0
        if topic_tokens:
            overlap = topic_tokens & candidate["tokens"]
            score += len(overlap) * 1.5
            path_tokens = _tokens(" ".join(sorted(candidate["files"])))
            score += len(topic_tokens & path_tokens) * 2.0
        if candidate["source_count"]:
            score += min(1.0, candidate["source_count"] * 0.2)
        if candidate["test_count"] or candidate["benchmark_count"]:
            score += 0.2
        if _is_core_source_module(str(candidate["key"])):
            # 核心实现模块提供可核对的机制证据，避免文章只能转述 README
            score += 1.2
        ranked.append((score, str(candidate["key"]), candidate))
    all_ranked = sorted(
        ranked, key=lambda entry: (-entry[0], -len(entry[2]["files"]), entry[1])
    )
    selected_entries = all_ranked
    if topic_tokens and any(entry[0] > 0 for entry in all_ranked):
        selected_entries = [entry for entry in all_ranked if entry[0] > 0]
    budget = max(1, strategy.module_budget)
    selected = [key for _score, key, _item in selected_entries[:budget]]
    if not any(_is_core_source_module(key) for key in selected):
        for _score, key, _item in all_ranked:
            if _is_core_source_module(key):
                selected[-1] = key
                break
    return selected


def _candidate_paths_for_tasks(
    store: EvidenceStore,
    strategy: ResearchStrategy,
    selected_modules: list[str],
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    by_module: dict[str, set[str]] = {}
    by_module_ids: dict[str, list[str]] = {}
    ids_by_path: dict[str, list[str]] = {}
    for item in store.items:
        if item.evidence_type not in _SOURCE_TYPES or not item.file_path:
            continue
        key = _module_key(item)
        by_module.setdefault(key, set()).add(item.file_path)
        by_module_ids.setdefault(key, []).append(item.evidence_id)
        ids_by_path.setdefault(item.file_path, []).append(item.evidence_id)
    selected_paths = [
        path for module in selected_modules for path in sorted(by_module.get(module, set()))
    ]
    if not selected_paths:
        selected_paths = sorted({item.file_path for item in store.items if item.file_path})[: strategy.module_budget]
    module_paths: dict[str, list[str]] = {}
    module_ids: dict[str, list[str]] = {}
    for task in strategy.tasks:
        query = " ".join((task.question, task.area_label, *task.subquestions))
        query_tokens = _tokens(query)
        scored: list[tuple[int, str]] = []
        for path in selected_paths:
            path_items = [item for item in store.items if item.file_path == path]
            text = " ".join(f"{item.claim} {item.content[:500]}" for item in path_items)
            score = len(query_tokens & _tokens(f"{path} {text}"))
            scored.append((score, path))
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        if task.evidence_policy in ("source", "mixed"):
            module_paths[task.area] = [path for _score, path in scored[:2]]
        else:
            module_paths[task.area] = []
        ids: list[str] = []
        for path in module_paths.get(task.area, []):
            ids.extend(ids_by_path.get(path, []))
        # 按任务关键词筛选候选证据 ID；没有命中时保留该模块前几条源码证据
        if not ids:
            ids = [item.evidence_id for item in store.items if item.evidence_id in set(
                eid for module in selected_modules for eid in by_module_ids.get(module, [])
            )][:4]
        if task.evidence_policy == "documentation":
            ids = [
                item.evidence_id
                for item in store.items
                if item.evidence_type == EvidenceType.OFFICIAL_CLAIM
                and (not query_tokens or query_tokens & _tokens(f"{item.claim} {item.content}"))
            ][:4]
        module_ids[task.area] = list(dict.fromkeys(ids))[:6]
    return module_paths, module_ids


def build_research_tasks(
    store: EvidenceStore,
    strategy: ResearchStrategy | None = None,
    *,
    article_type: Any = None,
    topic_text: str = "",
    selected_modules: list[str] | None = None,
    context: Any = None,
    questions: list[Any] | None = None,
    collection: Any = None,
    config: Any = None,
) -> list[ResearchTask]:
    """把文章类型策略落成可执行研究任务（带候选模块与候选证据）。"""
    resolved = strategy or strategy_for_article_type(article_type or "project_recommendation")
    if context is not None or questions is not None:
        from mediaflow.research.planning import build_research_plan

        return build_research_plan(
            store,
            resolved,
            context=context,
            questions=questions,
            collection=collection,
            config=config,
        ).tasks
    modules = selected_modules
    if modules is None:
        modules = select_research_modules(store, resolved, topic_text=topic_text)
    module_paths, module_ids = _candidate_paths_for_tasks(store, resolved, modules)
    tasks: list[ResearchTask] = []
    for index, template in enumerate(resolved.tasks, start=1):
        required_types = (
            ["official_claim"]
            if template.evidence_policy == "documentation"
            else ["source_implementation", "test_evidence"]
        )
        tasks.append(
            ResearchTask(
                task_id=f"task-{index}",
                area=template.area,
                area_label=template.area_label,
                question=template.question,
                research_question=template.question,
                why_it_matters=template.why_it_matters,
                evidence_policy=template.evidence_policy,
                required_evidence=REQUIRED_EVIDENCE_BY_POLICY.get(
                    template.evidence_policy, REQUIRED_EVIDENCE_BY_POLICY["mixed"]
                ),
                required_evidence_types=required_types,
                candidate_modules=module_paths.get(template.area, []),
                candidate_files=module_paths.get(template.area, []),
                candidate_evidence_ids=module_ids.get(template.area, []),
                subquestions=list(template.subquestions),
                expected_findings=list(template.subquestions),
                status="pending",
            )
        )
    return tasks


def render_research_tasks(tasks: list[ResearchTask] | tuple[ResearchTask, ...]) -> str:
    lines: list[str] = []
    for task in tasks:
        question = task.research_question or task.question
        lines.append(
            f"- [{task.task_id}] {task.area}（{task.area_label}）[{task.evidence_policy}] {question}"
        )
        if task.subquestions:
            lines.append(f"  子问题：{'；'.join(task.subquestions)}")
        if task.candidate_modules:
            lines.append(f"  候选模块：{'、'.join(task.candidate_modules)}")
        if task.candidate_files:
            lines.append(f"  候选文件：{'、'.join(task.candidate_files)}")
        if task.candidate_evidence_ids:
            lines.append(f"  候选证据：{'、'.join(task.candidate_evidence_ids)}")
        if task.required_evidence_types:
            lines.append(f"  所需证据类型：{'、'.join(task.required_evidence_types)}")
        if task.expected_findings:
            lines.append(f"  预期发现：{'；'.join(task.expected_findings)}")
        if task.unresolved_questions:
            lines.append("  【证据缺口，禁止补写事实】" + "；".join(task.unresolved_questions))
        lines.append(f"  证据要求：{task.required_evidence}")
    return "\n".join(lines) or "（当前没有研究任务）"


def citation_label(item: EvidenceItem) -> str:
    base = source_title_from_url(item.source_url) or item.source_id or item.source_type or item.evidence_id
    if item.file_path:
        location = item.location or item.file_path
        return f"{base} · {location}"
    return base


def build_research_citations(store: EvidenceStore, *, limit: int = 40) -> list[ResearchCitation]:
    """从 EvidenceStore 生成可公开引用列表；原始 source_url 与定位 citation_url 均保留。"""
    citations: list[ResearchCitation] = []
    seen: set[str] = set()
    for item in store.items:
        if not item.public_citation_allowed:
            continue
        raw_url = (item.source_url or "").strip()
        url = (item.citation_url or "").strip() or build_citation_url(
            source_url=raw_url,
            source_type=item.source_type,
            file_path=item.file_path,
            line_range=item.line_range,
            commit_sha=item.commit_sha,
            branch=str(item.metadata.get("branch") or ""),
            metadata=item.metadata,
        )
        if not is_http_url(url):
            continue
        if url in seen:
            continue
        seen.add(url)
        citations.append(
            ResearchCitation(
                evidence_id=item.evidence_id,
                label=citation_label(item),
                url=url,
                source_url=raw_url,
                source_type=item.source_type,
                file_path=item.file_path,
                line_start=item.line_start,
                line_end=item.line_end,
                evidence_type=item.evidence_type.value,
                verification_status=item.verification_status.value,
                coverage_scope=item.coverage_scope,
                public_citation_allowed=bool(item.public_citation_allowed),
            )
        )
        if len(citations) >= limit:
            break
    return citations


def _area_question(strategy: ResearchStrategy, area_key: str, fallback: str = "") -> str:
    template = strategy.task_for(area_key)
    if template is not None:
        return template.question
    return fallback or area_key


def _item_text(item: EvidenceItem) -> str:
    return f"{item.claim}\n{item.content}\n{item.file_path}"


def _claim_has_metrics(claim: Any, store: EvidenceStore | None = None) -> bool:
    if bool(_get(claim, "has_metrics", False)):
        return True
    official_id = str(_get(claim, "official_evidence_id", "") or "")
    if store is not None and official_id:
        item = store.by_id().get(official_id)
        if item is not None:
            return bool(item.metadata.get("has_metrics")) or bool(_numbers(item.content))
    text = str(_get(claim, "claim", "") or "")
    return bool(_numbers(text))


def build_research_gaps(
    *,
    article_type: Any,
    store: EvidenceStore,
    areas: list[Any],
    findings: list[Any] | None = None,
    readme_claims: list[Any] | None = None,
    status: Any = "",
    status_reasons: list[str] | None = None,
) -> tuple[list[ResearchGap], list[str]]:
    """确定性推导研究缺口与禁止写入项。"""
    strategy = strategy_for_article_type(article_type)
    type_key = strategy.article_type
    gaps: list[ResearchGap] = []
    not_to_publish: list[str] = []
    seen: set[tuple[str, str, str]] = set()

    def add(
        kind: str,
        area: str,
        question: str,
        reason: str,
        evidence_ids: list[str] | None = None,
        severity: str = "warning",
        action: str = "",
        should_not_publish: bool = False,
    ) -> None:
        question = str(question or "").strip()
        if not question:
            return
        key = (kind, area, question)
        if key in seen:
            return
        seen.add(key)
        gap = ResearchGap(
            gap_id=f"gap-{len(gaps) + 1}",
            kind=kind,
            area=area,
            question=question[:300],
            reason=str(reason or "")[:400],
            evidence_ids=list(dict.fromkeys(eid for eid in (evidence_ids or []) if eid))[:8],
            severity=severity if severity in ("blocker", "warning", "info") else "warning",
            action=str(action or "")[:300],
            should_not_publish=bool(should_not_publish),
        )
        gaps.append(gap)
        if should_not_publish and question not in not_to_publish:
            not_to_publish.append(question[:300])

    for area in areas or []:
        key = str(_get(area, "key", "") or "")
        area_status = str(_get(area, "status", "") or "")
        label = str(_get(area, "label", "") or key)
        note = str(_get(area, "note", "") or "")
        evidence_ids = [str(eid) for eid in (_get(area, "evidence_ids", []) or [])]
        question = _area_question(strategy, key, label)
        if area_status == "unknown":
            add(
                "unanswered_question",
                key,
                question,
                note or f"当前采样证据未覆盖「{label}」",
                evidence_ids,
                "warning",
                "不要把该问题写成确定性结论；大纲可省略或合并为待确认问题",
            )
        elif area_status == "official_only":
            add(
                "official_only",
                key,
                question,
                note or "当前只有项目方官方声明（unverified），没有源码或测试证据可核验",
                evidence_ids,
                "warning",
                "只能写成项目方说法，不能写成源码已验证或独立实测",
            )
        if key in ("implementation", "architecture", "call_chains") and area_status != "supported":
            add(
                "unverified_implementation",
                key,
                question,
                note or "未采样到足以支撑该技术实现结论的源码/测试证据",
                evidence_ids,
                "warning",
                "不得写成确定性实现结论；补充源码采样或标注为待验证",
            )

    for claim in readme_claims or []:
        claim_text = str(_get(claim, "claim", "") or "").strip()
        if not claim_text:
            continue
        official_id = str(_get(claim, "official_evidence_id", "") or "")
        supporting = [str(eid) for eid in (_get(claim, "supporting_evidence_ids", []) or [])]
        claim_status = str(_get(claim, "status", "") or "official_only")
        short = claim_text[:120]
        if claim_status == "official_only":
            add(
                "official_only",
                "official_claims",
                f"官方声明「{short}」是否被源码或测试独立验证？",
                "现有证据只有 README/官方文档自述（unverified）",
                [official_id],
                "warning",
                "引用时写明项目方声称，不得升级为源码事实或独立实测",
            )
        else:
            add(
                "unverified_implementation",
                "official_claims",
                f"官方声明「{short}」是否已形成独立验证结论？",
                "仅发现相关源码线索，官方声明本身仍是 unverified",
                [official_id, *supporting[:2]],
                "info",
                "可写成项目方声称并有相关实现线索，但仍不能写成已验证结论",
            )
        if _claim_has_metrics(claim, store) and claim_status != "source_supported":
            add(
                "do_not_publish",
                "official_claims",
                f"官方性能/对比数字「{short}」缺少可复核基准，能否写成实测结论？",
                "数字仅来自官方声明，没有基准/测试源码证据或统一口径",
                [official_id],
                "warning",
                "只能写为项目方声称并保留出处/口径，不能写成独立实测或确定结论",
                should_not_publish=True,
            )

    if type_key == "comparison":
        area_by_key = {str(_get(area, "key", "")): area for area in areas or []}
        dim = area_by_key.get("dimensions")
        perf = area_by_key.get("performance_cost")
        dim_status = str(_get(dim, "status", "unknown")) if dim is not None else "unknown"
        perf_status = str(_get(perf, "status", "unknown")) if perf is not None else "unknown"
        if dim_status != "supported" or perf_status != "supported":
            add(
                "comparison_caliber",
                "dimensions",
                "比较双方是否使用统一维度、指标定义与测量口径？哪些项目不可直接比较？",
                "当前证据未提供双方同口径数据，或只有单方/官方声明数据",
                [
                    eid
                    for area in (dim, perf)
                    if area is not None
                    for eid in (_get(area, "evidence_ids", []) or [])
                ],
                "warning",
                "不可直接比较的项目必须明确标注，不能写成谁更快/更强",
            )

    status_value = getattr(status, "value", status)
    status_value = str(status_value or "").lower()
    if status_value == "failed":
        add(
            "missing_evidence",
            "all",
            "当前没有任何可用证据，哪些研究问题无法回答？",
            "；".join(status_reasons or []) or "研究失败：没有可用证据",
            [],
            "blocker",
            "不得生成确定性的技术事实或实现结论",
            should_not_publish=True,
        )
    elif status_value == "degraded":
        add(
            "missing_evidence",
            "source",
            "项目关键功能与实现原理是否有源码证据？",
            "研究降级：未采样到源码或未识别到源码模块；这不代表项目没有实现",
            [],
            "warning",
            "只能引用官方声明/外部材料，不能推断实现细节或写成源码已验证",
            should_not_publish=True,
        )
    if status_value in ("failed", "degraded") and not gaps:
        add(
            "missing_evidence",
            "all",
            "当前证据是否足以支撑结论？",
            "；".join(status_reasons or []) or "研究证据不足",
            [],
            "warning",
            "不得写成确定性结论",
            should_not_publish=True,
        )
    return gaps[:24], not_to_publish[:12]


def render_research_gaps(report: Any, *, limit: int = 10) -> str:
    gaps = list(getattr(report, "gaps", []) or [])
    not_to_publish = [
        str(item) for item in (getattr(report, "not_to_publish", []) or []) if str(item).strip()
    ]
    if not gaps and not not_to_publish:
        return ""
    lines = ["研究缺口（必须反馈给编辑规划，不得把缺口内容写成确定性结论）："]
    for gap in gaps[:limit]:
        refs = "、".join(gap.evidence_ids[:4]) or "无"
        marker = "【不得写成已证实结论】" if gap.should_not_publish else ""
        lines.append(
            f"- [{gap.kind}/{gap.severity}] {gap.question}：{gap.reason}（证据：{refs}）{marker}"
        )
        if gap.action:
            lines.append(f"  处理：{gap.action}")
    if not_to_publish:
        lines.append("不应写成确定性结论的内容：")
        for item in not_to_publish[:6]:
            lines.append(f"- {item}")
    return "\n".join(lines)


def _is_valid_source_ref(item: EvidenceItem, store: EvidenceStore) -> bool:
    if item.evidence_type not in _SOURCE_TYPES or not item.file_path:
        return False
    if store.coverage.sampled_file_paths:
        return item.file_path.strip().lstrip("/") in store.sampled_paths()
    return True


def _looks_like_path(value: str) -> bool:
    return bool(_PATH_HINT_RE.search(value or "")) or ("." in (value or "") and "/" in (value or ""))


def undeclared_source_paths(raw: Any, store: EvidenceStore) -> list[str]:
    """检查模型发现中显式声明但未实际采样/不存在的源码路径。"""
    if not isinstance(raw, dict):
        return []
    path_values: list[str] = []
    text_values: list[str] = []
    for key in (
        "file_path",
        "source_path",
        "path",
        "file",
        "source_file",
        "source_file_path",
        "paths",
        "source_paths",
        "files",
    ):
        value = raw.get(key)
        if isinstance(value, str):
            path_values.append(value)
        elif isinstance(value, list):
            path_values.extend(str(item) for item in value if isinstance(item, str))
    for key in ("claim", "summary", "excerpt", "content"):
        value = raw.get(key)
        if isinstance(value, str):
            text_values.append(value)
        elif isinstance(value, list):
            text_values.extend(str(item) for item in value if isinstance(item, str))
    evidence = raw.get("evidence")
    if isinstance(evidence, list):
        for entry in evidence:
            if isinstance(entry, dict):
                for key in ("path", "file_path", "source_path", "file"):
                    if isinstance(entry.get(key), str):
                        path_values.append(entry[key])
                for key in ("claim", "excerpt"):
                    if isinstance(entry.get(key), str):
                        text_values.append(entry[key])
    invalid: list[str] = []
    for value in path_values:
        path = re.sub(r":\d+(?:-\d+)?$", "", value.strip().lstrip("/"))
        if not path or not _looks_like_path(path):
            continue
        if not store.has_sampled_path(path):
            invalid.append(path)
    for value in text_values:
        for match in _RAW_PATH_RE.finditer(value):
            path = re.sub(r":\d+(?:-\d+)?$", "", match.group(1).strip().lstrip("/"))
            if path and not store.has_sampled_path(path):
                invalid.append(path)
    return list(dict.fromkeys(invalid))

def _content_matches_item(content: str, item: EvidenceItem) -> bool:
    content_numbers = _numbers(content)
    item_numbers = _numbers(f"{item.claim}\n{item.content}")
    if content_numbers and item_numbers and content_numbers & item_numbers:
        return True
    if item.file_path and item.file_path in content:
        return True
    if item.symbol and item.symbol in content:
        return True
    content_tokens = _tokens(content)
    item_tokens = _tokens(_item_text(item))
    if not content_tokens or not item_tokens:
        return False
    overlap = content_tokens & item_tokens
    return len(overlap) >= 2 or (len(item_tokens) <= 3 and len(overlap) >= 1)


def select_citation_items(
    store: EvidenceStore,
    content: str,
    *,
    evidence_ids: list[str] | None = None,
    limit: int = 10,
) -> list[EvidenceItem]:
    by_id = store.by_id()
    selected: list[EvidenceItem] = []
    seen_urls: set[str] = set()
    if evidence_ids:
        for evidence_id in evidence_ids:
            item = by_id.get(str(evidence_id))
            if item is None or not item.public_citation_allowed:
                continue
            url = item.citation_url or item.source_url
            if not is_http_url(url) or url in seen_urls:
                continue
            seen_urls.add(url)
            selected.append(item)
            if len(selected) >= limit:
                break
        return selected
    for item in store.citable_items():
        url = item.citation_url or item.source_url
        if not is_http_url(url) or url in seen_urls:
            continue
        if not _content_matches_item(content, item):
            continue
        seen_urls.add(url)
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected


_GITHUB_REPO_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)


def github_repo_url(url: str) -> str:
    """GitHub 仓库主页地址（去掉 blob/tree/文件行号），非仓库返回空串。"""
    match = _GITHUB_REPO_RE.match(url or "")
    if not match:
        return ""
    owner, repo = match.group(1), match.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]
    return f"https://github.com/{owner}/{repo}"


def _aggregated_citation_lines(
    selected: list[EvidenceItem], *, limit: int
) -> list[str]:
    """聚合参考资料：GitHub 仓库只给一条主页链接，其余来源按站点去重。"""
    lines: list[str] = []
    repos: dict[str, str] = {}
    others: dict[str, str] = {}
    for item in selected:
        url = item.citation_url or item.source_url
        repo_url = github_repo_url(url)
        if repo_url:
            repos.setdefault(repo_url, repo_url.rsplit("/", 2)[-2] + "/" + repo_url.rsplit("/", 1)[-1])
            continue
        host = re.sub(r"^https?://", "", url).split("/", 1)[0]
        others.setdefault(
            host,
            f"- [{source_title_from_url(url) or host}]({url})",
        )
    for repo_url, label in repos.items():
        if len(lines) >= limit:
            break
        lines.append(f"- [{label}]({repo_url})")
    for line in others.values():
        if len(lines) >= limit:
            break
        lines.append(line)
    return lines


def _citation_line(item: EvidenceItem) -> str:
    url = item.citation_url or item.source_url
    label = citation_label(item).replace("[", "(").replace("]", ")")
    return f"- [{label}]({url})"


def _write_reference_block(text: str, lines: list[str]) -> str:
    """用给定条目重写（或补上）参考来源章节，其他章节原样保留。"""
    if not lines:
        return text
    source_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ref_index = _find_reference_heading(source_lines)
    if ref_index is not None:
        end = len(source_lines)
        for index in range(ref_index + 1, len(source_lines)):
            if _HEADING_RE.match(source_lines[index].strip()):
                end = index
                break
        rebuilt = source_lines[: ref_index + 1] + ["", *lines]
        if end < len(source_lines):
            rebuilt.extend(["", *source_lines[end:]])
        return "\n".join(rebuilt).rstrip() + "\n"
    prefix = text.rstrip()
    block = "## 参考来源\n\n" + "\n".join(lines)
    if prefix:
        return f"{prefix}\n\n{block}\n"
    return f"{block}\n"


def _find_reference_heading(lines: list[str]) -> int | None:
    for index, line in enumerate(lines):
        match = _HEADING_RE.match(line.strip())
        if match and match.group(2).strip() in _REFERENCE_HEADINGS:
            return index
    return None


def attach_reference_section(
    content: str,
    store: EvidenceStore,
    *,
    evidence_ids: list[str] | None = None,
    limit: int = 10,
    policy: str = "auto",
) -> str:
    """在文章末尾生成/补全统一参考来源列表，只使用真实存在且可公开引用的证据 URL。

    policy="auto"：GitHub 仓库折叠成一条仓库主页链接，其他来源按站点去重（默认）；
    policy="detailed"：保留证据级条目（文件名 + 行号锚点）。
    """
    from mediaflow.markdown.normalizer import strip_inline_reference_lines

    # 正文里模型自写的「参考来源：…」行先删掉，最终只保留文末统一章节
    text = strip_inline_reference_lines(content or "")
    selected = select_citation_items(store, text, evidence_ids=evidence_ids, limit=limit)
    if not selected:
        return text
    if (policy or "auto").strip().lower() != "detailed":
        aggregated = _aggregated_citation_lines(selected, limit=limit)
        return _write_reference_block(text, aggregated)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ref_index = _find_reference_heading(lines)
    if ref_index is not None:
        end = len(lines)
        for index in range(ref_index + 1, len(lines)):
            if _HEADING_RE.match(lines[index].strip()):
                end = index
                break
        existing_section = "\n".join(lines[ref_index + 1 : end])
        existing_urls = set(re.findall(r"https?://[^\s)\]>]+", existing_section))
        new_lines = [
            _citation_line(item)
            for item in selected
            if (item.citation_url or item.source_url) not in existing_urls
        ]
        if not new_lines:
            return text
        section_lines = lines[ref_index + 1 : end]
        while section_lines and not section_lines[-1].strip():
            section_lines.pop()
        section_lines.extend(["", *new_lines])
        rebuilt = lines[: ref_index + 1] + section_lines
        if end < len(lines):
            rebuilt.extend(["", *lines[end:]])
        return "\n".join(rebuilt).rstrip() + "\n"
    citation_lines = [_citation_line(item) for item in selected]
    prefix = text.rstrip()
    block = "## 参考来源\n\n" + "\n".join(citation_lines)
    if prefix:
        return f"{prefix}\n\n{block}\n"
    return f"{block}\n"
