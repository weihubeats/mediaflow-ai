import { marked } from "marked";
import DOMPurify from "dompurify";
import { useMemo } from "react";

import { cn } from "@/lib/utils";

marked.setOptions({ gfm: true, breaks: true });

export function MarkdownPreview({ content, className }: { content: string; className?: string }) {
  const html = useMemo(() => {
    const rendered = marked.parse(content || "", { async: false });
    return DOMPurify.sanitize(rendered);
  }, [content]);

  return (
    <div
      className={cn("md-preview", className)}
      // 内容经 DOMPurify 消毒
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
