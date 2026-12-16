import { EditorState, type Extension, type Range } from "@codemirror/state";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { markdown, markdownLanguage } from "@codemirror/lang-markdown";
import { bracketMatching, indentUnit } from "@codemirror/language";
import { searchKeymap } from "@codemirror/search";
import {
  Decoration,
  EditorView,
  keymap,
  placeholder,
  ViewPlugin,
  type DecorationSet,
  type ViewUpdate,
} from "@codemirror/view";

import {
  buildBlockMarkdown,
  getBlockDefinition,
  parseBlockFenceLine,
  type BlockVariant,
} from "@/lib/blocks";

export interface EditorSelectionInfo {
  from: number;
  to: number;
  text: string;
  contextBefore: string;
  contextAfter: string;
}

export interface EditorCommands {
  insertText: (text: string) => void;
  replaceRange: (from: number, to: number, text: string) => void;
  wrapSelection: (prefix: string, suffix?: string, fallbackText?: string) => void;
  insertHeading: (level: 1 | 2 | 3) => void;
  insertLink: (url: string, label?: string) => void;
  insertImage: (url: string, alt?: string) => void;
  insertCodeBlock: (lang?: string) => void;
  insertQuote: () => void;
  insertBlock: (variant: BlockVariant) => void;
  scrollToHeading: (headingTitle: string) => void;
  scrollToText: (text: string) => void;
  focus: () => void;
}

const lightTheme = EditorView.theme(
  {
    "&": { backgroundColor: "#ffffff", color: "#0f172a" },
    ".cm-content": { padding: "12px 16px" },
    ".cm-gutters": { backgroundColor: "#f8fafc", color: "#94a3b8", border: "none" },
    ".cm-activeLine": { backgroundColor: "#f8fafc" },
    ".cm-activeLineGutter": { backgroundColor: "#f1f5f9" },
    ".cm-selectionBackground, &.cm-focused .cm-selectionBackground": {
      backgroundColor: "#dbeafe",
    },
    ".cm-cursor": { borderLeftColor: "#4f46e5" },
    "&.cm-focused": { outline: "none" },
    ".cm-matchingBracket": { backgroundColor: "#e2e8f0", outline: "none" },
    ".cm-placeholder": { color: "#94a3b8" },
  },
  { dark: false },
);

const highlight = EditorView.baseTheme({
  ".cm-header-1": { fontSize: "1.4em", fontWeight: "600" },
  ".cm-header-2": { fontSize: "1.2em", fontWeight: "600" },
  ".cm-header-3": { fontSize: "1.05em", fontWeight: "600" },
  ".cm-strong": { fontWeight: "600" },
  ".cm-emphasis": { fontStyle: "italic" },
  ".cm-link, .cm-url": { color: "#4f46e5" },
  ".cm-quote": { color: "#64748b", fontStyle: "italic" },
  // 结构化排版块：围栏行着色 + 块内底色（按变体区分）
  ".cm-block-fence": { fontWeight: "600", fontFamily: "ui-monospace, Menlo, monospace" },
  ".cm-block-fence-important": { color: "#b45309", backgroundColor: "#fffbeb" },
  ".cm-block-fence-opinion": { color: "#6d28d9", backgroundColor: "#f5f3ff" },
  ".cm-block-fence-info": { color: "#0369a1", backgroundColor: "#f0f9ff" },
  ".cm-block-fence-warning": { color: "#b91c1c", backgroundColor: "#fef2f2" },
  ".cm-block-fence-takeaway": { color: "#047857", backgroundColor: "#ecfdf5" },
  ".cm-block-close": { color: "#64748b" },
  ".cm-block-body-important": { backgroundColor: "rgba(245, 158, 11, 0.06)" },
  ".cm-block-body-opinion": { backgroundColor: "rgba(139, 92, 246, 0.06)" },
  ".cm-block-body-info": { backgroundColor: "rgba(56, 189, 248, 0.07)" },
  ".cm-block-body-warning": { backgroundColor: "rgba(248, 113, 113, 0.06)" },
  ".cm-block-body-takeaway": { backgroundColor: "rgba(52, 211, 153, 0.07)" },
});

const BLOCK_CLOSE_RE = /^ {0,3}:::\s*$/;

function buildBlockDecorations(view: EditorView): DecorationSet {
  const ranges: Range<Decoration>[] = [];
  const doc = view.state.doc;
  let active: BlockVariant | null = null;
  let inCode = false;
  let codeChar = "";
  for (let n = 1; n <= doc.lines; n += 1) {
    const line = doc.line(n);
    const text = line.text;
    const trimmed = text.trim();
    if (active) {
      if (inCode) {
        ranges.push(
          Decoration.line({ class: `cm-block-body cm-block-body-${active}` }).range(line.from),
        );
        if (trimmed.startsWith(codeChar.repeat(3)) && /^(`+|~+)$/.test(trimmed)) {
          inCode = false;
        }
        continue;
      }
      if (/^\s*(```|~~~)/.test(text)) {
        inCode = true;
        codeChar = trimmed[0];
        ranges.push(
          Decoration.line({ class: `cm-block-body cm-block-body-${active}` }).range(line.from),
        );
        continue;
      }
      if (BLOCK_CLOSE_RE.test(text)) {
        ranges.push(Decoration.line({ class: "cm-block-fence cm-block-close" }).range(line.from));
        active = null;
        continue;
      }
      ranges.push(
        Decoration.line({ class: `cm-block-body cm-block-body-${active}` }).range(line.from),
      );
      continue;
    }
    const variant = parseBlockFenceLine(text);
    if (variant) {
      active = variant;
      ranges.push(
        Decoration.line({ class: `cm-block-fence cm-block-fence-${variant}` }).range(line.from),
      );
    }
  }
  return Decoration.set(ranges, true);
}

const blockHighlightPlugin = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet;
    constructor(view: EditorView) {
      this.decorations = buildBlockDecorations(view);
    }
    update(update: ViewUpdate) {
      if (update.docChanged) {
        this.decorations = buildBlockDecorations(update.view);
      }
    }
  },
  { decorations: (plugin) => plugin.decorations },
);

export function createMarkdownEditor(
  parent: HTMLElement,
  doc: string,
  onChange: (value: string) => void,
  onInsert?: (registerInsert: (text: string) => void) => void,
  opts?: {
    placeholderText?: string;
    onSelectionChange?: (selection: EditorSelectionInfo | null) => void;
    onReadyCommands?: (commands: EditorCommands) => void;
  },
): EditorView {
  const extensions: Extension[] = [
    lightTheme,
    highlight,
    blockHighlightPlugin,
    history(),
    bracketMatching(),
    indentUnit.of("    "),
    markdown({ base: markdownLanguage }),
    keymap.of([...defaultKeymap, ...historyKeymap, ...searchKeymap]),
    EditorView.lineWrapping,
    placeholder(opts?.placeholderText ?? "在此编写 Markdown 正文，选中任意段落可呼出 AI 辅助操作…"),
    EditorView.updateListener.of((update) => {
      if (update.docChanged) {
        onChange(update.state.doc.toString());
      }
      if ((update.selectionSet || update.docChanged) && opts?.onSelectionChange) {
        const range = update.state.selection.main;
        if (range.empty || range.to - range.from < 2) {
          opts.onSelectionChange(null);
        } else {
          const fullText = update.state.doc.toString();
          const selected = fullText.slice(range.from, range.to);
          if (selected.trim().length < 2) {
            opts.onSelectionChange(null);
          } else {
            opts.onSelectionChange({
              from: range.from,
              to: range.to,
              text: selected,
              contextBefore: fullText.slice(Math.max(0, range.from - 500), range.from),
              contextAfter: fullText.slice(range.to, Math.min(fullText.length, range.to + 500)),
            });
          }
        }
      }
    }),
  ];

  const view = new EditorView({ state: EditorState.create({ doc, extensions }), parent });

  const commands: EditorCommands = {
    insertText: (text: string) => {
      const pos = view.state.selection.main.head;
      view.dispatch({
        changes: { from: pos, insert: text },
        selection: { anchor: pos + text.length },
      });
      view.focus();
    },
    replaceRange: (from: number, to: number, text: string) => {
      const docLen = view.state.doc.length;
      const safeFrom = Math.max(0, Math.min(from, docLen));
      const safeTo = Math.max(safeFrom, Math.min(to, docLen));
      view.dispatch({
        changes: { from: safeFrom, to: safeTo, insert: text },
        selection: { anchor: safeFrom, head: safeFrom + text.length },
      });
      view.focus();
    },
    wrapSelection: (prefix: string, suffix = prefix, fallbackText = "文本") => {
      const range = view.state.selection.main;
      const selected = view.state.sliceDoc(range.from, range.to) || fallbackText;
      const inserted = `${prefix}${selected}${suffix}`;
      view.dispatch({
        changes: { from: range.from, to: range.to, insert: inserted },
        selection: {
          anchor: range.from + prefix.length,
          head: range.from + prefix.length + selected.length,
        },
      });
      view.focus();
    },
    insertHeading: (level: 1 | 2 | 3) => {
      const line = view.state.doc.lineAt(view.state.selection.main.from);
      const cleanLine = line.text.replace(/^#{1,6}\s+/, "");
      const prefix = `${"#".repeat(level)} `;
      const nextLine = `${prefix}${cleanLine || "章节标题"}`;
      view.dispatch({
        changes: { from: line.from, to: line.to, insert: nextLine },
        selection: { anchor: line.from + nextLine.length },
      });
      view.focus();
    },
    insertLink: (url: string, label?: string) => {
      const range = view.state.selection.main;
      const selected = label?.trim() || view.state.sliceDoc(range.from, range.to) || "链接文字";
      const snippet = `[${selected}](${url.trim() || "https://"})`;
      view.dispatch({
        changes: { from: range.from, to: range.to, insert: snippet },
        selection: { anchor: range.from + snippet.length },
      });
      view.focus();
    },
    insertImage: (url: string, alt?: string) => {
      const pos = view.state.selection.main.head;
      const snippet = `\n![${alt?.trim() || "配图"}](${url.trim()})\n`;
      view.dispatch({
        changes: { from: pos, insert: snippet },
        selection: { anchor: pos + snippet.length },
      });
      view.focus();
    },
    insertCodeBlock: (lang = "python") => {
      const range = view.state.selection.main;
      const selected = view.state.sliceDoc(range.from, range.to) || "// 代码示例";
      const fence = `\n\`\`\`${lang}\n${selected}\n\`\`\`\n`;
      view.dispatch({
        changes: { from: range.from, to: range.to, insert: fence },
        selection: {
          anchor: range.from + 5 + lang.length,
          head: range.from + 5 + lang.length + selected.length,
        },
      });
      view.focus();
    },
    insertQuote: () => {
      const range = view.state.selection.main;
      const selected = view.state.sliceDoc(range.from, range.to) || "引用要点";
      const quoted = selected
        .split("\n")
        .map((line) => `> ${line}`)
        .join("\n");
      view.dispatch({
        changes: { from: range.from, to: range.to, insert: `\n${quoted}\n` },
        selection: { anchor: range.from + quoted.length + 2 },
      });
      view.focus();
    },
    insertBlock: (variant: BlockVariant) => {
      const range = view.state.selection.main;
      const selected = view.state.sliceDoc(range.from, range.to).trim();
      const def = getBlockDefinition(variant);
      const content = selected || def.placeholder;
      const snippet = `\n${buildBlockMarkdown(variant, content)}\n`;
      const openingLength = def.opening.length;
      const contentStart = range.from + 1 + openingLength + 1;
      view.dispatch({
        changes: { from: range.from, to: range.to, insert: snippet },
        selection: { anchor: contentStart, head: contentStart + content.length },
      });
      view.focus();
    },
    scrollToHeading: (headingTitle: string) => {
      const needle = headingTitle.trim();
      if (!needle) return;
      const full = view.state.doc.toString();
      const idx = full.indexOf(needle);
      if (idx >= 0) {
        view.dispatch({
          selection: { anchor: idx },
          effects: EditorView.scrollIntoView(idx, { y: "start" }),
        });
        view.focus();
      }
    },
    scrollToText: (text: string) => {
      const needle = (text || "").trim();
      if (!needle) return;
      const full = view.state.doc.toString();
      let idx = full.indexOf(needle);
      if (idx < 0) {
        // 允许跨行/空白差异：按前 24 字定位
        idx = full.indexOf(needle.slice(0, 24));
      }
      if (idx >= 0) {
        const end = Math.min(full.length, idx + needle.length);
        view.dispatch({
          selection: { anchor: idx, head: end },
          effects: EditorView.scrollIntoView(idx, { y: "center" }),
        });
        view.focus();
      }
    },
    focus: () => view.focus(),
  };

  onInsert?.(commands.insertText);
  opts?.onReadyCommands?.(commands);

  return view;
}

export function setEditorDoc(view: EditorView, doc: string): void {
  const current = view.state.doc.toString();
  if (current === doc) return;
  view.dispatch({
    changes: { from: 0, to: current.length, insert: doc },
  });
}
