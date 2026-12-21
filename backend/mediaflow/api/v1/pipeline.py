"""生成管线 API（第九节）+ Prompt 管理 API（第七节）。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.api.v1.tasks import task_to_item
from mediaflow.core.errors import NotFoundError, ValidationError

router = APIRouter(tags=["pipeline"])


@router.post("/pipeline/runs")
async def create_run(request: Request, body: dict) -> dict:
    """创建生成运行并入队（支持单/多 source_ids、article_id、manual_text 组合及生成开关）。"""
    container = get_container(request)
    body = body or {}
    raw_source_ids = body.get("source_ids")
    source_ids = [str(s) for s in raw_source_ids if s] if isinstance(raw_source_ids, list) else None
    result = await container.pipeline_service.create_run(
        mode=str(body.get("mode") or "creative"),
        source_id=body.get("source_id"),
        source_ids=source_ids,
        article_id=body.get("article_id"),
        instruction=str(body.get("instruction") or ""),
        target_words=body.get("target_words"),
        manual_text=body.get("manual_text"),
        manual_title=str(body.get("manual_title") or ""),
        style_rules=str(body.get("style_rules") or ""),
        budgets=body.get("budgets") if isinstance(body.get("budgets"), dict) else None,
        image_budget=body.get("image_budget"),  # 非对象值由服务层严格校验返回 422
        image_preferences=body.get("image_preferences") if isinstance(body.get("image_preferences"), dict) else None,
        platform=str(body.get("platform") or "generic"),
        article_type=str(body.get("article_type") or ""),
        body_style_context=body.get("style_context"),
        use_style=body.get("use_style"),
        auto_deai=bool(body.get("auto_deai", True)),
        auto_title=bool(body.get("auto_title", True)),
    )
    return {
        "run": result["run"],
        "task": task_to_item(await container.task_service.get(result["task_id"])),
    }


@router.get("/pipeline/runs")
async def list_runs(
    request: Request,
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    return await container.pipeline_service.list_runs(status=status, limit=limit, offset=offset)


@router.get("/pipeline/stages")
async def stage_catalog(request: Request) -> dict:
    """阶段目录（前端渲染用）。"""
    from mediaflow.pipeline.stages import STAGE_LABELS, STAGE_SEQUENCE

    return {"stages": [{"key": key, "label": STAGE_LABELS[key]} for key in STAGE_SEQUENCE]}


@router.get("/pipeline/runs/{run_id}")
async def get_run(run_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.pipeline_service.get_run(run_id)


@router.get("/pipeline/runs/{run_id}/model-eval")
async def model_eval_run(run_id: str, request: Request) -> dict:
    """单 run 的跨模型统一质量评测（确定性，不用模型自评分）。"""
    container = get_container(request)
    return await container.model_eval_service.evaluate_run(run_id)


@router.post("/pipeline/runs/model-compare")
async def model_compare(request: Request, body: dict) -> dict:
    """同一素材/配置下多个 run 的并排质量对比。body: {"run_ids": [...]}。"""
    container = get_container(request)
    run_ids = (body or {}).get("run_ids")
    if not isinstance(run_ids, list):
        raise ValidationError("run_ids 必须是字符串数组")
    return await container.model_eval_service.compare([str(x) for x in run_ids])


@router.post("/pipeline/runs/{run_id}/regression-record")
async def create_regression_record(run_id: str, request: Request, body: dict | None = None) -> dict:
    """把指定 run 记录为固定回归实验（OpenIDEA 同 commit/同素材），支持人工评价。"""
    container = get_container(request)
    payload = body or {}
    fixture = payload.get("fixture") if isinstance(payload.get("fixture"), dict) else None
    manual = (
        payload.get("manual_evaluation")
        if isinstance(payload.get("manual_evaluation"), dict)
        else None
    )
    record = await container.regression_service.record_run(
        run_id,
        fixture=fixture,
        manual_evaluation=manual,
        notes=str(payload.get("notes") or ""),
    )
    return {"record": record}


@router.get("/pipeline/runs/{run_id}/regression-explain")
async def explain_run_regression(run_id: str, request: Request) -> dict:
    """不落库回答验收问题：为什么写成这样/哪个阶段出问题/用了哪个 Prompt/哪些素材未进入/哪些问题未修复/是否改善。"""
    container = get_container(request)
    return await container.regression_service.explain_run(run_id)


@router.get("/pipeline/regression/history")
async def list_regression_history(
    request: Request,
    fixture_id: str | None = Query(default="openidea"),
) -> dict:
    container = get_container(request)
    records = container.regression_service.list_records(fixture_id=fixture_id)
    return {"records": records, "count": len(records), "fixture_id": fixture_id}


@router.get("/pipeline/regression/records/{record_id}")
async def get_regression_record(record_id: str, request: Request) -> dict:
    container = get_container(request)
    return {"record": container.regression_service.get_record(record_id)}


@router.get("/pipeline/regression/records/{record_id}/explain")
async def explain_regression_record(
    record_id: str,
    request: Request,
    previous_id: str | None = Query(default=None),
) -> dict:
    container = get_container(request)
    return container.regression_service.explain_record(
        record_id, previous_id=previous_id
    )


@router.put("/pipeline/regression/records/{record_id}/manual-evaluation")
async def update_regression_manual_evaluation(
    record_id: str, request: Request, body: dict
) -> dict:
    container = get_container(request)
    manual = (body or {}).get("manual_evaluation")
    if not isinstance(manual, dict):
        manual = body or {}
    record = container.regression_service.update_manual_evaluation(record_id, manual)
    return {"record": record}


@router.post("/pipeline/regression/compare")
async def compare_regression_records(request: Request, body: dict | None = None) -> dict:
    container = get_container(request)
    payload = body or {}
    return container.regression_service.compare(
        before_id=payload.get("before_id"),
        after_id=payload.get("after_id"),
        fixture_id=payload.get("fixture_id", "openidea"),
    )


@router.get("/pipeline/articles/{article_id}/cost")
async def get_article_cost(article_id: str, request: Request) -> dict:
    """单篇文章累计 Token 与估算费用（跨所有生成 run；未配置价格时 estimated_cost 为 null）。"""
    container = get_container(request)
    return await container.pipeline_service.article_cost(article_id)


@router.post("/pipeline/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.pipeline_service.cancel_run(run_id)


@router.post("/pipeline/runs/{run_id}/resume")
async def resume_run(run_id: str, request: Request, body: dict | None = None) -> dict:
    """断点续跑；body.from_stage 指定起始阶段（用户主动重新生成）。"""
    container = get_container(request)
    from_stage = (body or {}).get("from_stage")
    result = await container.pipeline_service.resume_run(run_id, from_stage=from_stage)
    return {
        "run": result["run"],
        "task": task_to_item(await container.task_service.get(result["task_id"])),
    }


@router.post("/pipeline/runs/{run_id}/regenerate")
async def regenerate_run(run_id: str, request: Request, body: dict | None = None) -> dict:
    """重新生产：以原 run 素材配置为模板全链路重跑，产出写回同一篇文章。

    body.instruction / body.target_words / body.article_type 可覆盖；
    模型取当前 AI 设置（换模型后重产即生效）。
    """
    container = get_container(request)
    body = body or {}
    result = await container.pipeline_service.regenerate_run(
        run_id,
        instruction=body.get("instruction"),
        target_words=body.get("target_words"),
        interrupt=bool(body.get("interrupt")),
        article_type=body.get("article_type"),
    )
    return {
        "run": result["run"],
        "task": task_to_item(await container.task_service.get(result["task_id"])),
        "from_run_id": result["from_run_id"],
    }


@router.put("/pipeline/runs/{run_id}/outline")
async def edit_outline(run_id: str, request: Request, body: dict) -> dict:
    """人工编辑大纲后继续生成（第四节：支持人工编辑大纲）。"""
    container = get_container(request)
    if not isinstance(body, dict) or "sections" not in body:
        raise ValidationError('大纲格式：{"sections": [...]}')
    return await container.pipeline_service.edit_outline(run_id, body)


@router.post("/pipeline/runs/{run_id}/sections/{section_id}/regenerate")
async def regenerate_section(run_id: str, section_id: str, request: Request) -> dict:
    """单独重新生成某个章节（第五节）。"""
    container = get_container(request)
    result = await container.pipeline_service.regenerate_section(run_id, section_id)
    return {
        "run": result["run"],
        "task": task_to_item(await container.task_service.get(result["task_id"])),
    }


@router.post("/pipeline/runs/{run_id}/title")
async def select_title(run_id: str, request: Request, body: dict) -> dict:
    """用户选择标题（第六节）。"""
    container = get_container(request)
    return await container.pipeline_service.select_title(run_id, str((body or {}).get("title") or ""))


@router.post("/pipeline/runs/{run_id}/titles/regenerate")
async def regenerate_titles(run_id: str, request: Request, body: dict | None = None) -> dict:
    """重新生成候选标题（不覆盖文章正文）。"""
    container = get_container(request)
    instruction = str((body or {}).get("instruction") or "")
    return await container.pipeline_service.regenerate_titles(run_id, instruction=instruction)


# ---- 事实核查与来源证据链（Prompt 01） ----


@router.get("/pipeline/runs/{run_id}/facts")
async def list_run_facts(run_id: str, request: Request) -> dict:
    """列出运行的全部事实、证据定位、核验状态、冲突与覆盖率。"""
    container = get_container(request)
    return await container.pipeline_service.list_facts(run_id)


@router.post("/pipeline/runs/{run_id}/facts/recheck")
async def recheck_run_facts(run_id: str, request: Request) -> dict:
    """重新执行确定性证据核查（保留人工确认/推测标记）。"""
    container = get_container(request)
    return await container.pipeline_service.recheck_facts(run_id)


@router.patch("/pipeline/runs/{run_id}/facts/{fact_id}")
async def update_run_fact(run_id: str, fact_id: str, request: Request, body: dict) -> dict:
    """人工确认事实或标记为推测：body.manual_override = confirmed | speculation | ""。"""
    container = get_container(request)
    override = str((body or {}).get("manual_override") or "")
    return await container.pipeline_service.update_fact(
        run_id, fact_id, manual_override=override
    )


# ---- Prompt 管理（第七节：在线编辑/版本/记录） ----


@router.get("/prompts")
async def list_prompts(request: Request) -> dict:
    container = get_container(request)
    from mediaflow.pipeline.prompt_catalog import PROMPT_CATEGORIES

    templates = await container.prompt_manager.list_templates()
    style_rules = await container.prompt_manager.style_rules()
    summary = await container.prompt_manager.prompt_provenance_summary()
    return {
        "templates": templates,
        "style_rules": style_rules,
        "summary": summary,
        "categories": PROMPT_CATEGORIES,
    }


@router.post("/prompts/validate")
async def validate_prompt(request: Request, body: dict) -> dict:
    """保存前 Jinja2 语法校验 + 变量提取（只读，不写库）。"""
    container = get_container(request)
    content = str((body or {}).get("content") or "")
    return container.prompt_manager.validate_template(content)


@router.get("/prompts/sync-status")
async def prompt_sync_status(request: Request) -> dict:
    """模板同步状态总览：过期需关注列表 + 各状态计数 + 每个模板的生命周期状态。

    只读，不触发同步；用于管理页展示「哪一个模板为什么没有生效」。
    """
    container = get_container(request)
    summary = await container.prompt_manager.prompt_provenance_summary()
    templates = await container.prompt_manager.list_templates()
    return {
        "summary": summary,
        "templates": [
            {
                "key": t["key"],
                "template_status": t["template_status"],
                "source": t["source"],
                "is_user_modified": t["is_user_modified"],
                "update_available": t["update_available"],
                "auto_update_allowed": t["auto_update_allowed"],
                "db_version": t["db_version"],
                "db_content_hash": t["db_content_hash"],
                "file_hash": t["file_hash"],
                "baseline_hash": t["baseline_hash"],
                "synced_at": t["synced_at"],
                "warning": t["warning"],
            }
            for t in templates
        ],
    }


@router.get("/prompts/{key}/sync-status")
async def prompt_sync_status_one(key: str, request: Request) -> dict:
    """单模板同步状态：含 DB↔文件 unified diff，供「查看差异后手动同步」使用。"""
    container = get_container(request)
    try:
        return await container.prompt_manager.sync_status(key)
    except KeyError as exc:
        raise NotFoundError(f"Prompt 模板不存在: {key}") from exc


@router.post("/prompts/sync-system")
async def sync_system_prompts(request: Request, body: dict | None = None) -> dict:
    """手动触发系统模板对齐（与启动时同一逻辑，幂等）。

    只自动升级未修改且内容仍等于基线的系统模板；用户修改行需逐条
    POST /prompts/{key}/sync-from-file 显式同步。legacy 行默认跳过，
    管理员确认无自定义后可传 {"force_legacy": true} 批量纳入系统管理。
    同步失败逐条记录，不抛 500。
    """
    container = get_container(request)
    force_legacy = bool((body or {}).get("force_legacy", False))
    return await container.prompt_manager.sync_system_templates(force_legacy=force_legacy)


@router.put("/prompts/style-rules")
async def update_style_rules(request: Request, body: dict) -> dict:
    """个人风格规则（第七节：注入写作要求）。"""
    container = get_container(request)
    rules = str((body or {}).get("rules") or "")
    return await container.prompt_manager.save_style_rules(rules)


@router.get("/prompts/{key}")
async def get_prompt(key: str, request: Request) -> dict:
    container = get_container(request)
    templates = await container.prompt_manager.list_templates()
    for template in templates:
        if template["key"] == key:
            return template
    raise NotFoundError(f"Prompt 模板不存在: {key}")


@router.put("/prompts/{key}")
async def update_prompt(key: str, request: Request, body: dict) -> dict:
    container = get_container(request)
    content = str((body or {}).get("content") or "")
    note = str((body or {}).get("note") or "")
    result = await container.prompt_manager.save(key, content, note=note)
    return result


@router.get("/prompts/{key}/versions")
async def prompt_versions(key: str, request: Request) -> list[dict]:
    container = get_container(request)
    return await container.prompt_manager.versions(key)


@router.get("/prompts/{key}/versions/diff")
async def prompt_version_diff(
    key: str,
    request: Request,
    from_version: int = Query(..., ge=1),
    to_version: int = Query(..., ge=1),
) -> dict:
    """两个历史版本之间的 unified diff。"""
    container = get_container(request)
    try:
        return await container.prompt_manager.version_diff(key, from_version, to_version)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc


@router.post("/prompts/{key}/versions/{version}/restore")
async def restore_prompt_version(key: str, version: int, request: Request) -> dict:
    """回滚到指定历史版本：基于历史内容生成新版本，不删除任何历史记录。"""
    container = get_container(request)
    try:
        return await container.prompt_manager.restore_version(key, version)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc


@router.post("/prompts/{key}/debug-render")
async def debug_render_prompt(key: str, request: Request, body: dict | None = None) -> dict:
    """Prompt 在线调试：纯本地 Jinja2 测试渲染 + 变量注入检查（不调用模型、不写库）。

    body.variables 省略时使用按实际调用点整理的示例变量；显式传入对象时严格按该对象渲染
    （用于验证缺失/为空/截断/未使用变量等场景）。
    """
    container = get_container(request)
    body = body or {}
    variables = body.get("variables")
    if variables is not None and not isinstance(variables, dict):
        raise ValidationError("variables 必须是对象（变量名 → 值）")
    style_rules = body.get("style_rules")
    if style_rules is not None and not isinstance(style_rules, str):
        raise ValidationError("style_rules 必须是字符串")
    style_context = body.get("style_context")
    if style_context is not None and not isinstance(style_context, str):
        raise ValidationError("style_context 必须是字符串")
    try:
        return await container.prompt_manager.debug_render(
            key,
            variables,
            style_rules=style_rules,
            style_context=style_context,
        )
    except KeyError as exc:
        raise NotFoundError(f"Prompt 模板不存在: {key}") from exc


@router.post("/prompts/{key}/debug-run")
async def debug_run_prompt(key: str, request: Request, body: dict | None = None) -> dict:
    """Prompt 单阶段调试（模式 2）：渲染后按当前模型配置真实调用一次模型。

    仅用于调试：不写库、不创建 Run、不改变当前生效 Prompt。可选 model 覆盖模型名，
    temperature / max_tokens / json_mode / system 控制单次请求；错误与输出统一脱敏。
    """
    import time

    from mediaflow.ai.base import GenerateRequest
    from mediaflow.ai.config import pin_provider_config
    from mediaflow.services.ai_service import _collect_secrets, _scrub_text
    from mediaflow.services.settings_service import SETTING_AI

    container = get_container(request)
    body = body or {}
    variables = body.get("variables")
    if variables is not None and not isinstance(variables, dict):
        raise ValidationError("variables 必须是对象（变量名 → 值）")
    render = await container.prompt_manager.debug_render(
        key,
        variables,
        style_rules=body.get("style_rules"),
        style_context=body.get("style_context"),
    )
    if render.get("render_error") or not render.get("rendered"):
        return {
            **render,
            "model_called": False,
            "model_output": "",
            "debug_error": "Prompt 渲染失败，未调用模型",
        }
    saved = await container.settings_service.get(SETTING_AI)
    model_override = str(body.get("model") or "").strip()
    config = (
        pin_provider_config(saved, model=model_override) if model_override else saved
    )
    secrets = _collect_secrets(config)
    provider = container.ai_service.build_provider(config)
    temperature = body.get("temperature")
    max_tokens = int(body.get("max_tokens") or 2000)
    effective_temperature = float(temperature) if temperature is not None else 0.7
    json_mode = bool(body.get("json_mode"))
    started = time.perf_counter()
    try:
        result = await provider.generate(
            GenerateRequest(
                prompt=str(render["rendered"]),
                system=str(body.get("system") or "").strip() or None,
                max_tokens=max_tokens,
                temperature=effective_temperature,
                json_mode=json_mode,
            )
        )
    except Exception as exc:  # noqa: BLE001 - 调试请求失败返回脱敏错误信息，不抛 500
        return {
            **render,
            "test_render": False,
            "model_called": True,
            "model_output": "",
            "debug_error": _scrub_text(str(exc) or exc.__class__.__name__, secrets),
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "model_params": {
                "model_override": model_override,
                "temperature": effective_temperature,
                "max_tokens": max_tokens,
                "json_mode": json_mode,
            },
        }
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return {
        **render,
        "test_render": False,
        "model_called": True,
        "disclaimer": (
            "单阶段模型调试会真实调用当前模型并消耗 Token；只返回结果，不写库、不创建 Run，"
            "也不会修改当前生效 Prompt。"
        ),
        "provider": result.provider,
        "model": result.model,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "finish_reason": result.finish_reason,
        "latency_ms": elapsed_ms,
        "model_output": _scrub_text(result.text or "", secrets),
        "model_params": {
            "model_override": model_override,
            "temperature": effective_temperature,
            "max_tokens": max_tokens,
            "json_mode": json_mode,
        },
    }



@router.post("/prompts/{key}/sync-from-file")
async def sync_prompt_from_file(key: str, request: Request) -> dict:
    """显式把当前 .j2 文件同步到数据库（不自动覆盖在线编辑）。"""
    container = get_container(request)
    try:
        return await container.prompt_manager.sync_from_file(key)
    except KeyError as exc:
        raise NotFoundError(f"Prompt 文件不存在: {key}") from exc

