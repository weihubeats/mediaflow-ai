import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import {
  StreamLanguage,
  bracketMatching,
  defaultHighlightStyle,
  indentOnInput,
  indentUnit,
  syntaxHighlighting,
} from "@codemirror/language";
import { highlightSelectionMatches, search, searchKeymap } from "@codemirror/search";
import { EditorState, type Extension } from "@codemirror/state";
import {
  drawSelection,
  dropCursor,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  highlightSpecialChars,
  keymap,
  lineNumbers,
  rectangularSelection,
} from "@codemirror/view";

/** 轻量 Jinja2 语法高亮（零新增依赖）：区分 {{ 变量 }}、{% 标签 %} 与 {# 注释 #}。 */
const JINJA_KEYWORDS = new Set([
  "if",
  "elif",
  "else",
  "endif",
  "for",
  "endfor",
  "in",
  "set",
  "block",
  "endblock",
  "extends",
  "include",
  "import",
  "from",
  "macro",
  "endmacro",
  "call",
  "endcall",
  "filter",
  "endfilter",
  "with",
  "endwith",
  "not",
  "and",
  "or",
  "is",
  "none",
  "None",
  "true",
  "True",
  "false",
  "False",
  "loop",
  "default",
]);

interface JinjaState {
  inJinja: boolean;
  delimiter: string;
}

const jinjaLanguage = StreamLanguage.define<JinjaState>({
  startState: () => ({ inJinja: false, delimiter: "" }),
  token(stream, state) {
    if (!state.inJinja) {
      if (stream.match("{{") || stream.match("{%") || stream.match("{#")) {
        state.inJinja = true;
        state.delimiter = stream.current();
        return "meta";
      }
      while (!stream.eol()) {
        if (
          stream.match("{{", false) ||
          stream.match("{%", false) ||
          stream.match("{#", false)
        ) {
          break;
        }
        stream.next();
      }
      return null;
    }

    const closing = state.delimiter === "{{" ? "}}" : state.delimiter === "{%" ? "%}" : "#}";
    if (stream.match(closing)) {
      state.inJinja = false;
      state.delimiter = "";
      return "meta";
    }
    if (state.delimiter === "{#") {
      if (stream.match(/^[^#]+/)) return "comment";
      stream.next();
      return "comment";
    }
    if (stream.match(/^"(?:[^"\\]|\\.)*"?/) || stream.match(/^'(?:[^'\\]|\\.)*'?/)) {
      return "string";
    }
    if (stream.match(/^\d+(?:\.\d+)?/)) {
      return "number";
    }
    if (stream.match(/^[A-Za-z_][\w]*/)) {
      const word = stream.current();
      if (JINJA_KEYWORDS.has(word)) return "keyword";
      return "variableName";
    }
    if (stream.match(/^[|.]/)) {
      return "operator";
    }
    if (stream.match(/^[{}%#]/)) {
      return "meta";
    }
    stream.next();
    return null;
  },
});

const promptTheme = EditorView.theme(
  {
    "&": {
      height: "100%",
      backgroundColor: "#ffffff",
      color: "#0f172a",
      fontSize: "12.5px",
    },
    ".cm-scroller": {
      fontFamily:
        'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace',
      lineHeight: "1.6",
      overflow: "auto",
    },
    ".cm-content": { padding: "10px 0", caretColor: "#4f46e5" },
    ".cm-gutters": {
      backgroundColor: "#f8fafc",
      color: "#94a3b8",
      borderRight: "1px solid #e2e8f0",
      minWidth: "2.5rem",
    },
    ".cm-lineNumbers .cm-gutterElement": { padding: "0 8px 0 6px" },
    ".cm-activeLine": { backgroundColor: "#f8fafc" },
    ".cm-activeLineGutter": { backgroundColor: "#eef2f7", color: "#475569" },
    ".cm-selectionBackground, &.cm-focused .cm-selectionBackground": {
      backgroundColor: "#dbeafe",
    },
    "&.cm-focused": { outline: "none" },
    ".cm-matchingBracket": { backgroundColor: "#e2e8f0", outline: "none" },
    ".cm-searchMatch": { backgroundColor: "#fef3c7", outline: "1px solid #f59e0b" },
    ".cm-searchMatch.cm-searchMatch-selected": { backgroundColor: "#fde68a" },
    ".cm-panels": { backgroundColor: "#f8fafc", borderColor: "#e2e8f0" },
    ".cm-panel.cm-search": { padding: "6px 8px", fontSize: "12px" },
    ".cm-panel.cm-search input, .cm-panel.cm-search button": {
      fontSize: "12px",
      borderRadius: "4px",
    },
    ".cm-textfield": {
      border: "1px solid #cbd5e1",
      backgroundColor: "#ffffff",
      padding: "2px 6px",
    },
    ".cm-button": {
      border: "1px solid #cbd5e1",
      backgroundImage: "none",
      backgroundColor: "#ffffff",
      padding: "2px 8px",
    },
    ".cm-tooltip": { border: "1px solid #e2e8f0", borderRadius: "6px" },
  },
  { dark: false },
);

export interface PromptEditorOptions {
  readOnly?: boolean;
  placeholderText?: string;
}

/** 创建 Prompt 专用编辑器：行号、Jinja2 高亮、搜索（Ctrl/Cmd+F）、历史撤销与长文本滚动。 */
export function createPromptEditor(
  parent: HTMLElement,
  doc: string,
  onChange: (value: string) => void,
  opts: PromptEditorOptions = {},
): EditorView {
  const extensions: Extension[] = [
    lineNumbers(),
    highlightActiveLineGutter(),
    highlightSpecialChars(),
    history(),
    drawSelection(),
    dropCursor(),
    rectangularSelection(),
    indentOnInput(),
    bracketMatching(),
    highlightActiveLine(),
    highlightSelectionMatches(),
    search({ top: true }),
    indentUnit.of("  "),
    EditorState.tabSize.of(2),
    EditorState.readOnly.of(Boolean(opts.readOnly)),
    jinjaLanguage,
    syntaxHighlighting(defaultHighlightStyle, { fallback: true }),
    promptTheme,
    EditorView.lineWrapping,
    keymap.of([...defaultKeymap, ...historyKeymap, ...searchKeymap, indentWithTab]),
    EditorView.updateListener.of((update) => {
      if (update.docChanged) {
        onChange(update.state.doc.toString());
      }
    }),
  ];

  return new EditorView({
    state: EditorState.create({ doc, extensions }),
    parent,
  });
}

/** 外部内容变化（保存/同步/回滚/重置）时同步编辑器文档，避免覆盖用户正在输入的内容。 */
export function setPromptEditorDoc(view: EditorView, doc: string): void {
  const current = view.state.doc.toString();
  if (current === doc) return;
  view.dispatch({
    changes: { from: 0, to: current.length, insert: doc },
  });
}
