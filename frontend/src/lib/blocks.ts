/**
 * 结构化文章排版块：统一语法、解析与编辑器插入片段。
 *
 * 语法（与后端 publishers/formatting.py 的解析器保持一致）：
 *   :::callout type="important"
 *   内容（可包含普通 Markdown：段落/列表/引用/代码块）
 *   :::
 *
 * 支持的五种块：important / opinion / info / warning / takeaway。
 * 不支持的块名安全降级为普通 Markdown；未闭合的块不破坏后续文章结构。
 */

export type BlockVariant = "important" | "opinion" | "info" | "warning" | "takeaway";

export const BLOCK_VARIANTS: BlockVariant[] = [
  "important",
  "opinion",
  "info",
  "warning",
  "takeaway",
];

export interface BlockTypeDefinition {
  variant: BlockVariant;
  label: string;
  description: string;
  /** 起始行（重点提示使用 :::callout type="important"，其余使用简写） */
  opening: string;
  placeholder: string;
}

export const BLOCK_TYPES: BlockTypeDefinition[] = [
  {
    variant: "important",
    label: "重点提示",
    description: "需要特别注意的关键结论或易错点",
    opening: ':::callout type="important"',
    placeholder: "这里是需要特别注意的内容",
  },
  {
    variant: "opinion",
    label: "作者观点",
    description: "作者自己的分析与判断，与素材事实区分",
    opening: ":::opinion",
    placeholder: "这是作者自己的分析和判断",
  },
  {
    variant: "info",
    label: "信息卡片",
    description: "背景信息或补充说明",
    opening: ":::info",
    placeholder: "这里展示背景信息或补充说明",
  },
  {
    variant: "warning",
    label: "风险提示",
    description: "有依据的风险与限制条件",
    opening: ":::warning",
    placeholder: "这里展示风险和限制条件",
  },
  {
    variant: "takeaway",
    label: "数据结论",
    description: "文章最重要的数据结论",
    opening: ":::takeaway",
    placeholder: "这里展示文章中最重要的数据结论",
  },
];

const BLOCK_BY_VARIANT: Record<BlockVariant, BlockTypeDefinition> = Object.fromEntries(
  BLOCK_TYPES.map((def) => [def.variant, def]),
) as Record<BlockVariant, BlockTypeDefinition>;

export function getBlockDefinition(variant: BlockVariant): BlockTypeDefinition {
  return BLOCK_BY_VARIANT[variant];
}

/** 生成合法的结构化块 Markdown 原文（插入编辑器/复制都走这里，不凭空拼接）。 */
export function buildBlockMarkdown(variant: BlockVariant, content?: string): string {
  const def = getBlockDefinition(variant);
  const body = (content ?? def.placeholder).trim() || def.placeholder;
  return `${def.opening}\n${body}\n:::`;
}

export interface BlockSegment {
  type: "markdown" | "block";
  variant?: BlockVariant;
  content: string;
}

const OPEN_FENCE_RE = /^ {0,3}:::\s*([A-Za-z][\w-]*)?\s*(.*?)\s*$/;
const CLOSE_FENCE_RE = /^ {0,3}:::\s*$/;
const ATTR_TYPE_RE = /type\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"']+))/i;

/** 解析起始行得到块变体（不支持的返回 null）；关闭行/非围栏返回 null。 */
export function parseBlockFenceLine(line: string): BlockVariant | null {
  if (CLOSE_FENCE_RE.test(line)) return null;
  const match = OPEN_FENCE_RE.exec(line);
  if (!match) return null;
  const name = (match[1] ?? "").toLowerCase();
  if (!name) return null;
  if (name === "callout") {
    const attr = ATTR_TYPE_RE.exec(match[2] ?? "");
    const value = (attr?.[1] ?? attr?.[2] ?? attr?.[3] ?? "").toLowerCase();
    return (BLOCK_VARIANTS as string[]).includes(value) ? (value as BlockVariant) : null;
  }
  return (BLOCK_VARIANTS as string[]).includes(name) ? (name as BlockVariant) : null;
}

function isFenceLine(line: string): boolean {
  return /^\s*(```|~~~)/.test(line);
}

/**
 * 检测未闭合的 ::: 结构化块（与后端 markdown_normalizer 的栈语义一致）。
 * 代码围栏内的 ::: 不计入；结果用于生成完成后提示，不改写正文。
 */
export function findUnclosedBlocks(markdown: string): string[] {
  const stack: string[] = [];
  let fenceChar = "";
  let fenceLength = 0;
  for (const line of (markdown || "").replace(/\r\n?/g, "\n").split("\n")) {
    if (fenceChar) {
      const trimmed = line.trim();
      if (
        trimmed.length >= Math.max(3, fenceLength) &&
        [...trimmed].every((char) => char === fenceChar)
      ) {
        fenceChar = "";
        fenceLength = 0;
      }
      continue;
    }
    const fence = /^\s*(`{3,}|~{3,})/.exec(line);
    if (fence) {
      fenceChar = fence[1][0];
      fenceLength = fence[1].length;
      continue;
    }
    if (/^ {0,3}:::\s*$/.test(line)) {
      stack.pop();
      continue;
    }
    const named = /^ {0,3}:::\s*([A-Za-z][\w-]*)/.exec(line);
    if (named) stack.push(named[1]);
  }
  return stack;
}

/**
 * 把 Markdown 拆分为普通段落与结构化块（供 MarkdownPreview 渲染）。
 * - 代码围栏内的 ::: 不会误判为块边界；
 * - 支持嵌套块计数；
 * - 未闭合/不支持的块原样按普通 Markdown 输出（安全降级，不吞掉后续内容）。
 */
export function splitMarkdownBlocks(markdown: string): BlockSegment[] {
  const lines = (markdown || "").replace(/\r\n?/g, "\n").split("\n");
  const segments: BlockSegment[] = [];
  let buffer: string[] = [];

  const flushMarkdown = () => {
    if (buffer.length > 0) {
      segments.push({ type: "markdown", content: buffer.join("\n") });
      buffer = [];
    }
  };

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const variant = parseBlockFenceLine(line);
    if (!variant) {
      buffer.push(line);
      i += 1;
      continue;
    }

    // 向后寻找配对关闭围栏：跳过代码围栏内的 :::，支持嵌套块
    let depth = 1;
    let j = i + 1;
    let inFence = false;
    let fenceChar = "";
    while (j < lines.length) {
      const raw = lines[j];
      const trimmed = raw.trim();
      if (inFence) {
        if (trimmed.startsWith(fenceChar.repeat(3)) && /^(`+|~+)$/.test(trimmed)) {
          inFence = false;
        }
        j += 1;
        continue;
      }
      if (isFenceLine(raw)) {
        inFence = true;
        fenceChar = trimmed[0];
        j += 1;
        continue;
      }
      if (CLOSE_FENCE_RE.test(raw)) {
        depth -= 1;
        if (depth === 0) break;
        j += 1;
        continue;
      }
      if (parseBlockFenceLine(raw) || /^ {0,3}:::\s*[A-Za-z]/.test(raw)) {
        depth += 1;
      }
      j += 1;
    }

    if (j >= lines.length) {
      // 未闭合：按普通 Markdown 输出，不破坏后续结构
      buffer.push(line);
      i += 1;
      continue;
    }

    flushMarkdown();
    segments.push({ type: "block", variant, content: lines.slice(i + 1, j).join("\n") });
    i = j + 1;
  }

  flushMarkdown();
  return segments;
}
