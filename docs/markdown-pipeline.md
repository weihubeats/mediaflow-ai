# Markdown 内容处理、渲染与发布链路

## 四层模型

统一实现位于 `backend/mediaflow/markdown/`：

1. `ModelRawOutput`：模型原始输出，不直接进入存储或渲染。
2. `NormalizedMarkdown`：标准 Markdown 存储形态；只修复明确错误的转义与重复参考来源，
   不修改合法 Markdown，不新增反斜杠；重复规范化保持幂等。
3. `RenderedArticle`：统一渲染器（`ArticleRenderer` / `format_for_platform`）产物，
   编辑器预览、发布中心预览与平台发布共用同一份 HTML / 纯文本。
4. `PublicationMarkdown`：平台发布层产物；支持的扩展块由统一 AST 渲染为平台结构，
   不支持的扩展块或未闭合块在发布前报错阻断，公众号正文不出现原始 `:::` 语法。

## Transformer 与校验

- `parse_markdown_ast()` 使用 `markdown-it-py` 解析标准 Markdown，生成包含
  `heading / paragraph / list / table / code_block / blockquote / link / image /
  extension_block / hr` 的统一 AST，所有节点带原始行号。
- 扩展块 `:::callout type="..." / :::important / :::opinion / :::info / :::warning /
  :::takeaway` 使用同一扫描器处理嵌套、代码围栏跳过与闭合状态，内部正文递归解析。
- `validate_markdown_ast()` 校验标题层级（正文从 H2 开始、禁止 H1、禁止重复主标题、
  禁止跳级、空标题）、表格真实列数、未闭合代码围栏、畸形链接/图片、未闭合/不支持
  扩展块与 `fact_id` / `evidence_id` / `ev-xxx` 内部标识泄漏。
- `validate_markdown_structure()` 与 `analyze_markdown()` 已合并 AST 校验；渲染预览、
  发布预览、真实平台发布、质量门禁与本地导出共用这份错误报告。

## 存储与导出

- 生成管线在草稿组装、编辑修订、质量修复、FinalArticle 派生与文章落库前统一规范化。
- 数据库保存标准 Markdown；编辑器加载原样正文；`/render/preview`、`/publish/preview`
  与平台发布读取同一份规范化结果。
- Markdown 导出保留同一份标准 Markdown（含受支持的扩展块语法）；无法解析、未闭合/
  不支持的扩展块或内部标识泄漏会在导出前报错。
