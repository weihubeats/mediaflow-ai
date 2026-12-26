"""文章形态档（WritingProfile）：决定一篇生成文章的产品形态。

形态档统一约束篇幅、章节数、段落密度、数字/步骤/结论等硬要求，供规划、
写作、修订与质量门禁共同读取；文章类型（article_type）只决定写什么，
形态档决定「这篇东西长什么样」。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class WritingProfile:
    key: str
    label: str
    description: str
    target_min: int
    target_max: int
    section_min: int
    section_max: int
    paragraph_max_chars: int
    max_source_qualifiers: int
    require_number_group: bool
    require_steps: bool
    require_verdict: bool
    guidance: str
    gate_strict_factual: bool = True
    defaults_for_types: tuple[str, ...] = field(default_factory=tuple)

    def word_range(self) -> tuple[int, int]:
        return self.target_min, self.target_max


QUICK_TAKE = WritingProfile(
    key="quick_take",
    label="轻量推荐",
    description="公众号短推荐：一个痛点钩子、一组对比数字、一条上手路径、一句明确判断。",
    target_min=800,
    target_max=1300,
    section_min=4,
    section_max=7,
    paragraph_max_chars=120,
    max_source_qualifiers=2,
    require_number_group=True,
    require_steps=True,
    require_verdict=True,
    guidance=(
        "文章形态：轻量推荐（公众号短推荐）。\n"
        "- 篇幅按内容与用户字数设置决定（用户没设就不限字数），4-7 个小节，"
        "每节 2-4 段，每段 2-3 句、不超过 120 字；\n"
        "- 段落要像人说话：一句给判断、一句给依据，句间有因果或转折衔接，不堆电报式短句；\n"
        "- 开场白之后第一段就是具体场景/冲突，三行内给出本文要回答的问题，不铺垫行业背景；\n"
        "- 必须给出一组可核对的具体事实（数字、版本、文件路径、命令前后差异至少两项），"
        "没有数字时用可核对的文件/命令替代，不要编造；\n"
        "- 必须给出可执行的上手路径（2-3 步）；\n"
        "- 结尾给出明确判断与适用边界，不复述开头；\n"
        "- 来源限定全篇最多两次（首次出现与文末），禁止每段都用“源码显示/从源码看/项目 README 介绍”开头；\n"
        "- 同一个事实全篇只讲一次，数据节不复述亮点节；免责口径全篇最多一句；\n"
        "- 机制解释优先引用源码验证事实（核心实现文件路径、函数/接口/校验逻辑），"
        "不要把 README 自述逐条改写成正文，也不要在结尾复述上手步骤；\n"
        "- 不做逐条审稿式评估，不写“上一章/下一章/本章”，章节承接靠内容自然衔接。"
    ),
    gate_strict_factual=False,
    defaults_for_types=("project_recommendation", "product_experience"),
)

DEEP_REVIEW = WritingProfile(
    key="deep_review",
    label="深度评估",
    description="技术深度文：证据链完整、分章节论证、保留来源限定与代价分析。",
    target_min=1800,
    target_max=3200,
    section_min=6,
    section_max=9,
    paragraph_max_chars=140,
    max_source_qualifiers=8,
    require_number_group=False,
    require_steps=False,
    require_verdict=True,
    guidance=(
        "文章形态：深度评估。\n"
        "- 篇幅 1800-3200 字，6-9 个小节，每节围绕一个判断展开并给出证据；\n"
        "- 逐节交代证据来源与适用范围，区分事实、项目方声称与作者推断；\n"
        "- 必须给出代价、边界与适用条件，结尾给新的综合判断；\n"
        "- 章节承接靠内容衔接，不写“上一章/下一章/本章”。"
    ),
    gate_strict_factual=True,
)

PROFILES: dict[str, WritingProfile] = {
    QUICK_TAKE.key: QUICK_TAKE,
    DEEP_REVIEW.key: DEEP_REVIEW,
}

DEFAULT_PROFILE_KEY = DEEP_REVIEW.key


def get_profile(key: str) -> WritingProfile | None:
    return PROFILES.get((key or "").strip().lower())


def resolve_writing_profile(config: Any) -> WritingProfile:
    """解析文章形态：显式配置优先，否则按文章类型与目标字数推断。"""
    explicit = str(getattr(config, "writing_profile", "") or "").strip().lower()
    profile = get_profile(explicit)
    if profile is not None:
        return profile
    # 未显式选择形态时按深度评估处理，避免历史 Run 的行为被静默改变；
    # 轻量推荐由前端表单/创建模板显式传入。
    return DEEP_REVIEW


def profile_prompt_text(profile: WritingProfile) -> str:
    return profile.guidance


NUMBER_PATTERN = re.compile(
    r"\d+(?:\.\d+)?\s*(?:ms|毫秒|s|秒|MB|GB|%|倍|个文件|行|字|步|项|个|条|处)"
    r"|\d+\.\d+(?:\.\d+)+"
    r"|v?\d+(?:\.\d+)+\s*(?:以上|起|及以后|\+)"
)


def has_concrete_number(text: str) -> bool:
    """正文是否给出了可核对的具体数字/版本门槛（不含纯年份）。"""
    return bool(NUMBER_PATTERN.search(text or ""))


def repeated_scaffolding(text: str) -> str:
    """重复 ≥3 次的段落脚手架前缀（如“对读者的价值：”“亮点一：”），空串表示没有。"""
    counts: dict[str, int] = {}
    for line in (text or "").splitlines():
        stripped = line.strip().lstrip("*").strip()
        if not stripped or stripped.startswith(("#", ">", "|", "-", "`", ":::")):
            continue
        match = re.match(r"([\u4e00-\u9fff]{2,8})[：:]", stripped)
        if not match:
            continue
        prefix = match.group(1)
        counts[prefix] = counts.get(prefix, 0) + 1
    repeated = [prefix for prefix, count in counts.items() if count >= 3]
    return repeated[0] if repeated else ""


def profile_checks(
    content: str,
    profile: WritingProfile,
    *,
    enforce_length: bool = False,
) -> list[dict[str, str]]:
    """形态达成度检查：只产出提示，不修改正文。

    enforce_length=False（默认）时不做字数提示：字数由用户决定，未设就不限。
    """
    checks: list[dict[str, str]] = []
    text = content or ""
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    sections = re.findall(r"^##\s+.+$", text, flags=re.MULTILINE)
    if not enforce_length:
        zh_chars_for_length = 0
    else:
        zh_chars_for_length = zh_chars
    if zh_chars_for_length and zh_chars < profile.target_min:
        checks.append(
            {
                "key": "length",
                "status": "warning",
                "message": f"正文 {zh_chars} 字，低于{profile.label}建议的 {profile.target_min} 字",
            }
        )
    if zh_chars_for_length and zh_chars > profile.target_max:
        checks.append(
            {
                "key": "length",
                "status": "warning",
                "message": f"正文 {zh_chars} 字，超出{profile.label}建议的 {profile.target_max} 字",
            }
        )
    if sections and not (profile.section_min <= len(sections) <= profile.section_max):
        checks.append(
            {
                "key": "sections",
                "status": "warning",
                "message": (
                    f"章节数 {len(sections)}，{profile.label}建议 "
                    f"{profile.section_min}-{profile.section_max} 节"
                ),
            }
        )
    if profile.max_source_qualifiers:
        qualifiers = len(
            re.findall(
                r"项目方(?:声称|文档)|项目\s*README\s*(?:还提到|提到|介绍|显示|写着)|"
                r"README\s*(?:还提到|里写着|里提到)|源码显示|从源码看|源码里能看到|【推断】",
                text,
            )
        )
        if qualifiers > profile.max_source_qualifiers:
            checks.append(
                {
                    "key": "source_qualifiers",
                    "status": "warning",
                    "message": (
                        f"来源限定出现 {qualifiers} 次，{profile.label}建议不超过 "
                        f"{profile.max_source_qualifiers} 次（其余集中到文末来源说明）"
                    ),
                }
            )
    if profile.require_number_group and not has_concrete_number(text):
        checks.append(
            {
                "key": "numbers",
                "status": "warning",
                "message": f"{profile.label}建议至少给出一组可核对的具体数字或前后差异",
            }
        )
    if profile.require_steps and not re.search(
        r"(第一步|步骤\s*1|第 1 步|1\.\s|安装|下载|运行|执行)", text
    ):
        checks.append(
            {
                "key": "steps",
                "status": "warning",
                "message": f"{profile.label}建议给出 2-3 步可执行的上手路径",
            }
        )
    if profile.section_max <= 7:
        repeated = repeated_scaffolding(text)
        if repeated:
            checks.append(
                {
                    "key": "scaffolding",
                    "status": "warning",
                    "message": (
                        f"「{repeated}」这类模板化段落开头重复出现 3 次以上，"
                        f"{profile.label}建议每节直接陈述内容，不用统一脚手架"
                    ),
                }
            )
    if profile.require_verdict and not re.search(
        r"(我的判断|结论|建议|值得|不建议|适合谁|适合)", text
    ):
        checks.append(
            {
                "key": "verdict",
                "status": "warning",
                "message": f"{profile.label}结尾需要明确判断与适用边界",
            }
        )
    return checks


def apply_writing_profile(config: Any) -> Any:
    """把形态档写进配置：显式形态优先，否则按类型/字数推断。

    字数策略默认由形态档接管（range 模式）；用户显式选了 target/range/platform_limit
    时保留用户设置，不被形态档覆盖。
    """
    profile = resolve_writing_profile(config)
    # 字数一律由用户决定（默认 free = 不限字数）：形态档只约束结构与必备要素，
    # 不再把 free 改写成 range，避免用户在页面上没设字数却被套上 800-1300 的硬区间。
    updates: dict[str, Any] = {"writing_profile": profile.key}
    if hasattr(config, "model_copy"):
        return config.model_copy(update=updates)
    return config
