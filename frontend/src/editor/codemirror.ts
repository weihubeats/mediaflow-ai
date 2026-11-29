import { EditorState, type Extension } from "@codemirror/state";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { markdown, markdownLanguage } from "@codemirror/lang-markdown";
import { bracketMatching, indentUnit } from "@codemirror/language";
import { searchKeymap } from "@codemirror/search";
import { EditorView, keymap } from "@codemirror/view";

const lightTheme = EditorView.theme(
  {
    "&": { backgroundColor: "#ffffff", color: "#0f172a" },
    ".cm-content": { padding: "10px 14px" },
    ".cm-gutters": { backgroundColor: "#f8fafc", color: "#94a3b8", border: "none" },
    ".cm-activeLine": { backgroundColor: "#f1f5f9" },
    ".cm-activeLineGutter": { backgroundColor: "#f1f5f9" },
    ".cm-selectionBackground, &.cm-focused .cm-selectionBackground": {
      backgroundColor: "#dbeafe",
    },
    ".cm-cursor": { borderLeftColor: "#4f46e5" },
    "&.cm-focused": { outline: "none" },
    ".cm-matchingBracket": { backgroundColor: "#e2e8f0", outline: "none" },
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
});

export function createMarkdownEditor(
  parent: HTMLElement,
  doc: string,
  onChange: (value: string) => void,
  onInsert: (registerInsert: (text: string) => void) => void,
): EditorView {
  const extensions: Extension[] = [
    lightTheme,
    highlight,
    history(),
    bracketMatching(),
    indentUnit.of("    "),
    markdown({ base: markdownLanguage }),
    keymap.of([...defaultKeymap, ...historyKeymap, ...searchKeymap]),
    EditorView.lineWrapping,
    EditorView.updateListener.of((update) => {
      if (update.docChanged) {
        onChange(update.state.doc.toString());
      }
    }),
  ];

  const view = new EditorView({ state: EditorState.create({ doc, extensions }), parent });

  // 向宿主暴露「在光标处插入文本」的能力（插入图片链接等）
  onInsert((text: string) => {
    const { state } = view;
    const pos = state.selection.main.head;
    view.dispatch({
      changes: { from: pos, insert: text },
      selection: { anchor: pos + text.length },
    });
    view.focus();
  });

  return view;
}

export function setEditorDoc(view: EditorView, doc: string): void {
  const current = view.state.doc.toString();
  if (current === doc) return;
  view.dispatch({
    changes: { from: 0, to: current.length, insert: doc },
  });
}
