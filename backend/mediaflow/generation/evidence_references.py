"""证据引用自动整理与发布前完整性校验。

复用既有 EvidenceStore / EvidenceItem / citation_url / attach_reference_section，
不另建证据系统：
- 正文事实 → Evidence ID → 原始来源（URL / 文件路径 / 行号 / commit / 文件 SHA）
- 文末参考来源根据正文实际命中的证据生成并去重；用户手写的参考来源不自动覆盖
- 发布前校验引用完整性、URL、源码路径、证据有效性与证据版本
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mediaflow.evidence import EvidenceItem, EvidenceStore
from mediaflow.evidence.citations import is_http_url
from mediaflow.research.engine import (
    _looks_like_path,
    attach_reference_section,
    github_repo_url,
)

_REF_HEADING_RE = re.compile(r"^#{1,6}\s+参考来源\s*$", re.M)
_URL_RE = re.compile(r"https?://[^\s)\]>，。；、]+", re.I)
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？.!?])")
_PATH_RE = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.[A-Za-z0-9]+")
_EMPTY_LINK_RE = re.compile(r"\]\(\s*\)")
_STOP = {
    "一个", "这个", "那个", "可以", "需要", "如何", "什么", "为什么", "是否", "以及",
    "并且", "但是", "因为", "所以", "通过", "对于", "我们", "读者", "文章", "本章",
    "项目", "工具", "方案", "能力", "问题", "场景", "使用", "实现", "介绍",
    "代价", "证据", "分析", "推断", "判断", "性质", "体验", "编造", "结合", "标明",
    "说明", "模块", "源码", "结构", "结论", "取舍", "依据", "回答", "哪些", "基于",
}
_UNVERIFIED_CLAIM_RE = re.compile(r"已独立验证|独立实测|实测结论|已验证性能")


def _tokens(text: str) -> set[str]:
    out: set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text or ""):
        for index in range(len(run) - 1):
            bigram = run[index : index + 2]
            if bigram not in _STOP:
                out.add(bigram)
    for token in re.findall(r"[A-Za-z_][A-Za-z0-9_.-]{2,}|\d+(?:\.\d+)?", text or ""):
        lowered = token.lower()
        if lowered not in _STOP and len(lowered) >= 2:
            out.add(lowered)
    return out


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text or ""))


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for block in re.split(r"\n\s*\n+", text or ""):
        stripped = block.strip()
        if not stripped or stripped.startswith(("#", "```", "|", ">", "![")):
            continue
        for sentence in _SENTENCE_SPLIT_RE.split(stripped):
            clean = sentence.strip()
            if len(clean) >= 8:
                out.append(clean)
    return out


def _split_reference_section(content: str) -> tuple[str, str]:
    """返回 (正文, 参考来源章节原文)；没有参考来源章节时第二段为空串。"""
    text = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    match = _REF_HEADING_RE.search(text)
    if not match:
        return text.rstrip(), ""
    end = len(text)
    for heading in re.finditer(r"^#{1,6}\s+", text[match.end() :], re.M):
        end = match.end() + heading.start()
        break
    return text[: match.start()].rstrip(), text[match.start() : end].strip()


def _reference_urls_raw(section: str) -> list[str]:
    return [url.rstrip(".,;:)") for url in _URL_RE.findall(section or "") if url.rstrip(".,;:)")]


def _reference_urls(section: str) -> list[str]:
    return list(dict.fromkeys(_reference_urls_raw(section)))


def _evidence_matches_text(item: EvidenceItem, text: str) -> bool:
    """确定性判断正文是否真的使用了这条证据（数字/路径/符号/术语命中）。"""
    if not text.strip():
        return False
    item_text = f"{item.claim}\n{item.content}\n{item.file_path} {item.symbol}"
    if item.file_path and item.file_path in text:
        return True
    if item.symbol and len(item.symbol) >= 3 and item.symbol in text:
        return True
    url = item.citation_url or item.source_url
    if url and url in text:
        return True
    item_numbers = _numbers(item_text)
    text_numbers = _numbers(text)
    if item_numbers and text_numbers and item_numbers & text_numbers:
        return True
    item_tokens = _tokens(item_text)
    text_tokens = _tokens(text)
    if not item_tokens or not text_tokens:
        return False
    overlap = len(item_tokens & text_tokens)
    return overlap >= 2 or (len(item_tokens) <= 3 and overlap >= 1)


@dataclass(frozen=True)
class BodyEvidenceTrace:
    """正文片段到证据 ID 再到原始来源的一条可审计追踪记录。"""

    evidence_id: str
    source_url: str
    citation_url: str
    source_type: str
    file_path: str
    commit_sha: str
    file_sha: str
    collected_at: str
    evidence_version: str
    evidence_type: str
    verification_status: str
    public_citation_allowed: bool
    matched_snippets: tuple[str, ...] = ()
    sections: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "evidence_id": self.evidence_id,
            "source_url": self.source_url,
            "citation_url": self.citation_url,
            "source_type": self.source_type,
            "file_path": self.file_path,
            "commit_sha": self.commit_sha,
            "file_sha": self.file_sha,
            "collected_at": self.collected_at,
            "evidence_version": self.evidence_version,
            "evidence_type": self.evidence_type,
            "verification_status": self.verification_status,
            "public_citation_allowed": self.public_citation_allowed,
            "matched_snippets": list(self.matched_snippets),
            "sections": list(self.sections),
        }


@dataclass(frozen=True)
class BodyEvidenceTraceReport:
    traces: tuple[BodyEvidenceTrace, ...] = ()
    declared_unused: tuple[str, ...] = ()
    used_evidence_ids: tuple[str, ...] = ()

    def by_id(self) -> dict[str, BodyEvidenceTrace]:
        return {trace.evidence_id: trace for trace in self.traces}

    def to_dict(self) -> dict[str, object]:
        return {
            "traces": [trace.to_dict() for trace in self.traces],
            "declared_unused": list(self.declared_unused),
            "used_evidence_ids": list(self.used_evidence_ids),
        }


def trace_body_evidence(
    content: str,
    store: EvidenceStore,
    *,
    declared_evidence_ids: tuple[str, ...] | list[str] = (),
) -> BodyEvidenceTraceReport:
    """从正文确定性反查实际使用到的证据，并记录文件路径/版本/命中片段。"""
    body, _ = _split_reference_section(content)
    sentences = _sentences(body)
    heads = list(re.finditer(r"^##\s+(.+?)\s*$", body, re.M))
    section_blocks = [
        (
            match.group(1).strip(),
            body[match.end() : heads[idx + 1].start() if idx + 1 < len(heads) else len(body)],
        )
        for idx, match in enumerate(heads)
    ]
    traces: list[BodyEvidenceTrace] = []
    for item in store.items:
        if not item.public_citation_allowed:
            continue
        hits = [sentence for sentence in sentences if _evidence_matches_text(item, sentence)]
        if not hits:
            continue
        hit_sections = tuple(
            title
            for title, block in section_blocks
            if any(sentence in block for sentence in hits)
        )
        traces.append(
            BodyEvidenceTrace(
                evidence_id=item.evidence_id,
                source_url=item.source_url,
                citation_url=item.citation_url,
                source_type=item.source_type,
                file_path=item.file_path,
                commit_sha=item.commit_sha,
                file_sha=item.file_sha,
                collected_at=item.collected_at,
                evidence_version=item.evidence_version,
                evidence_type=item.evidence_type.value,
                verification_status=item.verification_status.value,
                public_citation_allowed=item.public_citation_allowed,
                matched_snippets=tuple(hit[:120] for hit in hits[:3]),
                sections=hit_sections[:3],
            )
        )
    used = {trace.evidence_id for trace in traces}
    declared_unused = tuple(
        eid for eid in dict.fromkeys(declared_evidence_ids) if eid not in used
    )
    return BodyEvidenceTraceReport(
        traces=tuple(traces),
        declared_unused=declared_unused,
        used_evidence_ids=tuple(used),
    )


def _has_manual_references(section: str) -> bool:
    """只要用户手写了参考来源链接或条目，就不自动覆盖。"""
    if not section.strip():
        return False
    lines = [line.strip() for line in section.splitlines()[1:] if line.strip()]
    return any(
        _URL_RE.search(line) or line.startswith(("-", "*", "1."))
        for line in lines
    )


def build_reference_section(
    content: str,
    store: EvidenceStore,
    *,
    policy: str = "auto",
    declared_evidence_ids: tuple[str, ...] | list[str] = (),
    limit: int = 12,
    preserve_manual: bool = True,
) -> str:
    """根据正文实际命中的证据整理文末参考来源；手写参考来源保持不变。"""
    body, existing_ref = _split_reference_section(content)
    if preserve_manual and _has_manual_references(existing_ref):
        return content
    trace_report = trace_body_evidence(body, store, declared_evidence_ids=declared_evidence_ids)
    evidence_ids = list(trace_report.used_evidence_ids)
    if not evidence_ids:
        by_id = store.by_id()
        evidence_ids = [
            eid
            for eid in dict.fromkeys(declared_evidence_ids)
            if eid in by_id and by_id[eid].public_citation_allowed
        ]
    if not evidence_ids:
        return body
    return attach_reference_section(
        body,
        store,
        evidence_ids=evidence_ids,
        limit=limit,
        policy=policy,
    )


@dataclass(frozen=True)
class EvidenceVersionSnapshot:
    evidence_id: str
    repository: str
    commit_sha: str
    file_path: str
    file_sha: str
    collected_at: str
    evidence_version: str
    source_url: str = ""
    source_type: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "evidence_id": self.evidence_id,
            "repository": self.repository,
            "commit_sha": self.commit_sha,
            "file_path": self.file_path,
            "file_sha": self.file_sha,
            "collected_at": self.collected_at,
            "evidence_version": self.evidence_version,
            "source_url": self.source_url,
            "source_type": self.source_type,
        }


def build_evidence_version_index(store: EvidenceStore) -> dict[str, EvidenceVersionSnapshot]:
    """记录每条证据的仓库、commit、文件 SHA、采集时间与证据版本（本地存储即可）。"""
    index: dict[str, EvidenceVersionSnapshot] = {}
    for item in store.items:
        repo = github_repo_url(item.source_url) or item.source_url or item.source_id
        index[item.evidence_id] = EvidenceVersionSnapshot(
            evidence_id=item.evidence_id,
            repository=repo,
            commit_sha=item.commit_sha,
            file_path=item.file_path,
            file_sha=item.file_sha,
            collected_at=item.collected_at,
            evidence_version=item.evidence_version,
            source_url=item.source_url,
            source_type=item.source_type,
        )
    return index


def detect_stale_evidence(
    stored_index: dict[str, EvidenceVersionSnapshot],
    current_store: EvidenceStore,
) -> list[dict[str, str]]:
    """对照当前采样的证据版本，判断历史证据是否可能过期（不自动替换来源）。"""
    current_index = build_evidence_version_index(current_store)
    stale: list[dict[str, str]] = []
    for evidence_id, old in stored_index.items():
        now = current_index.get(evidence_id)
        if now is None:
            stale.append(
                {
                    "evidence_id": evidence_id,
                    "reason": "evidence_missing_in_current_store",
                    "stored_version": old.evidence_version,
                    "current_version": "",
                }
            )
            continue
        if old.commit_sha and now.commit_sha and old.commit_sha != now.commit_sha:
            reason = "commit_sha_changed"
        elif old.file_sha and now.file_sha and old.file_sha != now.file_sha:
            reason = "file_sha_changed"
        elif old.evidence_version and old.evidence_version != now.evidence_version:
            reason = "evidence_version_changed"
        else:
            continue
        stale.append(
            {
                "evidence_id": evidence_id,
                "reason": reason,
                "stored_version": old.evidence_version,
                "current_version": now.evidence_version,
            }
        )
    return stale


@dataclass(frozen=True)
class CitationValidationReport:
    passed: bool
    checks: dict[str, bool] = field(default_factory=dict)
    metrics: dict[str, int] = field(default_factory=dict)
    issues: list[dict[str, str]] = field(default_factory=list)
    trace_report: BodyEvidenceTraceReport = field(default_factory=BodyEvidenceTraceReport)
    version_index: dict[str, dict[str, str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "checks": dict(self.checks),
            "metrics": dict(self.metrics),
            "issues": [dict(item) for item in self.issues],
            "trace_report": self.trace_report.to_dict(),
            "version_index": {k: dict(v) for k, v in self.version_index.items()},
        }

    def render(self) -> str:
        lines = ["【证据引用完整性检查】", "结论：" + ("通过" if self.passed else "存在需处理的问题")]
        for issue in self.issues[:12]:
            lines.append(f"- [{issue['severity']}] {issue['code']}：{issue['message']}")
        return "\n".join(lines)


def validate_citations(
    content: str,
    store: EvidenceStore,
    *,
    declared_evidence_ids: tuple[str, ...] | list[str] = (),
    current_repository_version: dict[str, str] | None = None,
    current_store: EvidenceStore | None = None,
) -> CitationValidationReport:
    """发布前核对：正文事实、Evidence ID、来源 URL、源码路径与证据版本。"""
    body, ref_section = _split_reference_section(content)
    trace_report = trace_body_evidence(
        body, store, declared_evidence_ids=declared_evidence_ids
    )
    by_id = store.by_id()
    ref_urls = _reference_urls(ref_section)
    raw_ref_urls = _reference_urls_raw(ref_section)
    url_to_items: dict[str, list[EvidenceItem]] = {}
    for item in store.items:
        for url in {item.citation_url, item.source_url, github_repo_url(item.source_url)}:
            if is_http_url(url):
                url_to_items.setdefault(url, []).append(item)

    issues: list[dict[str, str]] = []

    def add(code: str, severity: str, message: str, evidence_id: str = "", url: str = "") -> None:
        issues.append(
            {
                "code": code,
                "severity": severity,
                "message": message,
                "evidence_id": evidence_id,
                "url": url,
            }
        )

    # 1) 正文事实可追溯到证据
    has_body_evidence = bool(trace_report.traces)
    checks: dict[str, bool] = {"body_facts_traceable": has_body_evidence}
    if store.items and not has_body_evidence:
        add("body_facts_untraceable", "warning", "正文未匹配到任何可追溯证据")

    # 2) URL 非空、无重复、有效
    empty_links = len(_EMPTY_LINK_RE.findall(ref_section or ""))
    checks["no_empty_url"] = empty_links == 0
    if empty_links:
        add("empty_reference_url", "blocker", f"参考来源存在 {empty_links} 个空链接")
    duplicate_urls = sorted({url for url in raw_ref_urls if raw_ref_urls.count(url) > 1})
    checks["no_duplicate_url"] = not duplicate_urls
    if duplicate_urls:
        add("duplicate_reference_url", "warning", "参考来源存在重复链接：" + "、".join(duplicate_urls[:3]))

    # 3) 正文使用的证据应在文末有对应来源（auto 策略允许折叠到仓库主页）
    missing_refs: list[str] = []
    for trace in trace_report.traces:
        candidates = {
            trace.citation_url,
            trace.source_url,
            github_repo_url(trace.source_url),
        }
        if not any(candidate in ref_urls for candidate in candidates if candidate):
            missing_refs.append(trace.evidence_id)
    checks["used_evidence_cited"] = not missing_refs
    for eid in missing_refs[:5]:
        add("missing_reference", "warning", f"正文使用了证据 {eid}，但文末缺少对应来源", eid)

    # 4) 文末来源应确实被正文使用（排除 auto 折叠的仓库主页由多条源码证据共享的情况）
    used_urls: set[str] = set()
    for trace in trace_report.traces:
        for candidate in (trace.citation_url, trace.source_url, github_repo_url(trace.source_url)):
            if candidate:
                used_urls.add(candidate)
    unused_urls = [
        url
        for url in ref_urls
        if url not in used_urls
        and not any(
            item.evidence_id in set(trace_report.used_evidence_ids)
            for item in url_to_items.get(url, [])
        )
    ]
    checks["no_unused_references"] = not unused_urls
    for url in unused_urls[:5]:
        add("unused_reference", "warning", "文末来源未在正文实际使用：" + url, url=url)

    # 5) 源码路径有效性
    body_paths = sorted(set(_PATH_RE.findall(body)))
    invalid_paths = [
        path
        for path in body_paths
        if _looks_like_path(path) and store.sampled_paths() and not store.has_sampled_path(path)
    ]
    checks["source_paths_valid"] = not invalid_paths
    for path in invalid_paths[:5]:
        add("invalid_source_path", "warning", f"正文源码路径未实际采样：{path}")

    # 6) 证据有效性：引用的证据存在、允许公开引用、URL 是 http(s)
    invalid_evidence = [
        trace.evidence_id
        for trace in trace_report.traces
        if trace.evidence_id not in by_id
        or not trace.public_citation_allowed
        or not is_http_url(trace.citation_url or trace.source_url)
    ]
    checks["evidence_valid"] = not invalid_evidence
    for eid in invalid_evidence[:5]:
        add("invalid_evidence", "warning", f"证据 {eid} 无效或不可公开引用", eid)

    # 7) 未核验来源不伪装成已验证结论
    disguised = [
        line.strip()[:120]
        for line in (ref_section or "").splitlines()
        if _UNVERIFIED_CLAIM_RE.search(line)
        and any(
            item.verification_status.value == "unverified"
            for item in url_to_items.get(
                next((url for url in _URL_RE.findall(line) if url in url_to_items), ""), []
            )
        )
    ]
    checks["unverified_not_disguised"] = not disguised
    for line in disguised[:5]:
        add("unverified_source_disguised", "warning", "未核验来源被表述为已验证：" + line)

    # 8) 证据版本与当前仓库版本对齐（只提示，不自动替换）
    version_index = {
        eid: snap.to_dict()
        for eid, snap in build_evidence_version_index(store).items()
        if eid in set(trace_report.used_evidence_ids)
    }
    current_inputs = current_repository_version or {}
    version_mismatches: list[dict[str, str]] = []
    expected_commit = str(current_inputs.get("commit_sha") or "")
    blob_sha = re.search(r"/blob/([0-9a-f]{6,40})/", ref_section or "")
    if expected_commit and blob_sha and not expected_commit.startswith(blob_sha.group(1)):
        version_mismatches.append(
            {
                "evidence_id": "",
                "reason": "commit_sha_changed",
                "message": (
                    f"参考来源链接基于旧 commit {blob_sha.group(1)}，"
                    f"当前仓库为 {expected_commit[:7]}，可能已过期"
                ),
            }
        )
    if current_inputs:
        expected_files = current_inputs.get("file_shas") or {}
        for trace in trace_report.traces:
            if (
                expected_commit
                and trace.commit_sha
                and trace.commit_sha != expected_commit
            ):
                version_mismatches.append(
                    {
                        "evidence_id": trace.evidence_id,
                        "reason": "commit_sha_changed",
                        "message": f"证据 {trace.evidence_id} 基于旧 commit，可能已过期",
                    }
                )
            elif (
                isinstance(expected_files, dict)
                and trace.file_path
                and trace.file_sha
                and str(expected_files.get(trace.file_path) or "") not in ("", trace.file_sha)
            ):
                version_mismatches.append(
                    {
                        "evidence_id": trace.evidence_id,
                        "reason": "file_sha_changed",
                        "message": f"证据 {trace.evidence_id} 的文件 {trace.file_path} 已变化，可能已过期",
                    }
                )
    if current_store is not None:
        version_mismatches.extend(
            {
                "evidence_id": item["evidence_id"],
                "reason": item["reason"],
                "message": f"证据 {item['evidence_id']} 版本已变化（{item['reason']}），需人工复核",
            }
            for item in detect_stale_evidence(
                {eid: EvidenceVersionSnapshot(**snap) for eid, snap in version_index.items()},
                current_store,
            )
        )
    checks["evidence_version_aligned"] = not version_mismatches
    for mismatch in version_mismatches[:5]:
        add("stale_evidence", "warning", mismatch["message"], mismatch["evidence_id"])

    metrics = {
        "body_evidence_count": len(trace_report.traces),
        "reference_url_count": len(ref_urls),
        "duplicate_url_count": len(duplicate_urls),
        "empty_url_count": empty_links,
        "missing_reference_count": len(missing_refs),
        "unused_reference_count": len(unused_urls),
        "invalid_path_count": len(invalid_paths),
        "stale_evidence_count": len(version_mismatches),
    }
    passed = not any(item["severity"] == "blocker" for item in issues)
    return CitationValidationReport(
        passed=passed,
        checks=checks,
        metrics=metrics,
        issues=issues,
        trace_report=trace_report,
        version_index=version_index,
    )
