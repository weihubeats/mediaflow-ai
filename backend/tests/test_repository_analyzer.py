"""RepositoryAnalyzer：树过滤 / 分类评分 / 采样限额。"""

from __future__ import annotations

from mediaflow.sources.github.analyzer import (
    DEFAULT_LIMITS,
    RepositoryAnalyzer,
    TreeFile,
    classify,
    importance_score,
)
from mediaflow.sources.github.sampler import make_readme_record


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
    analyzer = RepositoryAnalyzer(limits={"max_source_files": 3, "max_files_per_module": 3})
    files = [
        TreeFile(path=f"src/mod_{i}.py", size=1000, category="source", module="src", importance=i)
        for i in range(10)
    ]
    plan = analyzer.plan(files)
    sources = [item for item in plan if item.category == "source"]
    assert len(sources) == 3
    assert sources[0].importance == 9  # 重要性排序
    assert all(item.allocated_budget > 0 for item in sources)
    assert all(item.reason for item in sources)


def test_readme_record_budget_and_truncation():
    analyzer = RepositoryAnalyzer(limits={"readme_max_chars": 100})
    record = make_readme_record(
        raw_text="x" * 500,
        kept_text="x" * 100,
        original_size=500,
        limits=analyzer.limits,
    )
    assert record.status == "truncated"
    assert record.allocated_budget == 100
    assert record.original_size == 500
    assert record.original_chars == 500
    assert record.fetched_chars == 500
    assert record.kept_chars == 100
    assert record.truncation_strategy == "head_truncate"
    assert record.usable is True


def test_total_budget_cap_and_zero_budget_files():
    analyzer = RepositoryAnalyzer(
        limits={
            "source_file_max_chars": 10000,
            "max_total_chars": 1000,
            "min_file_budget_chars": 100,
        }
    )
    files = [
        TreeFile(
            path=f"pkg{i}/mod.py",
            size=900,
            category="source",
            module=f"pkg{i}",
            language="Python",
            importance=1.0,
        )
        for i in range(5)
    ]
    plan = analyzer.plan(files, available_chars=250)
    assert sum(item.allocated_budget for item in plan) <= 250
    assert any(item.allocated_budget == 0 for item in plan)
    assert all(item.allocated_budget >= 0 for item in plan)


def test_plan_discovers_entry_modules_and_tests():
    analyzer = RepositoryAnalyzer()
    files = analyzer.analyze_tree(
        _tree(
            [
                ("src-tauri/src/main.rs", 2000),
                ("crates/core/src/lib.rs", 3000),
                ("crates/core/src/indexer.rs", 5000),
                ("crates/ui/src/lib.rs", 2500),
                ("crates/parser/src/lib.rs", 2200),
                ("tests/test_indexer.rs", 1200),
                ("package.json", 300),
                ("Cargo.toml", 400),
                ("docs/architecture.md", 800),
            ]
        )
    )
    profile = analyzer.detect_profile(files)
    assert profile.project_type == "tauri_hybrid"
    structure = analyzer.discover_structure(files, profile)
    assert structure["counts"]["entry_files"] >= 2
    assert any(m["name"] == "crates/core" for m in structure["modules"])
    plan = analyzer.plan(files, structure)
    paths = {item.path for item in plan}
    assert "src-tauri/src/main.rs" in paths
    assert "crates/core/src/indexer.rs" in paths
    assert "tests/test_indexer.rs" in paths
    assert any(item.category == "test" for item in plan)
    assert any(item.category == "dependency" for item in plan)
    assert any(item.category == "doc" for item in plan)
    assert all(item.allocated_budget > 0 for item in plan)


def test_defaults_match_spec():
    assert DEFAULT_LIMITS["readme_max_chars"] == 30000
    assert DEFAULT_LIMITS["source_file_max_chars"] == 12000
    assert DEFAULT_LIMITS["max_source_files"] == 20
