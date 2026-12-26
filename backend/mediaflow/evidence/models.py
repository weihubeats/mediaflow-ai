"""独立 Evidence Engine 的数据模型。

素材（raw material）与证据（structured evidence）严格分离：
- 素材层只保存原始输入（README、源码文件、Issue、Release、文档、图片、网页）；
- 证据层只保存可追溯的结构化信息，每条证据必须带来源（source_id/source_url/
  file_path/commit_sha/line_range/collected_at）与证据类型、核验状态、置信度。

类型语义约束（模型层强制，避免把官方声明伪装成独立验证）：
- official_claim：项目方 README/文档/Release 自述，永远只能是 unverified；
- source_implementation / test_evidence / benchmark_evidence：来自真实采样内容的
  实现/测试/基准证据，可按采样完整度标为 verified 或 partial；
- external_evidence：第三方内容，默认 unverified；
- user_observation：用户提供的实际体验，标为 user_provided；
- inference：系统推断，不能标为 verified；
- unknown：无法归类，默认 unverified。
"""

from __future__ import annotations

import hashlib
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mediaflow.evidence.citations import build_citation_url


class EvidenceType(StrEnum):
    OFFICIAL_CLAIM = "official_claim"
    SOURCE_IMPLEMENTATION = "source_implementation"
    TEST_EVIDENCE = "test_evidence"
    BENCHMARK_EVIDENCE = "benchmark_evidence"
    EXTERNAL_EVIDENCE = "external_evidence"
    USER_OBSERVATION = "user_observation"
    INFERENCE = "inference"
    UNKNOWN = "unknown"
    # 语义别名：作者推断与系统推断共用 inference，避免调用方再造一套枚举
    AUTHOR_INFERENCE = "inference"


class VerificationStatus(StrEnum):
    VERIFIED = "verified"
    PARTIAL = "partial"
    UNVERIFIED = "unverified"
    USER_PROVIDED = "user_provided"


class ResearchStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    DEGRADED = "degraded"
    FAILED = "failed"


def _normalize_line_range(value: Any) -> tuple[int, int] | None:
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        start = value.get("start", value.get("start_line"))
        end = value.get("end", value.get("end_line"))
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        start, end = value
    else:
        raise ValueError("line_range 必须是 [start, end]、{start, end} 或 null")
    try:
        start_int = int(start)
        end_int = int(end)
    except (TypeError, ValueError) as exc:
        raise ValueError("line_range 起止行号必须是整数") from exc
    if start_int < 1:
        raise ValueError("line_range 起始行号必须 >= 1")
    if end_int < start_int:
        raise ValueError("line_range 结束行号不能小于起始行号")
    return (start_int, end_int)


class EvidenceItem(BaseModel):
    """一条结构化证据（冻结，可作为事实引用的最小单元）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_id: str
    source_id: str = ""
    source_type: str = ""
    source_url: str = ""
    file_path: str = ""
    commit_sha: str = ""
    content: str
    claim: str
    evidence_type: EvidenceType
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    line_range: tuple[int, int] | None = None
    collected_at: str = ""
    # 可选的结构化定位信息（不改变上述必需字段语义）
    symbol: str = ""
    tags: tuple[str, ...] = ()
    metadata: dict[str, Any] = Field(default_factory=dict)
    # 研究证据元信息：不重复 source_url/file_path/line_range/claim/verification_status，
    # 只补充公开引用、覆盖范围与更新时间所需字段。
    citation_url: str = ""
    coverage_scope: str = ""
    updated_at: str = ""
    public_citation_allowed: bool = True
    # 证据版本元数据：旧证据自动补齐，不要求重新采集
    file_sha: str = ""
    evidence_version: str = ""

    @field_validator("line_range", mode="before")
    @classmethod
    def _check_line_range(cls, value: Any) -> tuple[int, int] | None:
        return _normalize_line_range(value)

    @field_validator("evidence_id", "claim", "content")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not (value or "").strip():
            raise ValueError("证据的 evidence_id/claim/content 不能为空")
        return value.strip()

    @model_validator(mode="after")
    def _check_semantics(self) -> EvidenceItem:
        if self.evidence_type == EvidenceType.OFFICIAL_CLAIM:
            if self.verification_status != VerificationStatus.UNVERIFIED:
                raise ValueError("official_claim 只能是 unverified，不能当作独立验证结果")
        if self.evidence_type == EvidenceType.INFERENCE:
            if self.verification_status == VerificationStatus.VERIFIED:
                raise ValueError("inference 是系统推断，不能标记为 verified")
        if self.evidence_type == EvidenceType.USER_OBSERVATION:
            if self.verification_status != VerificationStatus.USER_PROVIDED:
                raise ValueError("user_observation 必须标记为 user_provided")
        if self.evidence_type in (
            EvidenceType.SOURCE_IMPLEMENTATION,
            EvidenceType.TEST_EVIDENCE,
            EvidenceType.BENCHMARK_EVIDENCE,
        ):
            # 源码/测试/基准证据无论完整还是部分采样，都必须绑定实际采样文件，
            # 不能只凭项目目录或 README 推断某个模块已经实现。
            if not self.file_path:
                raise ValueError("源码/测试/基准证据必须绑定实际采样文件 file_path")
        if not self.coverage_scope:
            object.__setattr__(self, "coverage_scope", self._default_coverage_scope())
        if not self.updated_at and self.collected_at:
            object.__setattr__(self, "updated_at", self.collected_at)
        if not self.citation_url:
            object.__setattr__(
                self,
                "citation_url",
                build_citation_url(
                    source_url=self.source_url,
                    source_type=self.source_type,
                    file_path=self.file_path,
                    line_range=self.line_range,
                    commit_sha=self.commit_sha,
                    branch=str(self.metadata.get("branch") or ""),
                    metadata=self.metadata,
                ),
            )
        if not (self.citation_url or self.source_url) or self.evidence_type in (
            EvidenceType.INFERENCE,
            EvidenceType.USER_OBSERVATION,
            EvidenceType.UNKNOWN,
        ):
            object.__setattr__(self, "public_citation_allowed", False)
        if not self.file_sha and self.file_path and self.content:
            object.__setattr__(
                self,
                "file_sha",
                hashlib.sha256(self.content.encode("utf-8")).hexdigest()[:16],
            )
        if not self.evidence_version:
            basis = "|".join(
                (
                    self.commit_sha,
                    self.source_url,
                    self.file_path,
                    self.file_sha,
                    self.collected_at,
                    self.content[:2000],
                )
            )
            object.__setattr__(
                self,
                "evidence_version",
                "ev1-" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:12],
            )
        return self

    def _default_coverage_scope(self) -> str:
        if self.evidence_type == EvidenceType.OFFICIAL_CLAIM:
            return "official_document"
        if self.evidence_type == EvidenceType.TEST_EVIDENCE:
            return "test_file"
        if self.evidence_type == EvidenceType.BENCHMARK_EVIDENCE:
            return "benchmark_file"
        if self.evidence_type == EvidenceType.SOURCE_IMPLEMENTATION:
            return "source_symbol" if self.symbol else "source_file"
        if self.evidence_type == EvidenceType.EXTERNAL_EVIDENCE:
            return "external_source"
        if self.evidence_type == EvidenceType.USER_OBSERVATION:
            return "user_observation"
        if self.evidence_type == EvidenceType.INFERENCE:
            return "inference"
        return "unknown"

    @property
    def line_start(self) -> int | None:
        return self.line_range[0] if self.line_range else None

    @property
    def line_end(self) -> int | None:
        return self.line_range[1] if self.line_range else None

    @property
    def location(self) -> str:
        if not self.file_path:
            return ""
        if self.line_range is None:
            return self.file_path
        start, end = self.line_range
        return f"{self.file_path}:{start}-{end}" if end != start else f"{self.file_path}:{start}"

    # 兼容读取别名：不增加重复存储字段。
    @property
    def excerpt(self) -> str:
        return self.content

    @property
    def claim_text(self) -> str:
        return self.claim

    @property
    def source_updated_at(self) -> str:
        return self.updated_at or self.collected_at


class EvidenceCoverage(BaseModel):
    """证据覆盖度指标：由实际证据与采样统计确定性计算。"""

    model_config = ConfigDict(extra="forbid")

    source_count: int = 0
    material_count: int = 0
    evidence_count: int = 0
    by_type: dict[str, int] = Field(default_factory=dict)
    by_verification: dict[str, int] = Field(default_factory=dict)
    code_file_count: int = 0
    sampled_source_file_count: int = 0
    module_count: int = 0
    test_file_count: int = 0
    benchmark_evidence_count: int = 0
    official_claim_count: int = 0
    verified_count: int = 0
    partial_count: int = 0
    unverified_count: int = 0
    has_source_code: bool = False
    has_tests: bool = False
    has_benchmark: bool = False
    sampling: dict[str, Any] = Field(default_factory=dict)
    # 实际进入证据集合的采样文件路径（用于校验源码路径确实存在且已采样）
    sampled_file_paths: list[str] = Field(default_factory=list)
    public_citation_count: int = 0


class EvidenceStore(BaseModel):
    """证据仓库（阶段 3 产物，阶段 4+ 只读消费）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    items: list[EvidenceItem] = Field(default_factory=list)
    coverage: EvidenceCoverage = Field(default_factory=EvidenceCoverage)

    def by_id(self) -> dict[str, EvidenceItem]:
        return {item.evidence_id: item for item in self.items}

    def of_type(self, evidence_type: EvidenceType) -> list[EvidenceItem]:
        return [item for item in self.items if item.evidence_type == evidence_type]

    def source_evidence(self) -> list[EvidenceItem]:
        sampled = set(self.coverage.sampled_file_paths or [])
        return [
            item
            for item in self.items
            if item.evidence_type
            in (
                EvidenceType.SOURCE_IMPLEMENTATION,
                EvidenceType.TEST_EVIDENCE,
                EvidenceType.BENCHMARK_EVIDENCE,
            )
            and (
                not sampled
                or item.file_path.strip().lstrip("/") in sampled
            )
        ]

    def sampled_paths(self) -> set[str]:
        """实际被采样并进入素材层的文件路径；兼容旧 EvidenceStore 的只读推断。"""
        paths = {str(path).strip().lstrip("/") for path in self.coverage.sampled_file_paths if path}
        if paths:
            return paths
        return {
            item.file_path.strip().lstrip("/")
            for item in self.items
            if item.file_path and item.evidence_type != EvidenceType.OFFICIAL_CLAIM
        }

    def has_sampled_path(self, path: str) -> bool:
        candidate = str(path or "").strip().lstrip("/")
        return bool(candidate and candidate in self.sampled_paths())

    def citable_items(self) -> list[EvidenceItem]:
        return [
            item
            for item in self.items
            if item.public_citation_allowed and bool(item.citation_url or item.source_url)
        ]
