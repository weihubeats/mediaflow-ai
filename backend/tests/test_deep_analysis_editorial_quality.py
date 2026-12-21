# ruff: noqa: E501
"""deep_analysis / github_deep_dive 文章编辑质量回归（OpenIDEA 最新文章为固定样例）。

覆盖用户要求的六部分：
- 结构优化：性能/内存/架构/插件各集中一章，最后一章只负责采用判断，不跨章重复 Benchmark；
- 技术细节：删除 crate/目录名与 GitHub Topics 推导、无测试依据的设备内存推演、
  未经验证的性能因果、把理论机制写成已实现能力；保留有证据的路径与实现；
- 篇幅：优化稿相对原文压缩 15%-25%（不作为硬性字数），且不删除唯一承载事实的段落；
- 公众号风格：短段落、清晰个人判断、少量结构块、不每章总结；
- Markdown：原始库内容无反斜杠错误转义，结构块正确渲染且无 `:::` 残留；
- 不用模型自评分：全部比较基于确定性指标（问题数、重复度、事实保留、篇幅、渲染结果）。
"""

from __future__ import annotations

from mediaflow.pipeline.article_types import (
    render_article_type_guidance,
    render_outline_strategy_guidance,
    render_quality_review_guidance,
)
from mediaflow.pipeline.benchmark_research import (
    detect_architecture_overreach,
    detect_metric_confusion,
)
from mediaflow.pipeline.editorial_quality import build_editorial_quality_review
from mediaflow.pipeline.quality_regression import detect_quality_issues
from mediaflow.pipeline.technical_fact_rules import detect_technical_fact_violations
from mediaflow.publishers.formatting import render_wechat_html
from mediaflow.publishers.markdown_normalizer import normalize_markdown

# 本次回归样例：最新生成的 OpenIDEA 文章（数据库原文，未改动）
OPENIDEA_DEEP_BEFORE = """### 0.9 秒与 3.1 秒的差距

大家好，这里是小奏技术，觉得文章不错可以点个赞和关注

在 IDE 的世界里，启动速度是最容易被感知、也最影响开发体验的指标之一。OpenIDEA 的 README 中公布了一组基准测试数据，用同一个项目、同样的环境，把 OpenIDEA 与 IntelliJ IDEA 2026.2.3 放在一起做了对比。

测试项目是 freqtrade，一个 Python 项目，约 770 个文件。测试环境为 Windows 11、32 核 AMD 处理器、62 GB 内存，使用 warm caches，取 5 次运行的中位数。结果如下：

- **窗口显示时间**：OpenIDEA 为 0.9 秒，IntelliJ IDEA 为 3.1 秒，差距约 3.4 倍。
- **CPU 稳定状态（Ready）**：OpenIDEA 需要 1.1 秒，IntelliJ IDEA 需要 13.2 秒，差距约 12 倍。
- **CPU 时间直到就绪**：OpenIDEA 为 2.4 秒，IntelliJ IDEA 为 47.9 秒，差距约 20 倍。
- **退出时间**：OpenIDEA 为 0.3 秒，IntelliJ IDEA 为 5.9 秒，差距约 19.7 倍。

单看窗口显示时间，0.9 秒与 3.1 秒的差距或许只是「快」与「慢」的区别。但当视角转向「CPU 稳定状态」时，差距的性质就变了：OpenIDEA 在 1.1 秒内让 CPU 活动稳定下来，而 IntelliJ IDEA 需要 13.2 秒。这意味着，在打开项目后的头十几秒里，IntelliJ IDEA 的 CPU 仍在持续忙碌，索引、分析、插件初始化等工作占据了大量计算资源；而 OpenIDEA 在用户几乎感知不到的时间窗口内就完成了这些工作。

CPU 时间直到就绪的对比更能说明问题。2.4 秒对 47.9 秒，这个 20 倍的差距意味着，完成同样的「打开项目并进入稳定状态」的工作，IntelliJ IDEA 消耗了远更多的计算资源。对于低配设备或需要同时打开多个项目的开发者来说，这个差距会直接影响日常体验：多开几个项目，CPU 和内存的占用会迅速累积。

需要说明的是，这个对比并非完全对等。README 中明确写道：「IDEA analyses Python more deeply, so 'ready' doesn't mean the same work on both sides.」也就是说，IntelliJ IDEA 在 Python 项目上做了更深度的分析，因此「就绪」的定义在两侧并不完全相同。但测试方法是从外部观测，测量方式一致，这个前提下的数据仍然能反映出两者在启动阶段的资源消耗模式差异。

:::info
基准测试数据来自 OpenIDEA 仓库的 README 文件（`l0ng-ai/openidea`，commit `035c49b`），测试环境为 Windows 11、32 核 AMD、62 GB RAM，使用 warm caches，取 5 次运行的中位数。
:::

从设计取舍的角度看，这个差距的来源并不神秘。OpenIDEA 的核心用 Rust 实现，而 IntelliJ IDEA 基于 JVM。JVM 的启动开销、类加载、JIT 编译，以及插件系统的初始化，都是启动阶段资源消耗的大头。Rust 原生编译的二进制没有这些运行时开销，这是架构层面的差异，而不是简单的「优化做得好」或「功能少」可以解释的。

但代价也是存在的。IntelliJ IDEA 对 Python 的深度分析意味着它在功能覆盖上走得更远，而 OpenIDEA 的 README 也承认「ready」的定义在两侧并不相同。对于追求极致启动速度、日常以轻量编辑为主的开发者来说，OpenIDEA 的启动表现是实打实的优势；而对于依赖深度静态分析、需要复杂重构能力的开发者，这个对比数据并不能直接等同于「OpenIDEA 全面优于 IntelliJ IDEA」。

### 169 MB 与 2011 MB 的内存账

启动速度的差距已经让人印象深刻，但内存占用上的对比更值得展开。基准测试显示，OpenIDEA 的内存占用（USS，所有进程）为 **169 MB**，而 IntelliJ IDEA 2026.2.3 为 **2011 MB**——差距约 12 倍。空闲 CPU 占用方面，OpenIDEA 为 **4% 的一个核心**，IntelliJ IDEA 为 **7% 的一个核心**。

这个差距的实际意义需要放在具体场景中看。假设一台 16 GB 内存的笔记本电脑，系统和其他基础软件占用约 6 GB，剩下约 10 GB 可用。按 IntelliJ IDEA 的 2011 MB 占用计算，同时打开 4 个项目就会逼近内存上限，系统开始使用交换分区，整体响应随之下降。而按 OpenIDEA 的 169 MB 计算，同样 10 GB 可用内存理论上可以容纳 50 多个实例——虽然实际使用中不会真的开这么多，但「同时打开 5-6 个项目仍然流畅」与「打开 3 个项目就开始卡顿」之间的差别，对日常开发体验的影响是实质性的。

低配设备上的差异会更明显。4 GB 内存的机器上，IntelliJ IDEA 的 2011 MB 占用意味着启动后只剩约一半内存给系统和其他程序，代码补全、索引更新时的内存波动很容易触发 GC 停顿或交换。OpenIDEA 的 169 MB 则让这类设备也能保持基本流畅。

:::info
基准测试数据来自 OpenIDEA 仓库的 README 文件（`l0ng-ai/openidea`，commit `035c49b`），测试环境为 Windows 11、32 核 AMD、62 GB RAM，使用 warm caches，取 5 次运行的中位数。内存指标为 USS（Unique Set Size），统计所有进程。
:::

需要明确的是，内存差距并非单纯因为 OpenIDEA「做得更好」。IntelliJ IDEA 基于 JVM，其堆内存、元空间、JIT 编译产物、插件系统初始化，以及更深的 Python 静态分析，都会在运行时占用大量内存。OpenIDEA 的 Rust 核心直接编译为原生二进制，没有 JVM 的运行时开销，同时其插件系统采用 WebAssembly 沙箱（见第四章），插件加载和执行的资源成本也相对可控。这是架构层面的取舍，而非简单的优化程度差异。

从设计取舍的角度看，OpenIDEA 的代价在于功能覆盖的深度。README 明确写道：「IDEA analyses Python more deeply, so 'ready' doesn't mean the same work on both sides.」这意味着，在 Python 项目上，IntelliJ IDEA 做了更深度的类型推断和跨文件分析，这些工作以内存和 CPU 为代价；OpenIDEA 选择在启动阶段快速进入稳定状态，将深度分析的能力留给后续按需触发。对于依赖复杂重构和深度静态分析的开发者，这个取舍意味着需要评估 OpenIDEA 是否能满足功能需求；而对于以轻量编辑、快速启动和多项目切换为主的开发者，内存和启动速度上的优势是实打实的。

:::takeaway
**核心数据：** OpenIDEA 内存占用 169 MB（USS），IntelliJ IDEA 2026.2.3 为 2011 MB，差距约 12 倍；空闲 CPU 占用分别为 4% 和 7% 的一个核心。
:::

### Rust 内核与 60 种语言支持

前两章的数据指向同一个结论：OpenIDEA 的资源效率优势来自架构选择。README 的开头一句话概括了项目定位——「The IDE you know, rebuilt in Rust」，即保留 IntelliJ IDEA 的交互习惯，但用 Rust 作为原生内核重新实现。

:::info
**项目定位：** OpenIDEA 支持 60+ 种语言，内置编辑器、代码洞察、调试器、Git、终端、数据库和 HTTP 客户端，构建目标覆盖 macOS、Windows 和 Linux。
:::

Rust 原生编译带来的直接效果是运行时开销的消除。IntelliJ IDEA 基于 JVM，启动时需要加载类加载器、初始化堆内存、执行 JIT 预热，这些步骤在性能基准中体现为「Ready (CPU settled)」阶段长达 13.2 秒。OpenIDEA 的 Rust 核心直接编译为本地二进制，没有垃圾回收器，没有 JIT 编译阶段，内存分配在编译期就能确定大部分行为。空闲 CPU 占用 4% 对比 7%，退出耗时 0.3 秒对比 5.9 秒，都是这一架构差异的直接结果。

从仓库的 crate 结构可以看到功能模块的划分方式。`crates/ide-core` 处理共享核心逻辑，`crates/ide-analysis` 负责代码分析，`crates/ide-build` 管理构建系统，`crates/ide-agent` 则承载代理功能——包括 ACP 协议支持、原生接口和配额管理。这种按职责拆分的 crate 结构意味着各模块可以独立编译和测试，也意味着开发者可以只构建自己关心的部分。

:::opinion
**作者判断：** 60+ 种语言的支持广度是 OpenIDEA 区别于大多数 Rust 重写项目的关键。VS Code 通过 LSP 协议实现了类似的语言覆盖，但代价是依赖外部语言服务器进程，每个进程都有自己的内存和 CPU 占用。OpenIDEA 选择在内核中直接实现语言支持，这使得资源控制更精细，但也意味着每种语言的分析器都需要团队自行维护和更新。对于社区维护的项目，这是一个需要持续投入的工程负担。
:::

OpenIDEA 的 Topics 标签列出了 `dap`（调试适配器协议）、`lsp`（语言服务器协议）和 `tauri`，这揭示了技术栈的混合特征。Tauri 框架负责桌面窗口和系统交互，Rust 内核处理核心逻辑，而语言支持可能部分依赖 LSP 协议与外部分析器协作。这种混合架构在获得 Rust 性能优势的同时，保留了与现有生态的兼容性。

:::warning
**功能深度差异：** README 明确指出「IDEA analyses Python more deeply, so 'ready' doesn't mean the same work on both sides」。IntelliJ IDEA 在 Python 项目上执行更深度的类型推断和跨文件分析，这些工作以内存和 CPU 为代价。OpenIDEA 的「ready」状态代表 CPU 稳定，但不代表分析深度与 IntelliJ IDEA 等价。
:::

跨平台支持方面，OpenIDEA 在 macOS 上可以通过 Homebrew 安装（`brew install --cask l0ng-ai/tap/openidea`），Windows 和 Linux 通过 Release 页面下载。三个平台的构建目标在 README 中明确列出，没有额外的平台限制条件。

:::takeaway
**架构基础：** OpenIDEA 用 Rust 重建 IDE 内核，支持 60+ 种语言，覆盖 macOS、Windows 和 Linux。Rust 的原生编译特性（无垃圾回收、无 JIT 预热）是性能优势的根本来源。
:::

### WebAssembly 插件沙箱：扩展机制的安全边界

插件系统是 OpenIDEA 与 IntelliJ IDEA 生态差距最大的领域。README 明确列出插件可以添加的操作、补全、快速修复、工具窗口、自定义编辑器、主题、文件图标和语言支持，但执行模型完全不同：插件以沙箱化的 WebAssembly 组件形式运行，主题、图标主题和语言无需编写代码即可加载。

这个设计选择值得拆解。IntelliJ IDEA 的插件以 JVM 字节码形式加载到主进程内，插件代码与 IDE 共享堆内存，一个插件的内存泄漏或死循环会直接影响整个 IDE 的稳定性。OpenIDEA 将插件隔离在 WebAssembly 沙箱中，崩溃和资源失控被限制在插件边界内，不会波及内核进程。代价是插件与内核之间的通信必须经过序列化边界，高频调用路径（如代码补全时的逐字符查询）会引入额外开销。对于大多数 IDE 扩展场景，这个开销可以接受；但对于需要深度集成内核数据结构的复杂插件，沙箱模型可能成为性能瓶颈。

插件创建入口是 `openidea-plugin new` 命令，安装入口在 Settings › Plugins 面板。README 明确标注插件 API 仍处于预览阶段，这意味着接口可能在不发布主版本的情况下发生破坏性变更。对于计划开发插件的团队，这是采用前需要评估的风险——文档和示例可能滞后于 API 演进，社区插件生态也需要时间积累。

### 许可、安装与社区生态

OpenIDEA 采用 Apache 2.0 许可证，第三方捆绑资产在 `THIRD_PARTY_LICENSES.md` 中单独列出。README 底部明确标注：项目与 JetBrains 无隶属关系，IntelliJ IDEA 是 JetBrains s.r.o. 的商标。这意味着你可以自由使用、修改和分发这个 IDE，但需要保留原始版权声明，并且不能利用 JetBrains 的品牌暗示项目与官方存在关联。

安装方式覆盖主流平台。macOS 用户可以直接通过 Homebrew 安装：

```bash
brew install --cask l0ng-ai/tap/openidea
```

Windows 和 Linux 用户则从 GitHub Releases 页面下载对应平台的构建产物。项目同时提供官方网站和文档站点，用于分发安装包和补充说明。

社区渠道包括 Discord 服务器、QQ 群（ID `959996167`）和微信群，README 中附有后两者的二维码。贡献指引见 `CONTRIBUTING.md` 和贡献者文档。多语言 README 覆盖简体中文、土耳其语、俄语和日语，降低了非英语用户的上手门槛。

从采用决策的角度看，Apache 2.0 和开放的社区渠道降低了试错成本——你可以在个人项目中自由使用，也可以在商业产品中嵌入。但有两个因素值得在采用前评估。其一，插件 API 仍处于预览阶段（前一章已讨论），依赖插件的团队需要为接口变更预留维护预算。其二，项目仍处于快速迭代期，README 中的基准数据来自 `main` 分支的 release 构建，而非稳定版本；如果你需要可预测的行为和长期支持，建议锁定具体 commit 或版本号，而不是跟随最新发布。

综合来看，OpenIDEA 的性能优势来自 Rust 内核和沙箱化扩展模型，它的许可协议和安装路径对个人开发者足够友好，社区支持也覆盖了中英文用户群体。但插件生态的成熟度和 API 稳定性，是决定它能否从「值得关注的替代品」变为「可依赖的生产工具」的关键变量

## 参考来源

- [l0ng-ai/openidea](https://github.com/l0ng-ai/openidea)
- [l0ng-ai/openidea（README.md:1, 3, 24-36, 40-41, 43-44, 48-50, 54-59, 66-73, 75-79, 83-85, 87-89, 93-94, 106, 108）](https://github.com/l0ng-ai/openidea/blob/035c49b32905316ccde82b4c33d57bb8d2df4060/README.md#L1)
"""

# 按新规则优化后的版本（同一批事实，重新分配章节职责、删除无依据推演、压缩重复）
OPENIDEA_DEEP_AFTER = """### 0.9 秒与 3.1 秒：启动性能到底差在哪

OpenIDEA 的 README 公布了一组对比数据：同一个 freqtrade 项目，约 770 个文件，Windows 11、32 核 AMD、62 GB 内存，warm caches，取 5 次运行的中位数，对比 IntelliJ IDEA 2026.2.3。测量方式是交错运行并轮换顺序，预热轮不计入聚合，只采用同一台机器、同一电源计划并接电下的 Release 构建；数据从应用外部观测，两侧用同一套方法。

- **窗口显示时间**：OpenIDEA 0.9 秒，IntelliJ IDEA 3.1 秒。
- **CPU 稳定状态（Ready）**：1.1 秒对 13.2 秒。
- **CPU 时间直到就绪**：2.4 秒对 47.9 秒。
- **退出时间**：0.3 秒对 5.9 秒。

先别急着看倍数，先把指标定义摆清楚。

:::info
术语别混：窗口显示时间只是第一个标题匹配项目名的窗口可见；Ready 是窗口出现、必要标记满足且进程树 CPU 低于阈值并持续一段时间后的时间点；CPU 时间是累计到 Ready 的进程树 CPU 时间，不是墙钟时间；退出时间是所有相关进程退出的耗时。
:::

README 自己写了一句限定：「IDEA analyses Python more deeply, so 'ready' doesn't mean the same work on both sides.」也就是说，两侧的「就绪」口径并不完全对等，IntelliJ IDEA 在 Python 项目上做了更深的分析。Ready 只代表 CPU 活动稳定下来，不等于索引、分析、插件初始化全部完成；把它当成「双方完成了同样工作」的证明就会读错。

因此这组数据能说明的是：在这个指定项目、环境和口径下，OpenIDEA 从启动到进入 CPU 稳定状态更快、累计 CPU 时间更少；它不能推出「OpenIDEA 在所有项目上全面优于 IntelliJ IDEA」。README 没有给出分项测量，不能据此把差距全部归因于某种语言或运行时，也没有说明这些结论换到更大项目或冷缓存时是否成立。

我的判断是：启动数据最值得看的是 Ready 与 CPU 时间这两个口径，而不是单看窗口出现的倍速；如果你在意的是打开项目后多久能顺畅工作，这两个指标比窗口显示时间更有参考价值，但也必须连同上面的口径限定一起读。

Ready 快，不等于分析更深。

还有一个测量细节值得注意：数据只覆盖 warm caches 条件下的单次启动到就绪，冷索引、大型 monorepo 或同时加载多个项目都不在这组实验里，把它外推到「所有场景都更快」会超出证据范围。README 也没有给出各阶段的 CPU 分解，因此不能判断 Ready 的差距具体来自启动加载、插件初始化还是语言分析，更不能替它补上因果解释。

### 169 MB 与 2011 MB：内存数据与边界

同一组基准测试里，OpenIDEA 的内存占用（USS，所有进程）为 **169 MB**，IntelliJ IDEA 2026.2.3 为 **2011 MB**；空闲 CPU 占用分别是 **4%** 和 **7%** 的一个核心。测试条件与上一章相同（同一项目、同一机器、warm caches、5 次运行中位数），USS 按启动关联的全部进程求和，包含 WebView2/WebKit、jdtls、language server 与 JVM 等进程。

这里最容易被误读。

这些数字的边界要说清楚。USS 是全部相关进程之和，不是单进程内存；空闲 CPU 也只覆盖 Ready 之后的一段空闲窗口，不代表启动或索引阶段的 CPU 消耗。README 只测了单次启动场景，未给出同时打开多个项目或 4 GB/16 GB 设备的实测数据，不能据此线性推算多开数量与低配设备是否流畅。

为什么不能直接乘？多开项目时，每个实例的语言服务器、索引缓存、文件监视可能变化，操作系统还会共享页缓存与内存回收策略；这些共享与竞争关系 README 都没有测量。换成小内存设备也一样，内存压力和交换行为取决于系统与其他程序，不是用单个实例的 USS 做一次除法就能得出。

对于资料量、插件和索引规模不同的项目，内存占用也会变化；要在自己的项目上判断，只能实际测量。README 没有拆分内存差距的原因，也不能据此把 USS 差异归因于语言或架构。若要分析原因，需要具体到各进程的内存构成和实现，而不是拿一个总数做因果解释。

怎么把这两个数字用在自己的判断里？可以先记录本机打开目标项目后的进程树内存与空闲 CPU，再对比同一套指标；如果只关心能否同时开几个项目，应该实际交替打开并观察系统交换与响应，而不是用除法估算。对于长期开着多个仓库的开发者，更该核对的是索引规模、语言服务器数量与缓存清理策略，这些都比一个静态倍数更接近日常体验。

:::warning
这里保留一个明确判断：单看 169 MB 与 2011 MB，能确认的是这一次测试场景下的资源差异，不是普遍承诺；换成多开、低配设备或其他项目，需要重新实测。
:::

所以，169 MB 只能代表这一次测试。

### Rust 内核与可见的模块边界

README 的开头一句话概括了项目定位——「The IDE you know, rebuilt in Rust」，项目支持 60+ 种语言，内置编辑器、代码洞察、调试器、Git、终端、数据库和 HTTP 客户端，构建目标覆盖 macOS、Windows 和 Linux。README 说明项目与 JetBrains 无隶属关系，IntelliJ IDEA 是 JetBrains 的商标；这些属于项目自述与法律声明，不是实现细节。

仓库里能看到 `crates/ide-core`、`crates/ide-agent` 等目录，但 README 没有逐一说明它们各自负责什么，不能据此推断模块功能、调用链或性能收益。文章只引用能从仓库确认的结构与路径，不凭目录名补写实现；确实需要解释模块职责时，应当回到源码文件和函数本身，给出具体文件、调用关系与摘录。

目录名不是实现证据。

一个可以核对的文件是 `THIRD_PARTY_LICENSES.md`：第三方捆绑资产单独列出，说明项目把自身代码与第三方资产分开处理。README 还提到调试与语言支持能力，但没有说明每种语言的实现方式；仅凭 README 或仓库目录，目前无法确认语言支持是内置解析器还是依赖外部协议进程，这需要继续读对应源码才能判断。

我的判断是：对这类重写项目，定位与语言数量只是入口信息，读者真正该核对的是具体能力由哪一段源码实现、边界在哪里。没有读到实现之前，宁可把「Rust 内核带来什么收益」写成待验证问题，也不要拿目录名和语言清单去补写架构故事。

另外，README 的定位句和功能列表能回答的是「项目想成为什么」，不能自动回答「已经实现到什么程度」。例如内置编辑器、调试器、数据库客户端等条目，究竟是完整实现还是部分能力，需要逐项对照源码、发布说明与可运行构建；文章在没有这些证据时，只把它们写成 README 声称的项目能力，不能把它们升级为已验证的产品结论。

### 插件机制与生态边界

插件系统是 OpenIDEA 与 IntelliJ IDEA 生态差距最明显的地方。README 列出的插件扩展点包括操作、补全、快速修复、工具窗口、自定义编辑器、主题、文件图标和语言支持；插件以沙箱化的 WebAssembly 组件形式运行，主题、图标主题和语言无需编写代码即可加载。

扩展点多，不等于生态成熟。

需要克制的是，README 只说明插件运行形态与扩展点，没有给出隔离强度、崩溃边界或资源开销的测试数据；沙箱是架构选择，不能把隔离形态当成安全保证或性能结论。跨边界通信是否影响高频调用、影响多大，同样需要实现或实测证据，目前只能作为一个待核对的问题。

README 同样标注插件 API 仍处于预览阶段，接口可能在不发布主版本的情况下变化。对计划开发插件的团队来说，这意味着要预留适配成本：文档、示例和第三方插件都可能滞后于接口演进，生态是否成熟也要看后续维护，而不是看扩展点数量。

生态方面，项目提供 `openidea-plugin new` 创建入口，安装入口在 Settings › Plugins；README 没有给出第三方插件数量或成熟度数据，不能补写生态规模。许可为 Apache 2.0，第三方资产见 `THIRD_PARTY_LICENSES.md`；安装方式覆盖 macOS（`brew install --cask l0ng-ai/tap/openidea`）以及 Windows/Linux 的 GitHub Releases。社区渠道包括 Discord、QQ 群和微信群，贡献指引见 `CONTRIBUTING.md`。

```bash
brew install --cask l0ng-ai/tap/openidea
```

我的判断是：插件 API 还在预览期、生态数据又缺失时，更适合个人开发者先试水和小范围验证，不宜让团队把关键工作流押在插件生态上；等接口稳定、出现可参考的第三方插件后再评估集成成本更稳。

如果你确实打算写插件，比较稳妥的检查顺序是：先按 README 用 `openidea-plugin new` 建一个最小插件，确认创建、加载、调试链路能跑通；再挑一个你真正需要的扩展点做小样，记录接口兼容与调试体验；最后再评估是否值得投入团队人力。这里没有现成的生态数量或性能数据，任何结论都应来自你自己的验证，而不是从扩展点列表直接推导生态成熟度。

### 谁适合先试，谁先等等

我的判断是：如果把启动速度和内存占用当作日常主要痛点，平时以轻量编辑、多项目切换为主，OpenIDEA 值得先小范围试；如果团队依赖 IntelliJ IDEA 的深度 Python 静态分析和复杂重构，或者现在就要求稳定的插件生态与成熟第三方扩展，先等等更稳。

适合谁，从来取决于你的痛点。

采用前建议核对三件事：一是插件 API 仍在预览阶段，依赖插件的工作流要预留接口变更成本；二是仓库还没有稳定的长期发布节奏与可预测支持，最好锁定具体 commit 或版本号再试；三是拿自己最常用的真实项目跑一轮，用同一台机器和同一套测试条件自行核对启动、内存与语言分析深度，而不是直接套用 README 里的数据。

还有一个容易被忽略的前提：本文引用的是项目自述与单次基准场景，测试项目、缓存状态和对比对象都很具体。如果你的项目规模、语言组合或工作方式差别很大，最可靠的做法是复现一次同类测量，再决定要不要切换；别人的数字只能作为起点，不能替代你自己的验证。

我的结论是：OpenIDEA 的启动与内存数据有明确出处和口径，但只覆盖特定项目与测试条件；它值不值得采用，取决于你更看重启动效率，还是更看重 Python 深度分析与插件生态的成熟度。就目前证据看，它更像一个值得跟进和试用的候选，而不是已经可以全面替换成熟 IDE 的答案。

哪些人现在不必考虑？已经深度绑定成熟 IDE 的团队，尤其是依赖复杂重构、插件市场和长期支持承诺的团队，迁移成本往往高于启动速度带来的收益；只是偶尔写脚本、并不在意打开项目耗时的人，也没有必要为了一个基准数字更换工具。把采用判断落到自己的使用频率和痛点强度上，比追逐单个指标更实际。

## 参考来源

- [l0ng-ai/openidea](https://github.com/l0ng-ai/openidea)
- [l0ng-ai/openidea（README.md:1, 3, 24-36, 40-41, 43-44, 48-50, 54-59, 66-73, 75-79, 83-85, 87-89, 93-94, 106, 108）](https://github.com/l0ng-ai/openidea/blob/035c49b32905316ccde82b4c33d57bb8d2df4060/README.md#L1)
"""

# 与文章事实清单对应的确定性事实（不依赖模型自评分；用于事实保留度比较）
OPENIDEA_DEEP_FACTS = [
    {
        "fact_id": "fact-1",
        "fact_text": "窗口显示时间 OpenIDEA 0.9 秒，IntelliJ IDEA 3.1 秒",
        "verification_status": "VERIFIED",
    },
    {
        "fact_id": "fact-2",
        "fact_text": "CPU Ready OpenIDEA 1.1 秒，IntelliJ IDEA 13.2 秒",
        "verification_status": "VERIFIED",
    },
    {
        "fact_id": "fact-3",
        "fact_text": "CPU 时间直到就绪 OpenIDEA 2.4 秒，IntelliJ IDEA 47.9 秒",
        "verification_status": "VERIFIED",
    },
    {
        "fact_id": "fact-4",
        "fact_text": "退出时间 OpenIDEA 0.3 秒，IntelliJ IDEA 5.9 秒",
        "verification_status": "VERIFIED",
    },
    {
        "fact_id": "fact-5",
        "fact_text": "内存 USS OpenIDEA 169 MB，IntelliJ IDEA 2011 MB",
        "verification_status": "VERIFIED",
    },
    {
        "fact_id": "fact-6",
        "fact_text": "空闲 CPU 占用 OpenIDEA 4%，IntelliJ IDEA 7%",
        "verification_status": "VERIFIED",
    },
    {
        "fact_id": "fact-7",
        "fact_text": "支持 60+ 种语言，构建目标覆盖 macOS、Windows 和 Linux",
        "verification_status": "VERIFIED",
    },
    {
        "fact_id": "fact-8",
        "fact_text": "采用 Apache 2.0 许可证",
        "verification_status": "VERIFIED",
    },
    {
        "fact_id": "fact-9",
        "fact_text": "插件 API 仍处于预览阶段",
        "verification_status": "VERIFIED",
    },
]


def _deep_review(article: str) -> dict:
    return build_editorial_quality_review(
        article,
        article_type="deep_analysis",
        facts=OPENIDEA_DEEP_FACTS,
        claims=[],
    )


def _issue_types(report: dict) -> set[str]:
    return {
        str(item.get("issue_type") or "")
        for item in (report.get("deep_analysis_editorial") or {}).get("issues") or []
    }


def test_original_openidea_article_exposes_structure_and_inference_problems():
    report = _deep_review(OPENIDEA_DEEP_BEFORE)
    deep = report["deep_analysis_editorial"]
    assert deep["applicable"] is True
    assert deep["ok"] is False
    types = _issue_types(report)
    # 结构：主题分散、Benchmark 重复、段落重复、结构块过密、每章总结、最后一章混杂
    assert {
        "deep_topic_scattered",
        "deep_benchmark_repeated_across_sections",
        "deep_duplicate_benchmark_context",
        "deep_structure_blocks_overused",
        "deep_section_block_density",
        "deep_section_summary_overuse",
        "deep_final_chapter_mixed_scope",
    } <= types
    # 技术细节：crate 推导、Topics 推导、设备内存推演、无依据因果、理论机制误读
    assert "deep_unsupported_inference" in types
    assert "deep_crate_inventory" in types

    topics = deep["topic_concentration"]
    scattered = {
        topic for topic, item in topics.items()
        if len(set(item["primary"] + item["secondary"])) >= 2
    }
    assert {"performance", "architecture", "plugin"} <= scattered
    assert topics["memory"]["primary"] == ["169 MB 与 2011 MB 的内存账"]

    assert deep["metrics"]["structure_blocks"] == 7
    assert deep["metrics"]["summary_sections"] >= 3
    assert deep["metrics"]["repeated_benchmark_tokens"] >= 2
    assert deep["metrics"]["final_chapter_scope_only_adoption"] is False
    assert deep["metrics"]["unsupported_inference_issues"] >= 8

    # 底层确定性检测器也能直接命中本样例的核心错误
    violations = detect_technical_fact_violations(OPENIDEA_DEEP_BEFORE, OPENIDEA_DEEP_FACTS)
    rules = {item["rule"] for item in violations}
    assert "runtime_memory_allocation_misinterpretation" in rules
    assert "low_spec_device_memory_inference" in rules
    assert "device_memory_extrapolation" in rules
    assert "unsupported_performance_causality_direct_result" in rules
    assert "runtime_overhead_attribution" in rules
    assert "sandbox_resource_cost_claim" in rules
    assert "sandbox_security_guarantee_without_evidence" in rules
    assert "topics_as_architecture_evidence" in rules
    arch_rules = {item["rule"] for item in detect_architecture_overreach(OPENIDEA_DEEP_BEFORE)}
    assert "crate_name_as_function" in arch_rules
    quality_codes = {item["code"] for item in detect_quality_issues(OPENIDEA_DEEP_BEFORE, OPENIDEA_DEEP_FACTS)}
    assert "low_spec_device_memory_inference" in quality_codes
    assert "topics_as_architecture_evidence" in quality_codes


def test_optimized_openidea_article_is_clean_on_deep_editorial_checks():
    report = _deep_review(OPENIDEA_DEEP_AFTER)
    deep = report["deep_analysis_editorial"]
    assert deep["applicable"] is True
    assert deep["issues"] == [], deep["issues"]
    assert deep["ok"] is True
    assert deep["metrics"]["topic_scatter_issues"] == 0
    assert deep["metrics"]["repeated_benchmark_tokens"] <= 1
    assert deep["metrics"]["unsupported_inference_issues"] == 0
    assert 1 <= deep["metrics"]["structure_blocks"] <= 4
    assert deep["metrics"]["summary_sections"] <= 1
    assert deep["metrics"]["final_chapter_scope_only_adoption"] is True
    assert deep["metrics"]["final_chapter_adoption_present"] is True

    # 优化稿不再命中任何技术事实/架构过度推断检测
    assert detect_technical_fact_violations(OPENIDEA_DEEP_AFTER, OPENIDEA_DEEP_FACTS) == []
    assert detect_architecture_overreach(OPENIDEA_DEEP_AFTER) == []
    assert detect_metric_confusion(OPENIDEA_DEEP_AFTER) == []


def test_before_after_comparison_is_deterministic_not_model_self_score():
    before = _deep_review(OPENIDEA_DEEP_BEFORE)
    after = _deep_review(OPENIDEA_DEEP_AFTER)
    before_deep = before["deep_analysis_editorial"]
    after_deep = after["deep_analysis_editorial"]

    # 独立指标：事实准确性（事实保留）、推断边界、重复比例、篇幅、信息完整度
    assert before_deep["fact_retention"]["ratio"] >= 0.99
    assert after_deep["fact_retention"]["ratio"] == 1.0
    assert after_deep["fact_retention"]["missing_fact_ids"] == []
    assert after_deep["metrics"]["unsupported_inference_issues"] < before_deep["metrics"]["unsupported_inference_issues"]
    assert after_deep["metrics"]["topic_scatter_issues"] < before_deep["metrics"]["topic_scatter_issues"]
    assert after_deep["metrics"]["repeated_benchmark_tokens"] < before_deep["metrics"]["repeated_benchmark_tokens"]
    assert after_deep["compression"]["content_chars"] < before_deep["compression"]["content_chars"]
    assert after_deep["score"] > before_deep["score"]
    assert after["overall_score"] > before["overall_score"]
    assert after["chapter_repetition_degree"] <= before["chapter_repetition_degree"]

    # 篇幅：默认压缩 15%-25%（不硬性要求，但优化稿应落在合理区间）
    ratio = after_deep["compression"]["content_chars"] / before_deep["compression"]["content_chars"]
    assert 0.72 <= ratio <= 0.88, ratio

    # 技术信息完整度：关键源码/配置路径与代码、命令行保留
    for token in ("crates/ide-core", "THIRD_PARTY_LICENSES.md", "CONTRIBUTING.md"):
        assert token in OPENIDEA_DEEP_AFTER
    assert "```bash" in OPENIDEA_DEEP_AFTER
    assert "`brew install --cask l0ng-ai/tap/openidea`" in OPENIDEA_DEEP_AFTER

    # 作者风格：保留清晰判断与短段落，未变成研究报告体或营销软文
    before_style = before_deep["style"]
    after_style = after_deep["style"]
    assert after_style["explicit_judgment_count"] >= 1
    assert after_style["marketing_term_count"] == 0
    assert after_style["short_paragraph_ratio"] >= before_style["short_paragraph_ratio"]
    assert after_style["max_paragraph_chars"] <= before_style["max_paragraph_chars"]


def test_markdown_normalization_and_wechat_rendering_preserve_semantics():
    for article in (OPENIDEA_DEEP_BEFORE, OPENIDEA_DEEP_AFTER):
        result = normalize_markdown(article)
        assert result.issues == []
        assert result.changed is False
        assert not any(change.kind.endswith("_escape") for change in result.changes)
        assert "\\###" not in result.normalized and "\\*\\*" not in result.normalized

        html = render_wechat_html(result.normalized)
        assert ":::" not in html
        assert "<code" in html
        if article is OPENIDEA_DEEP_BEFORE:
            assert "<pre" in html
        assert 'href="https://github.com/l0ng-ai/openidea"' in html

    before_html = render_wechat_html(OPENIDEA_DEEP_BEFORE)
    assert before_html.count("data-mf-block") >= 1
    for block_type in ("info", "takeaway", "opinion", "warning"):
        assert f"data-mf-block=\"{block_type}\"" in before_html
    assert "info、warning、takeaway" not in before_html

    after_html = render_wechat_html(OPENIDEA_DEEP_AFTER)
    assert 'data-mf-block="warning"' in after_html
    assert "`" not in after_html
    assert "Apache 2.0" in after_html


def test_prompt_guidance_encodes_deep_analysis_structure_and_boundaries():
    review_guidance = render_quality_review_guidance("deep_analysis")
    outline_guidance = render_outline_strategy_guidance("deep_analysis")
    type_guidance = render_article_type_guidance("deep_analysis")
    combined = review_guidance + "\n" + outline_guidance + "\n" + type_guidance
    for phrase in (
        "集中在一个章节",
        "同一组 Benchmark",
        "最后一章只负责采用判断",
        "crate/目录名或 GitHub Topics",
        "低配设备内存推演",
        "结构块",
    ):
        assert phrase in combined, phrase


def test_token_budget_rule_for_deep_prompts_keeps_existing_render_contract():
    # 写作 Prompt 的类型指导不应无限膨胀（既有测试约束：写作 prompt 长度有上限）
    review_guidance = render_quality_review_guidance("deep_analysis")
    assert len(review_guidance) < 4000
    assert "article_type_mismatch" in review_guidance
