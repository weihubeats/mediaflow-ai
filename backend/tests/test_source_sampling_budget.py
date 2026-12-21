"""Task 4：GitHub 源码采样与上下文预算。

覆盖：
1. README 与源码预算分开配置，源码预留最低可用额度；
2. 预算耗尽直接跳过，不创建 0 字符空壳证据；
3. 空内容 / 跳过文件不进入 evidence_index；
4. 每个文件记录原始/采集/截断长度与跳过原因；
5. 符号切片优先保留完整函数/类（不被文件头部截断）；
6. 章节级检索能找到相关实现；
7. Provider 端到端采集诊断（成功率 / 预算分配 / 截断与空文件清单）。
"""

from __future__ import annotations

import httpx
import respx

from mediaflow.pipeline.section_evidence import build_section_evidence_index
from mediaflow.sources.github.analysis import RepositoryAnalysisBuilder
from mediaflow.sources.github.analyzer import (
    DEFAULT_LIMITS,
    SKIP_BUDGET_EXHAUSTED,
    SKIP_EMPTY_CONTENT,
    SKIP_FILE_TOO_LARGE,
    RepositoryAnalyzer,
    SampledFile,
)
from mediaflow.sources.github.provider import GitHubProvider
from mediaflow.sources.github.symbol_slicing import slice_source

# ---------------------------------------------------------------------------
# 一、预算分配
# ---------------------------------------------------------------------------


def test_readme_and_source_budget_are_separate_with_reserve():
    analyzer = RepositoryAnalyzer(limits={
        "readme_max_chars": 5000,
        "max_total_chars": 6000,
        "min_source_budget_chars": 4000,
        "source_file_max_chars": 1000,
    })
    # README 很长，但源码必须预留 4000
    readme = analyzer.truncate("README.md", "readme", "R" * 5000)
    assert readme is not None
    assert analyzer.readme_pool == 2000  # min(5000, 6000-4000)
    assert readme.content.startswith("R" * 2000)  # 正文受 readme 池约束
    assert analyzer.readme_chars <= 2030  # 含截断说明
    assert analyzer.source_reserve == 4000
    assert analyzer.source_pool >= 4000

    # 源码池仍可继续采集
    first = analyzer.truncate("src/a.py", "source", "x" * 800)
    assert first is not None and first.collected
    assert analyzer.source_chars > 0


def test_budget_exhausted_returns_none_not_zero_shell():
    analyzer = RepositoryAnalyzer(limits={
        "max_total_chars": 500,
        "min_source_budget_chars": 200,
        "source_file_max_chars": 400,
    })
    # 连续采集直到预算耗尽
    results = []
    for i in range(20):
        results.append(analyzer.truncate(f"src/m{i}.py", "source", "y" * 300))
    # 绝不产生 0 字符空壳：结果只能是 None 或带正文的 SampledFile
    for item in results:
        if item is not None:
            assert item.content.strip()
            assert item.chars > 0
    assert any(item is None for item in results), "预算耗尽后应返回 None 跳过"
    # 跳过的文件用 skipped 标记，不算成功采集
    skipped = analyzer.skipped("src/x.py", "source", SKIP_BUDGET_EXHAUSTED, original_chars=300)
    assert skipped.status == "skipped"
    assert not skipped.collected
    assert skipped.skip_reason == SKIP_BUDGET_EXHAUSTED
    assert skipped.original_chars == 300


def test_empty_content_is_skipped_and_not_collected():
    analyzer = RepositoryAnalyzer()
    assert analyzer.truncate("src/empty.py", "source", "") is None
    assert analyzer.truncate("src/blank.py", "source", "   \n\n  ") is None
    skipped = analyzer.skipped("src/empty.py", "source", SKIP_EMPTY_CONTENT)
    assert not skipped.collected


def test_sampled_file_records_lengths():
    analyzer = RepositoryAnalyzer(limits={"source_file_max_chars": 100, "max_total_chars": 100000})
    sf = analyzer.truncate("src/a.py", "source", "z" * 500)
    assert sf is not None
    assert sf.original_chars == 500
    assert sf.omitted_chars == 400
    assert sf.truncated is True
    assert sf.status == "truncated"
    assert sf.chars > 100  # 含截断说明


def test_defaults_have_source_reserve():
    assert DEFAULT_LIMITS["min_source_budget_chars"] > 0


# ---------------------------------------------------------------------------
# 二、空内容不进入 evidence_index
# ---------------------------------------------------------------------------


def _build_analysis(sampled: list[SampledFile]) -> dict:
    builder = RepositoryAnalysisBuilder(
        repo_info={"full_name": "o/r", "description": "d", "default_branch": "main"},
        readme_text="",
        sampled_files=sampled,
        languages={"Python": 100},
        releases=[], commits=[], issues=[],
        doc_files=[f for f in sampled if f.category == "doc"],
        images=[], tree_stats={},
    )
    return builder.build()


def test_empty_and_skipped_files_not_in_evidence_index():
    good = SampledFile(
        path="src/core.py", category="source",
        content="def run():\n    return 1\n", chars=24,
        original_chars=24, status="sampled",
    )
    empty = SampledFile(path="src/empty.py", category="source", content="", chars=0,
                        original_chars=0, status="skipped", skip_reason=SKIP_EMPTY_CONTENT)
    shell = SampledFile(
        path="src/shell.py", category="source",
        content="…（截断：原文件 500 字符，限额 0）", chars=20,
        original_chars=500, omitted_chars=500, status="truncated", truncated=True,
    )
    analysis = _build_analysis([good, empty, shell])
    paths = [item["path"] for item in analysis["evidence_index"]]
    assert "src/core.py" in paths
    assert "src/empty.py" not in paths
    assert "src/shell.py" not in paths
    # sampling.files 仍保留采集可追溯字段
    by_path = {f["path"]: f for f in analysis["sampling"]["files"]}
    assert by_path["src/empty.py"]["status"] == "skipped"
    assert by_path["src/empty.py"]["skip_reason"] == SKIP_EMPTY_CONTENT


# ---------------------------------------------------------------------------
# 三、符号切片：优先保留完整函数/类，而非文件头部
# ---------------------------------------------------------------------------


def _big_python_file() -> str:
    lines = ["import os", "import json", ""]
    # 大量填充函数占满文件头部
    for i in range(30):
        lines += [
            f"def helper_{i}(value):",
            f"    return value + {i}",
            "",
        ]
    # 关键实现放在文件尾部（远超头部预算）
    lines += [
        "class CacheEngine:",
        "    def __init__(self):",
        "        self.store = {}",
        "",
        "    def get(self, key):",
        "        return self.store.get(key)",
        "",
        "    def put(self, key, value):",
        "        self.store[key] = value",
        "",
        "def calculate_cache(key, value):",
        "    engine = CacheEngine()",
        "    engine.put(key, value)",
        "    return engine.get(key)",
    ]
    return "\n".join(lines)


def test_symbol_slicing_keeps_complete_key_function_beyond_head():
    content = _big_python_file()
    result = slice_source(content, "src/cache.py", max_chars=700)
    assert result["sliced"] is True
    assert "calculate_cache" in result["text"]
    assert "CacheEngine" in result["text"]
    # 保留完整函数体，不在函数中间截断
    assert "engine.put(key, value)" in result["text"]
    assert "return engine.get(key)" in result["text"]
    # 记录真实行号
    names = {s["name"]: s for s in result["symbols"]}
    assert "calculate_cache" in names
    assert names["calculate_cache"]["line_start"] > 60
    # 未采纳的填充函数被省略并记录
    assert result["omitted_chars"] > 0


def test_symbol_slicing_keeps_config_dependencies():
    content = "import httpx\nfrom pathlib import Path\n\n\ndef run():\n    return 1\n"
    result = slice_source(content, "src/main.py", max_chars=2000)
    assert "import httpx" in result["text"]


# ---------------------------------------------------------------------------
# 四、章节级检索能找到相关实现
# ---------------------------------------------------------------------------


def test_section_level_retrieval_finds_relevant_implementation():
    content = _big_python_file()
    sliced = slice_source(content, "src/cache.py", max_chars=3000)
    symbols = sliced["symbols"]
    sampled = [SampledFile(
        path="src/cache.py", category="source",
        content=sliced["text"], chars=len(sliced["text"]),
        original_chars=len(content), status="sampled", symbols=symbols,
    )]
    analysis = _build_analysis(sampled)
    index = build_section_evidence_index(analysis)
    assert index is not None

    selection = index.select_for_section(
        {
            "section_id": "s1",
            "title": "缓存引擎如何实现",
            "purpose": "解释 CacheEngine 的 get/put 缓存机制",
            "key_points": ["缓存读写", "calculate_cache"],
        },
        budget=6000,
        per_evidence_chars=2400,
    )
    assert selection is not None
    assert selection.injected, "章节级检索应注入相关源码证据"
    injected_paths = selection.injected_paths
    assert "src/cache.py" in injected_paths
    joined = "\n".join(item.excerpt for item in selection.injected)
    assert "CacheEngine" in joined or "calculate_cache" in joined


# ---------------------------------------------------------------------------
# 五、Provider 端到端：长 README + 多源码 + 预算不足
# ---------------------------------------------------------------------------


def _mock_repo(empty_path: str, huge_path: str, source_count: int):
    repo_api = "https://api.github.com/repos/o/r"
    raw_base = "https://raw.githubusercontent.com/o/r/main"

    tree = [{"type": "blob", "path": "README.md", "size": 5000}]
    for i in range(source_count):
        tree.append({"type": "blob", "path": f"src/mod_{i}.py", "size": 1000})
    tree.append({"type": "blob", "path": empty_path, "size": 0})
    tree.append({"type": "blob", "path": huge_path, "size": 50000})

    respx.get(repo_api).mock(return_value=httpx.Response(200, json={
        "full_name": "o/r", "description": "d", "stargazers_count": 1,
        "forks_count": 0, "language": "Python", "default_branch": "main",
        "topics": [], "license": {"name": "MIT"}, "homepage": "",
        "created_at": "2026-01-01T00:00:00Z", "pushed_at": "2026-11-01T00:00:00Z",
        "open_issues_count": 0,
    }))
    respx.get(f"{repo_api}/languages").mock(return_value=httpx.Response(200, json={"Python": 9000}))
    respx.get(f"{repo_api}/git/trees/main?recursive=1").mock(
        return_value=httpx.Response(200, json={"truncated": False, "tree": tree})
    )
    respx.get(f"{repo_api}/readme").mock(
        return_value=httpx.Response(200, content=("README " * 900).encode())
    )
    for i in range(source_count):
        respx.get(f"{raw_base}/src/mod_{i}.py").mock(
            return_value=httpx.Response(200, content=("def fn():\n    return 1\n" * 40).encode())
        )
    respx.get(f"{raw_base}/{empty_path}").mock(return_value=httpx.Response(200, content=b""))
    respx.get(f"{raw_base}/{huge_path}").mock(return_value=httpx.Response(200, content=b"x" * 100))
    respx.get(f"{repo_api}/releases?per_page=3").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{repo_api}/commits?per_page=3").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{repo_api}/issues?per_page=3&state=open&sort=comments").mock(
        return_value=httpx.Response(200, json=[])
    )


@respx.mock
async def test_provider_budget_tight_skips_empty_and_records_diagnostics():
    _mock_repo(empty_path="src/empty.py", huge_path="src/huge.py", source_count=10)
    provider = GitHubProvider()
    doc = await provider.fetch(
        "https://github.com/o/r",
        options={
            "readme_max_chars": 2000,
            "source_file_max_chars": 400,
            "max_source_files": 20,
            "max_total_chars": 2500,
            "min_source_budget_chars": 1200,
            "max_file_size_bytes": 10000,
        },
    )
    diag = doc.metadata["collection_diagnostics"]
    analysis = doc.metadata["analysis"]

    # 1) 采集成功率 < 100%，且预算分配分池
    assert diag["success_rate"] < 1.0
    assert diag["budget"]["readme_pool"] == 1300  # min(2000, 2500-1200)
    assert diag["budget"]["source_reserve"] == 1200

    # 2) 空文件与超大文件被明确跳过
    empty_paths = {item["path"] for item in diag["empty_files"]}
    assert "src/empty.py" in empty_paths
    skipped_reasons = {item["path"]: item["reason"] for item in diag["skipped_files_detail"]}
    assert skipped_reasons.get("src/huge.py") == SKIP_FILE_TOO_LARGE

    # 3) 预算耗尽后直接跳过（存在 budget_exhausted 记录）
    assert any(r == SKIP_BUDGET_EXHAUSTED for r in skipped_reasons.values())

    # 4) 绝不出现 0 字符空壳作为成功采集
    for item in analysis["sampling"]["files"]:
        if item["status"] != "skipped":
            assert item["chars"] > 0
            assert str(item.get("content") or "").strip()

    # 5) 空内容文件不进入 evidence_index
    evidence_paths = {item["path"] for item in analysis["evidence_index"]}
    assert "src/empty.py" not in evidence_paths
    assert "src/huge.py" not in evidence_paths

    # 6) 截断文件记录原始/采集/省略长度
    assert diag["truncated_files"], "应记录被截断的文件长度"
    for item in diag["truncated_files"]:
        assert item["original_chars"] >= item["kept_chars"] >= 0
        assert item["omitted_chars"] >= 0
