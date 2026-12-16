"""作者品牌服务：基于 SettingsService 的读写、校验、预览与幂等应用。

职责边界：
- 配置持久化完全复用 SettingsService（settings 表 JSON），不新建表、不碰风格系统；
- 注入正文是「生成后处理」，只在显式调用或 auto_apply 开关打开时执行；
- 幂等：开头/结尾只在正文未包含其内容时插入，重复应用不会叠加；
- 安全：所有模板经 validate_template / render_template 白名单渲染。
"""

from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING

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

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from mediaflow.services.settings_service import SettingsService


# 用于幂等检测的标记：正文里若已含渲染后的片段（忽略首尾空白），则不再插入。
def _normalize_for_compare(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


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

    async def get_config(self) -> dict:
        stored = await self._settings.get(SETTING_AUTHOR_BRAND)
        merged = dict(AUTHOR_BRAND_DEFAULTS)
        merged.update(clean_author_brand(stored))
        return self._with_meta(merged)

    async def update_config(self, patch: dict) -> dict:
        if not isinstance(patch, dict):
            raise ValidationError("作者品牌配置必须是对象")
        clean = clean_author_brand(patch)
        # 校验所有会被渲染的模板：顶层 + 分层覆盖里的模板
        self.validate_config_templates(clean)
        updated = await self._settings.update(SETTING_AUTHOR_BRAND, clean)
        merged = dict(AUTHOR_BRAND_DEFAULTS)
        merged.update(clean_author_brand(updated))
        return self._with_meta(merged)

    @staticmethod
    def _with_meta(config: dict) -> dict:
        """附加只读元数据，供前端渲染下拉框与变量提示。"""
        return {
            **config,
            "_meta": {
                "variables": list(ALLOWED_VARIABLES),
                "platforms": list(PLATFORMS),
                "article_types": list(ARTICLE_TYPES),
                "themes": list(THEMES),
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
        """把有效配置中的开头/结尾/签名幂等应用到正文。

        返回 (新正文, 跳过原因列表)。规则：
        - 开关关闭或渲染结果为空 -> 不插入；
        - 正文已包含相同片段（忽略空白）-> 不重复插入；
        - 模板非法 -> 跳过并记录原因，绝不把占位符写进正文。
        """
        content = content or ""
        warnings: list[str] = []
        values = self._context_values(
            config,
            article_title=article_title,
            article_category=article_category,
            today=today,
        )

        def _render(field: str) -> str:
            template = config.get(field) or ""
            if not template.strip():
                return ""
            errors = validate_template(template)
            if errors:
                warnings.append(f"{field} 已跳过：模板配置错误（{errors[0]}）")
                return ""
            return render_template(template, values, today=today).strip()

        opening = _render("opening_template") if config.get("opening_enabled") else ""
        ending = _render("ending_template") if config.get("ending_enabled") else ""
        signature = _render("signature_template") if config.get("signature_enabled") else ""

        result = content

        if opening and config.get("opening_enabled"):
            if _normalize_for_compare(opening) not in _normalize_for_compare(result):
                result = opening + "\n\n" + result

        if ending and config.get("ending_enabled"):
            if _normalize_for_compare(ending) not in _normalize_for_compare(result):
                result = result.rstrip() + "\n\n" + ending

        if signature and config.get("signature_enabled"):
            if _normalize_for_compare(signature) not in _normalize_for_compare(result):
                result = result.rstrip() + "\n\n" + signature

        return result, warnings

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
        applied, warnings = self.apply_to_content(
            content,
            effective,
            article_title=article_title,
            article_category=article_category,
            today=today,
        )
        return {
            "content": applied,
            "changed": applied != (content or ""),
            "warnings": warnings,
            "effective": {
                key: value
                for key, value in effective.items()
                if not key.startswith("_")
            },
        }
