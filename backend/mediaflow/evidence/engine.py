"""独立 Evidence Engine：把原始素材转换为结构化、可追溯、分类严格的证据。

确定性规则（不调用模型）：
- 只有 allocated_budget > 0 且实际采样到非空正文的文件才允许进入证据集合；
- README/文档自然语言只能产出 official_claim + unverified，绝不改写成独立验证结果；
- 采样源码按「测试 / 基准 / 实现」分类，产出 source_implementation / test_evidence /
  benchmark_evidence，保留 file_path、commit_sha、line_range、collected_at；
- 第三方内容产出 external_evidence；用户输入产出 user_observation；
- 每条证据必须有来源与内容，研究阶段不得引用不存在的 evidence_id。
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Any

from mediaflow.evidence.models import (
    EvidenceCoverage,
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
)
from mediaflow.evidence.readme import (
    ReadmeClaim,
    ReadmeExtraction,
    extract_readme,
    extract_text_claims,
)
from mediaflow.materials.models import (
    ManualMaterial,
    MaterialBundle,
    MaterialCollection,
    MaterialFile,
)

_TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|e2e|integration)(/|$)|"
    r"(^|/)[^/]*(?:\.|_)(?:test|spec|tests)\.[a-z0-9]+$|"
    r"(^|/)[^/]*_tests\.(?:rs|py|go|ts|js)$|(^|/)test_[^/]+\.(?:py|rs|go|ts|js)$",
    re.IGNORECASE,
)
_BENCH_PATH_RE = re.compile(
    r"(^|/)(benches?|benchmarks?|perf|performance)(/|$|\.|_|-)|"
    r"(^|/)[^/]*(?:bench|benchmark)[^/]*\.[a-z0-9]+$",
    re.IGNORECASE,
)
_TEST_SYMBOL_RE = re.compile(r"^(test_|should_|it_)|_test$|tests?$", re.IGNORECASE)
_BENCH_SYMBOL_RE = re.compile(r"bench|benchmark|perf|latency|throughput", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|s\b|ms\b|mb\b|gb\b|kb\b|倍|x\b|秒|毫秒)?")


def utc_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _module_for_path(path: str) -> str:
    parts = [p for p in (path or "").strip("/").split("/") if p]
    if len(parts) <= 1:
        return "."
    return "/".join(parts[:-1])


def _classify_file(f: MaterialFile) -> EvidenceType:
    path = f.path or ""
    if f.category == "test" or _TEST_PATH_RE.search(path):
        return EvidenceType.TEST_EVIDENCE
    if (
        f.category == "benchmark"
        or f.role == "benchmark"
        or _BENCH_PATH_RE.search(path)
        or any(_BENCH_SYMBOL_RE.search(str(sym.get("name") or "")) for sym in f.symbols)
    ):
        return EvidenceType.BENCHMARK_EVIDENCE
    return EvidenceType.SOURCE_IMPLEMENTATION


def _symbol_claim(file_path: str, symbol: dict[str, Any], evidence_type: EvidenceType) -> str:
    kind = str(symbol.get("kind") or "function")
    name = str(symbol.get("name") or "")
    start = symbol.get("line_start")
    end = symbol.get("line_end")
    loc = f"{file_path}:{start}-{end}" if start and end else file_path
    if evidence_type == EvidenceType.TEST_EVIDENCE:
        prefix = "测试代码"
    elif evidence_type == EvidenceType.BENCHMARK_EVIDENCE:
        prefix = "基准/性能代码"
    else:
        prefix = "源码实现"
    calls = [str(c) for c in (symbol.get("calls") or []) if str(c).strip()][:6]
    suffix = f"，调用 {', '.join(calls)}" if calls else ""
    return f"{prefix}：{kind} {name}（{loc}）{suffix}"


def _file_claim(file: MaterialFile, evidence_type: EvidenceType) -> str:
    if evidence_type == EvidenceType.TEST_EVIDENCE:
        prefix = "测试文件"
    elif evidence_type == EvidenceType.BENCHMARK_EVIDENCE:
        prefix = "基准/性能文件"
    elif file.category in ("config", "dependency"):
        prefix = "配置/依赖文件"
    else:
        prefix = "源码文件"
    details: list[str] = []
    if file.module:
        details.append(f"模块 {file.module}")
    if file.language:
        details.append(file.language)
    details.append(f"保留 {file.kept_chars}/{file.original_chars or file.kept_chars} 字符")
    if file.truncation_strategy and file.truncation_strategy != "none":
        details.append(f"截断策略 {file.truncation_strategy}")
    return f"{prefix} {file.path}（{'，'.join(details)}）"


def _clip_lines(text: str, max_chars: int = 8000) -> tuple[str, int]:
    raw = text or ""
    if len(raw) <= max_chars:
        return raw, max(1, raw.count("\n") + 1)
    clipped = raw[:max_chars]
    return clipped, max(1, clipped.count("\n") + 1)


class EvidenceEngine:
    """把素材集合转换为 EvidenceStore。"""

    def __init__(self) -> None:
        self._items: list[EvidenceItem] = []
        self._seq = 0

    def _next_id(self) -> str:
        self._seq += 1
        return f"ev-{self._seq:04d}"

    def _add(self, **kwargs: Any) -> None:
        if not str(kwargs.get("content") or "").strip():
            return
        if not str(kwargs.get("claim") or "").strip():
            return
        self._items.append(EvidenceItem(evidence_id=self._next_id(), **kwargs))

    # ---- README / 文档 ----


    def add_project_positioning(self, bundle: MaterialBundle, *, collected_at: str) -> None:
        """项目官方定位：把 source 标题/描述/README 首屏与统计数字作为高位证据置顶。"""
        import re as _re

        readme = bundle.markdown_content or bundle.content or ""
        lines: list[str] = []
        title, description = bundle.title.strip(), bundle.description.strip()
        if title:
            lines.append(f"项目名称：{title}")
        if description:
            lines.append(f"官方一句话描述：{description}")
        image_alt = _re.search(r"<img[^>]+alt=[\"']([^\"']+)[\"']", readme, _re.IGNORECASE)
        if image_alt and image_alt.group(1).strip():
            lines.append(f"README 横幅定位：{image_alt.group(1).strip()}")
        # 通用首屏定位句：从 README 开头抽取标语/主张句，不预设任何具体项目名称或技术栈
        headline_count = 0
        for line in readme.splitlines()[:40]:
            stripped = line.strip()
            if not stripped or _re.match(r"^(?:!\[|\[!\[|<|```|\||[-*+]\s|\d+\.\s)", stripped):
                continue
            if "http://" in stripped or "https://" in stripped or "shields.io" in stripped:
                continue
            candidate = _re.sub(r"[#>*_`]+", " ", stripped)
            candidate = _re.sub(r"\s+", " ", candidate).strip()
            if len(candidate) < 12 or len(candidate) > 180:
                continue
            if candidate in lines:
                continue
            lines.append(candidate)
            headline_count += 1
            if headline_count >= 3:
                break
        for pattern in (
            r"[^\n]{0,80}\d{1,3}(?:,\d{3})+\s+downloads[^\n]{0,80}",
            r"[^\n]{0,80}Compare[^\n]{0,120}(?:benchmark|release notes)[^\n]{0,80}",
            r"[^\n]{0,80}https?://(?:www\.)?(?!github\.com)[a-z0-9.-]+\.[a-z]{2,}[^\n]{0,40}",
        ):
            for match in _re.findall(pattern, readme, _re.IGNORECASE)[:3]:
                cleaned = _re.sub(r"\s+", " ", str(match)).strip()
                if cleaned and cleaned not in lines:
                    lines.append(cleaned)
        site = (bundle.metadata or {}).get("official_website")
        if isinstance(site, dict) and site.get("url"):
            lines.append(f"官网：{site.get('url')}")
            if site.get("title"):
                lines.append(f"官网标题：{site.get('title')}")
            if site.get("description"):
                lines.append(f"官网描述：{site.get('description')}")
            excerpt = str(site.get("text_excerpt") or "").strip()
            if excerpt:
                lines.append(f"官网正文摘录：{excerpt[:1200]}")
        if not lines:
            return
        content = "\n".join(lines)
        self._add(
            source_id=bundle.source_id,
            source_type=bundle.source_type,
            source_url=bundle.url,
            file_path="README.md",
            commit_sha=bundle.commit_sha,
            content=content,
            claim=f"项目方声称（官方定位）：{description or title}",
            evidence_type=EvidenceType.OFFICIAL_CLAIM,
            confidence=0.75,
            verification_status=VerificationStatus.UNVERIFIED,
            collected_at=collected_at,
            tags=("positioning", "readme", "official"),
            metadata={"positioning": True, "branch": bundle.branch},
        )

    def add_readme_claims(
        self,
        claims: list[ReadmeClaim] | ReadmeExtraction,
        *,
        source_id: str,
        source_type: str,
        source_url: str,
        commit_sha: str,
        collected_at: str,
        file_path: str = "README.md",
        prefix: str = "项目方声称",
        branch: str = "",
    ) -> None:
        if isinstance(claims, ReadmeExtraction):
            claims = claims.claims
        for claim in claims:
            text = claim.text.strip()
            if not text:
                continue
            prefix_text = f"{prefix}：" if prefix else ""
            claim_text = text if text.startswith(prefix) else f"{prefix_text}{text}"
            self._add(
                source_id=source_id,
                source_type=source_type,
                source_url=source_url,
                file_path=file_path,
                commit_sha=commit_sha,
                content=text,
                claim=claim_text,
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                confidence=0.6 if claim.has_metrics else 0.5,
                verification_status=VerificationStatus.UNVERIFIED,
                line_range=claim.line_range,
                collected_at=collected_at,
                tags=("readme" if file_path.lower().endswith("readme.md") else "doc", claim.kind)
                + (("metrics",) if claim.has_metrics else ()),
                metadata={
                    "section": claim.section,
                    "claim_kind": claim.kind,
                    "has_metrics": claim.has_metrics,
                    "branch": branch,
                    **claim.metadata,
                },
            )

    # ---- GitHub 仓库采样文件 ----

    def add_repository_files(
        self,
        bundle: MaterialBundle,
        *,
        collected_at: str,
    ) -> None:
        for file in bundle.files:
            if file.category == "readme":
                continue
            if not file.usable:
                # 预算为 0 / 抓取失败 / 空内容绝不进入证据集合
                continue
            file_sha = hashlib.sha256(file.content.encode("utf-8")).hexdigest()[:16]
            if file.category == "doc":
                claims = (
                    extract_readme(file.content, limit=30).claims
                    if file.path.lower().endswith((".md", ".mdx", ".rst"))
                    else [
                        ReadmeClaim(
                            text=item.text,
                            line_range=item.line_range,
                            kind="natural_language",
                            has_metrics=item.has_metrics,
                        )
                        for item in extract_text_claims(file.content, limit=30)
                    ]
                )
                for claim in claims:
                    text = claim.text.strip()
                    if not text:
                        continue
                    self._add(
                        source_id=bundle.source_id,
                        source_type=bundle.source_type,
                        source_url=bundle.url,
                        file_path=file.path,
                        commit_sha=bundle.commit_sha,
                        file_sha=file_sha,
                        content=text,
                        claim=f"项目文档声称：{text}",
                        evidence_type=EvidenceType.OFFICIAL_CLAIM,
                        confidence=0.55 if claim.has_metrics else 0.5,
                        verification_status=VerificationStatus.UNVERIFIED,
                        line_range=claim.line_range,
                        collected_at=collected_at,
                        tags=("doc", claim.kind),
                        metadata={
                            "section": claim.section,
                            "module": file.module,
                            "has_metrics": claim.has_metrics,
                            "branch": bundle.branch,
                            **claim.metadata,
                        },
                    )
                continue

            evidence_type = _classify_file(file)
            base_tags = tuple(
                tag for tag in (file.category, file.role, file.module, file.language) if tag
            )
            verified_status = (
                VerificationStatus.VERIFIED
                if file.status == "sampled" and file.truncation_strategy == "none"
                else VerificationStatus.PARTIAL
            )
            symbols: list[dict[str, Any]] = []
            for raw in file.symbols or []:
                if not isinstance(raw, dict):
                    continue
                text = str(raw.get("text") or "").strip()
                name = str(raw.get("name") or "").strip()
                if not text or not name:
                    continue
                if str(raw.get("name")) == "<dependencies>":
                    continue
                symbols.append(raw)
            symbols.sort(
                key=lambda s: (
                    -float(s.get("importance") or 0),
                    int(s.get("line_start") or 0),
                )
            )
            if symbols:
                for symbol in symbols[:10]:
                    body = str(symbol.get("text") or "").strip()
                    start = int(symbol.get("line_start") or 1)
                    end = int(symbol.get("line_end") or start)
                    content, kept_lines = _clip_lines(body, max_chars=6000)
                    line_range = (start, min(end, start + kept_lines - 1))
                    self._add(
                        source_id=bundle.source_id,
                        source_type=bundle.source_type,
                        source_url=bundle.url,
                        file_path=file.path,
                        commit_sha=bundle.commit_sha,
                        file_sha=file_sha,
                        content=content,
                        claim=_symbol_claim(file.path, symbol, evidence_type),
                        evidence_type=evidence_type,
                        confidence=0.88 if file.status == "sampled" else 0.78,
                        verification_status=verified_status,
                        line_range=line_range,
                        collected_at=collected_at,
                        symbol=str(symbol.get("name") or ""),
                        tags=base_tags + (str(symbol.get("kind") or "symbol"),),
                        metadata={
                            "module": file.module,
                            "category": file.category,
                            "symbol_kind": symbol.get("kind"),
                            "symbol_reason": symbol.get("reason"),
                            "calls": list(symbol.get("calls") or [])[:12],
                            "signature": symbol.get("signature") or "",
                            "sampling_strategy": file.truncation_strategy,
                            "sampled_file": True,
                            "branch": bundle.branch,
                        },
                    )
            else:
                content, kept_lines = _clip_lines(file.content, max_chars=8000)
                line_count = file.line_count or max(1, file.content.count("\n") + 1)
                self._add(
                    source_id=bundle.source_id,
                    source_type=bundle.source_type,
                    source_url=bundle.url,
                    file_path=file.path,
                    commit_sha=bundle.commit_sha,
                    content=content,
                    claim=_file_claim(file, evidence_type),
                    evidence_type=evidence_type,
                    confidence=0.9 if file.status == "sampled" else 0.75,
                    verification_status=verified_status,
                    line_range=(1, min(line_count, max(1, content.count("\n") + 1))),
                    collected_at=collected_at,
                    tags=base_tags + ("file",),
                    metadata={
                        "module": file.module,
                        "category": file.category,
                        "language": file.language,
                        "original_size": file.original_size,
                        "original_chars": file.original_chars,
                        "allocated_budget": file.allocated_budget,
                        "fetched_chars": file.fetched_chars,
                        "kept_chars": file.kept_chars,
                        "truncation_strategy": file.truncation_strategy,
                        "line_count": line_count,
                        "sampled_file": True,
                        "branch": bundle.branch,
                    },
                )

    # ---- 通用素材 / 手动素材 ----

    def add_text_evidence(
        self,
        *,
        text: str,
        source_id: str,
        source_type: str,
        source_url: str,
        commit_sha: str,
        collected_at: str,
        evidence_type: EvidenceType,
        verification_status: VerificationStatus,
        file_path: str = "",
        confidence: float = 0.5,
        prefix: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        for claim in extract_text_claims(text):
            sentence = claim.text.strip()
            if not sentence:
                continue
            self._add(
                source_id=source_id,
                source_type=source_type,
                source_url=source_url,
                file_path=file_path,
                commit_sha=commit_sha,
                content=sentence,
                claim=f"{prefix}：{sentence}" if prefix else sentence,
                evidence_type=evidence_type,
                confidence=confidence,
                verification_status=verification_status,
                line_range=claim.line_range,
                collected_at=collected_at,
                tags=("text",),
                metadata={"has_metrics": claim.has_metrics, **(metadata or {})},
            )

    def add_bundle(self, bundle: MaterialBundle) -> None:
        collected_at = bundle.collected_at or utc_iso()
        is_repo = bool(bundle.files) or bool(bundle.repository)
        if is_repo:
            self.add_project_positioning(bundle, collected_at=collected_at)
            self.add_repository_files(bundle, collected_at=collected_at)
            readme_text = bundle.markdown_content or bundle.content
            if readme_text.strip():
                self.add_readme_claims(
                    extract_readme(readme_text, limit=50),
                    source_id=bundle.source_id,
                    source_type=bundle.source_type,
                    source_url=bundle.url,
                    commit_sha=bundle.commit_sha,
                    collected_at=collected_at,
                    file_path="README.md",
                    branch=bundle.branch,
                )
            return

        target_kind = str((bundle.metadata or {}).get("target_kind") or "")
        text = bundle.markdown_content or bundle.content
        if not text.strip():
            return
        if bundle.source_type == "github":
            if target_kind == "release":
                self.add_readme_claims(
                    extract_readme(text, limit=30),
                    source_id=bundle.source_id,
                    source_type=bundle.source_type,
                    source_url=bundle.url,
                    commit_sha=bundle.commit_sha,
                    collected_at=collected_at,
                    file_path="RELEASE.md",
                    prefix="项目发布说明声称",
                    branch=bundle.branch,
                )
            elif target_kind in ("issue", "pull"):
                self.add_text_evidence(
                    text=text,
                    source_id=bundle.source_id,
                    source_type=bundle.source_type,
                    source_url=bundle.url,
                    commit_sha=bundle.commit_sha,
                    collected_at=collected_at,
                    evidence_type=EvidenceType.EXTERNAL_EVIDENCE,
                    verification_status=VerificationStatus.UNVERIFIED,
                    confidence=0.45,
                    metadata={"target_kind": target_kind},
                )
            else:
                # blob / 文档 / 无文件仓库描述：项目方文档自述
                claims = extract_readme(text, limit=40)
                self.add_readme_claims(
                    claims,
                    source_id=bundle.source_id,
                    source_type=bundle.source_type,
                    source_url=bundle.url,
                    commit_sha=bundle.commit_sha,
                    collected_at=collected_at,
                    file_path="README.md",
                    prefix="项目方声称",
                    branch=bundle.branch,
                )
            return

        if bundle.source_type in ("manual",):
            evidence_type = EvidenceType.USER_OBSERVATION
            verification = VerificationStatus.USER_PROVIDED
            prefix = "用户观察"
            confidence = 0.65
        else:
            evidence_type = EvidenceType.EXTERNAL_EVIDENCE
            verification = VerificationStatus.UNVERIFIED
            prefix = "外部来源声称"
            confidence = 0.45
        self.add_text_evidence(
            text=text,
            source_id=bundle.source_id,
            source_type=bundle.source_type,
            source_url=bundle.url,
            commit_sha=bundle.commit_sha,
            collected_at=collected_at,
            evidence_type=evidence_type,
            verification_status=verification,
            file_path="",
            confidence=confidence,
            prefix=prefix,
            metadata={"target_kind": target_kind},
        )

    def add_manual(self, manual: ManualMaterial) -> None:
        collected_at = manual.collected_at or utc_iso()
        self.add_text_evidence(
            text=manual.text,
            source_id="manual",
            source_type="manual",
            source_url="",
            commit_sha="",
            collected_at=collected_at,
            evidence_type=EvidenceType.USER_OBSERVATION,
            verification_status=VerificationStatus.USER_PROVIDED,
            confidence=0.65,
            prefix="用户观察",
            metadata={"manual_title": manual.title},
        )

    # ---- 汇总 ----

    def build(
        self,
        collection: MaterialCollection,
        *,
        manual_text: str = "",
        manual_title: str = "",
        manual_collected_at: str = "",
    ) -> EvidenceStore:
        self._items = []
        self._seq = 0
        for bundle in collection.bundles:
            self.add_bundle(bundle)
        if manual_text.strip():
            self.add_manual(
                ManualMaterial(
                    title=manual_title,
                    text=manual_text,
                    collected_at=manual_collected_at,
                )
            )
        elif collection.manual is not None and collection.manual.text.strip():
            self.add_manual(collection.manual)
        items = list(self._items)
        coverage = self._coverage(collection, items)
        return EvidenceStore(items=items, coverage=coverage)

    @staticmethod
    def _coverage(collection: MaterialCollection, items: list[EvidenceItem]) -> EvidenceCoverage:
        by_type: dict[str, int] = {}
        by_verification: dict[str, int] = {}
        for item in items:
            by_type[item.evidence_type.value] = by_type.get(item.evidence_type.value, 0) + 1
            by_verification[item.verification_status.value] = (
                by_verification.get(item.verification_status.value, 0) + 1
            )

        # 采样统计与模块统计：从素材文件汇总（只统计预算 > 0 且实际采样的文件）
        sampling_files: list[MaterialFile] = []
        modules: dict[str, dict[str, Any]] = {}
        repository_summaries: list[dict[str, Any]] = []
        for bundle in collection.bundles:
            sampling_files.extend(bundle.files)
            repository = bundle.repository if isinstance(bundle.repository, dict) else {}
            summary = (
                repository.get("sampling", {}).get("summary", {})
                if isinstance(repository.get("sampling"), dict)
                else {}
            )
            if isinstance(summary, dict) and summary:
                repository_summaries.append(summary)
            for module in repository.get("modules") or []:
                if isinstance(module, dict) and module.get("name"):
                    modules.setdefault(str(module["name"]), module)
        for file in sampling_files:
            if not file.usable or file.category == "readme":
                continue
            module = file.module or _module_for_path(file.path)
            entry = modules.setdefault(module, {"name": module, "sampled_files": 0})
            entry["sampled_files"] = int(entry.get("sampled_files") or 0) + 1

        # 只有 category=source 的采样文件才算源码文件；config/dependency/doc 不计入源码数量
        source_file_paths = {
            file.path
            for file in sampling_files
            if file.usable and file.category == "source" and file.path
        }
        test_file_paths = {
            file.path
            for file in sampling_files
            if file.usable and file.category == "test" and file.path
        }
        bench_file_paths = {
            file.path
            for file in sampling_files
            if file.usable
            and file.path
            and (file.category == "benchmark" or file.role == "benchmark")
        }
        code_file_paths = source_file_paths | test_file_paths | bench_file_paths

        sampled_file_paths: set[str] = set()
        for bundle in collection.bundles:
            for file in bundle.files:
                if file.usable and file.path:
                    sampled_file_paths.add(file.path.strip().lstrip("/"))
            readme_text = bundle.markdown_content or bundle.content
            if readme_text.strip():
                sampled_file_paths.add("README.md")
        public_citation_count = sum(
            1
            for item in items
            if item.public_citation_allowed and bool(item.citation_url or item.source_url)
        )
        aggregate = {
            "planned_files": 0,
            "attempted_files": 0,
            "sampled_files": 0,
            "sampled_source_files": len(source_file_paths),
            "sampled_test_files": len(test_file_paths),
            "truncated_files": 0,
            "failed_files": 0,
            "skipped_files": 0,
            "budget_zero_files": 0,
            "total_source_files": 0,
            "tests_discovered": 0,
            "entry_files": 0,
            "tree_truncated": False,
        }
        for summary in repository_summaries:
            for key in (
                "planned_files",
                "attempted_files",
                "sampled_files",
                "truncated_files",
                "failed_files",
                "skipped_files",
                "budget_zero_files",
                "total_source_files",
                "tests_discovered",
                "entry_files",
            ):
                try:
                    aggregate[key] = int(aggregate[key]) + int(summary.get(key) or 0)
                except (TypeError, ValueError):
                    continue
            if summary.get("tree_truncated"):
                aggregate["tree_truncated"] = True
        if not repository_summaries:
            usable = [f for f in sampling_files if f.usable]
            aggregate["planned_files"] = len(sampling_files)
            aggregate["attempted_files"] = len(sampling_files)
            aggregate["sampled_files"] = len(usable)
            aggregate["total_source_files"] = len(
                [f for f in sampling_files if f.category == "source"]
            )
            aggregate["budget_zero_files"] = len(
                [f for f in sampling_files if f.allocated_budget <= 0]
            )
            aggregate["truncated_files"] = len([f for f in usable if f.status == "truncated"])
            aggregate["failed_files"] = len(
                [f for f in sampling_files if f.failure_reason and not f.failure_reason.startswith("budget_zero")]
            )
        # 以实际采样文件为准（避免 summary 与文件记录不一致时虚增源码数量）
        aggregate["sampled_source_files"] = len(source_file_paths)
        aggregate["sampled_test_files"] = len(test_file_paths)
        aggregate["module_count"] = len(modules) if modules else 0

        verified = by_verification.get(VerificationStatus.VERIFIED.value, 0)
        partial = by_verification.get(VerificationStatus.PARTIAL.value, 0)
        unverified = by_verification.get(VerificationStatus.UNVERIFIED.value, 0)
        material_count = len(collection.bundles) + (1 if collection.manual is not None else 0)
        if not collection.bundles and not collection.manual:
            material_count = 1 if items and any(i.source_type == "manual" for i in items) else 0
        return EvidenceCoverage(
            source_count=len(collection.bundles),
            material_count=material_count,
            evidence_count=len(items),
            by_type=by_type,
            by_verification=by_verification,
            code_file_count=len(code_file_paths),
            sampled_source_file_count=len(source_file_paths),
            module_count=len(modules) if modules else 0,
            test_file_count=len(test_file_paths),
            benchmark_evidence_count=by_type.get(EvidenceType.BENCHMARK_EVIDENCE.value, 0),
            official_claim_count=by_type.get(EvidenceType.OFFICIAL_CLAIM.value, 0),
            verified_count=verified,
            partial_count=partial,
            unverified_count=unverified,
            has_source_code=bool(source_file_paths),
            has_tests=bool(test_file_paths),
            has_benchmark=bool(bench_file_paths)
            or by_type.get(EvidenceType.BENCHMARK_EVIDENCE.value, 0) > 0,
            sampling=aggregate,
            sampled_file_paths=sorted(sampled_file_paths),
            public_citation_count=public_citation_count,
        )


def extract_evidence(
    collection: MaterialCollection,
    *,
    manual_text: str = "",
    manual_title: str = "",
) -> EvidenceStore:
    return EvidenceEngine().build(
        collection, manual_text=manual_text, manual_title=manual_title
    )
