"""DeAIRewriter（第三节）：检测与修订分离的「修订」半边。

- 按强度（light/standard/deep）基于问题清单改写；
- 硬性保护：事实快照（数字/代码/链接/版本号…）+ 结构（标题层级/章节顺序）；
- 修订后先过事实比对与结构守卫，失败则不出稿（第四节：不自动覆盖原始文章）；
- 支持分段接受：Diff 由 snapshot.line_diff 生成，apply 时可只接受部分分段。
"""

from __future__ import annotations

from dataclasses import dataclass

from mediaflow.ai.base import GenerateRequest
from mediaflow.core.errors import ValidationError
from mediaflow.deai.analyzer import DeAIIssue
from mediaflow.deai.snapshot import (
    FactGuardError,
    FactSnapshot,
    compare_snapshots,
    extract_snapshot,
    line_diff,
)
from mediaflow.models.deai import (
    INTENSITIES,
    INTENSITY_DEEP,
    INTENSITY_LIGHT,
    INTENSITY_STANDARD,
)

# 各强度允许处理的类别（第五节：用户可选轻度/标准/深度）
_INTENSITY_CATEGORIES: dict[str, set[str] | None] = {
    INTENSITY_LIGHT: {"WORDING"},
    INTENSITY_STANDARD: None,  # 全部类别
    INTENSITY_DEEP: None,
}

MAX_ARTICLE_CHARS = 40000


@dataclass(frozen=True)
class RewriteOutcome:
    content: str
    diff: list[dict]
    fact_check: dict
    rule_hits_after: int


class DeAIRewriter:
    def __init__(self, provider, prompts, *, model: str = "", provider_name: str = ""):
        self._provider = provider
        self._prompts = prompts
        self._model = model
        self._provider_name = provider_name

    async def rewrite(
        self,
        article_id: str,
        content: str,
        issues: list[DeAIIssue],
        intensity: str,
        snapshot: FactSnapshot,
        *,
        style_rules: str = "",
    ) -> RewriteOutcome:
        """执行修订并过保护检查；失败抛 FactGuardError（含比对详情）。"""
        if intensity not in INTENSITIES:
            raise ValidationError(f"未知强度: {intensity}")
        if not content.strip():
            raise ValidationError("文章内容为空")
        content = content[:MAX_ARTICLE_CHARS]

        categories = _INTENSITY_CATEGORIES.get(intensity)
        scoped_issues = [
            issue
            for issue in issues
            if categories is None or issue.category in categories
        ]

        prompt, version = await self._prompts.render(
            "deai_rewrite",
            {
                "article": content,
                "issues": [
                    {
                        "category": issue.category,
                        "severity": issue.severity,
                        "excerpt": issue.excerpt,
                        "message": issue.message,
                        "suggestion": issue.suggestion,
                    }
                    for issue in scoped_issues[:40]
                ],
                "intensity": intensity,
                "intensity_instructions": self._intensity_instructions(intensity),
                "protected": {
                    "numbers": snapshot.numbers[:30],
                    "versions": snapshot.versions[:15],
                    "dates": snapshot.dates[:10],
                    "commands": snapshot.commands[:10],
                    "code_block_count": len(snapshot.code_blocks),
                    "inline_code": snapshot.inline_code[:25],
                    "url_count": len(snapshot.urls),
                },
                "style_rules": style_rules,
            },
        )

        result = await self._provider.generate(
            GenerateRequest(prompt=prompt, max_tokens=8000, temperature=0.4)
        )
        rewritten = (result.text or "").strip()

        # 输出不可用（空 / 明显截断 / 没有正文结构）→ 保底失败而非静默覆盖
        if not rewritten or len(rewritten) < len(content) * 0.4:
            raise ValidationError(
                f"修订输出异常（{len(rewritten)} 字符 vs 原文 {len(content)}），已保留原文"
            )

        # ---- 事实保护（第四节，强制） ----
        after_snapshot = extract_snapshot(rewritten)
        passed, failures, warnings = compare_snapshots(snapshot, after_snapshot)
        fact_check = {
            "passed": passed,
            "failures": failures,
            "warnings": warnings,
            "model": self._model,
            "provider": self._provider_name,
            "template_version": version,
        }
        if not passed:
            raise FactGuardError(fact_check, rewritten)

        diff = line_diff(content, rewritten)
        from mediaflow.deai.analyzer import rule_scan

        rule_hits_after = len(rule_scan(rewritten))
        return RewriteOutcome(
            content=rewritten,
            diff=diff,
            fact_check=fact_check,
            rule_hits_after=rule_hits_after,
        )

    def rewrite_empty(self) -> None:  # 占位防误用
        raise NotImplementedError

    @staticmethod
    def _intensity_instructions(intensity: str) -> str:
        if intensity == INTENSITY_LIGHT:
            return (
                "轻度模式：只处理 WORDING 类问题（机械连接词、空洞词语），"
                "句式、结构、语气一律不动。改动尽量少，能删一个词解决的不要重写整句。"
            )
        if intensity == INTENSITY_STANDARD:
            return (
                "标准模式：处理词语、句式、语气、结尾类问题；"
                "段落与章节结构保持原样。"
            )
        return (
            "深度自然化：在标准模式之上，可调整段落节奏（长短差、一句话成段）、"
            "合并过密的小节、打破机械排比；但标题层级与章节顺序必须保持，"
            "且删改的每处都要有 Issue 清单依据，没有问题的句子不要为了改而改。"
        )


def apply_segments(diff: list[dict], accepted_indexes: list[int]) -> str:
    """按用户接受的分段重建文章（第七节：接受全部/接受单段/拒绝）。

    equal 段始终保留；修改段被接受用 after，未接受保留 before。
    """
    result: list[str] = []
    for index, segment in enumerate(diff):
        if segment["op"] == "equal" or index not in set(accepted_indexes):
            result.extend(segment["before"])
        else:
            result.extend(segment["after"])
    return "\n".join(result)
