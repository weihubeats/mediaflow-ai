"""证据相关性排序：把「读者决策相关」的事实排到前面。

背景：证据按抽取顺序排列（源码文件在前、README 声明在后），而大纲/改写等阶段
只取前 N 条摘要，导致模型只能看到构建脚本、CI 配置、补丁这类仓库杂活，
看不到获取渠道、排除清单、量化指标、成本、安装命令这些真正决定
「值不值得试」的事实。

本模块只做确定性打分，不改 evidence_id，也不删除任何证据；调用方按得分取 top-N。
所有信号均为跨项目通用的类别/模式，不绑定任何具体项目、产品名或仓库路径。
"""

from __future__ import annotations

import re

from mediaflow.evidence.models import EvidenceItem, EvidenceStore, EvidenceType, VerificationStatus

_SOURCE_EVIDENCE_TYPES = {
    EvidenceType.SOURCE_IMPLEMENTATION,
    EvidenceType.TEST_EVIDENCE,
    EvidenceType.BENCHMARK_EVIDENCE,
}
_SOURCE_VERIFIED_STATUSES = {VerificationStatus.VERIFIED, VerificationStatus.PARTIAL}


def is_source_verified(item: EvidenceItem) -> bool:
    """判定一条证据是否为源码/测试验证过的实现事实。"""
    if (item.metadata or {}).get("source_verified") is True:
        return True
    return (
        item.evidence_type in _SOURCE_EVIDENCE_TYPES
        and item.verification_status in _SOURCE_VERIFIED_STATUSES
    )


# 与读者决策直接相关的信号（命中加分）
_DECISION_SIGNALS: tuple[tuple[re.Pattern[str], float], ...] = (
    (re.compile(r"\b(?:install|download|brew|curl|npm|pnpm|pip|docker|winget|scoop)\b", re.I), 6.0),
    (re.compile(r"下载|安装|上手|快速开始|快速体验|getting started|quick ?start", re.I), 6.0),
    (re.compile(r"\b(?:marketplace|registry|distribution|channel)\b|获取渠道|分发渠道|扩展市场|插件市场|应用商店", re.I), 6.0),
    (
        re.compile(
            r"left out|not supported|out of scope|unsupported|known limitation|limitation|caveat|"
            r"按设计|不做|不包含|不支持|排除|限制|已知问题|暂停|paused",
            re.I,
        ),
        5.5,
    ),
    (
        re.compile(
            r"benchmark|基准|性能对比|启动时间|启动速度|内存占用|延迟|\bms\b|\bMB\b|\bGB\b|\bslower\b|\bfaster\b",
            re.I,
        ),
        5.0,
    ),
    (
        re.compile(r"coverage|覆盖率|verified|gaps|parts?\b.*\b(?:match|done)\b|items? done", re.I),
        4.5,
    ),
    (
        re.compile(
            r"\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?\s*%|\$\s?\d|\d+\s*(?:个|款|次|条|种|万|k\b|downloads?)",
            re.I,
        ),
        4.0,
    ),
    (re.compile(r"macOS|Windows|Linux|ARM64|x64|Apple Silicon|平台支持", re.I), 1.8),
    (re.compile(r"license|apache|MIT|开源协议|免费|sponsor|赞助|定价", re.I), 1.5),
    (re.compile(r"release notes|releases/latest|changelog|发布说明|更新日志", re.I), 4.0),
    (re.compile(r"\bdownloads?\b|下载量|下载次数", re.I), 3.5),
)

# 仓库杂活/实现细节（按文件路径扣分，避免把构建脚本当核心素材）
_LOW_VALUE_PATH_SIGNALS: tuple[tuple[re.Pattern[str], float], ...] = (
    (re.compile(r"(^|/)(?:\.github|\.agents|\.gitlab|\.vscode)/", re.I), -7.0),
    (
        re.compile(
            r"(?:^|/)build\.[a-z]+$|packag(?:e|ing)[_-]|embed[_-]|app[_-]?icon|"
            r"info\.plist|\.icns\b|\.ico\b|banner|readme[_-]editor",
            re.I,
        ),
        -8.0,
    ),
    (re.compile(r"\.patch$|\.diff$|labeler|issue_template|pull_request_template|code_of_conduct", re.I), -6.0),
    (re.compile(r"(?:^|/)(?:port|ports|vendor|generated)/", re.I), -5.0),
    (re.compile(r"skills?/|workflows?/|profiles?/|prompts?/|/agents/", re.I), -6.0),
    (re.compile(r"licen[cs]e|notice\.txt|thirdparty", re.I), -4.0),
    (re.compile(r"agents\.md|claude\.md|copilot-instructions|\.cursorrules|release_template", re.I), -9.0),
    (re.compile(r"(?:^|/)tests?/|\.test\.|\.spec\.|_test\.|fixture|snapshot|mock", re.I), -3.5),
)

# README 章节/主题类低价值信号（用于 official_claim 文本）
_LOW_VALUE_TEXT_SIGNALS: tuple[re.Pattern[str], ...] = (
    re.compile(r"localize|i18n|语言包生成|翻译资源", re.I),
    re.compile(r"图标渲染|资源嵌入|code ?sign|签名|打包脚本|构建脚本|构建流程|编译期", re.I),
    re.compile(r"贡献指南|contributing|行为准则|code of conduct|安全策略|security\.md", re.I),
    re.compile(r"赞助商|sponsor|二维码|交流群|关注公众号", re.I),
    # 安装流程里的细碎步骤：知道「能装」就够了，不需要把每一步写进文章
    re.compile(
        r"in the download directory|run the matching command|verify a .* download|"
        r"shows download progress|sha-?256|\.deb\b|\.rpm\b|portable zip",
        re.I,
    ),
)

_HIGH_VALUE_TAGS = {
    "positioning": 8.0,
    "metrics": 4.0,
    "install": 5.0,
    "download": 5.0,
    "quickstart": 5.0,
    "getting_started": 5.0,
    "usage": 4.0,
    "benchmark": 5.0,
    "performance": 4.0,
    "limitation": 5.0,
    "limitations": 5.0,
    "coverage": 4.0,
    "comparison": 3.5,
    "feature": 3.0,
    "highlight": 3.5,
    "marketplace": 5.0,
    "gallery": 4.0,
}


def evidence_relevance(item: EvidenceItem) -> float:
    """确定性计算一条证据对「读者决策」的相关度，分数越高越该先被看到。"""
    score = 0.0
    evidence_type = item.evidence_type
    if evidence_type == EvidenceType.OFFICIAL_CLAIM:
        score += 1.5
    elif evidence_type == EvidenceType.BENCHMARK_EVIDENCE:
        score += 4.0
    elif evidence_type == EvidenceType.USER_OBSERVATION:
        score += 5.0
    elif evidence_type == EvidenceType.EXTERNAL_EVIDENCE:
        score += 1.0

    tags = {str(tag).lower() for tag in (item.tags or ())}
    for tag, bonus in _HIGH_VALUE_TAGS.items():
        if tag in tags:
            score += bonus
    metadata = item.metadata or {}
    if metadata.get("image_alt"):
        # README 图片 alt 里的指标（成本、覆盖率、翻译进度）是天然的决策数字
        score += 3.0
    if metadata.get("has_metrics"):
        score += 1.5

    text = f"{item.claim}\n{item.content}"[:4000]
    text_score = 0.0
    for pattern, weight in _DECISION_SIGNALS:
        if pattern.search(text):
            text_score += weight
    if evidence_type in (
        EvidenceType.SOURCE_IMPLEMENTATION,
        EvidenceType.TEST_EVIDENCE,
        EvidenceType.BENCHMARK_EVIDENCE,
    ):
        # 源码/测试文件里出现 "download" 之类的词不等于它是决策事实，权重压低
        score += text_score * 0.3
        haystack = f"{item.file_path} {item.symbol}"
        for pattern, weight in _LOW_VALUE_PATH_SIGNALS:
            if pattern.search(haystack):
                score += weight
        if not item.file_path:
            score -= 2.0
    else:
        score += text_score
        if evidence_type == EvidenceType.OFFICIAL_CLAIM:
            for pattern in _LOW_VALUE_TEXT_SIGNALS:
                if pattern.search(item.claim) or pattern.search(item.content[:600]):
                    score -= 3.0
    return round(score, 3)


def rank_evidence_items(items: list[EvidenceItem], *, limit: int | None = None) -> list[EvidenceItem]:
    """按相关度降序返回证据；同分保持原始顺序，保证确定性。"""
    ordered = sorted(
        enumerate(items),
        key=lambda pair: (-evidence_relevance(pair[1]), pair[0]),
    )
    ranked = [item for _, item in ordered]
    return ranked[:limit] if limit is not None else ranked


def rank_store(
    store: EvidenceStore,
    *,
    limit: int | None = None,
    official_share: float = 0.75,
    min_source_verified: int = 0,
) -> list[EvidenceItem]:
    """按相关度取证据；限制官方声明占比，并保证至少 min_source_verified 条源码验证证据在场。"""
    ranked = rank_evidence_items(list(store.items))
    if limit is None or limit >= len(ranked):
        return ranked[:limit] if limit is not None else ranked
    useful_source = sum(
        1
        for item in ranked
        if item.evidence_type != EvidenceType.OFFICIAL_CLAIM and evidence_relevance(item) > 0.5
    )
    min_source = min(int(round(limit * (1 - official_share))), useful_source)
    max_official = max(1, limit - min_source)
    picked: list[EvidenceItem] = []
    deferred: list[EvidenceItem] = []
    official_count = 0
    if min_source_verified > 0:
        # 先在排序后的序列中预留高位源码验证证据，避免 top-N 摘要全是 README 自述
        for item in ranked:
            if len(picked) >= min(min_source_verified, limit):
                break
            if is_source_verified(item):
                picked.append(item)
    picked_ids = {item.evidence_id for item in picked}
    for item in ranked:
        if len(picked) >= limit:
            break
        if item.evidence_id in picked_ids:
            continue
        if item.evidence_type == EvidenceType.OFFICIAL_CLAIM:
            if official_count >= max_official:
                deferred.append(item)
                continue
            official_count += 1
        picked.append(item)
    if len(picked) < limit:
        picked.extend(deferred[: limit - len(picked)])
    chosen = {item.evidence_id for item in picked}
    return [item for item in ranked if item.evidence_id in chosen][:limit]


def key_decision_facts(
    store: EvidenceStore,
    *,
    limit: int = 8,
    min_score: float = 6.0,
) -> list[EvidenceItem]:
    """全篇最值得写进文章的决策事实（高分且带数字/限制/渠道/安装等信号）。"""
    picked: list[EvidenceItem] = []
    for item in rank_store(store):
        if len(picked) >= limit:
            break
        if evidence_relevance(item) < min_score:
            continue
        if item.evidence_type in (EvidenceType.INFERENCE, EvidenceType.UNKNOWN):
            continue
        picked.append(item)
    return picked
