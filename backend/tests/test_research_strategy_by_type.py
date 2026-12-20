"""研究策略由 article_type 决定：OpenIDEA 项目推荐 vs 深度分析对比。

覆盖：
- 研究维度/源码模块/证据数量/章节证据包/正文事实优先级均来自文章类型预算；
- project_recommendation 优先 README/文档，只保留解释核心卖点所需的少量源码；
- deep_analysis 保留 7 维源码研究能力；
- targeted_research 仍按章节问题检索，但证据类型排序与预算按类型收紧；
- 未采样源码不等于源码不存在，README 声称不写成源码验证。
"""

from __future__ import annotations

import json

from mediaflow.pipeline.article_types import (
    research_budget_for_type,
    research_dimensions_for_type,
    research_profile_for_type,
)
from mediaflow.pipeline.research import (
    build_research_facts,
    build_research_prompt_payload,
    enrich_analysis_with_research,
    render_research_findings,
    validate_research_output,
)
from mediaflow.pipeline.section_evidence import build_section_evidence_index
from mediaflow.sources.github.analysis import RepositoryAnalysisBuilder
from mediaflow.sources.github.analyzer import SampledFile
from tests.test_context_diagnostics import _add_github_source
from tests.test_pipeline import _wait_run_status

OPENIDEA_URL = "https://github.com/l0ng-ai/openidea"
OPENIDEA_README = """# OpenIDEA

面向团队的本地知识库检索工具，基于 Rust 构建，支持文本、图片与音频检索。

## Features

- 安装：cargo install openidea
- 最小使用：openidea serve --path ./docs
- 索引层实现倒排索引与向量索引
- 查询延迟比传统 IDEA 搜索快 6 倍

## Limitations

- 目前不支持 Windows
- 向量索引需要显式开启
"""

INDEX_RS = """pub struct InvertedIndex {
    pub terms: Vec<String>,
}

impl InvertedIndex {
    pub fn insert(&mut self, term: String) {
        self.terms.push(term);
    }
}
"""
SEARCH_RS = """pub fn search(index: &InvertedIndex, query: &str) -> Vec<String> {
    index.terms.iter().filter(|term| term.contains(query)).cloned().collect()
}
"""
API_RS = """pub async fn handle_search(query: String) -> String {
    format!("query={query}")
}
"""
TEST_RS = """#[test]
fn test_search() {
    assert_eq!(search(&index, "rust"), vec!["rust"]);
}
"""
BENCH_RS = """fn benchmark_search() {
    // benchmark 查询延迟 80 ms
    let _ = search(&index, "rust");
}
"""
USAGE_MD = """# 使用说明

前置条件：Rust 1.75+。
安装：cargo install openidea。
配置：openidea serve --path ./docs。
常见错误：索引路径不存在时先执行 openidea index ./docs。
"""


def _sampled_files() -> list[SampledFile]:
    return [
        SampledFile(path="README.md", category="readme", content=OPENIDEA_README, chars=len(OPENIDEA_README)),
        SampledFile(path="docs/usage.md", category="doc", content=USAGE_MD, chars=len(USAGE_MD)),
        SampledFile(path="src/index.rs", category="source", content=INDEX_RS, chars=len(INDEX_RS)),
        SampledFile(path="src/search.rs", category="source", content=SEARCH_RS, chars=len(SEARCH_RS)),
        SampledFile(path="src/api.rs", category="source", content=API_RS, chars=len(API_RS)),
        SampledFile(path="tests/test_search.rs", category="source", content=TEST_RS, chars=len(TEST_RS)),
        SampledFile(path="tests/bench_search.rs", category="source", content=BENCH_RS, chars=len(BENCH_RS)),
    ]


def _analysis() -> dict:
    repo = {
        "full_name": "l0ng-ai/openidea",
        "description": "本地优先的团队知识库检索工具",
        "stargazers_count": 12000,
        "forks_count": 800,
        "language": "Rust",
        "default_branch": "main",
        "license": {"name": "MIT"},
        "topics": ["rust", "search", "knowledge-base"],
        "homepage": "",
        "created_at": "2025-01-01T00:00:00Z",
        "pushed_at": "2026-12-01T00:00:00Z",
        "open_issues_count": 12,
    }
    return RepositoryAnalysisBuilder(
        repo_info=repo,
        readme_text=OPENIDEA_README,
        sampled_files=_sampled_files(),
        languages={"Rust": 42000},
        releases=[{"tag_name": "v0.4.0", "published_at": "2026-11-20T00:00:00Z"}],
        commits=[{"sha": "abc1234", "commit": {"message": "feat: vector index"}}],
        issues=[{"number": 18, "title": "Windows support"}],
        doc_files=[f for f in _sampled_files() if f.category == "doc"],
        images=[],
        tree_stats={"files": 42},
        sections=[],
        commit_sha="abc1234",
        repo_url=OPENIDEA_URL,
        branch="main",
    ).build()


def _model_data() -> dict:
    evidence = [{
        "path": "src/index.rs",
        "line_start": 1,
        "line_end": 3,
        "symbol": "InvertedIndex",
        "excerpt": "pub struct InvertedIndex {",
    }]
    return {
        "answers": [{
            "task_id": "task-1",
            "answer": "InvertedIndex 使用 term 列表承载索引条目，支撑倒排索引入口。",
            "category": "source_implementation",
            "confidence": 0.8,
            "evidence": evidence,
        }],
        "findings": [{
            "finding_id": "finding-1",
            "area": "core_modules",
            "statement": "InvertedIndex.insert 直接追加 term，说明当前索引入口是增量写入而非重建。",
            "why_it_matters": "解释核心索引能力的最小实现边界。",
            "claim_category": "source_finding",
            "confidence": 0.8,
            "evidence": evidence,
        }],
        "unknowns": ["未采样到向量索引实现，不能确认其具体算法"],
    }


def test_research_profiles_are_type_specific():
    project = research_profile_for_type("project_recommendation")
    deep = research_profile_for_type("deep_analysis")
    assert research_dimensions_for_type("project_recommendation") == (
        "positioning_features", "adoption_usage", "performance_tests", "maturity_limitations",
    )
    assert research_dimensions_for_type("deep_analysis") == tuple(
        research_profile_for_type("deep_analysis")["research_dimensions"]
    )
    assert len(research_dimensions_for_type("deep_analysis")) == 7
    assert project["source_module_limit"] == 1
    assert deep["source_module_limit"] == 5
    assert project["evidence_per_task"] < deep["evidence_per_task"]
    assert project["section_evidence_chars"] < deep["section_evidence_chars"]
    assert project["fact_limit"] < deep["fact_limit"]
    assert project["evidence_type_priority"][0] == "README"
    assert deep["evidence_type_priority"][0] == "SOURCE_CODE"
    assert research_budget_for_type("technical")["mode"] == "source_deep"


def test_openidea_research_tasks_modules_and_facts_differ_by_type():
    analysis = _analysis()
    project_profile = research_profile_for_type("project_recommendation")
    deep_profile = research_profile_for_type("deep_analysis")

    project_enriched, project_base = enrich_analysis_with_research(
        analysis, topic_text=OPENIDEA_README, readme_text=OPENIDEA_README, profile=project_profile
    )
    deep_enriched, deep_base = enrich_analysis_with_research(
        analysis, topic_text=OPENIDEA_README, readme_text=OPENIDEA_README, profile=deep_profile
    )

    # 维度与任务在生成阶段就按类型收敛，而不是先全量研究再截断字符串
    assert len(project_base["tasks"]) == 4
    assert {task["area"] for task in project_base["tasks"]} == set(
        research_dimensions_for_type("project_recommendation")
    )
    assert len(deep_base["tasks"]) == 7
    assert all(task["evidence_policy"] == "documentation" for task in project_base["tasks"])
    assert all(task["evidence_policy"] == "source" for task in deep_base["tasks"])

    project_payload = build_research_prompt_payload(
        project_base, topic_text=OPENIDEA_README, profile=project_profile
    )
    deep_payload = build_research_prompt_payload(
        deep_base, topic_text=OPENIDEA_README, profile=deep_profile
    )
    assert len(project_payload["modules"]) <= 1
    assert len(deep_payload["modules"]) > len(project_payload["modules"])
    assert len(project_payload["tasks"]) == 4
    assert len(deep_payload["tasks"]) == 7

    project_report = validate_research_output(
        _model_data(), base_report=project_base, analysis=project_enriched, profile=project_profile
    )
    deep_report = validate_research_output(
        _model_data(), base_report=deep_base, analysis=deep_enriched, profile=deep_profile
    )
    project_rendered = render_research_findings(project_report, profile=project_profile)
    deep_rendered = render_research_findings(deep_report, profile=deep_profile)
    assert len(project_rendered) < len(deep_rendered)
    assert len(project_report["findings"]) <= len(deep_report["findings"])

    project_facts = build_research_facts(project_report, profile=project_profile)
    deep_facts = build_research_facts(deep_report, profile=deep_profile)
    assert project_facts and len(project_facts) < len(deep_facts)
    assert all(fact["evidence_type"] == "SOURCE_CODE" for fact in project_facts)

    # README 声称不能升级成源码验证；未采样源码只能保持未知
    unverified = project_report["unverified_readme_claims"]
    assert unverified
    assert all(not claim.get("evidence") for claim in unverified)
    assert all(claim.get("verification_status") == "readme_only" for claim in unverified)
    assert any("未采样" in item or "未知" in item for item in project_report["unknowns"])


def test_targeted_evidence_priority_and_budget_follow_article_type():
    analysis = _analysis()
    section = {
        "section_id": "section-2",
        "title": "为什么值得试",
        "main_question": "OpenIDEA 的核心亮点和安装门槛是什么？",
        "key_points": ["安装", "Rust", "性能"],
    }
    project_index = build_section_evidence_index(
        analysis, profile=research_profile_for_type("project_recommendation")
    )
    deep_index = build_section_evidence_index(
        analysis, profile=research_profile_for_type("deep_analysis")
    )
    assert project_index is not None and deep_index is not None

    project_selection = project_index.select_for_section(section, section_index=2, budget=900)
    deep_selection = deep_index.select_for_section(section, section_index=2, budget=2400)
    assert project_selection is not None and deep_selection is not None
    assert len(project_selection.injected) <= 2
    assert len(deep_selection.injected) > len(project_selection.injected)
    assert project_selection.used_chars <= 900
    assert deep_selection.used_chars <= 2400
    assert project_selection.injected[0].evidence_type in ("README", "DOCUMENTATION")
    assert deep_selection.injected[0].evidence_type == "SOURCE_CODE"


def test_project_research_prompt_and_validation_use_documentation_evidence():
    analysis = _analysis()
    project_profile = research_profile_for_type("project_recommendation")
    deep_profile = research_profile_for_type("deep_analysis")
    project_enriched, project_base = enrich_analysis_with_research(
        analysis, topic_text="OpenIDEA 项目亮点与安装门槛", profile=project_profile
    )
    deep_enriched, deep_base = enrich_analysis_with_research(
        analysis, topic_text="OpenIDEA 源码实现", profile=deep_profile
    )

    project_payload = build_research_prompt_payload(
        project_base, topic_text="OpenIDEA 项目亮点与安装门槛", profile=project_profile
    )
    deep_payload = build_research_prompt_payload(
        deep_base, topic_text="OpenIDEA 源码实现", profile=deep_profile
    )
    assert [doc["path"] for doc in project_payload["documentation"]] == [
        "README.md", "docs/usage.md",
    ]
    assert project_payload["project_facts"]
    assert "Release: v0.4.0" in " ".join(project_payload["project_facts"])
    assert deep_payload["documentation"] == []
    assert project_base["areas"] and [
        area["key"] for area in project_base["areas"]
    ] == list(research_dimensions_for_type("project_recommendation"))
    assert len(project_base["areas"]) == 4

    doc_data = {
        "answers": [
            {
                "task_id": "task-1",
                "answer": "OpenIDEA 定位为面向团队的本地知识库检索工具，支持文本、图片与音频检索。",
                "category": "readme_claim",
                "confidence": 0.8,
                "evidence": [{
                    "path": "README.md",
                    "line_start": 3,
                    "line_end": 3,
                    "excerpt": "面向团队的本地知识库检索工具，基于 Rust 构建，支持文本、图片与音频检索。",
                }],
            },
            {
                "task_id": "task-2",
                "answer": "README 与使用说明给出 cargo install openidea 安装方式，以及 openidea serve --path ./docs 的启动命令。",
                "category": "readme_claim",
                "confidence": 0.75,
                "evidence": [{
                    "path": "docs/usage.md",
                    "line_start": 4,
                    "line_end": 5,
                    "excerpt": "安装：cargo install openidea。\n配置：openidea serve --path ./docs。",
                }],
            },
        ],
        "findings": [{
            "finding_id": "doc-positioning",
            "area": "positioning_features",
            "statement": "OpenIDEA 以本地优先、多模态团队知识库检索作为核心项目定位。",
            "why_it_matters": "读者可据此判断它是否覆盖团队资料检索场景。",
            "claim_category": "readme_claim",
            "confidence": 0.8,
            "evidence": [{
                "path": "README.md",
                "line_start": 3,
                "line_end": 3,
                "excerpt": "面向团队的本地知识库检索工具，基于 Rust 构建，支持文本、图片与音频检索。",
            }],
        }],
        "unknowns": ["向量索引的具体算法在采样源码中没有实现证据"],
    }
    report = validate_research_output(
        doc_data, base_report=project_base, analysis=project_enriched, profile=project_profile
    )
    assert report["validation"]["evidence_rejected"] == 0
    assert report["validation"]["documentation_answers"] == 2
    by_task = {answer["task_id"]: answer for answer in report["answers"]}
    assert by_task["task-1"]["category"] == "readme_claim"
    assert by_task["task-1"]["evidence_types"] == ["README"]
    assert by_task["task-2"]["evidence_types"] == ["DOCUMENTATION"]
    doc_finding = next(item for item in report["findings"] if item.get("finding_id") == "doc-positioning")
    assert doc_finding["claim_category"] == "readme_claim"
    assert doc_finding["evidence"][0]["evidence_type"] == "README"

    # 文档自述不会转成 SOURCE_CODE 事实；项目推荐仍保留可核对的源码事实为 0（该回答无源码证据）
    assert build_research_facts(report, profile=project_profile) == []
    assert "项目文档自述，未经源码验证" in render_research_findings(
        report, profile=project_profile
    )

    # deep_analysis 不接受 README 冒充源码证据
    deep_report = validate_research_output(
        doc_data, base_report=deep_base, analysis=deep_enriched, profile=deep_profile
    )
    assert all(answer["category"] != "source_implementation" for answer in deep_report["answers"])
    assert deep_report["validation"]["evidence_rejected"] >= 2


def test_documentation_only_repository_still_builds_project_research():
    repo = {
        "full_name": "l0ng-ai/openidea",
        "description": "本地优先的团队知识库检索工具",
        "language": "Rust",
        "license": {"name": "MIT"},
        "created_at": "2025-01-01T00:00:00Z",
        "pushed_at": "2026-12-01T00:00:00Z",
        "open_issues_count": 3,
    }
    analysis = RepositoryAnalysisBuilder(
        repo_info=repo,
        readme_text=OPENIDEA_README,
        sampled_files=[
            SampledFile("README.md", "readme", OPENIDEA_README, len(OPENIDEA_README)),
            SampledFile("docs/usage.md", "doc", USAGE_MD, len(USAGE_MD)),
        ],
        languages={"Rust": 1000},
        releases=[{"tag_name": "v0.4.0", "published_at": "2026-11-20T00:00:00Z"}],
        commits=[],
        issues=[],
        doc_files=[
            SampledFile("README.md", "readme", OPENIDEA_README, len(OPENIDEA_README)),
            SampledFile("docs/usage.md", "doc", USAGE_MD, len(USAGE_MD)),
        ],
        images=[],
        tree_stats={"files": 2},
        sections=[],
        commit_sha="abc1234",
        repo_url=OPENIDEA_URL,
        branch="main",
    ).build()
    profile = research_profile_for_type("project_recommendation")
    enriched, base = enrich_analysis_with_research(
        analysis, topic_text="OpenIDEA 项目亮点与安装", readme_text=OPENIDEA_README, profile=profile
    )
    assert base["modules"] == []
    assert len(base["tasks"]) == 4
    assert [doc["path"] for doc in base["documentation"]] == ["README.md", "docs/usage.md"]
    assert enriched["research"]["tasks"][1]["evidence_policy"] == "documentation"
    # 没有采样源码时不会误报“源码不存在”，只保留文档自述与未知项
    assert all(
        claim.get("verification_status") == "readme_only"
        for claim in base["readme_claims"]
    )


def test_all_article_types_align_research_areas_with_dimensions():
    analysis = _analysis()
    for article_type in (
        "project_recommendation",
        "tutorial",
        "deep_analysis",
        "hot_take",
        "opinion_commentary",
        "product_experience",
        "technical_explainer",
        "product_comparison",
    ):
        profile = research_profile_for_type(article_type)
        enriched, base = enrich_analysis_with_research(
            analysis, topic_text="OpenIDEA 项目介绍与使用", profile=profile
        )
        dims = list(research_dimensions_for_type(article_type))
        assert [task["area"] for task in base["tasks"]] == dims
        assert [area["key"] for area in base["areas"]] == dims
        assert len(base["tasks"]) <= int(profile["dimension_limit"])


def test_tutorial_research_focuses_on_setup_and_usage_docs():
    analysis = _analysis()
    profile = research_profile_for_type("tutorial")
    enriched, base = enrich_analysis_with_research(
        analysis, topic_text="安装使用 OpenIDEA 教程", profile=profile
    )
    tasks = {task["area"]: task for task in base["tasks"]}
    assert set(tasks) == {
        "setup_prerequisites", "usage_steps", "troubleshooting_examples", "positioning_features",
    }
    assert tasks["setup_prerequisites"]["evidence_policy"] == "documentation"
    assert tasks["usage_steps"]["evidence_policy"] == "documentation"
    assert tasks["troubleshooting_examples"]["evidence_policy"] == "mixed"
    assert all(
        task["evidence_policy"] in ("documentation", "mixed") for task in base["tasks"]
    )
    assert base["areas"]
    usage_area = next(area for area in base["areas"] if area["key"] == "usage_steps")
    assert usage_area["status"] == "readme_only"
    assert any(item["path"] in ("README.md", "docs/usage.md") for item in usage_area["evidence"])


def test_targeted_evidence_keeps_section_relevance_before_type_priority():
    analysis = _analysis()
    profile = research_profile_for_type("project_recommendation")
    index = build_section_evidence_index(analysis, profile=profile)
    assert index is not None
    selection = index.select_for_section(
        {
            "section_id": "section-x",
            "title": "InvertedIndex 的 insert 实现",
            "main_question": "InvertedIndex.insert 如何写入 terms？",
            "key_points": ["InvertedIndex", "insert"],
        },
        section_index=1,
        budget=900,
    )
    assert selection is not None and selection.injected
    # 与章节问题直接匹配的源码证据优先于不相关的 README 候选
    assert selection.injected[0].evidence_type == "SOURCE_CODE"


async def test_pipeline_project_vs_deep_body_source_density(client, scripted_provider):
    source_id = await _add_github_source(client, _analysis(), content=OPENIDEA_README)
    captured: dict[str, str] = {}
    runs: dict[str, dict] = {}

    def research_hook(prompt: str) -> str:
        captured["research_project" if "documentation_first" in prompt else "research_deep"] = prompt
        assert "task-1" in prompt
        assert "pub struct InvertedIndex" in prompt
        return json.dumps(_model_data(), ensure_ascii=False)

    def writing_hook(prompt: str) -> str:
        writing_key = (
            "writing_project" if "优先项目文档/使用价值" in prompt else "writing_deep"
        )
        captured[writing_key] = prompt
        if writing_key == "writing_project":
            return (
                "### OpenIDEA 值得试的地方\n\n"
                "OpenIDEA 基于 Rust，提供文本/图片/音频检索；README 给出 cargo install openidea "
                "与 openidea serve 的最小用法。README 声称查询比 IDEA 快 6 倍，尚无独立基准证据，"
                "只能作为项目自述。当前版本不支持 Windows。"
            )
        return (
            "### 索引入口的实现边界\n\n"
            "src/index.rs 中的 InvertedIndex.insert 直接追加 term，说明当前索引入口是增量写入。"
            "src/search.rs 的 search 过滤 term 列表；向量索引实现尚未采样，不能确认其算法。"
        )

    def deai_hook(prompt: str) -> str:
        return prompt.split("文章全文：", 1)[-1].split("\n\n规则：", 1)[0].strip()

    scripted_provider.hooks.update({
        "source_research": research_hook,
        "writing": writing_hook,
        "deai": deai_hook,
    })

    for article_type in ("project_recommendation", "deep_analysis"):
        resp = await client.post(
            "/api/v1/pipeline/runs",
            json={
                "mode": "creative",
                "source_id": source_id,
                "article_type": article_type,
                "target_words": 1000,
                "instruction": "用 OpenIDEA 作为素材写文章",
            },
        )
        assert resp.status_code == 200, resp.text
        runs[article_type] = await _wait_run_status(client, resp.json()["run"]["id"])

    project_run = runs["project_recommendation"]
    deep_run = runs["deep_analysis"]
    assert project_run["status"] == "SUCCESS", project_run.get("error_message")
    assert deep_run["status"] == "SUCCESS", deep_run.get("error_message")

    project_research = project_run["stage_outputs"]["source_research"]
    deep_research = deep_run["stage_outputs"]["source_research"]
    assert len(project_research["research_dimensions"]) == 4
    assert len(deep_research["research_dimensions"]) == 7
    assert len(project_research["tasks"]) < len(deep_research["tasks"])
    assert len(project_research["selected_modules"]) <= 1
    assert len(deep_research["selected_modules"]) > len(project_research["selected_modules"])
    assert project_research["research_budget"]["source_module_limit"] == 1
    assert deep_research["research_budget"]["source_module_limit"] == 5
    assert project_research["source_sampling"]["selected_modules"] <= 1
    assert deep_research["source_sampling"]["selected_modules"] > project_research[
        "source_sampling"
    ]["selected_modules"]
    assert project_research["documentation_count"] >= 1
    assert deep_research["documentation_count"] == 0

    project_facts = [
        fact for fact in project_run["stage_outputs"]["fact_extraction"]["facts"]
        if fact.get("fact_evidence_source") == "source_research"
    ]
    deep_facts = [
        fact for fact in deep_run["stage_outputs"]["fact_extraction"]["facts"]
        if fact.get("fact_evidence_source") == "source_research"
    ]
    assert len(project_facts) <= len(deep_facts)

    project_bundle = next(iter(project_run["stage_outputs"]["targeted_research"]["by_section"].values()))
    deep_bundle = next(iter(deep_run["stage_outputs"]["targeted_research"]["by_section"].values()))
    assert len(project_bundle["source_evidence"]) <= len(deep_bundle["source_evidence"])
    assert project_bundle["evidence_count"] <= deep_bundle["evidence_count"]

    assert "优先 README" in captured["research_project"]
    assert "已采样的项目文档" in captured["research_project"]
    assert "docs/usage.md" in captured["research_project"]
    assert "已采样的项目文档" not in captured["research_deep"]
    assert "源码研究工程师" in captured["research_deep"]

    project_article = (await client.get(f"/api/v1/articles/{project_run['article_id']}")).json()
    deep_article = (await client.get(f"/api/v1/articles/{deep_run['article_id']}")).json()
    # 参考来源是审计附录，不属于正文；正文密度只看附录之前的创作内容。
    project_body = project_article["content"].split("## 参考来源", 1)[0]
    deep_body = deep_article["content"].split("## 参考来源", 1)[0]
    project_path_density = project_body.count("src/")
    deep_path_density = deep_body.count("src/")
    assert project_path_density < deep_path_density
    assert project_path_density == 0
    assert "Rust" in project_body and "6 倍" in project_body
    assert "src/index.rs" in deep_body
