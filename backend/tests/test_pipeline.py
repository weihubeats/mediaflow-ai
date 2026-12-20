"""多阶段管线测试：ScriptedProvider 按阶段标记返回预置 JSON。

覆盖：全流程成功、阶段失败恢复、从指定阶段重生成、取消、无事务探针、
上下文截断、四种模式模板选择、标题选择、单章重生成、Token 记账。
"""

from __future__ import annotations

import asyncio
import json
import re

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult


class ScriptedProvider(AIProvider):
    """按 [mediaflow-stage:xxx] 标记返回预置产物的测试 Provider（可注入失败/探针）。"""

    name = "scripted"

    def __init__(self, *, fail_stages: set[str] | None = None, hooks=None):
        self.fail_stages = fail_stages or set()
        self.hooks = hooks or {}  # stage -> callable(prompt) -> str | raises
        self.calls: list[str] = []
        self.prompts: dict[str, list[str]] = {}

    @property
    def model(self) -> str:
        return "scripted-1"

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        prompt = request.prompt
        match = re.search(r"\[mediaflow-stage:(\w+)\]", prompt)
        stage = match.group(1) if match else "unknown"
        self.calls.append(stage)
        self.prompts.setdefault(stage, []).append(prompt)
        if stage in self.fail_stages:
            raise RuntimeError(f"模拟阶段失败: {stage}")
        hook = self.hooks.get(stage)
        if hook is not None:
            result_text = hook(prompt)
            if asyncio.iscoroutine(result_text) or isinstance(result_text, asyncio.Future):
                result_text = await result_text
            if isinstance(result_text, str):
                return GenerateResult(text=result_text, model=self.model, provider=self.name,
                                      input_tokens=len(prompt), output_tokens=len(result_text))
        return GenerateResult(text=self._canned(stage, prompt), model=self.model, provider=self.name,
                              input_tokens=len(prompt), output_tokens=100)

    async def health_check(self) -> dict:
        return {"ok": True, "message": "scripted ok"}

    def _canned(self, stage: str, prompt: str) -> str:
        if stage == "understand":
            return json.dumps({
                "summary": "这是一个关于性能优化工具的素材，测试用。",
                "key_points": ["要点一：性能提升", "要点二：易于集成", "要点三：开源"],
                "key_data": [{"value": "42% 提升", "context": "顺序写速度提升 42%"}],
                "key_entities": ["SQLite", "FTS5"],
                "technical_details": ["WAL 模式"],
                "architecture": "分层架构",
                "advantages": ["简单"],
                "limitations": ["单机"],
                "recommended_angles": [{"name": "性能解读", "reason": "数据扎实"}],
                "target_audience": "后端开发者",
                "category": "tech_share",
            }, ensure_ascii=False)
        if stage == "source_research":
            return json.dumps({
                "answers": [],
                "findings": [],
                "unknowns": ["ScriptedProvider 未提供源码研究回答，保持未知"],
                "readme_claim_mismatches": [],
            }, ensure_ascii=False)
        if stage == "fact_extraction":
            return json.dumps({
                "facts": [
                    {"fact": "顺序写速度提升 42%", "source_ref": "第一章"},
                    {"fact": "默认开启 WAL 模式", "source_ref": "第二章"},
                ],
                "commands": ["pip install demo"],
                "code_snippets": [],
                "numbers": ["42%", "3.54"],
            }, ensure_ascii=False)
        if stage == "angle_selection":
            return json.dumps({
                "angle": "性能数据驱动的工具解读",
                "primary_question": "42% 的性能提升来自哪里，可信度如何",
                "rationale": "素材数据具体可信",
                "hook": "从 42% 这个数字说起",
                "excluded_angles": ["安装步骤教程", "全面功能罗列"],
            }, ensure_ascii=False)
        if stage == "editorial_brief":
            return json.dumps({
                "core_question": "42% 的性能提升来自哪里，这样的数据可信吗？",
                "target_reader": "正在评估是否引入该性能优化工具的后端开发者",
                "reader_pain": "性能数字很多，但难以判断测量口径与真实收益",
                "central_thesis": (
                    "性能提升的可信度取决于测量口径与实现机制，而不是单次演示结果；"
                    "真正需要判断的是 WAL 模式带来的代价与边界"
                ),
                "key_evidence": ["顺序写速度提升 42%", "默认开启 WAL 模式"],
                "competing_view": "另一种看法是：在单机低并发场景下，这些性能差异可能不足以抵消引入成本",
                "author_insight": (
                    "从现有实现来看，顺序写提升 42% 与 WAL 模式密切相关；"
                    "如果负载以随机写为主，这一优势可能缩小，因此需要先确认自己的写入模式"
                ),
                "article_angle": "性能数据驱动的工具解读：从 42% 这个数字拆解机制与适用边界",
                "excluded_topics": ["pip install 安装步骤", "与性能无关的功能罗列"],
                "article_value": "读者能判断该工具是否匹配自己的写入场景，并知道如何核对性能数据",
            }, ensure_ascii=False)
        if stage == "outline":
            return json.dumps({
                "sections": [
                    {"section_id": "section-1", "title": "认识这个工具", "purpose": "建立认知",
                     "key_points": ["性能提升 42%"], "source_references": ["第一章"], "estimated_length": 700,
                     "section_purpose": "提出性能数据的可信度问题",
                     "main_question": "42% 的提升来自哪里，可信度如何",
                     "key_claims": ["性能提升需要结合测量口径判断"],
                     "required_evidence": ["顺序写速度提升 42%"],
                     "new_information": "提出判断性能数据可信度的标准",
                     "previous_section_dependency": "无，开篇提出问题",
                     "avoid_repeating": ["后续章节不重复介绍工具背景"],
                     "author_analysis": "说明为什么单次演示数据不足以证明性能优势"},
                    {"section_id": "section-2", "title": "核心设计", "purpose": "讲清原理",
                     "key_points": ["WAL 模式"], "source_references": ["第二章"], "estimated_length": 900,
                     "section_purpose": "拆解 WAL 模式与顺序写性能的关系",
                     "main_question": "WAL 模式如何影响顺序写性能",
                     "key_claims": ["WAL 模式是顺序写提升的关键机制"],
                     "required_evidence": ["默认开启 WAL 模式"],
                     "new_information": "给出机制层面的实现解释与代价",
                     "previous_section_dependency": "承接第一章提出的可信度问题",
                     "avoid_repeating": ["不重复第一章的问题背景"],
                     "author_analysis": "分析 WAL 模式在随机写场景下的代价与边界"},
                    {"section_id": "section-3", "title": "上手实践", "purpose": "给行动路径",
                     "key_points": ["pip install demo"], "source_references": ["命令"], "estimated_length": 700,
                     "section_purpose": "说明如何在自己的场景验证收益",
                     "main_question": "怎样验证该工具在自己的写入场景是否有效",
                     "key_claims": ["验证收益需要匹配自己的写入模式"],
                     "required_evidence": ["pip install demo"],
                     "new_information": "给出可执行的验证路径与前提",
                     "previous_section_dependency": "基于第二章的机制选择验证指标",
                     "avoid_repeating": ["不重复机制原理与性能数字"],
                     "author_analysis": "判断哪些场景验证成本低、哪些场景容易误判"},
                    {"section_id": "section-4", "title": "适合谁用", "purpose": "收束人群",
                     "key_points": ["后端开发者"], "source_references": ["第一章"], "estimated_length": 500,
                     "section_purpose": "给出适用与不适用的判断清单",
                     "main_question": "哪些团队适合采用，哪些应该观望",
                     "key_claims": ["采用前需要确认写入模式与维护成本"],
                     "required_evidence": ["后端开发者"],
                     "new_information": "给出明确的适用边界与待验证问题",
                     "previous_section_dependency": "收束前三章的分析结论",
                     "avoid_repeating": ["不重复前文论据，只给判断"],
                     "author_analysis": "给出读者可以直接执行的判断依据"},
                ]
            }, ensure_ascii=False)
        if stage == "outline_review":
            return json.dumps({"ok": True, "issues": [], "revised_outline": None}, ensure_ascii=False)
        if stage == "writing":
            section_title = ""
            m = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
            if m:
                section_title = m.group(3).strip()
            return (
                f"### {section_title}\n\n"
                "本章围绕要点展开：顺序写速度提升 42% 的背后是 WAL 模式的功劳。"
                "测试正文内容，用于验证组装与重复检测逻辑。" * 3
            )
        if stage == "title_generation":
            return json.dumps({
                "titles": [
                    {"title": f"标题方案 {i}：42% 的性能提升从哪来", "type": "tech_value",
                     "formula": "数字结果型", "explanation": "数字前置", "score": 8.0 + i * 0.1}
                    for i in range(1, 7)
                ]
            }, ensure_ascii=False)
        if stage == "quality_review":
            return json.dumps({"score": 7.5, "issues": [], "suggestions": ["第二段可以更紧凑"]}, ensure_ascii=False)
        if stage == "deai":
            tail = prompt.split("文章全文：", 1)[-1]
            return tail.strip() if tail.strip() else "### 兜底\n\n去 AI 味输出异常"
        return "OK"


async def _wait_run_status(client, run_id: str, timeout: float = 15.0) -> dict:
    for _ in range(int(timeout * 10)):
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
    return run


async def test_final_technical_review_runs_and_reports(client, scripted_provider):
    """最终技术审查阶段：deai 之后产出可定位的技术审查报告并进入 final_validation。"""
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
        "target_words": 1200,
    })
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    assert "technical_review" in run["completed_stages"]
    tech = run["stage_outputs"]["technical_review"]
    assert "report" in tech
    assert {"VERIFIED", "INFERENCE", "UNSUPPORTED"} <= set(tech["report"]["verdicts"].keys())
    assert isinstance(tech["report"]["claims"], list)
    assert isinstance(tech["report"]["problems"], list)

    final = run["stage_outputs"]["final_validation"]
    assert "technical_review" in final
    assert "technical_review" in final["checks"]
    assert "verdicts" in final["checks"]["technical_review"]


async def test_full_pipeline_success(client, scripted_provider):
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
        "manual_title": "性能优化工具",
        "instruction": "突出性能数据",
        "target_words": 2000,
    })
    assert resp.status_code == 200
    body = resp.json()
    run_id = body["run"]["id"]
    run = await _wait_run_status(client, run_id)

    assert run["status"] == "SUCCESS", run.get("error_message")
    # 20 阶段全部完成（含文章类型选择、定向研究、编辑质量审查、风格润色、质量修订与最终技术审查）
    assert len(run["completed_stages"]) == 20
    # AI 阶段有 StageRun 记录（含模板版本——第八节）；纯本地阶段无 AI 调用不记账
    local_stages = {
        "source_analysis",
        "article_type_selection",
        "source_research",
        "targeted_research",
        "article_assembly",
        "editorial_quality_review",
        "technical_review",
        "final_validation",
    }
    if (run["stage_outputs"].get("quality_revise") or {}).get("skipped"):
        local_stages.add("quality_revise")
    ai_stages = set(run["completed_stages"]) - local_stages
    stage_keys = {s["stage_key"] for s in run["stage_runs"]}
    assert ai_stages <= stage_keys
    assert all(s["template_version"] for s in run["stage_runs"])
    # 文章已创建（final 阶段落库）
    assert run["article_id"]
    article = (await client.get(f"/api/v1/articles/{run['article_id']}")).json()
    assert article["content"].startswith("###")
    assert "42%" in article["content"]
    # 标题候选 6 个（第六节）
    titles = run["stage_outputs"]["title_generation"]["titles"]
    assert len(titles) == 6
    assert {"tech_value", "opinion"} & {t["type"] for t in titles} or all(t["type"] for t in titles)
    # Token 记账（第八节）
    assert run["total_input_tokens"] > 0
    # Prompt 版本记录
    assert run["prompt_versions"]["understand"]["template"] == "understand"
    # 文章有 AI 版本
    versions = (await client.get(f"/api/v1/articles/{run['article_id']}/versions")).json()
    assert versions[0]["source"] == "ai"


async def test_stage_failure_preserves_progress_and_resume(client, scripted_provider):
    scripted_provider.fail_stages = {"writing"}
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": "顺序写速度提升 42% 的测试素材。",
        "target_words": 1500,
    })
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "FAILED"
    assert "阶段 writing 失败" in run["error_message"]
    # 已成功阶段保留（第二节：不要每次失败都重新抓取/重来）
    assert set(run["completed_stages"]) == {"source_analysis", "understand",
                                            "article_type_selection", "source_research",
                                            "fact_extraction", "angle_selection", "editorial_brief",
                                            "outline", "outline_review", "targeted_research"}
    understand_calls_before = scripted_provider.prompts.get("understand", []).__len__()

    # 恢复：从失败阶段继续
    scripted_provider.fail_stages = set()
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    # understand 没有被重新调用（断点续跑复用输出）
    assert len(scripted_provider.prompts.get("understand", [])) == understand_calls_before


async def test_resume_from_specified_stage(client, scripted_provider):
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": "测试素材，速度提升 42%。", "target_words": 1200,
    })
    run_id = resp.json()["run"]["id"]
    await _wait_run_status(client, run_id)

    # 用户主动从 outline 重新生成（丢弃其后阶段）
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume", json={"from_stage": "outline"})
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    # outline 之后阶段重跑了：writing 有新的调用，understand 没有
    assert len(scripted_provider.prompts.get("understand", [])) == 1


async def test_resume_from_understand_restores_material_context(client, scripted_provider):
    """从 understand 续跑（跳过 source_analysis）时仍需从来源重新装载素材，不能给空内容。"""
    material = "恢复上下文唯一标记：顺序写吞吐提升 42%。"
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": material, "target_words": 1200,
    })
    run_id = resp.json()["run"]["id"]
    await _wait_run_status(client, run_id)

    resp = await client.post(
        f"/api/v1/pipeline/runs/{run_id}/resume", json={"from_stage": "understand"}
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    understand_prompts = scripted_provider.prompts.get("understand", [])
    assert len(understand_prompts) == 2
    assert material in understand_prompts[-1]


async def test_cancel_preserves_completed_stages(client, scripted_provider, fast_worker):
    await client._transport.app.state.container.worker.stop()
    await fast_worker.start()
    try:
        # writing 阶段挂起（事件等待，模拟长调用）
        gate = asyncio.Event()

        async def slow_writing(prompt: str) -> str:
            await gate.wait()
            return "### x\n\n内容"

        scripted_provider.hooks["writing"] = slow_writing
        resp = await client.post("/api/v1/pipeline/runs", json={
            "mode": "creative", "manual_text": "素材 42%。", "target_words": 800,
        })
        run_id = resp.json()["run"]["id"]
        task_id = resp.json()["task"]["id"]

        for _ in range(50):
            await asyncio.sleep(0.1)
            run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
            task_now = (await client.get(f"/api/v1/tasks/{task_id}")).json()
            if run["current_stage"] == "writing" and task_now["status"] == "RUNNING":
                break
        await client.post(f"/api/v1/pipeline/runs/{run_id}/cancel")
        gate.set()

        for _ in range(50):
            await asyncio.sleep(0.1)
            run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
            if run["status"] == "CANCELLED":
                break
        assert run["status"] == "CANCELLED"
        assert {"source_analysis", "understand", "fact_extraction",
                "angle_selection", "editorial_brief", "outline", "outline_review"} <= set(
            run["completed_stages"]
        )
        # 取消后恢复跑完
        resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
        run = await _wait_run_status(client, run_id)
        assert run["status"] == "SUCCESS"
    finally:
        await fast_worker.stop()


async def test_no_db_txn_during_ai_calls(client, scripted_provider):
    """探针：AI 调用期间用独立连接写库——若管线持有事务会撞锁。"""
    container = client._transport.app.state.container

    async def probe_write(prompt: str) -> str:

        from mediaflow.models.setting import Setting

        async with container.session_factory() as session:
            session.add(Setting(key=f"probe_writing_{len(scripted_provider.calls)}", value={"p": 1}))
            await session.commit()
        return "### 探针章节\n\n正文内容 42%。"

    scripted_provider.hooks["writing"] = probe_write
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": "素材，42%。", "target_words": 600,
    })
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"


async def test_context_truncation_note(client, scripted_provider):
    """超预算素材被截断并附带系统提示（模型可见）。"""
    long_material = "性能提升 42%。" + ("细节内容。" * 13000)
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": long_material, "target_words": 1000,
    })
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    understand_prompt = scripted_provider.prompts["understand"][0]
    assert "因上下文预算被截断" in understand_prompt
    assert len(understand_prompt) < len(long_material)


async def test_faithful_mode_skips_deai_and_uses_faithful_template(client, scripted_provider):
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "faithful",
        "manual_text": "Original English paragraph one.\n\nOriginal English paragraph two with 42% numbers.",
        "target_words": 1000,
    })
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    # 忠实模式使用 faithful 模板（第八节：记录实际使用的 Prompt 版本）
    assert run["prompt_versions"]["writing"]["template"] == "faithful"
    # 忠实模式跳过去 AI 味（保持忠实性）
    assert run["stage_outputs"]["deai"]["skipped"] is True


async def test_select_title_updates_article(client, scripted_provider):
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": "素材 42%。", "target_words": 800,
    })
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    article_id = run["article_id"]

    picked = "我选的标题：42% 之谜"
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/title", json={"title": picked})
    assert resp.status_code == 200
    assert resp.json()["selected_title"] == picked
    article = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert article["title"] == picked


async def test_edit_outline_then_continue(client, scripted_provider):
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": "素材 42%。", "target_words": 1500,
    })
    run_id = resp.json()["run"]["id"]
    await _wait_run_status(client, run_id)

    new_outline = {"sections": [
        {"section_id": "section-1", "title": "新的第一章", "purpose": "p",
         "key_points": ["42%"], "source_references": [], "estimated_length": 700},
        {"section_id": "section-2", "title": "新的第二章", "purpose": "p",
         "key_points": ["WAL"], "source_references": [], "estimated_length": 400},
        {"section_id": "section-3", "title": "新的第三章", "purpose": "p",
         "key_points": ["安装"], "source_references": [], "estimated_length": 400},
    ]}
    resp = await client.put(f"/api/v1/pipeline/runs/{run_id}/outline", json=new_outline)
    assert resp.status_code == 200
    run = resp.json()
    assert run["stage_outputs"]["outline"]["sections"][0]["title"] == "新的第一章"
    # 大纲之后的阶段被丢弃
    assert "writing" not in run["stage_outputs"]
    assert run["status"] == "PENDING"

    # 继续生成
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    writing = run["stage_outputs"]["writing"]["sections"]
    assert [s["title"] for s in writing][:1] == ["新的第一章"]


async def test_regenerate_single_section(client, scripted_provider):
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": "素材 42%。", "target_words": 1600,
    })
    run_id = resp.json()["run"]["id"]
    await _wait_run_status(client, run_id)
    writing_calls_before = len(scripted_provider.prompts.get("writing", []))

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/sections/section-2/regenerate")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    # 只重写了 1 个章节（第五节：允许单独重新生成某个章节）
    assert len(scripted_provider.prompts.get("writing", [])) - writing_calls_before == 1
    assert run["stage_outputs"]["writing"]["regenerated_only"] == "section-2"


async def test_source_based_run_with_github_analysis(client, scripted_provider):
    """GitHub 来源运行：source_analysis 结合 RepositoryAnalysis（第三节）。"""
    # 直接造一个 FETCHED 的 GitHub 来源
    from mediaflow.models.source import SOURCE_FETCHED, Source
    from mediaflow.sources.urls import url_hash

    container = client._transport.app.state.container
    async with container.session_factory() as session:
        source = Source(
            url="https://github.com/o/r", url_hash=url_hash("https://github.com/o/r") + "x",
            source_type="github", target_kind="repo", fetch_status=SOURCE_FETCHED,
            title="o/r", content="这是仓库 README 与说明内容，速度提升 42%。",
            analysis={
                "project": "o/r",
                "sections": [{"key": "project_overview", "title": "项目概览",
                              "content": "Stars 100", "evidence": [{"kind": "api", "ref": "/repos/o/r"}]}],
                "extracted_images": [],
                "sampling": {"files": [{"path": "src/main.py", "category": "source", "chars": 100}]},
                "note": "确定性报告",
            },
            metadata_json={"branch": "main"},
        )
        session.add(source)
        await session.commit()
        source_id = source.id

    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "technical", "source_id": source_id, "target_words": 1500,
        "instruction": "面向后端开发者",
    })
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    # technical 模式使用 technical 模板
    assert run["prompt_versions"]["writing"]["template"] == "technical"
    # 理解阶段的 prompt 注入了 GitHub 分析
    understand_prompt = scripted_provider.prompts["understand"][0]
    assert "GitHub 仓库分析" in understand_prompt
    assert "Stars 100" in understand_prompt
    # technical 写作 prompt 注入仓库分析报告
    assert any("仓库分析报告" in p for p in scripted_provider.prompts.get("writing", []))
    assert run["article_id"]


async def test_prompt_version_recorded_and_listed(client, scripted_provider):
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": "素材 42%。", "target_words": 800,
    })
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    pv = run["prompt_versions"]
    assert {"understand", "outline", "writing", "title_generation", "deai"} <= set(pv)

    # Prompt 管理列表（第七节）
    listing = (await client.get("/api/v1/prompts")).json()
    keys = {t["key"] for t in listing["templates"]}
    assert {"understand", "outline", "article", "faithful", "titles", "deai"} <= keys

    # 编辑模板 → 版本 +1，可查历史
    current = (await client.get("/api/v1/prompts/titles")).json()
    edited = current["content"] + "\n{# edited #}"
    put = (await client.put("/api/v1/prompts/titles", json={"content": edited})).json()
    assert put["version"] == current["version"] + 1
    versions = (await client.get("/api/v1/prompts/titles/versions")).json()
    assert versions[0]["version"] == put["version"]

    # 风格规则注入（第七节）
    await client.put("/api/v1/prompts/style-rules", json={"rules": "多用短句"})
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": "素材 42%。", "target_words": 800,
    })
    run_id = resp.json()["run"]["id"]
    await _wait_run_status(client, run_id)
    assert "多用短句" in scripted_provider.prompts["title_generation"][-1]


async def test_invalid_run_rejected(client):
    resp = await client.post("/api/v1/pipeline/runs", json={"mode": "creative"})
    assert resp.status_code == 422
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "nonsense", "manual_text": "x" * 100,
    })
    assert resp.status_code == 422


def test_compact_github_analysis_records_report_and_warning():
    """GitHub 分析压缩记录详细统计与截断告警（不静默丢失文件索引）。"""
    from mediaflow.pipeline.context import GenerationContext
    from mediaflow.pipeline.stages import _compact_github_analysis

    files = [
        {
            "path": f"src/mod_{i:02d}.py", "category": "source", "chars": 800,
            "evidence_type": "SOURCE_CODE", "excerpt": "源码摘录内容 " * 10,
            "line_start": 1, "line_end": 6,
        }
        for i in range(37)
    ]
    sections = [
        {
            "key": f"section_{i}", "title": f"章节{i}",
            "content": "章节详细正文。" * 150,
            "evidence": [{"kind": "file", "ref": f"src/mod_{i:02d}.py",
                          "path": f"src/mod_{i:02d}.py", "line_start": 1, "line_end": 6}],
        }
        for i in range(10)
    ]
    analysis = {
        "project": "o/r", "repo_url": "https://github.com/o/r", "branch": "main",
        "commit_sha": "abc1234", "sections": sections,
        "sampling": {"files": files},
    }
    ctx = GenerationContext(run_id="run-compact")
    compact = _compact_github_analysis(ctx, "writing", analysis, 6000)
    assert compact is not None
    assert len(json.dumps(compact, ensure_ascii=False)) <= 6000
    assert compact["sampling"]["files"]
    assert compact["evidence_index"]
    assert compact["commit_sha"] == "abc1234"
    entry = next(e for e in ctx.context_report if e.get("kind") == "compression")
    for key in ("original_size_chars", "final_size_chars", "budget_chars",
                "original_sections", "retained_sections", "original_files",
                "retained_files", "original_evidence", "retained_evidence",
                "dropped_file_paths", "dropped_evidence_ids",
                "truncated_sections", "truncation_reason", "budget_exceeded"):
        assert key in entry, key
    assert entry["final_size_chars"] <= 6000
    assert ctx.warnings and "上下文截断" in ctx.warnings[-1]


async def test_invalid_json_triggers_one_format_repair_retry(client, scripted_provider):
    """模型输出无 JSON 时自动用「只输出 JSON」修复调用重试一次并成功。"""
    calls = {"n": 0}

    def flaky_understand(prompt: str):
        calls["n"] += 1
        if calls["n"] == 1:
            return "我先说明一下思路：这是一段没有 JSON 的解释文字。"
        return None  # 第二次走 canned 合法 JSON

    scripted_provider.hooks["understand"] = flaky_understand
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
        "target_words": 1200,
    })
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert calls["n"] == 2
    rows = [s for s in run["stage_runs"] if s["stage_key"] == "understand"]
    assert len(rows) == 1
    assert rows[0]["status"] == "SUCCESS"
    assert rows[0]["output"]["json_repair"] is True


async def test_invalid_json_repair_failure_still_classified(client, scripted_provider):
    """修复重试仍不是 JSON：保留 invalid_json 分类与失败信息。"""
    scripted_provider.hooks["understand"] = lambda prompt: "抱歉，我无法输出 JSON"
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
        "target_words": 1200,
    })
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "FAILED"
    assert "非法 JSON" in run["error_message"]
    assert "格式修复" in run["error_message"]
    rows = [s for s in run["stage_runs"] if s["stage_key"] == "understand"]
    assert len(rows) == 1
    assert rows[0]["status"] == "FAILED"
    assert rows[0]["error_code"] == "invalid_json"
