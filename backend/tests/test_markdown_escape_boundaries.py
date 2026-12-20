"""Markdown 反斜杠转义来源与落库/API/渲染一致性回归测试。"""

from __future__ import annotations

import json
import re

import httpx
import respx

from mediaflow.ai.base import GenerateRequest
from mediaflow.ai.openai_provider import OpenAICompatibleProvider
from mediaflow.models.article import Article
from tests.test_pipeline import _wait_run_status


async def test_provider_does_not_add_backslashes_to_model_raw_markdown():
    """JSON 传输只做标准转义；Provider 返回的文本与模型 message.content 完全一致。"""
    raw_content = "\\## \\*\\*启动数字\\*\\*怎么读\n\n\\| 指标 \\| 数值 \\|"
    body = {
        "model": "test-model",
        "choices": [
            {
                "message": {"content": raw_content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 5},
    }
    encoded = json.dumps(body, ensure_ascii=False)
    # API 的 JSON 字符串里，字面反斜杠必须编码成两个反斜杠；解析后仍是一个。
    assert "\\\\##" in encoded
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    with respx.mock:
        respx.post("https://example.test/v1/chat/completions").mock(side_effect=handler)
        provider = OpenAICompatibleProvider(
            api_key="sk-test",
            model="test-model",
            base_url="https://example.test/v1",
        )
        result = await provider.generate(
            GenerateRequest(prompt="输出 Markdown 示例", max_tokens=100)
        )

    assert result.text == raw_content


def _escape_markdown_for_test(text: str) -> str:
    """模拟某些模型在正常 Markdown 标记前批量加反斜杠；代码块内部保持不变。"""
    lines: list[str] = []
    in_fence = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            lines.append(line)
            continue
        if in_fence:
            lines.append(line)
            continue
        line = re.sub(r"^(\s*)(#{2,6}) ", r"\1\\\2 ", line)
        line = line.replace("**", r"\*\*")
        if line.lstrip().startswith("|"):
            line = line.replace("|", r"\|")
        line = re.sub(r"^(\s*)- ", r"\1\\- ", line)
        line = re.sub(r"^(\s*)(\d+)\. ", r"\1\2\\. ", line)
        lines.append(line)
    return "\n".join(lines)


def _escaped_section_writer(prompt: str) -> str:
    match = re.search(r"正在写：第 \d+/\d+ 章 —— (.+)", prompt)
    title = (match.group(1).strip() if match else "章节").replace("**", "")
    if "（" in title:
        title = title.split("（", 1)[0].strip()
    return (
        f"\\### \\*\\*{title}\\*\\*\n\n"
        "这一节讨论顺序写速度提升 42%、默认开启 WAL 模式，以及适用于个人开发者的边界。"
        "\\*\\*需要核对的是\\*\\*写入模式与测量口径，不能只看单次演示结果。"
        "正文用于验证 Markdown 规范化、事实保护和发布链路的一致性。"
        "正文用于验证 Markdown 规范化、事实保护和发布链路的一致性。"
        "\n\n"
        "\\| 指标 \\| 数值 \\|\n"
        "\\| --- \\| --- \\|\n"
        "\\| 顺序写提升 \\| 42% \\|\n"
        "\\| 默认模式 \\| WAL \\|\n\n"
        "\\- 顺序写场景\n"
        "\\- 随机写场景\n\n"
        "1\\. 核对写入模式\n"
        "2\\. 评估维护成本\n\n"
        "[文档](https://example.com/openidea?x=1) 与正常行内代码 `openidea serve`。\n\n"
        "```python\n"
        "print(\"hello\")\n"
        "```\n"
    )


def _escaped_deai(prompt: str) -> str:
    article = prompt.split("文章全文：", 1)[-1].split("\n\n规则：", 1)[0].strip()
    return _escape_markdown_for_test(article)


async def test_pipeline_normalizes_escaped_markdown_before_persist_and_render(
    client, scripted_provider, app
):
    """writing 与 deai 均返回转义 Markdown 时，阶段产物、DB、API 与预览保持一致。"""
    scripted_provider.hooks["writing"] = _escaped_section_writer
    scripted_provider.hooks["deai"] = _escaped_deai
    scripted_provider.hooks["quality_revise"] = lambda prompt: json.dumps(
        {"revised_content": "", "summary": "无需修订"}, ensure_ascii=False
    )

    response = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    assert response.status_code == 200, response.text
    run = await _wait_run_status(client, response.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    article_id = run["article_id"]
    assert article_id

    for stage_key in ("article_assembly", "deai", "final_validation"):
        stage_content = run["stage_outputs"][stage_key]["content"]
        assert "\\###" not in stage_content
        assert "\\*\\*" not in stage_content
        assert "\\|" not in stage_content

    async with app.state.container.session_factory() as session:
        row = await session.get(Article, article_id)
        assert row is not None
        db_content = row.content

    detail = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert detail["content"] == db_content
    assert db_content == run["stage_outputs"]["final_validation"]["content"]
    for malformed in ("\\###", "\\##", "\\*\\*", "\\|"):
        assert malformed not in db_content

    assert "### **" in db_content
    assert "**需要核对的是**写入模式" in db_content
    assert "| 指标 | 数值 |" in db_content
    assert "| --- | --- |" in db_content
    assert "| 顺序写提升 | 42% |" in db_content
    assert "- 顺序写场景" in db_content
    assert "1. 核对写入模式" in db_content
    assert "[文档](https://example.com/openidea?x=1)" in db_content
    assert "print(\"hello\")" in db_content

    preview_response = await client.post(
        "/api/v1/render/preview",
        json={
            "markdown": detail["content"],
            "title": detail["title"],
            "platform": "wechat",
            "theme": "default",
        },
    )
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    assert preview["markdown"] == db_content
    html = preview["platform_html"]
    assert "<h3" in html and "<strong>需要核对的是</strong>" in html
    assert "<table" in html and "<th" in html and "42%" in html
    assert "<ul" in html and "<ol" in html
    assert '<a href="https://example.com/openidea?x=1"' in html
    assert "<pre" in html and "print(&quot;hello&quot;)" in html
