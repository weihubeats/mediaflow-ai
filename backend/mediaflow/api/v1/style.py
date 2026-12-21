"""风格工场 API（第十节）。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.core.errors import ValidationError
from mediaflow.style.layered_config import (
    SETTING_STYLE_CONFIG,
    clean_style_config,
    merge_style_config,
    render_layered_style_guidance,
    resolve_layered_style,
)

router = APIRouter(prefix="/style", tags=["style"])


@router.get("/config")
async def get_style_config(request: Request) -> dict:
    """读取分层风格配置；未配置时返回内置默认值。"""
    container = get_container(request)
    raw = await container.settings_service.get(SETTING_STYLE_CONFIG)
    return clean_style_config(raw if isinstance(raw, dict) else None)


@router.put("/config")
async def update_style_config(request: Request, body: dict) -> dict:
    """更新分层风格配置（白名单清洗，部分更新基于默认配置）。"""
    container = get_container(request)
    current = await container.settings_service.get(SETTING_STYLE_CONFIG)
    merged = merge_style_config(current if isinstance(current, dict) else None, body)
    updated = await container.settings_service.update(SETTING_STYLE_CONFIG, merged)
    return clean_style_config(updated if isinstance(updated, dict) else merged)


@router.get("/config/resolve")
async def resolve_style_config(
    request: Request,
    platform: str = "",
    article_type: str = "",
    mode: str = "creative",
) -> dict:
    """预览某平台/文章类型组合下分层风格如何生效。"""
    container = get_container(request)
    raw = await container.settings_service.get(SETTING_STYLE_CONFIG)
    resolved = resolve_layered_style(
        raw if isinstance(raw, dict) else None,
        platform=platform,
        article_type=article_type,
        mode=mode,
    )
    return {
        **resolved,
        "rendered_guidance": render_layered_style_guidance(resolved),
    }


@router.get("/rules")
async def list_rules(
    request: Request,
    category: str | None = Query(default=None),
    platform: str | None = Query(default=None),
    article_type: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
) -> list[dict]:
    container = get_container(request)
    rules = await container.rule_service.list_rules(
        category=category, platform=platform, article_type=article_type, enabled=enabled
    )
    return [container.rule_service._serialize(r) for r in rules]  # noqa: SLF001


@router.get("/profile")
async def profile(request: Request) -> dict:
    """个人写作画像（第十节）。"""
    container = get_container(request)
    return await container.rule_service.profile()


@router.post("/rules")
async def add_rule(request: Request, body: dict) -> dict:
    """手动添加规则（合并语义：同指纹自动聚合证据）。"""
    container = get_container(request)
    body = body or {}
    rule, created = await container.rule_service.add_rule(
        category=str(body.get("category") or "LANGUAGE"),
        rule=str(body.get("rule") or ""),
        source="manual",
        confidence=float(body.get("confidence") or 0.9),
        platform=str(body.get("platform") or ""),
        article_type=str(body.get("article_type") or ""),
    )
    return {"created": created, "rule": container.rule_service._serialize(rule)}  # noqa: SLF001


@router.patch("/rules/{rule_id}")
async def update_rule(rule_id: str, request: Request, body: dict) -> dict:
    """规则启用/禁用/权重调整（第十节）。"""
    container = get_container(request)
    body = body or {}
    rule = await container.rule_service.update_rule(
        rule_id,
        rule=body.get("rule"),
        enabled=body.get("enabled"),
        weight=body.get("weight"),
    )
    return container.rule_service._serialize(rule)  # noqa: SLF001


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: str, request: Request) -> dict:
    container = get_container(request)
    await container.rule_service.delete_rule(rule_id)
    return {"deleted": rule_id}


@router.get("/conflicts")
async def conflicts(request: Request) -> list[dict]:
    """规则冲突报告（第六节：出现冲突时生成冲突报告）。"""
    container = get_container(request)
    return await container.rule_service.detect_conflicts()


@router.post("/rules/{keep_id}/merge/{drop_id}")
async def merge_rules(keep_id: str, drop_id: str, request: Request) -> dict:
    container = get_container(request)
    rule = await container.rule_service.merge_rules(keep_id, drop_id)
    return container.rule_service._serialize(rule)  # noqa: SLF001


@router.post("/rules/{rule_id}/contradiction")
async def record_contradiction(rule_id: str, request: Request, body: dict | None = None) -> dict:
    """记录一条与规则相悖的反例（Prompt 04 第三节）：保存并降低置信度。"""
    container = get_container(request)
    body = body or {}
    example = {
        "note": str(body.get("note") or body.get("example") or "用户标记反例")[:300],
        "article_id": str(body.get("article_id") or ""),
        "article_title": str(body.get("article_title") or ""),
        "source": str(body.get("source") or "manual"),
    }
    example = {key: value for key, value in example.items() if value}
    penalty = float(body.get("penalty") or 0.08)
    rule = await container.rule_service.record_contradiction(
        rule_id, example=example, penalty=max(0.01, min(0.3, penalty))
    )
    return container.rule_service._serialize(rule)  # noqa: SLF001


# ---- 终稿确认（第三节） ----


@router.post("/final-drafts")
async def confirm_final_draft(request: Request, body: dict) -> dict:
    container = get_container(request)
    body = body or {}
    result = await container.feedback_service.confirm_final_draft(
        article_id=str(body.get("article_id") or ""),
        platform=str(body.get("platform") or "generic"),
        article_type=str(body.get("article_type") or ""),
        note=str(body.get("note") or ""),
        auto_evolve=bool(body.get("auto_evolve", True)),
    )
    return result


@router.get("/final-drafts")
async def list_final_drafts(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> list[dict]:
    container = get_container(request)
    return await container.feedback_service.list_final_drafts(limit=limit)


@router.get("/final-drafts/preview/{article_id}")
async def preview_final_draft(article_id: str, request: Request) -> dict:
    """终稿确认前检查单预览（AI 初稿 vs 当前修改 Diff、去 AI 味状态、标题选择状态）。"""
    container = get_container(request)
    return await container.feedback_service.preview_final_draft(article_id)


@router.get("/final-drafts/{draft_id}")
async def get_final_draft(draft_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.feedback_service.get_final_draft(draft_id)


# ---- 提案审核（第六节） ----


@router.get("/proposals")
async def list_proposals(
    request: Request,
    status: str | None = Query(default="PENDING"),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict]:
    container = get_container(request)
    return await container.feedback_service.list_proposals(status=status, limit=limit)


@router.post("/proposals/{proposal_id}/approve")
async def approve_proposal(proposal_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.feedback_service.approve_proposal(proposal_id)


@router.post("/proposals/{proposal_id}/reject")
async def reject_proposal(proposal_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.feedback_service.reject_proposal(proposal_id)


# ---- 进化（第六节/第十一节） ----


@router.post("/evolution/run")
async def run_evolution(request: Request, body: dict | None = None) -> dict:
    """手动进化：分析最近 N 篇终稿，生成规则提案。"""
    container = get_container(request)
    body = body or {}
    return await container.evolution_service.run_manual_evolution(
        limit=int(body.get("limit") or 5),
        platform=body.get("platform"),
        article_type=body.get("article_type"),
    )


@router.get("/evolution/history")
async def evolution_history(request: Request, limit: int = Query(default=20, ge=1, le=100)) -> list[dict]:
    container = get_container(request)
    return await container.evolution_service.history(limit=limit)


@router.post("/evolution/{evolution_id}/undo")
async def undo_evolution(evolution_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.evolution_service.undo(evolution_id)


# ---- 范文导入（第七节 / Prompt：公众号文章范文导入与个人写作风格提取） ----


@router.post("/import")
async def import_articles(request: Request, body: dict) -> dict:
    """导入范文（公众号 URL / 普通 URL / Markdown / TXT / 粘贴全文）并提取写作风格。

    抓取失败不伪造成功：fetch_errors 带 manual_required/guidance，引导粘贴或上传文件。
    """
    container = get_container(request)
    body = body or {}
    return await container.style_reference_importer.import_references(
        urls=[str(u) for u in (body.get("urls") or [])],
        markdowns=body.get("markdowns") or [],
        texts=body.get("texts") or [],
        articles=body.get("articles") or [],
        files=body.get("files") or [],
        platform=str(body.get("platform") or ""),
        article_type=str(body.get("article_type") or ""),
    )


@router.get("/imported")
async def list_imported(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    platform: str | None = Query(default=None),
    article_type: str | None = Query(default=None),
) -> list[dict]:
    container = get_container(request)
    return await container.style_reference_importer.list_imported(
        limit=limit, platform=platform, article_type=article_type
    )


@router.get("/imported/{article_id}")
async def get_imported(article_id: str, request: Request) -> dict:
    """查看单篇范文的完整风格画像、规则建议、证据与代表样本。"""
    container = get_container(request)
    return await container.style_reference_importer.get_imported(article_id)


@router.delete("/imported/{article_id}")
async def delete_imported(article_id: str, request: Request) -> dict:
    """删除引用样本：清理其证据关系（PENDING 提案与 imported_article 来源规则），不动历史记录。"""
    container = get_container(request)
    return await container.style_reference_importer.delete_reference(article_id)


@router.get("/reference-profile")
async def reference_profile(
    request: Request,
    platform: str | None = Query(default=None),
    article_type: str | None = Query(default=None),
) -> dict:
    """历史范文聚合风格画像（StyleProfile，按平台/文章类型作用域隔离）。"""
    container = get_container(request)
    return await container.style_reference_importer.build_profile(
        platform=platform, article_type=article_type
    )


# ---- 语料检索（第八节） ----


@router.get("/corpus/search")
async def corpus_search(
    request: Request,
    q: str = Query(default="", max_length=100),
    platform: str | None = Query(default=None),
    article_type: str | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=50),
) -> list[dict]:
    container = get_container(request)
    hits = await container.corpus_service.search(
        q, platform=platform, article_type=article_type, limit=limit
    )
    return [
        {
            "draft_id": hit.draft_id,
            "title": hit.title,
            "platform": hit.platform,
            "article_type": hit.article_type,
            "snippet": hit.snippet,
            "score": hit.score,
        }
        for hit in hits
    ]


# ---- 风格上下文（第九节） ----


@router.get("/context-preview")
async def context_preview(
    request: Request,
    platform: str = Query(default="generic"),
    article_type: str = Query(default=""),
    q: str = Query(default=""),
) -> dict:
    container = get_container(request)
    context = await container.style_context_builder.build(
        platform=platform, article_type=article_type, keywords=q
    )
    result = context.to_dict()
    result["rendered"] = context.render()
    return result


@router.get("/articles/{article_id}/rules")
async def article_style_rules(article_id: str, request: Request) -> dict:
    """查看某篇文章生成时使用了哪些风格规则（Prompt 04 第六节）。"""
    container = get_container(request)
    return await container.rule_service.article_usage(article_id)


# ---- 风格试写（第十节 / Prompt 04 第五节：A/B 测试） ----


@router.post("/ab/run")
async def ab_run(request: Request, body: dict) -> dict:
    """A/B 试写：A 不注入个人风格，B 注入个人风格，并对比差异。

    传入 reference_article_id 时走「风格试写」：选择一篇历史范文 + 新主题，
    返回原始版本、风格化版本、差异说明、实际应用规则与未应用规则及原因。
    """
    container = get_container(request)
    body = body or {}
    reference_article_id = str(
        body.get("reference_article_id") or body.get("reference_id") or ""
    ).strip()
    if reference_article_id:
        return await container.ab_test_service.run_with_reference(
            topic=str(body.get("topic") or ""),
            reference_article_id=reference_article_id,
            platform=str(body.get("platform") or ""),
            article_type=str(body.get("article_type") or ""),
        )
    return await container.ab_test_service.run(
        topic=str(body.get("topic") or ""),
        platform=str(body.get("platform") or "generic"),
        article_type=str(body.get("article_type") or ""),
    )


@router.get("/ab/history")
async def ab_history(request: Request, limit: int = Query(default=20, ge=1, le=100)) -> list[dict]:
    container = get_container(request)
    return await container.ab_test_service.history(limit=limit)


@router.get("/ab/{test_id}")
async def ab_get(test_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.ab_test_service.get(test_id)


@router.post("/ab/{test_id}/choose")
async def ab_choose(test_id: str, request: Request, body: dict) -> dict:
    """选择更接近自己的版本（A/B）；选择结果会写入规则支持/反例证据。"""
    container = get_container(request)
    body = body or {}
    return await container.ab_test_service.pick(
        test_id, str(body.get("choice") or body.get("chosen") or "")
    )


@router.post("/test")
async def style_test(request: Request, body: dict) -> dict:
    """兼容旧接口：普通生成 vs 应用个人风格生成，并排展示（含 A/B 对比）。"""
    container = get_container(request)
    body = body or {}
    topic = str(body.get("topic") or "").strip()
    if not topic:
        raise ValidationError("试写主题不能为空")
    result = await container.ab_test_service.run(
        topic=topic,
        platform=str(body.get("platform") or "generic"),
        article_type=str(body.get("article_type") or ""),
    )
    return result

# ---- 作者品牌与写作习惯学习（Prompt 05） ----


@router.get("/brand/overview")
async def brand_overview(request: Request) -> dict:
    """作者品牌总览：当前配置、字段来源（手动/建议）、视觉排版习惯、待审核数量。"""
    container = get_container(request)
    return await container.brand_learning_service.get_overview()


@router.get("/brand/proposals")
async def brand_proposals(
    request: Request,
    status: str | None = Query(default="PENDING"),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[dict]:
    container = get_container(request)
    return await container.brand_learning_service.list_proposals(status=status, limit=limit)


@router.patch("/brand/proposals/{proposal_id}")
async def update_brand_proposal(proposal_id: str, request: Request, body: dict) -> dict:
    """采纳前手动修改建议内容（值/说明）。"""
    container = get_container(request)
    body = body or {}
    return await container.brand_learning_service.update_proposal(
        proposal_id,
        value=body.get("value") if "value" in body else None,
        description=body.get("description") if "description" in body else None,
    )


@router.post("/brand/proposals/{proposal_id}/approve")
async def approve_brand_proposal(proposal_id: str, request: Request) -> dict:
    """采纳建议：按平台/文章类型作用域写入配置并记录历史版本。"""
    container = get_container(request)
    return await container.brand_learning_service.approve_proposal(proposal_id)


@router.post("/brand/proposals/{proposal_id}/reject")
async def reject_brand_proposal(proposal_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.brand_learning_service.reject_proposal(proposal_id)


@router.post("/brand/proposals/{proposal_id}/disable")
async def disable_brand_proposal(proposal_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.brand_learning_service.disable_proposal(proposal_id)


@router.post("/brand/learn")
async def learn_brand(request: Request, body: dict | None = None) -> dict:
    """重新分析历史终稿（可指定平台/文章类型；只生成建议，不改全局配置）。"""
    container = get_container(request)
    body = body or {}
    return await container.brand_learning_service.analyze_history(
        trigger="manual",
        platform=body.get("platform") or None,
        article_type=body.get("article_type") or None,
        limit=int(body.get("limit") or 200),
        force=bool(body.get("force", False)),
    )


@router.get("/brand/runs")
async def brand_runs(request: Request, limit: int = Query(default=30, ge=1, le=100)) -> list[dict]:
    container = get_container(request)
    return await container.brand_learning_service.list_runs(limit=limit)


@router.get("/brand/revisions")
async def brand_revisions(request: Request, limit: int = Query(default=30, ge=1, le=100)) -> list[dict]:
    container = get_container(request)
    return await container.brand_learning_service.list_revisions(limit=limit)


@router.post("/brand/revisions/{revision_id}/restore")
async def restore_brand_revision(revision_id: str, request: Request) -> dict:
    """恢复历史作者品牌配置版本（保留全部历史记录）。"""
    container = get_container(request)
    return await container.brand_learning_service.restore_revision(revision_id)

# ---- 作者风格生成效果对比 A/B/C（Prompt 05） ----


@router.get("/compare/meta")
async def compare_meta(request: Request) -> dict:
    """三种生成模式说明、默认参数、结构反馈维度与对比声明。"""
    container = get_container(request)
    return await container.style_compare_service.options()


@router.post("/compare/estimate")
async def compare_estimate(request: Request, body: dict) -> dict:
    """估算调用次数（A/B/C 各一次）、预计 Token 与费用（仅配置价格时计算）；不调用模型。"""
    container = get_container(request)
    return await container.style_compare_service.estimate(body or {})


@router.post("/compare/runs")
async def compare_create(request: Request, body: dict) -> dict:
    """创建 A/B/C 对比任务：同一素材、同一模型、相同生成参数。"""
    container = get_container(request)
    return await container.style_compare_service.create_run(body or {})


@router.get("/compare/runs")
async def compare_list(request: Request, limit: int = Query(default=30, ge=1, le=100)) -> list[dict]:
    container = get_container(request)
    return await container.style_compare_service.list_runs(limit=limit)


@router.get("/compare/runs/{run_id}")
async def compare_get(run_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.style_compare_service.get_run(run_id)


@router.post("/compare/runs/{run_id}/cancel")
async def compare_cancel(run_id: str, request: Request) -> dict:
    """取消进行中的对比任务（不会伪造已成功版本的结果）。"""
    container = get_container(request)
    return await container.style_compare_service.cancel(run_id)


@router.post("/compare/runs/{run_id}/resume")
async def compare_resume(run_id: str, request: Request) -> dict:
    """恢复失败/部分成功/已取消的对比任务；已成功的模型调用不会重复执行。"""
    container = get_container(request)
    return await container.style_compare_service.resume(run_id)


@router.get("/compare/runs/{run_id}/feedback")
async def compare_feedback_get(run_id: str, request: Request) -> dict | None:
    container = get_container(request)
    detail = await container.style_compare_service.get_run(run_id)
    return detail.get("feedback")


@router.post("/compare/runs/{run_id}/feedback")
async def compare_feedback(run_id: str, request: Request, body: dict) -> dict:
    """保存人工反馈（最喜欢版本、更像自己的版本、不喜欢的句子/结构等）。

    add_to_learning=true 时同步生成待审核建议（PENDING），不会直接修改规则或全局配置。
    """
    container = get_container(request)
    body = body or {}
    return await container.style_compare_service.save_feedback(
        run_id, body, add_to_learning=bool(body.get("add_to_learning"))
    )


@router.post("/compare/runs/{run_id}/feedback/to-learning")
async def compare_feedback_to_learning(run_id: str, request: Request) -> dict:
    """把已保存的人工反馈转为待学习建议（只生成 PENDING 提案，需人工审核确认）。"""
    container = get_container(request)
    return await container.style_compare_service.feedback_to_learning(run_id)

