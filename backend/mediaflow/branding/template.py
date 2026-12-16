"""作者品牌模板的安全替换引擎。

安全红线（对齐需求）：
- 只做白名单字符串替换，绝不使用 jinja2.Template / eval / exec，不执行任意代码；
- 任何 `{{ ... }}` 里的内容必须是白名单标识符，否则视为配置错误；
- Jinja 语句/注释块 `{% ... %}` / `{# ... #}`、未闭合的 `{{` / `}}` 一律判为配置错误；
- 未知变量不写进文章：校验阶段报错、渲染阶段抛异常，绝不把占位符原样落到正文。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date

from mediaflow.branding.config import ALLOWED_VARIABLES

# 宽松抓取所有 {{ ... }}（含非法内容），再逐一严格判定；DOTALL 支持跨行。
_TOKEN_RE = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
# 合法变量名：标识符，且必须在白名单里
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Jinja 语句 / 注释块：一律拒绝
_JINJA_RE = re.compile(r"\{%.*?%\}|\{#.*?#\}", re.DOTALL)
_ALLOWED = frozenset(ALLOWED_VARIABLES)


class TemplateVariableError(ValueError):
    """模板变量非法（未知变量 / Jinja 表达式 / 未闭合符号）。"""

    def __init__(self, message: str, *, variables: list[str] | None = None):
        super().__init__(message)
        self.variables = variables or []


def _describe(raw: str) -> str:
    shown = raw.strip()
    return shown if len(shown) <= 60 else shown[:57] + "..."


def validate_template(template: str) -> list[str]:
    """返回模板中的配置错误列表；空列表表示安全可渲染。"""
    if not isinstance(template, str):
        return ["模板必须是文本"]
    errors: list[str] = []

    if _JINJA_RE.search(template):
        errors.append("模板不允许 Jinja 语句或注释（{% ... %} / {# ... #}）")

    bad: list[str] = []
    for match in _TOKEN_RE.finditer(template):
        name = (match.group(1) or "").strip()
        if not _IDENT_RE.match(name) or name not in _ALLOWED:
            bad.append(_describe(match.group(1) or ""))
    if bad:
        unique = list(dict.fromkeys(bad))
        errors.append(
            "未知或非法模板变量：" + "、".join(f"{{{{{v}}}}}" for v in unique)
            + "；允许的变量：" + "、".join(f"{{{{{v}}}}}" for v in ALLOWED_VARIABLES)
        )

    # 移除所有成对的 {{...}} 后，仍有落单的 {{ 或 }} 视为未闭合
    leftover = _TOKEN_RE.sub("", template)
    if "{{" in leftover or "}}" in leftover:
        errors.append("模板存在未闭合的 {{ 或 }}")
    return errors


def render_template(
    template: str,
    values: dict[str, object] | None = None,
    *,
    today: date | None = None,
) -> str:
    """安全渲染：仅替换白名单变量；遇到非法变量抛 TemplateVariableError。

    - values 缺失的变量替换为空字符串（不产生 undefined / None / 原始占位符）；
    - current_date 默认取当天 YYYY-MM-DD，可被 values 覆盖（便于测试注入）。
    """
    if not isinstance(template, str):
        raise TemplateVariableError("模板必须是文本")
    errors = validate_template(template)
    if errors:
        raise TemplateVariableError("；".join(errors))

    values = dict(values or {})
    if "current_date" not in values:
        values["current_date"] = (today or date.today()).isoformat()

    def _replace(match: re.Match[str]) -> str:
        name = (match.group(1) or "").strip()
        value = values.get(name, "")
        return "" if value is None else str(value)

    return _TOKEN_RE.sub(_replace, template)


def collect_variables(template: str) -> list[str]:
    """提取模板中出现的合法变量名（去重、保持出现顺序），用于前端提示回显。"""
    if not isinstance(template, str):
        return []
    found: list[str] = []
    for match in _TOKEN_RE.finditer(template):
        name = (match.group(1) or "").strip()
        if name in _ALLOWED and name not in found:
            found.append(name)
    return found


def make_renderer(values: dict[str, object], *, today: date | None = None) -> Callable[[str], str]:
    """返回一个绑定上下文的渲染器，供 service 复用。"""
    def _render(template: str) -> str:
        return render_template(template, values, today=today)
    return _render
