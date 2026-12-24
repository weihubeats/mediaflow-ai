import { Input, Select } from "@/components/ui/Input";
import { cn } from "@/lib/utils";

export type WordMode = "free" | "target" | "range" | "platform_limit";

export interface WordModeValue {
  mode: WordMode;
  target: number;
  min: number;
  max: number;
}

export const WORD_MODE_OPTIONS: Array<{ value: WordMode; label: string; hint: string }> = [
  {
    value: "free",
    label: "自由写作（默认）",
    hint: "不限字数：由素材与内容完整性决定篇幅，不触发压缩或扩写。",
  },
  {
    value: "target",
    label: "目标字数",
    hint: "柔性目标：内容完整优先，超出但没有冗余可保留，不足时只补确有缺失的论据。",
  },
  {
    value: "range",
    label: "字数范围",
    hint: "柔性范围：低于下限但内容完整可保留，超出上限但没有重复解释也可保留。",
  },
  {
    value: "platform_limit",
    label: "平台字数上限",
    hint: "硬性上限：超出将无法发布，只会删除重复与冗余，不会删事实与技术细节。",
  },
];

export const PLATFORM_WORD_LIMITS: Record<string, number> = { x: 280, twitter: 280, weibo: 2000 };
const WORD_PRESETS = [1500, 3000, 5000, 8000];

export function WordModeField({
  value,
  platform,
  onChange,
}: {
  value: WordModeValue;
  platform: string;
  onChange: (next: WordModeValue) => void;
}) {
  const option = WORD_MODE_OPTIONS.find((item) => item.value === value.mode);
  const platformLimit = PLATFORM_WORD_LIMITS[platform];
  const update = (patch: Partial<WordModeValue>) => onChange({ ...value, ...patch });

  return (
    <div>
      <label className="mb-1 block text-xs font-medium text-muted">字数控制</label>
      <Select
        aria-label="字数模式"
        value={value.mode}
        onChange={(e) => update({ mode: e.target.value as WordMode })}
      >
        {WORD_MODE_OPTIONS.map((item) => (
          <option key={item.value} value={item.value}>
            {item.label}
          </option>
        ))}
      </Select>

      {value.mode === "target" ? (
        <div className="mt-1.5 flex items-center gap-1.5">
          <Input
            type="number"
            min={300}
            max={20000}
            value={value.target}
            aria-label="目标字数"
            onChange={(e) => update({ target: Number(e.target.value) || 0 })}
          />
          <div className="flex shrink-0 gap-1">
            {WORD_PRESETS.map((num) => (
              <button
                key={num}
                type="button"
                onClick={() => update({ target: num })}
                className={cn(
                  "cursor-pointer rounded border px-1.5 py-1 text-[11px]",
                  value.target === num
                    ? "border-primary bg-primary text-white"
                    : "border-border bg-white text-muted hover:text-foreground",
                )}
              >
                {num}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {value.mode === "range" ? (
        <div className="mt-1.5 flex items-center gap-1.5">
          <Input
            type="number"
            min={0}
            max={20000}
            value={value.min}
            aria-label="字数下限"
            onChange={(e) => update({ min: Number(e.target.value) || 0 })}
          />
          <span className="shrink-0 text-[11px] text-muted">～</span>
          <Input
            type="number"
            min={0}
            max={20000}
            value={value.max}
            aria-label="字数上限"
            onChange={(e) => update({ max: Number(e.target.value) || 0 })}
          />
        </div>
      ) : null}

      {value.mode === "platform_limit" ? (
        <p className="mt-1 text-[11px] leading-relaxed text-muted" data-testid="platform-word-limit">
          {platformLimit
            ? `当前平台硬性上限：${platformLimit} 字`
            : "该平台没有内置字数上限，将按自由写作处理"}
        </p>
      ) : null}

      <p className="mt-1 text-[11px] leading-relaxed text-muted">{option?.hint}</p>
    </div>
  );
}

export interface WordModePayload {
  target_words?: number;
  word_mode: WordMode;
  word_min?: number;
  word_max?: number;
}

/** 把界面选择映射成创建任务请求字段：free 不传任何字数数字，避免任务被当成有目标字数。 */
export function wordModePayload(value: WordModeValue): WordModePayload {
  if (value.mode === "range") {
    return {
      target_words: value.target,
      word_mode: "range",
      word_min: value.min,
      word_max: value.max,
    };
  }
  if (value.mode === "platform_limit") {
    return { target_words: value.target, word_mode: "platform_limit" };
  }
  if (value.mode === "target") {
    return { target_words: value.target, word_mode: "target" };
  }
  return { word_mode: "free" };
}

/** 从任务 config 解析字数模式；旧 run 无 word_mode 时按自由写作处理（与后端默认一致）。 */
export function resolveWordMode(config?: Record<string, unknown> | null): WordMode {
  const raw = String(config?.word_mode ?? "free");
  return raw === "target" || raw === "range" || raw === "platform_limit" ? raw : "free";
}

/**
 * 任务列表/详情里的字数描述：自由模式绝不显示「目标 N 字」，
 * 否则会让人误以为仍然存在字数约束。
 */
export function describeWordBudget(
  config?: Record<string, unknown> | null,
  targetWords?: number | null,
  platform?: string | null,
): string {
  const mode = resolveWordMode(config);
  const target = Number(targetWords) || 0;
  if (mode === "target") return target > 0 ? `目标 ${target} 字` : "目标字数";
  if (mode === "range") {
    const min = Number(config?.word_min) || 0;
    const max = Number(config?.word_max) || 0;
    if (min && max) return `${min}～${max} 字`;
    if (min) return `不少于 ${min} 字`;
    if (max) return `不超过 ${max} 字`;
    return "字数范围";
  }
  if (mode === "platform_limit") {
    const limit = PLATFORM_WORD_LIMITS[(platform || "").toLowerCase()];
    return limit ? `平台上限 ${limit} 字` : "平台字数上限";
  }
  return "自由篇幅（不限字数）";
}
