"""结构化 JSON 调用的可靠性层：截断识别、失败分类、有限重试与模型能力适配。

设计原则（与任务要求一一对应）：

- 截断必须由「Provider 明确信号」或「Token 预算用尽 + JSON 不完整」共同判定，
  绝不因为 JSON 解析失败就推断成截断（语法错误与截断是两类失败）。
- 重试次数硬上限，每次尝试都记录 Token / 耗时 / 失败原因；不值得重试的失败立即终止。
- 不同模型的 max_tokens 语义、思考开关、JSON 模式支持由能力表决定，
  不在 Provider 里对所有模型无条件关闭思考。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult
from mediaflow.core.errors import MediaflowError, ProviderTransientError

# Provider 明确表示「因输出上限被截断」的 finish_reason（OpenAI / Anthropic / 兼容层）
TRUNCATION_FINISH_REASONS = frozenset(
    {"length", "max_tokens", "max_output_tokens", "token_limit", "model_length"}
)


@dataclass(frozen=True)
class ModelCapabilities:
    """单个模型的调用语义：预算上限、参数名、JSON 模式、思考开关。"""

    provider: str
    model: str
    max_output_tokens: int = 8192
    # OpenAI 推理模型只接受 max_completion_tokens；其余用 max_tokens
    max_tokens_parameter: str = "max_tokens"
    supports_json_mode: bool = True
    # unsupported：不暴露思考开关；toggle：可开关；always_disabled：常开所以总是关闭
    thinking_mode: str = "unsupported"
    disable_thinking_when_json: bool = False
    reasoning_shares_output_budget: bool = False
    supports_temperature: bool = True

    def clamp_budget(self, requested: int | None) -> int:
        value = int(requested or 0)
        if value <= 0:
            value = min(4096, self.max_output_tokens)
        return max(256, min(value, self.max_output_tokens))

    def should_disable_thinking(self, *, json_mode: bool, explicit: bool) -> bool:
        if self.thinking_mode == "always_disabled":
            return True
        if self.thinking_mode != "toggle":
            return False
        return bool(explicit) or (json_mode and self.disable_thinking_when_json)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "max_output_tokens": self.max_output_tokens,
            "max_tokens_parameter": self.max_tokens_parameter,
            "supports_json_mode": self.supports_json_mode,
            "thinking_mode": self.thinking_mode,
            "disable_thinking_when_json": self.disable_thinking_when_json,
            "reasoning_shares_output_budget": self.reasoning_shares_output_budget,
        }


_REASONING_MODEL_PREFIXES = ("o1", "o3", "o4", "gpt-5")


def capabilities_for(
    provider_name: str, model: str, *, base_url: str = ""
) -> ModelCapabilities:
    """按 Provider 与模型推断能力；未知模型走保守默认（JSON 模式 + 8192 预算）。"""
    name = (provider_name or "").strip().lower()
    model_key = (model or "").strip().lower()
    host = ""
    if base_url:
        from urllib.parse import urlparse

        try:
            host = (urlparse(base_url).hostname or "").lower()
        except ValueError:
            host = ""

    if name == "anthropic" or "claude" in model_key:
        return ModelCapabilities(
            provider=name or "anthropic",
            model=model,
            max_output_tokens=16000,
            supports_json_mode=False,
            thinking_mode="unsupported",
        )
    if "sensenova" in model_key or host == "token.sensenova.cn":
        return ModelCapabilities(
            provider=name,
            model=model,
            max_output_tokens=8192,
            thinking_mode="always_disabled",
            disable_thinking_when_json=True,
        )
    if "deepseek" in model_key:
        reasoning = "reasoner" in model_key or "r1" in model_key
        return ModelCapabilities(
            provider=name,
            model=model,
            max_output_tokens=8192,
            thinking_mode="toggle",
            disable_thinking_when_json=True,
            reasoning_shares_output_budget=reasoning,
        )
    if model_key.startswith(_REASONING_MODEL_PREFIXES):
        return ModelCapabilities(
            provider=name or "openai",
            model=model,
            max_output_tokens=32768,
            max_tokens_parameter="max_completion_tokens",
            thinking_mode="unsupported",
            reasoning_shares_output_budget=True,
            supports_temperature=False,
        )
    if name == "openai" or model_key.startswith("gpt-4"):
        return ModelCapabilities(
            provider=name or "openai",
            model=model,
            max_output_tokens=16384,
            thinking_mode="unsupported",
        )
    if name in {"mock", "scripted"}:
        return ModelCapabilities(provider=name, model=model, max_output_tokens=8192)
    return ModelCapabilities(provider=name, model=model)


def resolve_capabilities(provider: AIProvider) -> ModelCapabilities:
    return capabilities_for(
        str(getattr(provider, "name", "") or ""),
        str(getattr(provider, "model", "") or ""),
        base_url=str(getattr(provider, "base_url", "") or ""),
    )


@dataclass(frozen=True)
class JsonScan:
    """对模型输出做结构扫描：完整 / 未闭合（疑似截断）/ 语法错误 / 空。"""

    status: str  # ok / truncated / invalid / empty
    payload: dict[str, Any] | None = None
    detail: str = ""


def _walk_json(text: str, start: int) -> tuple[int | None, bool]:
    """从 start 的 { 开始找配对结尾；返回 (结束下标, 是否到文本末尾仍未闭合)。"""
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
            if depth == 0:
                return index + 1, False
            if depth < 0:
                return None, False
    return None, True


def scan_json_output(text: str) -> JsonScan:
    """兼容 ```json 围栏与前后说明文字，并区分「未闭合」与「语法错误」。"""
    raw = (text or "").strip()
    if not raw:
        return JsonScan("empty", detail="模型返回空内容")
    candidates = [raw]
    if "```" in raw:
        for block in raw.split("```"):
            candidate = block.strip()
            if candidate.lower().startswith("json"):
                candidate = candidate[4:].strip()
            if candidate and candidate not in candidates:
                candidates.append(candidate)
    unterminated = False
    invalid_detail = ""
    for candidate in candidates:
        start = candidate.find("{")
        if start < 0:
            continue
        end, cut_short = _walk_json(candidate, start)
        if end is None:
            unterminated = unterminated or cut_short
            continue
        chunk = candidate[start:end]
        try:
            parsed = json.loads(chunk)
        except json.JSONDecodeError as exc:
            invalid_detail = invalid_detail or f"JSON 语法错误：{exc.msg}（位置 {exc.pos}）"
            continue
        if isinstance(parsed, dict):
            return JsonScan("ok", payload=parsed)
        invalid_detail = invalid_detail or "JSON 顶层不是对象"
    if unterminated:
        return JsonScan("truncated", detail="JSON 结构未闭合（疑似输出被截断）")
    return JsonScan("invalid", detail=invalid_detail or "未找到合法 JSON 对象")


PROBLEM_TRUNCATED_FINISH = "truncated_finish_reason"
PROBLEM_TRUNCATED_BUDGET = "truncated_token_budget"
PROBLEM_TRUNCATED_JSON = "truncated_unclosed_json"
PROBLEM_INVALID_JSON = "invalid_json"
PROBLEM_EMPTY_OUTPUT = "empty_output"
PROBLEM_PROVIDER_ERROR = "provider_error"

_TRUNCATION_PROBLEMS = frozenset(
    {PROBLEM_TRUNCATED_FINISH, PROBLEM_TRUNCATED_BUDGET, PROBLEM_TRUNCATED_JSON}
)

_ERROR_CODE_BY_PROBLEM = {
    PROBLEM_TRUNCATED_FINISH: "output_truncated",
    PROBLEM_TRUNCATED_BUDGET: "output_truncated",
    PROBLEM_TRUNCATED_JSON: "output_truncated",
    PROBLEM_INVALID_JSON: "invalid_model_json",
    PROBLEM_EMPTY_OUTPUT: "empty_model_output",
    PROBLEM_PROVIDER_ERROR: "model_call_failed",
}

_PROBLEM_LABELS = {
    PROBLEM_TRUNCATED_FINISH: "Provider 报告输出达到上限（finish_reason=length/max_tokens）",
    PROBLEM_TRUNCATED_BUDGET: "输出 token 数已达本次预算且 JSON 不完整",
    PROBLEM_TRUNCATED_JSON: "JSON 未闭合但未报告截断",
    PROBLEM_INVALID_JSON: "JSON 语法错误",
    PROBLEM_EMPTY_OUTPUT: "模型返回空内容",
    PROBLEM_PROVIDER_ERROR: "Provider 调用异常",
}


@dataclass(frozen=True)
class OutputProblem:
    """一次尝试的失败判定；决定是否值得重试、是否抬高输出预算。"""

    kind: str
    detail: str
    retryable: bool = True
    token_limited: bool = False

    @property
    def label(self) -> str:
        return _PROBLEM_LABELS.get(self.kind, self.kind)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "detail": self.detail,
            "retryable": self.retryable,
            "token_limited": self.token_limited,
        }


def classify_attempt(
    *,
    result: GenerateResult | None,
    requested_max_tokens: int,
    capabilities: ModelCapabilities,
    json_mode: bool,
) -> tuple[JsonScan | None, OutputProblem | None]:
    """判定一次输出是否可用；截断必须有 Provider 信号或「预算用尽 + JSON 不完整」。"""
    if result is None:
        return None, OutputProblem(PROBLEM_PROVIDER_ERROR, "未取得生成结果")
    finish = str(result.finish_reason or "").strip().lower()
    raw = result.raw if isinstance(result.raw, dict) else {}
    provider_flag = raw.get("truncated") if isinstance(raw, dict) else None
    if finish in TRUNCATION_FINISH_REASONS or provider_flag is True:
        return None, OutputProblem(
            PROBLEM_TRUNCATED_FINISH,
            f"finish_reason={finish or 'truncated'}",
            token_limited=True,
        )
    text = result.text or ""
    if not json_mode:
        if not text.strip():
            return None, OutputProblem(PROBLEM_EMPTY_OUTPUT, "模型返回空内容")
        return None, None
    scan = scan_json_output(text)
    if scan.status == "ok":
        return scan, None
    if scan.status == "empty":
        return scan, OutputProblem(PROBLEM_EMPTY_OUTPUT, scan.detail)
    if scan.status == "truncated":
        output_tokens = int(result.output_tokens or 0)
        near_budget = bool(output_tokens) and output_tokens >= max(
            1, int(requested_max_tokens * 0.9)
        )
        if near_budget:
            return scan, OutputProblem(
                PROBLEM_TRUNCATED_BUDGET,
                f"输出 {output_tokens} tokens 已达预算 {requested_max_tokens}，JSON 不完整",
                token_limited=True,
            )
        return scan, OutputProblem(
            PROBLEM_TRUNCATED_JSON,
            f"{scan.detail}（输出 {output_tokens or '未知'} tokens，预算 {requested_max_tokens}）",
            token_limited=True,
        )
    return scan, OutputProblem(PROBLEM_INVALID_JSON, scan.detail)


@dataclass(frozen=True)
class CallPolicy:
    """有限重试策略：次数硬上限 + 截断时抬高预算，其余失败不改变预算。"""

    max_attempts: int = 2
    budget_growth: float = 1.5
    min_budget_bump: int = 1024
    retry_transient_errors: bool = True

    def normalized(self) -> CallPolicy:
        return CallPolicy(
            max_attempts=max(1, min(int(self.max_attempts or 1), 4)),
            budget_growth=max(1.0, min(float(self.budget_growth or 1.0), 4.0)),
            min_budget_bump=max(0, int(self.min_budget_bump or 0)),
            retry_transient_errors=bool(self.retry_transient_errors),
        )

    def next_budget(
        self,
        current: int,
        capabilities: ModelCapabilities,
        problem: OutputProblem | None,
    ) -> int:
        if problem is None or not problem.token_limited:
            return current
        bumped = max(
            int(current * self.budget_growth), current + self.min_budget_bump
        )
        return capabilities.clamp_budget(max(current, bumped))

    @staticmethod
    def next_temperature(
        current: float | None, problem: OutputProblem | None
    ) -> float | None:
        """格式/空输出重试时降低采样温度：同样的 prompt 再掷一次需要更确定。"""
        if current is None or problem is None:
            return current
        if problem.kind in {PROBLEM_INVALID_JSON, PROBLEM_EMPTY_OUTPUT, PROBLEM_TRUNCATED_JSON}:
            return round(max(0.0, float(current) - 0.2), 2)
        return current

    def should_retry(self, problem: OutputProblem | None, attempt: int) -> bool:
        if problem is None or attempt >= self.max_attempts:
            return False
        if problem.kind == PROBLEM_PROVIDER_ERROR and not self.retry_transient_errors:
            return False
        return bool(problem.retryable)


@dataclass
class CallAttempt:
    """单次尝试的审计记录：Token、耗时、finish_reason 与失败原因。"""

    attempt: int
    max_tokens: int
    duration_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str = ""
    ok: bool = False
    error: str = ""
    problem: str = ""
    error_code: str = ""
    text_chars: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempt": self.attempt,
            "max_tokens": self.max_tokens,
            "duration_ms": self.duration_ms,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "finish_reason": self.finish_reason,
            "ok": self.ok,
            "error": self.error,
            "problem": self.problem,
            "error_code": self.error_code,
            "text_chars": self.text_chars,
        }


@dataclass
class CallOutcome:
    payload: dict[str, Any] | None
    text: str
    result: GenerateResult
    attempts: list[CallAttempt] = field(default_factory=list)
    truncated: bool = False


class JsonCallError(MediaflowError):
    """重试耗尽后的明确失败：带错误码、问题类型与全部尝试记录。"""

    status_code = 502

    def __init__(
        self,
        code: str,
        message: str,
        *,
        attempts: list[CallAttempt] | None = None,
        problem: OutputProblem | None = None,
        text: str = "",
    ):
        super().__init__(message, code=code)
        self.attempts = list(attempts or [])
        self.problem = problem
        self.text = text

    @property
    def retryable(self) -> bool:
        return bool(self.problem and self.problem.retryable)


AttemptHook = Callable[[CallAttempt, GenerateResult | None], None]


async def _call_with_retries(
    provider: AIProvider,
    request: GenerateRequest,
    *,
    capabilities: ModelCapabilities,
    policy: CallPolicy,
    json_mode: bool,
    on_attempt: AttemptHook | None = None,
) -> CallOutcome:
    policy = policy.normalized()
    budget = capabilities.clamp_budget(request.max_tokens)
    temperature = request.temperature
    attempts: list[CallAttempt] = []
    last_text = ""
    problem: OutputProblem | None = None
    for number in range(1, policy.max_attempts + 1):
        attempt_request = replace(
            request,
            max_tokens=budget,
            temperature=temperature,
            json_mode=json_mode and capabilities.supports_json_mode,
            disable_thinking=capabilities.should_disable_thinking(
                json_mode=json_mode, explicit=request.disable_thinking
            ),
        )
        started = time.perf_counter()
        result: GenerateResult | None = None
        try:
            result = await provider.generate(attempt_request)
        except Exception as exc:  # noqa: BLE001
            from mediaflow.tasks.context import TaskCancelledError

            if isinstance(exc, TaskCancelledError):
                raise
            message = str(getattr(exc, "message", "") or exc)
            retryable = isinstance(exc, ProviderTransientError) or not isinstance(
                exc, MediaflowError
            )
            problem = OutputProblem(
                PROBLEM_PROVIDER_ERROR, message, retryable=retryable
            )
            attempt = CallAttempt(
                attempt=number,
                max_tokens=budget,
                duration_ms=int((time.perf_counter() - started) * 1000),
                error=str(exc.__class__.__name__),
                problem=PROBLEM_PROVIDER_ERROR,
                error_code=_ERROR_CODE_BY_PROBLEM[PROBLEM_PROVIDER_ERROR],
            )
            attempts.append(attempt)
            if on_attempt is not None:
                on_attempt(attempt, None)
            if not policy.should_retry(problem, number):
                break
            budget = policy.next_budget(budget, capabilities, problem)
            continue

        duration_ms = int((time.perf_counter() - started) * 1000)
        scan, problem = classify_attempt(
            result=result,
            requested_max_tokens=budget,
            capabilities=capabilities,
            json_mode=json_mode,
        )
        attempt = CallAttempt(
            attempt=number,
            max_tokens=budget,
            duration_ms=duration_ms,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            finish_reason=str(result.finish_reason or ""),
            ok=problem is None,
            error="" if problem is None else problem.kind,
            problem="" if problem is None else problem.kind,
            error_code=""
            if problem is None
            else _ERROR_CODE_BY_PROBLEM.get(problem.kind, "model_call_failed"),
            text_chars=len(result.text or ""),
        )
        attempts.append(attempt)
        if on_attempt is not None:
            on_attempt(attempt, result)
        last_text = result.text or ""
        if problem is None:
            return CallOutcome(
                payload=scan.payload if scan is not None else None,
                text=last_text,
                result=result,
                attempts=attempts,
                truncated=False,
            )
        if not policy.should_retry(problem, number):
            break
        budget = policy.next_budget(budget, capabilities, problem)
        temperature = policy.next_temperature(temperature, problem)

    problem = problem or OutputProblem(PROBLEM_PROVIDER_ERROR, "未执行任何尝试")
    code = _ERROR_CODE_BY_PROBLEM.get(problem.kind, "model_call_failed")
    summary = "；".join(
        f"第{item.attempt}次 {item.max_tokens}tokens/耗时{item.duration_ms}ms/{item.problem or 'ok'}"
        for item in attempts
    )
    raise JsonCallError(
        code,
        f"{problem.label}：{problem.detail}（重试上限 {policy.max_attempts} 次；{summary}）",
        attempts=attempts,
        problem=problem,
        text=last_text,
    )


async def call_json(
    provider: AIProvider,
    request: GenerateRequest,
    *,
    capabilities: ModelCapabilities | None = None,
    policy: CallPolicy | None = None,
    on_attempt: AttemptHook | None = None,
) -> CallOutcome:
    """结构化 JSON 调用：有限重试 + 截断预算调整，失败抛 JsonCallError。"""
    return await _call_with_retries(
        provider,
        request,
        capabilities=capabilities or resolve_capabilities(provider),
        policy=policy or CallPolicy(),
        json_mode=True,
        on_attempt=on_attempt,
    )


async def call_text(
    provider: AIProvider,
    request: GenerateRequest,
    *,
    capabilities: ModelCapabilities | None = None,
    policy: CallPolicy | None = None,
    on_attempt: AttemptHook | None = None,
) -> CallOutcome:
    """纯文本调用：同样识别截断与空输出，但不做 JSON 解析。"""
    return await _call_with_retries(
        provider,
        request,
        capabilities=capabilities or resolve_capabilities(provider),
        policy=policy or CallPolicy(),
        json_mode=False,
        on_attempt=on_attempt,
    )
