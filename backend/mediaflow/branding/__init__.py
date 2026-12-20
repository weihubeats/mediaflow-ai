"""作者品牌（Author Branding）模块。

与风格系统（style/）职责分离：这里只管「作者身份 + 固定开头/结尾/签名 + 排版主题」的
配置与安全模板渲染，不碰 StyleRule / StyleProfile / 风格进化。

- config.py：配置默认值、示例模板、允许的字段与优先级解析；
- template.py：白名单变量的安全替换（无 Jinja、无代码执行）；
- service.py：基于 SettingsService 的读写、校验、预览与幂等应用；
- writing_context.py：把作者身份 / 表达个性 / 文章习惯 / 品牌组装成写作上下文（模式感知）。
"""

from mediaflow.branding.config import (
    ALLOWED_VARIABLES,
    ARTICLE_TYPES,
    AUTHOR_BRAND_DEFAULTS,
    ENDING_PRESETS,
    OPENING_PRESETS,
    PLATFORMS,
    SETTING_AUTHOR_BRAND,
    THEMES,
    resolve_author_brand,
)
from mediaflow.branding.service import (
    AuthorBrandingService,
    load_effective_brand,
)
from mediaflow.branding.style_inheritance import load_effective_style, resolve_effective_style
from mediaflow.branding.template import TemplateVariableError, render_template, validate_template
from mediaflow.branding.writing_context import (
    WritingContext,
    build_writing_context,
)

__all__ = [
    "ALLOWED_VARIABLES",
    "ARTICLE_TYPES",
    "AUTHOR_BRAND_DEFAULTS",
    "AuthorBrandingService",
    "ENDING_PRESETS",
    "OPENING_PRESETS",
    "PLATFORMS",
    "SETTING_AUTHOR_BRAND",
    "THEMES",
    "TemplateVariableError",
    "WritingContext",
    "build_writing_context",
    "load_effective_brand",
    "load_effective_style",
    "render_template",
    "resolve_author_brand",
    "resolve_effective_style",
    "validate_template",
]
