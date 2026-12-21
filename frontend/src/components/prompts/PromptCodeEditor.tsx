import { useEffect, useRef } from "react";

import {
  createPromptEditor,
  setPromptEditorDoc,
} from "@/editor/promptEditor";

/** CodeMirror 6 封装的 Prompt 编辑器：按文档 key 重建，按 revision 同步外部内容。 */
export function PromptCodeEditor({
  value,
  onChange,
  documentKey,
  revision = 0,
  readOnly = false,
  ariaLabel = "Prompt 模板编辑器",
}: {
  value: string;
  onChange: (value: string) => void;
  documentKey: string;
  revision?: number;
  readOnly?: boolean;
  ariaLabel?: string;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<ReturnType<typeof createPromptEditor> | null>(null);
  const onChangeRef = useRef(onChange);
  const valueRef = useRef(value);
  onChangeRef.current = onChange;
  valueRef.current = value;

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const view = createPromptEditor(
      host,
      valueRef.current,
      (next) => onChangeRef.current(next),
      { readOnly },
    );
    viewRef.current = view;
    return () => {
      view.destroy();
      viewRef.current = null;
    };
  }, [documentKey, readOnly]);

  useEffect(() => {
    if (viewRef.current) {
      setPromptEditorDoc(viewRef.current, valueRef.current);
    }
  }, [revision]);

  return (
    <div
      ref={hostRef}
      className="h-full min-h-[420px] w-full overflow-hidden rounded-md border border-border bg-white"
      role="textbox"
      aria-label={ariaLabel}
      aria-multiline="true"
      data-testid="prompt-code-editor"
    />
  );
}
