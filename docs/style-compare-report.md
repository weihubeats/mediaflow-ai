# 个人作者风格生成效果对比系统（Prompt 05）交付报告

## 一、实现概览

在现有 `StyleABService`、`BrandLearningService`、`WritingContext` 与 `Pipeline` 基础上，新增真正可验证的 A/B/C 作者风格生成效果对比：

- **三种生成模式**（同一份素材、同一 Provider/模型、同一温度与 `max_tokens`）：
  - **A 基础生成**：只注入素材与事实清单，不注入作者品牌、历史终稿、个人风格规则、视觉习惯；
  - **B 作者品牌生成**：注入作者身份、表达偏好、固定开头/结尾/签名；**不**注入风格规则与历史终稿语料；
  - **C 完整个人风格生成**：注入作者品牌 + 高置信度风格规则（≥0.6）+ 同平台同文章类型历史终稿片段（最多 4 段）+ 结构化视觉习惯；保留事实证据与素材约束；
- **确定性对比而非模型自评分**：所有维度来自确定性文本分析（结构/句式/视觉统计、素材数值核对、与人工终稿的文本特征距离），对比结果带声明「不采用模型自评分作为『C 更好』的证明」；
- **任务化执行与成本管理**：逐版本调用并持久化，展示预计调用次数/预计 Token/实际 Token/费用（仅配置价格时）；支持取消、失败可恢复、防重复运行，恢复时跳过已成功版本；
- **人工反馈**：保存最喜欢版本、更像自己的表达、不喜欢的句子/结构、备注；支持「加入待学习建议」但**只生成 PENDING 提案**（不直接覆盖规则/品牌），需人工审核采纳后才生效；
- **faithful 守卫**：B/C 不注入作者身份、固定开头/结尾/签名、历史终稿片段、视觉习惯、结构性规则；C 仅允许 LANGUAGE 类语言表达规则；
- **平台/文章类型隔离**：复用 `StyleContextBuilder` / `CorpusService` / `RuleService` 的平台与文章类型过滤，不同平台/类型规则与终稿片段互不污染。

新增/修改文件：

| 文件 | 作用 |
| --- | --- |
| `backend/mediaflow/style/models.py` | 新增 `style_compare_runs` / `style_compare_variants` / `style_compare_feedback` 模型与状态、来源常量 |
| `backend/mediaflow/migrations/versions/0017_style_compare.py` | 创建三张对比表及唯一/普通索引（`down_revision=0016_theme_snapshot`） |
| `backend/mediaflow/style/compare_context.py` | 三模式上下文构建、faithful 守卫、事实清单提取、结构化视觉习惯聚合、品牌段渲染 |
| `backend/mediaflow/style/compare_metrics.py` | 11 维确定性指标、事实数值核对、两两差异真实性、人工终稿接近度 |
| `backend/mediaflow/style/compare_service.py` | 估算/创建/执行/取消/恢复/反馈/转学习建议与 `style_compare` 任务 handler |
| `backend/mediaflow/prompts/style_compare.j2` | 三模式统一输出格式的对比生成模板（首行带 `[mediaflow-stage:style_compare]`） |
| `backend/mediaflow/ai/mock.py` | 新增阶段感知的 `style_compare` 确定性响应（离线可跑通、数值只从素材回填，并修复片段截断把 27% 截成 2% 导致假数值的问题） |
| `backend/mediaflow/style/context_builder.py` | `build()` 支持 `categories` 与 `include_corpus` 参数（faithful 仅 LANGUAGE + 无语料） |
| `backend/mediaflow/style/feedback_service.py` | 提案采纳来源白名单加入 `compare_feedback` |
| `backend/mediaflow/api/v1/style.py` | 新增 `/style/compare/*` 10 个端点 |
| `backend/mediaflow/app.py` | 容器装配 `style_compare_service`（并注册 `style_compare` handler） |
| `frontend/src/lib/types.ts` / `src/lib/api.ts` | 新增对比类型与 API 函数 |
| `frontend/src/components/style/StyleComparePanel.tsx` | A/B/C 对比工作台（估算/创建/轮询/取消恢复/对比表/人工终稿接近度/人工反馈/历史记录） |
| `frontend/src/pages/StylePage.tsx` | 新增「A/B/C 对比」标签与面板入口、`compare_feedback` 来源标签 |

## 二、API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/style/compare/meta` | 三模式说明、默认参数、结构反馈维度、对比方法声明与免责声明 |
| POST | `/api/v1/style/compare/estimate` | 估算调用次数（固定 3 次）、预计输入/输出 Token、费用（仅配置价格表时）；**不调用模型** |
| POST | `/api/v1/style/compare/runs` | 创建运行（Run + 3 Variant + 后台任务）；相同素材/参数/配置且进行中时返回 409 防重复 |
| GET | `/api/v1/style/compare/runs` | 历史对比记录（状态、Token、费用、最喜欢版本、最接近人工终稿） |
| GET | `/api/v1/style/compare/runs/{run_id}` | 运行详情：Prompt 快照、上下文快照、三版本结果、对比结果、反馈 |
| POST | `/api/v1/style/compare/runs/{run_id}/cancel` | 取消 PENDING/RUNNING 任务；已成功版本结果保留，不伪造结果 |
| POST | `/api/v1/style/compare/runs/{run_id}/resume` | 仅允许 FAILED/PARTIAL/CANCELLED；重置未成功版本，**跳过 SUCCESS 版本**，返回 `skipped_variants` |
| GET/POST | `/api/v1/style/compare/runs/{run_id}/feedback` | 读取/保存人工反馈；`add_to_learning=true` 同步生成待审核提案 |
| POST | `/api/v1/style/compare/runs/{run_id}/feedback/to-learning` | 把已保存反馈转为待学习建议（只创建 PENDING 提案，不改规则/品牌） |

请求主体：`material_text` / `material_title` 或 `article_id` 或 `source_id`（已抓取来源），`platform`、`article_type`、`mode`（creative/technical/summary/faithful）、`instruction`、`target_words`（300-8000）、`temperature`（0-1.5）、`max_tokens`（256-16384）、`reference_text` / `reference_title` 或 `final_draft_id`。

## 三、三模式注入矩阵与边界

| 注入内容 | A 基础 | B 作者品牌 | C 完整风格 | faithful B/C |
| --- | --- | --- | --- | --- |
| 素材正文 + 事实清单 | ✅ | ✅ | ✅ | ✅ |
| 作者身份 / 表达偏好 / 固定开头结尾签名 | ❌ | ✅ | ✅ | ❌（仅表达偏好 `tone/technical_depth/opinion_style` 与口语化） |
| 高置信度个人风格规则（≥0.6，最多 12 条/1200 字） | ❌ | ❌ | ✅ | 仅 `LANGUAGE` 类 |
| 同平台同文章类型历史终稿片段（≤4 段/1500 字） | ❌ | ❌ | ✅ | ❌ |
| 结构化视觉习惯（作者配置 + 同平台同类型终稿统计） | ❌ | ❌ | ✅ | ❌ |
| 事实与素材约束 | ✅ | ✅ | ✅ | ✅（`faithful_guarded=true` 明示守卫） |

- **公式化快照**：`context_snapshot.injections` 逐版本记录布尔注入状态；`prompt_snapshot` 保存完整渲染 Prompt 与 `prompt_version`（`style_compare@hash:dbv`），可追溯。
- **faithful 守卫**：`build_compare_contexts` 在 `mode=faithful` 时 `brand_segments` 清空、`visual_habits_text` 为空、`include_corpus=False`、`categories=("LANGUAGE",)`；模板明确写入「忠实模式守卫生效」并禁止固定开头结尾签名、身份、语料与结构性规则；Mock 的 faithful 分支只复述素材片段与数据。warnings 标记「faithful 模式守卫已生效」。
- **平台/文章类型隔离**：规则按 `platform IN ('', 'generic', 当前平台)` 与 `article_type IN ('', 当前类型)` 过滤；终稿语料与视觉统计同样按平台/类型过滤（generic 仅取通用 `''/generic` 终稿，具体平台取 `''/generic/平台`）。测试覆盖 `blog/technical` 与 `wechat/opinion` 互不出现对方专属规则与终稿片段。

## 四、确定性对比指标（不使用 AI 自评分）

`build_comparison` 输出：

1. **11 个维度**：标题（文本/长度/问句/数字/冒号）、开头（类型/字数/自我介绍/第一人称/是否含固定开头）、第一人称表达（次数/每千字）、观点表达（判断标记/不确定措辞）、文章结构（章节数/小标题列表/问句小标题占比）、段落节奏（段数/均段长/段长方差/均句长/短句比）、视觉结构（代码块/行内代码/列表/引用/图片/加粗/表格）、结尾（文本/空洞套话/是否含固定结尾，排除独立签名行误判）、作者签名（是否配置/是否命中/签名样式行）、事实准确性（数值覆盖与编造列表）、规则命中（仅 C 的注入规则确定性命中）；
2. **两两差异真实性**：Dice 二元组文本相似度 + 关键指标差 + 编造数值差 + 签名/开头差；`different = 相似度 < 0.97 或任一指标差 ≥ 1`，避免「看起来不同其实只换了标点」；
3. **事实数值核对**：忽略 Markdown 有序列表序号与标题编号前缀，提取素材/事实清单与生成文本中的数值 token；生成文本出现素材中不存在的数值记为编造嫌疑；若 C 编造数 > A，额外告警「C 模式编造数值数量高于 A：作者表达注入可能损害技术准确性，请人工复核事实」；
4. **人工终稿接近度**（0-100，确定性文本距离，仅作辅助参考）：
   `score = 100 × (0.40 × 风格特征相似 + 0.20 × 章节标题序列相似 + 0.15 × 开头相似 + 0.10 × 结尾相似 + 0.10 × 标题相似 + 0.05 × 签名一致性)`；13 维风格特征归一化后取平均绝对差作为风格距离；签名一致性同时识别配置签名与独立签名行；
5. **免责声明**：`METHOD_NOTE` 与界面文案明确「对比指标只说明文本特征层面的相似程度，不替代人工判断；最终以人工终稿与人工反馈为准」。

## 五、成本与任务管理

- **预计**：`POST /compare/estimate` 固定 `expected_calls=3`（A/B/C 各一次），按模板渲染后的实际 Prompt 长度与目标字数（输出估算 `max(60, target_words × 1.3)`）估算 Token；CJK 约 1 token/字、其他约 4 字符/token（透明启发式，Prompt 中展示 `tokens_note`）；费用通过 `pipeline/cost.py` 的 `compute_cost` 按设置中的模型价格表计算，**未配置价格返回 `null` 且 `priced=false`、`cost_note` 说明不虚构费用**；
- **实际**：每版本记录 `input_tokens/output_tokens/estimated_cost/currency/duration_ms/model/provider_name/finish_reason/attempt`，运行汇总 `total_input_tokens/total_output_tokens/total_calls/successful_calls/priced/estimated_cost`；逐版本累计与合计一致；
- **防重复**：同配置（素材哈希 + 平台/类型/模式/要求/字数/温度/max_tokens/Provider/模型/注入上下文/参照哈希）且存在 PENDING/RUNNING 运行时 `POST /compare/runs` 返回 409；任务 `max_attempts=1` 不自动重复调用模型；`execute` 跳过已 SUCCESS 版本；`resume` 仅允许失败/部分成功/已取消状态，并返回 `skipped_variants`；
- **取消**：`cancel` 同时调用任务取消与标记 CANCELLED，已成功版本结果保留，未成功版本标记 CANCELLED；终态不可取消/恢复返回 409。

## 六、验收结果（10 份不同主题素材 + 多篇人工终稿）

> **说明**：本次验收在离线 **MockProvider（mock-1）** 下执行，用于验证对比系统、注入边界、任务可靠性、成本统计与确定性指标的端到端正确性；Mock 输出是阶段感知的确定性文本（数值只从素材提取），**不代表真实模型生成质量**。配置真实 Provider/API Key 后即可用同一入口得到真实模型对比；确定性指标与人工反馈流程不变。

### 6.1 总览

- 素材：**10 份不同主题**（SQLite 性能调优、本地优先笔记应用、Docker 镜像瘦身、Go 并发 worker pool、PostgreSQL 索引优化、React 状态管理取舍、零信任内网访问、日志采集成本控制、移动端弱网优化、RAG 检索质量评估）；
- 平台/文章类型覆盖：`blog/technical`、`blog/tutorial`、`wechat/opinion`、`wechat/technical`；语料库准备 **4 篇**不同平台/类型人工终稿（博客技术、博客教程、公众号观点、公众号技术）；
- 人工终稿参照：2 个主题提供作者风格的人工终稿用于接近度比较（其余主题验证差异、事实与隔离）；
- 结果：**10/10 运行 SUCCESS**；`30` 次实际模型调用（预计 30 次）；差异真实性 **10/10**（每主题 A_B/A_C/B_C 均 `different=true`）；数值核对 **10/10**（A/B/C 编造数值均为 0）；所有人工终稿参照 **C 最接近**（2/2）；总 Token 输入 36,137 / 输出 12,050 / 合计 48,187；配置价格下总费用 **$0.036144 USD**。

### 6.2 10 主题对比与成本数据

> 价格配置：`mock/mock-1` 输入 $0.5 / 百万 Token、输出 $1.5 / 百万 Token（USD）；预计 Token 为事前估算，实际 Token 为 Mock 返回的 `len(prompt)/len(text)` 字符数。

| 主题 | 平台/类型 | 实际调用 | 输入/输出/合计 Token | 费用（USD） | 相似度 A_B / A_C / B_C | 第一人称 A→C | 个人判断 A→C | 签名 A→C | C 注入终稿语料 | 最接近人工终稿 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SQLite 性能调优 | blog/technical | 3 | 4133 / 1192 / 5325 | $0.003854 | 0.435 / 0.354 / 0.541 | 6 → 11 | 0 → 5 | 否 → 是 | 1 篇（博客技术终稿） | C |
| 本地优先笔记应用 | wechat/opinion | 3 | 3569 / 1182 / 4751 | $0.003557 | 0.456 / 0.376 / 0.557 | 2 → 7 | 0 → 5 | 否 → 是 | 1 篇（公众号观点终稿） | C |
| Docker 镜像瘦身 | blog/tutorial | 3 | 3563 / 1273 / 4836 | $0.003691 | 0.449 / 0.368 / 0.550 | 2 → 7 | 0 → 5 | 否 → 是 | 1 篇（博客教程终稿） | - |
| Go 并发 worker pool | wechat/technical | 3 | 3695 / 1237 / 4932 | $0.003703 | 0.423 / 0.341 / 0.532 | 2 → 7 | 0 → 5 | 否 → 是 | 1 篇（公众号技术终稿） | - |
| PostgreSQL 索引优化 | blog/technical | 3 | 3638 / 1300 / 4938 | $0.003769 | 0.447 / 0.365 / 0.548 | 2 → 7 | 0 → 5 | 否 → 是 | 1 篇（博客技术终稿） | - |
| React 状态管理取舍 | wechat/opinion | 3 | 3626 / 1205 / 4831 | $0.003621 | 0.452 / 0.371 / 0.552 | 2 → 7 | 0 → 5 | 否 → 是 | 1 篇（公众号观点终稿） | - |
| 零信任内网访问 | blog/technical | 3 | 3482 / 1186 / 4668 | $0.003520 | 0.460 / 0.379 / 0.558 | 2 → 7 | 0 → 5 | 否 → 是 | 1 篇（博客技术终稿） | - |
| 日志采集成本控制 | wechat/opinion | 3 | 3473 / 1156 / 4629 | $0.003471 | 0.416 / 0.328 / 0.522 | 2 → 7 | 0 → 5 | 否 → 是 | 1 篇（公众号观点终稿） | - |
| 移动端弱网优化 | blog/tutorial | 3 | 3497 / 1183 / 4680 | $0.003523 | 0.458 / 0.376 / 0.556 | 2 → 7 | 0 → 5 | 否 → 是 | 1 篇（博客教程终稿） | - |
| RAG 检索质量评估 | wechat/technical | 3 | 3461 / 1136 / 4597 | $0.003435 | 0.420 / 0.337 / 0.528 | 2 → 7 | 0 → 5 | 否 → 是 | 1 篇（公众号技术终稿） | - |

### 6.3 C 是否更接近人工终稿（人工终稿参照）

| 主题 | A 接近度（风格距离） | B 接近度（风格距离） | C 接近度（风格距离） | 排名 | C 相对变化 |
| --- | --- | --- | --- | --- | --- |
| SQLite 性能调优 | A：31.6（距离 0.4578） | B：70.0（距离 0.2412） | C：95.0（距离 0.1241） | C > B > A | C-A +63.4 / C-B +25.0 |
| 本地优先笔记应用 | A：30.3（距离 0.4813） | B：71.3（距离 0.2194） | C：95.5（距离 0.1113） | C > B > A | C-A +65.2 / C-B +24.2 |

结论：在人工终稿符合作者配置（固定开头/结尾/签名、问句小标题、第一人称判断、引用/列表/加粗视觉结构）时，C 的确定性接近度显著高于 B 与 A；C 相对 A 提升 **+63.4 ~ +65.2**，相对 B 提升 **+24.2 ~ +25.0**，风格距离 A（0.46~0.48）> B（0.22~0.24）> C（0.11~0.12）。接近度只是文本特征距离，最终以人工反馈为准，界面同时提供「更喜欢哪个版本/更像我的表达」供人工侧证。

### 6.4 对比案例（示例：SQLite 性能调优，blog/technical）

- 标题差异：A `SQLite 性能调优`（陈述式）；B `SQLite 性能调优：我的实战判断`（作者品牌标题）；C `SQLite 性能调优：先给结论`（作者规则驱动的结论式标题）；
- 开头/结尾/签名：A 无固定开头/结尾/签名、结尾含套话「未来可期」；B/C 含固定开头 `大家好，我是阿伟。`、固定结尾 `我是阿伟，我们下篇见。`、签名 `—— 阿伟 · 写代码也写复盘`（签名命中 A 否 / B 是 / C 是）；
- 语言与观点：机械套话 A 5 处、B/C 0 处；第一人称计数 A 6 / B 10 / C 11；个人判断标记 A 0 / B 3 / C 5；
- 结构与视觉：小标题问句占比 A 0.0 / B 0.0 / C 1.0；C 含 3 个小标题、2 个列表项、1 个引用块、3 处加粗，B 无引用/加粗，A 仅通用「背景/核心要点/总结」；
- 规则命中：C 注入 3 条高置信度规则，确定性命中 2 条（问句小标题规则命中；避免「首先/综上所述」规则命中）；B/A 不注入规则；
- 事实准确性：A/B/C 编造数值均为 0，素材数值覆盖 0.5，无 C 事实退化告警；
- 两两差异：A_B 0.435、A_C 0.354、B_C 0.541，全部 `different=true`，不是仅换标点；
- 上下文快照：A 仅 `facts=true`；B 仅 `brand=true`；C `brand/rules/corpus/visual_habits/facts=true`；C 注入 `博客技术终稿`，视觉统计 `draft_count=1`。

### 6.5 作者表达是否会损害技术准确性

- 10 主题 Mock 验收中 A/B/C 均未出现素材之外的数值（`fabricated_count=0`），高置信度规则/品牌注入未让 C 事实数值退化；
- 专项注入测试：构造 C 输出包含素材中不存在的 `99%`，对比结果在 `fact_accuracy.C.fabricated_numbers` 报告 `["99"]`，`warnings` 同时出现「版本 C 出现素材中不存在的数值…」与「C 模式编造数值数量高于 A：作者表达注入可能损害技术准确性，请人工复核事实」；不会静默当作正常结果；
- 模板红线：C 明确「事实、数值、技术结论的优先级高于风格；不得为了风格改变事实或编造数据；不得虚构个人经历；作者示例只模仿表达方式，禁止抄袭其中的内容与事实」；faithful 进一步禁止注入身份/固定开头结尾签名/语料/结构规则。

### 6.6 faithful 模式不被错误套用

- `context_snapshot.faithful_guarded=true`，`brand_segments` 全部为空、`visual_habits_text=""`、`corpus_sources=[]`、`corpus_samples=[]`；
- `style_rule_snapshots` 仅含 `LANGUAGE` 类规则；`STRUCTURE`（小标题用问题句）、平台/类型专属规则均未注入；`injections`：B 全部注入为 false（仅 facts 与 faithful 守卫），C 仅 rules=true（LANGUAGE 类）；
- B/C Prompt 快照含「忠实模式约束」且不含作者身份、固定开头 `大家好，我是阿伟`、结尾、签名、作者示例、结构化视觉习惯、博客技术终稿等内容；B/C 输出不含签名与品牌标题，仅保留素材事实表达；
- 预估阶段 warnings 与运行快照均提示「faithful 模式守卫已生效」。

### 6.7 不同平台与文章类型不互相污染

- `blog/technical` 运行的 C Prompt 与快照：仅包含博客技术终稿、`blog/technical` 视觉统计（`draft_count=1`），不含微信专属规则、观点类专属规则、公众号观点终稿/句子；
- `wechat/opinion` 运行：包含微信专属规则与观点类专属规则、公众号观点终稿，视觉统计 scope 为 `wechat/opinion`，不含博客技术终稿；
- `generic/technical` 只注入全平台通用规则，不注入微信专属/观点类专属规则（context-preview 验证）；
- 验收 10 主题的 `context_snapshot.corpus_sources` 均精准对应各自平台/文章类型（博客技术终稿 / 博客教程终稿 / 公众号观点终稿 / 公众号技术终稿），无跨平台/跨类型混用。

### 6.8 人工反馈与学习边界

- 保存反馈（最喜欢 C、更像我的表达 B/C、不喜欢句子/结构、备注）后 `feedback.favorite_variant=C`、`most_like_me=["B","C"]`、句子/结构完整入库；
- 点击「保存并加入待学习建议」生成 3 条 `StyleProposal`：`source=compare_feedback`、`status=PENDING`、`confidence=0.45`（低于自动注入阈值 0.6）、平台/文章类型绑定当前 run；`learning.rules_modified=false`；
- 未确认前规则数量与作者品牌配置逐字段不变，`context-preview.rules_text` 不包含反馈提案；重复转学习返回 `created=0` 且跳过已有同指纹待审核建议，不重复建提案；
- 人工在待审核中 `approve` 后才通过 `FeedbackService.approve_proposal` 写入/合并规则（来源 `compare_feedback`，置信度提升至 ≥0.65），此后风格上下文才包含该规则。

## 七、测试报告

| 套件 | 内容 | 结果 |
| --- | --- | --- |
| 后端新增 `backend/tests/test_style_compare.py` | 18 项：事实提取/数值核对、11 维指标、编造数值告警、人工终稿接近度、meta/estimate 不调模型与参数校验、三模式注入/Prompt 快照/Token/费用、final_draft_id 参照、API 层事实告警、重复运行 409、取消后恢复跳过成功版本、部分失败恢复只调用失败版本、全失败恢复、404、反馈保存与待学习提案审核、faithful 守卫、平台/类型隔离、10 主题多终稿验收 | 18 passed |
| 后端全量 | `TMPDIR=$(mktemp -d /tmp/mfpXXXXXX) .venv/bin/python -m pytest tests/ -q` | **507 passed, 1 skipped**（约 5 分 05 秒） |
| 后端 lint | `.venv/bin/ruff check mediaflow tests` | 通过 |
| 前端新增 `frontend/tests/styleCompare.test.tsx` | 3 项：A/B/C 对比工作台（估算/创建/三列版本/11 维对比表/差异真实/人工终稿接近度/历史记录）、未配置价格与重复运行错误提示 + 取消/恢复任务、人工反馈保存并转待学习建议（仅 PENDING 提案，不调用改规则接口） | 3 passed |
| 前端全量 | `npm run test` | **104 passed**（28 个测试文件） |
| 前端类型与构建 | `npx tsc -b`、`npm run build` | 通过 |

## 八、已知限制与说明

- 本次交付的离线验收基于 MockProvider，仅证明系统端到端能力与确定性指标正确；真实模型下的风格提升幅度需要在设置中配置真实 Provider/API Key 后运行对比，并以人工终稿接近度 + 人工反馈共同判断；
- 人工终稿接近度是确定性文本特征距离（0-100），只作辅助参考，不构成「C 更好」的充分证明；系统不允许模型自评分参与结论；
- 预计 Token 为启发式估算（CJK 约 1 token/字、其他约 4 字符/token），与实际模型 Tokenizer 可能有偏差；费用仅在配置该 `provider/model` 价格时显示，否则明确提示未配置价格；
- 反馈转学习生成的提案置信度 0.45，低于自动注入阈值 0.6，未经人工批准不会影响后续生成；批准前不会修改现有规则置信度/证据或作者品牌；
- 平台/文章类型隔离依赖已有 `FinalDraft`/`Rule` 的平台与 `article_type` 标注；未标注（`''`/`generic`）的通用终稿/规则会被视为跨平台/跨类型共享。

## 九、真实服务冒烟（HTTP）

冒烟分两部分执行：

- **8200 本机服务（`~/.mediaflow`，已配置真实模型）**：仅执行不调用模型的只读检查，避免消耗用户 API 额度——`GET /api/v1/health` 正常；`GET /api/v1/style/compare/meta` 返回 A/B/C 与默认参数（`expected_calls=3`、temperature 0.7、max_tokens 1800）；`POST /api/v1/style/compare/estimate` 返回 200，三版本注入标记正确（A 全 false，B brand=true，C brand=true）、预估 3 次调用 / 5,274 tokens，未配置价格时 `priced=false` 且提示「未配置该 provider/model 的价格，无法估算费用（只统计 Token）」；前端静态首页返回 200。
- **8201 临时实例（`MEDIAFLOW_DATA_HOME=/tmp/mf-smoke-0505`，MockProvider，独立数据目录）**：走完整真实 HTTP 链路——配置作者品牌与 2 条规则、录入 1 篇博客技术终稿、创建 A/B/C 对比 run：
  - 创建返回 200 + PENDING；同参数重复创建返回 409（`invalid_state`：「相同素材与配置的对比任务正在运行…避免重复消耗 Token」）；
  - 轮询至 SUCCESS：3 次调用、实际 4,599 tokens（A 803/374、B 1096/391、C 1523/412）、未配置价格时费用为空；三版本均为 SUCCESS 且 `prompt_snapshot` 完整；
  - `context_snapshot.injections`：A 全无注入，B brand=true，C brand/rules/corpus/visual_habits 全为 true；
  - `comparison`：pairwise `A_B/A_C/B_C` 均 `different=true`（相似度 0.46 / 0.391 / 0.491），人工终稿接近度 `C(45.4) > B(38.3) > A(30.8)`、`closer=C`，三版本编造数值均为 0；
  - 反馈保存并转学习：生成 2 条 `source=compare_feedback`、`status=PENDING`、`confidence=0.45` 的提案；再次转学习 `created=0`、`rules_modified=false`；规则总数仍为 2 条手动规则、作者品牌配置未变；
  - faithful 模式估算：`faithful_guarded=true`，B/C 不注入身份/开头/结尾/签名/终稿/视觉习惯/结构规则，C 仅注入 LANGUAGE 类规则；并修正了 faithful 下仍提示「暂无历史终稿片段，C 仅含规则与视觉习惯」的误导性告警（faithful 按设计不注入终稿），补充了对应测试断言。
