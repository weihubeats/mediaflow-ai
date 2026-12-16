# 统一文章渲染链路验收报告（Prompt 04：编辑器与平台最终排版一致性）

日期：2026-12-16

## 一、渲染架构

```
Markdown + 标题 + 目标平台 + 主题配置 + 作者品牌 + 图片资源映射(image_map)
        │
        ▼  POST /api/v1/render/preview（不写文章，纯渲染）
ArticleRenderer（publishers/renderers.py，统一接口）
  ├─ GenericRenderer     → generic   format=document_html  html_mode=document
  ├─ WeChatRenderer      → wechat    format=wechat_html    html_mode=inline_html
  ├─ ZhihuRenderer       → zhihu     format=manual_text    html_mode=inline_html
  ├─ WordPressRenderer   → wordpress format=wordpress_html html_mode=semantic_html
  ├─ XRenderer           → x         format=plain_text     html_mode=plain_text
  └─ XiaohongshuRenderer → xiaohongshu format=manual_text  html_mode=plain_text
        │
        ▼  同一套 parse_markdown / render_blocks_html / themes
RenderResult {
  preview_html   // 预览文档（iframe srcDoc，直接内嵌 platform_html）
  platform_html  // 平台可发布 / 可复制 HTML（纯文本平台为空，不伪装）
  text           // 纯文本降级（去掉 Markdown 标记，保留结构）
  markdown       // 原文（永不因主题/平台变化）
  capabilities / degradations / theme / theme_source / images / links
}
```

- **单一渲染入口**：所有平台差异收敛到 `ArticleRenderer` 子类，底层统一走
  `publishers/formatting.py` 的 `parse_markdown` 与 `format_for_platform`。
- **提交给渲染器的输入**：Markdown、标题、目标平台、主题（`theme`）、作者品牌配置
  （`author_brand`，未传主题时按「请求 author_brand.default_theme > settings 中作者品牌
  default_theme > default」解析并回传 `theme_source`）、图片资源映射（`image_map`，
  将本地 `/files/...` 替换为展示/发布地址，并回传 `images[].src`）。
- **编辑器链路**：`EditorRenderPreviewPanel` → `ArticleRendererPreview` →
  `useRenderPreview` → `POST /api/v1/render/preview` → `preview_html` 放入
  `RenderDocumentFrame` 的 `iframe srcdoc`（`sandbox=""`）。
  工具栏提供：目标平台切换、主题切换、桌面/窄屏（375px）切换、公众号阅读效果一键预览、
  一键恢复默认主题。主题/平台/宽度只写入 `stores/render.ts` 的渲染偏好，绝不触发文章保存。
- **发布中心链路**：`PublishService.preview` 同样调用 `get_renderer(platform).render(...)`，
  返回 `html / platform_html / preview_html / text / degradations / theme`；`PublishPage`
  用同一个 `RenderDocumentFrame` 展示 `preview_html`，复制到公众号/知乎/WordPress 时直接
  使用后端返回的 `html/platform_html` 与 `text`，不再从展示 DOM 的 `innerHTML` 反序列化。
- **共享偏好**：编辑器与发布中心共用 `useRenderStore` 的 `theme`，编辑器选中的主题会带到
  发布中心预览请求（`options.theme`）。

## 二、平台差异与降级

| 平台 | 输出形态 | 标题/引用/代码/表格/图片 | 放弃或降级（显式声明） |
| --- | --- | --- | --- |
| Generic 通用 | 完整独立 HTML 文档 | 全支持，带完整 `<style>` 文档样式 | 无 |
| 微信公众号 | 内联样式 `<section id="mediaflow-wechat-content">` | 全支持（内联样式写入每个标签） | 平台剥离 class/自定义 CSS，字体回退系统字体；外链可能不可点击；悬停/动画/无障碍标签不保留 |
| 知乎 | 内联样式 `<section id="mediaflow-zhihu-content">` | 全支持 | 平台覆盖字体与背景，仅保留字号/行距/颜色近似；外链转链接卡片；无直接发布 API，仅复制富文本 |
| WordPress | 语义化 class（`mf-wp` + `h2/p/blockquote...`） | 全支持 | 只发送语义化 class，样式由站点主题决定，预览 CSS 不随文章发送；安全插件可能过滤内联样式 |
| X / Twitter | 纯文本 | 标题/表格/代码/引用降级为顺序文本；`platform_html=""` | 标题层级、表格、代码块、引用样式不支持；图片不随文本发送；单条加权 280 上限，超限只可拆推文串 |
| 小红书 | 纯文本 | 仅纯文本与图片位说明 | 标题/表格/代码块降级为文本行；需手动上传图片；无发布 API |

平台能力通过 `/api/v1/render/catalog` 的 `capabilities.supports`（如 X 的 `headings=false`、
`inline_styles=false`）与 `degradations` 暴露，编辑器与发布中心在预览上方直接展示降级说明。

## 三、视觉验收结果

验收样本（同一份 Markdown）：二级标题、加粗/斜体/删除线/行内码/链接、引用块、Python 代码块、
两列表格、无序/有序列表、本地图片（映射为资源 URL）、分隔线、收尾段落。

- 视觉对比页：`docs/render-visual-acceptance.html`（由真实 `/api/v1/render/preview` 同源产物生成，
  5 个主题 × 微信公众号 + 5 个平台并排展示）。
- **主题切换**：default / clean / serif / magazine / minimal 五种主题下标题字号、标题装饰
  （绿色竖条 / 下划线 / 纯文本）、正文行距、引用底色与强调色、代码块配色均按主题生效；
  去标签后的可见正文文本与纯文本输出在 5 个主题下完全一致（自动化断言 `strip_tags(html)` 唯一）。
- **公众号一致性**：编辑器预览 iframe 的 `srcdoc` 内嵌的正是平台 `platform_html`，复制到公众号
  时写入剪贴板的 `text/html` 经单测断言与后端 `html` 字符串逐字相等（不是 iframe 外层 DOM）。
- **桌面/窄屏与公众号阅读效果**：切到「窄屏」或点击「公众号阅读效果」后渲染为 375px 手机框
  （`data-viewport="mobile"`），切回「桌面」恢复宽版预览；主题与平台切换不改变正文。
- **平台降级可见**：切到微信公众号/知乎等出现琥珀色降级说明条；X 平台预览为纯文本文档且
  不输出富文本 HTML。
- 已用无头 Chromium 实际截图检查对比页：主题间样式差异明显、正文内容与结构保持一致，
  表格/代码块/引用块/图片位与列表在目标平台样式中正常显示。

## 四、测试报告

统一 Markdown 样本与回归断言：

- 后端新增 `backend/tests/test_render_consistency.py`（6 项）：
  1. `/render/catalog` 主题与平台能力/降级声明；
  2. 统一样本的 `preview_html / platform_html / text / markdown` 契约、内联样式、图片映射；
  3. 主题切换只改样式：`text` 与 `markdown` 不变、去标签正文一致、主题样式确实变化；
  4. 平台降级（X/小红书纯文本、知乎内联、WordPress 语义化、Generic 文档）；
  5. 作者品牌默认主题解析优先级（显式 > 请求 author_brand > 设置 > default）与非法输入 422；
  6. 编辑器 `/render/preview` 与发布中心 `/publish/preview` 的 `html / preview_html / text /
     degradations / theme` 逐项相等。
- 前端新增 `frontend/tests/renderConsistency.test.tsx`（3 项）：
  1. 编辑器预览面板切换主题/平台/窄屏/公众号阅读效果/恢复默认主题，每次渲染请求的
     `markdown` 与编辑区完全一致，且没有任何文章写请求；
  2. 发布中心使用统一 `preview_html` 渲染 iframe，复制到公众号的 HTML 精确等于平台 HTML；
  3. 编辑器选择的主题传递到发布中心预览请求（`options.theme`）。
- 更新 `frontend/tests/publish.test.tsx` 的预览 mock 断言为统一 `preview_html` iframe 与降级说明。

执行结果：

| 检查项 | 命令 | 结果 |
| --- | --- | --- |
| 后端全量测试 | `backend/.venv/bin/python -m pytest tests/ -q` | 431 passed, 1 skipped |
| 后端静态检查 | `.venv/bin/ruff check mediaflow tests` | All checks passed |
| 前端全量测试 | `npm run test` | 22 files / 80 tests passed |
| 前端类型检查 | `npx tsc -b` | 通过 |
| 前端生产构建 | `npm run build` | 通过（vite build 2.20s） |

关键变更文件：

- 后端：`mediaflow/publishers/renderers.py`、`mediaflow/api/v1/render.py`、
  `mediaflow/publishers/service.py`（发布中心预览改用同一 `ArticleRenderer`）
- 前端：`components/markdown/ArticleRendererPreview.tsx`、`components/editor/RenderPreviewPanel.tsx`、
  `components/editor/ArticleEditorWorkspace.tsx`、`pages/PublishPage.tsx`、
  `stores/render.ts`、`lib/render.ts`、`lib/api.ts`、`lib/types.ts`
- 测试：`backend/tests/test_render_consistency.py`、`frontend/tests/renderConsistency.test.tsx`、
  `frontend/tests/publish.test.tsx`
- 文档：`docs/render-visual-acceptance.html`、`docs/render-consistency-report.md`、`AGENTS.md`
