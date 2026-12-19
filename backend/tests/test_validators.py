"""load_json_from_llm 对模型常见输出问题的容错测试。"""

import pytest

from mediaflow.pipeline.validators import load_json_from_llm


def test_plain_json_object():
    assert load_json_from_llm('{"a": 1, "b": "x"}') == {"a": 1, "b": "x"}


def test_fenced_json_with_explanation():
    text = '下面是结果：\n\n```json\n{"a": 1}\n```\n希望有帮助。'
    assert load_json_from_llm(text) == {"a": 1}


def test_multiple_fences_picks_json_block():
    text = '示例代码：\n```\nprint(1)\n```\n结果：\n```json\n{"facts": [{"id": "f1"}]}\n```'
    assert load_json_from_llm(text) == {"facts": [{"id": "f1"}]}


def test_skips_non_json_braces_before_real_object():
    text = '格式示例 {not valid json}，实际输出：{"a": 2}'
    assert load_json_from_llm(text) == {"a": 2}


def test_repairs_trailing_commas():
    assert load_json_from_llm('{"a": 1, "b": [1, 2,],}') == {"a": 1, "b": [1, 2]}


def test_repairs_raw_newline_in_string():
    text = '{"summary": "第一行\n第二行"}'
    assert load_json_from_llm(text) == {"summary": "第一行\n第二行"}


def test_full_width_braces_tolerated():
    assert load_json_from_llm('｛"a": 3｝') == {"a": 3}


def test_no_json_object_raises_clear_error():
    with pytest.raises(ValueError, match="没有 JSON 对象"):
        load_json_from_llm("抱歉，我无法输出 JSON")


def test_unclosed_object_raises_clear_error():
    with pytest.raises(ValueError, match="未闭合"):
        load_json_from_llm('{"a": 1, "b": ')
