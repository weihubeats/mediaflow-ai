"""研究主题识别与任务规划验收：上下文、动态问题、问题驱动模块评分与覆盖审计。"""

from __future__ import annotations

from typing import Any

import pytest

from mediaflow.evidence import extract_evidence
from mediaflow.generation.context import StageInputView
from mediaflow.generation.schemas import ArticleType, TaskConfig
from mediaflow.generation.stages.planning import ResearchAnalysisStage
from mediaflow.materials.models import MaterialBundle, MaterialCollection, MaterialFile
from mediaflow.research import (
    build_research_plan,
    build_research_tasks,
    render_research_context,
    render_research_tasks,
    strategy_for_article_type,
)
from mediaflow.research.models import ResearchTask
from mediaflow.research.planning import (
    ModuleIndex,
    build_repository_context,
    derive_research_questions,
)


def _file(
    path: str,
    content: str,
    *,
    category: str = "source",
    role: str = "core_module",
    language: str = "Python",
    symbols: list[str] | None = None,
    calls: list[str] | None = None,
) -> MaterialFile:
    parts = path.split("/")
    module = "/".join(parts[:2]) if len(parts) > 2 else parts[0]
    return MaterialFile(
        path=path,
        category=category,
        role=role,
        module=module,
        language=language,
        status="sampled",
        content=content,
        allocated_budget=max(len(content), 1),
        fetched_chars=len(content),
        kept_chars=len(content),
        truncation_strategy="none",
        line_count=len(content.splitlines()),
        symbols=[
            {"name": name, "text": content, "calls": calls or [], "importance": 2.0}
            for name in (symbols or [])
        ],
    )


def _bundle(
    *,
    repo: str,
    readme: str,
    files: list[MaterialFile],
    stacks: list[str],
    description: str = "",
    entry_files: list[str] | None = None,
) -> MaterialBundle:
    summary = {
        "planned_files": len(files),
        "sampled_files": len(files),
        "sampled_source_files": sum(1 for f in files if f.category == "source"),
        "sampled_test_files": sum(1 for f in files if f.category == "test"),
        "total_source_files": len(files) + 2,
        "tests_discovered": sum(1 for f in files if f.category == "test"),
        "entry_files": len(entry_files or []),
        "tree_truncated": False,
    }
    return MaterialBundle(
        source_id=f"src-{repo.replace('/', '-')}",
        title=repo,
        url=f"https://github.com/{repo}",
        source_type="github",
        description=description,
        content=readme,
        markdown_content=readme,
        files=files,
        repository={
            "project_type": "library",
            "stacks": stacks,
            "structure": {
                "entry_files": [{"path": p} for p in (entry_files or [])],
                "counts": {"source_files": len(files)},
            },
            "sampling": {"summary": summary},
        },
    )


def _materials(
    bundle: MaterialBundle,
    *,
    article_type: ArticleType = ArticleType.DEEP_ANALYSIS,
    content_goal: str = "",
    target_audience: str = "开发者",
    custom_instruction: str = "",
) -> tuple[MaterialCollection, Any, Any]:
    collection = MaterialCollection(bundles=[bundle])
    store = extract_evidence(collection)
    config = TaskConfig(
        manual_text="素材",
        article_type=article_type,
        content_goal=content_goal,
        target_audience=target_audience,
        custom_instruction=custom_instruction,
        target_words=1000,
    )
    return collection, store, config


# ---- 场景 1：TypeChat 类项目，不同研究主题选中不同模块 ----

_TYPCHAT_README = """# TypeChat Demo
## Features
- TypeScript types define the response schema
- Prompt construction from type definitions
- JSON response validation and repair on error
- Model adapter for chat completion
"""


def _typechat_bundle() -> MaterialBundle:
    files = [
        _file(
            "src/types/schema.ts",
            "export interface Mail { address: string; body: string }\n"
            "export function createTypeSchema(t: any) { return t }\n",
            language="TypeScript",
            symbols=["Mail", "createTypeSchema"],
        ),
        _file(
            "src/prompt/builder.ts",
            "export function createPrompt(schema: string, input: string) { "
            "return `Return JSON matching ${schema}: ${input}` }\n",
            language="TypeScript",
            symbols=["createPrompt"],
        ),
        _file(
            "src/validator/json.ts",
            "export function validateInstance<T>(json: string, schema: any): T { return JSON.parse(json) }\n"
            "export function repairText(text: string, error: string) { return text }\n",
            language="TypeScript",
            symbols=["validateInstance", "repairText"],
            calls=["createPrompt"],
        ),
        _file(
            "src/model/openai.ts",
            "export interface Model { complete(prompt: string): Promise<string> }\n",
            language="TypeScript",
            symbols=["Model", "complete"],
        ),
        _file(
            "tests/validator.test.ts",
            "test('validateInstance rejects invalid json', () => { "
            "expect(() => validateInstance('bad', {})).toThrow() })\n",
            category="test",
            role="test",
            language="TypeScript",
            symbols=["validateInstance"],
        ),
        _file(
            "examples/demo.ts",
            "const x = createPrompt('schema', 'hello')\n",
            category="source",
            role="example",
            language="TypeScript",
            symbols=["demo"],
        ),
    ]
    return _bundle(
        repo="demo/typechat",
        readme=_TYPCHAT_README,
        description="Type-driven LLM responses",
        files=files,
        stacks=["typescript", "node"],
        entry_files=["src/index.ts"],
    )


@pytest.mark.parametrize(
    ("goal", "expected_key", "expected_anchor"),
    [
        ("研究 TypeScript 类型定义与 Schema 生成", "type_schema_contract", "createTypeSchema"),
        ("研究 Prompt 构建与模型调用", "prompt_model_integration", "createPrompt"),
        ("研究响应校验与错误修复机制", "parsing_validation", "validateInstance"),
    ],
)
def test_typechat_topics_generate_distinct_questions_and_modules(
    goal: str, expected_key: str, expected_anchor: str
) -> None:
    bundle = _typechat_bundle()
    collection, store, config = _materials(
        bundle,
        article_type=ArticleType.PROJECT_INTRODUCTION,  # module_budget = 3
        content_goal=goal,
    )
    plan = build_research_plan(
        store,
        strategy_for_article_type(config.article_type.value),
        collection=collection,
        config=config,
    )
    assert plan.questions
    assert plan.questions[0].key == expected_key
    assert any(expected_anchor in q.research_question for q in plan.questions[:3])
    assert all(q.anchors for q in plan.questions)
    assert plan.context.has_source_code and plan.context.has_tests
    assert "typescript" in " ".join(plan.context.tech_stack).lower()
    assert plan.context.entry_files
    assert len(plan.selected_modules) <= strategy_for_article_type("project_introduction").module_budget
    assert all(task.research_question and task.candidate_files for task in plan.tasks)
    assert all(task.expected_findings for task in plan.tasks)


def test_typechat_different_topics_change_question_ranking_and_candidate_files() -> None:
    bundle = _typechat_bundle()
    collection, store, _ = _materials(bundle, article_type=ArticleType.PROJECT_INTRODUCTION)
    strategy = strategy_for_article_type("project_introduction")
    questions_by_goal: dict[str, list[str]] = {}
    files_by_goal: dict[str, tuple[str, ...]] = {}
    for goal in (
        "研究 TypeScript 类型定义与 Schema 生成",
        "研究 Prompt 构建与模型调用",
        "研究响应校验与错误修复机制",
    ):
        config = TaskConfig(manual_text="素材", content_goal=goal, target_audience="开发者")
        plan = build_research_plan(store, strategy, collection=collection, config=config)
        questions_by_goal[goal] = [q.key for q in plan.questions]
        files_by_goal[goal] = tuple(plan.tasks[2].candidate_files)
    assert len({tuple(v[:2]) for v in questions_by_goal.values()}) == 3
    assert len(set(files_by_goal.values())) >= 2


# ---- 场景 2：普通 Python 项目 ----

def test_python_project_questions_bind_real_symbols_and_tests() -> None:
    readme = """# PyCache
## Features
- SQLite backed LRU cache with transaction support
- CLI to inspect cache entries
"""
    files = [
        _file(
            "src/storage.py",
            "class SQLiteStore:\n    def write(self, key, value):\n"
            "        return self.conn.execute('INSERT INTO cache VALUES (?, ?)', (key, value))\n"
            "    def query(self, key):\n"
            "        return self.conn.execute('SELECT * FROM cache WHERE key = ?', (key,))\n",
            language="Python",
            symbols=["SQLiteStore", "write", "query"],
        ),
        _file(
            "src/index.py",
            "from src.storage import SQLiteStore\n\ndef main():\n    return SQLiteStore().write('a', 'b')\n",
            language="Python",
            role="entry",
            symbols=["main"],
            calls=["SQLiteStore", "write"],
        ),
        _file(
            "tests/test_storage.py",
            "def test_write_and_query():\n    assert SQLiteStore().query('a') is None\n",
            category="test",
            role="test",
            language="Python",
            symbols=["test_write_and_query"],
        ),
        _file(
            "pyproject.toml",
            '[project]\nname = "pycache"\ndependencies = ["sqlite-utils", "click"]\n',
            category="dependency",
            role="dependency",
            language="TOML",
        ),
    ]
    bundle = _bundle(
        repo="demo/pycache",
        readme=readme,
        files=files,
        stacks=["python"],
        description="SQLite cache library",
        entry_files=["src/index.py"],
    )
    collection, store, config = _materials(
        bundle,
        article_type=ArticleType.DEEP_ANALYSIS,
        content_goal="数据如何写入、索引如何组织、查询如何执行",
    )
    plan = build_research_plan(
        store,
        strategy_for_article_type(config.article_type.value),
        collection=collection,
        config=config,
    )
    context_text = render_research_context(plan.context)
    assert "Python" in context_text or "python" in context_text.lower()
    assert "pyproject.toml" in context_text or "sqlite-utils" in context_text
    assert any("SQLiteStore" in q.research_question for q in plan.questions)
    assert any("test_storage.py" in q.research_question for q in plan.questions)
    assert "src/storage" in plan.selected_modules or "src" in plan.selected_modules
    assert any(task.coverage_status == "covered" for task in plan.tasks)


# ---- 场景 3：Rust 多模块项目 ----

def test_rust_multimodule_project_uses_crate_modules_and_error_semantics() -> None:
    readme = """# RustRouter
## Features
- Tokio async runtime with concurrent request dispatch
- Result based error handling and typed traits
"""
    files = [
        _file(
            "crates/router/src/lib.rs",
            "pub trait Route { fn handle(&self) -> Result<(), Error>; }\n"
            "pub async fn dispatch<R: Route>(r: R) -> Result<(), Error> { r.handle() }\n",
            language="Rust",
            symbols=["Route", "dispatch"],
            calls=["handle"],
        ),
        _file(
            "crates/router/src/error.rs",
            "#[derive(Debug)]\npub enum Error { Timeout, InvalidRequest }\n",
            language="Rust",
            symbols=["Error", "Timeout"],
        ),
        _file(
            "crates/storage/src/wal.rs",
            "pub fn append_wal(entry: &[u8]) -> Result<(), Error> { Ok(()) }\n",
            language="Rust",
            symbols=["append_wal"],
        ),
        _file(
            "crates/storage/src/index.rs",
            "pub struct Index { keys: Vec<String> }\nimpl Index { pub fn query(&self) {} }\n",
            language="Rust",
            symbols=["Index", "query"],
        ),
        _file(
            "Cargo.toml",
            '[dependencies]\ntokio = "1"\nserde = "1"\n',
            category="dependency",
            role="dependency",
            language="TOML",
        ),
        _file(
            "crates/router/tests/dispatch.rs",
            "#[test]\nfn dispatch_ok() { assert!(dispatch(FakeRoute).is_ok()) }\n",
            category="test",
            role="test",
            language="Rust",
            symbols=["dispatch_ok"],
        ),
    ]
    bundle = _bundle(
        repo="demo/rustrouter",
        readme=readme,
        files=files,
        stacks=["rust"],
        description="Async router in Rust",
        entry_files=["crates/router/src/lib.rs"],
    )
    collection, store, config = _materials(
        bundle,
        article_type=ArticleType.DEEP_ANALYSIS,
        content_goal="并发调度、错误处理与索引实现",
    )
    plan = build_research_plan(
        store,
        strategy_for_article_type("deep_analysis"),
        collection=collection,
        config=config,
    )
    assert any("crates/" in module for module in plan.selected_modules)
    assert any("tokio" in plan.context.dependencies for _ in [1])
    assert any("async" in q.key or "error" in q.key or "state" in q.key for q in plan.questions[:4])
    assert any("dispatch" in q.research_question or "append_wal" in q.research_question for q in plan.questions)
    assert any("crates/router/tests/dispatch.rs" in q.research_question for q in plan.questions)


# ---- 场景 4：只有 README，缺少源码 ----

async def test_readme_only_project_records_gaps_and_never_fabricates_source() -> None:
    readme = """# DocsOnly
## Features
- Supports distributed transactions
- Claims sub-millisecond latency
"""
    bundle = _bundle(
        repo="demo/docsonly",
        readme=readme,
        files=[],
        stacks=["python"],
        description="Docs only",
    )
    collection, store, config = _materials(
        bundle, article_type=ArticleType.DEEP_ANALYSIS, content_goal="事务与并发实现"
    )
    plan = build_research_plan(
        store,
        strategy_for_article_type("deep_analysis"),
        collection=collection,
        config=config,
    )
    assert plan.context.has_source_code is False
    assert plan.questions and all(q.official_only for q in plan.questions)
    assert all("官方声称" in q.research_question for q in plan.questions)
    assert any(audit.status == "missing" for audit in plan.coverage)
    assert plan.gaps
    assert any("禁止模型自行补写事实" in gap.action for gap in plan.gaps)

    class Runtime:
        calls: list[tuple[str, dict]] = []

        async def complete_json(self, prompt_key: str, variables: dict):
            self.calls.append((prompt_key, dict(variables)))
            return {"findings": [], "unknowns": []}, None

    runtime = Runtime()
    inputs = StageInputView(
        {
            "task_config": config,
            "evidence_store": store,
            "source_collection": collection,
        }
    )
    report = await ResearchAnalysisStage().run(inputs, runtime)
    assert report.status.value == "degraded"
    assert runtime.calls == []
    tasks_text = runtime.calls[0][1]["research_tasks_text"] if runtime.calls else render_research_tasks(plan.tasks)
    assert "禁止补写事实" in tasks_text or "禁止模型自行补写事实" in tasks_text
    assert any(gap.gap_id.startswith("gap-task-") for gap in report.gaps)


# ---- 场景 5：大型多语言仓库（预算保护与差异化） ----

def test_large_multilingual_repo_respects_budgets_and_stays_deterministic() -> None:
    readme = """# PolyMono
## Features
- Rust core engine with FFI bindings
- TypeScript SDK and Python client
- SQLite storage and async task queue
"""
    files: list[MaterialFile] = []
    for i in range(12):
        files.append(
            _file(
                f"crates/core/src/module_{i}.rs",
                f"pub struct Engine{i}; impl Engine{i} {{ pub fn query(&self) {{}} }}\n" + "fn helper() {}\n" * 12,
                language="Rust",
                symbols=[f"Engine{i}", "query"],
            )
        )
    for i in range(8):
        files.append(
            _file(
                f"packages/sdk/src/client_{i}.ts",
                f"export function createPrompt{i}(schema: string) {{ return schema }}\n" + "const x = 1\n" * 8,
                language="TypeScript",
                symbols=[f"createPrompt{i}"],
            )
        )
    for i in range(8):
        files.append(
            _file(
                f"src/py/adapter_{i}.py",
                f"def validate_instance_{i}(data): return data\n" + "x = 1\n" * 8,
                language="Python",
                symbols=[f"validate_instance_{i}"],
            )
        )
    files.append(
        _file(
            "tests/test_core.py",
            "def test_query(): assert Engine0().query() is None\n",
            category="test",
            role="test",
            language="Python",
            symbols=["test_query"],
        )
    )
    files.append(
        _file(
            "Cargo.toml",
            '[dependencies]\ntokio = "1"\nrusqlite = "0.30"\n',
            category="dependency",
            role="dependency",
            language="TOML",
        )
    )
    bundle = _bundle(
        repo="demo/polymono",
        readme=readme,
        files=files,
        stacks=["rust", "typescript", "python"],
        description="Polyglot monorepo",
        entry_files=["crates/core/src/lib.rs", "src/py/main.py"],
    )
    collection, store, config = _materials(
        bundle,
        article_type=ArticleType.DEEP_ANALYSIS,
        content_goal="Rust 核心引擎的查询与 TypeScript SDK Prompt 机制",
    )
    strategy = strategy_for_article_type("deep_analysis")
    plan = build_research_plan(store, strategy, collection=collection, config=config)
    assert len(plan.selected_modules) <= strategy.module_budget
    assert all(
        len(task.candidate_files) <= 4 and len(task.candidate_evidence_ids) <= 6
        for task in plan.tasks
    )
    assert len(plan.questions) <= 8
    assert {"rust", "typescript", "python"} <= {s.lower() for s in plan.context.tech_stack}
    snapshot = (
        tuple(plan.selected_modules),
        tuple(q.key for q in plan.questions),
        tuple(tuple(t.candidate_files) for t in plan.tasks),
    )
    plan_again = build_research_plan(store, strategy, collection=collection, config=config)
    assert snapshot == (
        tuple(plan_again.selected_modules),
        tuple(q.key for q in plan_again.questions),
        tuple(tuple(t.candidate_files) for t in plan_again.tasks),
    )


# ---- 兼容与架构约束 ----

def test_research_task_new_fields_have_defaults_and_article_types_preserved() -> None:
    legacy = ResearchTask.model_validate(
        {"task_id": "task-1", "area": "implementation", "question": "旧问题"}
    )
    assert legacy.research_question == ""
    assert legacy.candidate_files == []
    assert legacy.required_evidence_types == []
    assert legacy.unresolved_questions == []

    bundle = _typechat_bundle()
    collection, store, _ = _materials(bundle, content_goal="类型定义与校验")
    recommendation = build_research_plan(
        store, strategy_for_article_type("project_recommendation"), collection=collection
    )
    deep = build_research_plan(
        store, strategy_for_article_type("deep_analysis"), collection=collection
    )
    assert recommendation.selected_modules != deep.selected_modules or len(
        deep.selected_modules
    ) > len(recommendation.selected_modules)
    assert {t.area for t in recommendation.tasks} != {t.area for t in deep.tasks}
    assert any(t.evidence_policy == "documentation" for t in recommendation.tasks)
    assert all(t.evidence_policy != "documentation" for t in deep.tasks[:3])
    # 兼容旧调用入口
    legacy_tasks = build_research_tasks(store, strategy_for_article_type("deep_analysis"), topic_text="TypeScript")
    assert legacy_tasks and all(t.research_question for t in legacy_tasks)


def test_stage_input_snapshot_compacts_source_collection_without_raw_content() -> None:
    from mediaflow.generation.context import PipelineState, build_input_view
    from mediaflow.generation.stages.planning import ResearchAnalysisStage

    bundle = _typechat_bundle()
    collection, store, config = _materials(bundle)
    state = PipelineState(task_config=config, source_collection=collection, evidence_store=store)
    view = build_input_view(
        state, ResearchAnalysisStage.reads, ResearchAnalysisStage.optional_reads
    )
    assert view.source_collection == collection
    snapshot = view.snapshot()
    assert "source_collection" in snapshot
    assert "content" not in str(snapshot["source_collection"])
    assert snapshot["source_collection"]["bundles"][0]["file_count"] == len(bundle.files)
    # 旧产物缺少 source_collection 时仍可恢复研究阶段
    legacy_state = PipelineState(task_config=config, evidence_store=store)
    legacy_view = build_input_view(
        legacy_state, ResearchAnalysisStage.reads, ResearchAnalysisStage.optional_reads
    )
    assert "source_collection" not in legacy_view.as_dict()


def test_context_reuses_evidence_store_without_material_collection() -> None:
    bundle = _typechat_bundle()
    collection, store, _ = _materials(bundle)
    context = build_repository_context(store)
    assert context.repo_name == "demo/typechat"
    assert "typescript" in " ".join(context.tech_stack).lower()
    assert context.has_tests
    assert "src/validator/json.ts" in context.symbols_by_file
    assert "validateInstance" in context.symbols_by_file["src/validator/json.ts"]
    index = ModuleIndex(context, store)
    questions = derive_research_questions(context, strategy_for_article_type("deep_analysis"))
    assert questions and index.modules
