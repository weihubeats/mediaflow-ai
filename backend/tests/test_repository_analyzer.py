"""RepositoryAnalyzer：树过滤 / 分类评分 / 采样限额。"""

from __future__ import annotations

from mediaflow.sources.github.analyzer import (
    DEFAULT_LIMITS,
    RepositoryAnalyzer,
    TreeFile,
    classify,
    importance_score,
)


def _tree(files: list[tuple[str, int]]) -> dict:
    return {"tree": [{"type": "blob", "path": p, "size": s} for p, s in files], "truncated": False}


def test_analyze_filters_noise():
    analyzer = RepositoryAnalyzer()
    files = analyzer.analyze_tree(_tree([
        ("src/main.py", 4000),
        ("node_modules/lib/index.js", 2000),
        ("dist/bundle.min.js", 500000),
        ("build/out.o", 9000),
        (".git/HEAD", 10),
        ("assets/logo.png", 3000),
        ("tests/test_app.py", 1000),
    ]))
    paths = [f.path for f in files]
    assert "src/main.py" in paths
    assert "tests/test_app.py" in paths
    assert "node_modules/lib/index.js" not in paths
    assert "dist/bundle.min.js" not in paths
    assert "assets/logo.png" not in paths  # 图片扩展被过滤
    assert analyzer.tree_stats["excluded"] >= 4


def test_classify_categories():
    assert classify("package.json") == "dependency"
    assert classify("pyproject.toml") == "dependency"
    assert classify("README.md") == "doc"
    assert classify("docs/architecture.md") == "doc"
    assert classify("Dockerfile") == "config"
    assert classify("src/engine.py") == "source"


def test_importance_prefers_entry_and_core():
    entry = importance_score("src/main.py", 4000, ("Python",))
    random = importance_score("src/utils/misc_helper.py", 4000, ("Python",))
    test = importance_score("tests/test_main.py", 4000, ("Python",))
    wrong_lang = importance_score("src/main.py", 4000, ("Rust",))
    assert entry > random > test
    assert wrong_lang < entry


def test_sampling_limits_enforced():
    analyzer = RepositoryAnalyzer(limits={"max_source_files": 3})
    files = [TreeFile(path=f"src/mod_{i}.py", size=1000, category="source", importance=i) for i in range(10)]
    plan = analyzer.plan(files)
    assert len(plan["source"]) == 3
    assert plan["source"][0].importance == 9  # 重要性排序


def test_truncate_readme_cap():
    analyzer = RepositoryAnalyzer(limits={"readme_max_chars": 100, "max_total_chars": 1_000_000})
    result = analyzer.truncate("README.md", "readme", "x" * 500)
    assert result.truncated
    assert result.content.startswith("x" * 100)
    assert result.chars == 125  # 100 截断 + 换行 2 + 截断说明 23


def test_total_budget_cap():
    analyzer = RepositoryAnalyzer(limits={"source_file_max_chars": 10000, "max_total_chars": 1000})
    analyzer.reset_budget()
    analyzer.truncate("a.py", "source", "x" * 900)
    second = analyzer.truncate("b.py", "source", "x" * 900)
    assert analyzer.total_chars <= 1000 + len("…（截断）") * 2 + 60
    assert second.truncated


def test_defaults_match_spec():
    assert DEFAULT_LIMITS["readme_max_chars"] == 30000
    assert DEFAULT_LIMITS["source_file_max_chars"] == 12000
    assert DEFAULT_LIMITS["max_source_files"] == 20
