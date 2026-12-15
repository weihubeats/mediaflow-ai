"""文章质量评估引擎（Prompt 02）。

模块划分：
- report.py：十个评估维度定义、问题/评分结构、免责声明；
- deterministic.py：确定性检查（空章节/重复段落/占位符/坏 Markdown/空链接/
  无来源数值/字数漂移/重复标题/机械章节等）与基础评分；
- ai_review.py：AI 审阅（逐字摘录校验、维度反馈合并与二次评分）；
- service.py：评估/选择性修订/接受/拒绝/重新评估编排（全程短事务）。

评分明确声明：由确定性检查 + 模型辅助判断组成，不代表任何 AI 检测工具结果。
"""

from mediaflow.quality.report import (  # noqa: F401
    DIMENSION_KEYS,
    DIMENSION_LABELS,
    DIMENSIONS,
    DISCLAIMER,
    SEVERITIES,
    SEVERITY_DEDUCTION,
    build_issue,
    grade_for_score,
)
