"""阶段 3 证据提取入口：委托给独立 Evidence Engine（mediaflow.evidence）。

素材层（mediaflow.materials）与证据层（mediaflow.evidence）彻底分离；
本模块只保留生成管线侧的薄封装，不再包含任何 README 解析/证据分类逻辑。
"""

from __future__ import annotations

from mediaflow.evidence import (
    EvidenceCoverage,
    EvidenceEngine,
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
    extract_evidence,
)

__all__ = [
    "EvidenceCoverage",
    "EvidenceEngine",
    "EvidenceItem",
    "EvidenceStore",
    "EvidenceType",
    "VerificationStatus",
    "extract_evidence",
]
