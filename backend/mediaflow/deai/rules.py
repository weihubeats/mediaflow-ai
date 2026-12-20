"""DeAIRule 规则体系（第二节）：七类检测线索，可在线启停与扩展。

设计原则（第一节）：规则只是**检测线索**，不能机械地全部删除——每条规则
只负责「发现问题 + 给建议」，是否修改由 Rewriter 结合上下文判断。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

# 规则分类
CAT_WORDING = "WORDING"        # 词语和表达
CAT_SENTENCE = "SENTENCE"      # 句式
CAT_STRUCTURE = "STRUCTURE"    # 文章结构
CAT_TONE = "TONE"              # 语气
CAT_CONTENT = "CONTENT"        # 内容信息密度
CAT_FORMATTING = "FORMATTING"  # 排版
CAT_CLOSING = "CLOSING"        # 结尾

CATEGORIES = (
    CAT_WORDING, CAT_SENTENCE, CAT_STRUCTURE, CAT_TONE,
    CAT_CONTENT, CAT_FORMATTING, CAT_CLOSING,
)

# 严重程度：1 提示 / 2 建议 / 3 强烈建议修改
SEV_HINT = 1
SEV_SUGGEST = 2
SEV_STRONG = 3


@dataclass(frozen=True)
class DeAIRule:
    key: str
    category: str
    severity: int
    message: str          # 问题说明
    suggestion: str       # 修改建议
    # 检测方式（二选一）：正则 pattern（全文多命中）或结构检查器 key
    pattern: str | None = None
    checker: str | None = None
    max_hits_per_scan: int = 20

    def to_dict(self) -> dict:
        return asdict(self)


def _alt_words(words: list[str]) -> str:
    return "|".join(re.escape(w) for w in words)


@dataclass(frozen=True)
class RuleCatalog:
    rules: tuple[DeAIRule, ...] = field(default_factory=lambda: DEFAULT_RULES)

    def by_key(self) -> dict[str, DeAIRule]:
        return {rule.key: rule for rule in self.rules}


# ---- 默认规则目录（第二节清单的可执行化） ----

DEFAULT_RULES: tuple[DeAIRule, ...] = (
    # ---- WORDING 词语和表达 ----
    DeAIRule(
        key="mechanical_connectives", category=CAT_WORDING, severity=SEV_SUGGEST,
        message="机械连接词（首先/其次/最后/综上所述/总而言之/与此同时等）",
        suggestion="删除或换成口语里真的会说的过渡（不过/说白了/再看一个）",
        pattern=_alt_words(["首先", "其次", "再者", "最后", "综上所述", "总而言之", "与此同时", "不仅如此", "不言而喻"]),
    ),
    DeAIRule(
        key="empty_grandstanding", category=CAT_WORDING, severity=SEV_STRONG,
        message="空洞拔高词（赋能/引领变革/颠覆式创新/开启全新篇章/具有重要意义）",
        suggestion="换成具体事实，或直接删除",
        pattern=_alt_words(["赋能", "引领变革", "颠覆式创新", "开启全新篇章", "具有重要意义", "新篇章", "革命性", "里程碑式"]),
    ),
    DeAIRule(
        key="notice_phrases", category=CAT_WORDING, severity=SEV_SUGGEST,
        message="填充式提示语（值得注意的是/不难发现/由此可见）",
        suggestion="直接删掉，让论据自己说话",
        pattern=_alt_words(["值得注意的是", "不难发现", "由此可见", "值得一提的是", "毋庸置疑"]),
    ),
    DeAIRule(
        key="era_opener", category=CAT_WORDING, severity=SEV_STRONG,
        message="空洞时代开场（在当今快速发展的时代等）",
        suggestion="直接删掉，用具体场景或问题开场",
        pattern=_alt_words(["在当今快速发展的时代", "在当今这个时代", "随着.*的快速发展", "在数字化时代"]),
    ),
    DeAIRule(
        key="hollow_adjectives", category=CAT_WORDING, severity=SEV_HINT,
        message="空洞形容词堆叠（强大的/全面的/深入的/无缝的/卓越的）",
        suggestion="一组只留真正有信息量的那一个",
        pattern=_alt_words(["强大的", "全面的", "深入的", "无缝的", "卓越的", "完善的"]),
    ),
    DeAIRule(
        key="hollow_attribution", category=CAT_WORDING, severity=SEV_STRONG,
        message="空洞归因（专家认为/有研究表明/业内人士指出）",
        suggestion="给出真实来源，给不出就删",
        pattern=_alt_words(["专家认为", "有研究表明", "业内人士指出", "有关专家"]),
    ),
    DeAIRule(
        key="engagement_bait", category=CAT_WORDING, severity=SEV_SUGGEST,
        message="互动引导语（让我们一起来看看）",
        suggestion="删除，直接进入内容",
        pattern=_alt_words(["让我们一起来看看", "让我们一探究竟", "废话不多说"]),
    ),
    # ---- SENTENCE 句式 ----
    DeAIRule(
        key="not_only_but_also", category=CAT_SENTENCE, severity=SEV_HINT,
        message="「不仅是 X，更是 Y」对仗句式",
        suggestion="一篇文章最多出现一次",
        pattern=_alt_words(["不仅是[^。]{1,20}更是", "不是[^。]{1,15}而是"]),
    ),
    DeAIRule(
        key="parallel_triple", category=CAT_SENTENCE, severity=SEV_SUGGEST,
        message="排比三连（三组结构相同的句子连排）",
        suggestion="拆掉，最多保留一组",
        checker="parallel_triple",
    ),
    DeAIRule(
        key="question_hooks", category=CAT_SENTENCE, severity=SEV_HINT,
        message="疑问句钩子（你有没有想过…/什么是 X？）",
        suggestion="全文最多一个",
        pattern=_alt_words(["你有没有想过", "什么是[^？?]{1,15}[？?]", "你是否想过"]),
    ),
    DeAIRule(
        key="uniform_paragraph_openings", category=CAT_SENTENCE, severity=SEV_SUGGEST,
        message="每段都采用相同句式开头（句式重复）",
        suggestion="刻意制造长短差与开头变化",
        checker="uniform_paragraph_openings",
    ),
    DeAIRule(
        key="template_expression_reuse", category=CAT_SENTENCE, severity=SEV_SUGGEST,
        message="模板化句式框架重复（同一篇反复使用或近期多篇复用）",
        suggestion="单次使用没问题；重复出现时改成更直接的说法，保留作者原有判断",
        checker="template_expression_reuse",
    ),
    DeAIRule(
        key="repeated_sentence_patterns", category=CAT_SENTENCE, severity=SEV_SUGGEST,
        message="同一篇文章内部重复使用相同句首/句尾/句式骨架",
        suggestion="保留一句最合适的，其余换句式；不要用关键词黑名单机械替换",
        checker="repeated_sentence_patterns",
    ),
    # ---- STRUCTURE 文章结构 ----
    DeAIRule(
        key="dense_headings", category=CAT_STRUCTURE, severity=SEV_HINT,
        message="过度密集的小标题（过度结构化）",
        suggestion="相邻小节可合并叙述",
        checker="dense_headings",
    ),
    DeAIRule(
        key="uniform_section_closing", category=CAT_STRUCTURE, severity=SEV_SUGGEST,
        message="每个章节都以总结段结束（过度结构化）",
        suggestion="去掉例行总结，只在全文结尾收束一次",
        checker="uniform_section_closing",
    ),
    DeAIRule(
        key="formulaic_headings", category=CAT_STRUCTURE, severity=SEV_HINT,
        message="对仗过整的小标题（每个标题字数一样、结构相同）",
        suggestion="改成口语化的自然说法",
        checker="formulaic_headings",
    ),
    DeAIRule(
        key="cross_article_voice_reuse", category=CAT_STRUCTURE, severity=SEV_HINT,
        message="近期文章开头/过渡句/结尾过度复用同一套表达",
        suggestion="换一种切入或收束方式；历史文章只作参考，禁止照抄原句",
        checker="cross_article_voice_reuse",
    ),
    # ---- TONE 语气 ----
    DeAIRule(
        key="excessive_exclamation", category=CAT_TONE, severity=SEV_SUGGEST,
        message="过多的感叹号",
        suggestion="全文感叹号最多保留 1-2 处",
        checker="excessive_exclamation",
    ),
    DeAIRule(
        key="ai_boilerplate_close", category=CAT_TONE, severity=SEV_HINT,
        message="万能总结（未来可期/让我们拭目以待/时间会证明一切）",
        suggestion="用具体的收尾动作或判断替代",
        pattern=_alt_words(["未来可期", "让我们拭目以待", "时间会证明一切", "让我们共同期待"]),
    ),
    DeAIRule(
        key="slang_exaggeration", category=CAT_TONE, severity=SEV_SUGGEST,
        message="无意义网络热词或夸张表达",
        suggestion="换成具体事实或克制判断，保留技术表达能力，不要为口语化加网络词",
        checker="slang_exaggeration",
    ),
    # ---- CONTENT 内容信息密度 ----
    DeAIRule(
        key="hollow_ending", category=CAT_CONTENT, severity=SEV_SUGGEST,
        message="没有信息价值的结尾（空洞收束段）",
        suggestion="用具体建议、判断或下一步动作收尾",
        checker="hollow_ending",
    ),
    DeAIRule(
        key="transition_with_substance", category=CAT_CONTENT, severity=SEV_HINT,
        message="不自然的转折（承上启下句只有套话没有信息）",
        suggestion="过渡句必须携带下一章的具体信息",
        checker="transition_with_substance",
    ),
    # ---- FORMATTING 排版 ----
    DeAIRule(
        key="bold_overuse", category=CAT_FORMATTING, severity=SEV_SUGGEST,
        message="过度强调（加粗滥用）",
        suggestion="全文加粗最多保留两处关键结论",
        checker="bold_overuse",
    ),
    DeAIRule(
        key="pointless_emoji", category=CAT_FORMATTING, severity=SEV_HINT,
        message="无意义的 emoji 装饰",
        suggestion="删除装饰性 emoji（代码/数据说明里的除外）",
        checker="pointless_emoji",
    ),
    # ---- CLOSING 结尾 ----
    DeAIRule(
        key="hollow_interactive_ending", category=CAT_CLOSING, severity=SEV_SUGGEST,
        message="空洞互动式结尾（你怎么看？欢迎评论区聊聊）",
        suggestion="删除，或换成有信息量的收尾",
        pattern=_alt_words(["你怎么看", "欢迎评论区", "欢迎在评论区", "留下你的看法", "点赞.*收藏.*关注", "关注.*点赞"]),
    ),
    DeAIRule(
        key="hypothesis_ending", category=CAT_CLOSING, severity=SEV_HINT,
        message="假设式/反问收尾（如果…会怎样？）",
        suggestion="删掉，用具体建议或判断收尾",
        pattern=_alt_words(["如果[^。？?]{1,25}会怎样[？?]?", "你是否也会"]),
    ),
)

DEFAULT_CATALOG = RuleCatalog()
