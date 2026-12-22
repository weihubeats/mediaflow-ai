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

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class EvidenceType(StrEnum):
    OFFICIAL_CLAIM = "official_claim"
    SOURCE_IMPLEMENTATION = "source_implementation"
    TEST_EVIDENCE = "test_evidence"
    BENCHMARK_EVIDENCE = "benchmark_evidence"
    EXTERNAL_EVIDENCE = "external_evidence"
    USER_OBSERVATION = "user_observation"
    INFERENCE = "inference"
    UNKNOWN = "unknown"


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
            if (
                self.verification_status == VerificationStatus.VERIFIED
                and not self.file_path
            ):
                raise ValueError("已验证的源码/测试/基准证据必须带 file_path")
        return self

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
        return [
            item
            for item in self.items
            if item.evidence_type
            in (
                EvidenceType.SOURCE_IMPLEMENTATION,
                EvidenceType.TEST_EVIDENCE,
                EvidenceType.BENCHMARK_EVIDENCE,
            )
        ]
