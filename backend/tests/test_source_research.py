"""GitHub 源码研究测试：确定性源码解析、研究任务回答校验、管线注入与最终文章发现。

重点验证：
- 7 个研究维度可从源码中得到模块/符号/调用链/测试/扩展点与 README 声称核验；
- 按文章选题动态选择模块，不要求分析全部文件；
- README 声称与源码实现/测试验证/未知严格区分；
- 模型回答必须有真实源码路径 + 行号 + 逐字摘录，伪造证据会被剔除并降级未知；
- 研究报告输出独立发现，最终文章 Prompt/正文包含来自源码的技术发现。
"""

from __future__ import annotations

import json

from mediaflow.pipeline.research import (
    build_research_facts,
    enrich_analysis_with_research,
    render_research_findings,
    validate_research_output,
)
from mediaflow.sources.github.analysis import RepositoryAnalysisBuilder
from mediaflow.sources.github.analyzer import SampledFile
from mediaflow.sources.github.research import (
    RESEARCH_AREAS,
    select_research_modules,
)
from tests.test_context_diagnostics import _add_github_source
from tests.test_pipeline import _wait_run_status

README = """# Demo Cache

Demo project.

## Features

- 支持插件系统
- 使用 LRU 缓存加速读取
- 支持分布式缓存节点

## Performance

- 缓存读取性能提升 50%

## Limitations

- 目前不支持持久化到磁盘
"""

CACHE_PY = """import collections


class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.order = collections.OrderedDict()

    def get(self, key):
        return self.order.get(key)

    def put(self, key, value):
        if key not in self.order and len(self.order) >= self.capacity:
            self.order.popitem(last=False)
        self.order[key] = value
"""

PLUGIN_PY = """class PluginRegistry:
    def __init__(self):
        self.plugins = {}

    def register_plugin(self, name, plugin):
        self.plugins[name] = plugin
"""

ENGINE_PY = """from src.cache import LRUCache


def run_cache(keys):
    cache = LRUCache(16)
    return [cache.get(key) for key in keys]
"""

TEST_CACHE_PY = """from src.cache import LRUCache


def test_cache_put_get():
    cache = LRUCache(2)
    cache.put("a", 1)
    assert cache.get("a") == 1
"""

BENCH_CACHE_PY = """from src.cache import LRUCache


def benchmark_cache_read():
    cache = LRUCache(4)
    # benchmark 读取延迟 12 ms
    return cache.get("a")
"""


def _sampled_files() -> list[SampledFile]:
    return [
        SampledFile(path="src/cache.py", category="source", content=CACHE_PY, chars=len(CACHE_PY)),
        SampledFile(path="src/plugin.py", category="source", content=PLUGIN_PY, chars=len(PLUGIN_PY)),
        SampledFile(path="src/engine.py", category="source", content=ENGINE_PY, chars=len(ENGINE_PY)),
        SampledFile(path="tests/test_cache.py", category="source", content=TEST_CACHE_PY, chars=len(TEST_CACHE_PY)),
        SampledFile(path="tests/bench_cache.py", category="source", content=BENCH_CACHE_PY, chars=len(BENCH_CACHE_PY)),
    ]


def _analysis() -> dict:
    repo = {
        "full_name": "o/cache-demo",
        "description": "cache demo",
        "stargazers_count": 120,
        "forks_count": 7,
        "language": "Python",
        "default_branch": "main",
        "license": {"name": "MIT"},
        "topics": ["cache"],
        "homepage": "",
        "created_at": "2025-01-01T00:00:00Z",
        "pushed_at": "2026-11-01T00:00:00Z",
        "open_issues_count": 2,
    }
    return RepositoryAnalysisBuilder(
        repo_info=repo,
        readme_text=README,
        sampled_files=_sampled_files(),
        languages={"Python": 9000},
        releases=[{"tag_name": "v1.0.0", "published_at": "2026-01-01T00:00:00Z"}],
        commits=[{"sha": "abc1234", "commit": {"message": "feat: add cache"}}],
        issues=[{"number": 3, "title": "cache eviction edge case"}],
        doc_files=[],
        images=[],
        tree_stats={"files": 5},
        sections=[],
        commit_sha="abc1234",
        repo_url="https://github.com/o/cache-demo",
        branch="main",
    ).build()


def test_research_report_splits_seven_areas_and_verifies_readme_claims():
    research = _analysis()["research"]
    assert {area["key"] for area in research["areas"]} == {area["key"] for area in RESEARCH_AREAS}
    assert len(RESEARCH_AREAS) == 7
    assert research["coverage"]["sampled_source_files"] == 5
    assert research["coverage"]["analyzed_symbols"] >= 5
    assert research["coverage"]["call_edges"] >= 1

    claims = {claim["text"]: claim for claim in research["readme_claims"]}
    assert claims["使用 LRU 缓存加速读取"]["verification_status"] == "source_verified"
    assert claims["支持插件系统"]["verification_status"] == "source_verified"
    assert claims["支持分布式缓存节点"]["verification_status"] == "readme_only"
    assert claims["缓存读取性能提升 50%"]["verification_status"] == "readme_only"
    # README 性能声称没有 Benchmark 数字对应，不能标成 test_verified
    assert research["coverage"]["readme_claims_unverified"] >= 2

    # 输出独立发现：调用链/设计信号/测试或 README 差异，而不是简单列功能
    statements = [item["statement"] for item in research["findings"]]
    assert any("调用链" in statement for statement in statements)
    assert any("缓存" in statement or "LRU" in statement for statement in statements)
    assert all(item.get("evidence") for item in research["findings"])
    # 性能/测试维度没有 benchmark 数字时必须标注未知
    perf = next(area for area in research["areas"] if area["key"] == "performance_tests")
    assert perf["status"] != "source_supported"
    assert any("Benchmark" in item or "性能" in item for item in perf["unknowns"])


def test_dynamic_module_selection_follows_topic_not_all_modules():
    research = _analysis()["research"]
    modules = research["modules"]
    perf_selected = select_research_modules(modules, "评估 LRU 缓存读取性能与 benchmark", limit=2)
    plugin_selected = select_research_modules(modules, "分析插件扩展 hook 机制", limit=2)
    assert [item["path"] for item in perf_selected]
    assert "src/cache.py" in [item["path"] for item in perf_selected]
    assert "src/plugin.py" in [item["path"] for item in plugin_selected]
    assert {item["path"] for item in perf_selected} != {item["path"] for item in plugin_selected}
    # 不要求每篇文章都分析全部模块
    assert len(perf_selected) < len(modules)
    assert len(plugin_selected) < len(modules)


def test_research_validation_rejects_fake_evidence_and_readme_as_source():
    analysis = _analysis()
    enriched, base = enrich_analysis_with_research(analysis, topic_text="缓存实现")
    assert base.get("tasks")
    task = next(item for item in base["tasks"] if item["area"] == "core_modules")
    data = {
        "answers": [
            {
                "task_id": task["task_id"],
                "answer": "LRUCache 使用 OrderedDict 保存缓存项",
                "category": "source_implementation",
                "confidence": 0.9,
                "evidence": [{
                    "path": "src/cache.py",
                    "line_start": 4,
                    "line_end": 8,
                    "symbol": "LRUCache",
                    "excerpt": "class LRUCache:",
                }],
            },
            {
                "task_id": "task-2",
                "answer": "源码实现了 100 万条缓存并发能力",
                "category": "source_implementation",
                "evidence": [{
                    "path": "src/fake.py",
                    "line_start": 1,
                    "line_end": 2,
                    "excerpt": "def fake(): pass",
                }],
            },
        ],
        "findings": [
            {
                "finding_id": "bad-finding",
                "area": "core_modules",
                "statement": "README 功能完全实现",
                "why_it_matters": "说明功能完整",
                "evidence": [{"path": "README.md", "line_start": 1, "line_end": 1, "excerpt": "Demo"}],
            },
            {
                "finding_id": "good-finding",
                "area": "core_modules",
                "statement": "LRUCache.get 直接返回 OrderedDict 中的值，没有 TTL/过期检查",
                "why_it_matters": "缓存命中路径与过期语义不同，影响正确性判断",
                "evidence": [{
                    "path": "src/cache.py",
                    "line_start": 10,
                    "line_end": 12,
                    "symbol": "get",
                    "excerpt": "def get(self, key):\n        return self.order.get(key)",
                }],
            },
        ],
        "unknowns": ["未验证分布式缓存"],
    }
    report = validate_research_output(data, base_report=base, analysis=enriched)
    assert report["validation"]["evidence_rejected"] >= 1
    assert "src/fake.py" in str(report["rejected_evidence"])
    # 伪造证据的回答被降级为未知，不保留为源码实现结论
    fake_answer = next(item for item in report["answers"] if item["task_id"] == "task-2")
    assert fake_answer["category"] == "unknown"
    assert "证据不足" in fake_answer["answer"]
    # README/无源码证据的 finding 被拒绝，合法源码 finding 保留
    assert any(item.get("origin") == "model_research" for item in report["findings"])
    assert not any(
        item.get("statement") == "README 功能完全实现" for item in report["findings"]
    )
    assert any("LRUCache.get" in item.get("statement", "") for item in report["findings"])
    # README 声称未验证进入 unverified / unknowns，渲染为写作边界
    assert any("分布式缓存" in claim["text"] for claim in report["unverified_readme_claims"])
    rendered = render_research_findings(report)
    assert "源码研究发现" in rendered
    assert "README 声称但源码无法验证" in rendered
    assert "当前未知" in rendered
    # 源码事实只包含源码验证的回答/发现，不包含 README 声称或作者推断
    facts = build_research_facts(report, source_id="s1", commit_sha="abc1234")
    assert facts
    assert all(fact["evidence_type"] == "SOURCE_CODE" for fact in facts)
    assert all(fact["source_file_path"] for fact in facts)


def test_build_research_facts_excludes_author_inference():
    report = {
        "modules": [{"path": "src/cache.py"}],
        "answers": [
            {
                "task_id": "task-1",
                "category": "author_inference",
                "answer": "这是作者推断",
                "evidence": [{"path": "src/cache.py", "line_start": 1, "line_end": 1, "excerpt": "class LRUCache:"}],
            }
        ],
        "findings": [
            {
                "finding_id": "f1",
                "origin": "model_research",
                "claim_category": "author_inference",
                "statement": "这是作者推断发现",
                "evidence": [{"path": "src/cache.py", "line_start": 1, "line_end": 1, "excerpt": "class LRUCache:"}],
            }
        ],
    }
    assert build_research_facts(report) == []


async def test_pipeline_research_answers_and_final_article_source_finding(
    client, scripted_provider
):
    """管线：源码研究任务先回答，真实源码发现进入写作 Prompt 与最终文章。"""
    captured: dict[str, str] = {}

    def research_hook(prompt: str) -> str:
        captured["prompt"] = prompt
        assert "task-1" in prompt and "task-6" in prompt
        assert "class LRUCache" in prompt
        assert "缓存读取性能提升 50%" in prompt
        # 研究模型回答引用真实源码行，并明确指出 README 性能声称无 Benchmark 证据
        finding_text = (
            "LRUCache.get 在 src/cache.py:10-11 直接从 OrderedDict 取值，未实现 TTL；"
            "README 的 50% 性能提升没有测试/基准证据"
        )
        return json.dumps({
            "answers": [
                {
                    "task_id": "task-3",
                    "answer": "LRUCache 使用 OrderedDict 保存键值，put 在容量满时 popitem(last=False) 淘汰最旧项",
                    "category": "source_implementation",
                    "confidence": 0.9,
                    "evidence": [{
                        "path": "src/cache.py",
                        "line_start": 4,
                        "line_end": 20,
                        "symbol": "LRUCache",
                        "excerpt": "class LRUCache:",
                    }],
                },
                {
                    "task_id": "task-4",
                    "answer": "缓存淘汰由 OrderedDict 的插入顺序实现",
                    "category": "source_implementation",
                    "evidence": [{
                        "path": "src/cache.py",
                        "line_start": 17,
                        "line_end": 20,
                        "symbol": "put",
                        "excerpt": (
                        "if key not in self.order and len(self.order) >= self.capacity:\n"
                        "            self.order.popitem(last=False)"
                    ),
                    }],
                },
            ],
            "findings": [{
                "finding_id": "model-cache-finding",
                "area": "core_modules",
                "statement": finding_text,
                "why_it_matters": "说明缓存实现只有容量淘汰、没有过期语义，性能声称仍缺测量证据",
                "claim_category": "source_finding",
                "confidence": 0.88,
                "evidence": [
                    {
                        "path": "src/cache.py",
                        "line_start": 10,
                        "line_end": 11,
                        "symbol": "get",
                        "excerpt": "def get(self, key):\n        return self.order.get(key)",
                    },
                    {
                        "path": "src/cache.py",
                        "line_start": 17,
                        "line_end": 20,
                        "symbol": "put",
                        "excerpt": (
                        "if key not in self.order and len(self.order) >= self.capacity:\n"
                        "            self.order.popitem(last=False)"
                    ),
                    },
                ],
            }],
            "unknowns": ["未发现可核对的 Benchmark 数字证明 50% 性能提升"],
            "readme_claim_mismatches": [{
                "claim": "缓存读取性能提升 50%",
                "verdict": "unverified",
                "reason": "源码与测试中未发现对应 Benchmark 数字或测量方法",
            }],
        }, ensure_ascii=False)

    def writing_hook(prompt: str) -> str:
        captured["writing_prompt"] = prompt
        # 写作直接使用源码研究发现的路径与结论（模拟模型按 Prompt 写作）
        return (
            "### LRU 缓存实现边界\n\n"
            "源码研究确认，LRUCache.get 在 src/cache.py:10-11 直接从 OrderedDict 取值，未实现 TTL；"
            "README 的 50% 性能提升没有测试/基准证据，只能作为项目声称。"
        )

    def deai_hook(prompt: str) -> str:
        tail = prompt.split("文章全文：", 1)[-1]
        return tail.split("\n\n规则：", 1)[0].strip()

    scripted_provider.hooks["source_research"] = research_hook
    scripted_provider.hooks["writing"] = writing_hook
    scripted_provider.hooks["deai"] = deai_hook

    analysis = _analysis()
    source_id = await _add_github_source(client, analysis, content=README)
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "technical",
            "source_id": source_id,
            "target_words": 1200,
            "instruction": "分析 LRU 缓存实现与性能声称",
        },
    )
    assert resp.status_code == 200, resp.text
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    # 1) 研究阶段：模型先回答研究任务，校验证据并输出发现
    research = run["stage_outputs"]["source_research"]
    assert research["skipped"] is False
    assert len(research["tasks"]) == 7
    assert research["validation"]["source_answers"] >= 2
    assert any(item["finding_id"] == "model-cache-finding" for item in research["findings"])
    assert any(
        "README 声称" in str(item) or "50%" in str(item)
        for item in research["unverified_readme_claims"]
    )
    assert research["unknowns"]

    # 2) 研究 Prompt 使用动态选择的模块源码，不是 README 摘要堆叠
    research_prompt = captured["prompt"]
    assert "src/cache.py" in research_prompt
    assert "class LRUCache" in research_prompt
    assert "README 声称（只作为待验证假设" in research_prompt
    assert "selected" in research_prompt or "动态选择的源码模块" in research_prompt

    # 3) 研究回答转为可核验源码事实，进入事实清单并验证通过
    facts = run["stage_outputs"]["fact_extraction"]["facts"]
    research_facts = [
        fact for fact in facts if fact.get("fact_evidence_source") == "source_research"
    ]
    assert research_facts
    assert any(
        fact.get("source_file_path") == "src/cache.py"
        and fact.get("verification_status") == "VERIFIED"
        for fact in research_facts
    )

    # 4) 写作 Prompt 注入源码发现/README 未验证声明/未知项与源码摘录
    writing_prompt = captured["writing_prompt"]
    assert "源码研究发现" in writing_prompt
    assert "model-cache-finding" in json.dumps(research, ensure_ascii=False)
    assert "LRUCache.get 在 src/cache.py:10-11" in writing_prompt
    assert "README 声称但源码无法验证" in writing_prompt
    assert "当前未知" in writing_prompt
    assert "class LRUCache" in writing_prompt

    # 5) 最终文章包含真正来自源码的技术发现与文件路径，而不是 README 功能复述
    article = (await client.get(f"/api/v1/articles/{run['article_id']}")).json()
    assert "LRUCache.get" in article["content"]
    assert "src/cache.py" in article["content"]
    assert "OrderedDict" in article["content"]
    assert "50% 性能提升" in article["content"]
    # 最终技术审查/事实清单能区分源码事实与 README 声称
    assert any("README" in w or "源码研究" in w for w in run["stage_outputs"].get("_warnings") or [])
