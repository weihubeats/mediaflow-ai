"""段落级 Patch 安全机制：稳定 id、结构保护、失败回滚（全离线）。"""

from __future__ import annotations

from mediaflow.generation.editorial_engine import apply_paragraph_edits
from mediaflow.generation.paragraph_patch import (
    apply_paragraph_patch,
    index_paragraphs,
    paragraph_outline,
)

ARTICLE = """## 开头

这是第一段，介绍项目解决的问题与适用场景。

## 数据

据项目方公布，打开项目 0.9 秒，冷启动 3.1 秒。

## 实践

- 第一步：安装依赖
- 第二步：运行命令

## 结尾

这是结尾。"""


def _patch(edits: list[dict]) -> dict:
    return {"edits": edits}


def test_paragraph_ids_are_stable_and_do_not_depend_on_text():
    nodes = index_paragraphs(ARTICLE)
    assert [node.paragraph_id for node in nodes] == [
        "p-001",
        "p-002",
        "p-003",
        "p-004",
        "p-005",
        "p-006",
        "p-007",
        "p-008",
    ]
    outline = paragraph_outline(ARTICLE)
    assert outline[0]["kind"] == "heading" and outline[0]["level"] == 2
    # 同样的结构（不同文本）得到同样的 id，id 不依赖段落内容
    other = ARTICLE.replace("这是第一段，介绍项目解决的问题与适用场景。", "完全不同的段落文本。")
    assert [n.paragraph_id for n in index_paragraphs(other)] == [
        n.paragraph_id for n in nodes
    ]


def test_replace_one_paragraph_keeps_rest_untouched():
    result = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "paragraph_id": "p-002",
                    "operation": "replace",
                    "after": "这一段被改写成更具体的场景描述。",
                    "reason": "增强场景感",
                }
            ]
        ),
    )
    assert result.rolled_back is False
    assert result.applied_count == 1
    assert "这一段被改写成更具体的场景描述。" in result.content
    assert "据项目方公布，打开项目 0.9 秒，冷启动 3.1 秒。" in result.content
    assert result.content.count("## ") == ARTICLE.count("## ")


def test_deleting_heading_is_rejected_and_original_kept():
    result = apply_paragraph_patch(
        ARTICLE,
        _patch([{"paragraph_id": "p-003", "operation": "delete", "reason": "结构优化"}]),
    )
    assert result.rolled_back is False
    assert result.applied_count == 0
    assert result.content == ARTICLE
    assert any(item.code == "heading_protected" for item in result.rejected)


def test_rewrite_heading_must_keep_level():
    ok = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "paragraph_id": "p-003",
                    "operation": "rewrite_heading",
                    "after": "## 实测数据",
                    "reason": "标题更具体",
                }
            ]
        ),
    )
    assert ok.rolled_back is False
    assert "## 实测数据" in ok.content

    bad = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "paragraph_id": "p-003",
                    "operation": "rewrite_heading",
                    "after": "# 实测数据",
                    "reason": "改层级",
                }
            ]
        ),
    )
    assert bad.content == ARTICLE
    assert any(item.code == "heading_level_changed" for item in bad.rejected)


def test_copied_paragraph_is_rejected_and_whole_patch_rolled_back():
    result = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "paragraph_id": "p-004",
                    "operation": "replace",
                    "after": "这是第一段，介绍项目解决的问题与适用场景。",
                    "reason": "补一段开头",
                }
            ]
        ),
    )
    assert result.rolled_back is True
    assert result.content == ARTICLE
    assert any(item.code == "duplicate_paragraph" for item in result.issues)


def test_duplicate_edit_on_same_paragraph_is_rejected():
    result = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "paragraph_id": "p-002",
                    "operation": "replace",
                    "after": "第一次改写。",
                    "reason": "a",
                },
                {
                    "paragraph_id": "p-002",
                    "operation": "replace",
                    "after": "第二次改写。",
                    "reason": "b",
                },
            ]
        ),
    )
    assert result.rolled_back is True
    assert result.content == ARTICLE
    assert any(item.code == "duplicate_paragraph_edit" for item in result.issues)


def test_unknown_paragraph_id_is_skipped_without_touching_others():
    result = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {"paragraph_id": "p-999", "operation": "replace", "after": "不存在"},
                {
                    "paragraph_id": "p-004",
                    "operation": "replace",
                    "after": "- 第一步：安装依赖\n- 第二步：运行命令\n- 第三步：查看结果",
                    "reason": "补充步骤",
                },
            ]
        ),
    )
    assert result.rolled_back is False
    assert "第三步：查看结果" in result.content
    assert any(item.code == "unknown_paragraph" for item in result.rejected)


def test_empty_after_never_clears_a_paragraph():
    result = apply_paragraph_patch(
        ARTICLE,
        _patch([{"paragraph_id": "p-002", "operation": "replace", "after": "   "}]),
    )
    assert result.content == ARTICLE
    assert result.applied_count == 0
    assert any(item.code == "empty_content" for item in result.rejected)


def test_partial_success_keeps_original_structure():
    result = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {"paragraph_id": "p-999", "operation": "delete"},
                {"paragraph_id": "p-002", "operation": "replace", "after": ""},
                {
                    "paragraph_id": "p-006",
                    "operation": "replace",
                    "after": "- 第一步：安装依赖并检查版本\n- 第二步：运行命令",
                    "reason": "补充版本检查",
                },
            ]
        ),
    )
    assert result.rolled_back is False
    assert result.applied_count == 1
    assert "安装依赖并检查版本" in result.content
    assert "## 数据" in result.content and "## 结尾" in result.content
    assert [item.code for item in result.rejected] == ["unknown_paragraph", "empty_content"]


def test_deleted_paragraph_is_reported_as_lost_in_legacy_content_protocol():
    without_paragraph = ARTICLE.replace(
        "据项目方公布，打开项目 0.9 秒，冷启动 3.1 秒。\n\n", ""
    )
    result = apply_paragraph_edits(
        ARTICLE, {"content": without_paragraph}, task="language_polish"
    )
    assert result.rolled_back is True
    assert result.content == ARTICLE
    assert any(item["code"] == "paragraph_lost" for item in result.issues)


def test_image_and_reference_markers_are_protected():
    article = ARTICLE + "\n\n![架构图](https://example.com/a.png)\n\n见 [官方文档](https://example.com/docs)。"
    result = apply_paragraph_patch(
        article,
        _patch(
            [
                {
                    "paragraph_id": "p-009",
                    "operation": "delete",
                    "reason": "删掉图片",
                }
            ]
        ),
    )
    assert result.rolled_back is True
    assert "https://example.com/a.png" in result.content
    assert "https://example.com/docs" in result.content
    assert any(item.code == "image_marker_lost" for item in result.issues)


def test_insert_is_anchored_and_cannot_add_headings():
    ok = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "anchor_paragraph_id": "p-006",
                    "operation": "insert",
                    "position": "after",
                    "after": "- 第三步：查看输出结果",
                    "reason": "补充步骤",
                }
            ]
        ),
    )
    assert ok.rolled_back is False
    assert ok.content.index("第三步") > ok.content.index("第二步")
    assert ok.content.index("第三步") < ok.content.index("## 结尾")

    rejected = apply_paragraph_patch(
        ARTICLE,
        _patch(
            [
                {
                    "paragraph_id": "p-006",
                    "operation": "insert",
                    "after": "## 新章节\n\n新增内容",
                    "reason": "加章节",
                }
            ]
        ),
    )
    assert rejected.content == ARTICLE
    assert any(item.code == "insert_heading_rejected" for item in rejected.rejected)
