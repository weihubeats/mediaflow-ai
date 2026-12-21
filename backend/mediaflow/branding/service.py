"""作者品牌服务：基于 SettingsService 的读写、校验、预览与幂等应用。

职责边界：
- 配置持久化完全复用 SettingsService（settings 表 JSON），不新建表、不碰风格系统；
- 注入正文是「生成后处理」，只在显式调用或 auto_apply 开关打开时执行；
- 幂等：开头/结尾只在正文未包含其内容时插入，重复应用不会叠加；
- 安全：所有模板经 validate_template / render_template 白名单渲染。
"""

from __future__ import annotations

import difflib
import re
from datetime import date
from typing import TYPE_CHECKING, Any

from mediaflow.branding.config import (
    ALLOWED_VARIABLES,
    ARTICLE_TYPES,
    AUTHOR_BRAND_DEFAULTS,
    ENDING_PRESETS,
    OPENING_PRESETS,
    PLATFORMS,
    SETTING_AUTHOR_BRAND,
    THEMES,
    clean_author_brand,
    resolve_author_brand,
)
from mediaflow.branding.template import (
    TemplateVariableError,
    collect_variables,
    render_template,
    validate_template,
)
from mediaflow.core.errors import ValidationError
from mediaflow.pipeline.article_types import (
    STYLE_FIELD_ENUMS,
    STYLE_FIELD_LABELS,
    STYLE_FIELDS,
)

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from mediaflow.services.settings_service import SettingsService

SETTING_THEMES = "custom_themes"


# 用于幂等检测的标记：忽略空白与首尾句读标点后按「块」精确比较。
_TRAILING_PUNCT = "。！？!?；;，,、：:."
_SIMILARITY_THRESHOLD = 0.6
_BRAND_LABELS = {"opening": "固定开头", "ending": "固定结尾", "signature": "作者签名"}
_HEADING_LINE_RE = re.compile(r"^#{1,6}\s+\S")


def _normalize_for_compare(text: str) -> str:
    collapsed = re.sub(r"\s+", "", text or "")
    return collapsed.strip(_TRAILING_PUNCT)


def _is_heading_block(block: str) -> bool:
    lines = [line.strip() for line in (block or "").strip().splitlines() if line.strip()]
    return len(lines) == 1 and bool(_HEADING_LINE_RE.match(lines[0]))


def _split_blocks(text: str) -> list[str]:
    """按空行切分 Markdown 块（代码围栏内空行不切）；纯字符串实现，避免依赖管线层。"""
    lines = (text or "").splitlines()
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    fence_char = ""

    def flush() -> None:
        if current:
            block = "\n".join(current).strip()
            if block:
                blocks.append(block)
            current.clear()

    for line in lines:
        stripped = line.strip()
        if in_fence:
            current.append(line)
            if (
                stripped.startswith(fence_char)
                and len(stripped) >= 3
                and set(stripped) == {fence_char}
            ):
                in_fence = False
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush()
            in_fence = True
            fence_char = stripped[0]
            current.append(line)
            continue
        if not stripped:
            flush()
        else:
            current.append(line)
    flush()
    return blocks


def _join_blocks(blocks: list[str]) -> str:
    return "\n\n".join(block for block in blocks if (block or "").strip())


def _leading_heading_count(blocks: list[str]) -> int:
    count = 0
    for block in blocks:
        if _is_heading_block(block):
            count += 1
        else:
            break
    return count


def _block_matches(block: str, expected: str) -> bool:
    norm_expected = _normalize_for_compare(expected)
    return bool(norm_expected) and _normalize_for_compare(block) == norm_expected


def _block_similar(block: str, expected: str) -> bool:
    """判断段落是否「表达相似但不完全相同」——只用于告警，绝不据此删除正文。"""
    norm_block = _normalize_for_compare(block)
    norm_expected = _normalize_for_compare(expected)
    if not norm_block or not norm_expected or norm_block == norm_expected:
        return False
    if min(len(norm_block), len(norm_expected)) < 6:
        return False
    # 段落过长（例如普通正文）不当作开头/结尾的改写，避免误报
    if len(norm_block) > len(norm_expected) * 3 + 40:
        return False
    loose_block = re.sub(r"[\s，,。.!！？?；;：:、…—\-]", "", block or "")
    loose_expected = re.sub(r"[\s，,。.!！？?；;：:、…—\-]", "", expected or "")
    if loose_expected and loose_expected in loose_block:
        return True
    ratio = difflib.SequenceMatcher(None, norm_block, norm_expected).ratio()
    return ratio >= _SIMILARITY_THRESHOLD


def render_brand_segments(
    config: dict,
    *,
    article_title: str = "",
    article_category: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    """按配置渲染固定开头/结尾/签名（只渲染已开启且模板合法的字段）。

    返回：
    {
      "segments": {"opening": str, "ending": str, "signature": str},
      "enabled": {"opening": bool, "ending": bool, "signature": bool},
      "warnings": [...], "template_errors": {...}
    }
    """
    config = config if isinstance(config, dict) else {}
    values = {
        "author_name": str(config.get("author_name") or "").strip(),
        "author_bio": str(config.get("author_bio") or "").strip(),
        "author_signature": str(config.get("author_signature") or "").strip(),
        "article_title": str(article_title or "").strip(),
        "article_category": str(article_category or "").strip(),
        "current_date": (today or date.today()).isoformat(),
    }
    enabled = {
        "opening": bool(config.get("opening_enabled")),
        "ending": bool(config.get("ending_enabled")),
        "signature": bool(config.get("signature_enabled")),
    }
    fields = {
        "opening": "opening_template",
        "ending": "ending_template",
        "signature": "signature_template",
    }
    segments = {"opening": "", "ending": "", "signature": ""}
    warnings: list[str] = []
    template_errors: dict[str, list[str]] = {}

    for name, field in fields.items():
        if not enabled[name]:
            continue
        template = str(config.get(field) or "")
        if not template.strip():
            warnings.append(f"{field} 为空，未插入{_BRAND_LABELS[name]}")
            continue
        errors = validate_template(template)
        if errors:
            template_errors[name] = errors
            warnings.append(f"{field} 已跳过：模板配置错误（{errors[0]}）")
            continue
        # 作者身份变量缺失时跳过，避免渲染出「大家好，我是 。」这类残缺句子
        missing_identity = any(
            var in ("author_name", "author_bio", "author_signature") and not values.get(var)
            for var in collect_variables(template)
        )
        if missing_identity:
            warnings.append(f"{field} 已跳过：模板引用的作者身份信息为空")
            continue
        try:
            rendered = render_template(template, values, today=today).strip()
        except TemplateVariableError as exc:
            template_errors[name] = [str(exc)]
            warnings.append(f"{field} 已跳过：模板配置错误（{exc}）")
            continue
        if not rendered:
            warnings.append(f"{field} 渲染结果为空，未插入")
            continue
        segments[name] = rendered

    return {
        "segments": segments,
        "enabled": enabled,
        "warnings": warnings,
        "template_errors": template_errors,
        "values": values,
    }


def apply_brand_to_content_detailed(
    content: str,
    config: dict,
    *,
    article_title: str = "",
    article_category: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    """确定性应用作者品牌：段落级精确匹配 + 幂等 + 相似重复告警（不删正文）。

    规则：
    - 只按 *_enabled 开关决定是否插入（关闭绝不插入；faithful 由调用方跳过）；
    - 固定开头必须位于正文最前、所有章节标题之前；结尾在末尾、签名在全文最后；
    - 已存在完全相同的段落不重复插入；只在正文中间出现相同文字不视作已应用；
    - 语义相似的段落保留原文并给出重复告警，由用户决定是否删除。
    """
    original = content or ""
    rendered = render_brand_segments(
        config,
        article_title=article_title,
        article_category=article_category,
        today=today,
    )
    segments = rendered["segments"]
    enabled = rendered["enabled"]
    warnings: list[str] = list(rendered["warnings"])
    template_errors = rendered["template_errors"]

    blocks = _split_blocks(original)
    applied = {"opening": False, "ending": False, "signature": False}
    present = {"opening": False, "ending": False, "signature": False}
    duplicates: list[str] = []

    opening = segments["opening"]
    ending = segments["ending"]
    signature = segments["signature"]

    # 1) 固定开头：必须位于正文最前、所有章节标题之前（不允许插在标题之后）
    if enabled["opening"] and opening:
        heading_count = _leading_heading_count(blocks)
        exact_indices = [i for i, block in enumerate(blocks) if _block_matches(block, opening)]
        if exact_indices and 0 in exact_indices:
            present["opening"] = True
            if len(exact_indices) > 1:
                message = "固定开头在正文中出现多次，请确认是否重复"
                warnings.append(message)
                duplicates.append(message)
        else:
            if exact_indices == [heading_count] and heading_count > 0:
                # 历史正文把自动插入的开头放在首个标题块之后：移动到所有标题之前
                message = "固定开头不在正文最前，已移动到所有章节标题之前"
                warnings.append(message)
                duplicates.append(message)
                blocks.pop(heading_count)
            elif exact_indices:
                message = "固定开头文本出现在正文中间，未视作已应用；已在正文最前插入固定开头"
                warnings.append(message)
                duplicates.append(message)
            elif blocks and _block_similar(
                blocks[heading_count if heading_count < len(blocks) else 0], opening
            ):
                message = "检测到与固定开头相似的段落，已保留原段落并在正文最前插入固定开头，请确认是否重复"
                warnings.append(message)
                duplicates.append(message)
            blocks.insert(0, opening)
            applied["opening"] = True
            present["opening"] = True

    # 2) 作者签名：只保留在全文最后且恰好一处
    signature_tail = False
    if enabled["signature"] and signature:
        exact_indices = [i for i, block in enumerate(blocks) if _block_matches(block, signature)]
        tail_ok = bool(exact_indices) and exact_indices == [len(blocks) - 1]
        if tail_ok:
            present["signature"] = True
            signature_tail = True
        else:
            if exact_indices:
                message = "作者签名不在全文末尾或出现多次，已统一调整到全文最后"
                warnings.append(message)
                duplicates.append(message)
                blocks = [block for i, block in enumerate(blocks) if i not in exact_indices]
            elif blocks and _block_similar(blocks[-1], signature):
                message = "检测到与作者签名相似的段落，已保留原段落并在全文最后追加签名，请确认是否重复"
                warnings.append(message)
                duplicates.append(message)
            blocks.append(signature)
            applied["signature"] = True
            present["signature"] = True
            signature_tail = True

    # 3) 固定结尾：应位于正文末尾（有签名时位于签名之前）
    if enabled["ending"] and ending:
        target = len(blocks) - 1 - (1 if signature_tail else 0)
        exact_indices = [i for i, block in enumerate(blocks) if _block_matches(block, ending)]
        if target >= 0 and target in exact_indices:
            present["ending"] = True
            if len(exact_indices) > 1:
                message = "固定结尾在正文中出现多次，请确认是否重复"
                warnings.append(message)
                duplicates.append(message)
        else:
            if exact_indices:
                message = "固定结尾文本出现在正文其他位置，未视作已应用；已在结尾位置插入固定结尾"
                warnings.append(message)
                duplicates.append(message)
            elif target >= 0 and _block_similar(blocks[target], ending):
                message = "检测到与固定结尾相似的段落，已保留原段落并插入固定结尾，请确认是否重复"
                warnings.append(message)
                duplicates.append(message)
            insert_at = len(blocks) - (1 if signature_tail else 0)
            blocks.insert(insert_at, ending)
            applied["ending"] = True
            present["ending"] = True

    result = _join_blocks(blocks)
    return {
        "content": result,
        "changed": result != original,
        "warnings": warnings,
        "duplicate_warnings": duplicates,
        "applied": applied,
        "present": present,
        "enabled": enabled,
        "segments": segments,
        "template_errors": template_errors,
    }


def detach_brand_segments(
    content: str,
    config: dict,
    *,
    article_title: str = "",
    article_category: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    """从已应用品牌的正文中剥离固定开头/结尾/签名块（用于去 AI 味保护与最终重排）。"""
    rendered = render_brand_segments(
        config,
        article_title=article_title,
        article_category=article_category,
        today=today,
    )
    segments = rendered["segments"]
    if not any(segments.values()):
        return {
            "content": content or "",
            "removed": {"opening": False, "ending": False, "signature": False},
            "warnings": list(rendered["warnings"]),
            "segments": segments,
            "enabled": rendered["enabled"],
        }
    blocks = _split_blocks(content or "")
    removed = {"opening": False, "ending": False, "signature": False}

    opening = segments["opening"]
    if rendered["enabled"]["opening"] and opening:
        if blocks and _block_matches(blocks[0], opening):
            blocks.pop(0)
            removed["opening"] = True
        else:
            # 兼容历史正文：固定开头曾插在首个标题块之后
            heading_count = _leading_heading_count(blocks)
            if heading_count < len(blocks) and _block_matches(blocks[heading_count], opening):
                blocks.pop(heading_count)
                removed["opening"] = True
    signature = segments["signature"]
    if rendered["enabled"]["signature"] and signature and blocks and _block_matches(blocks[-1], signature):
        blocks.pop()
        removed["signature"] = True
    ending = segments["ending"]
    if rendered["enabled"]["ending"] and ending and blocks and _block_matches(blocks[-1], ending):
        blocks.pop()
        removed["ending"] = True

    return {
        "content": _join_blocks(blocks),
        "removed": removed,
        "warnings": list(rendered["warnings"]),
        "segments": segments,
        "enabled": rendered["enabled"],
    }


def validate_brand_application(
    content: str,
    config: dict,
    *,
    article_title: str = "",
    article_category: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    """最终校验：开头位置、结尾位置、签名唯一性、重复自我介绍、模板错误。"""
    rendered = render_brand_segments(
        config,
        article_title=article_title,
        article_category=article_category,
        today=today,
    )
    segments = rendered["segments"]
    enabled = rendered["enabled"]
    template_errors = rendered["template_errors"]
    warnings = list(rendered["warnings"])
    issues: list[str] = []
    checks: dict[str, Any] = {}
    blocks = _split_blocks(content or "")

    def _enabled_error(name: str) -> bool:
        if name in template_errors:
            return True
        if enabled[name] and not segments[name]:
            issues.append(f"{_BRAND_LABELS[name]}未渲染（模板为空或引用的作者信息为空）")
            return True
        return False

    # 开头
    if enabled["opening"]:
        if _enabled_error("opening"):
            checks["opening"] = {"enabled": True, "passed": False, "found_count": 0}
        else:
            expected = segments["opening"]
            indices = [i for i, b in enumerate(blocks) if _block_matches(b, expected)]
            # 固定开头必须在正文最前（所有章节标题之前）
            passed = bool(blocks) and _block_matches(blocks[0], expected)
            checks["opening"] = {
                "enabled": True,
                "passed": passed,
                "found_count": len(indices),
                "at_top": passed,
                "expected": expected,
            }
            if not passed:
                issues.append("固定开头未生效：正文未以预期开头开始（必须位于所有章节标题之前）")
            elif len(indices) > 1:
                issues.append(f"固定开头在正文中出现 {len(indices)} 次（应只出现一次）")
    else:
        checks["opening"] = {"enabled": False, "passed": True, "found_count": 0}

    # 签名
    signature_expected = ""
    if enabled["signature"]:
        if _enabled_error("signature"):
            checks["signature"] = {"enabled": True, "passed": False, "found_count": 0}
        else:
            signature_expected = segments["signature"]
            norm_sig = _normalize_for_compare(signature_expected)
            total_count = (_normalize_for_compare(content or "")).count(norm_sig) if norm_sig else 0
            tail_ok = bool(blocks) and _block_matches(blocks[-1], signature_expected)
            passed = total_count == 1 and tail_ok
            checks["signature"] = {
                "enabled": True,
                "passed": passed,
                "found_count": total_count,
                "at_end": tail_ok,
                "expected": signature_expected,
            }
            if total_count != 1:
                issues.append(f"作者签名出现 {total_count} 次（应恰好 1 次）")
            elif not tail_ok:
                issues.append("作者签名未位于全文最后")
    else:
        checks["signature"] = {"enabled": False, "passed": True, "found_count": 0}

    # 结尾
    if enabled["ending"]:
        if _enabled_error("ending"):
            checks["ending"] = {"enabled": True, "passed": False, "found_count": 0}
        else:
            expected = segments["ending"]
            sig_last = bool(
                signature_expected and blocks and _block_matches(blocks[-1], signature_expected)
            )
            target = len(blocks) - 1 - (1 if sig_last else 0)
            indices = [i for i, b in enumerate(blocks) if _block_matches(b, expected)]
            passed = target >= 0 and target in indices
            checks["ending"] = {
                "enabled": True,
                "passed": passed,
                "found_count": len(indices),
                "expected": expected,
            }
            if not passed:
                issues.append("固定结尾未生效：正文未以预期结尾结束")
            elif len(indices) > 1:
                issues.append(f"固定结尾在正文中出现 {len(indices)} 次（应只出现一次）")
    else:
        checks["ending"] = {"enabled": False, "passed": True, "found_count": 0}

    # 重复自我介绍：排除合法的固定开头块后再扫描；没有合法开头时要求至少出现两次才叫「重复」
    check_blocks = list(blocks)
    legal_opening_removed = False
    if enabled["opening"] and segments["opening"] and check_blocks:
        if _block_matches(check_blocks[0], segments["opening"]):
            check_blocks.pop(0)
            legal_opening_removed = True
    # 合法的固定结尾与签名不算「重复自我介绍」（如结尾模板里的「我是某某」）
    if (
        enabled["signature"]
        and segments["signature"]
        and check_blocks
        and _block_matches(check_blocks[-1], segments["signature"])
    ):
        check_blocks.pop()
    if (
        enabled["ending"]
        and segments["ending"]
        and check_blocks
        and _block_matches(check_blocks[-1], segments["ending"])
    ):
        check_blocks.pop()
    remaining = _join_blocks(check_blocks)
    author_name = str(config.get("author_name") or "").strip() if isinstance(config, dict) else ""
    greeting_markers = ["大家好，我是", "大家好,我是", "我是本文作者"]
    intro_hits: list[str] = []
    if legal_opening_removed:
        candidates = list(greeting_markers)
        if author_name:
            candidates.extend([f"我是{author_name}", f"我是 {author_name}"])
        intro_hits = [marker for marker in candidates if marker in remaining]
    else:
        total_greetings = sum(remaining.count(marker) for marker in greeting_markers)
        if total_greetings >= 2:
            intro_hits = [marker for marker in greeting_markers if marker in remaining][:3]
    if intro_hits:
        issues.append("检测到正文中重复自我介绍：" + "、".join(intro_hits))
    checks["repeated_self_intro"] = {"passed": not intro_hits, "hits": intro_hits}

    if template_errors:
        for name, errors in template_errors.items():
            field = {"opening": "opening_template", "ending": "ending_template", "signature": "signature_template"}[name]
            issues.append(f"{field} 模板配置错误：{errors[0]}")

    applicable = bool(enabled["opening"] or enabled["ending"] or enabled["signature"])
    return {
        "applicable": applicable,
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "checks": checks,
        "enabled": enabled,
    }


async def load_effective_brand(
    settings_service: SettingsService,
    *,
    platform: str | None = None,
    article_type: str | None = None,
    article_id: str | None = None,
) -> dict:
    """读取并解析当前有效的作者品牌配置（单篇 > 类型 > 平台 > 全局）。"""
    stored = await settings_service.get(SETTING_AUTHOR_BRAND)
    merged = dict(AUTHOR_BRAND_DEFAULTS)
    merged.update(clean_author_brand(stored))
    effective = resolve_author_brand(
        merged, platform=platform, article_type=article_type, article_id=article_id
    )
    effective.pop("_meta", None)
    return effective


class AuthorBrandingService:
    def __init__(self, settings_service: SettingsService):
        self._settings = settings_service

    # ---- 配置读写 ----

    async def _theme_keys(self) -> list[str]:
        """内置主题 + 自定义主题 key（自定义主题可被作者品牌/作用域引用）。"""
        stored = await self._settings.get(SETTING_THEMES)
        keys = list(THEMES)
        raw = stored.get("themes") if isinstance(stored, dict) else []
        for item in raw if isinstance(raw, list) else []:
            if isinstance(item, dict):
                key = str(item.get("key") or "").strip()
                if key and key not in keys:
                    keys.append(key)
        return keys

    @staticmethod
    def _validate_theme_refs(config: dict, available: list[str]) -> None:
        allowed = set(available)
        problems: list[str] = []
        theme = config.get("default_theme")
        if isinstance(theme, str) and theme.strip() and theme.strip() not in allowed:
            problems.append(f"default_theme={theme}")
        for bucket in ("platform_overrides", "article_type_overrides", "article_overrides"):
            for name, patch in (config.get(bucket) or {}).items():
                if not isinstance(patch, dict):
                    continue
                value = patch.get("default_theme")
                if isinstance(value, str) and value.strip() and value.strip() not in allowed:
                    problems.append(f"{bucket}.{name}.default_theme={value}")
        if problems:
            raise ValidationError(
                "作者品牌引用了未知排版主题：" + "，".join(problems)
                + f"（可选 {'/'.join(available)}）"
            )

    async def get_config(self) -> dict:
        stored = await self._settings.get(SETTING_AUTHOR_BRAND)
        merged = dict(AUTHOR_BRAND_DEFAULTS)
        merged.update(clean_author_brand(stored))
        return self._with_meta(merged, await self._theme_keys())

    async def update_config(self, patch: dict) -> dict:
        if not isinstance(patch, dict):
            raise ValidationError("作者品牌配置必须是对象")
        clean = clean_author_brand(patch)
        # 校验所有会被渲染的模板：顶层 + 分层覆盖里的模板
        self.validate_config_templates(clean)
        available = await self._theme_keys()
        self._validate_theme_refs(clean, available)
        updated = await self._settings.update(SETTING_AUTHOR_BRAND, clean)
        merged = dict(AUTHOR_BRAND_DEFAULTS)
        merged.update(clean_author_brand(updated))
        return self._with_meta(merged, available)

    @staticmethod
    def _with_meta(config: dict, theme_keys: list[str] | None = None) -> dict:
        """附加只读元数据，供前端渲染下拉框与变量提示。"""
        return {
            **config,
            "_meta": {
                "variables": list(ALLOWED_VARIABLES),
                "platforms": list(PLATFORMS),
                "article_types": list(ARTICLE_TYPES),
                "style_fields": [
                    {
                        "key": key,
                        "label": STYLE_FIELD_LABELS.get(key, key),
                        "options": list(STYLE_FIELD_ENUMS.get(key, ())),
                    }
                    for key in STYLE_FIELDS
                ],
                "themes": list(theme_keys or THEMES),
                "opening_presets": list(OPENING_PRESETS),
                "ending_presets": list(ENDING_PRESETS),
            },
        }

    # ---- 校验与预览 ----

    @staticmethod
    def validate_config_templates(config: dict) -> None:
        """对配置里所有模板做安全校验；发现非法变量抛 ValidationError。"""
        template_fields = ("opening_template", "ending_template", "signature_template")
        problems: list[str] = []

        def _check(label: str, template: str) -> None:
            for err in validate_template(template):
                problems.append(f"{label}：{err}")

        for field in template_fields:
            _check(field, config.get(field) or "")
        for bucket in ("platform_overrides", "article_type_overrides", "article_overrides"):
            for name, patch in (config.get(bucket) or {}).items():
                if not isinstance(patch, dict):
                    continue
                for field in template_fields:
                    if field in patch:
                        _check(f"{bucket}.{name}.{field}", patch[field] or "")

        if problems:
            raise ValidationError("作者品牌模板配置错误：" + "；".join(problems))

    @staticmethod
    def validate_single_template(template: str) -> dict:
        """校验单个模板并回显其变量，供配置页实时提示（不抛异常）。"""
        errors = validate_template(template)
        return {"valid": not errors, "errors": errors, "variables": collect_variables(template)}

    async def preview(
        self,
        template: str,
        *,
        article_title: str = "示例文章标题",
        article_category: str = "技术",
        today: date | None = None,
    ) -> dict:
        """用示例上下文渲染模板；非法变量返回错误而不返回占位符。"""
        errors = validate_template(template)
        if errors:
            return {"valid": False, "errors": errors, "text": ""}
        config = await self.get_config()
        values = {
            "author_name": config.get("author_name", "") or "作者名称",
            "author_bio": config.get("author_bio", "") or "作者简介",
            "author_signature": config.get("author_signature", "") or "作者签名",
            "article_title": article_title,
            "article_category": article_category,
            "current_date": (today or date.today()).isoformat(),
        }
        try:
            text = render_template(template, values, today=today)
        except TemplateVariableError as exc:  # 理论已被 validate 拦截，防御性兜底
            return {"valid": False, "errors": [str(exc)], "text": ""}
        return {"valid": True, "errors": [], "text": text}

    # ---- 应用到正文 ----

    @staticmethod
    def _context_values(
        config: dict,
        *,
        article_title: str,
        article_category: str,
        today: date | None = None,
    ) -> dict:
        return {
            "author_name": config.get("author_name", "") or "",
            "author_bio": config.get("author_bio", "") or "",
            "author_signature": config.get("author_signature", "") or "",
            "article_title": article_title or "",
            "article_category": article_category or "",
            "current_date": (today or date.today()).isoformat(),
        }

    def apply_to_content(
        self,
        content: str,
        config: dict,
        *,
        article_title: str = "",
        article_category: str = "",
        today: date | None = None,
    ) -> tuple[str, list[str]]:
        """把有效配置中的开头/结尾/签名幂等应用到正文（段落级精确匹配）。

        返回 (新正文, 告警/跳过原因列表)。
        """
        result = apply_brand_to_content_detailed(
            content,
            config,
            article_title=article_title,
            article_category=article_category,
            today=today,
        )
        return result["content"], list(result["warnings"])

    async def apply_to_article(
        self,
        content: str,
        *,
        article_title: str = "",
        article_category: str = "",
        platform: str | None = None,
        article_type: str | None = None,
        article_id: str | None = None,
        overrides: dict | None = None,
        today: date | None = None,
    ) -> dict:
        """按「单篇 > 类型 > 平台 > 全局」解析配置后应用到正文，返回应用结果。

        本方法只计算文本，不写库：调用方决定是否把结果保存为文章/版本。
        """
        stored = await self._settings.get(SETTING_AUTHOR_BRAND)
        config = dict(AUTHOR_BRAND_DEFAULTS)
        config.update(clean_author_brand(stored))
        effective = resolve_author_brand(
            config, platform=platform, article_type=article_type, article_id=article_id
        )
        if overrides:
            clean_overrides = clean_author_brand(overrides)
            for key, value in clean_overrides.items():
                if key in effective and key not in (
                    "platform_overrides",
                    "article_type_overrides",
                    "article_overrides",
                ):
                    effective[key] = value
        detailed = apply_brand_to_content_detailed(
            content,
            effective,
            article_title=article_title,
            article_category=article_category,
            today=today,
        )
        validation = validate_brand_application(
            detailed["content"],
            effective,
            article_title=article_title,
            article_category=article_category,
            today=today,
        )
        return {
            "content": detailed["content"],
            "changed": detailed["changed"],
            "warnings": detailed["warnings"],
            "applied": detailed["applied"],
            "present": detailed["present"],
            "validation": validation,
            "effective": {
                key: value
                for key, value in effective.items()
                if not key.startswith("_")
            },
        }
