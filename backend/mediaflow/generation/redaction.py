"""模型调用与 Prompt 变量的敏感信息脱敏。"""

from __future__ import annotations

import re
from typing import Any

_SENSITIVE_KEYS = {
    "api_key",
    "apikey",
    "authorization",
    "x-api-key",
    "token",
    "bearer_token",
    "secret",
    "app_secret",
    "consumer_key",
    "consumer_secret",
    "access_token",
    "access_token_secret",
    "application_password",
    "password",
}
_PATTERNS = (
    (re.compile(r"(?i)(api[_-]?key|access[_-]?token|secret|authorization)\s*[:=]\s*[^\s,;\"']+"), r"\1: ***"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "sk-***"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}\b"), "Bearer ***"),
)


def extract_secrets(value: Any, *, depth: int = 0) -> list[str]:
    """从配置快照里递归收集明显密钥，用于精确替换（避免误伤普通文本）。"""
    if depth > 6:
        return []
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in _SENSITIVE_KEYS and isinstance(item, str) and len(item) >= 6:
                found.append(item)
            else:
                found.extend(extract_secrets(item, depth=depth + 1))
    elif isinstance(value, list):
        for item in value:
            found.extend(extract_secrets(item, depth=depth + 1))
    return list(dict.fromkeys(found))


def redact_text(text: str, secrets: list[str] | None = None) -> str:
    out = str(text or "")
    for secret in secrets or []:
        if secret:
            out = out.replace(secret, "***")
    for pattern, replacement in _PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def redact_value(value: Any, secrets: list[str] | None = None) -> Any:
    if isinstance(value, dict):
        return {
            key: (
                "***"
                if str(key).lower() in _SENSITIVE_KEYS
                else redact_value(item, secrets)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_value(item, secrets) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item, secrets) for item in value]
    if isinstance(value, str):
        return redact_text(value, secrets)
    return value
