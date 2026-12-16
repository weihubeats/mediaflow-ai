# 结构化文章排版块与公众号组件（Prompt 02）

## 一、语法规范

扩展容器语法使用 `:::` 围栏，起始行声明块类型，结束行固定为 `:::`（可带最多 3 个前导空格）：

```markdown
:::callout type="important"
这里是需要特别注意的内容。
:::

:::opinion
这是作者自己的分析和判断。
:::

:::info
这里展示背景信息或补充说明。
:::

:::warning
这里展示风险和限制条件。
:::

:::takeaway
这里展示文章中最重要的数据结论。
:::
```

解析规则（后端 `publishers/formatting.py` `parse_markdown`，前端 `lib/blocks.ts` `splitMarkdownBlocks` 同构）：

| 块类型 | 起始行 | 变体 key | 展示标题 |
| --- | --- | --- | --- |
| 重点提示 | `:::callout type="important"` 或 `:::important` | `important` | 重点提示 |
| 作者观点 | `:::opinion` | `opinion` | 作者观点 |
| 信息卡片 | `:::info` | `info` | 信息卡片 |
| 风险提示 | `:::warning` | `warning` | 风险提示 |
| 数据结论 | `:::takeaway` | `takeaway` | 数据结论 |

- **多行内容**：起始行与结束行之间全部属于块内容，按普通 Markdown 递归解析。
- **块内 Markdown**：支持段落、加粗/斜体/删除线/行内码、链接、图片、无序/有序列表、引用、代码块、表格。
- **代码围栏保护**：` ``` ` / `~~~` 代码块中的 `:::` 字符不会误判为结束围栏（支持嵌套块计数）。
- **白名单**：块类型只接受以上五种；`callout` 的 `type` 缺失或不在白名单 → 安全降级为普通内容，保留正文，并产生 warning。
- **不解析任意 HTML**：所有正文经 `inline_html` 转义；`<script>`、`<iframe>`、事件属性、`javascript:`/`data:` 协议链接不会成为可执行 HTML。
- **未闭合块**：不吞掉后续内容，起始行按普通文本保留，后续标题/列表照常解析，并产生 warning。
- **Markdown 导出**：原样保留 `:::` 扩展语法（`format_for_platform("local_markdown")` / `render.markdown` 不重写原文），普通 Markdown 编辑器仍可读。

## 二、主题与平台渲染

五种主题（`default` / `clean` / `serif` / `magazine` / `minimal`）均支持全部块类型，视觉差异由 `themes.block_style(theme, variant)` 生成：

| 主题 | 左边框 | 圆角 | 内边距 | 背景 | 标题层次 |
| --- | --- | --- | --- | --- | --- |
| default | 4px 变体色 | 8px | 12px 16px | 变体浅底 | 15px / 700 |
| clean | 3px + 三边 1px 细边 | 0px | 10px 14px | 画布白 | 14px / 600 |
| serif | 2px 变体色 | 4px | 14px 18px | 暖色 quote_bg + 衬线字体 | 16px / 700 |
| magazine | 6px 变体色 | 0px | 14px 18px | 变体浅底、标题字距 1px | 16px / 800 |
| minimal | 2px + 三边 1px 细边 | 0px | 8px 12px | 透明 | 14px / 600 |

- **微信公众号**：`mode=wechat` 输出 `<section data-mf-block="important" style="...">` 内联 CSS（背景色、左边框、圆角、内边距、标题字号/颜色），不依赖 class。
- **知乎**：内联样式输出（与公众号同源样式）。
- **WordPress**：语义化结构 `<aside class="mf-block mf-block-important" data-block="important" role="note"><p class="mf-block-title">…</p><div class="mf-block-body">…</div></aside>`；视觉由站点主题决定，预览文档注入 `.mf-wp .mf-block-*` 样式用于预览。
- **通用 HTML**：独立 `<style>` 中的 `aside.mf-block-*` CSS（`block_doc_css(theme)`），不写内联样式。
- **X / 小红书**：纯文本降级为 `【重点提示】` 等标签行 + 内容，无 `:::` 或 Markdown 标记；`capabilities.supports.structured_blocks=false` 并在 `degradations` 说明。

渲染示例（`default` 主题，公众号内联）：

```html
<section data-mf-block="important" style="margin:18px 0;padding:12px 16px;background:#fffbeb;border-left:4px solid #f59e0b;border-radius:8px;...">
  <p style="margin:0 0 8px;color:#b45309;font-size:15px;font-weight:700;...">重点提示</p>
  <section style="..."><p style="...">这里是需要特别注意的内容。</p></section>
</section>
```

通用文档示例：

```html
<style>aside.mf-block-important{margin:18px 0;padding:12px 16px;background:#fffbeb;border-left:4px solid #f59e0b;...}</style>
<aside class="mf-block mf-block-important" data-block="important" role="note">
  <p class="mf-block-title">重点提示</p>
  <div class="mf-block-body"><p>这里是需要特别注意的内容。</p></div>
</aside>
```

## 三、前端交互

- **插入按钮**：编辑器工具栏新增五个图标按钮（重点提示 / 作者观点 / 信息卡片 / 风险提示 / 数据结论，`data-testid="insert-block-*"`），点击调用 CodeMirror 命令 `insertBlock(variant)`，把合法 `:::` 语法插入 Markdown 原文（有选区时用选区文本作为块内容并选中占位内容方便直接改），不操作 iframe。
- **语法高亮 / 块识别**：CodeMirror 行装饰为起始围栏、块内正文、结束围栏着色（五种变体不同颜色与底色），代码围栏内的 `:::` 不参与高亮。
- **MarkdownPreview**：也支持五种块渲染为 `.mf-block-*` 卡片（含标题与块内 Markdown），整体经 DOMPurify 消毒；`lib/render.ts` 导出块常量并兼容 `/render/catalog` 的 `blocks` 目录（缺失时回退 `FALLBACK_BLOCKS`）。
- **AI 约束**：`article.j2` / `technical.j2` 要求只在有价值处使用、整篇最多 2-4 处、禁止每段套卡片、观点区分素材事实、风险需有依据、禁止把普通段落包装成重点块；`deai.j2` / `faithful.j2` 要求 `:::` 结构与类型原样保留；`quality_review.j2` 检查滥用与未闭合块。以上模板已同步到数据库覆盖层。

## 四、修改文件

- 后端：`publishers/themes.py`、`publishers/formatting.py`、`publishers/renderers.py`、`prompts/{article,technical,faithful,deai,quality_review}.j2`
- 前端：`lib/blocks.ts`（新增）、`lib/render.ts`、`lib/types.ts`、`components/markdown/MarkdownPreview.tsx`、`components/editor/EditorToolbar.tsx`、`editor/codemirror.ts`、`index.css`
- 测试：`backend/tests/test_structured_blocks.py`（14 项）、`frontend/tests/structuredBlocks.test.tsx`（6 项）

## 五、测试报告

后端新增 14 项覆盖：五种块解析、多行内容、块内代码/列表/引用、代码围栏内 `:::`、嵌套解析、未闭合安全降级与后续标题保留、不支持块降级告警、XSS/属性注入/`javascript:` 协议、五主题样式差异与可见正文一致、公众号内联样式、通用独立 CSS、WordPress 语义化与降级声明、X/小红书纯文本降级、Markdown 导出保留语法、编辑器/发布中心同源、块内图片/链接收集、提示词约束。

前端新增 6 项覆盖：语法片段生成与围栏识别、多行/代码围栏/未闭合解析、MarkdownPreview 五块渲染、XSS 消毒、工具栏五按钮插入命令。

- 后端全量：481 passed, 1 skipped（新增 14 项；`test_sources_api.py::test_source_fetch_task_cancel_and_retry` 在并发全量下偶发失败，单独重跑通过，与本次改动无关）
- 前端全量：24 文件 / 91 项通过，`tsc -b` 与 `vite build` 通过
- `ruff check mediaflow tests`：All checks passed
