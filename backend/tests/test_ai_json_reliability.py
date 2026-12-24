"""模型调用层 JSON 可靠性：截断识别、有限重试、模型能力适配（全离线）。"""

from __future__ import annotations

import pytest

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult
from mediaflow.ai.json_reliability import (
    CallPolicy,
    JsonCallError,
    call_json,
    capabilities_for,
    classify_attempt,
    scan_json_output,
)
from mediaflow.core.errors import ExternalServiceError, ProviderTransientError
from mediaflow.generation.contracts import StageFailure
from mediaflow.generation.runtime import GenerationRuntime

VALID = '{"task": "ok", "edits": [{"paragraph_id": "p-001", "after": "改后文本"}]}'


def _result(
    text: str,
    *,
    finish: str = "stop",
    output_tokens: int | None = None,
    input_tokens: int = 100,
    model: str = "scripted-1",
) -> GenerateResult:
    return GenerateResult(
        text=text,
        model=model,
        provider="scripted",
        input_tokens=input_tokens,
        output_tokens=output_tokens if output_tokens is not None else max(1, len(text) // 4),
        finish_reason=finish,
        raw={},
    )


class ScriptedAI(AIProvider):
    """按脚本依次返回结果/抛异常；脚本耗尽后重复最后一项。"""

    name = "scripted"

    def __init__(self, script: list[object], *, model: str = "scripted-1"):
        self._script = list(script)
        self._model = model
        self.requests: list[GenerateRequest] = []

    @property
    def model(self) -> str:
        return self._model

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        self.requests.append(request)
        step = self._script.pop(0) if len(self._script) > 1 else self._script[0]
        if isinstance(step, BaseException):
            raise step
        return step  # type: ignore[return-value]

    async def health_check(self) -> dict:
        return {"ok": True, "message": "ok"}


async def _call(script: list[object], *, max_tokens: int = 2048, attempts: int = 2):
    provider = ScriptedAI(script)
    request = GenerateRequest(prompt="只输出 JSON", max_tokens=max_tokens, json_mode=True)
    outcome = await call_json(
        provider,
        request,
        capabilities=capabilities_for("scripted", "scripted-1"),
        policy=CallPolicy(max_attempts=attempts),
    )
    return outcome, provider


async def test_normal_json_returns_without_retry():
    outcome, provider = await _call([_result(VALID)])
    assert outcome.payload == {
        "task": "ok",
        "edits": [{"paragraph_id": "p-001", "after": "改后文本"}],
    }
    assert len(outcome.attempts) == 1
    assert outcome.attempts[0].ok is True
    assert outcome.attempts[0].finish_reason == "stop"
    assert len(provider.requests) == 1


async def test_truncated_json_retries_with_larger_budget():
    truncated = _result('{"task": "ok", "edits": [{"paragraph_id": "p-001"', output_tokens=2048)
    outcome, provider = await _call([truncated, _result(VALID)])
    assert outcome.payload["task"] == "ok"
    assert len(outcome.attempts) == 2
    first, second = outcome.attempts
    assert first.ok is False
    assert first.problem == "truncated_token_budget"
    assert second.ok is True
    assert second.max_tokens > first.max_tokens
    assert [request.max_tokens for request in provider.requests] == [
        first.max_tokens,
        second.max_tokens,
    ]


async def test_finish_reason_length_is_truncation_not_json_error():
    cut = _result('{"task": "ok", "edits": [', finish="length", output_tokens=2048)
    with pytest.raises(JsonCallError) as excinfo:
        await _call([cut], attempts=2)
    error = excinfo.value
    assert error.code == "output_truncated"
    assert error.problem is not None and error.problem.kind == "truncated_finish_reason"
    assert len(error.attempts) == 2
    assert all(item.problem == "truncated_finish_reason" for item in error.attempts)
    assert "finish_reason=length" in error.message


async def test_output_token_limit_without_json_completion():
    capped = _result('{"task": "ok", "edits": [{"paragraph_id": "p-001", "after": "长', output_tokens=4096)
    scan, problem = classify_attempt(
        result=capped,
        requested_max_tokens=4096,
        capabilities=capabilities_for("scripted", "scripted-1"),
        json_mode=True,
    )
    assert scan is not None and scan.status == "truncated"
    assert problem is not None and problem.kind == "truncated_token_budget"
    assert problem.token_limited is True


async def test_unclosed_json_without_budget_pressure_is_still_truncation():
    short = _result('{"task": "ok", "edits": [', output_tokens=120)
    _scan, problem = classify_attempt(
        result=short,
        requested_max_tokens=4096,
        capabilities=capabilities_for("scripted", "scripted-1"),
        json_mode=True,
    )
    assert problem is not None
    assert problem.kind == "truncated_unclosed_json"
    assert problem.token_limited is True


async def test_invalid_json_syntax_is_not_reported_as_truncation():
    broken = _result('{"task": "ok",, "edits": []}')
    _scan, problem = classify_attempt(
        result=broken,
        requested_max_tokens=4096,
        capabilities=capabilities_for("scripted", "scripted-1"),
        json_mode=True,
    )
    assert problem is not None
    assert problem.kind == "invalid_json"
    assert problem.token_limited is False


async def test_invalid_json_retries_without_growing_budget_then_fails():
    broken = _result('{"task": "ok",, "edits": []}')
    with pytest.raises(JsonCallError) as excinfo:
        await _call([broken], attempts=2)
    error = excinfo.value
    assert error.code == "invalid_model_json"
    assert len(error.attempts) == 2
    assert {item.max_tokens for item in error.attempts} == {2048}
    assert "JSON 语法错误" in error.message


async def test_provider_error_retries_then_succeeds():
    provider = ScriptedAI([ProviderTransientError("网关 502"), _result(VALID)])
    request = GenerateRequest(prompt="只输出 JSON", max_tokens=2048, json_mode=True)
    outcome = await call_json(
        provider,
        request,
        capabilities=capabilities_for("scripted", "scripted-1"),
        policy=CallPolicy(max_attempts=2),
    )
    assert outcome.payload["task"] == "ok"
    assert [item.problem for item in outcome.attempts] == ["provider_error", ""]
    assert outcome.attempts[0].error_code == "model_call_failed"
    assert len(provider.requests) == 2


async def test_non_retryable_provider_error_stops_after_one_attempt():
    provider = ScriptedAI([ExternalServiceError("401 未授权")])
    request = GenerateRequest(prompt="只输出 JSON", max_tokens=2048, json_mode=True)
    with pytest.raises(JsonCallError) as excinfo:
        await call_json(
            provider,
            request,
            capabilities=capabilities_for("scripted", "scripted-1"),
            policy=CallPolicy(max_attempts=3),
        )
    assert excinfo.value.code == "model_call_failed"
    assert excinfo.value.retryable is False
    assert len(excinfo.value.attempts) == 1
    assert len(provider.requests) == 1


async def test_retry_exhausted_reports_every_attempt():
    truncated = _result('{"edits": [{"paragraph_id": "p-001"', output_tokens=2048)
    with pytest.raises(JsonCallError) as excinfo:
        await _call([truncated], attempts=3)
    error = excinfo.value
    assert error.code == "output_truncated"
    assert len(error.attempts) == 3
    assert [item.attempt for item in error.attempts] == [1, 2, 3]
    budgets = [item.max_tokens for item in error.attempts]
    assert budgets[0] < budgets[1] <= budgets[2]
    assert all(item.duration_ms >= 0 for item in error.attempts)
    assert "重试上限 3 次" in error.message


def test_scan_json_output_distinguishes_truncated_from_invalid():
    assert scan_json_output(VALID).status == "ok"
    assert scan_json_output("```json\n" + VALID + "\n```").status == "ok"
    assert scan_json_output('{"a": 1').status == "truncated"
    assert scan_json_output('{"a": "未闭合').status == "truncated"
    assert scan_json_output('{"a": ,}').status == "invalid"
    assert scan_json_output("这里没有任何 JSON").status == "invalid"
    assert scan_json_output("   ").status == "empty"


def test_capabilities_are_model_specific():
    deepseek = capabilities_for(
        "openai_compatible", "deepseek-reasoner", base_url="https://api.deepseek.com/v1"
    )
    assert deepseek.thinking_mode == "toggle"
    assert deepseek.disable_thinking_when_json is True
    assert deepseek.reasoning_shares_output_budget is True
    assert deepseek.should_disable_thinking(json_mode=True, explicit=False) is True
    assert deepseek.should_disable_thinking(json_mode=False, explicit=False) is False

    plain = capabilities_for("openai_compatible", "qwen2.5-72b")
    assert plain.thinking_mode == "unsupported"
    assert plain.should_disable_thinking(json_mode=True, explicit=False) is False

    sensenova = capabilities_for(
        "openai_compatible", "sensenova-6.8-flash-lite", base_url="https://token.sensenova.cn/v1"
    )
    assert sensenova.thinking_mode == "always_disabled"
    assert sensenova.should_disable_thinking(json_mode=False, explicit=False) is True

    reasoning = capabilities_for("openai", "o3-mini")
    assert reasoning.max_tokens_parameter == "max_completion_tokens"
    assert reasoning.supports_temperature is False
    assert reasoning.max_output_tokens == 32768

    claude = capabilities_for("anthropic", "claude-sonnet-4-20250514")
    assert claude.supports_json_mode is False
    assert claude.max_output_tokens == 16000

    # 预算夹紧：既不允许 0，也不允许超过模型上限
    assert capabilities_for("openai", "gpt-4o-mini").clamp_budget(999999) == 16384
    assert capabilities_for("openai", "gpt-4o-mini").clamp_budget(0) > 0


class _FakePromptStore:
    def __init__(self, text: str = "提示词"):
        self._text = text

    async def render(self, key: str, variables: dict, **_kwargs) -> object:  # noqa: ANN001
        from types import SimpleNamespace

        return SimpleNamespace(
            text=self._text,
            version="file:v1",
            content_hash="0" * 64,
            template_content=self._text,
            template_source="file",
            missing_variables=[],
        )


def _runtime(provider: ScriptedAI, **params) -> GenerationRuntime:
    return GenerationRuntime(
        provider,
        _FakePromptStore(),
        config_payload={"model_parameters": {"max_tokens": 8192, **params}},
    )


async def test_runtime_records_every_attempt_and_raises_truncation():
    truncated = _result('{"edits": [{"paragraph_id": "p-001"', output_tokens=4096)
    provider = ScriptedAI([truncated])
    runtime = _runtime(provider, json_max_attempts=2)
    with pytest.raises(StageFailure) as excinfo:
        await runtime.complete_json("gen_editorial_revision", {"x": 1})
    failure = excinfo.value
    assert failure.code == "output_truncated"
    assert failure.category.value == "model_call"
    assert failure.retryable is True
    assert len(runtime.calls) == 2
    for record in runtime.calls:
        assert record.truncated is True
        assert record.finish_reason == "stop"
        assert record.output_tokens == 4096
        assert record.error == "output_truncated"
        assert record.attempts and record.attempts[-1]["ok"] is False


async def test_runtime_caps_output_budget_per_prompt():
    provider = ScriptedAI([_result(VALID)])
    runtime = _runtime(provider)
    await runtime.complete_json("gen_editorial_revision", {})
    await runtime.complete_json("gen_research_analysis", {})
    assert provider.requests[0].max_tokens == 4096
    assert provider.requests[1].max_tokens == 8192


async def test_runtime_retry_success_keeps_audit_chain():
    truncated = _result('{"edits": [', output_tokens=4096)
    provider = ScriptedAI([truncated, _result(VALID)])
    runtime = _runtime(provider, json_max_attempts=2)
    payload, record = await runtime.complete_json("gen_editorial_revision", {})
    assert payload["task"] == "ok"
    assert len(runtime.calls) == 2
    assert record.raw_output == VALID
    assert record.error == ""
    assert [item["ok"] for item in record.attempts] == [False, True]
    assert provider.requests[1].max_tokens > provider.requests[0].max_tokens


async def test_runtime_text_truncation_is_reported_as_failure():
    cut = _result("正文写到一半", finish="length", output_tokens=2048)
    provider = ScriptedAI([cut])
    runtime = _runtime(provider, json_max_attempts=2)
    with pytest.raises(StageFailure) as excinfo:
        await runtime.complete_text("gen_article_drafting", {})
    assert excinfo.value.code == "output_truncated"
    assert len(runtime.calls) == 2


async def test_invalid_json_retry_lowers_temperature():
    broken = _result('{"task": "ok",, "edits": []}')
    provider = ScriptedAI([broken, _result(VALID)])
    request = GenerateRequest(
        prompt="只输出 JSON", max_tokens=2048, temperature=0.6, json_mode=True
    )
    outcome = await call_json(
        provider,
        request,
        capabilities=capabilities_for("scripted", "scripted-1"),
        policy=CallPolicy(max_attempts=2),
    )
    assert outcome.payload["task"] == "ok"
    assert provider.requests[0].temperature == 0.6
    assert provider.requests[1].temperature == 0.4
    assert provider.requests[0].max_tokens == provider.requests[1].max_tokens


async def test_provider_truncation_flag_is_honoured_without_json_parsing():
    flagged = GenerateResult(
        text="完整但被标记截断的内容",
        model="scripted-1",
        provider="scripted",
        input_tokens=10,
        output_tokens=99,
        finish_reason="stop",
        raw={"truncated": True},
    )
    _scan, problem = classify_attempt(
        result=flagged,
        requested_max_tokens=4096,
        capabilities=capabilities_for("scripted", "scripted-1"),
        json_mode=False,
    )
    assert problem is not None
    assert problem.kind == "truncated_finish_reason"
    assert problem.token_limited is True
