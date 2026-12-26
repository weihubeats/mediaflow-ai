"""升级版 Editorial Engine：Claim Attribution、来源限定策略、重复观点检测、表达评价与段落修订。

设计目标：
- 证据归属（Claim Attribution）与正文表达分离：结构化 Claim 记录证据类型、核验状态、
  必需要限定与归属作用域，正文只按段落/来源上下文自然表达；
- 来源限定分层：段落首次交代来源、连续同源可沿用上下文、来源切换重新说明、
  官方数据表格前统一归属、争议局限集中说明；
- 重复观点检测：跨章节同一观点/结论、重复 caveat、开头结尾重复、换词复述；
- 微信公众号项目推荐表达评价：场景、观点、读者收益、实操步骤、可读性、
  过度保守、研究报告术语、个人表达；不以 Emoji/口语词数量判定公众号感；
- 段落级编辑：支持改写/合并/拆分/章节重排/标题/开头结尾修改，每次修改记录前后 Diff，
  事实保护只约束事实信号，局部失败不会回退整篇文章。
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from mediaflow.evidence.models import (
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
)
from mediaflow.generation.fact_ledger import join_blocks, split_blocks
from mediaflow.generation.paragraph_patch import (
    apply_paragraph_patch,
    changed_paragraph_ids,
    validate_patch_structure,
)
from mediaflow.generation.schemas import (
    ClaimAttributionRecord,
    ClaimAttributionReport,
    DuplicateViewpointFinding,
    DuplicateViewpointReport,
    ExpressionDimension,
    ExpressionStyleEvaluation,
    RevisionDiff,
)

# ---- Claim Attribution 常量 ----

ATTRIBUTION_OFFICIAL = "official_statement"
ATTRIBUTION_SOURCE_VERIFIED = "source_verified"
ATTRIBUTION_THIRD_PARTY = "third_party_verified"
ATTRIBUTION_USER_EXPERIENCE = "user_experience"
ATTRIBUTION_INFERENCE = "inference"
ATTRIBUTION_UNKNOWN = "unknown"

ATTRIBUTION_LABELS: dict[str, str] = {
    ATTRIBUTION_OFFICIAL: "官方声明",
    ATTRIBUTION_SOURCE_VERIFIED: "源码验证",
    ATTRIBUTION_THIRD_PARTY: "第三方验证",
    ATTRIBUTION_USER_EXPERIENCE: "用户体验",
    ATTRIBUTION_INFERENCE: "推断",
    ATTRIBUTION_UNKNOWN: "未知",
}

SOURCE_QUALIFICATION_POLICY = """来源限定分层策略（禁止每句话机械添加来源限定）：
1. 段落首次出现某个来源时，用自然措辞交代一次来源（项目 README 介绍 / 项目文档介绍 /
   项目 README 给出的数据 / 源码显示 / 据第三方来源 / 根据实际体验）；
2. 连续引用同一来源时，后续句子沿用上下文，不再重复“项目方声称 / 据项目方称 / 未独立验证”；
3. 更换来源时重新说明，例如从项目方声明切换到源码或第三方来源；
4. 官方数据表格前统一说明数据归属，不在每一行重复免责声明；
5. 事实存在争议或口径限制时，在局限处单独说明一次；同一个 caveat 不在多个章节反复出现。
官方声明不得写成独立实测；源码验证只描述采样文件/模块确实存在的实现，不能从一个文件推断整个项目能力；
第三方验证标注第三方来源；用户体验只能在真实体验素材存在时使用。"""


# ---- 文本工具 ----

_OFFICIAL_MARK_RE = re.compile(
    r"(?:项目方|官方|项目文档|项目\s*README|README|Release|发布说明)"
    r"(?:声称|宣称|称|表示|介绍|自述|公布|提供|给出|显示|指出|标注|说明)",
    re.IGNORECASE,
)
_OFFICIAL_ATTRIBUTION_RE = re.compile(
    r"(项目方|官方|项目\s*README|README|项目文档|发布说明|公开资料|公开 Benchmark|Benchmark\s*公布)",
    re.IGNORECASE,
)
_OFFICIAL_SOURCE_CONTEXT_RE = re.compile(
    r"(项目方|官方|项目\s*README|README|项目文档|发布说明|公开资料|公开 Benchmark|"
    r"Benchmark\s*公布|尚未经过独立实测|尚未独立实测|未经独立实测|未经独立验证|"
    r"未独立验证|尚未验证)",
    re.IGNORECASE,
)
_MECHANICAL_OFFICIAL_RE = re.compile(
    r"(?P<prefix>根据|据)?\s*"
    r"(?P<subject>项目方|官方|项目文档|项目\s*README|README|项目方文档|发布说明)"
    r"\s*(?P<verb>声称|宣称|称|表示|介绍|自述)"
    r"(?P<sep>[，,：:\s]*)",
    re.IGNORECASE,
)
_SOURCE_VERIFIED_MARK_RE = re.compile(
    r"(源码|代码实现|实现中|源码实现|采样源码|测试结果|基准测试|测试显示|基准显示|仓库源码)"
)
_THIRD_PARTY_MARK_RE = re.compile(
    r"(第三方|外部评测|独立评测|独立媒体|第三方来源|第三方测试|社区评测)"
)
_USER_EXPERIENCE_MARK_RE = re.compile(r"(实际体验|亲身体验|我试用|我实际使用|体验下来|用下来)")
_CAVEAT_RE = re.compile(
    r"(尚未|还没有|没有经过|未经|未经过|未独立|未验证|待验证|未做|无法验证|口径|局限|限制|风险|"
    r"需注意|需要注意|仅在|仅支持|不保证|不能保证|预览|尚未稳定|有待|仅供参考|"
    r"可能存在偏差|需自行|需要自行|建议先在独立环境|待观察|不构成|适用边界)"
)
_CONCLUSION_RE = re.compile(
    r"(结论|总体|总的来看|一句话|判断|值得|推荐|建议|不建议|不适合|"
    r"值不值得|最终|我会|我认为|优先考虑)"
)
_SCENE_RE = re.compile(
    r"(每天|每次|当你|你有没有|你是否|场景|打开项目|等待|卡住|卡顿|启动慢|耗时|"
    r"繁琐|加班|工作流里|日常|痛点|实际使用)"
)
_OPINION_RE = re.compile(
    r"(我认为|我觉得|我的判断|我更|我会|笔者|个人观点|明确推荐|明确结论|"
    r"结论是|值得试|不值得|建议优先|推荐尝试|不推荐)"
)
_BENEFIT_RE = re.compile(
    r"(帮助|帮你|让读者|让你|读完|能判断|可以判断|快速|省时间|节省|降低|提升|"
    r"上手|收益|价值|判断是否|知道如何|少走弯路)"
)
_ACTION_RE = re.compile(
    r"(```|`[^`]+`|步骤|第一步|第二步|安装|运行|启动|配置|命令|执行|打开|"
    r"brew\s+install|npm\s+install|pnpm|pip\s+install|git\s+clone|https?://)"
)
_OVER_CONSERVATIVE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("项目方声称/据项目方称", re.compile(r"(项目方|官方)(?:声称|宣称|据称)|据(项目方|官方)称")),
    ("未独立验证", re.compile(r"(尚未|未经|未经过|未独立|未做).{0,8}(独立验证|独立实测|实测|验证)")),
    ("待验证/无法确认", re.compile(r"(待验证|无法确认|无法证明|不能证明|尚不明确|有待验证)")),
    ("口径需说明", re.compile(r"(口径需说明|口径需要说明|口径差异|统计口径|口径问题)")),
    ("仅供参考/不构成建议", re.compile(r"(仅供参考|不构成.{0,4}建议|以实际为准|具体情况为准)")),
    ("仅基于有限材料", re.compile(r"(仅基于.{0,10}(材料|证据)|证据有限|材料有限|不保证完整)")),
    ("需自行验证", re.compile(r"(需自行验证|需要自行验证|建议自行验证|请自行核实)")),
)
_RESEARCH_REPORT_TERMS: tuple[str, ...] = (
    "证据链",
    "口径审查",
    "口径差异",
    "证据覆盖",
    "证据不足",
    "证据等级",
    "证据边界",
    "可验证性",
    "研究范围",
    "样本覆盖",
    "样本偏差",
    "方法论",
    "评估框架",
    "评估维度",
    "置信度",
    "局限性分析",
    "不确定性",
    "事实核查",
    "审稿意见",
    "修改建议",
    "质检报告",
    "核查报告",
    "可追溯",
    "验证方案",
    "边界条件",
    "口径需说明",
)
_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F000-\U0001F0FF]"
)
_COLLOQUIAL_MARKERS = (
    "啥",
    "咋",
    "贼",
    "超级",
    "特别特别",
    "哈哈",
    "嗯",
    "啊",
    "啦",
    "哟",
    "真香",
)
_STOP_WORDS = {
    "一个",
    "这个",
    "那个",
    "我们",
    "你们",
    "他们",
    "以及",
    "或者",
    "因为",
    "所以",
    "但是",
    "如果",
    "可以",
    "需要",
    "进行",
    "通过",
    "对于",
    "关于",
    "其中",
    "使用",
    "支持",
    "提供",
    "实现",
    "项目",
    "文章",
    "读者",
    "内容",
    "就是",
    "不是",
    "没有",
    "这些",
    "那些",
    "一种",
    "更加",
    "能够",
    "可能",
    "应该",
    "已经",
}
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*"
    r"(%|％|倍|毫秒|秒|ms\b|s\b|MB\b|GB\b|KB\b|万|亿|个文件|行|种语言|种)?",
    re.IGNORECASE,
)


def _clip(text: str, limit: int = 180) -> str:
    clean = re.sub(r"\s+", " ", text or "").strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


_SIMILARITY_SYNONYMS: tuple[tuple[str, str], ...] = (
    ("这款工具", "工具"),
    ("这个工具", "工具"),
    ("这个项目", "工具"),
    ("该项目", "工具"),
    ("显著提升", "提升"),
    ("明显提高", "提升"),
    ("明显提升", "提升"),
    ("大幅提升", "提升"),
    ("提高", "提升"),
    ("增强", "提升"),
    ("降低", "减少"),
    ("减少重复劳动", "减少重复工作"),
    ("重复劳动", "重复工作"),
    ("更适合", "适合"),
    ("希望", "想"),
    ("原有", "现有"),
    ("原来", "现有"),
    ("工作流程", "工作流"),
    ("只需要", "仅需"),
    ("只要", "仅需"),
    ("速度超过", "更快"),
    ("速度快于", "更快"),
    ("总体来看", "结论"),
    ("总的来说", "结论"),
    ("一句话", "结论"),
    ("值得试用", "值得尝试"),
    ("值得试", "值得尝试"),
    ("目前还是", "仍"),
    ("仍然", "仍"),
    ("还是", "仍"),
    ("尚不", "仍不"),
    ("生态系统", "生态"),
    ("插件接口", "插件 API"),
    ("上述数字", "这些数据"),
    ("公开材料", "公开资料"),
    ("还没有经过", "尚未"),
    ("没有经过", "尚未"),
    ("独立实测", "独立验证"),
)


def _normalize_for_match(text: str) -> str:
    clean = (text or "").lower()
    for old, new in _SIMILARITY_SYNONYMS:
        clean = clean.replace(old, new)
    clean = re.sub(r"[#>*_`|\-—–:：,，。！？!?；;\"'“”‘’（）()\[\]【】\s]+", "", clean)
    return clean.lower()


def _semantic_tokens(text: str) -> set[str]:
    clean = (text or "").lower()
    tokens = {
        token
        for token in re.findall(r"[a-z][a-z0-9_\-]{1,}", clean)
        if token not in _STOP_WORDS
    }
    for span in re.findall(r"[\u4e00-\u9fff]+", clean):
        if len(span) == 1:
            if span not in _STOP_WORDS:
                tokens.add(span)
            continue
        for index in range(len(span) - 1):
            gram = span[index : index + 2]
            if gram not in _STOP_WORDS:
                tokens.add(gram)
    return tokens


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    na, nb = _normalize_for_match(a), _normalize_for_match(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    sa, sb = _semantic_tokens(a), _semantic_tokens(b)
    jaccard = len(sa & sb) / max(1, len(sa | sb))
    ratio = difflib.SequenceMatcher(None, na, nb, autojunk=False).ratio()
    return round(max(jaccard, ratio * 0.92), 4)


def _sentence_split(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])", text or "")
    return [part.strip() for part in parts if part.strip()]


def _numbers(text: str) -> list[str]:
    out: list[str] = []
    for match in _NUMBER_RE.finditer(text or ""):
        token = match.group(1)
        if token and token not in out:
            out.append(token)
    return out


# ---- Claim Attribution Engine ----


@dataclass
class _EvidenceAttribution:
    attribution_type: str
    verification_status: str
    required_qualifier: str
    attribution_scope: str
    recommended_expression: str
    scope_limit: str


def _best_verification(items: list[EvidenceItem]) -> str:
    order = {
        VerificationStatus.VERIFIED.value: 4,
        VerificationStatus.PARTIAL.value: 3,
        VerificationStatus.USER_PROVIDED.value: 2,
        VerificationStatus.UNVERIFIED.value: 1,
    }
    best = max(
        (item.verification_status.value for item in items),
        key=lambda value: order.get(value, 0),
        default="unverified",
    )
    return best


def _qualifier_for_official(items: list[EvidenceItem], claim_text: str = "") -> tuple[str, str]:
    file_paths = [item.file_path.lower() for item in items if item.file_path]
    joined = " ".join(
        [claim_text.lower()]
        + [item.claim.lower() for item in items]
        + [item.content.lower() for item in items]
    )
    if claim_text:
        has_numbers = bool(_numbers(claim_text))
    else:
        has_numbers = any(_numbers(item.content) for item in items)
    prose_intro = bool(
        re.search(r"(是一个|介绍|支持|兼容|安装方式|安装|插件开发|CLI|快捷键|工作流|定位)", claim_text)
    ) and not bool(
        re.search(r"(Benchmark|基准|毫秒|秒|MB|GB|%|％|倍|内存占用)", claim_text, re.IGNORECASE)
    )
    text_lower = claim_text.lower()
    if any("readme" in path for path in file_paths) or "readme" in joined:
        if prose_intro:
            return "项目 README 介绍", "项目 README 介绍"
        if "benchmark" in text_lower or "基准" in claim_text:
            return "项目 README 给出的数据", "项目 README 公布的数据"
        if not has_numbers:
            return "项目 README 介绍", "项目 README 介绍"
        return "项目 README 给出的数据", "项目 README 公布的数据"
    if "benchmark" in joined or "基准" in joined:
        return "项目方公开 Benchmark 数据", "项目方公开 Benchmark 数据"
    if any("release" in path or "changelog" in path for path in file_paths):
        return "项目发布说明介绍", "项目发布说明介绍"
    if any("docs" in path or "doc" in path for path in file_paths):
        return "项目文档介绍", "项目文档介绍"
    if has_numbers:
        return "项目方公开资料给出的数据", "项目方公开资料"
    return "项目文档介绍", "项目文档介绍"


def _attribution_for_items(items: list[EvidenceItem], claim_text: str = "") -> _EvidenceAttribution:
    if not items:
        return _EvidenceAttribution(
            attribution_type=ATTRIBUTION_UNKNOWN,
            verification_status="unverified",
            required_qualifier="目前无法确认",
            attribution_scope="unknown",
            recommended_expression="目前无法确认",
            scope_limit="缺少可追溯证据",
        )
    types = {item.evidence_type for item in items}
    source_items = [
        item
        for item in items
        if item.evidence_type
        in {
            EvidenceType.SOURCE_IMPLEMENTATION,
            EvidenceType.TEST_EVIDENCE,
            EvidenceType.BENCHMARK_EVIDENCE,
        }
    ]
    official_items = [item for item in items if item.evidence_type == EvidenceType.OFFICIAL_CLAIM]
    external_items = [item for item in items if item.evidence_type == EvidenceType.EXTERNAL_EVIDENCE]
    user_items = [item for item in items if item.evidence_type == EvidenceType.USER_OBSERVATION]
    inference_items = [item for item in items if item.evidence_type == EvidenceType.INFERENCE]

    if source_items:
        source_paths = {item.file_path for item in source_items if item.file_path}
        verification = _best_verification(source_items)
        has_test_or_benchmark = any(
            item.evidence_type
            in {EvidenceType.TEST_EVIDENCE, EvidenceType.BENCHMARK_EVIDENCE}
            for item in source_items
        )
        if len(source_paths) <= 1 and not has_test_or_benchmark:
            scope = "single_file"
            scope_limit = "仅基于单个采样文件，不能推断整个项目的完整能力"
        else:
            scope = "module_or_repo"
            scope_limit = "仅基于采样源码/测试范围，不代表全部场景"
        if has_test_or_benchmark:
            qualifier = "测试结果显示" if any(
                item.evidence_type == EvidenceType.TEST_EVIDENCE for item in source_items
            ) else "基准测试结果显示"
        else:
            qualifier = "源码显示" if verification == VerificationStatus.VERIFIED.value else "采样源码显示"
        return _EvidenceAttribution(
            attribution_type=ATTRIBUTION_SOURCE_VERIFIED,
            verification_status=verification,
            required_qualifier=qualifier,
            attribution_scope=scope,
            recommended_expression=f"{qualifier}，并限定在 {scope} 范围",
            scope_limit=scope_limit,
        )
    if external_items:
        verification = _best_verification(external_items)
        return _EvidenceAttribution(
            attribution_type=ATTRIBUTION_THIRD_PARTY,
            verification_status=verification,
            required_qualifier="据第三方来源",
            attribution_scope="third_party_source",
            recommended_expression="据第三方来源，标注第三方名称或链接",
            scope_limit="第三方来源需标注出处，不等于项目方声明",
        )
    if user_items:
        return _EvidenceAttribution(
            attribution_type=ATTRIBUTION_USER_EXPERIENCE,
            verification_status="user_provided",
            required_qualifier="根据实际体验",
            attribution_scope="user_experience",
            recommended_expression="根据实际体验，仅描述真实体验素材覆盖的场景",
            scope_limit="只能在真实体验素材存在时使用，不得虚构体验",
        )
    if official_items:
        qualifier, _ = _qualifier_for_official(official_items, claim_text)
        return _EvidenceAttribution(
            attribution_type=ATTRIBUTION_OFFICIAL,
            verification_status="unverified",
            required_qualifier=qualifier,
            attribution_scope="official_document",
            recommended_expression=f"{qualifier}，不能伪装成独立实测",
            scope_limit="官方声明/项目方材料，不等于独立实测",
        )
    if inference_items:
        return _EvidenceAttribution(
            attribution_type=ATTRIBUTION_INFERENCE,
            verification_status="inference",
            required_qualifier="可能",
            attribution_scope="inference",
            recommended_expression="写成推断/可能，不能写成已验证事实",
            scope_limit="属于推断，不是已验证事实",
        )
    _ = types
    return _EvidenceAttribution(
        attribution_type=ATTRIBUTION_UNKNOWN,
        verification_status="unverified",
        required_qualifier="目前无法确认",
        attribution_scope="unknown",
        recommended_expression="明确说明目前无法确认",
        scope_limit="证据类型未知",
    )


@dataclass
class _ClaimUnit:
    text: str
    location: str
    section: str
    kind: str = "paragraph"


def _iter_claim_units(content: str) -> list[_ClaimUnit]:
    units: list[_ClaimUnit] = []
    section = "正文"
    paragraph_index = 0
    blocks = split_blocks(content)
    for block in blocks:
        clean = block.strip()
        if not clean:
            continue
        first_line = clean.splitlines()[0].strip() if clean.splitlines() else clean
        heading = re.match(r"^(#{1,6})\s+(.+)$", first_line)
        if heading:
            section = heading.group(2).strip()
            paragraph_index = 0
            lines = clean.splitlines()
            if len(lines) <= 1:
                continue
            clean = "\n".join(lines[1:]).strip()
        if clean.startswith("```") or clean.startswith("~~~") or clean.startswith(":::"):
            continue
        paragraph_index += 1
        if clean.startswith("|") and "|" in clean[1:]:
            units.append(
                _ClaimUnit(
                    text=clean,
                    location=f"《{section}》第 {paragraph_index} 段（表格）",
                    section=section,
                    kind="table",
                )
            )
            continue
        sentences = _sentence_split(clean) or [clean]
        for sentence_index, sentence in enumerate(sentences, start=1):
            if len(sentence.strip()) < 6:
                continue
            units.append(
                _ClaimUnit(
                    text=sentence.strip(),
                    location=f"《{section}》第 {paragraph_index} 段第 {sentence_index} 句",
                    section=section,
                    kind="sentence",
                )
            )
    return units


def _match_evidence_ids(
    text: str,
    items: list[EvidenceItem],
    preferred_ids: list[str] | None = None,
    *,
    max_results: int = 3,
) -> list[str]:
    if not items:
        return []
    preferred = set(preferred_ids or [])
    text_numbers = set(_numbers(text))
    text_tokens = _semantic_tokens(text)
    scored: list[tuple[float, str]] = []
    for item in items:
        item_text = f"{item.claim}\n{item.content}"
        item_numbers = set(_numbers(item_text))
        item_tokens = _semantic_tokens(item_text)
        score = 0.0
        if text_numbers & item_numbers:
            score += 6.0 + len(text_numbers & item_numbers)
        overlap = text_tokens & item_tokens
        score += min(4.0, len(overlap) * 0.9)
        if item.evidence_type == EvidenceType.OFFICIAL_CLAIM and _OFFICIAL_MARK_RE.search(text):
            score += 2.0
        if item.evidence_type in {
            EvidenceType.SOURCE_IMPLEMENTATION,
            EvidenceType.TEST_EVIDENCE,
            EvidenceType.BENCHMARK_EVIDENCE,
        } and re.search(r"(源码|实现|测试|基准|benchmark|代码)", text, re.IGNORECASE):
            score += 1.5
        if item.evidence_id in preferred:
            score += 1.5
        if score >= 2.0:
            scored.append((score, item.evidence_id))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [eid for _, eid in scored[:max_results]]


def _claims_for_units(
    units: Iterable[_ClaimUnit],
    store: EvidenceStore | None,
    *,
    section_evidence_map: dict[str, list[str]] | None = None,
) -> list[ClaimAttributionRecord]:
    items = list(store.items) if store is not None else []
    by_id = {item.evidence_id: item for item in items}
    claims: list[ClaimAttributionRecord] = []
    seq = 0
    for unit in units:
        text = unit.text.strip()
        if unit.kind == "table":
            # 表格行包含多个数据声明；保留为一个带定位的 Claim 记录
            factual = bool(_numbers(text))
        else:
            factual = bool(
                _numbers(text)
                or _OFFICIAL_MARK_RE.search(text)
                or _SOURCE_VERIFIED_MARK_RE.search(text)
                or _THIRD_PARTY_MARK_RE.search(text)
                or _USER_EXPERIENCE_MARK_RE.search(text)
            )
        preferred = (section_evidence_map or {}).get(unit.section)
        evidence_ids = _match_evidence_ids(text, items, preferred)
        if not factual and len(evidence_ids) == 0:
            continue
        if not evidence_ids and items and len(_semantic_tokens(text)) >= 3:
            # 允许不含数字的观点句绑定到最相关的真实证据，但不伪造证据
            evidence_ids = _match_evidence_ids(text, items, preferred, max_results=2)
        if not evidence_ids and not factual:
            continue
        matched = [by_id[eid] for eid in evidence_ids if eid in by_id]
        attribution = _attribution_for_items(matched, text)
        seq += 1
        claims.append(
            ClaimAttributionRecord(
                claim_id=f"claim-{seq:03d}",
                claim_text=text[:500],
                evidence_ids=evidence_ids,
                attribution_type=attribution.attribution_type,
                verification_status=attribution.verification_status,
                required_qualifier=attribution.required_qualifier,
                attribution_scope=attribution.attribution_scope,
                source_ids=sorted({item.source_id for item in matched if item.source_id}),
                source_urls=sorted({item.source_url for item in matched if item.source_url}),
                citation_urls=sorted(
                    {
                        item.citation_url or item.source_url
                        for item in matched
                        if item.citation_url or item.source_url
                    }
                ),
                source_names=sorted(
                    {
                        item.source_id or item.source_url or item.file_path
                        for item in matched
                        if item.source_id or item.source_url or item.file_path
                    }
                ),
                evidence_types=sorted({item.evidence_type.value for item in matched}),
                recommended_expression=attribution.recommended_expression,
                scope_limit=attribution.scope_limit,
                location=unit.location,
            )
        )
    return claims


def claims_from_evidence(
    store: EvidenceStore | None,
    *,
    section: str = "证据",
) -> list[ClaimAttributionRecord]:
    """直接由 EvidenceStore 生成 Claim 记录（用于写作前的归属提示）。"""
    claims: list[ClaimAttributionRecord] = []
    if store is None:
        return claims
    for index, item in enumerate(store.items, start=1):
        attribution = _attribution_for_items([item], item.claim)
        claims.append(
            ClaimAttributionRecord(
                claim_id=f"ev-claim-{index:03d}",
                claim_text=item.claim[:500],
                evidence_ids=[item.evidence_id],
                attribution_type=attribution.attribution_type,
                verification_status=item.verification_status.value,
                required_qualifier=attribution.required_qualifier,
                attribution_scope=attribution.attribution_scope,
                source_ids=[item.source_id] if item.source_id else [],
                source_urls=[item.source_url] if item.source_url else [],
                citation_urls=(
                    [item.citation_url or item.source_url]
                    if item.citation_url or item.source_url
                    else []
                ),
                source_names=[
                    item.source_id or item.source_url or item.file_path or item.evidence_id
                ],
                evidence_types=[item.evidence_type.value],
                recommended_expression=attribution.recommended_expression,
                scope_limit=attribution.scope_limit,
                location=section,
            )
        )
    return claims


def build_claim_attributions(
    content: str,
    store: EvidenceStore | None,
    *,
    sections: list[Any] | None = None,
) -> list[ClaimAttributionRecord]:
    """从正文与 EvidenceStore 构建 Claim Attribution 列表。"""
    section_evidence_map: dict[str, list[str]] = {}
    for section in sections or []:
        title = str(getattr(section, "title", "") or "").strip()
        ids = [str(item) for item in getattr(section, "evidence_ids", []) or []]
        if title and ids:
            section_evidence_map[title] = ids
    units = _iter_claim_units(content)
    claims = _claims_for_units(
        units,
        store,
        section_evidence_map=section_evidence_map or None,
    )
    # 若正文为空或没有可匹配 Claim，但存在证据，保留证据级 Claim 供审计
    if not claims and store is not None:
        return claims_from_evidence(store)
    return claims


def build_claim_attribution_report(
    content: str,
    store: EvidenceStore | None,
    *,
    sections: list[Any] | None = None,
) -> ClaimAttributionReport:
    claims = build_claim_attributions(content, store, sections=sections)
    by_type: dict[str, int] = {}
    for claim in claims:
        by_type[claim.attribution_type] = by_type.get(claim.attribution_type, 0) + 1
    return ClaimAttributionReport(
        claims=claims,
        by_type=by_type,
        summary="；".join(
            f"{ATTRIBUTION_LABELS.get(key, key)} {count} 条" for key, count in by_type.items()
        )
        or "未识别到需要归属的 Claim",
    )


def render_claim_attributions_text(
    claims: Iterable[ClaimAttributionRecord],
    *,
    limit: int = 30,
) -> str:
    lines: list[str] = []
    for claim in list(claims)[:limit]:
        lines.append(
            f"- [{claim.claim_id}] {ATTRIBUTION_LABELS.get(claim.attribution_type, claim.attribution_type)}"
            f" | 核验={claim.verification_status} | 作用域={claim.attribution_scope}"
            f" | 必需要限定=「{claim.required_qualifier}」"
            f" | 局限={claim.scope_limit or '无'}"
            f" | 正文：{_clip(claim.claim_text, 120)}"
        )
    return "\n".join(lines) or "（无需要归属的事实 Claim）"


# ---- 分层来源限定策略 ----


@dataclass
class SourceQualificationResult:
    content: str
    claims: list[ClaimAttributionRecord] = field(default_factory=list)
    changes: list[dict[str, str]] = field(default_factory=list)
    table_attributions: list[dict[str, str]] = field(default_factory=list)
    removed_duplicate_caveats: list[str] = field(default_factory=list)
    inserted_qualifiers: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return self.content

    @property
    def changed(self) -> bool:
        return self.content != "" and bool(self.changes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "claims": [claim.model_dump(mode="json") for claim in self.claims],
            "changes": self.changes,
            "table_attributions": self.table_attributions,
            "removed_duplicate_caveats": self.removed_duplicate_caveats,
            "inserted_qualifiers": self.inserted_qualifiers,
        }


def _preferred_official_phrase(
    store: EvidenceStore | None,
    text: str = "",
) -> tuple[str, str, str]:
    """返回 (段落首次措辞, 表格归属短语, 表格句式)。"""
    if store is not None:
        official_items = [
            item
            for item in store.items
            if item.evidence_type == EvidenceType.OFFICIAL_CLAIM
        ]
        if official_items:
            qualifier, table_phrase = _qualifier_for_official(official_items, text)
            return qualifier, table_phrase, f"下表为{table_phrase}。"
    lowered = (text or "").lower()
    if "benchmark" in lowered or "基准" in lowered:
        phrase = "项目方公开 Benchmark 数据"
        return phrase, phrase, f"下表为{phrase}。"
    if "readme" in lowered:
        phrase = "项目 README 给出的数据" if _numbers(text) else "项目 README 介绍"
        table_phrase = "项目 README 公布的数据"
        return phrase, table_phrase, f"下表为{table_phrase}。"
    if _numbers(text):
        return "项目方公开资料给出的数据", "项目方公开资料", "下表为项目方公开资料。"
    return "项目文档介绍", "项目文档介绍", "下表为项目文档中的介绍。"


def _normalize_mechanical_qualifiers(
    text: str,
    preferred_phrase: str,
    *,
    allow_replacement: bool = True,
    allow_first_qualifier: bool = True,
) -> tuple[str, int]:
    if not allow_replacement:
        return text, 0
    count = 0
    paragraph_first_done = False

    def replace(match: re.Match[str]) -> str:
        nonlocal count, paragraph_first_done
        count += 1
        prefix = (match.group("prefix") or "").strip()
        sep = match.group("sep") or ""
        # 同一段落首次出现交代自然来源，连续同源句不再重复限定；
        # 若同一章节此前已经交代过同一来源，后续段落直接承接上下文。
        if not allow_first_qualifier or paragraph_first_done:
            before_match = match.string[: match.start()].rstrip()
            if before_match.endswith(("来自", "根据", "据")):
                return "项目方"
            return ""
        paragraph_first_done = True
        replacement = preferred_phrase
        if prefix in {"据", "根据"}:
            replacement = f"{prefix}{preferred_phrase}"
        if sep and not re.search(r"[，,：:。！？!?；;]$", replacement):
            replacement += "，"
        return replacement

    # 段落内首次出现保留自然来源；随后同一个段落中的机械限定直接省略。
    # 逐个段落处理，避免跨段时把下一段首次来源也吞掉。
    paragraphs = re.split(r"(\n\s*\n)", text)
    replaced_parts: list[str] = []
    for part in paragraphs:
        if not part.strip() or re.fullmatch(r"\n\s*\n", part):
            replaced_parts.append(part)
            continue
        if part.lstrip().startswith(("#", "|", "```", ":::")):
            replaced_parts.append(part)
            continue
        paragraph_first_done = False
        replaced_parts.append(_MECHANICAL_OFFICIAL_RE.sub(replace, part))
    return "".join(replaced_parts), count


def _is_table_block(block: str) -> bool:
    lines = [line.strip() for line in block.strip().splitlines() if line.strip()]
    return len(lines) >= 2 and all(line.startswith("|") for line in lines)


def _has_official_claim(block: str, store: EvidenceStore | None) -> bool:
    if _OFFICIAL_MARK_RE.search(block) or _OFFICIAL_ATTRIBUTION_RE.search(block):
        return True
    # 不含数据的个人判断/结论不是官方事实声明，不应被强行加上来源限定
    if _CONCLUSION_RE.search(block) and not _numbers(block):
        return False
    if store is None:
        return False
    official_items = [
        item for item in store.items if item.evidence_type == EvidenceType.OFFICIAL_CLAIM
    ]
    if not official_items:
        return False
    block_numbers = set(_numbers(block))
    official_numbers: set[str] = set()
    official_tokens: set[str] = set()
    for item in official_items:
        official_numbers.update(_numbers(f"{item.claim}\n{item.content}"))
        official_tokens.update(_semantic_tokens(f"{item.claim}\n{item.content}"))
    if block_numbers & official_numbers:
        return True
    return len(_semantic_tokens(block) & official_tokens) >= 2


def _has_source_claim(block: str, store: EvidenceStore | None) -> bool:
    if _SOURCE_VERIFIED_MARK_RE.search(block):
        return True
    if store is None:
        return False
    source_items = [
        item
        for item in store.items
        if item.evidence_type
        in {
            EvidenceType.SOURCE_IMPLEMENTATION,
            EvidenceType.TEST_EVIDENCE,
            EvidenceType.BENCHMARK_EVIDENCE,
        }
    ]
    if not source_items:
        return False
    block_numbers = set(_numbers(block))
    source_numbers = {
        number for item in source_items for number in _numbers(f"{item.claim}\n{item.content}")
    }
    if block_numbers & source_numbers:
        return True
    source_tokens: set[str] = set()
    for item in source_items:
        source_tokens.update(_semantic_tokens(f"{item.claim}\n{item.content}"))
        if item.file_path:
            source_tokens.update(_semantic_tokens(item.file_path))
    return len(_semantic_tokens(block) & source_tokens) >= 3


def _has_third_party_claim(block: str, store: EvidenceStore | None) -> bool:
    if _THIRD_PARTY_MARK_RE.search(block):
        return True
    if store is None:
        return False
    items = [item for item in store.items if item.evidence_type == EvidenceType.EXTERNAL_EVIDENCE]
    if not items:
        return False
    numbers = {number for item in items for number in _numbers(f"{item.claim}\n{item.content}")}
    return bool(set(_numbers(block)) & numbers)


def _has_user_experience_claim(block: str, store: EvidenceStore | None) -> bool:
    if _USER_EXPERIENCE_MARK_RE.search(block):
        return True
    if store is None:
        return False
    items = [item for item in store.items if item.evidence_type == EvidenceType.USER_OBSERVATION]
    if not items:
        return False
    tokens = {
        token for item in items for token in _semantic_tokens(f"{item.claim}\n{item.content}")
    }
    return len(_semantic_tokens(block) & tokens) >= 3


def _caveat_sentence_present(text: str) -> bool:
    return bool(_CAVEAT_RE.search(text or ""))


def _caveat_categories(text: str) -> set[str]:
    value = text or ""
    categories: set[str] = set()
    if re.search(r"(尚未|还没有|没有经过|未经|未经过|未独立|未验证|待验证|无法验证|独立实测|独立验证)", value):
        categories.add("unverified")
    if "口径" in value:
        categories.add("caliber")
    if "预览" in value:
        categories.add("preview")
    if re.search(r"(不保证|仅供参考|适用边界|仅在|仅支持|需自行|自行验证)", value):
        categories.add("scope_limit")
    if re.search(r"(仅基于|材料有限|证据有限|不能推断|单个文件|局部)", value):
        categories.add("sample_limit")
    return categories


def _add_qualifier_prefix(block: str, qualifier: str) -> str:
    clean_qualifier = qualifier.strip().rstrip("，,。")
    if not clean_qualifier:
        return block
    if clean_qualifier.endswith("介绍"):
        clean_qualifier = f"按{clean_qualifier[:-2].strip()} 的说法"
    # 首句已有来源/引号/列表标记时保持自然
    stripped = block.lstrip()
    if re.match(r"^(?:[-*+]\s|\d+[.)]\s|>|\"|“)", stripped):
        return f"{clean_qualifier}：{block}"
    return f"{clean_qualifier}，{block}"


def refine_source_qualification(
    content: str,
    store: EvidenceStore | None = None,
    *,
    claims: list[ClaimAttributionRecord] | None = None,
    allow_inserts: bool = True,
) -> SourceQualificationResult:
    """执行分层来源限定、表格归属与重复 caveat 清理；不改变任何数字/核心事实。

    allow_inserts=False 时只做删减与机械表达替换，绝不向正文新注入来源限定前缀，
    供来源限定已有严格上限的文章形态使用（避免把假设场景误标成官方声明）。
    """
    original = (content or "").replace("\r\n", "\n")
    blocks = split_blocks(original)
    output: list[str] = []
    changes: list[dict[str, str]] = []
    table_attributions: list[dict[str, str]] = []
    inserted_qualifiers: list[str] = []
    removed_caveats: list[str] = []

    section_official_introduced = False
    section_caveat_seen = False
    section_last_attribution = ""
    source_prefix_inserts = 0
    official_prefix_inserts = 0
    seen_caveats: list[str] = []
    seen_caveat_categories: set[str] = set()
    seen_paragraphs: set[str] = set()
    last_non_table_block = ""

    first_body_block = next(
        (
            index
            for index, raw_block in enumerate(blocks, start=1)
            if raw_block.strip()
            and not raw_block.lstrip().startswith(("#", "|", "```", ":::"))
        ),
        -1,
    )

    for block_index, raw_block in enumerate(blocks, start=1):
        block = raw_block.strip()
        if not block:
            continue
        location = f"第 {block_index} 个内容块"
        first_line = block.splitlines()[0].strip() if block.splitlines() else block
        heading = re.match(r"^(#{1,6})\s+(.+)$", first_line)
        if heading:
            section_official_introduced = False
            section_caveat_seen = False
            section_last_attribution = ""
            last_non_table_block = ""
            heading_lines = block.splitlines()
            if len(heading_lines) <= 1:
                output.append(block)
                continue
            # 标题与正文之间缺少空行时，标题单独输出，正文继续按段落处理
            output.append(heading_lines[0].strip())
            block = "\n".join(heading_lines[1:]).strip()
            if not block:
                continue
        if block.startswith("```") or block.startswith("~~~") or block.startswith(":::"):
            output.append(block)
            continue

        # 1) 表格：官方数据表格前统一交代数据归属
        if _is_table_block(block):
            table_official = _has_official_claim(block, store)
            table_source = _has_source_claim(block, store)
            if allow_inserts and (table_official or table_source):
                preferred_qualifier, table_phrase, table_sentence = _preferred_official_phrase(
                    store, block
                )
                if table_source and not table_official:
                    table_sentence = "下表数据来自源码/测试证据范围。"
                    table_phrase = "源码/测试证据"
                last_official = bool(
                    _OFFICIAL_MARK_RE.search(last_non_table_block)
                    or _OFFICIAL_ATTRIBUTION_RE.search(last_non_table_block)
                )
                if not last_official:
                    lead = table_sentence
                    if not section_caveat_seen and (
                        table_official
                        or any(
                            item.evidence_type == EvidenceType.OFFICIAL_CLAIM
                            for item in (store.items if store else [])
                        )
                    ):
                        lead += "这些数据属于项目方公布口径，尚未独立实测。"
                        section_caveat_seen = True
                        seen_caveats.append("尚未独立实测")
                    # 若前面是标题，插入归属引导段
                    if output and re.match(r"^#{1,6}\s+", output[-1]):
                        output.append(lead)
                    else:
                        output.append(lead)
                    table_attributions.append(
                        {
                            "location": location,
                            "attribution": table_phrase,
                            "text": lead,
                        }
                    )
                    changes.append(
                        {
                            "type": "table_attribution",
                            "location": location,
                            "before": last_non_table_block or "（无归属说明）",
                            "after": lead,
                            "reason": "官方数据表格前统一说明数据归属，避免表格内逐行重复免责声明",
                        }
                    )
                    inserted_qualifiers.append(lead)
            output.append(block)
            last_non_table_block = block
            continue

        # 2) 清理重复 caveat（仅删除重复的 caveat 句子，不删除独有事实/数字）
        sentence_list = _sentence_split(block) or [block]
        kept_sentences: list[str] = []
        block_removed_caveat = False
        for sentence in sentence_list:
            if _caveat_sentence_present(sentence):
                categories = _caveat_categories(sentence)
                duplicate = any(
                    _similarity(sentence, seen) >= 0.7 for seen in seen_caveats
                )
                if not duplicate and categories:
                    # 同类的口径说明/预览限制在全文只保留一处，避免跨章节反复解释
                    shared_repeat_kinds = categories & seen_caveat_categories
                    if shared_repeat_kinds & {"caliber", "preview"}:
                        duplicate = True
                if duplicate and not _numbers(sentence):
                    block_removed_caveat = True
                    removed_caveats.append(_clip(sentence, 120))
                    changes.append(
                        {
                            "type": "remove_duplicate_caveat",
                            "location": location,
                            "before": sentence,
                            "after": "",
                            "reason": "同一个 caveat/口径说明已在其他位置出现，保留一处即可",
                        }
                    )
                    continue
                seen_caveats.append(sentence)
                seen_caveat_categories.update(categories)
                section_caveat_seen = True
            kept_sentences.append(sentence)
        if block_removed_caveat:
            block = "".join(kept_sentences).strip()
            if not block:
                continue

        # 3) 机械免责声明改为自然来源，后续同源省略
        preferred, _table_phrase, _table_sentence = _preferred_official_phrase(store, block)
        normalized, replaced_count = _normalize_mechanical_qualifiers(
            block,
            preferred,
            allow_first_qualifier=not section_official_introduced,
        )
        if replaced_count:
            changes.append(
                {
                    "type": "naturalize_source_qualifier",
                    "location": location,
                    "before": _clip(kept_sentences[0] if kept_sentences else raw_block, 160),
                    "after": _clip(normalized, 160),
                    "reason": "将机械的“项目方声称/据项目方称”改为自然来源表达，同一段落连续同源不再重复",
                }
            )
        block = normalized

        # 4) 段落级来源归属与来源切换
        block_official = _has_official_claim(block, store)
        block_source = _has_source_claim(block, store)
        block_third = _has_third_party_claim(block, store)
        block_user = _has_user_experience_claim(block, store)
        has_any_qualifier = bool(
            _OFFICIAL_ATTRIBUTION_RE.search(block)
            or _SOURCE_VERIFIED_MARK_RE.search(block)
            or _THIRD_PARTY_MARK_RE.search(block)
            or _USER_EXPERIENCE_MARK_RE.search(block)
        )
        if (
            allow_inserts
            and block_official
            and block_index != first_body_block
            and not section_official_introduced
            and not has_any_qualifier
            and official_prefix_inserts < 2
        ):
            prefixed = _add_qualifier_prefix(block, preferred)
            if prefixed != block:
                changes.append(
                    {
                        "type": "paragraph_first_attribution",
                        "location": location,
                        "before": _clip(block, 160),
                        "after": _clip(prefixed, 160),
                        "reason": "段落首次出现官方声明时自然交代来源",
                    }
                )
                inserted_qualifiers.append(preferred)
                block = prefixed
                official_prefix_inserts += 1
                section_official_introduced = True
                section_last_attribution = ATTRIBUTION_OFFICIAL
        elif (
            allow_inserts
            and block_source
            and block_index != first_body_block
            and section_last_attribution != ATTRIBUTION_SOURCE_VERIFIED
            and not _SOURCE_VERIFIED_MARK_RE.search(block)
            and source_prefix_inserts < 3
        ):
            # 只在全文前 3 次来源切换时补前缀，并轮换说法，避免全篇「源码显示」开头
            variants = ("源码显示", "从源码看", "源码里能看到", "代码里显示")
            prefix = variants[source_prefix_inserts % len(variants)]
            prefixed = _add_qualifier_prefix(block, prefix)
            changes.append(
                {
                    "type": "source_switch_attribution",
                    "location": location,
                    "before": _clip(block, 160),
                    "after": _clip(prefixed, 160),
                    "reason": "更换为源码/测试来源时重新说明来源",
                }
            )
            inserted_qualifiers.append(prefix)
            source_prefix_inserts += 1
            block = prefixed
            section_last_attribution = ATTRIBUTION_SOURCE_VERIFIED
        elif allow_inserts and block_third and not _THIRD_PARTY_MARK_RE.search(block):
            prefixed = _add_qualifier_prefix(block, "据第三方来源")
            changes.append(
                {
                    "type": "third_party_attribution",
                    "location": location,
                    "before": _clip(block, 160),
                    "after": _clip(prefixed, 160),
                    "reason": "第三方证据需要标注第三方来源",
                }
            )
            inserted_qualifiers.append("据第三方来源")
            block = prefixed
            section_last_attribution = ATTRIBUTION_THIRD_PARTY
        elif allow_inserts and block_user and not _USER_EXPERIENCE_MARK_RE.search(block):
            prefixed = _add_qualifier_prefix(block, "根据实际体验")
            changes.append(
                {
                    "type": "user_experience_attribution",
                    "location": location,
                    "before": _clip(block, 160),
                    "after": _clip(prefixed, 160),
                    "reason": "真实体验素材需要明确体验来源",
                }
            )
            inserted_qualifiers.append("根据实际体验")
            block = prefixed
            section_last_attribution = ATTRIBUTION_USER_EXPERIENCE
        elif block_official and has_any_qualifier:
            section_official_introduced = True
            section_last_attribution = ATTRIBUTION_OFFICIAL

        # 5) 去除完全重复段落（跨章节重复；保留第一处）
        norm_block = _normalize_for_match(block)
        if norm_block and norm_block in seen_paragraphs and not _numbers(block):
            removed_caveats.append(_clip(block, 120))
            changes.append(
                {
                    "type": "remove_duplicate_paragraph",
                    "location": location,
                    "before": block,
                    "after": "",
                    "reason": "与其他章节段落完全重复，删除重复内容避免反复表达同一观点",
                }
            )
            continue
        if norm_block:
            seen_paragraphs.add(norm_block)
        output.append(block)
        last_non_table_block = block

    # 删除重复 caveat 后若某章节已无任何正文，连带删除空标题，避免留下空章节
    cleaned_output: list[str] = []
    for index, item in enumerate(output):
        first_line = item.splitlines()[0].strip() if item.splitlines() else item
        if re.match(r"^#{1,6}\s+", first_line):
            next_blocks = output[index + 1 :]
            has_content = False
            for candidate in next_blocks:
                candidate_first = (
                    candidate.splitlines()[0].strip() if candidate.splitlines() else candidate
                )
                if re.match(r"^#{1,6}\s+", candidate_first):
                    break
                if candidate.strip():
                    has_content = True
                    break
            if not has_content:
                continue
        cleaned_output.append(item)
    final_content = join_blocks(cleaned_output)
    final_claims = claims or build_claim_attributions(final_content, store)
    return SourceQualificationResult(
        content=final_content,
        claims=final_claims,
        changes=changes,
        table_attributions=table_attributions,
        removed_duplicate_caveats=removed_caveats,
        inserted_qualifiers=inserted_qualifiers,
    )


apply_layered_source_qualification = refine_source_qualification
apply_source_qualification = refine_source_qualification
qualify_sources = refine_source_qualification
normalize_source_qualifiers = refine_source_qualification


# ---- 重复观点检测 ----


@dataclass
class _TextUnit:
    location: str
    section: str
    text: str
    kind: str
    index: int


_REFERENCE_SECTION_RE = re.compile(
    r"^\s*(?:参考来源|参考资料|参考链接|延伸阅读|references?|sources?)\s*$", re.IGNORECASE
)
_MD_LINK_TEXT_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_BARE_URL_RE = re.compile(r"https?://\S+")


def _visible_text(text: str) -> str:
    """去掉链接/URL 后剩下的可见文字，用于判断一段是不是「纯链接/出处行」。"""
    cleaned = _MD_LINK_TEXT_RE.sub(r"\1", text or "")
    cleaned = _BARE_URL_RE.sub(" ", cleaned)
    return re.sub(r"[\s\W_]+", "", cleaned)


def _content_units(content: str) -> list[_TextUnit]:
    units: list[_TextUnit] = []
    section = "正文"
    paragraph_index = 0
    sequence = 0
    skip_section = False
    for block in split_blocks(content):
        clean = block.strip()
        if not clean:
            continue
        first_line = clean.splitlines()[0].strip() if clean.splitlines() else clean
        heading = re.match(r"^#{1,6}\s+(.+)$", first_line)
        if heading:
            section = heading.group(1).strip()
            skip_section = bool(_REFERENCE_SECTION_RE.match(section))
            paragraph_index = 0
            lines = clean.splitlines()
            if len(lines) <= 1:
                continue
            clean = "\n".join(lines[1:]).strip()
        if skip_section:
            # 参考来源/链接区是程序生成的固定格式，不算重复观点
            continue
        if clean.startswith("```") or clean.startswith("~~~") or clean.startswith(":::"):
            continue
        if _is_table_block(clean):
            paragraph_index += 1
            continue
        paragraph_index += 1
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", clean) if p.strip()]
        for paragraph in paragraphs:
            if len(_visible_text(paragraph)) < 8:
                # 纯 URL/出处行（如「项目地址：https://…」）不参与重复检测
                continue
            sequence += 1
            units.append(
                _TextUnit(
                    location=f"《{section}》第 {paragraph_index} 段",
                    section=section,
                    text=paragraph,
                    kind="paragraph",
                    index=sequence,
                )
            )
            for sentence_index, sentence in enumerate(_sentence_split(paragraph), start=1):
                if len(sentence) < 10:
                    continue
                sequence += 1
                units.append(
                    _TextUnit(
                        location=f"《{section}》第 {paragraph_index} 段第 {sentence_index} 句",
                        section=section,
                        text=sentence,
                        kind="sentence",
                        index=sequence,
                    )
                )
    return units


def _is_caveat_sentence(text: str) -> bool:
    return bool(_CAVEAT_RE.search(text))


def _is_conclusion_sentence(text: str) -> bool:
    return bool(_CONCLUSION_RE.search(text))


def _opening_ending(units: list[_TextUnit]) -> tuple[_TextUnit | None, _TextUnit | None]:
    paragraphs = [unit for unit in units if unit.kind == "paragraph"]
    if len(paragraphs) < 3:
        return None, None
    return paragraphs[0], paragraphs[-1]


def detect_duplicate_viewpoints(content: str) -> list[DuplicateViewpointFinding]:
    """检测跨章节重复观点/结论/caveat、开头结尾重复与换词复述。"""
    units = _content_units(content)
    if not units:
        return []
    findings: list[DuplicateViewpointFinding] = []
    seen_pairs: set[tuple[str, str, str]] = set()
    sentence_units = [unit for unit in units if unit.kind == "sentence"]
    paragraph_units = [unit for unit in units if unit.kind == "paragraph"]

    def add_finding(
        kind: str,
        first: _TextUnit,
        second: _TextUnit,
        similarity: float,
        message: str,
        suggestion: str,
        action: str,
    ) -> None:
        if first.index == second.index:
            return
        if first.index > second.index:
            first, second = second, first
        key = (first.location, second.location, kind)
        if key in seen_pairs:
            return
        seen_pairs.add(key)
        findings.append(
            DuplicateViewpointFinding(
                finding_id=f"dup-{len(findings) + 1:03d}",
                kind=kind,
                similarity=round(similarity, 3),
                first_location=first.location,
                first_excerpt=_clip(first.text, 160),
                second_location=second.location,
                second_excerpt=_clip(second.text, 160),
                message=message,
                suggestion=suggestion,
                recommended_action=action,
            )
        )

    # 1) 开头与结尾完全重复/高度重复
    opening, ending = _opening_ending(units)
    if opening is not None and ending is not None:
        sim = _similarity(opening.text, ending.text)
        if sim >= 0.72:
            add_finding(
                "opening_ending_repeat",
                opening,
                ending,
                sim,
                "开头与结尾重复同一段表达，读者得不到新的收束信息",
                "开头保留场景/钩子，结尾改成明确判断或下一步行动，避免复述开头",
                "rewrite_ending",
            )

    # 2) 重复 caveat（跨章节/同章节）
    caveats = [unit for unit in sentence_units if _is_caveat_sentence(unit.text)]
    for i, first in enumerate(caveats):
        for second in caveats[i + 1 :]:
            if first.location == second.location and first.text == second.text:
                continue
            if first.section == second.section and abs(first.index - second.index) <= 1:
                continue
            sim = _similarity(first.text, second.text)
            if sim >= 0.5:
                add_finding(
                    "repeated_caveat",
                    first,
                    second,
                    sim,
                    "同一条 caveat/口径说明在多个位置反复出现，削弱信息密度与结论清晰度",
                    "保留最相关的一处（通常放在数据说明或适用边界），其余位置删除或改为具体行动建议",
                    "keep_single_caveat",
                )

    # 3) 重复结论（跨章节）
    conclusions = [unit for unit in sentence_units if _is_conclusion_sentence(unit.text)]
    for i, first in enumerate(conclusions):
        for second in conclusions[i + 1 :]:
            if first.section == second.section and abs(first.index - second.index) <= 1:
                continue
            sim = _similarity(first.text, second.text)
            if sim >= 0.5:
                add_finding(
                    "repeated_conclusion",
                    first,
                    second,
                    sim,
                    "同一个结论在不同章节反复出现，内容没有新增信息",
                    "保留一处主结论，另一处改为证据细节、适用条件或具体行动建议",
                    "merge_or_delete_duplicate",
                )

    # 4) 同一观点跨章节重复 / 换词复述（句子级）
    for i, first in enumerate(sentence_units):
        for second in sentence_units[i + 1 :]:
            if first.section == second.section and abs(first.index - second.index) <= 1:
                continue
            if _is_caveat_sentence(first.text) and _is_caveat_sentence(second.text):
                continue
            if _is_conclusion_sentence(first.text) and _is_conclusion_sentence(second.text):
                continue
            sim = _similarity(first.text, second.text)
            if sim >= 0.55:
                kind = "same_viewpoint"
                if "换" in first.text or "换句话说" in second.text or sim < 0.9:
                    message = "同一观点在不同章节重复表达，疑似换词复述"
                else:
                    message = "同一观点在不同章节重复出现"
                add_finding(
                    kind,
                    first,
                    second,
                    sim,
                    message,
                    "保留信息增量最高的一处，另一处删除或改写为新的证据/场景/行动建议",
                    "merge_or_delete_duplicate",
                )

    # 5) 段落级换词复述
    for i, first in enumerate(paragraph_units):
        for second in paragraph_units[i + 1 :]:
            if len(first.text) < 30 or len(second.text) < 30:
                continue
            if _normalize_for_match(first.text) == _normalize_for_match(second.text):
                sim = 1.0
            else:
                sim = _similarity(first.text, second.text)
            if sim >= 0.5:
                add_finding(
                    "paraphrased_paragraph",
                    first,
                    second,
                    sim,
                    "两个段落内容高度相似，属于同一段内容的换词复述",
                    "合并重复段落，只保留信息增量更高的一处；若各有独立事实则保留事实并删去重复解释",
                    "merge_or_delete_duplicate",
                )

    findings.sort(key=lambda item: (-item.similarity, item.first_location, item.second_location))
    return findings


def build_duplicate_viewpoint_report(content: str) -> DuplicateViewpointReport:
    findings = detect_duplicate_viewpoints(content)
    counts: dict[str, int] = {}
    for item in findings:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    return DuplicateViewpointReport(
        findings=findings,
        has_duplicates=bool(findings),
        counts_by_kind=counts,
        summary=(
            f"发现 {len(findings)} 处重复观点/结论/caveat/复述："
            + "、".join(f"{key}={value}" for key, value in counts.items())
            if findings
            else "未发现需要处理的重复观点、结论、caveat 或换词复述"
        ),
    )


class DuplicateViewpointDetector:
    """重复观点检测器（可按字数/段落调用，也可直接产出报告）。"""

    def detect(self, content: str) -> DuplicateViewpointReport:
        return build_duplicate_viewpoint_report(content)

    def findings(self, content: str) -> list[DuplicateViewpointFinding]:
        return detect_duplicate_viewpoints(content)


def find_duplicate_viewpoints(content: str) -> list[DuplicateViewpointFinding]:
    return detect_duplicate_viewpoints(content)


detect_repetitions = detect_duplicate_viewpoints


# ---- 文章表达风格评价（微信公众号项目推荐） ----


def _count_pattern(pattern: re.Pattern[str], text: str) -> int:
    return len(pattern.findall(text or ""))


def _dimension(
    key: str,
    label: str,
    score: float,
    evidence: list[str],
    suggestions: list[str],
) -> ExpressionDimension:
    normalized = max(0.0, min(100.0, round(score, 1)))
    status = "strong" if normalized >= 75 else "adequate" if normalized >= 50 else "weak"
    return ExpressionDimension(
        key=key,
        label=label,
        score=normalized,
        status=status,
        evidence=[item for item in evidence if item][:6],
        suggestions=[item for item in suggestions if item][:4],
    )


def _readability_score(content: str) -> tuple[float, list[str]]:
    paragraphs = [
        block.strip()
        for block in re.split(r"\n\s*\n+", content or "")
        if block.strip()
        and not block.strip().startswith(("#", "|", "```", ":::"))
    ]
    sentences = [
        sentence
        for paragraph in paragraphs
        for sentence in _sentence_split(paragraph)
        if sentence
    ]
    evidence: list[str] = []
    score = 65.0
    if not paragraphs:
        return 20.0, ["没有可阅读的正文段落"]
    avg_paragraph = sum(len(item) for item in paragraphs) / len(paragraphs)
    avg_sentence = (
        sum(len(item) for item in sentences) / len(sentences) if sentences else avg_paragraph
    )
    long_paragraphs = [item for item in paragraphs if len(item) > 220]
    short_paragraph_ratio = len([item for item in paragraphs if len(item) <= 160]) / len(
        paragraphs
    )
    if avg_paragraph <= 160:
        score += 12
        evidence.append(f"平均段落长度 {avg_paragraph:.0f} 字，适合移动端")
    elif avg_paragraph > 220:
        score -= 12
        evidence.append(f"平均段落长度 {avg_paragraph:.0f} 字偏长")
    if avg_sentence <= 45:
        score += 8
        evidence.append(f"平均句长 {avg_sentence:.0f} 字")
    elif avg_sentence > 65:
        score -= 10
        evidence.append(f"平均句长 {avg_sentence:.0f} 字偏长")
    if len(re.findall(r"^##\s+", content, re.MULTILINE)) >= 2:
        score += 8
        evidence.append("使用小标题分节，便于快速扫描")
    if short_paragraph_ratio >= 0.6:
        score += 5
    if long_paragraphs:
        score -= min(15, len(long_paragraphs) * 4)
        evidence.append(f"存在 {len(long_paragraphs)} 个超过 220 字的长段落")
    return max(0.0, min(100.0, score)), evidence


def evaluate_expression_style(
    content: str,
    *,
    article_type: str = "project_recommendation",
    platform: str = "wechat",
    author_profile: Any | None = None,
    target_audience: str = "",
) -> ExpressionStyleEvaluation:
    """评价文章表达风格；不以 Emoji 或口语词数量作为公众号判断依据。"""
    text = content or ""
    plain = _EMOJI_RE.sub("", text)
    emoji_count = len(_EMOJI_RE.findall(text))
    colloquial_count = sum(plain.count(marker) for marker in _COLLOQUIAL_MARKERS)
    over_counts: dict[str, int] = {}
    over_phrases: list[str] = []
    for label, pattern in _OVER_CONSERVATIVE_PATTERNS:
        count = _count_pattern(pattern, plain)
        if count:
            over_counts[label] = count
            over_phrases.append(f"{label}×{count}")
    over_conservative_count = sum(over_counts.values())
    research_terms_found = [term for term in _RESEARCH_REPORT_TERMS if term in plain]
    research_count = sum(plain.count(term) for term in research_terms_found)
    personal_pattern = re.compile(
        r"(我认为|我觉得|我的判断|我更|我会|笔者|个人观点|我推荐|我建议|我试用|我实际)"
    )
    personal_markers = sorted({match.group(0) for match in personal_pattern.finditer(plain)})
    scene_hits = [match.group(0) for match in _SCENE_RE.finditer(plain)]
    opinion_hits = [match.group(0) for match in _OPINION_RE.finditer(plain)]
    benefit_hits = [match.group(0) for match in _BENEFIT_RE.finditer(plain)]
    action_hits = [match.group(0) for match in _ACTION_RE.finditer(plain)]

    scene_score = 38 + min(45, len(scene_hits) * 12)
    if re.search(r"(场景|每天|当你|你是否|打开项目|工作流)", plain):
        scene_score += 8
    opinion_score = 35 + min(35, len(opinion_hits) * 12) + min(15, len(personal_markers) * 5)
    if re.search(r"(值得|不推荐|推荐|结论|建议)", plain):
        opinion_score += 10
    benefit_score = 40 + min(35, len(benefit_hits) * 10)
    if re.search(r"(读者|目标读者|帮你|让你)", plain):
        benefit_score += 8
    if target_audience and target_audience[:2] in plain:
        benefit_score += 5
    action_score = 35 + min(40, len(action_hits) * 12)
    if re.search(r"(安装|上手|步骤|第一步|命令|配置|运行)", plain):
        action_score += 8
    readability_score, readability_evidence = _readability_score(plain)
    conservative_score = max(0.0, 100.0 - over_conservative_count * 16)
    jargon_score = max(0.0, 100.0 - research_count * 14)
    personal_score = 30 + min(45, len(personal_markers) * 15)
    if isinstance(author_profile, dict):
        enabled = bool(author_profile.get("enabled", False))
        profile_tone = str(author_profile.get("tone") or "")
        opinion_expression = str(author_profile.get("opinion_expression") or "")
    else:
        enabled = bool(getattr(author_profile, "enabled", False))
        profile_tone = str(getattr(author_profile, "tone", "") or "")
        opinion_expression = str(getattr(author_profile, "opinion_expression", "") or "")
    if enabled and (profile_tone or opinion_expression):
        personal_score += 10
    if re.search(r"(我更推荐|我的判断|我认为|不适合|值得试|不建议)", plain):
        personal_score += 8

    dimensions = [
        _dimension(
            "scene_pain_point",
            "是否有场景痛点",
            scene_score,
            scene_hits,
            ["用一个具体使用场景/痛点开头，让读者马上对号入座"]
            if scene_score < 70
            else [],
        ),
        _dimension(
            "distinct_opinion",
            "是否有鲜明观点",
            opinion_score,
            opinion_hits,
            ["在结论处给出明确的推荐/不推荐判断与适用条件"]
            if opinion_score < 70
            else [],
        ),
        _dimension(
            "reader_benefit",
            "是否有明确读者收益",
            benefit_score,
            benefit_hits,
            ["直接说明读者读完能判断什么、能省下什么或能完成哪一步"]
            if benefit_score < 70
            else [],
        ),
        _dimension(
            "actionable_steps",
            "是否有实际操作步骤",
            action_score,
            action_hits,
            ["补充安装/启动/首次体验的最短命令或步骤"]
            if action_score < 70
            else [],
        ),
        _dimension(
            "readability",
            "可读性",
            readability_score,
            readability_evidence,
            ["缩短长段落并增加小标题，改善移动端阅读节奏"]
            if readability_score < 70
            else [],
        ),
        _dimension(
            "over_conservative_wording",
            "是否过度保守措辞",
            conservative_score,
            over_phrases,
            ["减少重复的“项目方声称/未独立验证/口径”免责声明，改为自然来源说明"]
            if conservative_score < 70
            else [],
        ),
        _dimension(
            "research_report_terminology",
            "是否充斥研究报告术语",
            jargon_score,
            [f"{term}×{plain.count(term)}" for term in research_terms_found],
            ["把“证据链/口径审查/可验证性”等报告词改成面向读者的判断与说明"]
            if jargon_score < 70
            else [],
        ),
        _dimension(
            "personal_voice",
            "是否具有作者个人表达",
            personal_score,
            personal_markers,
            ["加入作者自己的判断、取舍和适用建议，避免通篇客观转述"]
            if personal_score < 70
            else [],
        ),
    ]
    scores = {item.key: item.score for item in dimensions}
    overall = round(sum(scores.values()) / len(scores), 1)
    strengths = [item.label for item in dimensions if item.status == "strong"]
    risks = [item.label for item in dimensions if item.status == "weak"]
    suggestions = [
        suggestion
        for item in dimensions
        if item.status != "strong"
        for suggestion in item.suggestions[:1]
    ]
    summary = (
        f"表达风格评分 {overall}/100；优势：{'、'.join(strengths) or '暂无'}；"
        f"需关注：{'、'.join(risks) or '无'}；"
        "评价基于场景/观点/读者收益/实操步骤/可读性/保守措辞/报告术语/个人表达，"
        "不以 Emoji 或口语词数量判定公众号感。"
    )
    return ExpressionStyleEvaluation(
        article_type=article_type,
        platform=platform,
        target_profile="wechat_project_recommendation"
        if article_type == "project_recommendation" and platform == "wechat"
        else f"{platform}_{article_type}",
        overall_score=overall,
        dimensions=dimensions,
        scores=scores,
        strengths=strengths,
        risks=risks,
        suggestions=suggestions,
        over_conservative_count=over_conservative_count,
        over_conservative_phrases=over_phrases,
        research_report_term_count=research_count,
        research_report_terms=sorted(set(research_terms_found)),
        personal_voice_markers=personal_markers,
        emoji_count=emoji_count,
        colloquial_marker_count=colloquial_count,
        based_on_emoji_or_colloquial=False,
        method_note=(
            "评分基于场景痛点、鲜明观点、读者收益、实操步骤、可读性、过度保守措辞、"
            "研究报告术语与个人表达；Emoji/口语词只统计不参与加分。"
        ),
        summary=summary,
    )


evaluate_expression = evaluate_expression_style


def render_expression_guidance(
    article_type: str = "project_recommendation",
    platform: str = "wechat",
) -> str:
    if article_type == "project_recommendation" and platform == "wechat":
        return (
            "公众号项目推荐的表达要求：用具体使用场景/痛点开场；给出鲜明但不过度夸大的判断；"
            "明确读者读完能得到什么；提供可执行的体验/操作步骤；短段落、清晰小标题；"
            "减少重复免责声明与研究报告术语；保留作者个人表达。"
            "不能只靠增加 Emoji 或口语词来制造公众号感。"
        )
    return (
        "表达要求：围绕目标读者给出清晰判断、可执行步骤与具体价值，避免模板化与审稿报告口吻。"
    )


class ExpressionStyleEvaluator:
    def evaluate(
        self,
        content: str,
        *,
        article_type: str = "project_recommendation",
        platform: str = "wechat",
        author_profile: Any | None = None,
        target_audience: str = "",
    ) -> ExpressionStyleEvaluation:
        return evaluate_expression_style(
            content,
            article_type=article_type,
            platform=platform,
            author_profile=author_profile,
            target_audience=target_audience,
        )


# ---- 段落级编辑与 Diff ----


@dataclass
class ParagraphEditResult:
    content: str
    diffs: list[RevisionDiff] = field(default_factory=list)
    failed: list[RevisionDiff] = field(default_factory=list)
    changes: list[dict[str, str]] = field(default_factory=list)
    title: str = ""
    applied_count: int = 0
    # 结构保护结果：rolled_back=True 表示整批 Patch 被拒绝、content 仍是原文
    rolled_back: bool = False
    issues: list[dict[str, Any]] = field(default_factory=list)


def format_unified_diff(before: str, after: str) -> str:
    diff = difflib.unified_diff(
        (before or "").splitlines(),
        (after or "").splitlines(),
        fromfile="before",
        tofile="after",
        lineterm="",
    )
    return "\n".join(diff)


def build_revision_diffs(
    before_content: str,
    after_content: str,
    *,
    task: str = "",
    reason: str = "",
    accepted: bool = True,
    max_items: int = 40,
) -> list[RevisionDiff]:
    """按段落块比较修改前后内容，输出每条修改的 before/after Diff。"""
    before_blocks = split_blocks(before_content)
    after_blocks = split_blocks(after_content)
    if before_blocks == after_blocks:
        return []
    matcher = difflib.SequenceMatcher(a=before_blocks, b=after_blocks, autojunk=False)
    diffs: list[RevisionDiff] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        original = before_blocks[i1:i2]
        revised = after_blocks[j1:j2]
        if tag == "delete":
            for offset, block in enumerate(original):
                diffs.append(
                    _revision_diff(
                        task=task,
                        location=f"段落 {i1 + offset + 1}",
                        paragraph_index=i1 + offset + 1,
                        action="delete",
                        before=block,
                        after="",
                        accepted=accepted,
                        reason=reason or "删除重复/无效段落",
                    )
                )
        elif tag == "insert":
            for offset, block in enumerate(revised):
                diffs.append(
                    _revision_diff(
                        task=task,
                        location=f"段落 {i1 + offset + 1}",
                        paragraph_index=i1 + offset + 1,
                        action="insert",
                        before="",
                        after=block,
                        accepted=accepted,
                        reason=reason or "补充新的信息段落",
                    )
                )
        else:
            for offset in range(max(len(original), len(revised))):
                before_block = original[offset] if offset < len(original) else ""
                after_block = revised[offset] if offset < len(revised) else ""
                if before_block == after_block:
                    continue
                action = "rewrite"
                if before_block.startswith("#") or after_block.startswith("#"):
                    action = "rewrite_heading"
                elif "\n\n" in after_block or (
                    len(revised) > len(original) and offset == 0
                ):
                    action = "split"
                elif len(revised) < len(original):
                    action = "merge"
                location = _location_for_block(i1 + offset + 1, after_blocks, j1 + offset)
                diffs.append(
                    _revision_diff(
                        task=task,
                        location=location,
                        paragraph_index=i1 + offset + 1,
                        action=action,
                        before=before_block,
                        after=after_block,
                        accepted=accepted,
                        reason=reason or "按编辑任务调整该段落的表达与组织",
                    )
                )
        if len(diffs) >= max_items:
            break
    return diffs[:max_items]


def _location_for_block(index: int, blocks: list[str], block_index: int) -> str:
    section = "正文"
    if 0 <= block_index < len(blocks):
        for cursor in range(block_index, -1, -1):
            heading = re.match(r"^#{1,6}\s+(.+)$", blocks[cursor].strip())
            if heading:
                section = heading.group(1).strip()
                break
        block_text = blocks[block_index].strip()
        return f"《{section}》{block_text[:24]}"
    return f"段落 {index}"


def _revision_diff(
    *,
    task: str,
    location: str,
    paragraph_index: int,
    action: str,
    before: str,
    after: str,
    accepted: bool,
    reason: str,
) -> RevisionDiff:
    return RevisionDiff(
        diff_id="",
        task=task,
        location=location,
        paragraph_index=paragraph_index,
        action=action,
        before=before,
        after=after,
        changed=before != after,
        accepted=accepted,
        reason=reason,
        unified_diff=format_unified_diff(before, after),
    )


def _find_block_index(blocks: list[str], target: str, hint_index: int | None = None) -> int:
    needle = (target or "").strip()
    if needle:
        for index, block in enumerate(blocks):
            if block.strip() == needle:
                return index
        for index, block in enumerate(blocks):
            if needle in block:
                return index
    if hint_index is not None and 0 <= hint_index < len(blocks):
        return hint_index
    return -1


def _reorder_sections(blocks: list[str], section_order: list[str]) -> list[str]:
    if not section_order:
        return blocks
    sections: list[tuple[str, list[str]]] = []
    current_title: str | None = None
    current_blocks: list[str] = []
    for block in blocks:
        heading = re.match(r"^(#{1,6})\s+(.+)$", block.strip())
        if heading:
            if current_title is not None:
                sections.append((current_title, current_blocks))
            current_title = heading.group(2).strip()
            current_blocks = [block]
        else:
            current_blocks.append(block)
    if current_title is not None:
        sections.append((current_title, current_blocks))
    if not sections:
        return blocks
    by_title = {title: list(items) for title, items in sections}
    ordered: list[list[str]] = []
    used: set[str] = set()
    for wanted in section_order:
        for title, items in sections:
            if title in used:
                continue
            if wanted in title or title in wanted:
                ordered.append(list(items))
                used.add(title)
                break
    for title, items in sections:
        if title not in used:
            by_title[title] = list(items)
            ordered.append(by_title[title])
    return [block for section in ordered for block in section]


def _uses_paragraph_ids(edits: list[Any]) -> bool:
    """新协议：edits 带 paragraph_id（或 operation），交给安全 Patch 引擎处理。"""
    return any(
        isinstance(item, dict)
        and (
            str(item.get("paragraph_id") or "").strip()
            or str(item.get("operation") or "").strip()
        )
        for item in edits
    )


def _apply_structured_patch(
    before: str, payload: dict[str, Any], *, task: str
) -> ParagraphEditResult:
    """paragraph_id Patch → 段落 Diff/失败记录，结构失败时 content 保持原文。"""
    patch = apply_paragraph_patch(before, payload, task=task)
    diffs: list[RevisionDiff] = []
    failed: list[RevisionDiff] = []
    changes: list[dict[str, str]] = []
    for index, item in enumerate(patch.accepted, start=1):
        paragraph_id = str(item.get("paragraph_id") or "")
        location = paragraph_id or str(item.get("position") or f"段落 {index}")
        diffs.append(
            _revision_diff(
                task=task,
                location=location,
                paragraph_index=index,
                action=str(item.get("operation") or "replace"),
                before=str(item.get("before") or ""),
                after=str(item.get("after") or ""),
                accepted=True,
                reason=str(item.get("reason") or "按段落编辑"),
            )
        )
        changes.append(
            {
                "range": location,
                "location": location,
                "description": f"按段落编辑（{item.get('operation')}）",
                "reason": str(item.get("reason") or ""),
            }
        )
    for issue in patch.rejected:
        location = issue.paragraph_id or issue.location or "段落"
        failed.append(
            _revision_diff(
                task=task,
                location=location,
                paragraph_index=0,
                action=issue.code,
                before="",
                after="",
                accepted=False,
                reason=issue.message,
            )
        )
    return ParagraphEditResult(
        content=patch.content,
        diffs=diffs,
        failed=failed,
        changes=changes,
        title=str(payload.get("title") or "").strip()[:160],
        applied_count=len(diffs),
        rolled_back=patch.rolled_back,
        issues=[issue.to_dict() for issue in patch.issues],
    )


def apply_paragraph_edits(
    before_content: str,
    payload: dict[str, Any],
    *,
    task: str = "",
) -> ParagraphEditResult:
    """应用新编辑协议 edits（按段落/章节操作）；兼容旧 content 协议。"""
    before = (before_content or "").replace("\r\n", "\n")
    blocks = split_blocks(before)
    diffs: list[RevisionDiff] = []
    failed: list[RevisionDiff] = []
    changes: list[dict[str, str]] = []
    edits = payload.get("edits")
    if isinstance(edits, list) and _uses_paragraph_ids(edits):
        return _apply_structured_patch(before, payload, task=task)
    if isinstance(edits, list) and edits:
        current_blocks = list(blocks)
        for edit_index, raw_edit in enumerate(edits, start=1):
            if not isinstance(raw_edit, dict):
                continue
            action = str(raw_edit.get("action") or raw_edit.get("op") or "rewrite").strip().lower()
            reason = str(raw_edit.get("reason") or "").strip() or "按编辑任务修改段落"
            before_text = str(
                raw_edit.get("before")
                or raw_edit.get("original_text")
                or raw_edit.get("original")
                or raw_edit.get("old_text")
                or ""
            ).strip()
            after_text = str(
                raw_edit.get("after")
                or raw_edit.get("revised_text")
                or raw_edit.get("text")
                or raw_edit.get("new_text")
                or raw_edit.get("new_content")
                or ""
            ).strip()
            location = str(raw_edit.get("location") or raw_edit.get("range") or "").strip()
            hint = raw_edit.get("paragraph_index")
            hint_index = int(hint) - 1 if isinstance(hint, int) else None
            if action in {"no_change", "keep", "none"}:
                changes.append(
                    {
                        "range": location or "无改动",
                        "location": location or "无改动",
                        "description": "本任务无需修改正文",
                        "reason": reason or "当前内容已满足本任务要求",
                    }
                )
                continue
            if action in {"reorder_sections", "reorder"}:
                order = (
                    raw_edit.get("section_order")
                    or raw_edit.get("sections")
                    or raw_edit.get("order")
                    or []
                )
                if isinstance(order, str):
                    order = [item.strip() for item in re.split(r"[,，>→/]", order) if item.strip()]
                if not isinstance(order, list) or not order:
                    failed.append(
                        _revision_diff(
                            task=task,
                            location=location or "章节顺序",
                            paragraph_index=edit_index,
                            action="reorder",
                            before="\n".join(
                                re.sub(r"^#{1,6}\s+", "", block.strip())
                                for block in current_blocks
                                if block.strip().startswith("#")
                            ),
                            after="",
                            accepted=False,
                            reason="缺少 section_order，未应用章节重排",
                        )
                    )
                    continue
                old_order = [
                    re.sub(r"^#{1,6}\s+", "", block.strip())
                    for block in current_blocks
                    if block.strip().startswith("#")
                ]
                reordered = _reorder_sections(current_blocks, [str(item) for item in order])
                new_order = [
                    re.sub(r"^#{1,6}\s+", "", block.strip())
                    for block in reordered
                    if block.strip().startswith("#")
                ]
                if new_order != old_order:
                    diffs.append(
                        _revision_diff(
                            task=task,
                            location=location or "章节顺序",
                            paragraph_index=edit_index,
                            action="reorder",
                            before=" → ".join(old_order),
                            after=" → ".join(new_order),
                            accepted=True,
                            reason=reason,
                        )
                    )
                current_blocks = reordered
                changes.append(
                    {
                        "range": location or "章节顺序",
                        "location": location or "章节顺序",
                        "description": "调整章节顺序：" + " → ".join(new_order),
                        "reason": reason,
                    }
                )
                continue
            target_index = _find_block_index(current_blocks, before_text, hint_index)
            if target_index < 0 and after_text and not before_text:
                # 插入：放到 hint 或末尾
                insert_at = hint_index if hint_index is not None else len(current_blocks)
                insert_at = max(0, min(insert_at, len(current_blocks)))
                new_blocks = [
                    part.strip() for part in re.split(r"\n\s*\n+", after_text) if part.strip()
                ]
                current_blocks[insert_at:insert_at] = new_blocks
                diffs.append(
                    _revision_diff(
                        task=task,
                        location=location or f"段落 {insert_at + 1}",
                        paragraph_index=insert_at + 1,
                        action="insert",
                        before="",
                        after=after_text,
                        accepted=True,
                        reason=reason,
                    )
                )
                changes.append(
                    {
                        "range": location or f"段落 {insert_at + 1}",
                        "location": location or f"段落 {insert_at + 1}",
                        "description": "新增段落",
                        "reason": reason,
                    }
                )
                continue
            if target_index < 0 and action in {"merge", "merge_with_next", "merge_previous"} and before_text:
                before_parts = [
                    part.strip()
                    for part in re.split(r"\n\s*\n+", before_text)
                    if part.strip()
                ]
                if len(before_parts) > 1:
                    sequence_index = next(
                        (
                            index
                            for index in range(
                                0, len(current_blocks) - len(before_parts) + 1
                            )
                            if [
                                item.strip()
                                for item in current_blocks[index : index + len(before_parts)]
                            ]
                            == before_parts
                        ),
                        -1,
                    )
                    if sequence_index >= 0:
                        merged_text = after_text or " ".join(before_parts)
                        new_blocks = [
                            part.strip()
                            for part in re.split(r"\n\s*\n+", merged_text)
                            if part.strip()
                        ] or [merged_text]
                        current_blocks[sequence_index : sequence_index + len(before_parts)] = (
                            new_blocks
                        )
                        diffs.append(
                            _revision_diff(
                                task=task,
                                location=location or f"段落 {sequence_index + 1}",
                                paragraph_index=sequence_index + 1,
                                action="merge",
                                before=before_text,
                                after=merged_text,
                                accepted=True,
                                reason=reason,
                            )
                        )
                        changes.append(
                            {
                                "range": location or f"段落 {sequence_index + 1}",
                                "location": location or f"段落 {sequence_index + 1}",
                                "description": "合并重复段落",
                                "reason": reason,
                            }
                        )
                        continue
            if target_index < 0:
                failed.append(
                    _revision_diff(
                        task=task,
                        location=location or f"段落 {edit_index}",
                        paragraph_index=edit_index,
                        action="rewrite",
                        before=before_text,
                        after=after_text,
                        accepted=False,
                        reason="未找到需要修改的段落，局部跳过，不影响其他段落",
                    )
                )
                continue
            original_block = current_blocks[target_index]
            block_before = original_block
            if action in {"delete", "remove"}:
                current_blocks.pop(target_index)
                diffs.append(
                    _revision_diff(
                        task=task,
                        location=location or f"段落 {target_index + 1}",
                        paragraph_index=target_index + 1,
                        action="delete",
                        before=block_before,
                        after="",
                        accepted=True,
                        reason=reason,
                    )
                )
            elif action in {"merge", "merge_with_next", "merge_previous"}:
                if action == "merge_previous" and target_index > 0:
                    prev = current_blocks[target_index - 1]
                    merged = f"{prev}\n\n{after_text or block_before}".strip()
                    current_blocks[target_index - 1 : target_index + 1] = [merged]
                    block_before = f"{prev}\n\n{block_before}"
                    after_text = merged
                else:
                    next_block = (
                        current_blocks[target_index + 1]
                        if target_index + 1 < len(current_blocks)
                        else ""
                    )
                    merged = after_text or (
                        f"{block_before} {next_block}".strip() if next_block else block_before
                    )
                    end = target_index + 2 if next_block else target_index + 1
                    current_blocks[target_index:end] = [merged]
                    block_before = (
                        f"{block_before}\n\n{next_block}" if next_block else block_before
                    )
                    after_text = merged
                diffs.append(
                    _revision_diff(
                        task=task,
                        location=location or f"段落 {target_index + 1}",
                        paragraph_index=target_index + 1,
                        action="merge",
                        before=block_before,
                        after=after_text,
                        accepted=True,
                        reason=reason,
                    )
                )
            else:
                replacement = after_text if after_text else block_before
                new_blocks = [
                    part.strip()
                    for part in re.split(r"\n\s*\n+", replacement)
                    if part.strip()
                ] or [replacement]
                current_blocks[target_index : target_index + 1] = new_blocks
                split_action = "split" if len(new_blocks) > 1 else "rewrite"
                diffs.append(
                    _revision_diff(
                        task=task,
                        location=location or f"段落 {target_index + 1}",
                        paragraph_index=target_index + 1,
                        action=split_action,
                        before=block_before,
                        after=replacement,
                        accepted=True,
                        reason=reason,
                    )
                )
            changes.append(
                {
                    "range": location or f"段落 {target_index + 1}",
                    "location": location or f"段落 {target_index + 1}",
                    "description": f"按段落编辑（{action}）",
                    "reason": reason,
                }
            )
        content = join_blocks(current_blocks)
        title = str(payload.get("title") or "").strip()
        return ParagraphEditResult(
            content=content,
            diffs=diffs,
            failed=failed,
            changes=changes,
            title=title[:160],
            applied_count=len(diffs),
        )

    # 兼容旧协议：完整 content 返回，按段落生成 Diff
    raw_content = payload.get("content")
    if raw_content is None:
        raw_content = payload.get("revised_content")
    if not isinstance(raw_content, str) or not raw_content.strip():
        return ParagraphEditResult(content=before, title="", diffs=[], failed=[], changes=[])
    after = raw_content.strip()
    edited_ids, deleted_ids = changed_paragraph_ids(before, after)
    issues = validate_patch_structure(
        before, after, edited_ids=edited_ids, deleted_ids=deleted_ids
    )
    blockers = [item for item in issues if item.severity == "blocker"]
    if blockers:
        return ParagraphEditResult(
            content=before,
            diffs=[],
            failed=[
                _revision_diff(
                    task=task,
                    location=item.paragraph_id or "全文",
                    paragraph_index=0,
                    action="rejected_structural_change",
                    before="",
                    after="",
                    accepted=False,
                    reason=f"{item.code}: {item.message}",
                )
                for item in blockers
            ],
            changes=[],
            title=str(payload.get("title") or "").strip()[:160],
            applied_count=0,
            rolled_back=True,
            issues=[item.to_dict() for item in blockers],
        )
    diffs = build_revision_diffs(
        before,
        after,
        task=task,
        reason="按编辑任务修改正文",
    )
    return ParagraphEditResult(
        content=after,
        diffs=diffs,
        failed=[],
        changes=[],
        title=str(payload.get("title") or "").strip()[:160],
        applied_count=len(diffs),
        issues=[item.to_dict() for item in issues],
    )


class ClaimAttributionEngine:
    """Claim Attribution Engine 门面。"""

    def from_evidence(self, store: EvidenceStore | None) -> list[ClaimAttributionRecord]:
        return claims_from_evidence(store)

    def extract(
        self,
        content: str,
        store: EvidenceStore | None,
        *,
        sections: list[Any] | None = None,
    ) -> list[ClaimAttributionRecord]:
        return build_claim_attributions(content, store, sections=sections)

    def attribute(
        self,
        content: str,
        store: EvidenceStore | None,
        *,
        sections: list[Any] | None = None,
    ) -> list[ClaimAttributionRecord]:
        return build_claim_attributions(content, store, sections=sections)

    def build(
        self,
        content: str,
        store: EvidenceStore | None,
        *,
        sections: list[Any] | None = None,
    ) -> list[ClaimAttributionRecord]:
        return build_claim_attributions(content, store, sections=sections)

    def report(
        self,
        content: str,
        store: EvidenceStore | None,
        *,
        sections: list[Any] | None = None,
    ) -> ClaimAttributionReport:
        return build_claim_attribution_report(content, store, sections=sections)

    def refine(
        self,
        content: str,
        store: EvidenceStore | None = None,
        *,
        claims: list[ClaimAttributionRecord] | None = None,
    ) -> SourceQualificationResult:
        return refine_source_qualification(content, store, claims=claims)


class SourceQualificationEngine:
    """分层来源限定策略门面。"""

    def apply(
        self,
        content: str,
        store: EvidenceStore | None = None,
        *,
        claims: list[ClaimAttributionRecord] | None = None,
    ) -> SourceQualificationResult:
        return refine_source_qualification(content, store, claims=claims)

    def refine(
        self,
        content: str,
        store: EvidenceStore | None = None,
        *,
        claims: list[ClaimAttributionRecord] | None = None,
    ) -> SourceQualificationResult:
        return refine_source_qualification(content, store, claims=claims)


class ParagraphRevisionEngine:
    """段落级编辑与 Diff 记录门面。"""

    def apply(
        self,
        before_content: str,
        payload: dict[str, Any],
        *,
        task: str = "",
    ) -> ParagraphEditResult:
        return apply_paragraph_edits(before_content, payload, task=task)

    def apply_edits(
        self,
        before_content: str,
        payload: dict[str, Any],
        *,
        task: str = "",
    ) -> ParagraphEditResult:
        return apply_paragraph_edits(before_content, payload, task=task)

    def build_diffs(
        self,
        before_content: str,
        after_content: str,
        *,
        task: str = "",
        reason: str = "",
    ) -> list[RevisionDiff]:
        return build_revision_diffs(
            before_content, after_content, task=task, reason=reason
        )


ExpressionStyleEngine = ExpressionStyleEvaluator
SourceQualificationStrategy = SourceQualificationEngine
ParagraphEditor = ParagraphRevisionEngine
EditorialRevisionEngine = ParagraphRevisionEngine
build_claim_attribution = build_claim_attributions
build_claim_records = build_claim_attributions
build_duplicate_report = build_duplicate_viewpoint_report
build_paragraph_diffs = build_revision_diffs
apply_editorial_edits = apply_paragraph_edits
apply_source_qualification_strategy = refine_source_qualification
detect_repeated_viewpoints = detect_duplicate_viewpoints
evaluate_wechat_expression = evaluate_expression_style


class EditorialEngine:
    """Editorial Engine 统一门面（确定性能力，不调用 AI）。"""

    claim_attribution = ClaimAttributionEngine()
    duplicate_detector = DuplicateViewpointDetector()
    expression_evaluator = ExpressionStyleEvaluator()

    def build_claims(
        self,
        content: str,
        store: EvidenceStore | None,
        *,
        sections: list[Any] | None = None,
    ) -> list[ClaimAttributionRecord]:
        return build_claim_attributions(content, store, sections=sections)

    def refine_qualification(
        self,
        content: str,
        store: EvidenceStore | None = None,
        *,
        claims: list[ClaimAttributionRecord] | None = None,
    ) -> SourceQualificationResult:
        return refine_source_qualification(content, store, claims=claims)

    def detect_duplicates(self, content: str) -> DuplicateViewpointReport:
        return build_duplicate_viewpoint_report(content)

    def evaluate_expression(
        self,
        content: str,
        *,
        article_type: str = "project_recommendation",
        platform: str = "wechat",
        author_profile: Any | None = None,
        target_audience: str = "",
    ) -> ExpressionStyleEvaluation:
        return evaluate_expression_style(
            content,
            article_type=article_type,
            platform=platform,
            author_profile=author_profile,
            target_audience=target_audience,
        )

    def apply_edits(self, before_content: str, payload: dict[str, Any], *, task: str = "") -> ParagraphEditResult:
        return apply_paragraph_edits(before_content, payload, task=task)

    def revision_diffs(
        self,
        before_content: str,
        after_content: str,
        *,
        task: str = "",
        reason: str = "",
    ) -> list[RevisionDiff]:
        return build_revision_diffs(
            before_content,
            after_content,
            task=task,
            reason=reason,
        )
