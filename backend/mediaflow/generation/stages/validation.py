"""阶段 10-13：Article Quality Engine（事实/结构/编辑/平台）与独立发布门禁。"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.evidence import EvidenceStore
from mediaflow.generation.context import StageInputView
from mediaflow.generation.contracts import Stage, StageFailure
from mediaflow.generation.editorial_engine import (
    build_claim_attribution_report,
    build_duplicate_viewpoint_report,
    evaluate_expression_style,
    render_claim_attributions_text,
    render_expression_guidance,
)
from mediaflow.generation.evidence_references import (
    build_reference_section,
    validate_citations,
)
from mediaflow.generation.fact_ledger import (
    _token_overlap,
    apply_fact_protected_revision,
    join_blocks,
    split_blocks,
)
from mediaflow.generation.information_allocation import build_information_allocation
from mediaflow.generation.profiles import (
    render_article_type_guidance,
    render_platform_profile_text,
)
from mediaflow.generation.schemas import (
    AuthorProfile,
    DuplicateViewpointFinding,
    DuplicateViewpointReport,
    EditorialBrief,
    EditorialQualityReport,
    FactualQualityReport,
    FinalArticle,
    PlatformProfile,
    PlatformQualityReport,
    PublicationPackage,
    QualityClaim,
    QualityFixTask,
    QualityIssue,
    QualityReport,
    QualityRevisionAttempt,
    RevisionReport,
    StructuralQualityReport,
    TaskConfig,
    TitleSet,
)
from mediaflow.generation.text import (
    apply_fixed_brand,
    content_hash,
    render_evidence_list,
)
from mediaflow.generation.titles import resolve_title_candidate
from mediaflow.generation.whole_article_review import build_whole_article_review
from mediaflow.generation.word_policy import resolve_word_policy
from mediaflow.generation.writing_profiles import (
    profile_checks,
    resolve_writing_profile,
)
from mediaflow.markdown.normalizer import normalize_markdown
from mediaflow.quality.actionability import verify_actionability
from mediaflow.quality.deterministic import (
    analyze_structure_quality,
    check_factual_rules,
)
from mediaflow.quality.editorial_gate import (
    apply_duplicate_viewpoint_revision,
    apply_local_content_fix,
    apply_mechanical_expression_revision,
    apply_source_expression_revision,
    build_issue_outcomes,
    detect_low_increment_sections,
    detect_mechanical_language_issue,
    detect_source_expression_issues,
    evaluate_editorial_dimensions,
    format_diff,
    gate_level_for_severity,
    normalize_gate_issue,
)
from mediaflow.quality.engine import (
    assign_issue_ids,
    build_fix_tasks,
    dedupe_issues,
    mark_task_result,
    normalize_model_issues,
    remove_internal_ids,
    summarize_status,
)

analyze_structure = analyze_structure_quality


def _profile_budget_overflow(before: str, after: str, config: Any) -> str:
    """用户没有显式设字数时不做长度拦截；设了才禁止质量修复把正文撑出上限。"""
    from mediaflow.generation.word_policy import resolve_word_policy

    policy = resolve_word_policy(config)
    if not policy.enforced or policy.maximum <= 0:
        return ""
    import re

    def zh(text: str) -> int:
        return len(re.findall(r"[\u4e00-\u9fff]", text or ""))

    after_chars = zh(after)
    if after_chars <= policy.maximum or after_chars <= zh(before):
        return ""
    return f"修订后正文 {after_chars} 字超出字数上限 {policy.maximum} 字，已保留原文"


def _structure_regression(before: str, after: str) -> str:
    """修订前后结构对比：变差就拒绝，避免「修一处坏一片」。"""
    if after.strip() == before.strip():
        return ""
    from mediaflow.publishers.markdown_validation import validate_markdown_structure

    def profile(text: str) -> tuple[int, int, int]:
        try:
            issues = validate_markdown_structure(text).get("issues") or []
        except Exception:  # noqa: BLE001
            return 0, 0, len(text)
        blockers = sum(1 for item in issues if str(item.get("severity")) == "error")
        duplicates = sum(
            1 for item in issues if str(item.get("code")) == "duplicate_heading"
        )
        return blockers, duplicates, len(text)

    before_blockers, before_duplicates, before_chars = profile(before)
    after_blockers, after_duplicates, after_chars = profile(after)
    if after_duplicates > before_duplicates:
        return f"重复标题 {before_duplicates} → {after_duplicates}"
    if after_blockers > before_blockers:
        return f"结构阻断项 {before_blockers} → {after_blockers}"
    if before_chars and after_chars < before_chars * 0.75:
        return f"正文缩短 {before_chars} → {after_chars} 字"
    from mediaflow.markdown.normalizer import find_duplicate_paragraphs

    before_paragraph_dupes = len(find_duplicate_paragraphs(before))
    after_paragraph_dupes = len(find_duplicate_paragraphs(after))
    if after_paragraph_dupes > before_paragraph_dupes:
        sample = find_duplicate_paragraphs(after)[0]
        return f"新增重复段落（{before_paragraph_dupes} → {after_paragraph_dupes}）：{sample[:30]}"
    return ""


def _normalize_issue(issue: QualityIssue) -> QualityIssue:
    updates: dict[str, str] = {}
    if issue.category not in {"factual", "editorial", "structural", "platform"}:
        updates["category"] = "factual"
    if issue.severity not in {"blocker", "warning", "suggestion"}:
        updates["severity"] = "warning"
    if not issue.location:
        updates["location"] = "全文"
    if not issue.fix_suggestion:
        updates["fix_suggestion"] = "按质量审查意见修复该问题，保持事实与结构不变"
    if issue.revision_status not in {
        "open",
        "task_created",
        "fixed",
        "manual_required",
        "unresolved",
        "ignored",
        "confirmed",
    }:
        updates["revision_status"] = "open"
    return issue.model_copy(update=updates) if updates else issue


_INFERENCE_MARKERS = (
    "推断",
    "推测",
    "我判断",
    "我的判断",
    "我倾向于",
    "大概率",
    "待验证",
    "有待验证",
    "假设",
)


_ARGUMENT_MARKERS = (
    "不等于",
    "并不意味着",
    "不能把",
    "不应该",
    "值得",
    "意味着",
    "可能",
    "我认为",
    "我的判断",
    "与其",
    "不如",
    "素材中没有",
    "素材未提供",
    "素材里没有",
    "没有提供",
    "降低",
    "提升",
    "减少",
)


def _is_labeled_inference(text: str) -> bool:
    """作者已在正文明确标注为推断/判断/假设，或写成作者论证，不算把推断写成事实。"""
    body = text or ""
    return any(
        marker in body for marker in _INFERENCE_MARKERS + _ARGUMENT_MARKERS
    )


_CLAIM_TOKEN_RE = re.compile(
    r"`([^`]{2,60})`"
    r"|([A-Za-z][A-Za-z0-9_.+-]{1,}|\d+(?:\.\d+)?\s*(?:%|ms|s|MB|GB|KB|个|种|条|次)?)"
)
_QUALITATIVE_MIN_TOKENS = 0


def _claim_key_tokens(text: str) -> list[str]:
    """提取可核验的关键 token：标识符、路径、命令、数字/单位。"""
    tokens: list[str] = []
    for backticked, bare in _CLAIM_TOKEN_RE.findall(text or ""):
        token = (backticked or bare or "").strip()
        if len(token) < 2:
            continue
        lowered = token.lower()
        if lowered in {"the", "and", "for", "with", "this", "that", "code", "file"}:
            continue
        tokens.append(token)
    return list(dict.fromkeys(tokens))


def _evidence_mentions(tokens: list[str], store: EvidenceStore | None) -> list[str]:
    if not tokens or store is None:
        return []
    haystack = "\n".join(
        f"{item.claim}\n{item.content}".lower() for item in store.items
    )
    return [token for token in tokens if token.lower() in haystack]


# ---- 硬事实核验：数字、标识符、路径必须逐字出现在证据里 ----

# 通用技术名词（语言/协议/平台/文件格式/通用缩写）不作为「可核验硬 token」，
# 否则任何句子都会因为出现通用技术词被判成「需确认」；具体产品名不在此白名单
_GENERIC_HARD_TOKENS = {
    "api",
    "rust",
    "json",
    "yaml",
    "toml",
    "readme",
    "http",
    "https",
    "url",
    "css",
    "html",
    "js",
    "ts",
    "tsx",
    "jsx",
    "macos",
    "linux",
    "windows",
    "github",
    "npm",
    "git",
    "cli",
    "ui",
    "ux",
    "ai",
    "wasm",
    "editor",
    "markdown",
    "svg",
    "png",
    "license",
    "ci",
    "benchmark",
    "gpu",
    "cpu",
    "mb",
    "gb",
    "ms",
    "ide",
    "sdk",
    "llm",
    "mcp",
    "javascript",
    "typescript",
    "python",
    "node",
    "ios",
    "deb",
    "rpm",
}

_HARD_NUMBER_RE = re.compile(r"\$?\d[\d,]*(?:\.\d+)*")
_HARD_IDENT_RE = re.compile(
    r"\b[A-Za-z][A-Za-z0-9]*(?:[._/-][A-Za-z0-9]+)+\b"  # 路径 / 包名 / 点分标识符
    r"|\b[a-z]+[A-Z][A-Za-z0-9]*\b"  # 驼峰标识符（词边界避免把 TypeScript 截成 ypeScript）
    r"|\b[A-Z]{2,}[A-Za-z0-9]*\b"  # 全大写缩写（如 API / SDK / CLI 等通用技术缩写）
)
_BACKTICK_TOKEN_RE = re.compile(r"`([^`\s]{2,80})`")


def _hard_claim_tokens(text: str) -> list[str]:
    """提取必须逐字可核对的硬 token：数字（含版本号/金额）、标识符、路径。

    命令、整句反引号短语不在此列——它们允许等价改写，不作为事实错误依据。
    """
    body = text or ""
    tokens: list[str] = []
    for token in _HARD_NUMBER_RE.findall(body):
        tokens.append(token.strip())
    for token in _HARD_IDENT_RE.findall(body):
        tokens.append(token.strip())
    for token in _BACKTICK_TOKEN_RE.findall(body):
        if re.search(r"\d", token) or re.search(r"[._/-]", token) or re.search(r"[A-Z]", token[1:]):
            tokens.append(token.strip())
    result: list[str] = []
    for token in tokens:
        if len(token) < 2:
            continue
        if token.lower() in _GENERIC_HARD_TOKENS:
            continue
        # 纯年份/纯小数版本号之外的短数字仍保留（如 42、419），单个数字无意义
        if token.isdigit() and len(token) < 2:
            continue
        if token not in result:
            result.append(token)
    return result


def _normalize_presence(text: str) -> str:
    """逐字核验的归一化：忽略空白与千分位逗号、大小写。"""
    return re.sub(r"[\s,，、]+", "", text or "").lower()


def _claim_evidence_scope(store: EvidenceStore | None, evidence_ids: list[str]) -> list[Any]:
    if store is None:
        return []
    if evidence_ids:
        by_id = store.by_id()
        scoped = [by_id[eid] for eid in evidence_ids if eid in by_id]
        if scoped:
            return scoped
    return list(store.items)


def _missing_hard_tokens(
    tokens: list[str],
    store: EvidenceStore | None,
    evidence_ids: list[str] | None = None,
) -> list[str]:
    if not tokens or store is None:
        return []
    scope = _claim_evidence_scope(store, evidence_ids or [])
    haystack = _normalize_presence(
        "\n".join(f"{item.claim}\n{item.content}" for item in scope)
    )
    missing: list[str] = []
    for token in tokens:
        if _normalize_presence(token) not in haystack:
            missing.append(token)
    return missing


def _claim_issues(
    claims: list[QualityClaim], store: EvidenceStore | None = None
) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    for claim in claims:
        if claim.status == "supported":
            continue
        if _is_labeled_inference(claim.text):
            issues.append(
                QualityIssue(
                    category="factual",
                    code="labeled_inference",
                    severity="suggestion",
                    location="正文",
                    message=f"作者已标注为推断/判断，不计入事实错误：{claim.text[:100]}",
                    fix_suggestion="保持「推断/我判断」等限定词，不要把该句改写成确定事实",
                    excerpt=claim.text[:200],
                    revision_status="confirmed",
                )
            )
            continue
        hard_tokens = _hard_claim_tokens(claim.text)
        missing = _missing_hard_tokens(hard_tokens, store, list(claim.evidence_ids or []))
        if missing:
            # 数字/标识符/路径在证据里找不到 → 直接判定无依据，可自动修复（删除或改写该句）
            issues.append(
                QualityIssue(
                    category="factual",
                    code="unsupported_claim",
                    severity="blocker",
                    location="正文",
                    message=(
                        f"陈述含证据中不存在的数字/标识符（{'、'.join(missing[:3])}）："
                        f"{claim.text[:100]}"
                    ),
                    fix_suggestion=(
                        "删除证据里不存在的数字/标识符，或整句改写成证据支持的事实；无法确认就删掉该句"
                    ),
                    excerpt=claim.text[:200],
                    revision_status="open",
                )
            )
            continue
        if store is not None and hard_tokens and claim.status == "unsupported":
            # 硬 token 都能在证据里找到，但模型认为推断越界 → 保守交人工确认
            issues.append(
                QualityIssue(
                    category="factual",
                    code="claim_needs_confirmation",
                    severity="warning",
                    location="正文",
                    message=f"证据中出现相关标识，表述范围需人工确认：{claim.text[:100]}",
                    fix_suggestion="对照证据原文确认该表述的范围与强度，必要时补上限定词",
                    excerpt=claim.text[:200],
                    revision_status="manual_required",
                )
            )
            continue
        if store is not None and hard_tokens:
            issues.append(
                QualityIssue(
                    category="factual",
                    code="overclaimed_claim",
                    severity="warning",
                    location="正文",
                    message=(
                        "表述超出证据范围（官方声明/推断不能写成实测或普遍结论）："
                        f"{claim.text[:100]}"
                    ),
                    fix_suggestion="补上来源限定（如「按项目 README」）或降级为推断，不要写成实测/普遍结论",
                    excerpt=claim.text[:200],
                    revision_status="open",
                )
            )
            continue
        # 没有可逐字核对的硬 token（或没有证据库）时按模型结论保守处理
        code = "unsupported_claim" if claim.status == "unsupported" else "overclaimed_claim"
        issues.append(
            QualityIssue(
                category="factual",
                code=code,
                severity="blocker",
                location="正文",
                message=(
                    f"陈述缺少证据支持：{claim.text[:100]}"
                    if claim.status == "unsupported"
                    else f"表述超出证据范围（官方声明/推断不能写成实测或普遍结论）：{claim.text[:100]}"
                ),
                fix_suggestion="补充证据或把表述降级为「项目方声称/可能/待验证」；无法确认则删除",
                excerpt=claim.text[:200],
                revision_status="open",
            )
        )
    return issues


_META_DISCOURSE_RE = re.compile(
    r"读完你(?:就)?(?:能|可以|会|应当|应该)"
    r"|往下看|值得继续读"
)
_H2_LINE_RE = re.compile(r"^##\s+")
_SUBJECT_NAME_RE = re.compile(r"项目名称[：:]\s*([^\n]+)")
_GENERIC_SUBJECT_NAMES = {"app", "demo", "src", "code", "project", "readme", "example", "test"}


def _meta_discourse_phrases(text: str) -> list[str]:
    """元话语/大纲腔片段：向读者解释文章结构而不是陈述内容。"""
    return sorted({match.group(0) for match in _META_DISCOURSE_RE.finditer(text or "")})


def _opening_subject_names(store: EvidenceStore | None) -> list[str]:
    """从项目定位证据里取文章对象名（如 owner/repo → repo），取不到则跳过检查。"""
    names: list[str] = []
    if store is None:
        return names
    for item in store.items:
        meta = item.metadata or {}
        if not (meta.get("positioning") or "positioning" in (item.tags or ())):
            continue
        for match in _SUBJECT_NAME_RE.finditer(item.content or ""):
            raw = match.group(1).strip()
            for candidate in (raw, raw.rsplit("/", 1)[-1]):
                cleaned = re.sub(r"\s+", "", candidate).lower()
                if (
                    len(cleaned) >= 3
                    and cleaned not in _GENERIC_SUBJECT_NAMES
                    and candidate.strip() not in names
                ):
                    names.append(candidate.strip())
    return names


def _first_section_text(content: str) -> str:
    """首个 H2 小节的正文（去掉作者引导语引用块与标题行）。"""
    collected: list[str] = []
    seen_heading = False
    for line in (content or "").splitlines():
        if _H2_LINE_RE.match(line):
            if seen_heading:
                break
            seen_heading = True
            continue
        stripped = line.strip()
        if stripped.startswith(">") or stripped.startswith("#"):
            continue
        collected.append(line)
    return "\n".join(collected).strip()


def _opening_subject_issues(content: str, store: EvidenceStore | None) -> list[QualityIssue]:
    """开篇第一节必须出现文章对象名，否则读者看完第一屏不知道文章在介绍什么。"""
    names = _opening_subject_names(store)
    if not names:
        return []
    first_section = _first_section_text(content)
    if not first_section:
        return []
    haystack = re.sub(r"\s+", "", first_section).lower()
    if any(re.sub(r"\s+", "", name).lower() in haystack for name in names):
        return []
    display = "、".join(names[:2])
    return [
        QualityIssue(
            category="editorial",
            code="opening_subject_missing",
            severity="warning",
            location="开头",
            message=(
                f"开篇第一节没有出现文章对象（{display}），读者看完第一节不知道文章在介绍什么，"
                "后文的「它」也没有指代对象"
            ),
            fix_suggestion=(
                "在第一节点名对象（项目/产品名），并用一句自然的话说明本文要回答什么，"
                "不要只在第二节才出现对象名"
            ),
            excerpt=first_section[:200],
            revision_status="open",
        )
    ]


def _meta_discourse_issues(content: str) -> list[QualityIssue]:
    """正文出现「读完你能判断/本文/这一节/后文」等元话语或大纲腔。"""
    phrases = _meta_discourse_phrases(content)
    if not phrases:
        return []
    excerpt = ""
    for block in split_blocks(content):
        if _meta_discourse_phrases(block):
            excerpt = block.strip()[:200]
            break
    return [
        QualityIssue(
            category="editorial",
            code="meta_discourse",
            severity="suggestion",
            location="正文",
            message=(
                f"出现元话语/大纲腔表达（{'、'.join(phrases[:3])}），"
                "像在向读者解释文章结构而不是陈述内容"
            ),
            fix_suggestion=(
                "删除「读完你能判断/往下看/值得继续读」这类说明文句子，"
                "改成直接陈述内容或具体判断"
            ),
            excerpt=excerpt,
            revision_status="open",
        )
    ]


def _revert_introduced_meta_paragraphs(before: str, candidate: str) -> tuple[str, int]:
    """修订中新引入的元话语段落回退到原文（没有对应原文段落则删除该新增段）。"""
    before_phrases = set(_meta_discourse_phrases(before))
    before_blocks = split_blocks(before)
    result: list[str] = []
    reverted = 0
    for block in split_blocks(candidate):
        introduced = [
            phrase
            for phrase in _meta_discourse_phrases(block)
            if phrase not in before_phrases
        ]
        if not introduced:
            result.append(block)
            continue
        match = max(before_blocks, key=lambda item: _token_overlap(block, item), default="")
        if match and _token_overlap(block, match) > 0:
            result.append(match)
        reverted += 1
    if not reverted:
        return candidate, 0
    return join_blocks(result), reverted


class FactualValidationStage(Stage):
    """确定性数字/单位/ID/官方口径 + 模型语义事实审查。"""

    key = "factual_validation"
    label = "事实质量检查"
    reads = ("task_config", "editorial_brief", "evidence_store", "revision_report")
    writes = "factual_validation"
    output_model = FactualQualityReport
    quality_conditions = (
        "数字/单位/版本/命令与素材原文一致",
        "无证据支持的声称被标记为 blocker 或降级",
    )
    accepted_warnings = ("存在需人工确认的事实问题", "证据覆盖不足但未虚构")
    failure_conditions = ("事实审查模型调用失败", "事实报告不符合 FactualQualityReport Schema")
    failure_disposition = "manual_fix"

    async def run(self, inputs: StageInputView, runtime: Any) -> FactualQualityReport:
        config: TaskConfig = inputs.task_config
        brief: EditorialBrief = inputs.editorial_brief
        store: EvidenceStore = inputs.evidence_store
        revision: RevisionReport = inputs.revision_report

        deterministic = check_factual_rules(
            revision.content, store, fact_ledger=revision.fact_ledger
        )
        if not store.items:
            return deterministic

        payload, _ = await runtime.complete_json(
            "gen_factual_validation",
            {
                "article_content": revision.content,
                # 事实校验需要看到证据原文，截断太短会把证据里存在的标识符误判成编造
                "evidence_list": render_evidence_list(store, limit=80, excerpt_chars=900),
                "claims_to_label": "；".join(brief.claims_to_label) or "（无）",
                "custom_instruction": config.custom_instruction or "（无额外要求）",
            },
        )
        known_ids = {item.evidence_id for item in store.items}
        raw_claims = payload.get("claims")
        if not isinstance(raw_claims, list):
            raw_claims = []
        claims: list[QualityClaim] = []
        for raw in raw_claims[:30]:
            if not isinstance(raw, dict):
                continue
            text = str(raw.get("text") or raw.get("claim") or "").strip()
            if not text:
                continue
            status = str(raw.get("status") or "overclaimed").strip().lower()
            if status not in ("supported", "unsupported", "overclaimed"):
                status = "overclaimed"
            evidence_ids = [
                str(x) for x in (raw.get("evidence_ids") or []) if str(x) in known_ids
            ][:6]
            if status == "supported" and not evidence_ids:
                status = "overclaimed"
            claim = QualityClaim(
                text=text[:300],
                status=status,
                evidence_ids=evidence_ids,
                note=str(raw.get("note") or "").strip()[:240],
            )
            claims.append(claim)

        issues = dedupe_issues(deterministic.issues + _claim_issues(claims, store))
        passed = not any(item.severity == "blocker" for item in issues)
        return FactualQualityReport(
            claims=claims,
            issues=issues,
            passed=passed,
            numbers_checked=deterministic.numbers_checked,
            deterministic_checks=deterministic.deterministic_checks,
        )


class StructuralValidationStage(Stage):
    """纯确定性结构质量检查；不调用模型。"""

    key = "structural_validation"
    label = "结构质量检查"
    reads = ("task_config", "platform_profile", "revision_report")
    writes = "structural_validation"
    output_model = StructuralQualityReport
    quality_conditions = (
        "标题层级、代码块、表格与链接结构完整",
        "篇幅与目标字数/平台约束差异在可接受范围",
    )
    accepted_warnings = ("段落偏长/篇幅偏差等建议性问题",)
    failure_conditions = ("结构报告无法生成或不符合 Schema",)
    failure_disposition = "manual_fix"

    async def run(self, inputs: StageInputView, runtime: Any) -> StructuralQualityReport:
        _ = runtime
        config: TaskConfig = inputs.task_config
        revision: RevisionReport = inputs.revision_report
        proxy = inputs.platform_profile
        return analyze_structure_quality(
            revision.content,
            target_words=config.target_words,
            word_policy=resolve_word_policy(config),
            platform_profile=proxy,
        )


def _model_review_payload(
    payload: dict[str, Any] | None,
    category: str,
    *,
    default_code: str,
) -> tuple[list[QualityIssue], str]:
    if not isinstance(payload, dict):
        return [], ""
    summary = str(payload.get("summary") or "").strip()[:300]
    raw_issues = payload.get("issues")
    if raw_issues is None:
        raw_issues = payload.get("findings") or []
    return normalize_model_issues(
        raw_issues,
        category,
        default_code=default_code,
    ), summary


def _extra_issue_id(prefix: str, existing: set[str], index: int) -> str:
    candidate = f"q-{prefix}-{index:03d}"
    while candidate in existing:
        index += 1
        candidate = f"q-{prefix}-{index:03d}"
    return candidate


def _duplicates_text(report: DuplicateViewpointReport) -> str:
    lines = [report.summary] if report.summary else []
    for item in report.findings[:12]:
        lines.append(
            f"- {item.kind}（相似度 {item.similarity}）："
            f"{item.first_location} ↔ {item.second_location}；建议：{item.suggestion}"
        )
    return "\n".join(lines) or "未发现重复观点"


def _merge_model_duplicates(
    report: DuplicateViewpointReport, payload: dict[str, Any] | None
) -> DuplicateViewpointReport:
    if not isinstance(payload, dict):
        return report
    raw = payload.get("duplicate_viewpoints") or payload.get("duplicate_findings")
    if not isinstance(raw, list):
        return report
    findings = list(report.findings)
    existing = {
        (item.kind, item.first_location, item.second_location) for item in findings
    }
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "same_viewpoint").strip()
        first_location = str(
            item.get("first_location") or item.get("location") or "正文"
        ).strip()
        second_location = str(item.get("second_location") or "").strip()
        key = (kind, first_location, second_location)
        if key in existing:
            continue
        existing.add(key)
        try:
            similarity = float(item.get("similarity") or 0)
        except (TypeError, ValueError):
            similarity = 0.0
        findings.append(
            DuplicateViewpointFinding(
                finding_id=f"dup-model-{index:03d}",
                kind=kind,
                similarity=similarity,
                first_location=first_location,
                second_location=second_location,
                first_excerpt=str(item.get("first_excerpt") or "")[:160],
                second_excerpt=str(item.get("second_excerpt") or "")[:160],
                message=str(item.get("message") or "编辑质量模型报告了重复观点")[:300],
                suggestion=str(item.get("suggestion") or "合并或删除重复表达")[:300],
                recommended_action="merge_or_delete_duplicate",
            )
        )
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.kind] = counts.get(finding.kind, 0) + 1
    return DuplicateViewpointReport(
        findings=findings,
        has_duplicates=bool(findings),
        counts_by_kind=counts,
        summary=(
            f"发现 {len(findings)} 处重复观点/结论/caveat/复述："
            + "、".join(f"{key}={value}" for key, value in counts.items())
            if findings
            else "未发现需要处理的重复观点、结论、caveat 或换词复述"
        ),
    )


class FinalQualityGateStage(Stage):
    """模型编辑/平台审查 → 统一维度诊断 → 局部修订（每问题最多 2 次）→ 四层门禁。"""

    key = "final_quality_gate"
    label = "编辑/平台质量审查与发布门禁"
    reads = (
        "task_config",
        "author_profile",
        "platform_profile",
        "editorial_brief",
        "article_outline",
        "title_plan_set",
        "evidence_store",
        "revision_report",
        "factual_validation",
        "structural_validation",
    )
    writes = "validation_report"
    output_model = QualityReport
    quality_conditions = (
        "四层质量问题全部汇总为带 location/fix_suggestion 的 Issue 列表",
        "blocker 与 warning 分层明确，门禁状态可复现",
    )
    accepted_warnings = (
        "质量状态 WARNING（发布前需人工确认）",
        "质量状态 BLOCKED（Run 完成但禁止发布）",
        "部分问题标记 manual_required",
    )
    failure_conditions = ("编辑/平台质量审查模型调用失败", "质量问题修订结果无法应用")
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> QualityReport:
        config: TaskConfig = inputs.task_config
        brief: EditorialBrief = inputs.editorial_brief
        store: EvidenceStore = inputs.evidence_store
        revision: RevisionReport = inputs.revision_report
        factual: FactualQualityReport = inputs.factual_validation
        structural: StructuralQualityReport = inputs.structural_validation
        author_profile: AuthorProfile | None = inputs.author_profile
        platform_profile: PlatformProfile | None = inputs.platform_profile
        outline = inputs.article_outline
        planned_titles: TitleSet | None = inputs.get("title_plan_set")
        fallback_title = (
            (outline.working_title or outline.title)
            if outline is not None
            else revision.title
        )
        if planned_titles is not None:
            title, _ = resolve_title_candidate(
                planned_titles, fallback_title or revision.title
            )
        else:
            title = fallback_title or revision.title
        content = normalize_markdown(
            apply_fixed_brand(revision.content, author_profile)
        ).normalized
        initial_content = content
        article_type = config.article_type.value
        target_audience = config.target_audience or brief.target_reader
        increment_report = getattr(revision, "increment_report", None)

        initial_claim_report = build_claim_attribution_report(content, store)
        initial_duplicates = build_duplicate_viewpoint_report(content)
        initial_expression = evaluate_expression_style(
            content,
            article_type=article_type,
            platform=config.platform,
            author_profile=author_profile,
            target_audience=target_audience,
        )
        initial_actionability = verify_actionability(
            content,
            store,
            article_type=article_type,
            brief=brief,
        )
        base_vars: dict[str, Any] = {
            "article_title": title,
            "article_content": content,
            "article_type_text": render_article_type_guidance(
                    config.article_type, word_policy=resolve_word_policy(config)
                ),
            "platform": config.platform,
            "platform_profile_text": (
                render_platform_profile_text(platform_profile)
                if platform_profile is not None
                else "（无特定平台规范）"
            ),
            "target_audience": target_audience,
            "content_goal": config.content_goal or brief.desired_reader_action,
            "custom_instruction": config.custom_instruction or "（无额外要求）",
            "editorial_brief": brief.model_dump(mode="json"),
            "outline": outline.model_dump(mode="json") if outline is not None else {},
            "outline_text": "",
            "evidence_digest": render_evidence_list(store, limit=36, excerpt_chars=420),
            "fact_ledger": [item.model_dump(mode="json") for item in revision.fact_ledger],
            "fact_ledger_text": _fact_ledger_text(revision),
            "claim_attributions": [
                item.model_dump(mode="json") for item in initial_claim_report.claims
            ],
            "claim_attribution_text": render_claim_attributions_text(
                initial_claim_report.claims
            ),
            "duplicate_viewpoints": initial_duplicates.model_dump(mode="json"),
            "duplicate_viewpoints_text": _duplicates_text(initial_duplicates),
            "expression_evaluation": initial_expression.model_dump(mode="json"),
            "expression_guidance": render_expression_guidance(
                config.article_type.value, config.platform
            ),
            "actionability_report": initial_actionability.model_dump(mode="json"),
            "actionability_text": initial_actionability.summary,
        }

        editorial_payload: dict[str, Any] | None = None
        platform_payload: dict[str, Any] | None = None
        review_errors: list[QualityIssue] = []
        try:
            editorial_payload, _ = await runtime.complete_json(
                "gen_editorial_quality", base_vars
            )
        except StageFailure:
            review_errors.append(
                QualityIssue(
                    category="editorial",
                    code="editorial_review_unavailable",
                    severity="warning",
                    location="全文",
                    message="编辑质量模型审查失败，需人工确认阅读体验与观点质量",
                    fix_suggestion="重试质量审查或人工通读确认",
                    revision_status="manual_required",
                )
            )
        try:
            platform_payload, _ = await runtime.complete_json(
                "gen_platform_quality", base_vars
            )
        except StageFailure:
            review_errors.append(
                QualityIssue(
                    category="platform",
                    code="platform_review_unavailable",
                    severity="warning",
                    location="全文",
                    message="平台质量模型审查失败，需人工确认移动端阅读体验",
                    fix_suggestion="重试质量审查或人工确认平台阅读体验",
                    revision_status="manual_required",
                )
            )

        editorial_issues, editorial_summary = _model_review_payload(
            editorial_payload, "editorial", default_code="editorial_issue"
        )
        platform_issues, platform_summary = _model_review_payload(
            platform_payload, "platform", default_code="platform_issue"
        )
        editorial_duplicates = _merge_model_duplicates(
            initial_duplicates, editorial_payload
        )

        initial_existing = list(factual.issues) + list(editorial_issues) + list(
            structural.issues
        ) + list(platform_issues) + list(review_errors) + list(
            initial_actionability.issues
        ) + list(_opening_subject_issues(content, store)) + list(
            _meta_discourse_issues(content)
        )
        initial_assessment = evaluate_editorial_dimensions(
            content,
            store,
            article_type=article_type,
            platform=config.platform,
            author_profile=author_profile,
            target_audience=target_audience,
            existing_issues=initial_existing,
            duplicate_report=initial_duplicates,
            expression_evaluation=initial_expression,
            increment_report=increment_report,
            actionability=initial_actionability,
            article_brief=brief,
        )

        normalized_initial = [
            normalize_gate_issue(_normalize_issue(issue))
            for issue in (*initial_existing, *initial_assessment.issues)
        ]
        all_issues = dedupe_issues(normalized_initial)
        all_issues = assign_issue_ids(all_issues)
        all_issues, fix_tasks = build_fix_tasks(all_issues)
        revision_attempts: list[QualityRevisionAttempt] = []

        # 1）确定性修复：内部 ID 泄漏直接移除，随后重算确定性规则
        for task in list(fix_tasks):
            if task.action != "remove_internal_ids":
                continue
            before_id_clean = content
            cleaned = normalize_markdown(remove_internal_ids(content)).normalized
            changed = cleaned != content
            content = cleaned
            still_leaking = "internal_id_leak" in {
                issue.code for issue in check_factual_rules(content, store).issues
            }
            status = "applied" if changed and not still_leaking else "failed"
            all_issues, fix_tasks = mark_task_result(
                all_issues,
                fix_tasks,
                task_id=task.task_id,
                status=status,
                fixed_issue_ids=task.issue_ids if status == "applied" else [],
                changed=changed,
                result="已删除正文中的内部 fact/evidence ID" if status == "applied" else "",
                error="" if status == "applied" else "内部 ID 仍存在或未找到可安全删除的 ID",
            )
            fix_tasks = [
                item.model_copy(
                    update={
                        "attempts": 1,
                        "before_content": before_id_clean,
                        "after_content": content,
                        "diff": format_diff(before_id_clean, content),
                    }
                )
                if item.task_id == task.task_id
                else item
                for item in fix_tasks
            ]

        # 2）确定性局部修订：来源表达重复与高置信重复观点；保留数字与事实
        def refresh_diagnostics(current: str) -> dict[str, Any]:
            duplicates = build_duplicate_viewpoint_report(current)
            source_codes = {
                item.code for item in detect_source_expression_issues(current, duplicates)[0]
            }
            low_sections = detect_low_increment_sections(
                current,
                increment_report=(
                    increment_report
                    if current.strip() == initial_content.strip()
                    else None
                ),
            )
            action_report = verify_actionability(
                current, store, article_type=article_type, brief=brief
            )
            current_factual = check_factual_rules(
                current, store, fact_ledger=revision.fact_ledger
            )
            current_structural = analyze_structure_quality(
                current,
                target_words=config.target_words,
                word_policy=resolve_word_policy(config),
                platform_profile=platform_profile,
            )
            expression = evaluate_expression_style(
                current,
                article_type=article_type,
                platform=config.platform,
                author_profile=author_profile,
                target_audience=target_audience,
            )
            return {
                "content": current,
                "duplicates": duplicates,
                "source_codes": source_codes,
                "low_sections": low_sections,
                "actionability": action_report,
                "expression_evaluation": expression,
                "factual_codes": {item.code for item in current_factual.issues},
                "structural_codes": {item.code for item in current_structural.issues},
            }

        def issue_present(issue: QualityIssue, diagnostics: dict[str, Any]) -> bool:
            current = diagnostics["content"]
            code = issue.code.lower()
            if issue.category == "factual":
                deterministic_factual_codes = {
                    "unverified_number",
                    "number_unit_mismatch",
                    "internal_id_leak",
                    "official_claim_as_measured",
                    "official_claim_unattributed",
                    "no_evidence",
                }
                if issue.code in deterministic_factual_codes:
                    if issue.code in diagnostics["factual_codes"]:
                        return True
                    if issue.excerpt:
                        normalized_excerpt = re.sub(r"\s+", "", issue.excerpt).lower()
                        normalized_current = re.sub(r"\s+", "", current).lower()
                        if normalized_excerpt and normalized_excerpt not in normalized_current:
                            return False
                # 模型事实判断（unsupported_claim/冲突结论等）无法用确定性规则证明已消失：
                # 必须保留为未修复/需人工，绝不能静默标记 fixed
                return True
            if issue.category == "structural":
                return issue.code in diagnostics["structural_codes"]
            if (
                issue.dimension == "source_expression_naturalness"
                or any(token in code for token in ("source_qualification", "repeated_disclaimer"))
            ):
                if issue.code.startswith("quality_"):
                    return bool(
                        issue.code in diagnostics["source_codes"]
                        or diagnostics["source_codes"]
                    )
                if issue.excerpt:
                    excerpt = re.sub(r"\s+", "", issue.excerpt).lower()
                    return bool(excerpt and excerpt in re.sub(r"\s+", "", current).lower())
                return True
            deterministic_duplicate_codes = {
                "quality_duplicate_viewpoint",
                "quality_duplicate_conclusion",
                "quality_duplicate_opening_ending",
                "quality_paraphrased_paragraph",
                "quality_repeated_caveat",
            }
            if issue.code in deterministic_duplicate_codes:
                report: DuplicateViewpointReport = diagnostics["duplicates"]
                if not report.findings:
                    return False
                if issue.code == "quality_duplicate_opening_ending":
                    return any(item.kind == "opening_ending_repeat" for item in report.findings)
                if issue.code == "quality_duplicate_conclusion":
                    return any(item.kind == "repeated_conclusion" for item in report.findings)
                if issue.code == "quality_repeated_caveat":
                    return any(item.kind == "repeated_caveat" for item in report.findings)
                if issue.code == "quality_paraphrased_paragraph":
                    return any(item.kind == "paraphrased_paragraph" for item in report.findings)
                return bool(report.findings)
            if issue.dimension == "duplicate_viewpoints" or any(
                token in code for token in ("duplicate", "repetition", "paraphrased", "repeated_caveat")
            ):
                if issue.excerpt:
                    excerpt = re.sub(r"\s+", "", issue.excerpt).lower()
                    return bool(excerpt and excerpt in re.sub(r"\s+", "", current).lower())
                # 模型报告的泛化重复问题若没有可定位摘录，确定性检查无法证明已消除，不能静默修复
                return True
            if issue.code == "quality_conclusion_missing":
                sections = re.split(r"(?m)^##\s+", current)
                tail = sections[-1] if sections else current
                paragraphs = [p for p in re.split(r"\n\s*\n+", tail) if p.strip()]
                ending = "\n".join(paragraphs[-2:]) if paragraphs else tail[-300:]
                return not bool(
                    re.search(
                        r"结论|判断|值得|推荐|建议|适合|不适合|优先|下一步|试用|选择|边界|取舍|我会",
                        ending,
                    )
                )
            if issue.dimension == "section_increment" or "section_low_increment" in code:
                low = diagnostics["low_sections"]
                if not low:
                    return False
                title_match = re.search(r"《([^》]+)》", issue.location or "")
                if title_match:
                    return any(item["section_title"] == title_match.group(1) for item in low)
                return bool(low)
            if issue.dimension == "practical_completeness" or code.startswith("actionability_"):
                return any(item.code == issue.code for item in diagnostics["actionability"].issues)
            if issue.code == "quality_language_mechanical":
                expression = diagnostics.get("expression_evaluation")
                if expression is not None and (
                    expression.overall_score < 45
                    or expression.over_conservative_count >= 3
                    or expression.research_report_term_count >= 3
                ):
                    return True
                return detect_mechanical_language_issue(current)
            if issue.category == "editorial":
                if code == "review_tone":
                    return bool(re.search(r"审稿意见|修改建议|评审意见", current))
                if issue.excerpt:
                    excerpt = re.sub(r"\s+", "", issue.excerpt).lower()
                    return bool(excerpt and excerpt in re.sub(r"\s+", "", current).lower())
                return False
            if issue.category == "platform":
                if issue.excerpt:
                    excerpt = re.sub(r"\s+", "", issue.excerpt).lower()
                    return bool(excerpt and excerpt in re.sub(r"\s+", "", current).lower())
                return False
            return False

        def register_attempts(
            target_issues: list[QualityIssue],
            *,
            task_id: str,
            action: str,
            before: str,
            after: str,
            changed: bool,
            still_present: set[str],
            verification_note: str = "",
            result: str = "",
            error: str = "",
        ) -> None:
            nonlocal all_issues, revision_attempts
            target_ids = {item.issue_id for item in target_issues}
            updated: list[QualityIssue] = []
            for issue in all_issues:
                if issue.issue_id not in target_ids:
                    updated.append(issue)
                    continue
                # 已修复或已达到每问题 2 次上限时不再追加尝试
                if issue.revision_status == "fixed":
                    updated.append(issue)
                    continue
                max_attempts = issue.max_attempts or 2
                if issue.attempts >= max_attempts:
                    updated.append(
                        issue.model_copy(update={"revision_status": "manual_required"})
                    )
                    continue
                attempt_no = issue.attempts + 1
                issue_fixed = issue.issue_id not in still_present
                attempt_status = (
                    "applied"
                    if changed and issue_fixed
                    else ("no_change" if issue_fixed else ("applied" if changed else "failed"))
                )
                attempt = QualityRevisionAttempt(
                    attempt_id=f"att-{len(revision_attempts) + 1:03d}",
                    issue_id=issue.issue_id,
                    task_id=task_id,
                    action=action,
                    dimension=issue.dimension,
                    attempt=attempt_no,
                    max_attempts=max_attempts,
                    status=attempt_status,
                    changed=changed,
                    before=before,
                    after=after,
                    diff=format_diff(before, after),
                    verification_note=(
                        verification_note
                        if issue.issue_id not in still_present
                        else (verification_note or "修订后复检仍发现该问题").strip()
                    ),
                    result=result,
                    error=error,
                )
                revision_attempts.append(attempt)
                new_status = "fixed" if issue_fixed else "unresolved"
                updated.append(
                    issue.model_copy(
                        update={
                            "attempts": attempt_no,
                            "revision_status": new_status,
                            "revision_attempts": [*issue.revision_attempts, attempt],
                        }
                    )
                )
            all_issues = updated

        current_diag = refresh_diagnostics(content)

        # 2a）来源表达自然化（仅在检测到来源重复问题时执行）
        source_targets = [
            issue
            for issue in all_issues
            if issue.revision_status != "fixed"
            and (
                issue.dimension == "source_expression_naturalness"
                or issue.code
                in {"quality_source_qualification_repetition", "quality_repeated_disclaimer"}
            )
        ]
        if source_targets:
            before = content
            # 轻量推荐对来源限定有严格上限，自动修订只允许删减机械重复，
            # 不允许向假设场景/判断段落新注入「按项目 README 的说法」这类前缀
            fixed_content, changes = apply_source_expression_revision(
                content,
                store,
                issues=source_targets,
                allow_inserts=resolve_writing_profile(config).key != "quick_take",
            )
            changed = fixed_content != before
            if changed:
                content = normalize_markdown(fixed_content).normalized
                current_diag = refresh_diagnostics(content)
            still = {
                item.issue_id
                for item in source_targets
                if issue_present(item, current_diag)
            }
            task_id = source_targets[0].revision_task_id or "fix-source"
            register_attempts(
                source_targets,
                task_id=task_id,
                action="naturalize_source_expression",
                before=before,
                after=content,
                changed=changed,
                still_present=still,
                verification_note="来源表达自然化后保留数字与事实归属",
                result="已自然化来源表达" if changed else "",
                error="" if changed else "未找到可安全删除的机械来源重复",
            )
            fix_tasks = [
                task.model_copy(
                    update={
                        "changed": task.changed or changed,
                        "before_content": task.before_content or before,
                        "after_content": content if changed else task.after_content,
                        "diff": task.diff or format_diff(before, content),
                        "result": task.result or ("已自然化来源表达" if changed else task.result),
                    }
                )
                if any(issue_id in task.issue_ids for issue_id in {i.issue_id for i in source_targets})
                else task
                for task in fix_tasks
            ]

        # 2b）重复观点/结论/免责声明局部修订
        duplicate_targets = [
            issue
            for issue in all_issues
            if issue.revision_status != "fixed"
            and issue.code
            in {
                "quality_duplicate_opening_ending",
                "quality_duplicate_conclusion",
                "quality_repeated_caveat",
                "quality_duplicate_viewpoint",
                "quality_paraphrased_paragraph",
            }
        ]
        if duplicate_targets:
            before = content
            duplicate_report = current_diag["duplicates"]
            fixed_content, _changes = apply_duplicate_viewpoint_revision(
                content,
                duplicate_report,
                author_conclusion=brief.author_conclusion or "",
            )
            changed = fixed_content != before
            if changed:
                content = normalize_markdown(fixed_content).normalized
                current_diag = refresh_diagnostics(content)
            still = {
                item.issue_id
                for item in duplicate_targets
                if issue_present(item, current_diag)
            }
            task_id = duplicate_targets[0].revision_task_id or "fix-duplicate"
            register_attempts(
                duplicate_targets,
                task_id=task_id,
                action="dedupe_viewpoints",
                before=before,
                after=content,
                changed=changed,
                still_present=still,
                verification_note="删除/改写重复表达后复检重复观点报告",
                result="已局部处理重复观点" if changed else "",
                error="" if changed else "重复表达包含数字或未达到安全置信度，保留原文等待进一步修订",
            )
            target_ids = {item.issue_id for item in duplicate_targets}
            fix_tasks = [
                task.model_copy(
                    update={
                        "changed": task.changed or changed,
                        "before_content": task.before_content or before,
                        "after_content": content if changed else task.after_content,
                        "diff": task.diff or format_diff(before, content),
                        "result": task.result or ("已局部处理重复观点" if changed else task.result),
                    }
                )
                if any(issue_id in target_ids for issue_id in task.issue_ids)
                else task
                for task in fix_tasks
            ]

        # 2c）模板化套话/机械表达局部替换（保留数字、来源限定与事实）
        language_targets = [
            issue
            for issue in all_issues
            if issue.revision_status != "fixed"
            and issue.code == "quality_language_mechanical"
        ]
        if language_targets:
            before = content
            fixed_content, _changes = apply_mechanical_expression_revision(content)
            changed = fixed_content != before
            if changed:
                content = normalize_markdown(fixed_content).normalized
                current_diag = refresh_diagnostics(content)
            still = {
                item.issue_id
                for item in language_targets
                if issue_present(item, current_diag)
            }
            task_id = language_targets[0].revision_task_id or "fix-language"
            register_attempts(
                language_targets,
                task_id=task_id,
                action="naturalize_language",
                before=before,
                after=content,
                changed=changed,
                still_present=still,
                verification_note="替换模板化套话后复检语言自然度",
                result="已替换模板化表述" if changed else "",
                error="" if changed else "未找到可安全替换的模板化套话",
            )
            target_ids = {item.issue_id for item in language_targets}
            fix_tasks = [
                task.model_copy(
                    update={
                        "changed": task.changed or changed,
                        "before_content": task.before_content or before,
                        "after_content": content if changed else task.after_content,
                        "diff": task.diff or format_diff(before, content),
                        "result": task.result or ("已替换模板化表述" if changed else task.result),
                    }
                )
                if any(issue_id in target_ids for issue_id in task.issue_ids)
                else task
                for task in fix_tasks
            ]

        # 3）模型局部修订循环：每个问题最多 2 次；只接受目标段落修改并保护事实
        # 自动修订对所有形态开启：质量门只报告不修复等于白审（quick_take 也曾被整体关闭）。
        # 每个问题最多 2 轮，改后复检；字数在 free 模式下不受限。
        model_actions = {"fix_factual_claims", "revise_editorial", "revise_platform"}
        fresh_issue_ids: set[str] = set()

        def add_fresh_issue(issue: QualityIssue) -> None:
            nonlocal all_issues
            issue = normalize_gate_issue(_normalize_issue(issue))
            key = (issue.category, issue.code, issue.location, issue.message, issue.excerpt)
            existing = {
                (item.category, item.code, item.location, item.message, item.excerpt)
                for item in all_issues
            }
            if key in existing:
                return
            existing_ids = {item.issue_id for item in all_issues}
            counter = len(existing_ids) + 1
            issue_id = f"q-{counter:03d}"
            while issue_id in existing_ids:
                counter += 1
                issue_id = f"q-{counter:03d}"
            all_issues.append(issue.model_copy(update={"issue_id": issue_id}))
            fresh_issue_ids.add(issue_id)

        for task in list(fix_tasks):
            if task.action not in model_actions:
                continue
            task_before = content
            task_attempts_used = 0
            for _round in range(task.max_attempts or 2):
                task_issues = [
                    issue
                    for issue in all_issues
                    if issue.issue_id in task.issue_ids
                    and issue.revision_status != "fixed"
                    and issue.attempts < (issue.max_attempts or 2)
                ]
                if not task_issues:
                    break
                task_attempts_used += 1
                issue_payload = [
                    issue.model_dump(
                        mode="json",
                        include={
                            "issue_id",
                            "code",
                            "severity",
                            "gate_level",
                            "dimension",
                            "location",
                            "message",
                            "fix_suggestion",
                            "excerpt",
                        },
                    )
                    for issue in task_issues
                ]
                variables = dict(base_vars)
                variables.update(
                    {
                        "article_content": content,
                        "fix_category": task.category,
                        "fix_category_label": {
                            "factual": "事实质量",
                            "editorial": "编辑质量",
                            "platform": "平台质量",
                            "structural": "结构质量",
                        }.get(task.category, task.category),
                        "quality_issues": issue_payload,
                        "quality_issues_text": _issues_text(task_issues),
                        "fact_ledger": [
                            item.model_dump(mode="json") for item in revision.fact_ledger
                        ],
                        "fact_ledger_text": _fact_ledger_text(revision),
                        "actionability_report": current_diag["actionability"].model_dump(
                            mode="json"
                        ),
                        "actionability_text": current_diag["actionability"].summary,
                        "local_only_revision": True,
                    }
                )
                try:
                    payload, _ = await runtime.complete_json("gen_quality_fix", variables)
                except StageFailure as exc:
                    register_attempts(
                        task_issues,
                        task_id=task.task_id,
                        action=task.action,
                        before=content,
                        after=content,
                        changed=False,
                        still_present={item.issue_id for item in task_issues},
                        error=f"质量修复调用失败：{exc.message}",
                    )
                    continue
                before = content
                candidate, _diffs, local_changes = apply_local_content_fix(
                    content,
                    payload,
                    issues=task_issues,
                    task_key=task.action,
                )
                protection = apply_fact_protected_revision(
                    content,
                    candidate,
                    list(revision.fact_ledger),
                    task=task.action,
                )
                meta_cleaned, meta_reverted = _revert_introduced_meta_paragraphs(
                    before, protection.content
                )
                accepted_content = normalize_markdown(meta_cleaned).normalized
                regression = _structure_regression(content, accepted_content)
                if regression:
                    register_attempts(
                        task_issues,
                        task_id=task.task_id,
                        action=task.action,
                        before=content,
                        after=content,
                        changed=False,
                        still_present={item.issue_id for item in task_issues},
                        error=f"修订后结构变差（{regression}），已保留原文",
                    )
                    continue
                budget_overflow = _profile_budget_overflow(
                    content, accepted_content, config
                )
                if budget_overflow:
                    register_attempts(
                        task_issues,
                        task_id=task.task_id,
                        action=task.action,
                        before=content,
                        after=content,
                        changed=False,
                        still_present={item.issue_id for item in task_issues},
                        error=budget_overflow,
                    )
                    continue
                changed = accepted_content.strip() != content.strip()
                if changed:
                    content = accepted_content
                    current_diag = refresh_diagnostics(content)
                    for fresh in current_diag["actionability"].issues:
                        add_fresh_issue(fresh)
                still = {
                    item.issue_id
                    for item in task_issues
                    if issue_present(item, current_diag)
                }
                note_parts: list[str] = []
                if protection.reverted_count:
                    note_parts.append(f"已回退 {protection.reverted_count} 个破坏事实的段落")
                if meta_reverted:
                    note_parts.append(f"已回退 {meta_reverted} 个引入元话语的段落")
                note = "；".join(note_parts) or (
                    "已按目标段落局部修订" if changed else ""
                )
                rejected = next(
                    (
                        item.get("reason", "")
                        for item in local_changes
                        if item.get("action") == "rejected_non_local_rewrite"
                    ),
                    "",
                )
                register_attempts(
                    task_issues,
                    task_id=task.task_id,
                    action=task.action,
                    before=before,
                    after=content,
                    changed=changed,
                    still_present=still,
                    verification_note=note or ("已复检事实/结构/重复/来源/实操问题" if changed else ""),
                    result=note or ("已按质量 Issue 局部修订" if changed else ""),
                    error=(
                        "" if changed else
                        rejected or "模型未对目标段落做有效修改，或修改未通过事实/局部修订约束"
                    ),
                )
                fix_tasks = [
                    item.model_copy(
                        update={
                            "attempts": max(item.attempts, _round + 1),
                            "before_content": item.before_content or task_before,
                            "after_content": content if changed else item.after_content,
                            "diff": item.diff or format_diff(task_before, content),
                            "changed": item.changed or changed,
                            "result": note or item.result,
                        }
                    )
                    if item.task_id == task.task_id
                    else item
                    for item in fix_tasks
                ]
                if not changed:
                    # 不重复发送完全相同的失败请求，但记录本次尝试；后续最多 2 次
                    continue
            # 任务级状态在循环结束后统一更新

        content = normalize_markdown(content).normalized
        rechecked_factual = check_factual_rules(
            content, store, fact_ledger=revision.fact_ledger
        )
        rechecked_structural = analyze_structure_quality(
            content,
            target_words=config.target_words,
            word_policy=resolve_word_policy(config),
            platform_profile=platform_profile,
        )
        all_issues = _merge_rechecked_issues(
            all_issues,
            [
                ("factual", rechecked_factual.issues),
                ("structural", rechecked_structural.issues),
                # 修订后复检开场对象与元话语：修复中丢失对象名或塞进「读完你能判断」都要重新暴露
                (
                    "editorial",
                    [
                        *_opening_subject_issues(content, store),
                        *_meta_discourse_issues(content),
                    ],
                ),
            ],
        )

        # 文章形态：轻量推荐不把“表述范围需确认”当作阻断，只提示；并做形态达成度检查
        writing_profile = resolve_writing_profile(config)
        if writing_profile.key == "quick_take":
            # 与 publishing 阶段使用同一终稿确定性规范化，避免门禁基于旧文本
            # 误判来源限定/章节形态（例如 publishing 会收口多余的来源开头）
            from mediaflow.generation.stages.writing import _normalize_quick_take

            normalized_final = _normalize_quick_take(content)
            if normalized_final != content:
                content = normalized_final
                current_diag = refresh_diagnostics(content)
        if not writing_profile.gate_strict_factual:
            soften = {
                "overclaimed_claim",
                "unsupported_claim",
                "claim_needs_confirmation",
            }
            all_issues = [
                issue.model_copy(update={"severity": "warning"})
                if issue.severity == "blocker" and issue.code in soften
                else issue
                for issue in all_issues
            ]
        # 形态硬阈值：轻量推荐的结构与来源限定不达标必须阻断，字数仍由用户决定、不参与阻断
        profile_hard_keys = {"sections", "source_qualifiers"}
        for check in (
            profile_checks(
                content,
                writing_profile,
                enforce_length=resolve_word_policy(config).enforced,
            )
            if writing_profile.key == "quick_take"
            else []
        ):
            is_hard = check["key"] in profile_hard_keys
            all_issues.append(
                QualityIssue(
                    category="editorial",
                    code=f"profile_{check['key']}",
                    severity="blocker" if is_hard else "warning",
                    location="全文",
                    message=check["message"],
                    fix_suggestion="按文章形态要求调整篇幅、章节数、段落密度或必备要素",
                    revision_status="open",
                )
            )
        all_issues = assign_issue_ids(dedupe_issues(all_issues))
        final_actionability_check = verify_actionability(
            content, store, article_type=article_type, brief=brief
        )
        for fresh in final_actionability_check.issues:
            add_fresh_issue(fresh)

        # 4）参考来源：按正文实际命中证据整理并去重，用户手写参考来源不覆盖
        reference_ids: list[str] = []
        if outline is not None and outline.sections:
            for section in outline.sections:
                for evidence_id in section.evidence_ids:
                    if evidence_id not in reference_ids:
                        reference_ids.append(evidence_id)
        if reference_ids:
            content_with_references = build_reference_section(
                content,
                store,
                policy=config.reference_policy or "auto",
                declared_evidence_ids=reference_ids,
                limit=12 if (config.reference_policy or "auto") == "detailed" else 4,
            )
            if content_with_references != content:
                content = normalize_markdown(content_with_references).normalized

        # 4b）全文级重组审查：信息增量、重复论证、句式骨架、衔接与结尾质量
        whole_review = None
        if outline is not None and outline.sections:
            allocation = build_information_allocation(outline, brief)
            whole_review = build_whole_article_review(
                content,
                outline,
                brief,
                allocation=allocation,
                duplicate_report=build_duplicate_viewpoint_report(content),
            )
            review_issues = [
                QualityIssue(
                    category="editorial",
                    code=f"whole_article_{item['code']}",
                    severity="blocker" if item["severity"] == "blocker" else "warning",
                    location="全文",
                    message=item["message"],
                    fix_suggestion=(
                        "从全文组织角度调整：合并重复论证、删除空洞总结、改写模板化段落骨架"
                        + (
                            "，并按重排建议调整章节顺序"
                            if whole_review.reorder_suggestion
                            else ""
                        )
                    ),
                    revision_status="open",
                )
                for item in whole_review.issues
                if item["severity"] in {"blocker", "warning"}
            ]
            if review_issues:
                all_issues = assign_issue_ids(dedupe_issues([*all_issues, *review_issues]))

        # 4c）发布前引用完整性检查：正文事实 → Evidence → 来源，含版本对齐
        citation_validation = validate_citations(
            content,
            store,
            declared_evidence_ids=reference_ids,
        )
        citation_blockers = [
            QualityIssue(
                category="factual",
                code="citation_empty_url",
                severity="blocker",
                location="参考来源",
                message=item["message"],
                fix_suggestion="删除空链接或补全真实可访问的来源 URL",
                revision_status="open",
            )
            for item in citation_validation.issues
            if item["severity"] == "blocker"
        ]
        if citation_blockers:
            all_issues = assign_issue_ids(dedupe_issues([*all_issues, *citation_blockers]))

        # 5）任务与 Issue 终态：每问题最多 2 次；无法自动修复标记 manual_required，不静默忽略 BLOCKER
        all_issues = [normalize_gate_issue(issue) for issue in all_issues]
        final_issue_by_id = {issue.issue_id: issue for issue in all_issues}
        final_actionability = verify_actionability(
            content, store, article_type=article_type, brief=brief
        )
        normalized_tasks: list[QualityFixTask] = []
        for task in fix_tasks:
            task_issues = [
                final_issue_by_id[issue_id]
                for issue_id in task.issue_ids
                if issue_id in final_issue_by_id
            ]
            if task.action == "remove_internal_ids":
                normalized_tasks.append(task)
                continue
            unresolved_task_issues = [
                issue
                for issue in task_issues
                if issue.revision_status not in {"fixed", "ignored", "confirmed"}
            ]
            if not unresolved_task_issues:
                status = "applied" if (task.changed or task.attempts or task.status == "applied") else "skipped"
                normalized_tasks.append(
                    task.model_copy(
                        update={
                            "status": status,
                            "changed": task.changed or status == "applied",
                            "result": task.result or ("问题已通过修订复检" if status == "applied" else ""),
                            "error": "",
                            "target_locations": sorted(
                                {issue.location for issue in task_issues if issue.location}
                            ),
                            "target_excerpts": sorted(
                                {issue.excerpt for issue in task_issues if issue.excerpt}
                            ),
                            "max_attempts": 2,
                        }
                    )
                )
            elif task.action in model_actions or task.status != "manual_required":
                exhausted = all(
                    issue.attempts >= (issue.max_attempts or 2)
                    for issue in unresolved_task_issues
                )
                status = "manual_required" if (exhausted or task.attempts == 0) else "failed"
                normalized_tasks.append(
                    task.model_copy(
                        update={
                            "status": status,
                            "changed": task.changed,
                            "result": task.result,
                            "error": task.error
                            or (
                                "自动修订达到 2 次上限仍存在该问题，需人工确认"
                                if exhausted
                                else "自动修订未解决全部问题"
                            ),
                            "target_locations": sorted(
                                {issue.location for issue in task_issues if issue.location}
                            ),
                            "target_excerpts": sorted(
                                {issue.excerpt for issue in task_issues if issue.excerpt}
                            ),
                            "max_attempts": 2,
                        }
                    )
                )
            else:
                normalized_tasks.append(task)
        fix_tasks = normalized_tasks

        # 未修复问题全部明确标记 manual_required，并确保有 task 引用（不静默忽略）
        existing_task_ids = {task.task_id for task in fix_tasks}
        counter = 1
        enriched: list[QualityIssue] = []
        for issue in all_issues:
            issue = normalize_gate_issue(issue)
            if issue.revision_status in {"fixed", "ignored", "confirmed"}:
                issue = issue.model_copy(
                    update={
                        "gate_level": gate_level_for_severity(issue.severity)
                        if issue.severity != "blocker"
                        else "BLOCKER"
                    }
                )
                enriched.append(issue)
                continue
            task_id = issue.revision_task_id
            if not task_id:
                task_id = f"fix-m{counter:03d}"
                while task_id in existing_task_ids:
                    counter += 1
                    task_id = f"fix-m{counter:03d}"
                counter += 1
                existing_task_ids.add(task_id)
                fix_tasks.append(
                    QualityFixTask(
                        task_id=task_id,
                        category=issue.category,
                        action="manual_review",
                        issue_ids=[issue.issue_id],
                        instruction=issue.fix_suggestion or "人工核实并修复该质量问题",
                        status="manual_required",
                        result="需人工确认",
                        max_attempts=issue.max_attempts or 2,
                    )
                )
            if issue.category in {"factual", "structural"}:
                issue = issue.model_copy(
                    update={"revision_status": "manual_required"}
                )
            elif issue.attempts >= (issue.max_attempts or 2):
                issue = issue.model_copy(
                    update={"revision_status": "manual_required"}
                )
            else:
                issue = issue.model_copy(
                    update={"revision_status": "manual_required"}
                )
            issue = issue.model_copy(
                update={
                    "revision_task_id": task_id,
                    "gate_level": (
                        "BLOCKER" if issue.severity == "blocker" else gate_level_for_severity(issue.severity)
                    ),
                }
            )
            enriched.append(issue)
        all_issues = dedupe_issues(enriched)
        # 任务状态若仍 pending 且对应 issue 已标记 manual_required，改为 manual_required
        issue_by_id = {issue.issue_id: issue for issue in all_issues}
        fix_tasks = [
            task.model_copy(
                update={
                    "status": "manual_required",
                    "result": task.result or "需人工确认",
                    "target_locations": task.target_locations
                    or sorted(
                        {
                            issue_by_id[iid].location
                            for iid in task.issue_ids
                            if iid in issue_by_id and issue_by_id[iid].location
                        }
                    ),
                    "target_excerpts": task.target_excerpts
                    or sorted(
                        {
                            issue_by_id[iid].excerpt
                            for iid in task.issue_ids
                            if iid in issue_by_id and issue_by_id[iid].excerpt
                        }
                    ),
                }
            )
            if task.status == "pending"
            and any(
                iid in issue_by_id
                and issue_by_id[iid].revision_status == "manual_required"
                for iid in task.issue_ids
            )
            else task
            for task in fix_tasks
        ]

        status, blockers, warnings, suggestions = summarize_status(all_issues)
        factual_issues = [item for item in all_issues if item.category == "factual"]
        editorial_issues_final = [item for item in all_issues if item.category == "editorial"]
        structural_issues = [item for item in all_issues if item.category == "structural"]
        platform_issues_final = [item for item in all_issues if item.category == "platform"]

        def _layer_status(items: list[QualityIssue]) -> str:
            layer_status, _, _, _ = summarize_status(items)
            return layer_status

        factual_report = FactualQualityReport(
            claims=factual.claims,
            issues=factual_issues,
            passed=not any(
                item.severity == "blocker"
                and item.revision_status not in {"fixed", "ignored", "confirmed"}
                for item in factual_issues
            ),
            numbers_checked=rechecked_factual.numbers_checked,
            deterministic_checks=rechecked_factual.deterministic_checks,
        )
        structural_report = StructuralQualityReport(
            issues=structural_issues,
            passed=not any(
                item.severity == "blocker"
                and item.revision_status not in {"fixed", "ignored", "confirmed"}
                for item in structural_issues
            ),
            word_count=rechecked_structural.word_count,
            heading_count=rechecked_structural.heading_count,
            table_count=rechecked_structural.table_count,
            image_count=rechecked_structural.image_count,
            checks=rechecked_structural.checks,
        )
        final_claim_report = build_claim_attribution_report(content, store)
        final_duplicates = build_duplicate_viewpoint_report(content)
        final_duplicates = _merge_model_duplicates(
            final_duplicates,
            {
                "duplicate_viewpoints": [
                    item.model_dump(mode="json")
                    for item in editorial_duplicates.findings
                ]
            },
        )
        final_expression = evaluate_expression_style(
            content,
            article_type=article_type,
            platform=config.platform,
            author_profile=author_profile,
            target_audience=target_audience,
        )
        final_assessment = evaluate_editorial_dimensions(
            content,
            store,
            article_type=article_type,
            platform=config.platform,
            author_profile=author_profile,
            target_audience=target_audience,
            existing_issues=all_issues,
            duplicate_report=final_duplicates,
            expression_evaluation=final_expression,
            increment_report=increment_report,
            actionability=final_actionability,
            article_brief=brief,
        )
        final_dimensions = final_assessment.dimensions
        editorial_report = EditorialQualityReport(
            issues=editorial_issues_final,
            passed=not any(
                item.severity == "blocker"
                and item.revision_status not in {"fixed", "ignored", "confirmed"}
                for item in editorial_issues_final
            ),
            summary=editorial_summary,
            content_hash=content_hash(content),
            dimensions=final_dimensions,
            claim_attributions=final_claim_report.claims,
            claim_attribution_report=final_claim_report,
            duplicate_report=final_duplicates,
            duplicate_viewpoints=final_duplicates,
            expression_evaluation=final_expression,
        )
        platform_report = PlatformQualityReport(
            issues=platform_issues_final,
            passed=not any(
                item.severity == "blocker"
                and item.revision_status not in {"fixed", "ignored", "confirmed"}
                for item in platform_issues_final
            ),
            platform=config.platform,
            summary=platform_summary,
        )
        layers = {
            "factual": _layer_status(factual_issues),
            "editorial": _layer_status(editorial_issues_final),
            "structural": _layer_status(structural_issues),
            "platform": _layer_status(platform_issues_final),
        }
        fixed_issue_ids = [
            item.issue_id
            for item in all_issues
            if item.revision_status in {"fixed", "ignored", "confirmed"}
        ]
        manual_required_issue_ids = [
            item.issue_id
            for item in all_issues
            if item.revision_status == "manual_required"
        ]
        unresolved_issue_ids = [
            item.issue_id
            for item in all_issues
            if item.revision_status not in {"fixed", "ignored", "confirmed"}
        ]
        revision_rounds = max((item.attempts for item in all_issues), default=0)
        if not all_issues:
            termination_reason = "no_issues"
        elif not unresolved_issue_ids:
            termination_reason = "all_issues_fixed"
        elif manual_required_issue_ids:
            termination_reason = "manual_required_remaining"
        else:
            termination_reason = "attempt_limit_reached"
        summary = (
            f"质量状态 {status}；阻断 {len(blockers)} 项、需确认 {len(warnings)} 项、"
            f"建议 {len(suggestions)} 项；已修复 {len(fixed_issue_ids)} 项、"
            f"未修复 {len(unresolved_issue_ids)} 项、需人工 {len(manual_required_issue_ids)} 项；"
            f"事实/编辑/结构/平台="
            f"{layers['factual']}/{layers['editorial']}/"
            f"{layers['structural']}/{layers['platform']}"
        )
        return QualityReport(
            status=status,
            publishable=status != "BLOCKED",
            requires_confirmation=status == "WARNING",
            blocked=status == "BLOCKED",
            factual=factual_report,
            editorial=editorial_report,
            structural=structural_report,
            platform=platform_report,
            issues=all_issues,
            blockers=blockers,
            warnings=warnings,
            suggestions=suggestions,
            fix_tasks=fix_tasks,
            revised_content=content,
            summary=summary,
            content_hash=content_hash(content),
            layers=layers,
            dimensions=final_dimensions,
            revision_attempts=revision_attempts,
            outcomes=build_issue_outcomes(all_issues),
            fixed_issue_ids=fixed_issue_ids,
            unresolved_issue_ids=unresolved_issue_ids,
            manual_required_issue_ids=manual_required_issue_ids,
            revision_rounds=revision_rounds,
            termination_reason=termination_reason,
            actionability=final_actionability,
            claim_attributions=final_claim_report.claims,
            claim_attribution_report=final_claim_report,
            duplicate_report=final_duplicates,
            duplicate_viewpoints=final_duplicates,
            expression_evaluation=final_expression,
            whole_article_review=whole_review.to_dict() if whole_review else None,
            citation_validation=citation_validation.to_dict(),
        )

def _fact_ledger_text(revision: RevisionReport) -> str:
    lines = [
        f"- {item.fact_id} [{item.criticality}] {item.original_claim}"
        for item in revision.fact_ledger
    ]
    return "\n".join(lines) or "（无 Fact Ledger）"


def _issues_text(issues: list[QualityIssue]) -> str:
    lines = []
    for item in issues:
        lines.append(
            f"- {item.issue_id} [{item.severity}] {item.code} @ {item.location}: "
            f"{item.message}；建议：{item.fix_suggestion}"
        )
    return "\n".join(lines) or "（无）"


def _merge_rechecked_issues(
    all_issues: list[QualityIssue],
    rechecked: list[tuple[str, list[QualityIssue]]],
) -> list[QualityIssue]:
    """把重新确定性检查结果与已有 Issue 合并：仍存在则保持未解决，已消失则可标记 fixed。"""
    new_issues = list(all_issues)
    for category, refreshed in rechecked:
        old_items = [item for item in all_issues if item.category == category]
        old_by_code: dict[str, list[QualityIssue]] = {}
        for item in old_items:
            old_by_code.setdefault(item.code, []).append(item)
        existing_ids = {item.issue_id for item in new_issues}
        for fresh in refreshed:
            key = (fresh.category, fresh.code, fresh.location, fresh.message)
            matched = next(
                (
                    item
                    for item in new_issues
                    if (item.category, item.code, item.location, item.message) == key
                ),
                None,
            )
            if matched is not None:
                if matched.revision_status == "fixed":
                    new_issues = [
                        item.model_copy(update={"revision_status": "unresolved"})
                        if item.issue_id == matched.issue_id
                        else item
                        for item in new_issues
                    ]
                continue
            old = next(
                (item for item in old_by_code.get(fresh.code, []) if item.revision_task_id),
                None,
            )
            if old is not None:
                fresh = fresh.model_copy(
                    update={
                        "issue_id": old.issue_id,
                        "revision_status": "unresolved",
                        "revision_task_id": old.revision_task_id,
                    }
                )
            else:
                fresh = fresh.model_copy(
                    update={
                        "issue_id": _extra_issue_id(category[:3], existing_ids, len(existing_ids) + 1)
                    }
                )
            existing_ids.add(fresh.issue_id)
            new_issues.append(fresh)
    return dedupe_issues(new_issues)


class PublishingStage(Stage):
    key = "publishing"
    label = "发布打包与门禁"
    reads = ("task_config", "final_article", "validation_report", "platform_profile")
    writes = "publication_package"
    output_model = PublicationPackage
    quality_conditions = (
        "文章成功落库并返回 article_id",
        "发布包的 gate_status / ready_to_publish 与质量报告一致",
    )
    accepted_warnings = ("质量门禁 BLOCKED/WARNING 时仍生成发布包供预览",)
    failure_conditions = ("文章落库失败或未返回 article_id",)
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> PublicationPackage:
        config: TaskConfig = inputs.task_config
        article: FinalArticle = inputs.final_article
        report: QualityReport = inputs.validation_report
        article_id = await runtime.persist_article(
            config.article_id, article, config, report
        )
        if not article_id:
            raise StageFailure(
                "content_application_failed",
                "文章落库失败，未返回 article_id",
                category="content_application",
            )
        return PublicationPackage(
            article_id=article_id,
            title=article.title,
            platform=config.platform,
            content=article.content,
            word_count=article.word_count,
            gate_status=report.status,
            ready_to_publish=report.publishable,
            requires_confirmation=report.requires_confirmation,
            summary=report.summary,
            title_candidate_id=article.title_candidate_id,
        )
