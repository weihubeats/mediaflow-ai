"""确定性时效核验：比对指令中的静态描述与实时抓取到的来源内容。

只做保守提示，不修改用户素材、不自动替换事实。典型场景：
指令围绕某来源链接写旧版本号或旧命名条款，而实时页面已升级为新版本或新表述。
"""

from __future__ import annotations

import re

_VERSION_RE = re.compile(r"\b\d+\.\d+(?:\.\d+)?\b")
_NAMED_STANCE_RE = re.compile(r"\bNo\s+[A-Z][A-Za-z0-9_-]+")


def detect_freshness_conflicts(
    url: str,
    context_hint: str,
    fetched_title: str,
    fetched_content: str,
) -> list[str]:
    """返回时效冲突提示列表；无冲突返回空列表。"""
    body = f"{fetched_title}\n{fetched_content or ''}"
    if not body.strip() or not (context_hint or "").strip():
        return []

    warnings: list[str] = []
    hint_versions = set(_VERSION_RE.findall(context_hint))
    body_versions = set(_VERSION_RE.findall(body))
    stale_versions = sorted(hint_versions - body_versions, key=lambda x: [int(p) for p in x.split(".")])
    if stale_versions and body_versions:
        latest = sorted(body_versions, key=lambda x: [int(p) for p in x.split(".")])[-1]
        warnings.append(
            f"时效核验：指令围绕 {url} 提到的版本 {', '.join(stale_versions)} "
            f"未出现在实时页面中，当前页面可见版本包括 {latest}，请以实时抓取内容为准"
        )

    hint_stances = set(_NAMED_STANCE_RE.findall(context_hint))
    body_stances = set(_NAMED_STANCE_RE.findall(body))
    stale_stances = sorted(hint_stances - body_stances)
    if stale_stances and body_stances:
        warnings.append(
            f"时效核验：指令描述提到 {', '.join(stale_stances)}，"
            f"实时页面表述为 {', '.join(sorted(body_stances))}，请核对是否已发生定位或条款演进"
        )
    return warnings
