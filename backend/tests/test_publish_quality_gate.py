"""发布前质量门禁：最新有效报告读取、三级分流、确认记录与微信/Twitter 发布一致性。"""

from __future__ import annotations

import httpx
import pytest
import respx
from sqlalchemy import func, select

from mediaflow.models.article import Article
from mediaflow.models.quality import (
    STATUS_EVALUATED,
    STATUS_REJECTED,
    STATUS_REVISE_FAILED,
    QualityReport,
)
from mediaflow.publishers.service import serialize_record
from mediaflow.quality.publish_gate import (
    GATE_BLOCKED,
    GATE_NEEDS_CONFIRMATION,
    GATE_PASSED,
    REPORT_STATE_MISSING,
    REPORT_STATE_REJECTED,
    REPORT_STATE_STALE,
    REPORT_STATE_VALID,
    TIER_BLOCKER,
    TIER_SUGGESTION,
    TIER_WARNING,
    classify_quality_issue,
    evaluate_publish_quality_gate,
    hash_content,
    load_latest_valid_quality_report,
)

GOOD_CONTENT = """## 核心机制

这套工具把本地素材整理成统一格式，再用规则检查结构完整性。整段内容控制在适中长度，避免堆砌空洞套话，也方便后续逐条核对。

## 实际使用

先准备素材目录，再运行整理命令，最后检查输出结果。每一步都有明确的输入与输出，便于重复执行和排查问题，不需要额外记忆隐藏参数。

## 注意事项

不同系统下的路径写法略有差异，使用前需要确认当前工作目录。遇到异常时先查看运行日志，再定位具体环节，避免直接跳过检查步骤。

## 目录说明

素材目录按照日期分开放置，导出的文件统一写入输出目录。每次整理完成后，查看目录中的记录文件，核对本次处理的条目清单。
"""

WECHAT_SETTINGS = {
    "wechat": {
        "app_id": "wx-app-gate",
        "app_secret": "wx-secret-gate",
        "thumb_media_id": "thumb-gate-1",
        "publish_mode": "publish",
        "author": "测试作者",
    }
}

TWITTER_SETTINGS = {
    "twitter": {
        "consumer_key": "ck-gate-123",
        "consumer_secret": "cs-gate-123",
        "access_token": "at-gate-123",
        "access_token_secret": "ats-gate-123",
    }
}


def _issue(
    issue_id: str,
    *,
    dimension: str = "factual_accuracy",
    severity: str = "major",
    issue_type: str = "fact_conflicted",
    message: str = "事实未通过来源核验",
    need_regenerate: bool = False,
    fixable: bool = True,
    excerpt: str = "",
    suggestion: str = "",
) -> dict:
    return {
        "issue_id": issue_id,
        "dimension": dimension,
        "severity": severity,
        "issue_type": issue_type,
        "message": message,
        "excerpt": excerpt,
        "line": None,
        "why": message,
        "suggestion": suggestion,
        "need_regenerate": need_regenerate,
        "source": "deterministic",
        "fixable": fixable,
        "evidence": {},
    }


async def _create_article(
    client: httpx.AsyncClient,
    *,
    title: str = "质量门禁测试文章",
    content: str = GOOD_CONTENT,
    creation_source: str | None = None,
) -> dict:
    payload: dict = {"title": title, "content": content}
    if creation_source:
        payload["creation_source"] = creation_source
    resp = await client.post("/api/v1/articles", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _insert_report(
    app,
    article_id: str,
    content: str,
    *,
    issues: list[dict] | None = None,
    status: str = STATUS_EVALUATED,
    overall_score: float = 92.0,
    grade: str = "A",
    version_no: int | None = None,
    round_no: int | None = None,
    revised_content: str | None = None,
) -> str:
    async with app.state.container.session_factory() as session:
        if version_no is None:
            article = await session.get(Article, article_id)
            version_no = int(article.current_version_no if article else 0)
        if round_no is None:
            max_round = (
                await session.execute(
                    select(func.max(QualityReport.round)).where(
                        QualityReport.article_id == article_id
                    )
                )
            ).scalar()
            round_no = int(max_round or 0) + 1
        report_body = {
            "overall_score": overall_score,
            "grade": grade,
            "issues": list(issues or []),
            "severity_counts": {},
            "metrics": {},
            "deterministic": {"checks_run": [], "issue_count": len(issues or [])},
        }
        row = QualityReport(
            article_id=article_id,
            run_id=None,
            parent_report_id=None,
            round=round_no,
            revision_depth=0,
            status=status,
            report=report_body,
            overall_score=overall_score,
            grade=grade,
            content_hash=hash_content(content),
            base_content_hash=hash_content(content),
            version_no=version_no,
            revised_content=revised_content,
        )
        session.add(row)
        await session.commit()
        return row.id


def _mock_wechat_success():
    respx.get(host="api.weixin.qq.com", path="/cgi-bin/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok-gate", "expires_in": 7200})
    )
    respx.post(host="api.weixin.qq.com", path="/cgi-bin/draft/add").mock(
        return_value=httpx.Response(200, json={"media_id": "draft-gate-1"})
    )
    respx.post(host="api.weixin.qq.com", path="/cgi-bin/freepublish/submit").mock(
        return_value=httpx.Response(200, json={"errcode": 0, "publish_id": "pub-gate-1"})
    )


def _mock_twitter_success():
    counter = {"n": 0}

    def route(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        return httpx.Response(201, json={"data": {"id": f"tw-gate-{counter['n']}"}})

    respx.post("https://api.twitter.com/2/tweets").mock(side_effect=route)
    return counter


# ---------------------------------------------------------------------------
# 纯分类与报告读取规则
# ---------------------------------------------------------------------------


def test_issue_classification_tiers():
    assert (
        classify_quality_issue(_issue("a", severity="critical", issue_type="empty_article"))
        == TIER_BLOCKER
    )
    assert (
        classify_quality_issue(
            _issue("b", severity="major", dimension="factual_accuracy")
        )
        == TIER_BLOCKER
    )
    assert (
        classify_quality_issue(
            _issue(
                "c",
                severity="major",
                dimension="logical_coherence",
                issue_type="claim_conflict_contradiction",
            )
        )
        == TIER_BLOCKER
    )
    assert (
        classify_quality_issue(
            _issue(
                "d",
                severity="major",
                dimension="completeness",
                issue_type="placeholder_leftover",
                need_regenerate=True,
            )
        )
        == TIER_BLOCKER
    )
    # 非事实类 major（不需要重生成）→ 警告确认
    assert (
        classify_quality_issue(
            _issue(
                "e",
                severity="major",
                dimension="information_density",
                issue_type="duplicate_paragraph",
            )
        )
        == TIER_WARNING
    )
    # 风格一致性永远只是建议，不阻断
    assert (
        classify_quality_issue(
            _issue(
                "f",
                severity="major",
                dimension="style_consistency",
                issue_type="article_type_fit_gap",
            )
        )
        == TIER_SUGGESTION
    )
    assert (
        classify_quality_issue(
            _issue("g", severity="minor", dimension="readability", issue_type="long_paragraph")
        )
        == TIER_SUGGESTION
    )
    assert (
        classify_quality_issue(
            _issue(
                "h",
                severity="info",
                dimension="factual_accuracy",
                issue_type="uncertain_claim",
            )
        )
        == TIER_SUGGESTION
    )


@pytest.mark.asyncio
async def test_latest_valid_report_selection_rules(app, client: httpx.AsyncClient):
    article = await _create_article(client)
    aid = article["id"]
    factory = app.state.container.session_factory

    missing = await load_latest_valid_quality_report(factory, aid, hash_content(GOOD_CONTENT))
    assert missing["state"] == REPORT_STATE_MISSING

    first = await _insert_report(app, aid, GOOD_CONTENT)
    valid = await load_latest_valid_quality_report(factory, aid, hash_content(GOOD_CONTENT))
    assert valid["state"] == REPORT_STATE_VALID
    assert valid["report"]["id"] == first

    # 修订失败子报告（同内容）不应覆盖有效评估
    await _insert_report(app, aid, GOOD_CONTENT, status=STATUS_REVISE_FAILED)
    still_valid = await load_latest_valid_quality_report(factory, aid, hash_content(GOOD_CONTENT))
    assert still_valid["state"] == REPORT_STATE_VALID
    assert still_valid["report"]["id"] == first

    # 最新一条同内容评估被用户拒绝 → 不再回退使用更早报告
    rejected = await _insert_report(app, aid, GOOD_CONTENT, status=STATUS_REJECTED)
    after_reject = await load_latest_valid_quality_report(factory, aid, hash_content(GOOD_CONTENT))
    assert after_reject["state"] == REPORT_STATE_REJECTED
    assert after_reject["report"] is None
    assert after_reject["latest_report"]["id"] == rejected

    # 内容修改后所有旧报告都失效（stale）
    stale = await load_latest_valid_quality_report(factory, aid, hash_content(GOOD_CONTENT + "\n新增段落"))
    assert stale["state"] == REPORT_STATE_STALE
    assert stale["report"] is None
    assert stale["latest_report"]["id"] == rejected


# ---------------------------------------------------------------------------
# 场景 1：质量合格
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_qualified_article_passes_gate_with_real_evaluation(
    client: httpx.AsyncClient,
):
    article = await _create_article(client)
    aid = article["id"]
    evaluated = await client.post(
        f"/api/v1/quality/articles/{aid}/evaluate", json={"use_ai": False}
    )
    assert evaluated.status_code == 200, evaluated.text
    report = evaluated.json()
    assert report["status"] == "EVALUATED"
    assert all(
        issue["severity"] in ("minor", "info") for issue in report["report"]["issues"]
    ), report["report"]["issues"]

    preview = (
        await client.post("/api/v1/publish/preview", json={"article_id": aid, "platform": "wechat"})
    ).json()
    gate = preview["quality_gate"]
    assert preview["quality_status"] == GATE_PASSED
    assert gate["status"] == GATE_PASSED
    assert gate["report_state"] == REPORT_STATE_VALID
    assert gate["report"]["id"] == report["id"]
    assert gate["report"]["version_no"] == article["current_version_no"]
    assert gate["blocked"] is False
    assert gate["requires_confirmation"] is False
    assert gate["can_publish"] is True
    assert gate["publishable"] is True
    assert preview["requires_confirmation"] is False
    assert preview["blocked"] is False
    assert preview["quality_report"]["id"] == report["id"]
    assert preview["quality_blockers"] == 0
    assert preview["quality_warnings"] == 0


# ---------------------------------------------------------------------------
# 场景 2：存在严重事实问题 → 阻断（不可通过确认绕过）
# ---------------------------------------------------------------------------


@respx.mock
@pytest.mark.asyncio
async def test_severe_factual_issue_blocks_publish(app, client: httpx.AsyncClient):
    await client.put("/api/v1/settings/publish", json=WECHAT_SETTINGS)
    article = await _create_article(client)
    aid = article["id"]
    report_id = await _insert_report(
        app,
        aid,
        GOOD_CONTENT,
        issues=[
            _issue(
                "det-fact-1",
                dimension="factual_accuracy",
                severity="major",
                issue_type="fact_conflicted",
                message="事实未通过来源核验（CONFLICTED）",
                need_regenerate=True,
            )
        ],
        overall_score=68.0,
        grade="D",
    )
    preview = (
        await client.post("/api/v1/publish/preview", json={"article_id": aid, "platform": "wechat"})
    ).json()
    gate = preview["quality_gate"]
    assert gate["status"] == GATE_BLOCKED
    assert gate["blocked"] is True
    assert gate["can_publish"] is False
    assert gate["publishable"] is False
    assert gate["requires_confirmation"] is False
    assert gate["report"]["id"] == report_id
    assert gate["blockers"][0]["code"] == "severe_fact_issue"
    assert gate["blockers"][0]["must_fix"] is True
    assert gate["must_fix"]
    assert preview["can_publish"] is False
    assert preview["publishable"] is False
    assert preview["blocked"] is True

    # 即使传 confirm_quality 也不能绕过阻断，且不创建导出记录
    resp = await client.post(
        "/api/v1/publish/platform/wechat",
        json={"article_id": aid, "confirm_quality": True},
    )
    assert resp.status_code == 422, resp.text
    message = resp.json()["message"]
    assert "发布前质量门禁未通过" in message
    assert "事实未通过来源核验" in message
    records = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert records == []


# ---------------------------------------------------------------------------
# 场景 3：只有普通风格建议 → 不阻断、不需要确认
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_only_style_suggestions_do_not_block(client: httpx.AsyncClient):
    await client.put("/api/v1/settings/publish", json=WECHAT_SETTINGS)
    article = await _create_article(client)
    aid = article["id"]
    # 真实确定性评估（只有 minor 建议）→ 门禁直接通过
    evaluated = await client.post(
        f"/api/v1/quality/articles/{aid}/evaluate", json={"use_ai": False}
    )
    assert evaluated.status_code == 200
    # 纯风格 major 也只作为建议，不阻断、不需要确认
    gate = evaluate_publish_quality_gate(
        creation_source="manual",
        report_state={
            "state": REPORT_STATE_VALID,
            "report": {"id": "r-style", "round": 1, "version_no": 1, "overall_score": 88.0, "grade": "B"},
            "report_body": {
                "overall_score": 88.0,
                "grade": "B",
                "issues": [
                    _issue(
                        "style-1",
                        dimension="style_consistency",
                        severity="major",
                        issue_type="article_type_fit_gap",
                        message="表达风格与作者偏好存在轻微差异",
                    ),
                    _issue(
                        "style-2",
                        dimension="style_consistency",
                        severity="minor",
                        issue_type="unbalanced_emphasis",
                        message="加粗标记未闭合",
                    ),
                ],
            },
            "latest_report": None,
            "stale_count": 0,
        },
        reference_report={"blockers": 0, "warnings": 0, "issues": []},
    )
    assert gate["status"] == GATE_PASSED
    assert gate["blocked"] is False
    assert gate["requires_confirmation"] is False
    assert gate["blockers"] == []
    assert gate["warnings"] == []
    assert len(gate["suggestions"]) == 2

    preview = (
        await client.post("/api/v1/publish/preview", json={"article_id": aid, "platform": "wechat"})
    ).json()
    assert preview["quality_status"] == GATE_PASSED
    assert preview["can_publish"] is True
    assert preview["publishable"] is True
    assert preview["requires_confirmation"] is False
    assert preview["quality_blockers"] == 0
    assert preview["quality_warnings"] == 0
    assert preview["quality_suggestions"] >= 1


# ---------------------------------------------------------------------------
# 场景 4：没有质量报告 → 按文章来源与产品策略决定
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_missing_report_policy_by_creation_source(client: httpx.AsyncClient):
    await client.put("/api/v1/settings/publish", json=WECHAT_SETTINGS)

    manual = await _create_article(client, creation_source="manual")
    manual_preview = (
        await client.post(
            "/api/v1/publish/preview", json={"article_id": manual["id"], "platform": "wechat"}
        )
    ).json()
    manual_gate = manual_preview["quality_gate"]
    assert manual_gate["report_state"] == REPORT_STATE_MISSING
    assert manual_gate["policy"]["no_report"] == "allow"
    assert manual_gate["blocked"] is False
    assert manual_gate["requires_confirmation"] is False
    assert manual_gate["publishable"] is True
    assert manual_preview["publishable"] is True
    assert any(
        item["code"] == "quality_report_missing" for item in manual_gate["suggestions"]
    )

    ai_article = await _create_article(client, creation_source="ai")
    ai_preview = (
        await client.post(
            "/api/v1/publish/preview",
            json={"article_id": ai_article["id"], "platform": "wechat"},
        )
    ).json()
    ai_gate = ai_preview["quality_gate"]
    assert ai_gate["report_state"] == REPORT_STATE_MISSING
    assert ai_gate["policy"]["no_report"] == "confirm"
    assert ai_gate["blocked"] is False
    assert ai_gate["can_publish"] is True
    assert ai_gate["requires_confirmation"] is True
    assert ai_gate["publishable"] is False
    assert ai_preview["requires_confirmation"] is True
    assert ai_preview["publishable"] is False
    assert any(
        item["code"] == "quality_report_missing" and item["source"] == "policy"
        for item in ai_gate["warnings"]
    )

    # 未确认直接发布被拒绝，不产生记录
    resp = await client.post(
        "/api/v1/publish/platform/wechat", json={"article_id": ai_article["id"]}
    )
    assert resp.status_code == 422
    message = resp.json()["message"]
    assert "发布前质量检查存在需确认项" in message
    assert "confirm_quality" in message
    assert "尚无有效质量报告" in message
    records = (
        await client.get("/api/v1/publish/records", params={"article_id": ai_article["id"]})
    ).json()
    assert records == []


# ---------------------------------------------------------------------------
# 场景 5：文章编辑后报告过期 → 旧报告不能当最新有效报告
# ---------------------------------------------------------------------------


@respx.mock
@pytest.mark.asyncio
async def test_stale_report_after_edit_requires_confirmation(app, client: httpx.AsyncClient):
    await client.put("/api/v1/settings/publish", json=WECHAT_SETTINGS)
    _mock_wechat_success()
    article = await _create_article(client)
    aid = article["id"]
    old_report_id = await _insert_report(
        app,
        aid,
        GOOD_CONTENT,
        issues=[
            _issue(
                "det-old-blocker",
                severity="major",
                issue_type="fact_conflicted",
                message="旧报告中的严重事实问题",
                need_regenerate=True,
            )
        ],
        overall_score=70.0,
        grade="C",
        version_no=article["current_version_no"],
    )
    # 编辑文章（内容变化 → 旧报告指纹失效）
    edited_content = GOOD_CONTENT + "\n## 新增章节\n\n这是编辑后新增的内容，用于验证旧质量报告不再有效。\n"
    updated = await client.patch(f"/api/v1/articles/{aid}", json={"content": edited_content})
    assert updated.status_code == 200, updated.text
    assert updated.json()["content"] == edited_content

    preview = (
        await client.post("/api/v1/publish/preview", json={"article_id": aid, "platform": "wechat"})
    ).json()
    gate = preview["quality_gate"]
    assert gate["report_state"] == REPORT_STATE_STALE
    assert gate["report"] is None  # 旧报告不再作为有效报告
    assert preview["quality_report"] is None
    assert gate["latest_report"]["id"] == old_report_id
    assert gate["stale_report_count"] >= 1
    # 旧报告里的阻断项不再被当成当前阻断项，但必须确认（不能静默通过）
    assert gate["blocked"] is False
    assert gate["requires_confirmation"] is True
    assert gate["publishable"] is False
    assert any(item["code"] == "quality_report_stale" for item in gate["warnings"])

    unconfirmed = await client.post(
        "/api/v1/publish/platform/wechat", json={"article_id": aid}
    )
    assert unconfirmed.status_code == 422
    message = unconfirmed.json()["message"]
    assert "旧质量报告已失效" in message
    assert "confirm_quality" in message

    confirmed = await client.post(
        "/api/v1/publish/platform/wechat",
        json={"article_id": aid, "confirm_quality": True},
    )
    assert confirmed.status_code == 200, confirmed.text
    record = confirmed.json()
    assert record["status"] == "SUCCESS"
    assert record["quality_report_id"] == old_report_id
    assert record["quality_report_version"] == article["current_version_no"]
    assert record["quality_confirmed_at"] is not None
    assert record["quality_gate"]["report_state"] == REPORT_STATE_STALE
    confirmation = record["quality_confirmation"]
    assert confirmation["confirmed"] is True
    assert confirmation["method"] == "confirm_quality"
    assert confirmation["report_id"] == old_report_id
    assert confirmation["report_version"] == article["current_version_no"]
    assert confirmation["report_state"] == REPORT_STATE_STALE
    assert "quality_report_stale" in confirmation["confirmed_codes"]

    persisted = (
        await client.get("/api/v1/publish/records", params={"article_id": aid})
    ).json()[0]
    assert persisted["quality_confirmation"]["confirmed"] is True
    assert persisted["quality_report_id"] == old_report_id


# ---------------------------------------------------------------------------
# 场景 6：手动确认发布 → 记录确认行为与对应报告版本
# ---------------------------------------------------------------------------


@respx.mock
@pytest.mark.asyncio
async def test_manual_confirmation_records_behavior_and_report_version(
    app, client: httpx.AsyncClient
):
    await client.put("/api/v1/settings/publish", json=WECHAT_SETTINGS)
    _mock_wechat_success()
    article = await _create_article(client)
    aid = article["id"]
    report_id = await _insert_report(
        app,
        aid,
        GOOD_CONTENT,
        issues=[
            _issue(
                "det-density-1",
                dimension="information_density",
                severity="major",
                issue_type="duplicate_paragraph",
                message="段落与第 3 行内容重复",
            )
        ],
        overall_score=82.0,
        grade="B",
        version_no=article["current_version_no"],
    )
    preview = (
        await client.post("/api/v1/publish/preview", json={"article_id": aid, "platform": "wechat"})
    ).json()
    gate = preview["quality_gate"]
    assert gate["status"] == GATE_NEEDS_CONFIRMATION
    assert gate["blocked"] is False
    assert gate["requires_confirmation"] is True
    assert gate["publishable"] is False
    assert preview["can_publish"] is True
    assert preview["publishable"] is False
    assert preview["requires_confirmation"] is True
    assert gate["warnings"][0]["code"] == "major_quality_issue"

    unconfirmed = await client.post(
        "/api/v1/publish/platform/wechat", json={"article_id": aid}
    )
    assert unconfirmed.status_code == 422
    message = unconfirmed.json()["message"]
    assert "发布前质量检查存在需确认项" in message
    assert "confirm_quality" in message
    assert "段落与第 3 行内容重复" in message

    confirmed = await client.post(
        "/api/v1/publish/platform/wechat",
        json={"article_id": aid, "confirm_quality": True},
    )
    assert confirmed.status_code == 200, confirmed.text
    record = confirmed.json()
    assert record["status"] == "SUCCESS"
    assert record["quality_report_id"] == report_id
    assert record["quality_report_version"] == article["current_version_no"]
    assert record["quality_confirmed_at"] is not None
    assert record["quality_gate"]["status"] == GATE_NEEDS_CONFIRMATION
    confirmation = record["quality_confirmation"]
    assert confirmation["confirmed"] is True
    assert confirmation["action"] == "confirm_publish"
    assert confirmation["method"] == "confirm_quality"
    assert confirmation["report_id"] == report_id
    assert confirmation["report_version"] == article["current_version_no"]
    assert confirmation["report_round"] == 1
    assert confirmation["report_status"] == STATUS_EVALUATED
    assert confirmation["report_content_hash"] == hash_content(GOOD_CONTENT)
    assert confirmation["confirmed_codes"] == ["major_quality_issue"]
    assert confirmation["confirmed_at"]

    records = (
        await client.get("/api/v1/publish/records", params={"article_id": aid})
    ).json()
    assert records[0]["quality_confirmation"]["report_id"] == report_id
    assert records[0]["quality_report_version"] == article["current_version_no"]


# ---------------------------------------------------------------------------
# 场景 7：微信公众号与 Twitter 发布（单条 + 推文串）门禁一致
# ---------------------------------------------------------------------------


@respx.mock
@pytest.mark.asyncio
async def test_wechat_and_twitter_publish_respect_quality_gate(
    app, client: httpx.AsyncClient
):
    # ---- 微信公众号：合格报告直接发布并记录门禁快照 ----
    await client.put("/api/v1/settings/publish", json=WECHAT_SETTINGS)
    _mock_wechat_success()
    wx_article = await _create_article(client, title="微信质量门禁合格")
    wx_report_id = await _insert_report(
        app,
        wx_article["id"],
        GOOD_CONTENT,
        issues=[],
        overall_score=93.0,
        grade="A",
    )
    wx_resp = await client.post(
        "/api/v1/publish/platform/wechat", json={"article_id": wx_article["id"]}
    )
    assert wx_resp.status_code == 200, wx_resp.text
    wx_record = wx_resp.json()
    assert wx_record["status"] == "SUCCESS"
    assert wx_record["quality_report_id"] == wx_report_id
    assert wx_record["quality_report_version"] == wx_article["current_version_no"]
    assert wx_record["quality_gate"]["status"] == GATE_PASSED
    assert wx_record["quality_confirmation"] == {}
    assert wx_record["quality_confirmed_at"] is None

    # ---- Twitter 单条：存在需确认项时必须确认，确认后写入请求与导出记录 ----
    await client.put("/api/v1/settings/publish", json=TWITTER_SETTINGS)
    _mock_twitter_success()
    tweet_content = "这是一条**测试**推文，含 `code` 与 [链接](https://example.com/a)。"
    tw_article = await _create_article(
        client, title="X 质量门禁测试", content=tweet_content
    )
    tw_report_id = await _insert_report(
        app,
        tw_article["id"],
        tweet_content,
        issues=[
            _issue(
                "det-density-tw",
                dimension="information_density",
                severity="major",
                issue_type="duplicate_paragraph",
                message="存在重复段落",
            )
        ],
        overall_score=84.0,
        grade="B",
    )
    tw_preview = (
        await client.post(
            "/api/v1/publish/preview",
            json={"article_id": tw_article["id"], "platform": "twitter"},
        )
    ).json()
    assert tw_preview["quality_gate"]["status"] == GATE_NEEDS_CONFIRMATION
    assert tw_preview["requires_confirmation"] is True
    assert tw_preview["publishable"] is False

    tw_blocked = await client.post(
        "/api/v1/publish/platform/twitter",
        json={"article_id": tw_article["id"], "request_id": "req-tw-unconfirmed"},
    )
    assert tw_blocked.status_code == 422
    assert "confirm_quality" in tw_blocked.json()["message"]
    # 未确认时不创建发布请求
    assert (await client.get("/api/v1/publish/requests")).json() == []

    tw_ok = await client.post(
        "/api/v1/publish/platform/twitter",
        json={
            "article_id": tw_article["id"],
            "request_id": "req-tw-confirmed",
            "confirm_quality": True,
        },
    )
    assert tw_ok.status_code == 200, tw_ok.text
    tw_record = tw_ok.json()
    assert tw_record["status"] == "SUCCESS"
    assert tw_record["quality_report_id"] == tw_report_id
    assert tw_record["quality_report_version"] == tw_article["current_version_no"]
    assert tw_record["quality_confirmation"]["confirmed"] is True
    assert tw_record["quality_confirmation"]["method"] == "confirm_quality"
    assert tw_record["quality_gate"]["status"] == GATE_NEEDS_CONFIRMATION

    tw_detail = (
        await client.get("/api/v1/publish/requests/req-tw-confirmed")
    ).json()
    assert tw_detail["quality_confirmation"]["confirmed"] is True
    assert tw_detail["quality_report_id"] == tw_report_id
    assert tw_detail["options"]["quality_gate"]["status"] == GATE_NEEDS_CONFIRMATION

    tw_records = (
        await client.get("/api/v1/publish/records", params={"article_id": tw_article["id"]})
    ).json()
    assert tw_records[0]["quality_confirmation"]["report_id"] == tw_report_id

    # ---- Twitter 推文串：预览与发布共用同一门禁 ----
    thread_article = await _create_article(
        client, title="推文串质量门禁", content="原始文章内容 v1"
    )
    thread_report_id = await _insert_report(
        app,
        thread_article["id"],
        "原始文章内容 v1",
        issues=[
            _issue(
                "det-thread-1",
                dimension="factual_accuracy",
                severity="major",
                issue_type="unsupported_number",
                message="数字断言缺少来源支持：42",
                need_regenerate=True,
            )
        ],
        overall_score=66.0,
        grade="D",
    )
    thread_preview = (
        await client.post(
            "/api/v1/publish/thread/preview", json={"article_id": thread_article["id"]}
        )
    ).json()
    assert thread_preview["quality_gate"]["status"] == GATE_BLOCKED
    assert thread_preview["quality_gate"]["report"]["id"] == thread_report_id
    assert thread_preview["publishable"] is False
    assert thread_preview["can_publish"] is False

    thread_blocked = await client.post(
        "/api/v1/publish/thread",
        json={
            "article_id": thread_article["id"],
            "request_id": "req-thread-blocked",
            "tweets": [{"text": "第一条：结论。"}],
            "confirm_quality": True,
        },
    )
    assert thread_blocked.status_code == 422
    assert "发布前质量门禁未通过" in thread_blocked.json()["message"]

    # 换成仅需确认的报告后，确认可发布并记录
    thread_article2 = await _create_article(
        client, title="推文串确认发布", content="原始文章内容 v2"
    )
    thread_report2 = await _insert_report(
        app,
        thread_article2["id"],
        "原始文章内容 v2",
        issues=[
            _issue(
                "det-thread-2",
                dimension="information_density",
                severity="major",
                issue_type="duplicate_paragraph",
                message="存在重复段落",
            )
        ],
        overall_score=85.0,
        grade="B",
    )
    thread_unconfirmed = await client.post(
        "/api/v1/publish/thread",
        json={
            "article_id": thread_article2["id"],
            "request_id": "req-thread-unconfirmed",
            "tweets": [{"text": "第一条：结论。"}],
        },
    )
    assert thread_unconfirmed.status_code == 422
    assert "confirm_quality" in thread_unconfirmed.json()["message"]

    thread_ok = await client.post(
        "/api/v1/publish/thread",
        json={
            "article_id": thread_article2["id"],
            "request_id": "req-thread-confirmed",
            "tweets": [{"text": "第一条：结论。"}],
            "confirm_quality": True,
        },
    )
    assert thread_ok.status_code == 200, thread_ok.text
    thread_body = thread_ok.json()
    assert thread_body["status"] == "SUCCESS"
    assert thread_body["quality_report_id"] == thread_report2
    assert thread_body["quality_confirmation"]["confirmed"] is True
    assert thread_body["quality_gate"]["status"] == GATE_NEEDS_CONFIRMATION
    thread_records = (
        await client.get(
            "/api/v1/publish/records", params={"article_id": thread_article2["id"]}
        )
    ).json()
    assert thread_records[0]["quality_confirmation"]["report_id"] == thread_report2


@pytest.mark.asyncio
async def test_export_record_serialization_includes_quality_audit_fields(app):
    from mediaflow.models.article import ExportRecord

    async with app.state.container.session_factory() as session:
        row = ExportRecord(
            article_id=None,
            version_no=3,
            title="质量审计序列化",
            provider="wechat",
            platform="wechat",
            format="wechat_html",
            status="SUCCESS",
            location="",
            url="",
            target_url="",
            images_copied=0,
            word_count=10,
            quality_report_id="report-1",
            quality_report_version=3,
            quality_gate={"status": GATE_NEEDS_CONFIRMATION},
            quality_confirmation={"confirmed": True, "report_id": "report-1"},
        )
        session.add(row)
        await session.commit()
        data = serialize_record(row)
    assert data["quality_report_id"] == "report-1"
    assert data["quality_report_version"] == 3
    assert data["quality_gate"]["status"] == GATE_NEEDS_CONFIRMATION
    assert data["quality_confirmation"]["confirmed"] is True
    assert data["quality_confirmation"]["report_id"] == "report-1"


@pytest.mark.asyncio
async def test_reference_blockers_are_gate_blockers(app, client: httpx.AsyncClient):
    """引用缺失/失效（参考来源 BLOCKER）进入统一门禁并阻断。"""
    await client.put("/api/v1/settings/publish", json=WECHAT_SETTINGS)
    content = "正文内容。\n\n## 参考来源\n\n- [坏来源](ftp://example.com/a)\n"
    article = await _create_article(client, title="引用失效门禁", content=content)
    aid = article["id"]
    preview = (
        await client.post("/api/v1/publish/preview", json={"article_id": aid, "platform": "wechat"})
    ).json()
    gate = preview["quality_gate"]
    assert gate["blocked"] is True
    assert gate["status"] == GATE_BLOCKED
    assert any(item["code"] == "reference_blocker" for item in gate["blockers"])
    assert preview["publishable"] is False
    assert preview["can_publish"] is False


def test_migration_0022_export_quality_gate_roundtrip(tmp_path):
    """迁移 0022：导出记录新增质量门禁审计列，可回滚并重新升级。"""
    import sqlite3

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from mediaflow.db.engine import MIGRATIONS_DIR, run_migrations

    db = tmp_path / "publish_quality_gate.db"
    run_migrations(db)

    def _columns() -> set[str]:
        con = sqlite3.connect(db)
        cols = {row[1] for row in con.execute("PRAGMA table_info(export_records)")}
        con.close()
        return cols

    expected = {
        "quality_report_id",
        "quality_report_version",
        "quality_confirmed_at",
        "quality_gate",
        "quality_confirmation",
    }
    assert expected <= _columns()

    def _config() -> Config:
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db}")
        cfg.attributes["engine"] = create_engine(f"sqlite:///{db}")
        return cfg

    command.downgrade(_config(), "0021_prompt_template_sync")
    assert not (expected & _columns())

    command.upgrade(_config(), "head")
    assert expected <= _columns()
