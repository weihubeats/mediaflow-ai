"""事实证据链（FactEvidence）：统一结构、确定性验证、覆盖率与参考来源。

原则：
- 数字/版本/性能指标不能只靠「字符串出现在素材里」判定为真：
  必须同时校验数字紧邻的语义单位（如「100 个节点」≠「100 个用户」）；
- GitHub 源码证据保留文件路径、行号与 commit SHA；博客保留 URL/标题/段落定位；
- 所有验证均为确定性规则，不依赖额外基础设施，结果落 stage_outputs 与 fact_evidences 表。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

FACT_TYPES = (
    "numeric",
    "performance",
    "version",
    "feature",
    "architecture",
    "claim",
    "command",
    "quote",
    "other",
)

EVIDENCE_TYPES = (
    "README",
    "SOURCE_CODE",
    "DOCUMENTATION",
    "BLOG",
    "RELEASE",
    "ISSUE",
    "MANUAL_INPUT",
)

VERIFICATION_STATUSES = ("VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "CONFLICTED")

UNCERTAINTY_MARKERS = (
    "据称", "可能", "预计", "尚未证实", "未证实", "待核实", "无法确认", "无法核实",
    "尚未核实", "未核实", "素材未提供", "未在来源", "仅供参考", "尚不确定", "有待确认",
    "不同来源", "存在冲突", "尚无证据", "未找到直接证据", "未经证实",
)

_EVIDENCE_ALIASES = {
    "FILE": "SOURCE_CODE",
    "CODE": "SOURCE_CODE",
    "SOURCE": "SOURCE_CODE",
    "SOURCE_CODE": "SOURCE_CODE",
    "GITHUB": "SOURCE_CODE",
    "README": "README",
    "DOC": "DOCUMENTATION",
    "DOCS": "DOCUMENTATION",
    "DOCUMENTATION": "DOCUMENTATION",
    "API": "DOCUMENTATION",
    "BLOG": "BLOG",
    "ARTICLE": "BLOG",
    "WEB": "BLOG",
    "POST": "BLOG",
    "TWITTER": "BLOG",
    "RELEASE": "RELEASE",
    "ISSUE": "ISSUE",
    "PR": "ISSUE",
    "MANUAL": "MANUAL_INPUT",
    "MANUAL_INPUT": "MANUAL_INPUT",
    "TEXT": "MANUAL_INPUT",
}

_PATH_RE = re.compile(
    r"[\w./-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|md|rst|json|toml|yaml|yml|sh|rb|php|c|cpp|h|cs|swift|vue|svelte)",
    re.IGNORECASE,
)
_NUM_RE = re.compile(r"\d+(?:\.\d+)*")
_CLAIM_RE = re.compile(
    r"\d+(?:\.\d+)*(?:\s*(?:%|％|倍|万|亿|ms|毫秒|秒|分钟|小时|天|GB|MB|KB|TB|个|条|次|张|人|节点|用户|线程|并发|核|行|字|字符))?"
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")


@dataclass
class FactEvidence:
    fact_id: str = ""
    fact_text: str = ""
    fact_type: str = "claim"
    source_id: str = ""
    source_url: str = ""
    source_title: str = ""
    source_location: str = ""
    source_excerpt: str = ""
    source_file_path: str = ""
    source_line_start: int | None = None
    source_line_end: int | None = None
    evidence_type: str = "MANUAL_INPUT"
    confidence: float = 0.0
    verification_status: str = "UNVERIFIED"
    # ---- 扩展字段（多来源 / 冲突 / 人工干预 / 源码版本）----
    commit_sha: str = ""
    supporting_sources: list[dict] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    verification_note: str = ""
    manual_override: str = ""  # "" | "confirmed" | "speculation"
    # 来源研究链路：source_research 产出的源码事实，便于审计/测试与区分 README 事实
    fact_evidence_source: str = ""
    research_origin: str = ""
    # Benchmark 研究链路：可选的技术证据扩展（metric_name/definition/method/scope/
    # environment/conditions/limitations 等）。仅性能/指标事实带此字段；与 FactEvidence
    # 重复的 evidence_* / verified_status 字段不在这里重复存储，由
    # benchmark_research.benchmark_evidence_view() 统一映射。
    benchmark: dict = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> FactEvidence:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


def normalize_evidence_type(value: Any, default: str = "MANUAL_INPUT") -> str:
    key = str(value or "").strip().upper().replace("-", "_").replace(" ", "_")
    return _EVIDENCE_ALIASES.get(key, default)


def normalize_fact_type(value: Any, fact_text: str = "") -> str:
    key = str(value or "").strip().lower()
    if key in FACT_TYPES:
        return key
    text = fact_text or ""
    if re.search(r"%|％|性能|吞吐|延迟|耗时|qps|qps|倍|加速|提升", text, re.IGNORECASE):
        return "performance"
    if re.search(r"\bv?\d+\.\d+(?:\.\d+)?\b|版本", text):
        return "version"
    if re.search(r"\d", text):
        return "numeric"
    if re.search(r"(?:pip|npm|yarn|docker|git|curl|brew)\s+[a-z-]+", text, re.IGNORECASE):
        return "command"
    return "claim"


def normalize_status(value: Any, default: str = "UNVERIFIED") -> str:
    key = str(value or "").strip().upper()
    return key if key in VERIFICATION_STATUSES else default


# ---------------------------------------------------------------------------
# 文本规范化与匹配工具
# ---------------------------------------------------------------------------


def _normalize(text: str) -> str:
    value = str(text or "").lower()
    value = re.sub(r"[`*_>#]+", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", _normalize(text))


def _bigrams(text: str) -> set[str]:
    compact = _compact(text)
    if len(compact) < 2:
        return set()
    return {compact[i : i + 2] for i in range(len(compact) - 1)}


def _overlap_ratio(left: str, right: str) -> float:
    a, b = _bigrams(left), _bigrams(right)
    if not a:
        return 0.0
    return len(a & b) / len(a)


def number_units(text: str) -> list[tuple[str, str]]:
    """提取数字及其紧邻语义单位，例如「支持 100 个节点」→ [("100", "个节点")]。"""
    norm = _normalize(text)
    out: list[tuple[str, str]] = []
    for match in _NUM_RE.finditer(norm):
        num = match.group(0)
        tail = norm[match.end() : match.end() + 10].lstrip()
        unit_match = re.match(r"([%％]?[\u4e00-\u9fffA-Za-z]{0,4})", tail)
        unit = unit_match.group(1) if unit_match else ""
        out.append((num, unit))
    return out


def _unit_present(num: str, unit: str, compact_text: str) -> bool:
    if unit:
        return f"{num}{unit}" in compact_text
    return re.search(rf"(?<![\d.]){re.escape(num)}(?![\d.])", compact_text) is not None


def claim_supported_by_text(fact_text: str, candidate_text: str) -> tuple[bool, float]:
    """判断 fact_text 是否被 candidate_text 支持；返回 (是否完全支持, 匹配分)。"""
    fact = str(fact_text or "").strip()
    candidate = str(candidate_text or "")
    if not fact or not candidate:
        return False, 0.0
    units = number_units(fact)
    if units:
        compact = _compact(candidate)
        matched = sum(1 for num, unit in units if _unit_present(num, unit, compact))
        ratio = matched / len(units)
        return matched == len(units), ratio
    overlap = _overlap_ratio(fact, candidate)
    probe = _compact(fact)[:14]
    if len(probe) >= 8 and probe in _compact(candidate):
        return True, 1.0
    return overlap >= 0.6, overlap


# ---------------------------------------------------------------------------
# 来源文档索引
# ---------------------------------------------------------------------------


@dataclass
class SourceDocument:
    source_id: str
    source_url: str
    source_title: str
    evidence_type: str
    text: str
    location: str = ""
    file_path: str = ""
    line_start: int | None = None
    line_end: int | None = None
    commit_sha: str = ""
    url: str = ""
    is_report: bool = False


def _split_paragraphs(text: str) -> list[tuple[str, int, int]]:
    """按空行切分段落并记录 1-based 起止行号。"""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    paragraphs: list[tuple[str, int, int]] = []
    buffer: list[str] = []
    start = 0
    for index, line in enumerate(lines, start=1):
        if line.strip():
            if not buffer:
                start = index
            buffer.append(line)
        elif buffer:
            paragraphs.append(("\n".join(buffer), start, index - 1))
            buffer = []
    if buffer:
        paragraphs.append(("\n".join(buffer), start, len(lines)))
    return paragraphs


def _looks_like_path(ref: str) -> bool:
    return bool(_PATH_RE.fullmatch(str(ref or "").strip()))


def _evidence_kind_to_type(kind: str, ref: str = "", source_type: str = "") -> str:
    kind = str(kind or "").lower()
    if kind == "readme":
        return "README"
    if kind in ("file", "source", "code"):
        if str(ref or "").lower().endswith((".md", ".rst", ".txt")):
            return "DOCUMENTATION"
        return "SOURCE_CODE"
    if kind == "release":
        return "RELEASE"
    if kind == "issue":
        return "ISSUE"
    if kind == "api":
        if "release" in str(ref or "").lower():
            return "RELEASE"
        if "issue" in str(ref or "").lower():
            return "ISSUE"
        return "DOCUMENTATION"
    if kind == "heuristic":
        return "DOCUMENTATION"
    if source_type == "manual":
        return "MANUAL_INPUT"
    if source_type in ("blog", "web", "twitter", "article"):
        return "BLOG"
    return "DOCUMENTATION"


def _source_default_type(source: dict) -> str:
    source_type = str(source.get("source_type") or "").lower()
    metadata = source.get("metadata") or source.get("metadata_json") or {}
    target_kind = str(metadata.get("target_kind") or "").lower() if isinstance(metadata, dict) else ""
    if source_type == "manual":
        return "MANUAL_INPUT"
    if source_type == "github":
        if target_kind == "release":
            return "RELEASE"
        if target_kind in ("issue", "pull", "pr"):
            return "ISSUE"
        return "README"
    return "BLOG"


def normalize_sources(
    sources: list[dict] | None = None,
    *,
    material_text: str = "",
    manual_title: str = "",
) -> list[dict]:
    """把 ctx.material 中的来源统一为 source dict 列表（兼容单来源 / 手动素材 / 旧运行）。"""
    result: list[dict] = []
    for item in sources or []:
        if isinstance(item, dict) and (item.get("id") or item.get("content") or item.get("analysis")):
            result.append(item)
    if not result and material_text.strip():
        result.append(
            {
                "id": "manual",
                "url": "",
                "title": manual_title or "手动输入素材",
                "source_type": "manual",
                "content": material_text,
                "markdown_content": material_text,
                "metadata": {},
                "analysis": None,
            }
        )
    return result


def _github_repo_root(url: str) -> str:
    """提取 GitHub 仓库根地址（scheme://host/owner/repo），非 GitHub 返回空串。"""
    value = str(url or "").strip()
    if not value:
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if host not in ("github.com", "www.github.com"):
        return ""
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) < 2:
        return ""
    return f"{parts.scheme or 'https'}://{host}/{segments[0]}/{segments[1]}"


def _github_blob_url(repo_url: str, ref: str, file_path: str) -> str:
    """根据仓库地址、commit/branch 与真实文件路径构造 GitHub 文件 blob 链接。

    不允许把已存在的 blob/tree 根地址原样返回：必须按给定文件路径与 ref 重新拼装，
    避免 GitHub README/源码引用错误地停留在仓库首页或旧文件路径。
    """
    base = str(repo_url or "").strip().rstrip("/")
    path = str(file_path or "").strip().lstrip("/")
    if not base or not ref or not path:
        return ""
    root = _github_repo_root(base)
    if not root:
        # 非 GitHub URL 不做 blob 拼装
        return ""
    return f"{root}/blob/{str(ref).strip()}/{path}"


def _github_blob_parts(url: str) -> tuple[str, str, str] | None:
    """解析 GitHub blob/tree URL 为 (仓库根, ref/分支, 文件路径)。"""
    root = _github_repo_root(url)
    if not root:
        return None
    try:
        path = urlsplit(str(url or "")).path
    except ValueError:
        return None
    marker = "/blob/" if "/blob/" in path else "/tree/" if "/tree/" in path else ""
    if not marker:
        return None
    tail = path.split(marker, 1)[-1].strip("/")
    if "/" not in tail:
        return root, tail, ""
    ref, file_path = tail.split("/", 1)
    return root, ref, file_path.rstrip("/")


def _github_blob_matches_file(url: str, file_path: str) -> bool:
    """判断 GitHub blob 链接中的文件路径是否与 file_path 精确对应（支持分支名带 /）。"""
    path = str(file_path or "").strip().lstrip("/")
    parts = _github_blob_parts(url)
    if not path or parts is None:
        return False
    _root, _ref, tail = parts
    return tail == path or tail.endswith("/" + path)


def _strip_url_fragment(url: str) -> str:
    value = str(url or "").strip()
    return value.split("#", 1)[0] if value else ""


def canonical_reference_url(url: str) -> str:
    """参考来源 URL 归一化（去 fragment、scheme/host 小写、去尾斜杠）用于去重。"""
    base = _strip_url_fragment(url)
    if not base:
        return ""
    try:
        parts = urlsplit(base)
    except ValueError:
        return base.rstrip("/")
    if not parts.scheme or not parts.netloc:
        return base.rstrip("/")
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, "")
    )


def resolve_reference_url(ref: dict) -> str:
    """解析参考来源的真实链接：GitHub 仓库首页/blob + 文件路径时升级或修正为真实 blob 链接。

    - 优先使用固定 commit SHA；没有 SHA 时允许使用来源记录的分支（调用方应给出缺少 SHA 的提示）；
    - 不根据标题猜测文件路径或 URL：只有显式 file_path 才拼接文件链接；
    - 已有 blob/tree 链接但文件路径与 file_path 不一致时，按真实证据路径修正。
    """
    url = str(ref.get("url") or ref.get("source_url") or "").strip()
    file_path = str(ref.get("file_path") or "").strip().lstrip("/")
    commit_sha = str(ref.get("commit_sha") or "").strip()
    branch = str(
        ref.get("branch") or ref.get("source_branch") or ref.get("default_branch") or ""
    ).strip()
    ref_value = commit_sha or branch
    base = _strip_url_fragment(url)
    if not file_path or not base or not _github_repo_root(base):
        return url
    parts = _github_blob_parts(base)
    if parts is None:
        # 仓库首页或仓库子目录：有 ref 才能升级成真实文件 blob
        if ref_value:
            resolved = _github_blob_url(base, ref_value, file_path)
            if resolved:
                return resolved
        return url
    root, existing_ref, existing_path = parts
    if existing_path == file_path or existing_path.endswith("/" + file_path):
        if commit_sha and existing_ref != commit_sha:
            resolved = _github_blob_url(root, commit_sha, file_path)
            if resolved:
                return resolved
        return url
    # URL 中的文件路径与证据路径不一致：按显式 file_path 重建，避免源码路径指向错误文件
    target_ref = ref_value or existing_ref
    if target_ref:
        resolved = _github_blob_url(root, target_ref, file_path)
        if resolved:
            return resolved
    return url


_PSEUDO_SOURCE_MARKERS = (
    "分析报告",
    "AI 生成摘要",
    "AI生成摘要",
    "AI 摘要",
    "AI摘要",
    "自动生成摘要",
    "项目概览",
)
_PSEUDO_SOURCE_TYPES = frozenset(
    {"analysis_report", "analysis", "ai_summary", "summary", "generated_summary", "report"}
)


def _is_pseudo_report_location(location: str) -> bool:
    value = str(location or "").strip()
    if not value:
        return False
    if value.startswith("分析报告") or value.startswith("AI 摘要") or value.startswith("AI摘要"):
        return True
    return any(marker in value for marker in ("分析报告", "AI 生成摘要", "AI生成摘要", "自动生成摘要"))


def is_pseudo_source_item(item: dict) -> bool:
    """判断来源条目是否为分析报告/AI 摘要等不能冒充原始来源的伪来源。"""
    if item.get("is_report") or item.get("source_is_report"):
        return True
    source_type = str(item.get("source_type") or "").strip().lower()
    if source_type in _PSEUDO_SOURCE_TYPES:
        return True
    for key in ("location", "source_location", "title", "source_title"):
        value = str(item.get(key) or "").strip()
        if not value:
            continue
        if _is_pseudo_report_location(value):
            return True
        if key in ("title", "source_title") and any(
            marker in value for marker in ("分析报告", "AI 生成摘要", "AI生成摘要", "AI 摘要", "AI摘要", "项目概览")
        ):
            return True
    return False


def _can_append_line_anchor(url: str, file_path: str = "") -> bool:
    """只有 GitHub blob 文件链接且路径与 file_path 一致时才允许追加 #L 行号锚点。"""
    value = str(url or "").strip()
    if not value or "#L" in value:
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if host not in ("github.com", "www.github.com"):
        return False
    if "/blob/" not in parts.path:
        return False
    if not file_path:
        return True
    return _github_blob_matches_file(value, file_path)


def _safe_line_number(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def build_documents(sources: list[dict], *, material_text: str = "") -> tuple[list[SourceDocument], set[str], list[dict]]:
    """构建可检索证据文档列表 + 已知文件路径集合 + 来源摘要。"""
    docs: list[SourceDocument] = []
    known_paths: set[str] = set()
    summaries: list[dict] = []

    for source in sources:
        source_id = str(source.get("id") or "")
        source_url = str(source.get("url") or "")
        source_title = str(source.get("title") or source_url or "未命名来源")
        source_type = str(source.get("source_type") or "")
        metadata = source.get("metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        analysis = source.get("analysis")
        commit_sha = str(
            (analysis.get("commit_sha") if isinstance(analysis, dict) else "")
            or metadata.get("commit_sha")
            or ""
        )
        repo_url = str(
            (analysis.get("repo_url") if isinstance(analysis, dict) else "")
            or (source_url if source_type == "github" else "")
            or ""
        ).rstrip("/")
        branch = str(
            (analysis.get("branch") if isinstance(analysis, dict) else "")
            or metadata.get("branch")
            or ""
        )
        readme_path = str(metadata.get("readme_path") or "README.md")
        try:
            readme_line_offset = max(0, int(metadata.get("readme_line_offset") or 0))
        except (TypeError, ValueError):
            readme_line_offset = 0
        readme_url = (
            _github_blob_url(repo_url, commit_sha or branch, readme_path)
            if source_type == "github"
            else ""
        )
        summaries.append(
            {
                "source_id": source_id,
                "source_url": source_url,
                "source_title": source_title,
                "source_type": source_type,
                "commit_sha": commit_sha,
            }
        )

        default_type = _source_default_type(source)
        content = str(source.get("markdown_content") or source.get("content") or "")
        for p_index, (paragraph, line_start, line_end) in enumerate(_split_paragraphs(content), start=1):
            doc_file_path = ""
            doc_line_start: int | None = line_start
            doc_line_end: int | None = line_end
            doc_url = source_url
            doc_location = f"第 {line_start}-{line_end} 行（段落 {p_index}）"
            if source_type == "github" and default_type == "README":
                doc_file_path = readme_path
                doc_url = readme_url or source_url
                if readme_line_offset:
                    mapped_start = line_start - readme_line_offset
                    mapped_end = line_end - readme_line_offset
                    if mapped_end >= 1:
                        doc_line_start = max(1, mapped_start)
                        doc_line_end = mapped_end
                        doc_location = f"第 {doc_line_start}-{doc_line_end} 行（段落 {p_index}）"
                    else:
                        # 组合正文里的仓库标题/描述/topics 不是 README 内容，不冒充 README 行号
                        doc_file_path = ""
                        doc_line_start = None
                        doc_line_end = None
                        doc_url = repo_url or source_url
                        doc_location = "仓库信息"
            docs.append(
                SourceDocument(
                    source_id=source_id,
                    source_url=source_url,
                    source_title=source_title,
                    evidence_type=default_type,
                    text=paragraph,
                    location=doc_location,
                    file_path=doc_file_path,
                    line_start=doc_line_start,
                    line_end=doc_line_end,
                    commit_sha=commit_sha,
                    url=doc_url,
                )
            )

        if isinstance(analysis, dict):
            repo_url = repo_url or str(analysis.get("repo_url") or source_url or "").rstrip("/")
            branch = branch or str(analysis.get("branch") or metadata.get("branch") or "")
            source_commit = str(analysis.get("commit_sha") or commit_sha or "")
            file_ref = source_commit or branch
            sampling = analysis.get("sampling") or {}
            for file_info in sampling.get("files") or []:
                if isinstance(file_info, dict) and file_info.get("path"):
                    path = str(file_info["path"])
                    known_paths.add(path)
                    excerpt = str(file_info.get("excerpt") or "")
                    if excerpt:
                        blob_url = (
                            _github_blob_url(repo_url, file_ref, path)
                            if repo_url and file_ref
                            else ""
                        )
                        docs.append(
                            SourceDocument(
                                source_id=source_id,
                                source_url=source_url,
                                source_title=source_title,
                                evidence_type=normalize_evidence_type(
                                    file_info.get("evidence_type"), "SOURCE_CODE"
                                ),
                                text=excerpt,
                                location=f"{path}:{file_info.get('line_start', 1)}-{file_info.get('line_end', 1)}",
                                file_path=path,
                                line_start=file_info.get("line_start"),
                                line_end=file_info.get("line_end"),
                                commit_sha=source_commit,
                                url=blob_url,
                            )
                        )
            for entry in analysis.get("evidence_index") or []:
                if not isinstance(entry, dict):
                    continue
                path = str(entry.get("path") or "")
                if path:
                    known_paths.add(path)
                excerpt = str(entry.get("excerpt") or "")
                if not excerpt:
                    continue
                entry_commit = str(entry.get("commit_sha") or source_commit or "")
                entry_ref = entry.get("commit_sha") or source_commit or branch
                entry_url = str(entry.get("url") or "")
                if not entry_url and path and repo_url and entry_ref:
                    entry_url = _github_blob_url(repo_url, entry_ref, path)
                docs.append(
                    SourceDocument(
                        source_id=source_id,
                        source_url=source_url,
                        source_title=source_title,
                        evidence_type=normalize_evidence_type(
                            entry.get("evidence_type"),
                            _evidence_kind_to_type(str(entry.get("kind") or ""), path, source_type),
                        ),
                        text=excerpt,
                        location=str(entry.get("location") or path or "分析报告"),
                        file_path=path,
                        line_start=entry.get("line_start"),
                        line_end=entry.get("line_end"),
                        commit_sha=entry_commit,
                        url=entry_url,
                    )
                )
            for section in analysis.get("sections") or []:
                if not isinstance(section, dict):
                    continue
                text = str(section.get("content") or "")
                if not text.strip():
                    continue
                evidence_list = section.get("evidence") or []
                first = evidence_list[0] if evidence_list and isinstance(evidence_list[0], dict) else {}
                ref = str(first.get("ref") or first.get("path") or "")
                path = str(first.get("path") or (ref if _looks_like_path(ref) else ""))
                if path:
                    known_paths.add(path)
                evidence_type = normalize_evidence_type(
                    first.get("evidence_type"),
                    _evidence_kind_to_type(str(first.get("kind") or ""), ref, source_type),
                )
                docs.append(
                    SourceDocument(
                        source_id=source_id,
                        source_url=source_url,
                        source_title=source_title,
                        evidence_type=evidence_type,
                        text=text,
                        location=f"分析报告 · {section.get('title') or section.get('key') or ''}",
                        file_path=path,
                        line_start=first.get("line_start"),
                        line_end=first.get("line_end"),
                        commit_sha=str(first.get("commit_sha") or source_commit or ""),
                        url=str(first.get("url") or ""),
                        is_report=True,
                    )
                )

    if not docs and material_text.strip():
        for p_index, (paragraph, line_start, line_end) in enumerate(
            _split_paragraphs(material_text), start=1
        ):
            docs.append(
                SourceDocument(
                    source_id="",
                    source_url="",
                    source_title="素材",
                    evidence_type="MANUAL_INPUT",
                    text=paragraph,
                    location=f"第 {line_start}-{line_end} 行（段落 {p_index}）",
                    line_start=line_start,
                    line_end=line_end,
                )
            )
    return docs, known_paths, summaries


# ---------------------------------------------------------------------------
# 事实归一化与确定性验证
# ---------------------------------------------------------------------------


def coerce_fact(raw: dict, index: int) -> dict:
    """把 AI/旧版事实条目归一化为 FactEvidence 字典（不丢失旧字段）。"""
    raw = raw if isinstance(raw, dict) else {"fact": str(raw)}
    evidence_raw = raw.get("evidence") if isinstance(raw.get("evidence"), dict) else {}
    fact_text = str(
        raw.get("fact_text")
        or raw.get("fact")
        or raw.get("text")
        or raw.get("value")
        or ""
    ).strip()
    fact_id = str(raw.get("fact_id") or raw.get("id") or f"fact-{index}")
    source_ref = str(
        raw.get("source_ref")
        or evidence_raw.get("source_ref")
        or evidence_raw.get("ref")
        or ""
    ).strip()
    claimed_path = str(
        raw.get("source_file_path")
        or evidence_raw.get("source_file_path")
        or evidence_raw.get("file_path")
        or evidence_raw.get("path")
        or ""
    ).strip()
    if not claimed_path:
        path_match = _PATH_RE.search(source_ref)
        if path_match:
            claimed_path = path_match.group(0)
    claimed_excerpt = str(
        raw.get("source_excerpt")
        or evidence_raw.get("source_excerpt")
        or evidence_raw.get("excerpt")
        or ""
    ).strip()
    fact = FactEvidence(
        fact_id=fact_id,
        fact_text=fact_text,
        fact_type=normalize_fact_type(raw.get("fact_type") or evidence_raw.get("fact_type"), fact_text),
        source_id=str(raw.get("source_id") or evidence_raw.get("source_id") or ""),
        source_url=str(raw.get("source_url") or evidence_raw.get("source_url") or evidence_raw.get("url") or ""),
        source_title=str(raw.get("source_title") or evidence_raw.get("source_title") or ""),
        source_location=str(
            raw.get("source_location") or evidence_raw.get("source_location") or evidence_raw.get("location") or ""
        ),
        source_excerpt=claimed_excerpt,
        source_file_path=claimed_path,
        source_line_start=raw.get("source_line_start") or evidence_raw.get("source_line_start") or evidence_raw.get("line_start"),
        source_line_end=raw.get("source_line_end") or evidence_raw.get("source_line_end") or evidence_raw.get("line_end"),
        evidence_type=normalize_evidence_type(
            raw.get("evidence_type")
            or evidence_raw.get("evidence_type")
            or evidence_raw.get("type"),
            "MANUAL_INPUT",
        ),
        confidence=float(raw.get("confidence") or evidence_raw.get("confidence") or 0.0),
        verification_status=normalize_status(raw.get("verification_status"), "UNVERIFIED"),
        commit_sha=str(raw.get("commit_sha") or evidence_raw.get("commit_sha") or ""),
        supporting_sources=list(raw.get("supporting_sources") or []),
        conflicts=list(raw.get("conflicts") or []),
        verification_note=str(raw.get("verification_note") or ""),
        manual_override=str(raw.get("manual_override") or ""),
        fact_evidence_source=str(
            raw.get("fact_evidence_source") or evidence_raw.get("fact_evidence_source") or ""
        ),
        research_origin=str(raw.get("research_origin") or evidence_raw.get("research_origin") or ""),
        benchmark=dict(raw.get("benchmark") or evidence_raw.get("benchmark") or {}),
    )
    if fact.source_excerpt == "" and source_ref and not _looks_like_path(source_ref):
        fact.source_location = fact.source_location or source_ref
    data = fact.to_dict()
    # 保留旧字段兼容下游（deai/前端旧代码可能读取 fact / source_ref）
    data["fact"] = fact.fact_text
    data["source_ref"] = source_ref or fact.source_location or fact.source_file_path or fact.source_url
    return data


def _best_sentence(paragraph: str, fact_text: str) -> str:
    units = number_units(fact_text)
    for sentence in _SENTENCE_SPLIT_RE.split(paragraph):
        sentence = sentence.strip()
        if not sentence:
            continue
        if units:
            sentence_compact = _compact(sentence)
            if any(_unit_present(num, unit, sentence_compact) for num, unit in units):
                return sentence
        elif _overlap_ratio(fact_text, sentence) >= 0.5:
            return sentence
    return paragraph.strip()


def _sentence_template(sentence: str) -> str:
    """把句子中的数字替换为占位符，用于发现不同来源的冲突数据。"""
    return _NUM_RE.sub("{N}", _normalize(sentence))


def _conflicts_for(
    fact_text: str,
    best_doc: SourceDocument,
    best_sentence: str,
    docs: list[SourceDocument],
) -> list[dict]:
    template = _sentence_template(best_sentence)
    if "{N}" not in template:
        return []
    best_compact = _compact(best_sentence)
    best_numbers = [m.group(0) for m in _NUM_RE.finditer(best_compact)]
    conflicts: list[dict] = []
    seen: set[str] = set()
    for doc in docs:
        for paragraph, line_start, line_end in _split_paragraphs(doc.text):
            for sentence in _SENTENCE_SPLIT_RE.split(paragraph):
                sentence = sentence.strip()
                if not sentence or _sentence_template(sentence) != template:
                    continue
                numbers = [m.group(0) for m in _NUM_RE.finditer(_compact(sentence))]
                if numbers and numbers != best_numbers:
                    key = f"{doc.source_id}:{doc.location}:{sentence[:40]}"
                    if key in seen:
                        continue
                    seen.add(key)
                    conflicts.append(
                        {
                            "source_id": doc.source_id,
                            "source_url": doc.source_url,
                            "source_title": doc.source_title,
                            "source_location": f"第 {line_start}-{line_end} 行",
                            "source_excerpt": sentence[:240],
                            "source_file_path": doc.file_path,
                            "evidence_type": doc.evidence_type,
                            "value": "、".join(numbers),
                            "conflicts_with": best_doc.source_title,
                        }
                    )
    return conflicts


def verify_fact(fact: dict, docs: list[SourceDocument], known_paths: set[str]) -> dict:
    """对单条事实执行确定性证据核验，返回补齐后的 FactEvidence 字典。"""
    result = dict(fact)
    fact_text = str(result.get("fact_text") or "")
    claimed_excerpt = str(result.get("source_excerpt") or "")
    claimed_path = str(result.get("source_file_path") or "")
    claimed_excerpt_compact = _compact(claimed_excerpt)

    best_score = 0.0
    best_doc: SourceDocument | None = None
    best_sentence = ""
    best_partial = False
    supporting: list[dict] = []
    seen_support: set[str] = set()

    for doc in docs:
        for paragraph, line_start, line_end in _split_paragraphs(doc.text):
            paragraph_compact = _compact(paragraph)
            score = 0.0
            partial = False
            if len(claimed_excerpt_compact) >= 6 and claimed_excerpt_compact in paragraph_compact:
                score = 1.0
            else:
                supported, ratio = claim_supported_by_text(fact_text, paragraph)
                if supported:
                    score = 0.95
                    if claimed_path and doc.file_path and doc.file_path == claimed_path:
                        score = 1.0
                elif ratio >= 0.4:
                    partial = True
                    score = 0.45
            if score <= 0:
                continue
            sentence = _best_sentence(paragraph, fact_text)
            entry = {
                "source_id": doc.source_id,
                "source_url": doc.source_url,
                "source_title": doc.source_title,
                "source_location": f"第 {line_start}-{line_end} 行" if not doc.location else doc.location,
                "source_excerpt": sentence[:240],
                "source_file_path": doc.file_path,
                "source_line_start": doc.line_start if doc.line_start is not None else line_start,
                "source_line_end": doc.line_end if doc.line_end is not None else line_end,
                "evidence_type": doc.evidence_type,
                "commit_sha": doc.commit_sha,
                "url": doc.url,
                "is_report": doc.is_report,
                "score": round(score, 2),
            }
            key = f"{doc.source_id}:{entry['source_location']}:{entry['source_excerpt'][:40]}"
            if key not in seen_support:
                seen_support.add(key)
                supporting.append(entry)
            if score > best_score or (score == best_score and doc.file_path and doc.file_path == claimed_path):
                best_score = score
                best_doc = doc
                best_sentence = sentence
                best_partial = partial

    supporting.sort(key=lambda item: (1 if item.get("is_report") else 0, -item.get("score", 0)))
    supporting_sources = [
        {k: v for k, v in item.items() if k != "score"} for item in supporting[1:6]
    ]
    if supporting:
        primary = supporting[0]
        result.update(
            {
                "source_id": primary["source_id"],
                "source_url": primary.get("url") or primary["source_url"],
                "source_title": primary["source_title"],
                "source_location": primary["source_location"],
                "source_excerpt": primary["source_excerpt"],
                "source_file_path": primary["source_file_path"],
                "source_line_start": primary["source_line_start"],
                "source_line_end": primary["source_line_end"],
                "evidence_type": primary["evidence_type"],
                "commit_sha": primary["commit_sha"],
                "source_is_report": bool(primary.get("is_report")),
            }
        )
        if primary.get("url") and not result.get("source_url"):
            result["source_url"] = primary["url"]

    conflicts = (
        _conflicts_for(fact_text, best_doc, best_sentence, docs)
        if best_doc is not None and best_sentence
        else []
    )
    result["conflicts"] = conflicts
    result["supporting_sources"] = supporting_sources

    note = ""
    status = "UNVERIFIED"
    confidence = 0.0
    if conflicts:
        status = "CONFLICTED"
        confidence = 0.55
        note = f"不同来源存在冲突数据：{conflicts[0].get('source_title') or '其他来源'} 为 {conflicts[0].get('value')}"
    elif best_score >= 0.75:
        if claimed_path and known_paths and claimed_path not in known_paths:
            status = "PARTIALLY_VERIFIED"
            confidence = 0.6
            note = f"声明的证据文件 {claimed_path} 不存在于已采样文件/分析报告中"
        elif claimed_path and best_doc and best_doc.file_path and best_doc.file_path != claimed_path:
            status = "PARTIALLY_VERIFIED"
            confidence = 0.65
            note = f"声明的证据文件 {claimed_path} 与命中证据文件 {best_doc.file_path} 不一致，已按实际来源修正"
        else:
            status = "VERIFIED"
            confidence = round(min(1.0, best_score), 2)
            note = "已在来源中找到明确证据"
    elif best_partial or best_score >= 0.4:
        status = "PARTIALLY_VERIFIED"
        confidence = 0.45
        note = "仅有部分信息得到来源支持（数值存在但语义上下文/单位不一致，或仅部分匹配）"
    else:
        status = "UNVERIFIED"
        confidence = 0.0
        note = "未在来源中找到可靠证据"

    if result.get("manual_override") == "confirmed":
        status = "VERIFIED"
        confidence = max(confidence, 0.8)
        note = "人工确认属实"
    elif result.get("manual_override") == "speculation":
        status = "UNVERIFIED"
        confidence = min(confidence, 0.3)
        note = "人工标记为推测内容"

    result.update(
        {
            "fact_type": normalize_fact_type(result.get("fact_type"), fact_text),
            "verification_status": status,
            "confidence": round(float(confidence), 2),
            "verification_note": note,
        }
    )
    return result


def verify_facts(
    raw_facts: list[dict],
    sources: list[dict] | None = None,
    *,
    material_text: str = "",
    manual_title: str = "",
) -> list[dict]:
    """归一化并确定性验证一组事实，返回 FactEvidence 字典列表。"""
    normalized_sources = normalize_sources(
        sources, material_text=material_text, manual_title=manual_title
    )
    docs, known_paths, _ = build_documents(normalized_sources, material_text=material_text)
    verified: list[dict] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_facts or [], start=1):
        if not isinstance(raw, dict):
            continue
        coerced = coerce_fact(raw, index)
        if not coerced["fact_text"]:
            continue
        base_id = coerced["fact_id"]
        fact_id = base_id
        suffix = 2
        while fact_id in seen_ids:
            fact_id = f"{base_id}-{suffix}"
            suffix += 1
        coerced["fact_id"] = fact_id
        seen_ids.add(fact_id)
        verified.append(verify_fact(coerced, docs, known_paths))
    return verified


def reverify_facts(
    facts: list[dict],
    sources: list[dict] | None = None,
    *,
    material_text: str = "",
    manual_title: str = "",
) -> list[dict]:
    """重新核查（保留 fact_id 与人工确认/推测标记）。"""
    preserved: dict[str, dict] = {}
    for fact in facts or []:
        if isinstance(fact, dict) and fact.get("fact_id"):
            preserved[str(fact["fact_id"])] = {
                "manual_override": fact.get("manual_override") or "",
                "fact_type": fact.get("fact_type") or "",
            }
    verified = verify_facts(facts, sources, material_text=material_text, manual_title=manual_title)
    for fact in verified:
        meta = preserved.get(fact["fact_id"])
        if meta:
            if meta.get("manual_override"):
                fact["manual_override"] = meta["manual_override"]
                # 应用人工覆盖状态
                if meta["manual_override"] == "confirmed":
                    fact["verification_status"] = "VERIFIED"
                    fact["confidence"] = max(float(fact.get("confidence") or 0), 0.8)
                    fact["verification_note"] = "人工确认属实"
                elif meta["manual_override"] == "speculation":
                    fact["verification_status"] = "UNVERIFIED"
                    fact["confidence"] = min(float(fact.get("confidence") or 0), 0.3)
                    fact["verification_note"] = "人工标记为推测内容"
    return verified


# ---------------------------------------------------------------------------
# 覆盖率与无证据断言检查
# ---------------------------------------------------------------------------


def _is_claim_sentence(sentence: str) -> bool:
    if not _NUM_RE.search(sentence):
        return False
    # 排除纯标题编号 / 列表序号 / Markdown 年份无关项
    stripped = sentence.strip()
    if re.fullmatch(r"#{1,6}\s*\d+[\s.、:：-]*.*", stripped) and len(stripped) < 40:
        return False
    return bool(_CLAIM_RE.search(sentence))


def _has_uncertainty(sentence: str) -> bool:
    return any(marker in sentence for marker in UNCERTAINTY_MARKERS)


def check_fact_coverage(
    content: str,
    facts: list[dict],
    sources: list[dict] | None = None,
    *,
    material_text: str = "",
    manual_title: str = "",
) -> dict:
    """正文事实覆盖率 + 无来源关键数字检测（确定性）。"""
    text = content or ""
    normalized_sources = normalize_sources(
        sources, material_text=material_text, manual_title=manual_title
    )
    docs, _, _ = build_documents(normalized_sources, material_text=material_text)
    source_corpus = "\n".join(doc.text for doc in docs)
    source_compact = _compact(source_corpus)

    referenced_ids: list[str] = []
    unreferenced: list[dict] = []
    for fact in facts or []:
        fact_text = str(fact.get("fact_text") or fact.get("fact") or "")
        if not fact_text:
            continue
        supported, ratio = claim_supported_by_text(fact_text, text)
        if supported or ratio >= 0.6 or _overlap_ratio(fact_text, text) >= 0.5:
            referenced_ids.append(str(fact.get("fact_id") or ""))
        else:
            unreferenced.append(
                {
                    "fact_id": str(fact.get("fact_id") or ""),
                    "fact_text": fact_text,
                    "verification_status": fact.get("verification_status") or "UNVERIFIED",
                }
            )

    verified_facts = [
        fact
        for fact in (facts or [])
        if fact.get("verification_status") in ("VERIFIED", "PARTIALLY_VERIFIED")
    ]

    unsupported: list[dict] = []
    uncertain: list[dict] = []
    for line_no, line in enumerate(text.split("\n"), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        for sentence in _SENTENCE_SPLIT_RE.split(line):
            sentence = sentence.strip()
            if not _is_claim_sentence(sentence):
                continue
            fact_compacts = [
                _compact(str(fact.get("fact_text") or "")) for fact in verified_facts
            ]
            unsupported_units: list[str] = []
            for num, unit in number_units(sentence):
                supported_num = False
                # 1) 被已核实事实支持（同数值 + 同语义单位）
                for fact_compact in fact_compacts:
                    if _unit_present(num, unit, fact_compact):
                        supported_num = True
                        break
                # 2) 直接出现在来源原文里的数字（未提取为 fact）也算有来源
                if not supported_num and _unit_present(num, unit, source_compact):
                    supported_num = True
                if not supported_num:
                    unsupported_units.append(f"{num}{unit}")
            if not unsupported_units:
                continue
            item = {
                "sentence": sentence[:200],
                "line": line_no,
                "numbers": unsupported_units,
            }
            if _has_uncertainty(sentence):
                uncertain.append(item)
            else:
                unsupported.append(item)

    total = len(facts or [])
    coverage_ratio = round(len(referenced_ids) / total, 3) if total else 1.0
    return {
        "facts_total": total,
        "facts_referenced": len(referenced_ids),
        "referenced_fact_ids": referenced_ids,
        "unreferenced_facts": unreferenced,
        "coverage_ratio": coverage_ratio,
        "unsupported_claims": unsupported,
        "uncertain_claims": uncertain,
        "unverified_facts": [
            {
                "fact_id": fact.get("fact_id"),
                "fact_text": fact.get("fact_text") or fact.get("fact"),
                "verification_status": fact.get("verification_status") or "UNVERIFIED",
            }
            for fact in (facts or [])
            if fact.get("verification_status") in ("UNVERIFIED", "CONFLICTED")
        ],
    }


# ---------------------------------------------------------------------------
# 参考来源汇总
# ---------------------------------------------------------------------------


def _source_analysis(source: dict) -> dict:
    analysis = source.get("analysis")
    if isinstance(analysis, dict):
        return analysis
    metadata = source.get("metadata") or source.get("metadata_json") or {}
    if isinstance(metadata, dict) and isinstance(metadata.get("analysis"), dict):
        return metadata["analysis"]
    return {}


def _source_file_metadata(sources: list[dict] | None) -> tuple[set[str], dict[str, int], dict[str, dict]]:
    """收集来源中的已知文件、可靠行数与来源索引（用于路径/行号/commit 校验与补全）。"""
    known_paths: set[str] = set()
    line_counts: dict[str, int] = {}
    index: dict[str, dict] = {"by_id": {}, "by_url": {}, "by_root": {}}

    def remember_count(path: str, value: int) -> None:
        if path and value > 0:
            line_counts[path] = max(line_counts.get(path, 0), value)

    for source in normalize_sources(sources):
        if not isinstance(source, dict):
            continue
        metadata = source.get("metadata") or source.get("metadata_json") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        analysis = _source_analysis(source)
        source_id = str(source.get("id") or "")
        source_url = str(source.get("url") or "")
        repo_url = str(analysis.get("repo_url") or metadata.get("repo_url") or source_url or "").rstrip("/")
        commit_sha = str(analysis.get("commit_sha") or metadata.get("commit_sha") or "")
        branch = str(analysis.get("branch") or metadata.get("branch") or "")
        readme_path = str(metadata.get("readme_path") or "README.md").strip().lstrip("/")
        info = {
            "source_id": source_id,
            "source_url": source_url,
            "source_type": str(source.get("source_type") or ""),
            "repo_url": repo_url,
            "commit_sha": commit_sha,
            "branch": branch,
            "readme_path": readme_path,
            "url": source_url or repo_url,
            "known_paths": set(),
            "line_counts": {},
        }
        if source_id:
            index["by_id"][source_id] = info
        for key in (
            canonical_reference_url(source_url),
            canonical_reference_url(repo_url),
        ):
            if key:
                index["by_url"][key] = info
        root = _github_repo_root(repo_url or source_url)
        if root:
            index["by_root"][root] = info
        if readme_path:
            known_paths.add(readme_path)
            info["known_paths"].add(readme_path)
        if metadata.get("readme_line_count"):
            try:
                remember_count(readme_path, int(metadata["readme_line_count"]))
                info["line_counts"][readme_path] = max(
                    info["line_counts"].get(readme_path, 0), int(metadata["readme_line_count"])
                )
            except (TypeError, ValueError):
                pass

        sampling = analysis.get("sampling") if isinstance(analysis, dict) else {}
        for file_info in (sampling or {}).get("files") or [] if isinstance(sampling, dict) else []:
            if not isinstance(file_info, dict) or not file_info.get("path"):
                continue
            path = str(file_info["path"]).strip().lstrip("/")
            known_paths.add(path)
            info["known_paths"].add(path)
            if file_info.get("line_count"):
                try:
                    remember_count(path, int(file_info["line_count"]))
                    info["line_counts"][path] = max(
                        info["line_counts"].get(path, 0), int(file_info["line_count"])
                    )
                except (TypeError, ValueError):
                    pass
            content = str(file_info.get("content") or "")
            excerpt = str(file_info.get("excerpt") or "")
            text = content or excerpt
            if text:
                lines = len(text.splitlines()) or 1
                start_line = file_info.get("line_start") or 1
                end_line = file_info.get("line_end") or 0
                try:
                    start_line = max(1, int(start_line))
                except (TypeError, ValueError):
                    start_line = 1
                try:
                    end_line = int(end_line)
                except (TypeError, ValueError):
                    end_line = 0
                if content:
                    max_lines = max(lines, end_line)
                else:
                    max_lines = max(lines, start_line + lines - 1, end_line)
                remember_count(path, max_lines)
                info["line_counts"][path] = max(info["line_counts"].get(path, 0), max_lines)
            elif file_info.get("line_end"):
                try:
                    remember_count(path, int(file_info["line_end"]))
                    info["line_counts"][path] = max(
                        info["line_counts"].get(path, 0), int(file_info["line_end"])
                    )
                except (TypeError, ValueError):
                    pass

        for entry in (analysis.get("evidence_index") or []) if isinstance(analysis, dict) else []:
            if not isinstance(entry, dict) or not entry.get("path"):
                continue
            path = str(entry["path"]).strip().lstrip("/")
            known_paths.add(path)
            info["known_paths"].add(path)
            excerpt = str(entry.get("excerpt") or "")
            if excerpt:
                lines = len(excerpt.splitlines()) or 1
                try:
                    start_line = max(1, int(entry.get("line_start") or 1))
                    end_line = int(entry.get("line_end") or 0)
                except (TypeError, ValueError):
                    start_line, end_line = 1, 0
                remember_count(path, max(lines, start_line + lines - 1, end_line))
                info["line_counts"][path] = max(
                    info["line_counts"].get(path, 0),
                    max(lines, start_line + lines - 1, end_line),
                )
        # metadata 里可能带有显式文件行数/内容（旧版/测试来源）
        meta_files = metadata.get("files")
        if isinstance(meta_files, list):
            for file_info in meta_files:
                if not isinstance(file_info, dict) or not file_info.get("path"):
                    continue
                path = str(file_info["path"]).strip().lstrip("/")
                known_paths.add(path)
                info["known_paths"].add(path)
                text = str(file_info.get("content") or file_info.get("excerpt") or "")
                if text:
                    count = len(text.splitlines()) or 1
                    remember_count(path, count)
                    info["line_counts"][path] = max(info["line_counts"].get(path, 0), count)
                if file_info.get("line_count"):
                    try:
                        count = int(file_info["line_count"])
                        remember_count(path, count)
                        info["line_counts"][path] = max(info["line_counts"].get(path, 0), count)
                    except (TypeError, ValueError):
                        pass
    return known_paths, line_counts, index


def _match_reference_source(item: dict, index: dict[str, dict]) -> dict | None:
    """按 source_id 或 URL 精确匹配来源；绝不仅凭标题猜测来源/路径/URL。"""
    source_id = str(item.get("source_id") or "").strip()
    if source_id and source_id in index.get("by_id", {}):
        return index["by_id"][source_id]
    url = str(item.get("url") or item.get("source_url") or "").strip()
    canonical = canonical_reference_url(url)
    if canonical and canonical in index.get("by_url", {}):
        return index["by_url"][canonical]
    root = _github_repo_root(url)
    if root and root in index.get("by_root", {}):
        return index["by_root"][root]
    return None


def _reference_positions(ref: dict) -> list[dict[str, int]]:
    positions: list[dict[str, int]] = []
    raw = ref.get("line_positions")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                start = _safe_line_number(item.get("line_start") or item.get("start"))
                end = _safe_line_number(item.get("line_end") or item.get("end") or start)
            elif isinstance(item, (list, tuple)) and item:
                start = _safe_line_number(item[0])
                end = _safe_line_number(item[1] if len(item) > 1 else item[0])
            else:
                continue
            if start:
                if end and end < start:
                    end = start
                positions.append({"line_start": start, "line_end": end or start})
    if not positions:
        start = _safe_line_number(ref.get("line_start"))
        end = _safe_line_number(ref.get("line_end") or start)
        if start:
            positions.append({"line_start": start, "line_end": max(start, end or start)})
    # 去重且排序
    unique: list[dict[str, int]] = []
    seen: set[tuple[int, int]] = set()
    for item in positions:
        key = (item["line_start"], item["line_end"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return sorted(unique, key=lambda item: (item["line_start"], item["line_end"]))


def build_fact_references(facts: list[dict], sources: list[dict] | None = None) -> list[dict]:
    """从已核实事实的证据链汇总参考来源（含 GitHub 文件路径/行号/commit）。

    规则：
    - 跳过无实际来源支撑的「分析报告/AI 摘要」伪来源；
    - GitHub README/源码必须使用真实文件路径构造 blob 链接，优先使用固定 commit SHA；
    - 不根据标题推测文件路径或 URL；只使用事实证据或来源元数据中的显式路径；
    - 相同 URL + 文件来源去重，但保留不同文件与不同证据位置（line_positions）；
    - 输出保持简洁（最多 8 条）。
    """
    refs: list[dict] = []
    seen: dict[str, int] = {}
    _known, _line_counts, source_index = _source_file_metadata(sources)

    def _add(item: dict, fact_id: str = "") -> None:
        if not isinstance(item, dict) or is_pseudo_source_item(item):
            return
        location = str(item.get("location") or "").strip()
        if _is_pseudo_report_location(location):
            return
        item = dict(item)
        info = _match_reference_source(item, source_index)
        if info:
            if not item.get("commit_sha") and info.get("commit_sha"):
                item["commit_sha"] = info["commit_sha"]
            if not (item.get("branch") or item.get("source_branch")):
                item["branch"] = info.get("branch") or ""
            if not item.get("source_type") and info.get("source_type"):
                item["source_type"] = info["source_type"]
            if not item.get("source_id") and info.get("source_id"):
                item["source_id"] = info["source_id"]
            if not (item.get("url") or item.get("source_url")):
                item["url"] = info.get("url") or info.get("repo_url") or ""
            # 仅当来源元数据明确记录 README 路径且证据类型为 README 时补全真实路径
            evidence_type = normalize_evidence_type(item.get("evidence_type"), "")
            if (
                not str(item.get("file_path") or "").strip()
                and _reference_positions(item)
                and evidence_type == "README"
                and str(info.get("source_type") or "").lower() == "github"
            ):
                item["file_path"] = info.get("readme_path") or "README.md"
        url = resolve_reference_url(item)
        file_path = str(item.get("file_path") or "").strip().lstrip("/")
        title = str(item.get("title") or item.get("source_title") or "").strip()
        if not title:
            # 标题不是路径/URL 的来源：仅用显式 URL 兜底，绝不从标题反推文件
            title = url or "原始素材"
        if not url and not file_path and not title:
            return
        canonical = canonical_reference_url(url)
        key = f"{canonical or title}|{file_path}"
        positions = _reference_positions(item)
        if key in seen:
            existing = refs[seen[key]]
            for attr in (
                "source_id", "source_type", "evidence_type", "location",
                "file_path", "line_start", "line_end", "commit_sha", "url", "branch",
            ):
                if not existing.get(attr) and item.get(attr):
                    existing[attr] = item.get(attr)
            if fact_id and fact_id not in existing["fact_ids"]:
                existing["fact_ids"].append(fact_id)
            merged_positions = {
                (pos["line_start"], pos["line_end"]): pos
                for pos in [*(existing.get("line_positions") or []), *positions]
            }
            existing["line_positions"] = sorted(
                merged_positions.values(), key=lambda pos: (pos["line_start"], pos["line_end"])
            )
            if existing["line_positions"]:
                existing["line_start"] = existing["line_positions"][0]["line_start"]
                existing["line_end"] = existing["line_positions"][0]["line_end"]
            return
        seen[key] = len(refs)
        refs.append(
            {
                "title": title,
                "url": url,
                "source_id": str(item.get("source_id") or ""),
                "source_type": str(item.get("source_type") or ""),
                "evidence_type": str(item.get("evidence_type") or ""),
                "location": location,
                "file_path": file_path,
                "line_start": _safe_line_number(item.get("line_start")),
                "line_end": _safe_line_number(item.get("line_end")),
                "line_positions": positions,
                "commit_sha": str(item.get("commit_sha") or ""),
                "branch": str(item.get("branch") or ""),
                "fact_ids": [fact_id] if fact_id else [],
            }
        )

    for fact in facts or []:
        if not isinstance(fact, dict):
            continue
        if fact.get("verification_status") not in ("VERIFIED", "PARTIALLY_VERIFIED"):
            continue
        fact_id = str(fact.get("fact_id") or "")
        _add(
            {
                "title": fact.get("source_title"),
                "url": fact.get("source_url"),
                "source_id": fact.get("source_id"),
                "source_type": fact.get("source_type"),
                "evidence_type": fact.get("evidence_type"),
                "location": fact.get("source_location"),
                "file_path": fact.get("source_file_path"),
                "line_start": fact.get("source_line_start"),
                "line_end": fact.get("source_line_end"),
                "commit_sha": fact.get("commit_sha"),
                "is_report": fact.get("source_is_report"),
            },
            fact_id=fact_id,
        )
        for extra in fact.get("supporting_sources") or []:
            if not isinstance(extra, dict):
                continue
            _add(
                {
                    "title": extra.get("source_title"),
                    "url": extra.get("url") or extra.get("source_url"),
                    "source_id": extra.get("source_id"),
                    "source_type": extra.get("source_type"),
                    "evidence_type": extra.get("evidence_type"),
                    "location": extra.get("source_location"),
                    "file_path": extra.get("source_file_path"),
                    "line_start": extra.get("source_line_start"),
                    "line_end": extra.get("source_line_end"),
                    "commit_sha": extra.get("commit_sha"),
                    "is_report": extra.get("is_report"),
                },
                fact_id=fact_id,
            )
    for source in normalize_sources(sources):
        if is_pseudo_source_item(source):
            continue
        url = str(source.get("url") or source.get("repo_url") or "").strip()
        if url:
            _add(
                {
                    "title": str(source.get("title") or url),
                    "url": url,
                    "source_id": str(source.get("id") or ""),
                    "source_type": str(source.get("source_type") or ""),
                    "evidence_type": _source_default_type(source),
                }
            )
    return refs[:8]


def format_reference_line(ref: dict) -> str:
    title = str(ref.get("title") or ref.get("url") or "原始素材").strip()
    url = resolve_reference_url(ref)
    file_path = str(ref.get("file_path") or "").strip().lstrip("/")
    positions = _reference_positions(ref)
    line_start = positions[0]["line_start"] if positions else _safe_line_number(ref.get("line_start"))
    line_end = positions[0]["line_end"] if positions else _safe_line_number(ref.get("line_end"))
    if line_end is not None and line_start is not None and line_end < line_start:
        line_end = line_start
    if file_path:
        line_part = ""
        if line_start:
            line_part = f"#L{line_start}"
            if line_end and line_end != line_start:
                line_part += f"-L{line_end}"
        base_url = url.split("#", 1)[0] if url else ""
        if line_part and base_url and _can_append_line_anchor(base_url, file_path):
            url = f"{base_url}{line_part}"
        suffix = f"（{file_path}"
        if positions:
            rendered_positions = []
            for pos in positions:
                start, end = pos["line_start"], pos["line_end"]
                rendered_positions.append(
                    f"{start}-{end}" if end and end != start else str(start)
                )
            suffix += ":" + ", ".join(rendered_positions)
        elif line_start:
            suffix += f":{line_start}"
        suffix += "）"
    else:
        location = str(ref.get("location") or "").strip()
        suffix = (
            f"（{location}）"
            if location and not _is_pseudo_report_location(location)
            else ""
        )
    if re.match(r"^https?://", url, re.IGNORECASE):
        return f"- [{title}{suffix}]({url})"
    return f"- {title}{suffix}"


def _looks_like_commit_sha(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F]{7,40}", str(value or "").strip()))


def _issue_level(severity: str) -> str:
    return "BLOCKER" if severity == "error" else "WARNING"


def link_claims_to_references(
    claims: list[dict] | None,
    references: list[dict] | None,
) -> dict[str, Any]:
    """把正文关键 Claim 关联到参考来源（按 fact_id/source_id/文件路径/URL）。"""
    refs = [ref for ref in (references or []) if isinstance(ref, dict)]
    links: list[dict[str, Any]] = []
    unlinked: list[dict[str, Any]] = []
    for claim in claims or []:
        if not isinstance(claim, dict):
            continue
        evidence_ids = {str(item) for item in (claim.get("evidence_ids") or []) if item}
        source_ids = {str(item) for item in (claim.get("source_ids") or []) if item}
        source_paths = {
            str(item).strip().lstrip("/") for item in (claim.get("source_paths") or []) if item
        }
        fact_source = str(claim.get("fact_source") or "")
        matched: list[dict[str, Any]] = []
        matched_by: list[str] = []
        for index, ref in enumerate(refs):
            fact_ids = {str(item) for item in (ref.get("fact_ids") or []) if item}
            reason = ""
            if evidence_ids and fact_ids & evidence_ids:
                reason = "fact_id"
            elif source_ids and str(ref.get("source_id") or "") in source_ids:
                reason = "source_id"
            elif source_paths and str(ref.get("file_path") or "").strip().lstrip("/") in source_paths:
                reason = "source_path"
            elif fact_source and str(ref.get("url") or "") and str(ref.get("url")) in fact_source:
                reason = "url"
            if reason:
                matched.append(
                    {
                        "index": index,
                        "title": str(ref.get("title") or ""),
                        "url": str(ref.get("url") or ""),
                        "file_path": str(ref.get("file_path") or ""),
                        "line_start": ref.get("line_start"),
                        "line_end": ref.get("line_end"),
                    }
                )
                if reason not in matched_by:
                    matched_by.append(reason)
        item = {
            "claim_id": str(claim.get("claim_id") or ""),
            "claim_text": str(claim.get("claim_text") or "")[:240],
            "reference_indexes": [entry["index"] for entry in matched],
            "references": matched,
            "matched_by": matched_by,
            "linked": bool(matched),
        }
        links.append(item)
        if not matched:
            unlinked.append(
                {
                    "claim_id": item["claim_id"],
                    "claim_text": item["claim_text"],
                    "source_paths": sorted(source_paths),
                }
            )
        for entry in matched:
            ref = refs[entry["index"]]
            claim_ids = ref.setdefault("claim_ids", [])
            if item["claim_id"] and item["claim_id"] not in claim_ids:
                claim_ids.append(item["claim_id"])
    return {
        "links": links,
        "linked_claims": sum(1 for item in links if item["linked"]),
        "unlinked_claims": unlinked,
        "total_claims": len(links),
    }


def _repo_root(url: str) -> str:
    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if host not in ("github.com", "www.github.com"):
        return canonical_reference_url(url)
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) >= 2:
        return f"{parts.scheme}://{host}/{segments[0]}/{segments[1]}"
    return canonical_reference_url(url)


def validate_reference_quality(
    content: str,
    references: list[dict],
    *,
    facts: list[dict] | None = None,
    sources: list[dict] | None = None,
    claims: list[dict] | None = None,
) -> dict[str, Any]:
    """引用质量校验（明确 BLOCKER/WARNING 等级）。

    BLOCKER：URL 无效、伪造/分析报告来源、文件路径无法对应、行号明显无效、
    引用与证据来源不匹配、重复引用章节等；
    WARNING：缺少行号、仓库首页引用不够具体、缺少固定 commit SHA、可合并引用等。
    """
    refs = [ref for ref in (references or []) if isinstance(ref, dict)]
    issues: list[dict[str, Any]] = []

    def add(
        code: str,
        message: str,
        severity: str = "warning",
        ref: dict | None = None,
    ) -> None:
        level = _issue_level(severity)
        issues.append(
            {
                "code": code,
                "severity": severity,
                "level": level,
                "blocker": level == "BLOCKER",
                "message": message,
                "title": str((ref or {}).get("title") or ""),
                "url": str((ref or {}).get("url") or ""),
                "file_path": str((ref or {}).get("file_path") or ""),
            }
        )

    known_paths, line_counts, _source_index = _source_file_metadata(sources)

    evidence_urls: set[str] = set()
    for fact in facts or []:
        if not isinstance(fact, dict):
            continue
        for value in (fact.get("source_url"), fact.get("url")):
            canonical = canonical_reference_url(str(value or ""))
            if canonical:
                evidence_urls.add(canonical)
        for extra in fact.get("supporting_sources") or []:
            if not isinstance(extra, dict):
                continue
            for value in (extra.get("url"), extra.get("source_url")):
                canonical = canonical_reference_url(str(value or ""))
                if canonical:
                    evidence_urls.add(canonical)
    for source in normalize_sources(sources):
        url_value = str(source.get("url") or "")
        canonical = canonical_reference_url(url_value)
        if canonical:
            evidence_urls.add(canonical)
        repo_url = str(source.get("repo_url") or "").strip()
        if repo_url:
            root = _github_repo_root(repo_url)
            if root:
                evidence_urls.add(root)

    seen_keys: dict[str, dict] = {}
    for ref in refs:
        raw_url = str(ref.get("url") or ref.get("source_url") or "").strip()
        url = resolve_reference_url(ref)
        file_path = str(ref.get("file_path") or "").strip().lstrip("/")
        title = str(ref.get("title") or "").strip()
        location = str(ref.get("location") or "").strip()
        raw_line_start = ref.get("line_start")
        raw_line_end = ref.get("line_end")
        line_start = _safe_line_number(raw_line_start)
        line_end = _safe_line_number(raw_line_end)
        commit_sha = str(ref.get("commit_sha") or "").strip()

        if is_pseudo_source_item(ref) or any(
            marker in title for marker in ("分析报告", "项目概览", "AI 摘要", "AI 生成摘要")
        ):
            add(
                "pseudo_source",
                f"参考来源包含无实际来源支撑的分析报告/AI 摘要伪来源：{title or location}",
                "error",
                ref,
            )
        if not url:
            add("missing_url", f"参考来源缺少 URL：{title or file_path}", "error", ref)
        elif not re.match(r"^https?://", url, re.IGNORECASE):
            add("invalid_url", f"参考来源 URL 不是合法 http(s) 地址：{url}", "error", ref)
        else:
            try:
                parts = urlsplit(url)
            except ValueError:
                parts = None
            if parts is None or not parts.hostname:
                add("invalid_url", f"参考来源 URL 缺少主机名：{url}", "error", ref)
        if url and re.match(r"^https?://", url, re.IGNORECASE):
            host = (urlsplit(url).hostname or "").lower()
            if host in ("github.com", "www.github.com") and re.fullmatch(
                r"[\w.-]+/[\w.-]+", title
            ):
                segments = [segment for segment in urlsplit(url).path.split("/") if segment]
                if len(segments) >= 2 and f"{segments[0]}/{segments[1]}".lower() != title.lower():
                    add(
                        "title_target_mismatch",
                        f"参考来源标题 {title} 与链接指向的仓库 {segments[0]}/{segments[1]} 不一致",
                        "error",
                        ref,
                    )
            if title == url:
                add("title_is_url", "参考来源标题直接使用了 URL，缺少可读标题", "warning", ref)

        is_github = bool(url and _github_repo_root(url))
        raw_base = _strip_url_fragment(raw_url or url)
        raw_parts = _github_blob_parts(raw_base) if _github_repo_root(raw_base) else None
        path_check_url = raw_base if raw_parts is not None else url
        if is_github:
            parts = _github_blob_parts(url)
            path_segments = [seg for seg in urlsplit(url).path.split("/") if seg]
            if parts is None:
                # 仅有仓库根地址或子目录：正文引用具体内容不够明确
                add(
                    "repo_homepage_reference",
                    f"参考来源指向 GitHub 仓库首页而非具体文件，正文引用内容不够明确：{url}",
                    "warning",
                    ref,
                )
            else:
                _root, url_ref, url_path = parts
                if not url_path:
                    add(
                        "file_path_url_mismatch",
                        f"参考来源链接缺少具体文件路径：{url}",
                        "error",
                        ref,
                    )
                if file_path and not _github_blob_matches_file(path_check_url, file_path):
                    add(
                        "file_path_url_mismatch",
                        f"参考来源文件路径 {file_path} 与链接中的文件路径 {url_path or '(空)'} 不一致",
                        "error",
                        ref,
                    )
                if file_path and not _looks_like_commit_sha(url_ref) and not commit_sha:
                    add(
                        "missing_commit_sha",
                        f"GitHub 文件引用未固定 commit SHA（当前引用 {url_ref}，分支变化可能导致链接失效）",
                        "warning",
                        ref,
                    )
            if len(path_segments) >= 3 and path_segments[2] == "tree":
                add(
                    "repo_directory_reference",
                    f"参考来源指向 GitHub 目录而不是具体文件：{url}",
                    "warning",
                    ref,
                )

        if file_path:
            if is_github and not _github_blob_matches_file(path_check_url, file_path):
                if "/blob/" not in urlsplit(path_check_url).path:
                    add(
                        "file_path_url_mismatch",
                        f"参考来源文件路径 {file_path} 与链接不一致（链接未指向具体文件）：{path_check_url}",
                        "error",
                        ref,
                    )
            if known_paths and is_github and file_path not in known_paths:
                add(
                    "file_path_not_found",
                    f"参考来源文件路径无法对应来源中的实际文件：{file_path}",
                    "error",
                    ref,
                )
            if not is_github and re.match(r"^https?://", url, re.IGNORECASE):
                # 普通网页不强制文件行号；若显式给出文件路径则只校验路径一致性
                pass

        # 行号校验：明显无效 -> BLOCKER；有真实 GitHub 文件来源但缺行号 -> WARNING
        invalid_line = False
        for raw_value, label in ((raw_line_start, "起始"), (raw_line_end, "结束")):
            if raw_value not in (None, "") and _safe_line_number(raw_value) is None:
                invalid_line = True
                add(
                    "invalid_line_number",
                    f"参考来源{label}行号无效：{raw_value!r}",
                    "error",
                    ref,
                )
        if line_start and line_end and line_end < line_start:
            invalid_line = True
            add(
                "invalid_line_range",
                f"参考来源行号范围无效：{file_path}:{line_start}-{line_end}",
                "error",
                ref,
            )
        if is_github:
            max_lines = line_counts.get(file_path) if file_path else None
            positions_to_check = _reference_positions(ref)
            if max_lines and positions_to_check:
                for pos in positions_to_check:
                    start, end = pos.get("line_start"), pos.get("line_end") or pos.get("line_start")
                    if start and (start > max_lines or (end or start) > max_lines):
                        add(
                            "line_out_of_range",
                            f"参考来源行号超出实际文件范围：{file_path}:{start}-{end or start}（共 {max_lines} 行）",
                            "error",
                            ref,
                        )
                        break
        if is_github and file_path and not line_start and not invalid_line:
            add(
                "missing_line_number",
                f"参考来源缺少具体行号：{file_path}（有真实官方来源但定位不够明确）",
                "warning",
                ref,
            )
        anchor = re.search(r"#L(\d+|-?\d+)(?:-L(\d+))?", raw_url or url)
        if anchor:
            try:
                anchor_start = int(anchor.group(1))
                anchor_end = int(anchor.group(2)) if anchor.group(2) else None
            except (TypeError, ValueError):
                anchor_start, anchor_end = 0, None
            if anchor_start <= 0 or (anchor_end is not None and anchor_end <= 0):
                add(
                    "invalid_line_number",
                    f"参考来源链接行号锚点无效：{anchor.group(0)}",
                    "error",
                    ref,
                )
            elif anchor_end is not None and anchor_end < anchor_start:
                add(
                    "invalid_line_range",
                    f"参考来源链接行号范围无效：{anchor.group(0)}",
                    "error",
                    ref,
                )
            elif line_start and anchor_start != line_start:
                add(
                    "line_anchor_mismatch",
                    f"链接行号 #L{anchor.group(1)} 与参考来源行号 {line_start} 不一致",
                    "error",
                    ref,
                )
            elif line_start is None and is_github and file_path:
                add(
                    "line_anchor_unverified",
                    f"参考来源链接包含行号锚点，但缺少可校验的行号字段：{anchor.group(0)}",
                    "warning",
                    ref,
                )

        if url and evidence_urls:
            canonical = canonical_reference_url(url)
            root = _repo_root(canonical)
            matched = canonical in evidence_urls or (
                bool(root) and any(item.startswith(root) for item in evidence_urls)
            )
            if not matched:
                add(
                    "orphan_reference",
                    f"参考来源没有对应的事实证据或来源：{title or url}",
                    "error",
                    ref,
                )

        key = f"{canonical_reference_url(url)}|{file_path}"
        position_key = tuple(
            (pos["line_start"], pos["line_end"]) for pos in _reference_positions(ref)
        )
        if key in seen_keys:
            existing = seen_keys[key]
            if existing.get("position_key") == position_key:
                add("duplicate_reference", f"参考来源重复：{title or url}", "error", ref)
            else:
                add(
                    "mergeable_reference",
                    f"同一来源存在多条可进一步合并的引用：{title or url}",
                    "warning",
                    ref,
                )
        else:
            seen_keys[key] = {"position_key": position_key}

    headings = re.findall(
        r"(?m)^#{2,4}\s*(?:参考来源|参考资料|参考链接)\s*$", str(content or "")
    )
    if len(headings) > 1:
        add(
            "duplicate_reference_section",
            f"正文包含 {len(headings)} 个参考来源章节",
            "error",
        )
    blockers = sum(1 for issue in issues if issue.get("level") == "BLOCKER")
    warnings_count = len(issues) - blockers
    claim_link_report = link_claims_to_references(claims or [], refs)
    return {
        "ok": blockers == 0,
        "checked": len(refs),
        "errors": blockers,
        "warnings": warnings_count,
        "blockers": blockers,
        "issue_count": len(issues),
        "issues": issues,
        "levels": {
            "BLOCKER": blockers,
            "WARNING": warnings_count,
        },
        "publishable": blockers == 0 and warnings_count == 0,
        "can_publish": blockers == 0,
        "requires_confirmation": blockers == 0 and warnings_count > 0,
        "blocked": blockers > 0,
        "claim_links": claim_link_report["links"],
        "linked_claims": claim_link_report["linked_claims"],
        "unlinked_claims": claim_link_report["unlinked_claims"],
    }


def compact_facts_for_prompt(
    facts: list[dict], limit: int = 30, excerpt_chars: int = 400
) -> list[dict]:
    """给 Prompt 的事实证据精简视图（保留 fact_id/状态/证据定位，控制长度）。

    证据摘录超过 excerpt_chars 字符时截断并显式标记 source_excerpt_truncated，
    不假装证据完整（Prompt 03）。
    """
    compact: list[dict] = []
    for fact in (facts or [])[:limit]:
        excerpt = str(fact.get("source_excerpt") or "")
        item = {
            "fact_id": fact.get("fact_id"),
            "fact_text": fact.get("fact_text") or fact.get("fact"),
            "fact_type": fact.get("fact_type"),
            "verification_status": fact.get("verification_status"),
            "evidence_type": fact.get("evidence_type"),
            "source_title": fact.get("source_title"),
            "source_location": fact.get("source_location"),
            "source_file_path": fact.get("source_file_path"),
            "source_line_start": fact.get("source_line_start"),
            "source_line_end": fact.get("source_line_end"),
            "source_url": fact.get("source_url"),
            "source_excerpt": excerpt[:excerpt_chars],
            "source_excerpt_truncated": len(excerpt) > excerpt_chars,
            "verification_note": fact.get("verification_note") or "",
            # 事实分层：让写作模型在 Prompt 里直接看到「这是 README 自述 / 实测 /
            # 直接事实 / 推断」，以及证据强度（实现级/结构级/文档级），而不只靠
            # verification_status 猜。与 claims.py 的守卫同源，避免两套口径。
            "claim_type_hint": fact_claim_type_hint(fact),
            "evidence_strength": fact_evidence_strength(fact),
            "has_benchmark_provenance": fact_has_benchmark_provenance(fact),
        }
        # Benchmark 指标事实：把定义/口径/限制精简注入，避免写作阶段只看数字不看口径。
        metric = fact.get("benchmark") or {}
        if isinstance(metric, dict) and metric.get("metric_name"):
            item["benchmark_metric"] = {
                key: metric.get(key, "")
                for key in (
                    "metric_name", "metric_definition", "measurement_method",
                    "measurement_scope", "test_environment", "test_conditions",
                    "statistics_method", "limitations",
                )
                if metric.get(key)
            }
        # 省略空字段，避免 30 条事实时 Prompt 被键名/空串撑爆
        compact.append(
            {
                key: value
                for key, value in item.items()
                if value not in (None, "") or key in ("fact_id", "fact_text")
            }
        )
    return compact


# ---------------------------------------------------------------------------
# 分层事实分析：全局去重、冲突检测、全局摘要、重要事实索引、按章节检索
# ---------------------------------------------------------------------------


def _keywords(texts: list) -> set[str]:
    """从文本提取检索关键词（英文 token + 中文 2-gram），与 stages._keywords 同构。"""
    tokens: set[str] = set()
    for text in texts or []:
        value = str(text or "")
        for match in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]{1,}", value):
            tokens.add(match.lower())
        for run in re.findall(r"[\u4e00-\u9fff]{2,}", value):
            if len(run) <= 4:
                tokens.add(run)
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    return {token for token in tokens if len(token) >= 2}


def _fact_text_of(fact: dict) -> str:
    return str(
        fact.get("fact_text") or fact.get("fact") or fact.get("value") or ""
    ).strip()


def dedupe_facts_global(facts: list[dict], limit: int = 120) -> tuple[list[dict], int]:
    """全局去重（分层合并后再做一次）：同规范化文本合并证据，不丢来源。

    返回 (去重后事实, 合并掉的重复条数)。合并时保留首次出现顺序（轮询交错的覆盖度
    已在 stages._merge_chunk_facts 完成），并把重复条目的 supporting_sources 并入
    主条目，源事实的 fact_id 记入 merged_fact_ids 以便追溯。
    """
    primary: list[dict] = []
    by_key: dict[str, dict] = {}
    duplicates = 0
    for raw in facts or []:
        if not isinstance(raw, dict):
            continue
        fact = dict(raw)
        text = _fact_text_of(fact)
        key = re.sub(r"\s+", "", text).lower()
        if not key:
            continue
        existing = by_key.get(key)
        if existing is not None:
            duplicates += 1
            merged_ids = list(existing.get("merged_fact_ids") or [])
            if fact.get("fact_id"):
                merged_ids.append(str(fact["fact_id"]))
            existing["merged_fact_ids"] = merged_ids
            supports = list(existing.get("supporting_sources") or [])
            for support in (fact.get("supporting_sources") or []):
                if support not in supports:
                    supports.append(support)
            if supports:
                existing["supporting_sources"] = supports
            # 冲突状态合并：任一条冲突则整体标冲突
            if fact.get("verification_status") == "CONFLICTED":
                existing["verification_status"] = "CONFLICTED"
            continue
        if len(primary) >= limit:
            duplicates += 1
            continue
        by_key[key] = fact
        primary.append(fact)
    return primary, duplicates


def detect_fact_conflicts(facts: list[dict]) -> list[dict]:
    """分层冲突检测：不同事实共享同一「数字模板」但数值不同 → 认定为冲突对。

    verify_facts 已对单条事实与原文做过冲突标注；这里补一层「事实之间的横向冲突」
    （例如不同分块/来源分别给出性能提升 42% 与 62%）。返回冲突对列表，不修改入参。
    """
    groups: dict[str, list[dict]] = {}
    for fact in facts or []:
        text = _fact_text_of(fact)
        if not text or not _NUM_RE.search(text):
            continue
        template = _sentence_template(text)
        if "{N}" not in template:
            continue
        groups.setdefault(template, []).append(fact)
    conflicts: list[dict] = []
    for template, items in groups.items():
        if len(items) < 2:
            continue
        seen_values: dict[str, dict] = {}
        for item in items:
            numbers = tuple(m.group(0) for m in _NUM_RE.finditer(_compact(_fact_text_of(item))))
            signature = "|".join(numbers)
            if not signature:
                continue
            if signature in seen_values:
                other = seen_values[signature]
                if str(other.get("fact_id")) == str(item.get("fact_id")):
                    continue
                conflicts.append({
                    "fact_id": str(item.get("fact_id") or ""),
                    "conflict_with": str(other.get("fact_id") or ""),
                    "fact_text": _fact_text_of(item),
                    "conflicting_text": _fact_text_of(other),
                    "template": template,
                })
            else:
                seen_values[signature] = item
    return conflicts[:40]


def build_global_summary(
    facts: list[dict],
    chunk_summaries: list[str],
    *,
    understanding: dict | None = None,
    max_points: int = 10,
) -> dict:
    """全局结构化摘要（确定性汇总，不额外调用模型）。

    汇总各分块摘要 + 已核验事实，产出覆盖全素材的结构化视图：核心要点、关键数值、
    技术细节、局限（仅来自素材标注）与证据计数。启发式聚合会显式标注 heuristic。
    """
    understanding = understanding or {}
    points: list[str] = []
    for summary in chunk_summaries or []:
        text = str(summary or "").strip()
        if text and text not in points and len(points) < max_points:
            points.append(text)
    if not points:
        points = [str(p) for p in (understanding.get("key_points") or [])][:max_points]

    key_data: list[dict] = []
    seen_numbers: set[str] = set()
    for fact in facts or []:
        if fact.get("verification_status") not in ("VERIFIED", "PARTIALLY_VERIFIED", "CONFLICTED"):
            continue
        text = _fact_text_of(fact)
        for num, unit in number_units(text):
            signature = f"{num}{unit}"
            if signature in seen_numbers:
                continue
            seen_numbers.add(signature)
            key_data.append({
                "value": signature,
                "context": text[:160],
                "fact_id": str(fact.get("fact_id") or ""),
            })
            if len(key_data) >= 20:
                break
        if len(key_data) >= 20:
            break

    statuses = Counter(str(f.get("verification_status") or "UNVERIFIED") for f in (facts or []))
    types = Counter(str(f.get("fact_type") or "claim") for f in (facts or []))
    return {
        "summary": str(understanding.get("summary") or ""),
        "chunk_summaries": [str(s) for s in (chunk_summaries or []) if s],
        "key_points": points[:max_points],
        "key_data": key_data,
        "technical_details": [
            str(d) for d in (understanding.get("technical_details") or [])
        ][:10],
        "limitations": [str(d) for d in (understanding.get("limitations") or [])][:6],
        "status_counts": dict(statuses),
        "type_counts": dict(types),
        "heuristic": True,  # 明确声明为确定性聚合，非模型独立判断
    }


def build_fact_index(facts: list[dict]) -> list[dict]:
    """重要事实索引：按证据强度+事实类型+冲突加权排序，供写作/大纲按章节检索。

    每条索引项带关键词（由 fact_text+source_excerpt 提取），供 _keywords 复用做检索。
    返回按重要性降序的索引，不改变 facts 顺序。
    """
    def _score(fact: dict) -> tuple[int, int]:
        status = str(fact.get("verification_status") or "UNVERIFIED")
        base = {"VERIFIED": 4, "PARTIALLY_VERIFIED": 3, "CONFLICTED": 2, "UNVERIFIED": 1}.get(status, 1)
        kind = str(fact.get("fact_type") or "claim")
        bonus = 2 if kind in ("performance", "numeric", "version", "architecture") else 0
        if fact.get("supporting_sources"):
            bonus += 1
        return base + bonus, len(_fact_text_of(fact))

    indexed: list[dict] = []
    for fact in facts or []:
        text = " ".join([
            _fact_text_of(fact),
            str(fact.get("source_excerpt") or ""),
            str(fact.get("source_title") or ""),
            str(fact.get("source_location") or ""),
        ])
        indexed.append({
            "fact_id": str(fact.get("fact_id") or ""),
            "keywords": sorted(_keywords([text])),
            "status": str(fact.get("verification_status") or "UNVERIFIED"),
            "fact_type": str(fact.get("fact_type") or "claim"),
            "weight": _score(fact)[0],
        })
    indexed.sort(key=lambda item: (-item["weight"], item["fact_id"]))
    return indexed[:120]


def retrieve_facts_for_query(
    facts: list[dict],
    query: str,
    *,
    index: list[dict] | None = None,
    limit: int = 12,
) -> list[dict]:
    """按章节/查询检索相关事实：索引关键词命中优先，已验证优先，保序返回。"""
    query_keywords = _keywords([query])
    if not query_keywords:
        verified = [f for f in (facts or []) if f.get("verification_status") in ("VERIFIED", "PARTIALLY_VERIFIED")]
        return (verified or list(facts or []))[:limit]
    weights: dict[str, int] = {}
    if index:
        for item in index:
            overlap = len(query_keywords & set(item.get("keywords") or []))
            if overlap:
                weights[str(item.get("fact_id"))] = overlap + int(item.get("weight") or 0) / 10
    scored: list[tuple[float, int, dict]] = []
    for position, fact in enumerate(facts or []):
        fid = str(fact.get("fact_id") or "")
        score = float(weights.get(fid, 0))
        if not score:
            text = " ".join(
                str(fact.get(key) or "")
                for key in ("fact_text", "fact", "source_excerpt", "source_title", "source_location")
            ).lower()
            score = float(sum(1 for kw in query_keywords if kw in text))
        if score <= 0:
            continue
        if fact.get("verification_status") in ("VERIFIED", "PARTIALLY_VERIFIED"):
            score += 0.5
        scored.append((score, position, fact))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [fact for _, _, fact in scored[:limit]]


# ---------------------------------------------------------------------------
# Claim 证据充分性助手（供 pipeline/claims.py 使用）
#
# 关键原则：某个关键词/数字出现在素材里，不等于整条结论已被证明。
# 证据必须能定位到「来源 + 位置 + 原文摘录」，且语义单位/对象一致。
# ---------------------------------------------------------------------------

BENCHMARK_MARKERS = (
    "benchmark", "基准测试", "基准", "实测数据", "原始数据", "跑分", "压测",
    "吞吐测试", "延迟测试", "性能对比", "测量方法", "测试环境",
)


def fact_evidence_provenance(fact: dict) -> dict:
    """把 FactEvidence 拆成 Claim 可直接引用的证据出处。

    GitHub 项目至少支持 README 行号 / 源码文件路径+行号 / 官方文档链接 /
    Release 信息 / API 数据 / Benchmark 原始出处；这里全部结构化返回，
    缺失的维度显式为空，避免「有关键词就算证明」。
    """
    fact = fact or {}
    evidence_type = str(fact.get("evidence_type") or "MANUAL_INPUT")
    path = str(fact.get("source_file_path") or "")
    line_start = fact.get("source_line_start")
    line_end = fact.get("source_line_end")
    url = str(fact.get("source_url") or "")
    location = str(fact.get("source_location") or "")
    excerpt = str(fact.get("source_excerpt") or "")
    line_part = ""
    if line_start:
        line_part = f":{line_start}"
        if line_end and str(line_end) != str(line_start):
            line_part += f"-{line_end}"
    doc_like = evidence_type in ("DOCUMENTATION", "BLOG", "RELEASE", "ISSUE")
    # 源码文件/路径本身不是「测量结果」：只有出现 Benchmark/测量方法/测试环境等
    # 原始测量信号，或来自 Release 的可核对数值，才视为实测出处。
    benchmark = (
        any(marker in f"{excerpt} {location} {fact.get('source_title') or ''}".lower()
            for marker in BENCHMARK_MARKERS)
        or evidence_type == "RELEASE"
    )
    return {
        "evidence_id": str(fact.get("fact_id") or ""),
        "evidence_type": evidence_type,
        "source_id": str(fact.get("source_id") or ""),
        "source_paths": [path] if path else [],
        "source_path_lines": f"{path}{line_part}" if path else "",
        "readme_lines": line_part.lstrip(":") if evidence_type == "README" else "",
        "doc_url": url if doc_like else "",
        "release": url or location if evidence_type == "RELEASE" else "",
        "api_data": location if location.startswith("/repos") or "/repos/" in location else "",
        "benchmark_source": (url or path or location) if benchmark else "",
        "commit_sha": str(fact.get("commit_sha") or ""),
        "location": location,
        "excerpt": excerpt,
    }


def fact_has_benchmark_provenance(fact: dict) -> bool:
    """是否具备 Benchmark 原始出处（性能/实测结论的硬门槛）。

    源码实现只是「存在实现」，不等于「有测量数据」；只有出现 Benchmark/测量方法/
    测试环境等原始测量信号，或 Release 中可核对的数值，才视为实测出处。
    """
    fact = fact or {}
    if str(fact.get("fact_type") or "") not in ("performance", "numeric"):
        return False
    return bool(fact_evidence_provenance(fact)["benchmark_source"])


def fact_claim_type_hint(fact: dict) -> str:
    """根据证据类型推断事实在文章里应被表述为哪种 Claim。

    - API / Release / Issue / 可定位源码 → 已验证的直接事实；
    - README / 文档 / 博客中的描述 → 项目作者声称（SOURCE_CLAIM）；
    - 有 Benchmark 原始出处 → MEASURED_RESULT；
    - heuristic / 无定位信息 → UNKNOWN。
    """
    fact = fact or {}
    if fact.get("verification_status") == "CONFLICTED":
        return "CONFLICT"
    evidence_type = str(fact.get("evidence_type") or "")
    prov = fact_evidence_provenance(fact)
    if evidence_type in ("RELEASE", "ISSUE") or prov["api_data"]:
        return "DIRECT_FACT"
    if evidence_type == "SOURCE_CODE" and prov["source_path_lines"]:
        return "MEASURED_RESULT" if fact_has_benchmark_provenance(fact) else "DIRECT_FACT"
    if fact_has_benchmark_provenance(fact):
        return "MEASURED_RESULT"
    if evidence_type in ("README", "DOCUMENTATION", "BLOG", "MANUAL_INPUT"):
        return "SOURCE_CLAIM"
    return "UNKNOWN"


# 仅凭文件名 / 模块注释 / crate 拆分，不能当作「实现级」证据
_IMPL_SIGNALS = (
    "def ", "fn ", "class ", "struct ", "enum ", "trait ", "impl ", "function ",
    "async ", "await ", "return ", "let ", "const ", "var ", "match ", "loop ",
    " = ", " == ", " => ", " -> ",
)


def fact_evidence_strength(fact: dict) -> str:
    """证据强度分类：implementation / structural / documentation / none。

    用于拦截「仅凭文件名、模块注释、crate 拆分就推导并行初始化、性能提升、架构优势」
    这类结论：这类结论必须以 implementation 级源码（含实际逻辑/赋值/调用）或
    benchmark 原始出处为证据，structural/documentation 不能充当性能因果证据。
    """
    fact = fact or {}
    evidence_type = str(fact.get("evidence_type") or "")
    if evidence_type == "SOURCE_CODE":
        prov = fact_evidence_provenance(fact)
        raw_excerpt = str(fact.get("source_excerpt") or fact.get("fact_text") or "")
        code_lines = [
            line.strip()
            for line in raw_excerpt.splitlines()
            if line.strip() and not line.strip().startswith(("//", "#", "*", "/*", "--", "<!--"))
        ]
        code_text = re.sub(r"\s+", " ", " ".join(code_lines)).lower()
        # 去掉行内注释，避免注释文字（如 "// async init"）被当成实现逻辑
        code_text = re.sub(r"(?://|--|#).*$", "", code_text).strip()
        if not code_text and not prov["source_path_lines"]:
            return "none"
        if code_text and any(signal in code_text for signal in _IMPL_SIGNALS):
            return "implementation"
        # 只有路径/目录/注释信息，看不到实现逻辑：视为结构性证据
        return "structural"
    if evidence_type in ("README", "DOCUMENTATION", "BLOG", "MANUAL_INPUT", "RELEASE", "ISSUE"):
        return "documentation"
    return "none"
