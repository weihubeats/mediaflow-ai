"""作者品牌配置：默认值、示例模板与优先级解析。

设计要点（对齐需求）：
- 独立 settings JSON（key=author_brand），不新建数据库表，不复用 StyleRule/StyleProfile；
- 老用户升级后默认「全部关闭」，绝不自动给旧文章插入开头/结尾；
- 配置优先级：单篇覆盖 > 文章类型配置 > 平台配置 > 全局作者品牌配置。
"""

from __future__ import annotations

from copy import deepcopy

SETTING_AUTHOR_BRAND = "author_brand"

# 模板允许的「全部」变量。白名单之外的一切 {{...}} 视为配置错误。
ALLOWED_VARIABLES: tuple[str, ...] = (
    "author_name",
    "author_bio",
    "author_signature",
    "article_title",
    "article_category",
    "current_date",
)

PLATFORMS: tuple[str, ...] = ("wechat", "x", "wordpress", "local_markdown", "generic")
ARTICLE_TYPES: tuple[str, ...] = (
    "project_intro", "github_deep_dive", "technical_explainer",
    "product_comparison", "industry_trend", "personal_opinion",
    # 兼容历史取值；解析层会映射到六种叙述类型
    "technical", "tutorial", "opinion", "story", "news",
)
THEMES: tuple[str, ...] = ("default", "clean", "serif", "magazine", "minimal")

# 可编辑的示例模板（初始默认值；用户可完全改写）
OPENING_PRESETS: tuple[dict[str, str], ...] = (
    {"key": "a", "label": "开头 A", "template": "大家好，我是 {{author_name}}。"},
    {
        "key": "b",
        "label": "开头 B",
        "template": "你好，我是 {{author_name}}，这里主要分享技术、开源项目和 AI 领域的观察。",
    },
    {
        "key": "c",
        "label": "开头 C",
        "template": "最近在关注 {{article_category}}，今天想和大家聊聊 {{article_title}}。",
    },
)
ENDING_PRESETS: tuple[dict[str, str], ...] = (
    {
        "key": "a",
        "label": "结尾 A",
        "template": "我是 {{author_name}}，持续分享技术实践与开源项目观察，我们下篇文章见。",
    },
    {
        "key": "b",
        "label": "结尾 B",
        "template": "如果这篇文章对你有帮助，欢迎交流讨论。我是 {{author_name}}，我们下一篇见。",
    },
)

# 字符串字段（用于类型规范化）
_TEXT_FIELDS: tuple[str, ...] = (
    # 作者身份
    "author_name",
    "author_bio",
    "author_positioning",   # 作者定位（例如「一线后端工程师 / 开源实践者」）
    "author_domains",       # 主要创作领域（逗号分隔）
    "target_readers",       # 目标读者
    "author_signature",
    "avatar_url",
    "default_platform",
    "default_article_type",
    # 表达个性
    "tone",                 # 表达语气
    "first_person_style",   # 第一人称使用习惯
    "opinion_style",        # 观点表达方式
    "technical_depth",      # 技术解释深度
    "judgment_tendency",    # 个人判断倾向
    # 作者风格对生成决策的影响（Prompt 02：不只影响措辞）
    "topic_angle_preference",  # 选题角度偏好
    "technical_focus",          # 关注的技术细节
    "opinion_formation",        # 观点形成方式
    "organization_style",       # 事实与观点组织方式
    # 文章习惯
    "opening_habit",        # 开头习惯
    "body_organization",    # 正文组织习惯
    "ending_habit",         # 结尾习惯
    "title_preference",     # 标题偏好
    "paragraph_length",     # 段落长度偏好
    "heading_style",        # 小标题风格
    "emphasis_style",       # 强调方式
    "visual_habits",        # 从终稿 Diff 学到的视觉排版习惯（分号分隔）
    # 品牌模板
    "opening_template",
    "ending_template",
    "signature_template",
    "default_theme",
)
# 布尔字段：所有开关默认 False（升级兼容红线）
_BOOL_FIELDS: tuple[str, ...] = (
    "opening_enabled",
    "ending_enabled",
    "signature_enabled",
    "auto_apply_opening",
    "auto_apply_ending",
    "allow_colloquial",     # 是否允许适度口语化（默认不允许）
)
# 可在单篇/文章类型/平台层覆盖的字段（与顶层同构）
_OVERRIDABLE_FIELDS: tuple[str, ...] = _TEXT_FIELDS + _BOOL_FIELDS

AUTHOR_BRAND_DEFAULTS: dict = {
    # 作者身份（Prompt 02）：全部为空表示「未配置」，不会给 Prompt 增加任何约束
    "author_name": "",
    "author_bio": "",
    "author_positioning": "",
    "author_domains": "",
    "target_readers": "",
    "author_signature": "",
    "avatar_url": "",
    # 表达个性
    "tone": "",
    "first_person_style": "",
    "opinion_style": "",
    "technical_depth": "",
    "judgment_tendency": "",
    "topic_angle_preference": "",
    "technical_focus": "",
    "opinion_formation": "",
    "organization_style": "",
    "allow_colloquial": False,
    # 文章习惯偏好
    "opening_habit": "",
    "body_organization": "",
    "ending_habit": "",
    "title_preference": "",
    "paragraph_length": "",
    "heading_style": "",
    "emphasis_style": "",
    "visual_habits": "",
    "default_platform": "wechat",
    "default_article_type": "technical",
    "opening_enabled": False,
    "opening_template": OPENING_PRESETS[0]["template"],
    "ending_enabled": False,
    "ending_template": ENDING_PRESETS[0]["template"],
    "signature_enabled": False,
    "signature_template": "{{author_signature}}",
    "default_theme": "default",
    "auto_apply_opening": False,
    "auto_apply_ending": False,
    # 分层覆盖：key -> 仅含 _OVERRIDABLE_FIELDS 的部分配置
    "platform_overrides": {},
    "article_type_overrides": {},
    "article_overrides": {},
}

_OVERRIDE_BUCKETS: tuple[str, ...] = (
    "platform_overrides",
    "article_type_overrides",
    "article_overrides",
)


def clean_author_brand(raw: dict | None) -> dict:
    """把外部传入的配置规范化：保留已知字段、修正类型、丢弃非法覆盖桶内容。

    不修改入参；返回可直接深合并进 DEFAULT 的干净字典。
    """
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    for key in _TEXT_FIELDS:
        if key in raw:
            value = raw[key]
            out[key] = value if isinstance(value, str) else ("" if value is None else str(value))
    for key in _BOOL_FIELDS:
        if key in raw:
            out[key] = bool(raw[key])
    for bucket in _OVERRIDE_BUCKETS:
        incoming = raw.get(bucket)
        if not isinstance(incoming, dict):
            continue
        clean_bucket: dict[str, dict] = {}
        for name, patch in incoming.items():
            if not isinstance(name, str) or not name or not isinstance(patch, dict):
                continue
            clean_patch = {}
            for key in _OVERRIDABLE_FIELDS:
                if key not in patch:
                    continue
                value = patch[key]
                if key in _BOOL_FIELDS:
                    clean_patch[key] = bool(value)
                else:
                    clean_patch[key] = value if isinstance(value, str) else ("" if value is None else str(value))
            if clean_patch:
                clean_bucket[name] = clean_patch
        out[bucket] = clean_bucket
    return out


def resolve_author_brand(
    config: dict,
    *,
    platform: str | None = None,
    article_type: str | None = None,
    article_id: str | None = None,
) -> dict:
    """按「单篇 > 文章类型 > 平台 > 全局」逐层浅覆盖，返回一份新的有效配置。

    只覆盖显式出现的键；未提供的层级跳过。分层内容不写回全局配置。
    """
    effective = {
        key: deepcopy(value)
        for key, value in config.items()
        if key not in _OVERRIDE_BUCKETS
    }

    def _apply(bucket: str, key: str | None) -> None:
        if not key:
            return
        patch = (config.get(bucket) or {}).get(key)
        if not isinstance(patch, dict):
            return
        for field in _OVERRIDABLE_FIELDS:
            if field in patch:
                effective[field] = deepcopy(patch[field])

    _apply("platform_overrides", platform)
    _apply("article_type_overrides", article_type)
    _apply("article_overrides", article_id)
    return effective
