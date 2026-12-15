"""Prompt 05：X/Twitter 发布能力升级（推文串、加权长度、发布一致性、重启恢复）。"""

from __future__ import annotations

import json

import httpx
import respx

from mediaflow.core.errors import ValidationError
from mediaflow.models.publish import PublishRequest, PublishTweet
from mediaflow.publishers.formatting import twitter_weighted_length
from mediaflow.publishers.thread import ThreadComposer, split_sentences, validate_thread_tweets

TWITTER_SETTINGS = {
    "twitter": {
        "consumer_key": "ck-123456",
        "consumer_secret": "cs-secret-123456",
        "access_token": "at-123456",
        "access_token_secret": "ats-secret-123456",
    }
}


def _tweets_payload(texts: list[str]) -> list[dict]:
    return [
        {
            "text": text,
            "source": {
                "paragraph_indices": [idx],
                "origins": ["article"],
                "block_kinds": ["paragraph"],
                "split_levels": ["sentence"],
            },
        }
        for idx, text in enumerate(texts)
    ]


# ---------------------------------------------------------------------------
# 加权长度与语义拆分（纯单元测试）
# ---------------------------------------------------------------------------


def test_twitter_weighted_length_mixed_url_emoji():
    assert twitter_weighted_length("你好abc") == 7  # 2 + 2 + 3
    assert twitter_weighted_length("中文English混合") == 15
    assert twitter_weighted_length("看 https://example.com/" + "a" * 120) == 2 + 1 + 23
    assert twitter_weighted_length("a https://a.com b https://b.com") == 51
    assert twitter_weighted_length("😀") == 2
    assert twitter_weighted_length("👨‍👩‍👧‍👦") == 2  # ZWJ 簇整体计 2
    assert twitter_weighted_length("👍🏽") == 2  # 肤色修饰整体计 2
    assert twitter_weighted_length("🇨🇳") == 2  # 国旗整体计 2
    assert twitter_weighted_length("1️⃣") == 2  # keycap 整体计 2
    assert twitter_weighted_length("你好😀!") == 2 + 2 + 2 + 1
    assert twitter_weighted_length("") == 0


def test_split_sentences_keeps_sentences_and_does_not_break_url_or_version():
    sentences = split_sentences(
        "Hello world. 这是第一句。版本 2.0 发布，URL https://a.com/x?y=1。结束"
    )
    assert sentences == [
        "Hello world.",
        "这是第一句。",
        "版本 2.0 发布，URL https://a.com/x?y=1。",
        "结束",
    ]


def test_thread_composer_semantic_split_keeps_sentences_and_sources():
    paragraph = "第一段第一句讲架构取舍。第一段第二句给出性能数据与适用边界。" * 3
    long_url = "https://example.com/" + "a" * 120
    markdown = (
        f"## 章节一\n\n{paragraph}\n\n"
        f"参考链接：{long_url}，这是链接后的说明句。\n\n"
        "- 列表项一\n- 列表项二\n\n"
        "```python\nprint('hello')\n```\n\n"
        "结尾段最后一句必须完整保留。"
    )
    result = ThreadComposer().compose(
        article_id="art-1",
        title="推文串拆分测试",
        markdown=markdown,
        article_version_no=3,
    )
    assert result["errors"] == []
    assert result["mode"] == "thread"
    assert result["truncated"] is False
    assert result["tweet_count"] == len(result["tweets"]) > 1
    assert all(tweet["weighted_length"] <= 280 for tweet in result["tweets"])
    assert all(tweet["weighted_length"] == twitter_weighted_length(tweet["text"]) for tweet in result["tweets"])
    joined = "\n".join(tweet["text"] for tweet in result["tweets"])
    # 句子完整保留，没有被按字符截断
    assert "第一段第一句讲架构取舍。第一段第二句给出性能数据与适用边界。" in joined
    assert "结尾段最后一句必须完整保留。" in joined
    # URL 不被拆开
    assert any(long_url in tweet["text"] for tweet in result["tweets"])
    # 每条推文保留来源文章与段落关联
    for tweet in result["tweets"]:
        source = tweet["source"]
        assert source["article_id"] == "art-1"
        assert source["article_version_no"] == 3
        assert source["paragraph_indices"], "正文推文应关联来源段落"
        assert all(0 <= idx < result["paragraph_count"] for idx in source["paragraph_indices"])


def test_thread_composer_custom_first_ending_and_overlong_sentence():
    overlong = "这是一个没有任何标点符号的超长句子" * 30
    result = ThreadComposer().compose(
        article_id="art-2",
        title="超长句测试",
        markdown=overlong,
        article_version_no=1,
        first_tweet="自定义第一条：先说结论。",
        ending="欢迎关注，获取更多工程实践。",
    )
    assert result["errors"] == []
    assert result["mode"] == "thread"
    assert result["tweets"][0]["text"] == "自定义第一条：先说结论。"
    assert result["tweets"][0]["source"]["origins"] == ["custom_first"]
    assert result["tweets"][0]["source"]["paragraph_indices"] == []
    assert result["tweets"][-1]["text"] == "欢迎关注，获取更多工程实践。"
    assert result["tweets"][-1]["source"]["origins"] == ["ending"]
    body_tweets = result["tweets"][1:-1]
    assert body_tweets, "超长句应拆分为多条推文"
    assert all(tweet["weighted_length"] <= 280 for tweet in body_tweets)
    # 未截断丢弃正文：正文拼接后覆盖原始超长句
    assert "".join(tweet["text"] for tweet in body_tweets) == overlong
    assert result["split_stats"]["token"] > 0

    too_long_first = ThreadComposer().compose(
        article_id="art-2",
        title="t",
        markdown="正文",
        first_tweet="超" * 200,
    )
    assert any("自定义第一条推文超过" in error for error in too_long_first["errors"])

    empty = ThreadComposer().compose(article_id="art-2", title="", markdown="   ")
    assert empty["tweets"] == []
    assert any("正文为空" in error for error in empty["errors"])


def test_validate_thread_tweets_rejects_overlong_and_normalizes_source():
    with pytest_raises_validation():
        validate_thread_tweets([{"text": "超" * 200}], article_id="a", article_version_no=1)
    normalized = validate_thread_tweets(
        [{"text": "合法推文", "source": {"paragraph_indices": ["2", 0], "origins": ["article"]}}],
        article_id="a",
        article_version_no=5,
    )
    assert normalized[0]["position"] == 0
    assert normalized[0]["source"]["article_id"] == "a"
    assert normalized[0]["source"]["article_version_no"] == 5
    assert normalized[0]["source"]["paragraph_indices"] == [0, 2]


class pytest_raises_validation:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        assert exc_type is ValidationError, f"期望 ValidationError，实际 {exc_type}"
        return True


# ---------------------------------------------------------------------------
# 产品语义与能力边界
# ---------------------------------------------------------------------------


async def test_twitter_capability_semantics_and_preview(client: httpx.AsyncClient):
    body = (await client.get("/api/v1/publish/providers")).json()
    twitter = next(p for p in body["providers"] if p["platform"] == "twitter")
    modes = {mode["key"]: mode for mode in twitter["content_modes"]}
    assert set(modes) == {"single", "thread", "long_form"}
    assert modes["single"]["supported"] is True
    assert modes["thread"]["supported"] is True
    assert modes["long_form"]["supported"] is False
    assert modes["long_form"]["available"] is False
    assert "不支持长文" in modes["long_form"]["reason"]
    assert "推文串" in modes["long_form"]["reason"]
    assert twitter["supports_thread"] is True
    assert "不支持 X 长文发布" in twitter["description"]
    assert twitter["limits"]["max_length"] == 280

    long_article = await client.post(
        "/api/v1/articles",
        json={"title": "长文不能直接当推文", "content": "这是一段很长的中文内容用来触发单条推文限制。" * 12},
    )
    aid = long_article.json()["id"]
    preview = (
        await client.post("/api/v1/publish/preview", json={"article_id": aid, "platform": "twitter"})
    ).json()
    assert preview["publishable"] is False
    assert preview["suggested_mode"] == "thread"
    assert preview["long_form_supported"] is False
    assert any("推文串" in err and "长文" in err for err in preview["errors"])

    thread_preview = (
        await client.post("/api/v1/publish/thread/preview", json={"article_id": aid})
    ).json()
    assert thread_preview["mode"] == "thread"
    assert thread_preview["tweet_count"] > 1
    assert all(tweet["weighted_length"] <= 280 for tweet in thread_preview["tweets"])
    assert all(tweet["source"]["article_id"] == aid for tweet in thread_preview["tweets"])
    assert thread_preview["capability"]["content_modes"][2]["key"] == "long_form"
    assert thread_preview["capability"]["content_modes"][2]["supported"] is False
    assert thread_preview["publishable"] is False  # 未配置授权

    # 未授权时明确拒绝，不创建请求、不假装成功
    rejected = await client.post(
        "/api/v1/publish/thread",
        json={"article_id": aid, "request_id": "req-no-auth"},
    )
    assert rejected.status_code == 422
    assert "需要用户授权配置" in rejected.json()["message"]
    assert (await client.get("/api/v1/publish/requests")).json() == []

    # 其他平台没有推文串接口
    other = await client.post(
        "/api/v1/publish/thread",
        json={"article_id": aid, "platform": "wechat"},
    )
    assert other.status_code == 422
    assert "仅 X / Twitter 支持推文串发布" in other.json()["message"]


# ---------------------------------------------------------------------------
# 推文串发布：成功 / 部分失败 / 重试 / 重复点击
# ---------------------------------------------------------------------------


@respx.mock
async def test_thread_publish_success_reply_chain_snapshot_and_records(
    app, client: httpx.AsyncClient
):
    await client.put("/api/v1/settings/publish", json=TWITTER_SETTINGS)
    article = await client.post(
        "/api/v1/articles",
        json={"title": "推文串发布测试", "content": "原始文章内容 v1"},
    )
    aid = article.json()["id"]
    version_no = article.json()["current_version_no"]

    sent_bodies: list[dict] = []

    def route(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent_bodies.append(body)
        return httpx.Response(201, json={"data": {"id": f"tweet-{len(sent_bodies)}"}})

    respx.post("https://api.twitter.com/2/tweets").mock(side_effect=route)
    resp = await client.post(
        "/api/v1/publish/thread",
        json={
            "article_id": aid,
            "request_id": "req-thread-success",
            "tweets": _tweets_payload(["第一条：结论。", "第二条：证据。", "第三条：行动建议。"]),
            "mark_published": True,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["request_id"] == "req-thread-success"
    assert body["status"] == "SUCCESS"
    assert body["mode"] == "thread"
    assert body["total_tweets"] == 3
    assert body["published_count"] == 3
    assert body["failed_count"] == 0 and body["unknown_count"] == 0 and body["pending_count"] == 0
    assert [tweet["status"] for tweet in body["tweets"]] == ["SUCCESS", "SUCCESS", "SUCCESS"]
    assert [tweet["platform_tweet_id"] for tweet in body["tweets"]] == ["tweet-1", "tweet-2", "tweet-3"]
    assert [tweet["in_reply_to_tweet_id"] for tweet in body["tweets"]] == ["", "tweet-1", "tweet-2"]
    assert body["tweets"][1]["platform_url"] == "https://x.com/i/web/status/tweet-2"
    assert body["article_version_no"] == version_no
    assert body["article_snapshot"]["content"] == "原始文章内容 v1"
    assert body["article_snapshot"]["version_no"] == version_no
    assert body["tweets"][0]["source"]["paragraph_indices"] == [0]
    assert body["tweets"][2]["source"]["article_id"] == aid
    assert body["root_tweet_id"] == "tweet-1"

    assert sent_bodies[0] == {"text": "第一条：结论。"}
    assert sent_bodies[1]["reply"] == {"in_reply_to_tweet_id": "tweet-1"}
    assert sent_bodies[2]["reply"] == {"in_reply_to_tweet_id": "tweet-2"}

    article_after = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert article_after["status"] == "published"

    requests = (await client.get("/api/v1/publish/requests", params={"article_id": aid})).json()
    assert len(requests) == 1
    assert requests[0]["id"] == body["id"]
    assert len(requests[0]["tweets"]) == 3
    detail = (await client.get(f"/api/v1/publish/requests/{body['id']}")).json()
    assert detail["status"] == "SUCCESS"
    by_request = (await client.get(f"/api/v1/publish/requests/{'req-thread-success'}")).json()
    assert by_request["id"] == body["id"]

    records = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert len(records) == 1
    assert records[0]["publish_request_id"] == body["id"]
    assert records[0]["status"] == "SUCCESS"
    assert records[0]["format"] == "thread"
    assert records[0]["target_url"] == "https://x.com/i/web/status/tweet-1"


@respx.mock
async def test_thread_partial_failure_and_retry_only_failed_part(client: httpx.AsyncClient):
    await client.put("/api/v1/settings/publish", json=TWITTER_SETTINGS)
    article = await client.post(
        "/api/v1/articles",
        json={"title": "部分失败测试", "content": "文章内容"},
    )
    aid = article.json()["id"]
    calls: list[dict] = []

    def route(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        # 第 2 次调用（第二条推文）失败，其余成功
        if len(calls) == 2:
            return httpx.Response(401, text="Unauthorized: token rejected")
        return httpx.Response(201, json={"data": {"id": f"ok-{len(calls)}"}})

    respx.post("https://api.twitter.com/2/tweets").mock(side_effect=route)
    resp = await client.post(
        "/api/v1/publish/thread",
        json={
            "article_id": aid,
            "request_id": "req-partial-1",
            "tweets": _tweets_payload(["第一条", "第二条", "第三条"]),
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "PARTIAL_SUCCESS"
    assert [tweet["status"] for tweet in body["tweets"]] == ["SUCCESS", "FAILED", "PENDING"]
    assert body["published_count"] == 1 and body["failed_count"] == 1 and body["pending_count"] == 1
    assert body["tweets"][1]["error_message"] and "HTTP 401" in body["tweets"][1]["error_message"]
    assert body["error_message"] and "HTTP 401" in body["error_message"]
    assert len(calls) == 2  # 第三条不会越过失败继续发送

    # 重试：只重发第 2、3 条，第一条绝不重复发布
    retry_resp = await client.post(f"/api/v1/publish/requests/{body['id']}/retry")
    assert retry_resp.status_code == 200, retry_resp.text
    retried = retry_resp.json()
    assert retried["status"] == "SUCCESS"
    assert [tweet["status"] for tweet in retried["tweets"]] == ["SUCCESS", "SUCCESS", "SUCCESS"]
    assert retried["tweets"][0]["platform_tweet_id"] == "ok-1"
    assert retried["tweets"][0]["attempt_count"] == 1
    assert retried["tweets"][1]["platform_tweet_id"] == "ok-3"
    assert retried["tweets"][1]["attempt_count"] == 2
    assert retried["tweets"][2]["platform_tweet_id"] == "ok-4"
    assert retried["tweets"][2]["attempt_count"] == 1
    # 回复链：第 2 条回复第 1 条，第 3 条回复第 2 条
    assert retried["tweets"][1]["in_reply_to_tweet_id"] == "ok-1"
    assert retried["tweets"][2]["in_reply_to_tweet_id"] == "ok-3"
    assert len(calls) == 4
    assert [call["text"] for call in calls] == ["第一条", "第二条", "第二条", "第三条"]
    assert "reply" not in calls[0]
    assert calls[2]["reply"] == {"in_reply_to_tweet_id": "ok-1"}
    assert calls[3]["reply"] == {"in_reply_to_tweet_id": "ok-3"}

    # 全部成功后再重试：明确拒绝，不产生任何平台调用
    again = await client.post(f"/api/v1/publish/requests/{body['id']}/retry")
    assert again.status_code == 409
    assert "没有需要重试的失败推文" in again.json()["message"]
    assert len(calls) == 4


@respx.mock
async def test_duplicate_click_same_request_id_publishes_once(app, client: httpx.AsyncClient):
    await client.put("/api/v1/settings/publish", json=TWITTER_SETTINGS)
    article = await client.post(
        "/api/v1/articles",
        json={"title": "重复点击测试", "content": "短内容"},
    )
    aid = article.json()["id"]
    calls: list[dict] = []

    def route(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(201, json={"data": {"id": "single-1"}})

    respx.post("https://api.twitter.com/2/tweets").mock(side_effect=route)
    payload = {"article_id": aid, "request_id": "req-dup-click", "mark_published": False}
    first = await client.post("/api/v1/publish/platform/twitter", json=payload)
    assert first.status_code == 200, first.text
    second = await client.post("/api/v1/publish/platform/twitter", json=payload)
    assert second.status_code == 200, second.text
    assert first.json()["status"] == "SUCCESS"
    assert second.json()["status"] == "SUCCESS"
    assert second.json()["request_id"] == "req-dup-click"
    assert len(calls) == 1, "重复 request_id 不应再次调用平台 API"
    requests = (await client.get("/api/v1/publish/requests", params={"article_id": aid})).json()
    assert len(requests) == 1
    records = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert len(records) == 1

    # 同 request_id 的请求仍在处理中 → 409，不重复提交
    async with app.state.container.session_factory() as session:
        busy = PublishRequest(
            request_id="req-busy",
            article_id=aid,
            article_title="重复点击测试",
            article_version_no=1,
            article_snapshot="{}",
            platform="twitter",
            mode="thread",
            status="PUBLISHING",
            total_tweets=1,
        )
        session.add(busy)
        await session.flush()
        session.add(
            PublishTweet(
                request_pk=busy.id,
                position=0,
                text="处理中",
                weighted_length=6,
                source="{}",
                status="PENDING",
            )
        )
        await session.commit()
    busy_resp = await client.post(
        "/api/v1/publish/thread",
        json={
            "article_id": aid,
            "request_id": "req-busy",
            "tweets": _tweets_payload(["处理中"]),
        },
    )
    assert busy_resp.status_code == 409
    assert "正在处理中" in busy_resp.json()["message"]
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# 超时状态未知与人工确认
# ---------------------------------------------------------------------------


@respx.mock
async def test_timeout_marks_unknown_and_confirm_published_no_auto_retry(
    app, client: httpx.AsyncClient
):
    await client.put("/api/v1/settings/publish", json=TWITTER_SETTINGS)
    article = await client.post(
        "/api/v1/articles",
        json={"title": "超时测试", "content": "超时但平台可能已接收"},
    )
    aid = article.json()["id"]
    calls: list[dict] = []

    def route(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        raise httpx.ReadTimeout("timed out waiting for response")

    respx.post("https://api.twitter.com/2/tweets").mock(side_effect=route)
    resp = await client.post(
        "/api/v1/publish/platform/twitter",
        json={"article_id": aid, "request_id": "req-timeout-1"},
    )
    assert resp.status_code == 504, resp.text
    body = resp.json()
    assert body["code"] == "publish_outcome_unknown"
    assert "状态未知" in body["message"]
    assert len(calls) == 1  # 不会自动重试

    requests = (await client.get("/api/v1/publish/requests", params={"article_id": aid})).json()
    assert len(requests) == 1
    request_item = requests[0]
    assert request_item["status"] == "UNKNOWN"
    assert request_item["unknown_count"] == 1
    assert request_item["tweets"][0]["status"] == "UNKNOWN"
    assert "超时" in request_item["tweets"][0]["error_message"]
    records = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert records[0]["status"] == "UNKNOWN"

    # 状态未知的推文不能直接重试，必须先人工确认
    blocked = await client.post(f"/api/v1/publish/requests/{request_item['id']}/retry")
    assert blocked.status_code == 409
    assert "状态未知" in blocked.json()["message"]

    # 人工确认平台已接收（填写推文 ID）→ 成功，且不再调用平台
    confirmed = await client.post(
        f"/api/v1/publish/requests/{request_item['id']}/tweets/0/confirm",
        json={"action": "published", "tweet_id": "accepted-888"},
    )
    assert confirmed.status_code == 200, confirmed.text
    confirmed_body = confirmed.json()
    assert confirmed_body["status"] == "SUCCESS"
    assert confirmed_body["tweets"][0]["status"] == "SUCCESS"
    assert confirmed_body["tweets"][0]["platform_tweet_id"] == "accepted-888"
    assert confirmed_body["tweets"][0]["platform_url"] == "https://x.com/i/web/status/accepted-888"
    assert len(calls) == 1
    records_after = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert records_after[0]["status"] == "SUCCESS"
    assert records_after[0]["target_url"] == "https://x.com/i/web/status/accepted-888"

    # 已确认成功的推文不再需要确认/重试
    duplicate_confirm = await client.post(
        f"/api/v1/publish/requests/{request_item['id']}/tweets/0/confirm",
        json={"action": "not_published"},
    )
    assert duplicate_confirm.status_code == 409


@respx.mock
async def test_timeout_confirm_not_published_then_retry(client: httpx.AsyncClient):
    await client.put("/api/v1/settings/publish", json=TWITTER_SETTINGS)
    article = await client.post(
        "/api/v1/articles",
        json={"title": "超时后确认未发布", "content": "内容"},
    )
    aid = article.json()["id"]
    calls: list[dict] = []
    mode = {"timeout": True}

    def route(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        if mode["timeout"]:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(201, json={"data": {"id": "retry-ok-1"}})

    respx.post("https://api.twitter.com/2/tweets").mock(side_effect=route)
    failed = await client.post(
        "/api/v1/publish/platform/twitter",
        json={"article_id": aid, "request_id": "req-timeout-2"},
    )
    assert failed.status_code == 504
    request_item = (await client.get("/api/v1/publish/requests", params={"article_id": aid})).json()[0]
    assert request_item["status"] == "UNKNOWN"

    confirmed = await client.post(
        f"/api/v1/publish/requests/{request_item['id']}/tweets/0/confirm",
        json={"action": "not_published"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "FAILED"
    assert confirmed.json()["tweets"][0]["status"] == "FAILED"

    mode["timeout"] = False
    retried = await client.post(f"/api/v1/publish/requests/{request_item['id']}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "SUCCESS"
    assert retried.json()["tweets"][0]["platform_tweet_id"] == "retry-ok-1"
    assert len(calls) == 2


# ---------------------------------------------------------------------------
# 服务重启后的状态恢复
# ---------------------------------------------------------------------------


@respx.mock
async def test_restart_recovery_marks_publishing_unknown_and_retry_resumes(
    app, client: httpx.AsyncClient
):
    await client.put("/api/v1/settings/publish", json=TWITTER_SETTINGS)
    article = await client.post(
        "/api/v1/articles",
        json={"title": "重启恢复测试", "content": "文章内容"},
    )
    aid = article.json()["id"]

    async with app.state.container.session_factory() as session:
        request = PublishRequest(
            request_id="req-restart-1",
            article_id=aid,
            article_title="重启恢复测试",
            article_version_no=1,
            article_snapshot='{"title":"重启恢复测试","content":"文章内容","version_no":1}',
            platform="twitter",
            mode="thread",
            status="PUBLISHING",
            total_tweets=3,
        )
        session.add(request)
        await session.flush()
        session.add_all(
            [
                PublishTweet(
                    request_pk=request.id,
                    position=0,
                    text="已成功的第一条",
                    weighted_length=14,
                    source=json.dumps({"article_id": aid, "paragraph_indices": [0], "origins": ["article"]}),
                    status="SUCCESS",
                    platform_tweet_id="t1",
                    platform_url="https://x.com/i/web/status/t1",
                ),
                PublishTweet(
                    request_pk=request.id,
                    position=1,
                    text="中断时正在发送的第二条",
                    weighted_length=24,
                    source=json.dumps({"article_id": aid, "paragraph_indices": [1], "origins": ["article"]}),
                    status="PUBLISHING",
                ),
                PublishTweet(
                    request_pk=request.id,
                    position=2,
                    text="尚未发送的第三条",
                    weighted_length=16,
                    source=json.dumps({"article_id": aid, "paragraph_indices": [2], "origins": ["article"]}),
                    status="PENDING",
                ),
            ]
        )
        await session.commit()
        request_pk = request.id

    recovered = await app.state.container.publish_service.recover_interrupted_requests()
    assert recovered == 1
    detail = (await client.get(f"/api/v1/publish/requests/{request_pk}")).json()
    assert detail["status"] == "UNKNOWN"
    assert [tweet["status"] for tweet in detail["tweets"]] == ["SUCCESS", "UNKNOWN", "PENDING"]
    assert detail["tweets"][0]["platform_tweet_id"] == "t1"
    assert detail["tweets"][0]["platform_url"] == "https://x.com/i/web/status/t1"
    assert "重启" in detail["tweets"][1]["error_message"]
    assert detail["unknown_count"] == 1 and detail["pending_count"] == 1

    # 人工确认第二条实际已发布，随后重试只会发送第三条，并回复到第二条
    confirmed = await client.post(
        f"/api/v1/publish/requests/{request_pk}/tweets/1/confirm",
        json={"action": "published", "url": "https://x.com/user/status/t2"},
    )
    assert confirmed.status_code == 200, confirmed.text
    confirmed_body = confirmed.json()
    assert confirmed_body["status"] == "PARTIAL_SUCCESS"
    assert confirmed_body["tweets"][1]["platform_tweet_id"] == "t2"
    assert confirmed_body["tweets"][2]["status"] == "PENDING"

    calls: list[dict] = []

    def route(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(201, json={"data": {"id": "t3"}})

    respx.post("https://api.twitter.com/2/tweets").mock(side_effect=route)
    retried = await client.post(f"/api/v1/publish/requests/{request_pk}/retry")
    assert retried.status_code == 200, retried.text
    retried_body = retried.json()
    assert retried_body["status"] == "SUCCESS"
    assert [tweet["platform_tweet_id"] for tweet in retried_body["tweets"]] == ["t1", "t2", "t3"]
    assert len(calls) == 1
    assert calls[0]["text"] == "尚未发送的第三条"
    assert calls[0]["reply"] == {"in_reply_to_tweet_id": "t2"}


# ---------------------------------------------------------------------------
# 数据迁移
# ---------------------------------------------------------------------------


def test_migration_0013_publish_consistency_roundtrip(tmp_path):
    import sqlite3

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from mediaflow.db.engine import MIGRATIONS_DIR, run_migrations

    db = tmp_path / "publish_consistency.db"
    run_migrations(db)

    def _columns(table: str) -> set[str]:
        con = sqlite3.connect(db)
        cols = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
        con.close()
        return cols

    def _tables() -> set[str]:
        con = sqlite3.connect(db)
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()
        return names

    assert {"publish_requests", "publish_tweets"} <= _tables()
    assert {
        "request_id",
        "article_version_no",
        "article_snapshot",
        "mode",
        "status",
        "total_tweets",
        "completed_at",
    } <= _columns("publish_requests")
    assert {
        "request_pk",
        "position",
        "text",
        "weighted_length",
        "source",
        "status",
        "platform_tweet_id",
        "platform_url",
        "in_reply_to_tweet_id",
        "error_message",
        "attempt_count",
    } <= _columns("publish_tweets")
    assert "publish_request_id" in _columns("export_records")

    def _config() -> Config:
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db}")
        cfg.attributes["engine"] = create_engine(f"sqlite:///{db}")
        return cfg

    command.downgrade(_config(), "0012_style_quality")
    assert "publish_requests" not in _tables()
    assert "publish_tweets" not in _tables()
    assert "publish_request_id" not in _columns("export_records")

    command.upgrade(_config(), "head")
    assert "publish_requests" in _tables()
    assert "publish_tweets" in _tables()
    assert "publish_request_id" in _columns("export_records")
