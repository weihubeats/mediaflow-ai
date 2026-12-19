"""章节级源码证据检索（section_evidence）测试。

覆盖：
- 从 evidence_index + sampling.files 构建候选并保留 commit_sha/路径/行号/evidence_id；
- 旧格式（无 evidence_index）从 sampling.files 合成候选；
- 按章节字段（title/purpose/key_points/key_claims/required_evidence）检索与排序；
- 独立源码摘录预算：因预算未注入的候选显式记录，不当作已阅读；
- 缺少正文的候选标记 unavailable，绝不注入空摘录；
- 管线集成：不同章节获得不同源码证据、逐章追溯实际注入的摘录、超预算显式记录省略。
"""

from __future__ import annotations

import json

from mediaflow.pipeline.section_evidence import (
    SectionEvidenceIndex,
    build_section_evidence_index,
    extract_source_excerpt,
)
from tests.test_context_diagnostics import _add_github_source
from tests.test_pipeline import _wait_run_status


def _analysis(*, with_evidence_index: bool = True, with_content: bool = True) -> dict:
    files = []
    evidence = []
    contents = {
        "src/cache.py": (
            "import collections\n"
            "class LRUCache:\n"
            "    def __init__(self, capacity, ttl):\n"
            "        self.order = collections.OrderedDict()\n"
            "        self.capacity = capacity\n"
            "    def get(self, key):\n"
            "        return self.order.get(key)\n"
        ),
        "src/router.py": (
            "class Router:\n"
            "    def __init__(self):\n"
            "        self.routes = {}\n"
            "    def add(self, method, path, handler):\n"
            "        self.routes[(method, path)] = handler\n"
        ),
        "src/scheduler.py": (
            "import asyncio\n"
            "class Scheduler:\n"
            "    def __init__(self):\n"
            "        self.tasks = []\n"
            "    def every(self, seconds):\n"
            "        return seconds\n"
        ),
        "src/storage.py": (
            "class Storage:\n"
            "    def __init__(self):\n"
            "        self.wal = []\n"
            "    def checkpoint(self):\n"
            "        self.wal.clear()\n"
            "        return len(self.wal)\n"
        ),
    }
    for path, content in contents.items():
        files.append(
            {
                "path": path,
                "category": "source",
                "evidence_type": "SOURCE_CODE",
                "excerpt": (content.split("\n")[0] if with_content else ""),
                "line_start": 1,
                "line_end": 3,
                "content": content if with_content else "",
            }
        )
    evidence = [
        {
            "evidence_id": "ev-cache", "path": "src/cache.py", "evidence_type": "SOURCE_CODE",
            "line_start": 1, "line_end": 3, "claim_summary": "缓存淘汰与过期实现",
            "relevance": 0.9,
        },
        {
            "evidence_id": "ev-router", "path": "src/router.py", "evidence_type": "SOURCE_CODE",
            "line_start": 1, "line_end": 3, "claim_summary": "路由注册与分发",
            "relevance": 0.85,
        },
        {
            "evidence_id": "ev-scheduler", "path": "src/scheduler.py", "evidence_type": "SOURCE_CODE",
            "line_start": 1, "line_end": 3, "claim_summary": "定时任务调度",
            "relevance": 0.8,
        },
        {
            "evidence_id": "ev-storage", "path": "src/storage.py", "evidence_type": "SOURCE_CODE",
            "line_start": 1, "line_end": 3, "claim_summary": "WAL 落盘与检查点",
            "relevance": 0.7,
        },
    ]
    analysis = {
        "project": "o/r",
        "repo_url": "https://github.com/o/r",
        "branch": "main",
        "commit_sha": "abc1234",
        "sampling": {"files": files},
        "sections": [],
        "note": "确定性报告",
        "extracted_images": [],
        "assertion_catalog": [],
    }
    if with_evidence_index:
        analysis["evidence_index"] = evidence
    return analysis


# ---------------------------------------------------------------------------
# 一、候选构建与元数据保留
# ---------------------------------------------------------------------------


def test_build_candidates_preserves_commit_path_lines_and_id():
    index = build_section_evidence_index(_analysis())
    assert index is not None and index.has_evidence()
    cache = index.by_id["ev-cache"]
    assert cache.path == "src/cache.py"
    assert cache.evidence_type == "SOURCE_CODE"
    assert cache.line_start == 1
    assert cache.line_end == 3
    assert cache.commit_sha == "abc1234"
    assert cache.content.startswith("import collections")
    assert "LRUCache" in cache.content


def test_legacy_analysis_without_evidence_index_synthesizes_candidates():
    index = build_section_evidence_index(_analysis(with_evidence_index=False))
    assert index is not None and index.has_evidence()
    assert len(index.candidates) == 4
    assert index.by_id["file-1"].path == "src/cache.py"


def test_extract_source_excerpt_anchors_lines_and_respects_budget():
    content = "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n"
    excerpt, start, end, truncated = extract_source_excerpt(
        content, line_start=2, line_end=3, max_chars=20
    )
    assert "b = 2" in excerpt
    assert "a = 1" not in excerpt
    assert start == 2
    assert truncated is True  # 还有后续内容未注入


# ---------------------------------------------------------------------------
# 二、按章节检索与独立预算
# ---------------------------------------------------------------------------


def _cache_section() -> dict:
    return {
        "section_id": "section-1",
        "title": "缓存机制：LRU 淘汰与过期策略",
        "purpose": "讲清缓存实现",
        "section_purpose": "拆解缓存淘汰与过期实现",
        "key_points": ["LRU 淘汰", "缓存过期", "cache"],
        "key_claims": ["缓存淘汰策略决定命中率"],
        "required_evidence": ["缓存实现源码"],
    }


def test_select_section_evidence_prefers_matched_candidates_over_relevance():
    index = build_section_evidence_index(_analysis())
    selection = index.select_for_section(_cache_section(), budget=250)
    assert selection is not None
    # 命中 cache；router/scheduler/storage 与本章无关，排在后面并因预算被省略
    assert selection.injected_ids == ["ev-cache"]
    assert selection.injected_paths == ["src/cache.py"]
    assert selection.omitted_ids
    assert "LRUCache" in selection.prompt_text


def test_omitted_evidence_is_explicitly_recorded_not_treated_as_read():
    index = build_section_evidence_index(_analysis())
    selection = index.select_for_section(_cache_section(), budget=60)
    assert selection is not None
    assert selection.injected_ids == ["ev-cache"]
    omitted_ids = selection.omitted_ids
    assert "ev-router" in omitted_ids
    assert "ev-scheduler" in omitted_ids
    # 未注入候选显式出现在 Prompt 系统提示里，明确禁止当作已阅读
    assert "不得视为模型已阅读" in selection.prompt_text
    assert "ev-router" in selection.prompt_text


def test_missing_content_is_unavailable_never_injected():
    index = build_section_evidence_index(_analysis(with_content=False))
    selection = index.select_for_section(_cache_section(), budget=400)
    assert selection is not None
    assert selection.injected == []
    assert selection.unavailable
    assert all(item.reason == "no_content" for item in selection.unavailable)
    assert selection.prompt_text == ""


def test_different_sections_get_different_evidence():
    index = build_section_evidence_index(_analysis())
    cache_sel = index.select_for_section(_cache_section(), budget=250)
    route_sel = index.select_for_section(
        {
            "section_id": "section-2",
            "title": "请求路由与分发",
            "purpose": "讲清路由",
            "section_purpose": "拆解路由注册与分发实现",
            "key_points": ["router 路由", "请求分发"],
            "key_claims": ["路由分发决定扩展性"],
            "required_evidence": ["路由分发源码"],
        },
        budget=250,
    )
    assert cache_sel.injected_paths == ["src/cache.py"]
    assert route_sel.injected_paths == ["src/router.py"]
    assert cache_sel.injected_paths != route_sel.injected_paths


# ---------------------------------------------------------------------------
# 三、管线集成：逐章注入、逐章追溯、超预算记录省略
# ---------------------------------------------------------------------------


async def test_pipeline_section_level_source_evidence(client, scripted_provider):
    """真实仓库分析（含实际源码正文）集成：不同章节注入不同源码摘录并显式记录省略。"""

    def outline_hook(prompt: str) -> str:
        return json.dumps(
            {
                "sections": [
                    {
                        "section_id": "section-1",
                        "title": "缓存机制：LRU 淘汰与过期策略",
                        "purpose": "讲清缓存实现",
                        "section_purpose": "拆解缓存淘汰与过期实现",
                        "main_question": "缓存如何淘汰与过期",
                        "key_points": ["LRU 淘汰", "缓存过期", "cache"],
                        "key_claims": ["缓存淘汰策略决定命中率"],
                        "required_evidence": ["缓存实现源码"],
                        "new_information": "缓存淘汰与过期实现细节",
                        "previous_section_dependency": "无",
                        "avoid_repeating": [],
                        "author_analysis": "判断淘汰策略的代价",
                        "source_references": ["src/cache.py"],
                        "estimated_length": 400,
                    },
                    {
                        "section_id": "section-2",
                        "title": "请求路由与分发",
                        "purpose": "讲清路由",
                        "section_purpose": "拆解路由注册与分发实现",
                        "main_question": "请求如何路由与分发",
                        "key_points": ["router 路由", "请求分发"],
                        "key_claims": ["路由分发决定扩展性"],
                        "required_evidence": ["路由分发源码"],
                        "new_information": "路由注册与分发实现细节",
                        "previous_section_dependency": "承接缓存章节",
                        "avoid_repeating": [],
                        "author_analysis": "判断路由分发的适用边界",
                        "source_references": ["src/router.py"],
                        "estimated_length": 400,
                    },
                    {
                        "section_id": "section-3",
                        "title": "存储与检查点：WAL 落盘",
                        "purpose": "讲清持久化",
                        "section_purpose": "拆解 WAL 落盘与检查点实现",
                        "main_question": "数据如何落盘并压缩检查点",
                        "key_points": ["storage 存储", "checkpoint 检查点", "wal"],
                        "key_claims": ["WAL 与检查点决定持久化可靠性"],
                        "required_evidence": ["存储实现源码"],
                        "new_information": "WAL 与检查点实现细节",
                        "previous_section_dependency": "承接路由与调度章节",
                        "avoid_repeating": [],
                        "author_analysis": "判断持久化策略的代价",
                        "source_references": ["src/storage.py"],
                        "estimated_length": 400,
                    },
                ]
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["outline"] = outline_hook
    source_id = await _add_github_source(client, _analysis())
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "technical",
            "source_id": source_id,
            "target_words": 1200,
            "instruction": "面向后端开发者",
            "budgets": {
                "section_source_evidence": 220,
            },
        },
    )
    assert resp.status_code == 200, resp.text
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    diagnostics = run["context_diagnostics"]
    source_overview = diagnostics["source_evidence_overview"]
    by_section = {item["section_id"]: item for item in source_overview["sections"]}

    # 不同章节获得不同源码证据
    assert by_section["section-1"]["injected_file_paths"] == ["src/cache.py"]
    assert by_section["section-2"]["injected_file_paths"] == ["src/router.py"]
    assert by_section["section-3"]["injected_file_paths"] == ["src/storage.py"]
    assert len({tuple(item["injected_file_paths"]) for item in source_overview["sections"]}) == 3

    # 超预算显式记录被省略的证据
    assert "src/router.py" in by_section["section-1"]["omitted_file_paths"]
    assert "src/scheduler.py" in by_section["section-2"]["omitted_file_paths"]

    # 逐章追溯实际进入 Prompt 的源码摘录
    section_audits = {s["section_id"]: s for s in diagnostics["section_audits"]}
    assert section_audits["section-1"]["source_evidence_ids"] == ["ev-cache"]
    assert section_audits["section-2"]["source_evidence_ids"] == ["ev-router"]
    assert section_audits["section-3"]["source_evidence_ids"] == ["ev-storage"]
    assert "source_evidence_omitted_by_budget" in section_audits["section-1"]["incomplete_reasons"]
    assert "source_evidence_omitted_by_budget" in section_audits["section-2"]["incomplete_reasons"]

    # 实际进入 Prompt 的源码正文可追溯；未注入的源码不出现
    writing_prompts = scripted_provider.prompts.get("writing", [])
    assert len(writing_prompts) == 3
    assert "class LRUCache" in writing_prompts[0]
    assert "class Router" in writing_prompts[1]
    assert "class Scheduler" not in writing_prompts[1]
    assert "class Storage" in writing_prompts[2]

    # 每章生成结果保存实际使用的证据 ID 与来源路径
    writing_output = run["stage_outputs"]["writing"]
    written_by_id = {s["section_id"]: s for s in writing_output["sections"]}
    assert written_by_id["section-1"]["evidence_ids"] == ["ev-cache"]
    assert written_by_id["section-1"]["source_paths"] == ["src/cache.py"]
    assert written_by_id["section-2"]["evidence_ids"] == ["ev-router"]
    assert written_by_id["section-2"]["source_paths"] == ["src/router.py"]
    assert written_by_id["section-3"]["evidence_ids"] == ["ev-storage"]
    assert written_by_id["section-3"]["source_paths"] == ["src/storage.py"]


def test_index_has_no_evidence_returns_none():
    assert build_section_evidence_index({}) is None
    assert SectionEvidenceIndex({}).has_evidence() is False
