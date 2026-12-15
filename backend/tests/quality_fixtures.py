"""质量评估测试文章库（Prompt 02）：覆盖故障 / 空 / 混乱 / 重复 / 高质量 / 观点 / 低来源等类型。

每个用例包含：
- key/category/title/content（文章本体）；
- target_words / facts / sources / material_text（关联上下文，可为空）；
- expect_issues / forbid_issues：确定性检查必须命中/不得命中的规则；
- min_score / max_score / dimension_min / dimension_max：总体与维度分约束。
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass, field


def _t(text: str) -> str:
    return textwrap.dedent(text).strip() + "\n"


def fact(
    fact_id: str,
    text: str,
    status: str = "VERIFIED",
    *,
    source_title: str = "官方 README",
    source_url: str = "https://example.com/docs/readme",
    excerpt: str = "",
    path: str = "",
    conflicts: list[dict] | None = None,
) -> dict:
    return {
        "fact_id": fact_id,
        "fact_text": text,
        "fact": text,
        "fact_type": "numeric" if any(ch.isdigit() for ch in text) else "claim",
        "source_title": source_title,
        "source_url": source_url,
        "source_excerpt": excerpt or (text if (source_title or source_url or path) else ""),
        "source_file_path": path,
        "source_line_start": 1 if path else None,
        "source_line_end": 2 if path else None,
        "evidence_type": "README" if path else "BLOG",
        "verification_status": status,
        "confidence": 0.92 if status == "VERIFIED" else 0.5,
        "supporting_sources": [],
        "conflicts": conflicts or [],
        "verification_note": "",
    }


@dataclass
class QualityArticleCase:
    key: str
    category: str
    title: str
    content: str
    target_words: int = 0
    facts: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    material_text: str = ""
    expect_issues: list[str] = field(default_factory=list)
    forbid_issues: list[str] = field(default_factory=list)
    min_score: float | None = None
    max_score: float | None = None
    dimension_min: dict[str, float] = field(default_factory=dict)
    dimension_max: dict[str, float] = field(default_factory=dict)


HIGH_QUALITY_TECH = _t(
    """
    ## 为什么需要本地优先的内容工作流

    写作工具的核心矛盾不是生成速度，而是资料、事实与终稿之间缺少可追溯的链路。把素材、事实清单、草稿和版本放在同一个本地数据库里，可以避免反复复制粘贴造成的上下文丢失。

    ## 存储与检索的实现

    工具使用 SQLite 的 WAL 模式保存文章与版本，默认开启外键约束。顺序写速度提升 42%，
    同时 FTS5 索引让中文检索可以逐字命中。关键配置如下：

    ```python
    engine = create_async_engine("sqlite+aiosqlite:///mediaflow.db")
    # PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON
    ```

    详细参数见 [SQLite 文档](https://sqlite.org/wal.html)。

    ## 管线阶段的职责划分

    | 阶段 | 职责 | 产物 |
    | --- | --- | --- |
    | 事实提取 | 抽取可核验事实 | 事实清单 |
    | 大纲 | 绑定事实与章节 | 章节结构 |
    | 写作 | 按章节生成正文 | Markdown 草稿 |
    | 校验 | 检查来源与格式 | 校验报告 |

    每个阶段只依赖上一步的产物，失败时可以单独重试，不必整条管线重跑。

    ## 适用边界

    这套方案适合单机、个人或小团队的内容生产。它不解决多人实时协作，也不替代云端发布平台。作者仍然需要对最终事实与观点负责，工具只负责把证据链摆到台面上。
    """
)

HIGH_QUALITY_OPINION = _t(
    """
    ## 工具应该替作者做什么

    写作辅助工具最容易犯的错，是把作者的判断替换成看起来正确的套话。真正有用的工具，应该把重复劳动接过去，把需要判断的部分留给作者。

    ## 事实与观点的分界

    事实需要来源，观点需要理由。一篇文章里，凡是能被查证的内容都应当给出处；凡是作者自己的判断，就大方承认它是判断，不必伪装成客观结论。

    ## 我为什么更在意可追溯

    改稿时最痛苦的不是写得慢，而是不知道某句话当初依据什么。保留每次修改前后的版本、保留事实的来源位置，能让作者在两周后仍然看懂自己为什么这样写。

    ## 一点保留意见

    自动化评分只能当镜子，不能当裁判。分数高的文章未必值得读，分数低的草稿也可能藏着好想法。工具给出线索，取舍仍然在人。
    """
)

ENGLISH_TECH = _t(
    """
    ## Overview

    The pipeline keeps each stage small and deterministic. A stage renders a prompt,
    calls the provider, validates the output, and records the result in a local SQLite
    database. Nothing is hidden in memory between retries.

    ## Storage Layout

    Articles and immutable versions live in the same database file. The write-ahead log keeps readers from blocking the worker:

    ```bash
    sqlite3 mediaflow.db "PRAGMA journal_mode=WAL;"
    ```

    See the [SQLite WAL guide](https://sqlite.org/wal.html) for details.

    ## Failure Handling

    | Failure | Behavior |
    | --- | --- |
    | Timeout | Retry the stage only |
    | Invalid JSON | Keep the failed attempt |
    | Crash | Recover running tasks |

    ## Limits

    This design targets a single machine and a single writer. If you need horizontal
    scaling, replace the queue and database with a server-backed stack.
    """
)


CASES: list[QualityArticleCase] = [
    QualityArticleCase(
        key="empty_article",
        category="故障-空",
        title="空文章",
        content="",
        expect_issues=["empty_article"],
        max_score=0,
    ),
    QualityArticleCase(
        key="whitespace_article",
        category="故障-空",
        title="只有空白",
        content="   \n\n  \n",
        expect_issues=["empty_article"],
        max_score=0,
    ),
    QualityArticleCase(
        key="high_quality_technical",
        category="高质量-技术",
        title="本地优先的内容工作流",
        content=HIGH_QUALITY_TECH,
        target_words=600,
        facts=[
            fact("fact-1", "顺序写速度提升 42%", path="README.md"),
            fact("fact-2", "WAL 模式默认开启", path="docs/storage.md"),
        ],
        sources=[
            {
                "id": "src-1",
                "title": "官方 README",
                "url": "https://example.com/docs/readme",
                "source_type": "github",
                "content": "顺序写速度提升 42%，WAL 模式默认开启，FTS5 索引支持中文逐字检索。",
            }
        ],
        forbid_issues=[
            "empty_section",
            "duplicate_paragraph",
            "unclosed_code_fence",
            "placeholder_leftover",
            "hollow_phrasing",
            "malformed_table",
        ],
        min_score=75,
    ),
    QualityArticleCase(
        key="high_quality_opinion",
        category="高质量-观点",
        title="工具应该替作者做什么",
        content=HIGH_QUALITY_OPINION,
        target_words=400,
        forbid_issues=["hollow_phrasing", "duplicate_paragraph", "empty_section"],
        min_score=72,
    ),
    QualityArticleCase(
        key="english_technical",
        category="高质量-英文",
        title="Local-first pipeline notes",
        content=ENGLISH_TECH,
        target_words=150,
        forbid_issues=["hollow_phrasing", "unclosed_code_fence", "malformed_table"],
        min_score=75,
    ),
    QualityArticleCase(
        key="duplicate_paragraphs",
        category="故障-重复",
        title="重复段落文章",
        content=_t(
            """
            ## 缓存策略

            本地缓存使用 LRU 淘汰策略，默认容量为 256 MB。写入时先更新内存索引，再异步落盘，避免阻塞主线程。

            本地缓存使用 LRU 淘汰策略，默认容量为 256 MB。写入时先更新内存索引，再异步落盘，避免阻塞主线程。

            ## 失效处理

            条目过期后由后台任务清理，清理间隔为 60 秒，避免频繁扫描带来的额外开销。
            """
        ),
        expect_issues=["duplicate_paragraph"],
        dimension_max={"information_density": 85},
    ),
    QualityArticleCase(
        key="duplicate_heading",
        category="故障-重复",
        title="重复标题文章",
        content=_t(
            """
            ## 部署步骤

            先安装依赖，再执行迁移脚本，最后启动服务进程。

            ## 部署步骤

            配置环境变量后重启服务，确认健康检查接口返回正常。
            """
        ),
        expect_issues=["duplicate_heading"],
    ),
    QualityArticleCase(
        key="empty_section",
        category="故障-结构",
        title="空章节文章",
        content=_t(
            """
            ## 背景说明

            这一段简要介绍项目背景与目标读者群体。

            ## 架构设计

            ## 实现细节

            核心逻辑拆分为采集、解析、校验三个模块，各自独立测试。
            """
        ),
        expect_issues=["empty_section"],
        dimension_max={"structure_quality": 85},
    ),
    QualityArticleCase(
        key="thin_section",
        category="故障-结构",
        title="过短章节文章",
        content=_t(
            """
            ## 安装

            执行安装命令。

            ## 配置说明

            配置文件位于用户目录下的隐藏文件夹中，包含数据库路径、日志级别与并发数量等关键选项，修改后需要重启服务才能生效。
            """
        ),
        expect_issues=["thin_section"],
    ),
    QualityArticleCase(
        key="placeholder_leftover",
        category="故障-占位符",
        title="占位符残留文章",
        content=_t(
            """
            ## 性能测试

            TODO: 补充压测数据。

            ## 总结

            文章标题模板为 {{ title }}，请替换为真实标题后再发布。
            """
        ),
        expect_issues=["placeholder_leftover"],
        dimension_max={"completeness": 85},
    ),
    QualityArticleCase(
        key="unclosed_code_fence",
        category="故障-Markdown",
        title="未闭合代码块",
        content=_t(
            """
            ## 示例代码

            ```python
            def run():
                return "ok"
            """
        ),
        expect_issues=["unclosed_code_fence"],
        dimension_max={"readability": 85},
    ),
    QualityArticleCase(
        key="empty_links",
        category="故障-Markdown",
        title="空链接与坏链接",
        content=_t(
            """
            ## 参考资料

            请查看 [官方文档]() 与 ![架构图]()。

            更多说明见 [更新日志](https://example.com/changelog
            """
        ),
        expect_issues=["empty_link", "empty_image_link", "broken_link"],
    ),
    QualityArticleCase(
        key="malformed_table",
        category="故障-Markdown",
        title="表格缺少分隔行",
        content=_t(
            """
            ## 参数对比

            | 参数 | 默认值 |
            | timeout | 5 |
            | retries | 3 |
            """
        ),
        expect_issues=["malformed_table"],
    ),
    QualityArticleCase(
        key="table_column_mismatch",
        category="故障-Markdown",
        title="表格列数不一致",
        content=_t(
            """
            ## 参数对比

            | 参数 | 默认值 | 说明 |
            | --- | --- | --- |
            | timeout | 5 |
            | retries | 3 | 重试次数 |
            """
        ),
        expect_issues=["table_column_mismatch"],
    ),
    QualityArticleCase(
        key="malformed_headings",
        category="故障-Markdown",
        title="标题缺少空格",
        content=_t(
            """
            ##背景介绍

            这是一段正常的正文内容，用来解释项目背景与目标。

            ##核心功能

            这是另一段正常的正文内容，用来介绍核心功能与边界。
            """
        ),
        expect_issues=["malformed_heading"],
    ),
    QualityArticleCase(
        key="unbalanced_markup",
        category="故障-Markdown",
        title="未闭合强调与行内代码",
        content=_t(
            """
            ## 标记检查

            这段文字包含**未闭合的加粗标记，需要修复。

            这段文字包含 `未闭合的行内代码，需要补全反引号。
            """
        ),
        expect_issues=["unbalanced_emphasis", "unbalanced_inline_code"],
    ),
    QualityArticleCase(
        key="chaotic_structure",
        category="混乱-结构",
        title="章节混乱文章",
        content=_t(
            """
            ## 第一章

            内容一。

            #### 跳级小节

            内容二。

            ## 第二章

            内容三。

            ## 第三章

            内容四。

            ## 第四章

            内容五。

            ## 第五章

            内容六。

            ## 第六章

            内容七。

            ## 第七章

            内容八。

            ## 第八章

            内容九。

            ## 第九章

            内容十。

            ## 第十章

            内容十一。

            ## 第十一章

            内容十二。
            """
        ),
        expect_issues=["too_many_sections", "heading_level_skip"],
        dimension_max={"structure_quality": 80},
    ),
    QualityArticleCase(
        key="chaotic_long_blocks",
        category="混乱-可读性",
        title="超长段落与长句",
        content=_t(
            "## 实现说明\n\n"
            + (
                "本地优先的设计强调所有数据都保存在用户自己的磁盘上，因此每一个模块都需要明确自己的写入边界与读取边界，"
                "并且在出现异常时能够给出可以理解的错误信息，而不是把底层堆栈直接抛给用户，这样在长期维护的过程中才能减少排查成本，"
                "同时让不同阶段的输出都可以被单独检查和重试，避免因为某一个步骤失败而让整个流程从头开始，"
            )
            * 4
            + "最终形成一个可以持续演进的工作流。"
        ),
        expect_issues=["long_paragraph", "long_sentence"],
        dimension_max={"readability": 85},
    ),
    QualityArticleCase(
        key="mechanical_sections",
        category="低原创-模板化",
        title="模板化章节文章",
        content=_t(
            """
            ## 前言

            值得注意的是，这里介绍文章要讨论的主题与背景。综上所述，本文将围绕工具展开讨论。

            ## 背景介绍

            众所周知，这里补充一些行业背景信息。由此可见，行业正在快速发展。

            ## 总结

            这里对全文内容做一个简单总结。

            ## 展望

            这里展望未来的发展方向。

            ## 结语

            这里写一句收尾的话。
            """
        ),
        expect_issues=["mechanical_sections"],
        dimension_max={"originality": 85},
    ),
    QualityArticleCase(
        key="hollow_phrasing",
        category="低原创-套话",
        title="套话密集文章",
        content=_t(
            """
            ## 工具介绍

            值得注意的是，这款工具在当今内容生产中具有重要意义。综上所述，它能够赋能团队实现全方位提升。

            众所周知，好的工具可以打造闭环。由此可见，多维度助力创作者是未来可期的方向。

            总而言之，选择合适的工具能够显著提升效率。
            """
        ),
        expect_issues=["hollow_phrasing"],
        dimension_max={"originality": 80},
    ),
    QualityArticleCase(
        key="mechanical_sequence",
        category="低原创-机械顺序",
        title="机械顺序词文章",
        content=_t(
            """
            ## 操作步骤

            首先，安装项目依赖并确认版本满足要求。

            其次，修改配置文件并填写数据库路径。

            最后，启动服务并访问健康检查接口确认状态。
            """
        ),
        expect_issues=["mechanical_sequence"],
    ),
    QualityArticleCase(
        key="low_source_unverified",
        category="低来源-未验证",
        title="低来源文章",
        content=_t(
            """
            ## 性能表现

            该方案让写入吞吐提升了 42%，并且把延迟降低到 8 ms。

            ## 使用体验

            整体流程比较顺畅，适合个人开发者日常使用。
            """
        ),
        facts=[
            fact(
                "fact-1",
                "写入吞吐提升了 42%",
                "UNVERIFIED",
                source_title="",
                source_url="",
                excerpt="",
            ),
            fact("fact-2", "延迟降低到 8 ms", "UNVERIFIED"),
        ],
        expect_issues=["fact_without_source", "fact_unverified", "unsupported_number"],
        dimension_max={"factual_accuracy": 75, "source_coverage": 80},
    ),
    QualityArticleCase(
        key="conflicted_sources",
        category="低来源-冲突",
        title="来源冲突文章",
        content=_t(
            """
            ## 基准测试

            官方基准显示该系统支持 500 个并发连接。

            ## 结论

            在中等规模场景下，这个并发能力已经足够。
            """
        ),
        facts=[
            fact(
                "fact-1",
                "该系统支持 500 个并发连接",
                "CONFLICTED",
                conflicts=[
                    {
                        "source_title": "第三方压测报告",
                        "value": "支持 200 个节点",
                        "excerpt": "实测只支持 200 个节点",
                        "url": "https://example.com/benchmark",
                    }
                ],
            )
        ],
        expect_issues=["fact_conflicted"],
        dimension_max={"factual_accuracy": 70},
    ),
    QualityArticleCase(
        key="unsupported_numbers",
        category="低来源-数字无依据",
        title="数字无依据文章",
        content=_t(
            """
            ## 吞吐量测试

            实测系统吞吐量达到 9999 QPS，性能表现非常突出。

            ## 配置说明

            默认情况下，数据库连接池大小为 8 个连接。
            """
        ),
        facts=[fact("fact-1", "默认连接池大小为 8 个连接")],
        sources=[
            {
                "id": "src-1",
                "title": "官方文档",
                "url": "https://example.com/docs",
                "source_type": "web",
                "content": "默认连接池大小为 8 个连接。",
            }
        ],
        expect_issues=["unsupported_number"],
    ),
    QualityArticleCase(
        key="no_source_context",
        category="低来源-无上下文",
        title="无来源上下文文章",
        content=_t(
            """
            ## 数据概览

            这套系统在测试中达到了 95% 的命中率，平均耗时为 12 ms。

            ## 说明

            以上数据来自内部测试环境，仅用于说明性能水平。
            """
        ),
        expect_issues=["no_source_context"],
        dimension_max={"source_coverage": 85},
    ),
    QualityArticleCase(
        key="missing_ending",
        category="故障-完整性",
        title="缺少结尾文章",
        content=_t(
            """
            ## 背景

            这里介绍项目背景与要解决的问题。

            ## 方案

            这里描述核心方案与实现细节。

            ## 后续计划
            """
        ),
        expect_issues=["missing_ending"],
        dimension_max={"completeness": 85},
    ),
    QualityArticleCase(
        key="word_count_short",
        category="故障-字数",
        title="字数严重不足",
        content=_t(
            """
            ## 简介

            这是一篇很短的草稿，只有一句话。
            """
        ),
        target_words=3000,
        expect_issues=["word_count_low"],
        dimension_max={"completeness": 80},
    ),
    QualityArticleCase(
        key="word_count_overlong",
        category="故障-字数",
        title="字数明显超出目标",
        content=HIGH_QUALITY_TECH,
        target_words=200,
        expect_issues=["word_count_high"],
    ),
    QualityArticleCase(
        key="few_sections_long",
        category="故障-结构",
        title="长文缺少章节",
        content=_t(
            "## 正文\n\n"
            + (
                "这一部分没有继续拆分章节，而是把实现细节、部署步骤、测试方法与限制条件全部放在同一段里说明，"
                "读者很难快速定位自己关心的内容，也难以维护后续的更新。"
            )
            * 12
        ),
        expect_issues=["few_sections"],
    ),
]
