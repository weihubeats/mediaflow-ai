# 自定义个人排版主题（Prompt 04）交付报告

## 一、实现概览

在现有 `backend/mediaflow/publishers/themes.py` 与统一 `ArticleRenderer` 之上增加「安全 JSON Token」自定义视觉主题：

- 主题只改变样式（字体/颜色/字号/行距/标题/引用/代码/提示块/版心），**绝不改写 Markdown 原文、纯文本或可见正文**；
- 内置主题（`default/clean/serif/magazine/minimal`）仍是只读常量，不可被覆盖或删除，只能基于内置创建副本；
- 自定义主题持久化到 `settings` 表的 `custom_themes` 键（JSON 列表），不新增表、不改历史迁移；新增迁移 `0016_theme_snapshot` 给 `export_records` 增加 `theme_snapshot` 保留历史主题快照；
- 主题作用域复用作者品牌配置（`author_brand`），优先级保持「单篇 > 文章类型 > 平台 > 全局 > default」。

## 二、主题配置模型（26 个安全 JSON Token）

### 基础排版 (`base`)
| Token | 类型 / 范围 | 默认值 |
| --- | --- | --- |
| `font_family` | 字体预设（system/serif/mono/rounded/songti/heiti/kaiti）或安全字体栈（≤8 个字体、必须以通用字体结尾、禁止 `url()/expression()/javascript:/@import/var()/env()/calc()/;{}<>` 等） | system 字体栈 |
| `body_font_size` | px，12–24 | `16px` |
| `body_line_height` | 无单位数值，1.2–2.4 | `1.9` |
| `paragraph_spacing` | px，0–40 | `16px` |
| `content_width` | px，480–1000 | `720px` |

### 颜色 (`colors`)
`page_background`（可 `transparent`）、`content_background`、`text_color`、`muted_color`、`heading_color`、`accent_color`、`link_color`

- 只接受十六进制颜色 `#RGB/#RGBA/#RRGGBB/#RRGGBBAA`；
- 背景类 token 额外允许 `transparent`；其余颜色一律拒绝 `transparent`。

### 标题 (`headings`)
| Token | 类型 / 范围 |
| --- | --- |
| `h1_size` | px，20–44 |
| `h2_size` | px，16–36 |
| `h3_size` | px，14–30，且必须满足 **H1 > H2 > H3** |
| `heading_weight` | 400–900 且必须为 100 的整数倍 |
| `heading_decoration` | `bar`（左侧色条）/ `underline`（底部下划线）/ `plain`（无装饰） |

### 引用 (`quote`)
`quote_background`（可 `transparent`）、`quote_text_color`、`quote_border_color`

### 代码 (`code`)
`code_background`（可 `transparent`）、`code_text_color`、`code_border_radius`（px，0–24）

### 提示块 (`callout`)
`callout_background`（可 `transparent`）、`callout_border_color`、`callout_title_color`

> 校验入口：`clean_theme_tokens`（白名单拒绝未知字段、合并 base 后逐项再校验、错误汇总返回 422）；
> `custom_theme_from_tokens` 生成只读 `Theme` 对象供渲染层消费，渲染层不拼接原始 CSS。
> 主题名称 ≤40 字、说明 ≤200 字，拒绝 `< > { }` 与控制字符。

## 三、API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/themes` | 主题目录（内置 + 自定义，含 tokens）、字段规范 `spec`、全局默认与作用域 `assignments` |
| GET | `/api/v1/themes/{key}` | 单个主题详情（key 不存在 404） |
| POST | `/api/v1/themes` | 创建自定义主题（`label`/`description`/`base_theme`/`tokens`，key 自动生成 `custom_xxxx`） |
| PUT | `/api/v1/themes/{key}` | 更新自定义主题名称/说明/部分或全部 tokens；**内置主题返回 422（不可修改）** |
| POST | `/api/v1/themes/{key}/duplicate` | 复制内置或自定义主题为新自定义主题（基于内置创建副本） |
| DELETE | `/api/v1/themes/{key}` | 删除自定义主题并清理所有引用（全局/平台/文章类型/单篇），回退 `default`；内置主题返回 422 |
| POST | `/api/v1/themes/{key}/restore` | 恢复内置主题原始样式（幂等）或将自定义主题 tokens 重置为其 `base_theme` |
| POST | `/api/v1/themes/{key}/default` | 设为全局默认主题（写入 `author_brand.default_theme`） |
| POST/PUT | `/api/v1/themes/scope` | 设置/清除作用域：`{scope: global/platform/article_type/article, target, theme}`，`theme=null/""` 清除 |
| POST | `/api/v1/themes/preview` | 草稿主题实时预览（`theme` 已保存主题，或 `tokens` 未保存草稿 + `base_theme`/`theme_key`），校验不通过返回 422，不落库 |

扩展已有渲染接口：

- `GET /api/v1/render/catalog`：`themes` 追加自定义主题（`builtin:false`、`base_theme`），并返回 `custom_themes`（含 tokens/updated_at）；
- `POST /api/v1/render/preview`：支持 `article_type`、`article_id` 作用域解析、显式 `theme`（内置或自定义 key）、`theme_snapshot`（历史快照复现）；返回值增加 `theme_snapshot`、`theme_source`（`explicit/author_brand/scoped/article_override/settings/default/fallback/snapshot/draft`）；
- `POST /api/v1/publish/preview`、`POST /api/v1/publish/export`、平台真实发布：通过 `PublishService.render_theme` 解析自定义主题与作用域，发布/导出选项注入 `theme` + `theme_snapshot`；
- `GET /api/v1/system/exports`、`GET /api/v1/publish/records`：记录返回 `theme_snapshot`（历史文章快照不随主题修改/删除变化）；
- `GET/PUT /api/v1/branding`：`_meta.themes` 动态包含自定义主题 key；更新时拒绝引用不存在的主题；`default_theme/platform_overrides/article_type_overrides/article_overrides` 均可引用自定义主题；学习提案采纳 `theme_preference` 同步兼容自定义主题。

## 四、作用域解析与优先级

`ThemeService.resolve_for_context`：

1. 显式 `theme`（编辑器/发布中心单篇临时选择，或 `options.theme`）→ `explicit`；不存在的显式 key 返回 422；
2. 请求覆盖 `author_brand.default_theme` → `author_brand`；
3. `article_overrides[article_id].default_theme` → `article_override`；
4. `article_type_overrides[article_type].default_theme`；
5. `platform_overrides[platform].default_theme`（发布平台 `twitter` 归一为 `x`）；
6. 全局 `author_brand.default_theme` → `settings`；均未配置 → `default`；
7. 历史/已保存引用指向已删除主题时回退 `default`（`fallback`），主题删除接口同时清理引用，避免悬空。

## 五、前端 UI

- 新增 `frontend/src/components/settings/ThemeStudioPanel.tsx`，挂在设置页「自定义排版主题」：
  - 内置主题只读展示 + 每个内置/自定义主题一键「创建副本」；
  - 自定义主题名称/说明编辑、分组 Token 表单（颜色取色器 + hex、字号滑块、行高、字重/装饰下拉、字体预设/安全栈输入）；
  - 实时预览：250ms 防抖调用 `/api/v1/themes/preview`（公众号内联样式 + 示例文章，iframe sandbox 隔离）；非法参数即时显示后端校验错误；
  - 保存、重命名、复制、删除（提示回退 default）、恢复内置样式、设为默认主题、恢复为内置默认主题；
  - 作用域编辑：全局默认 / 平台专属（公众号等）/ 文章类型专属 / 单篇文章 ID，支持清除；显示当前 assignments。
- `AuthorBrandingPanel.tsx`：主题按钮与分层覆盖里的 `default_theme` 改为动态主题列表（含自定义主题，下拉选择）；
- `BrandLearningPanel.tsx`：主题偏好下拉动态读取 `/api/v1/themes`；
- `RenderPreviewPanel.tsx`（编辑器实时预览）：主题下拉按内置/自定义分组，显示「跟随默认（当前默认主题名）」；主题被删除时本地偏好自动回退；新增 `articleType/articleId` 透传给 `/render/preview` 以应用文章类型/单篇作用域；
- `ArticleEditorWorkspace.tsx`：向 `EditorRenderPreviewPanel` 传 `article_type` 与 `article_id`；
- `PublishPage.tsx`：发布中心主题下拉支持自定义主题分组，主题被删除自动回退默认；预览缓存 Key 带主题版本指纹；
- `lib/render.ts`：预览 Query Key 纳入 `themeFingerprint`、`articleType`、`articleId`，自定义主题内容变化不会复用旧样式缓存；`RenderPreviewRequest` 支持 `article_type/article_id/theme_snapshot`。

## 六、渲染结果要点

- 公众号/知乎（内联模式）：自定义主题对 `section/p/h1-h4/blockquote/a/code/pre/hr/img/th/td` 合并已验证声明；H2 装饰按 `bar/underline/plain` 生成；提示块使用 `callout_*` token，代码块圆角使用 `code_border_radius`；
- 通用文档/HTML 导出：`theme_doc_css` 与 `block_doc_css` 为自定义主题生成独立 CSS（含 H1/H2/H3 字号、字重、段落间距、次要文字颜色、引用边框、提示块 token）；
- 预览文档：自定义主题额外追加 `.mf-wp` 覆盖规则与块样式，`<body class="mf-theme-{key} mf-platform-{platform}">` 标记主题 key；
- WordPress 语义 HTML：保持 `mf-wp mf-theme-{key}` 类名与语义结构，预览 CSS 展示主题样式；
- 内置主题输出保持历史行为（`default` 不追加任何 CSS，其他内置主题逻辑未改）；
- 所有模式均保证 `markdown` 原文、`text` 纯文本与去标签后的可见正文完全一致；主题不注入任何 `<script>`、事件属性或原始 CSS 文本。

## 七、测试与验收

### 后端

新增 `backend/tests/test_custom_themes.py`（8 项）：

1. `test_builtin_themes_are_readonly_and_can_be_duplicated`：内置主题不可修改/删除/还原幂等，基于内置复制 tokens 一致且原主题不变；
2. `test_custom_theme_crud_rename_duplicate_restore_delete`：创建、目录追加、更新/重命名/复制/恢复/删除；
3. `test_invalid_theme_tokens_and_names_are_rejected`：非法颜色/单位/越界/字重/标题层级/字体注入/未知字段/名称 HTML 均 422，失败不落库；
4. `test_platform_and_article_type_scopes_are_isolated`：公众号专属、文章类型覆盖、单篇覆盖、显式最高优先、其他平台隔离、清除作用域；
5. `test_delete_theme_resets_default_and_scopes_to_builtin_fallback`：删除后全局/平台/文章类型/单篇引用全部回退 default；
6. `test_theme_changes_only_styles_not_markdown_or_plain_text`：Markdown/纯文本/可见正文一致，token 生效且无注入；
7. `test_historical_theme_snapshot_stays_unchanged_after_theme_edit_and_delete`：发布预览/HTML 导出记录主题快照，主题修改/删除后历史快照不变，可按快照复现；
8. `test_draft_preview_renders_unsaved_tokens_without_persisting`：草稿预览校验后渲染且不落库。

全量后端：`489 passed, 1 skipped`（`TMPDIR=$(mktemp -d /tmp/mfpXXXXXX) .venv/bin/python -m pytest tests/ -q`）；
`ruff check mediaflow tests`：`All checks passed!`。

### 前端

新增 `frontend/tests/customThemes.test.tsx`（2 项）：

- ThemeStudioPanel：内置只读、禁用保存/重命名、无删除按钮；基于内置复制、草稿实时预览携带未保存 token、保存、设为默认、删除回退提示、作用域保存；
- `renderPreviewQueryKey` 对主题版本指纹/文章类型/单篇 ID 隔离。

全量前端：`npm run test` → `27 files / 101 tests passed`；`npx tsc -b` 通过；`npm run build` 通过。

### 本地服务冒烟

重启 `http://127.0.0.1:8200`（自动应用迁移 `0016_theme_snapshot`）：

- `GET /api/v1/health` 200；
- `GET /api/v1/themes` 返回 5 个内置主题及 tokens/spec；
- `POST /api/v1/themes/clean/duplicate` → `custom_xxx`；
- `PUT /api/v1/themes/custom_xxx` 修改 `text_color/body_font_size` 生效；
- `POST /api/v1/themes/preview` 草稿预览返回 `theme_source=draft`；
- `POST /api/v1/render/preview` 使用 `theme=custom_xxx` 返回 `theme_snapshot` 且 `markdown` 不变；
- `PUT /api/v1/themes/clean` 返回 422（内置保护）；
- `DELETE /api/v1/themes/custom_xxx` 返回 `fallback_theme=default`，冒烟数据已清理。

## 八、主要改动文件

- 后端：`publishers/themes.py`、`publishers/theme_service.py`（新增）、`publishers/formatting.py`、`publishers/renderers.py`、`publishers/service.py`、`publishers/platforms.py`、`publishers/exporters.py`、`publishers/local_markdown.py`、`api/v1/themes.py`（新增）、`api/v1/render.py`、`api/v1/__init__.py`、`branding/config.py`（未改优先级）、`branding/service.py`、`branding/learning_service.py`、`services/settings_service.py`、`models/article.py`、`app.py`、`migrations/versions/0016_theme_snapshot.py`（新增）；
- 前端：`lib/types.ts`、`lib/api.ts`、`lib/render.ts`、`components/settings/ThemeStudioPanel.tsx`（新增）、`components/settings/AuthorBrandingPanel.tsx`、`components/style/BrandLearningPanel.tsx`、`components/editor/RenderPreviewPanel.tsx`、`components/editor/ArticleEditorWorkspace.tsx`、`components/markdown/ArticleRendererPreview.tsx`、`pages/PublishPage.tsx`、`pages/SettingsPage.tsx`。
