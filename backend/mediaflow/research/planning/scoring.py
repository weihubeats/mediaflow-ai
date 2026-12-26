"""任务 C：研究问题驱动的源码模块评分。

评分综合：问题与文件内容相关性、真实核心符号、模块依赖/调用中心度、入口与调用关系、
测试文件关联、README 核心功能提及，以及通用核心源码目录先验。
保留文章类型的 module_budget 文件数上限，并新增文件数/字符数/证据条数上限，
全程确定性计算，不增加任何文本读取或模型 Token 开销。
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from mediaflow.evidence.models import EvidenceStore
from mediaflow.research.planning.context import module_for_path, tokens
from mediaflow.research.planning.models import ModuleScore, RepositoryResearchContext, ResearchQuestion
from mediaflow.research.strategy import ResearchStrategy

# 预算保护：文件数、单文件参与评分的字符数、总评分字符数与单任务候选上限
MAX_FILES_PER_MODULE = 8
MAX_CHARS_PER_FILE = 4000
MAX_TOTAL_SCORING_CHARS = 120000
MAX_FILES_PER_QUESTION = 4
MAX_EVIDENCE_IDS_PER_TASK = 6

_CORE_SOURCE_DIR_RE = re.compile(
    r"(?:^|/)(?:src|lib|app|pkg|core|internal|packages|crates|modules|runtime|engine|"
    r"compiler|validator|client|server)(?:/|$)",
    re.IGNORECASE,
)
_AUXILIARY_DIR_RE = re.compile(
    r"(?:^|/)(?:examples?|samples?|demos?|tests?|spec|specs|docs?|site|website|"
    r"scripts?|tools?|\.github|notebooks?|experimental|benchmarks?|fixtures?|"
    r"assets?|static|config|configs)(?:/|$)",
    re.IGNORECASE,
)
_TEST_DIR_RE = re.compile(r"(?:^|/)(?:tests?|spec|specs|fixtures?)(?:/|$)", re.IGNORECASE)
_ENTRY_NAME_RE = re.compile(
    r"(?:^|/)(?:main|index|app|cli|server|lib|mod|entry|bootstrap|__init__|run|start)"
    r"\.[A-Za-z0-9]+$",
    re.IGNORECASE,
)


def _is_core_source_module(key: str) -> bool:
    normalized = (key or "").strip().strip("/")
    if not normalized or _AUXILIARY_DIR_RE.search(normalized):
        return False
    return bool(_CORE_SOURCE_DIR_RE.search(normalized))


def _stem(path: str) -> str:
    return (path or "").rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()


@dataclass
class _FileRecord:
    path: str
    module: str
    category: str
    role: str
    language: str
    symbols: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    tokens: set[str] = field(default_factory=set)
    content: str = ""
    char_count: int = 0

    @property
    def is_test(self) -> bool:
        return self.category == "test" or bool(_TEST_DIR_RE.search(self.path))

    @property
    def is_entry(self) -> bool:
        return self.role == "entry" or bool(_ENTRY_NAME_RE.search(self.path))

    @property
    def is_auxiliary(self) -> bool:
        return bool(_AUXILIARY_DIR_RE.search(self.path))


@dataclass
class _ModuleRecord:
    module: str
    files: list[str] = field(default_factory=list)
    symbols: set[str] = field(default_factory=set)
    calls: set[str] = field(default_factory=set)
    tokens: set[str] = field(default_factory=set)
    evidence_ids: list[str] = field(default_factory=list)
    source_count: int = 0
    test_count: int = 0
    is_entry: bool = False
    is_core: bool = False
    is_auxiliary: bool = False


class ModuleIndex:
    """从研究上下文与证据仓库构建的确定性模块索引。"""

    def __init__(self, context: RepositoryResearchContext, store: EvidenceStore):
        self.context = context
        self.files: dict[str, _FileRecord] = {}
        self.modules: dict[str, _ModuleRecord] = {}
        self.incoming_refs: dict[str, set[str]] = defaultdict(set)
        self.entry_modules: set[str] = set()
        self.test_associations: dict[str, set[str]] = defaultdict(set)
        self.readme_tokens = tokens(" ".join(context.readme_claims[: _MAX_README_CLAIMS_FOR_SCORE]))
        self._build(context, store)

    def _build(self, context: RepositoryResearchContext, store: EvidenceStore) -> None:
        by_path: dict[str, list[Any]] = defaultdict(list)
        for item in store.items:
            path = (item.file_path or "").strip().lstrip("/")
            if path:
                by_path[path].append(item)
        budget = MAX_TOTAL_SCORING_CHARS
        for path in context.sampled_files[:240]:
            module = context.file_modules.get(path) or module_for_path(path)
            record = _FileRecord(
                path=path,
                module=module,
                category=context.file_categories.get(path, "source"),
                role=context.file_roles.get(path, ""),
                language=context.file_languages.get(path, ""),
                symbols=list(dict.fromkeys(context.symbols_by_file.get(path, [])))[:_MAX_SYMBOLS],
                calls=list(dict.fromkeys(context.calls_by_file.get(path, [])))[:24],
                imports=list(dict.fromkeys(context.imports_by_file.get(path, [])))[:24],
            )
            for item in by_path.get(path, []):
                if item.evidence_id not in record.evidence_ids:
                    record.evidence_ids.append(item.evidence_id)
                if budget > 0 and item.content:
                    piece = item.content[: min(MAX_CHARS_PER_FILE, budget)]
                    record.content += ("\n" if record.content else "") + piece
                    budget -= len(piece)
            record.char_count = min(len(record.content), MAX_CHARS_PER_FILE)
            record.tokens = tokens(
                f"{path} {' '.join(record.symbols[:_MAX_SYMBOLS])} "
                f"{' '.join(record.calls[:12])} {record.content[:1000]}"
            )
            self.files[path] = record
            mod = self.modules.setdefault(
                module,
                _ModuleRecord(
                    module=module,
                    is_core=_is_core_source_module(module),
                    is_auxiliary=bool(_AUXILIARY_DIR_RE.search(module)),
                ),
            )
            mod.files.append(path)
            mod.symbols.update(record.symbols)
            mod.calls.update(record.calls)
            mod.tokens.update(record.tokens)
            for eid in record.evidence_ids:
                if eid not in mod.evidence_ids:
                    mod.evidence_ids.append(eid)
            if record.is_test:
                mod.test_count += 1
            elif record.category in ("source", "config", "dependency", "benchmark"):
                mod.source_count += 1
            if record.is_entry:
                mod.is_entry = True
                self.entry_modules.add(module)

        # 入口文件可能只出现在 repository.structure 声明中，未必有采样正文
        for path in context.entry_files:
            module = context.file_modules.get(path) or module_for_path(path)
            self.entry_modules.add(module)
            if module in self.modules:
                self.modules[module].is_entry = True

        self._build_relations()

    def _build_relations(self) -> None:
        path_by_stem: dict[str, list[str]] = defaultdict(list)
        symbol_to_files: dict[str, set[str]] = defaultdict(set)
        for path, record in self.files.items():
            path_by_stem[_stem(path)].append(path)
            for symbol in record.symbols:
                symbol_to_files[symbol.lower()].add(path)

        for source_path, record in self.files.items():
            refs = [str(name).strip().lower() for name in [*record.calls, *record.imports]]
            referenced_modules: set[str] = set()
            for ref in refs:
                if not ref:
                    continue
                for symbol_path in symbol_to_files.get(ref, set()):
                    if symbol_path != source_path:
                        referenced_modules.add(self.files[symbol_path].module)
                ref_stem = _stem(ref)
                if ref_stem and ref_stem in path_by_stem:
                    for candidate in path_by_stem[ref_stem]:
                        if candidate != source_path:
                            referenced_modules.add(self.files[candidate].module)
            for target_module in referenced_modules:
                self.incoming_refs[target_module].add(record.module)

        # 测试与源码关联：文件名词干、符号名与路径模块重叠
        source_files = [r for r in self.files.values() if not r.is_test and not r.is_auxiliary]
        for test_path, test_record in self.files.items():
            if not test_record.is_test:
                continue
            test_stem = _stem(test_path)
            for src in source_files:
                shared_symbols = len(set(s.lower() for s in src.symbols) & set(s.lower() for s in test_record.symbols))
                if (
                    (test_stem and (test_stem in _stem(src.path) or _stem(src.path) in test_stem))
                    or shared_symbols >= 1
                    or src.module == test_record.module
                ):
                    self.test_associations[src.module].add(test_path)


_MAX_README_CLAIMS_FOR_SCORE = 24
_MAX_SYMBOLS = 24


def _idf_weights(index: ModuleIndex) -> dict[str, float]:
    total = max(1, len(index.modules))
    df: Counter[str] = Counter()
    for mod in index.modules.values():
        for token in mod.tokens:
            df[token] += 1
    return {token: math.log(1 + total / (1 + count)) for token, count in df.items()}


def _score_module_for_question(
    question: ResearchQuestion,
    module: _ModuleRecord,
    index: ModuleIndex,
    idf: dict[str, float],
) -> ModuleScore:
    question_tokens = tokens(
        f"{question.research_question} {' '.join(question.anchors)} {question.label}"
    )
    anchor_exact = {anchor.lower() for anchor in question.anchors if len(anchor) >= 3}
    relevance = 0.0
    for token in question_tokens & module.tokens:
        relevance += idf.get(token, 1.0)
    relevance /= max(1.0, math.sqrt(max(1, len(question_tokens))))
    path_tokens = tokens(" ".join(module.files))
    relevance += len(question_tokens & path_tokens) * 0.45

    matched_symbols = sorted(
        symbol
        for symbol in module.symbols
        if symbol.lower() in anchor_exact
        or any(token in symbol.lower() for token in question_tokens if len(token) >= 4)
    )[:8]
    symbol_evidence = min(3.0, len(matched_symbols) * 0.9)
    if any(symbol.lower() in anchor_exact for symbol in matched_symbols):
        symbol_evidence += 1.0

    dependency_centrality = min(1.6, len(index.incoming_refs.get(module.module, set())) * 0.4)
    dependency_centrality += min(0.8, len(module.calls) * 0.05)

    entry_relationship = 0.0
    if module.is_entry:
        entry_relationship = 1.2
    elif index.entry_modules & index.incoming_refs.get(module.module, set()):
        entry_relationship = 0.8

    associated_tests = index.test_associations.get(module.module, set())
    test_association = min(1.2, len(associated_tests) * 0.4)
    if "test_evidence" in question.required_evidence_types and (module.test_count or associated_tests):
        test_association += 1.0
    elif module.test_count:
        test_association += 0.2

    readme_mention = 0.0
    if index.readme_tokens:
        readme_mention = min(1.0, len(index.readme_tokens & module.tokens) * 0.2)

    core_prior = 0.0
    if module.is_core:
        core_prior = 0.8
    elif module.is_auxiliary:
        # 仅当问题显式指向该辅助目录时才免除惩罚（例如教程要求阅读示例）
        explicitly_anchored = any(mod in " ".join(question.anchors).lower() for mod in module.files)
        core_prior = 0.0 if explicitly_anchored else -0.6
    elif module.source_count:
        core_prior = 0.3

    total = (
        relevance * 2.2
        + symbol_evidence
        + dependency_centrality
        + entry_relationship
        + test_association
        + readme_mention
        + core_prior
    )
    reasons: list[str] = []
    if matched_symbols:
        reasons.append("命中真实符号：" + "、".join(matched_symbols[:3]))
    if relevance > 0.5:
        reasons.append("问题内容与模块文本相关")
    if index.incoming_refs.get(module.module):
        reasons.append("存在跨模块调用/依赖")
    if module.is_entry:
        reasons.append("入口文件")
    if associated_tests or module.test_count:
        reasons.append("存在关联测试")
    if readme_mention >= 0.4:
        reasons.append("与 README 核心内容重叠")
    return ModuleScore(
        module=module.module,
        total=round(total, 3),
        question_relevance=round(relevance, 3),
        symbol_evidence=round(symbol_evidence, 3),
        dependency_centrality=round(dependency_centrality, 3),
        entry_relationship=round(entry_relationship, 3),
        test_association=round(test_association, 3),
        readme_mention=round(readme_mention, 3),
        core_prior=round(core_prior, 3),
        files=list(module.files)[:MAX_FILES_PER_MODULE],
        matched_symbols=matched_symbols,
        reasons=reasons[:5],
    )


def score_modules_for_questions(
    index: ModuleIndex,
    questions: list[ResearchQuestion],
) -> dict[str, dict[str, ModuleScore]]:
    """返回 {question.key: {module: ModuleScore}}，保留每个问题的独立评分明细。"""
    if not index.modules or not questions:
        return {}
    idf = _idf_weights(index)
    result: dict[str, dict[str, ModuleScore]] = {}
    for question in questions:
        scores = {
            module: _score_module_for_question(question, record, index, idf)
            for module, record in index.modules.items()
        }
        result[question.key] = scores
    return result


def select_modules_for_questions(
    index: ModuleIndex,
    questions: list[ResearchQuestion],
    strategy: ResearchStrategy,
    *,
    scores: dict[str, dict[str, ModuleScore]] | None = None,
) -> list[str]:
    """按问题覆盖度选模块，保留 module_budget 上限与核心源码目录保底。"""
    if not index.modules:
        return []
    detail = scores if scores is not None else score_modules_for_questions(index, questions)
    aggregated: dict[str, float] = {module: 0.0 for module in index.modules}
    for per_question in detail.values():
        ranked = sorted(per_question.values(), key=lambda item: -item.total)
        for rank, score in enumerate(ranked):
            aggregated[score.module] += score.total if rank == 0 else score.total * 0.3
    all_ranked = sorted(
        aggregated.items(),
        key=lambda pair: (-pair[1], -len(index.modules[pair[0]].files), pair[0]),
    )
    budget = max(1, strategy.module_budget)
    selected = [module for module, _score in all_ranked[:budget]]
    # 与既有回归一致：预算内必须保底纳入通用核心源码目录（存在时）
    if not any(_is_core_source_module(module) for module in selected):
        for module, _score in all_ranked:
            if _is_core_source_module(module):
                selected[-1] = module
                break
    return selected


def rank_candidate_files(
    question: ResearchQuestion,
    index: ModuleIndex,
    selected_modules: list[str],
    *,
    per_question_scores: dict[str, ModuleScore] | None = None,
    max_files: int = MAX_FILES_PER_QUESTION,
) -> list[str]:
    """在已选模块内按与问题的相关性排序候选文件（带文件数与预算保护）。"""
    allowed = set(selected_modules)
    question_tokens = tokens(
        f"{question.research_question} {' '.join(question.anchors)} {question.label}"
    )
    anchor_exact = {anchor.lower() for anchor in question.anchors if len(anchor) >= 3}
    scored: list[tuple[float, str]] = []
    for path, record in index.files.items():
        if record.module not in allowed or not record.evidence_ids:
            continue
        score = 0.0
        if record.char_count > MAX_CHARS_PER_FILE:
            continue
        score += len(question_tokens & record.tokens) * 0.7
        score += sum(1.0 for sym in record.symbols if sym.lower() in anchor_exact)
        if path.lower() in anchor_exact:
            score += 3.0
        if record.is_entry:
            score += 0.6
        if record.is_auxiliary and path.lower() not in anchor_exact:
            score -= 1.5
        if "test_evidence" in question.required_evidence_types and record.is_test:
            score += 1.2
        if per_question_scores is not None and record.module in per_question_scores:
            score += per_question_scores[record.module].total * 0.2
        scored.append((score, path))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    top_score = scored[0][0] if scored else 0.0
    # 只保留与当前问题明显相关的文件，避免所有任务共享同一份「全模块文件列表」
    threshold = max(0.6, top_score * 0.45)
    picked = [path for score, path in scored if score >= threshold][:max_files]
    if not picked:
        picked = [path for _score, path in scored[: max(1, min(max_files, 2))]]
    return picked
