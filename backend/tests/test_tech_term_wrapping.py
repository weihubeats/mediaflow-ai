"""英文专业术语行内代码包裹：动态词表、通用专名、标题豁免与保护边界。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from mediaflow.generation.tech_terms import (
    collect_tech_terms,
    collect_terms_from_texts,
    wrap_document_terms,
)
from mediaflow.markdown.normalizer import wrap_tech_terms


def test_wrap_tech_terms_dynamic_and_generic_terms():
    text = (
        "我最近在看的项目叫 MSnip，GitHub 仓库是 xy-tuoren/MSnip。"
        "它用 Swift 实现，对标 CleanShot X、Shottr、PixPin 和 Snipaste，支持离线 OCR。"
    )
    wrapped = wrap_tech_terms(text, terms=collect_terms_from_texts(["约 3 MB 的 MSnip", text]))
    for term in (
        "`MSnip`",
        "`GitHub`",
        "`xy-tuoren/MSnip`",
        "`Swift`",
        "`CleanShot X`",
        "`Shottr`",
        "`PixPin`",
        "`Snipaste`",
        "`OCR`",
    ):
        assert term in wrapped
    assert "`MB`" not in wrapped and "`3`" not in wrapped  # 数字与单位不被包裹


def test_wrap_tech_terms_protects_code_links_images_and_numbers():
    text = (
        "```swift\nlet MSnip = 1\n```\n\n"
        "已有 `MSnip` 不重复包裹；项目打开只要 0.9 秒，体积约 3 MB\n\n"
        "参考来源：[xy-tuoren/MSnip](https://github.com/xy-tuoren/MSnip)\n\n"
        "![MSnip 截图](/files/images/MSnip.png)\n\n"
        "回到 CleanShot X/Shottr"
    )
    wrapped = wrap_document_terms(text)
    assert "```swift\nlet MSnip = 1\n```" in wrapped
    assert "已有 `MSnip` 不重复包裹" in wrapped
    assert "`0.9`" not in wrapped and "`3`" not in wrapped and "`MB`" not in wrapped
    assert "[xy-tuoren/MSnip](https://github.com/xy-tuoren/MSnip)" in wrapped
    assert "![MSnip 截图](/files/images/MSnip.png)" in wrapped
    assert "`CleanShot X`/`Shottr`" in wrapped


def test_wrap_document_terms_skips_headings_and_image_lines():
    text = (
        "## 截图之后还要切三个工具：MSnip 想收拢的 Mac 截图工作流\n\n"
        "正文里 MSnip 用 Swift 写成，支持 OCR\n\n"
        "![MSnip 界面](/files/images/msnip.png)"
    )
    wrapped = wrap_document_terms(text)
    assert wrapped.splitlines()[0] == text.splitlines()[0]
    assert "`MSnip` 用 `Swift` 写成，支持 `OCR`" in wrapped
    assert wrapped.splitlines()[-1] == text.splitlines()[-1]


def test_collect_tech_terms_from_pipeline_state():
    state = SimpleNamespace(
        task_config=SimpleNamespace(
            topic="约 3 MB 的原生 Swift 截图工具 MSnip",
            manual_text="",
            custom_instruction="",
        ),
        source_collection=SimpleNamespace(
            sources=[SimpleNamespace(title="MSnip", url="https://github.com/xy-tuoren/MSnip")]
        ),
        title_set=None,
        revision_report=SimpleNamespace(title="MSnip 值得试吗", content=""),
        article_outline=None,
        evidence_store=None,
    )
    terms = collect_tech_terms(state)
    assert "MSnip" in terms
    assert "README" in terms  # 固定词表仍在
    assert "Swift" in terms


@pytest.mark.asyncio
async def test_derive_final_article_wraps_terms_but_not_title():
    from mediaflow.generation.context import PipelineState
    from mediaflow.generation.orchestrator import GenerationOrchestrator

    class _DummySession:
        async def get(self, *_args, **_kwargs):
            return None

        async def commit(self):
            return None

    class _DummyFactory:
        async def __aenter__(self):
            return _DummySession()

        async def __aexit__(self, *_args):
            return None

    orchestrator = GenerationOrchestrator(None)
    orchestrator._factory = _DummyFactory
    state = PipelineState(
        task_config=SimpleNamespace(
            article_type="project_recommendation",
            topic="约 3 MB 的原生 Swift 截图工具 MSnip",
            manual_text="",
            custom_instruction="",
            platform="wechat",
        ),
        revision_report=SimpleNamespace(
            title="约 3 MB 的原生 Swift 截图工具 MSnip：Mac 开发者值得花十分钟试一次吗？",
            content=(
                "## 截图之后还要切三个工具：MSnip 想收拢的 Mac 截图工作流\n\n"
                "MSnip 用 Swift 写成，对标 CleanShot X 和 Shottr，体积约 3 MB"
            ),
        ),
        validation_report=SimpleNamespace(
            revised_content=None,
            status="PASS",
            publishable=True,
            requires_confirmation=False,
            summary="ok",
        ),
        source_collection=SimpleNamespace(
            sources=[SimpleNamespace(title="MSnip", url="https://github.com/xy-tuoren/MSnip")]
        ),
    )
    await orchestrator._derive_final_article("job-1", state)
    article = state.final_article
    assert article is not None
    assert "MSnip" in article.title and "`MSnip`" not in article.title
    assert article.content.splitlines()[0].startswith("## ")
    assert "`MSnip`" not in article.content.splitlines()[0]
    assert "`MSnip` 用 `Swift` 写成，对标 `CleanShot X` 和 `Shottr`" in article.content
