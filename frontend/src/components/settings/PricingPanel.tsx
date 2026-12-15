import { Plus, Save, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import type { PricingSettings } from "@/lib/types";

interface PriceRow {
  provider: string;
  model: string;
  input: string;
  output: string;
  currency: string;
}

function toRows(raw: unknown, defaultCurrency: string): PriceRow[] {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const models = (obj.models && typeof obj.models === "object" ? obj.models : {}) as Record<
    string,
    unknown
  >;
  const rows: PriceRow[] = [];
  for (const [provider, modelMap] of Object.entries(models)) {
    if (!modelMap || typeof modelMap !== "object") continue;
    for (const [model, entry] of Object.entries(modelMap as Record<string, unknown>)) {
      if (!entry || typeof entry !== "object") continue;
      const item = entry as Record<string, unknown>;
      const input = Number(item.input_per_million);
      const output = Number(item.output_per_million);
      rows.push({
        provider,
        model,
        input: Number.isFinite(input) ? String(input) : "",
        output: Number.isFinite(output) ? String(output) : "",
        currency: typeof item.currency === "string" && item.currency ? item.currency : "",
      });
    }
  }
  if (rows.length === 0) {
    return [{ provider: "", model: "", input: "", output: "", currency: defaultCurrency }];
  }
  return rows;
}

export function PricingPanel({
  value,
  saving,
  onSave,
}: {
  value: unknown;
  saving: boolean;
  onSave: (pricing: PricingSettings) => void;
}) {
  const rawDefault = (() => {
    const obj = (value && typeof value === "object" ? value : {}) as Record<string, unknown>;
    return typeof obj.default_currency === "string" && obj.default_currency
      ? obj.default_currency
      : "USD";
  })();
  const [defaultCurrency, setDefaultCurrency] = useState(rawDefault);
  const [rows, setRows] = useState<PriceRow[]>(() => toRows(value, rawDefault));
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const obj = (value && typeof value === "object" ? value : {}) as Record<string, unknown>;
    const currency =
      typeof obj.default_currency === "string" && obj.default_currency
        ? obj.default_currency
        : "USD";
    setDefaultCurrency(currency);
    setRows(toRows(value, currency));
    setError(null);
  }, [value]);

  const serialized = useMemo(
    () => JSON.stringify({ defaultCurrency, rows }),
    [defaultCurrency, rows],
  );
  const savedSerialized = useMemo(() => {
    const obj = (value && typeof value === "object" ? value : {}) as Record<string, unknown>;
    const currency =
      typeof obj.default_currency === "string" && obj.default_currency
        ? obj.default_currency
        : "USD";
    return JSON.stringify({ defaultCurrency: currency, rows: toRows(value, currency) });
  }, [value]);
  const dirty = serialized !== savedSerialized;

  const updateRow = (index: number, patch: Partial<PriceRow>) => {
    setRows((prev) => prev.map((row, i) => (i === index ? { ...row, ...patch } : row)));
    setError(null);
  };

  const handleSave = () => {
    const models: PricingSettings["models"] = {};
    for (const row of rows) {
      const provider = row.provider.trim();
      const model = row.model.trim();
      if (!provider && !model && !row.input.trim() && !row.output.trim()) continue;
      if (!provider || !model) {
        setError("每一行价格都需要填写 Provider 与模型名称");
        return;
      }
      const input = Number(row.input);
      const output = Number(row.output);
      if (!Number.isFinite(input) || input < 0 || !Number.isFinite(output) || output < 0) {
        setError(`${provider}/${model} 的输入/输出单价必须是非负数字（每百万 Token）`);
        return;
      }
      models[provider] = models[provider] ?? {};
      models[provider][model] = {
        input_per_million: input,
        output_per_million: output,
        currency: row.currency.trim().toUpperCase() || defaultCurrency,
      };
    }
    onSave({
      default_currency: defaultCurrency.trim().toUpperCase() || "USD",
      models,
    });
  };

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
        <div>
          <div className="text-[12px] font-medium">模型价格表（每百万 Token）</div>
          <div className="mt-0.5 text-[11px] leading-relaxed text-muted">
            仅用于估算 Pipeline 各阶段费用；未配置对应 Provider/模型的单价时只统计 Token，不虚构成本。
          </div>
        </div>
        <label className="flex items-center gap-1.5 text-[11px] text-muted">
          默认币种
          <Input
            className="h-7 w-20 text-[11px]"
            value={defaultCurrency}
            onChange={(e) => setDefaultCurrency(e.target.value)}
            placeholder="USD"
            aria-label="默认币种"
          />
        </label>
      </div>

      <div className="space-y-2">
        {rows.map((row, index) => (
          <div
            key={index}
            className="grid grid-cols-1 gap-2 rounded-lg border border-border bg-white p-2.5 sm:grid-cols-[1fr_1.2fr_0.8fr_0.8fr_0.6fr_auto]"
          >
            <Input
              placeholder="Provider（如 openai）"
              value={row.provider}
              onChange={(e) => updateRow(index, { provider: e.target.value })}
              aria-label={`价格行 ${index + 1} Provider`}
            />
            <Input
              placeholder="模型（如 gpt-4o-mini）"
              value={row.model}
              onChange={(e) => updateRow(index, { model: e.target.value })}
              aria-label={`价格行 ${index + 1} 模型`}
            />
            <Input
              type="number"
              min={0}
              step="0.01"
              placeholder="输入单价"
              value={row.input}
              onChange={(e) => updateRow(index, { input: e.target.value })}
              aria-label={`价格行 ${index + 1} 输入单价`}
            />
            <Input
              type="number"
              min={0}
              step="0.01"
              placeholder="输出单价"
              value={row.output}
              onChange={(e) => updateRow(index, { output: e.target.value })}
              aria-label={`价格行 ${index + 1} 输出单价`}
            />
            <Input
              placeholder="币种"
              value={row.currency}
              onChange={(e) => updateRow(index, { currency: e.target.value })}
              aria-label={`价格行 ${index + 1} 币种`}
            />
            <button
              type="button"
              title="删除该价格"
              className="flex h-8 w-8 items-center justify-center rounded-md text-muted transition-colors hover:bg-danger-bg hover:text-danger cursor-pointer"
              onClick={() => setRows((prev) => prev.filter((_, i) => i !== index))}
            >
              <Trash2 size={13} />
            </button>
          </div>
        ))}
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={() =>
            setRows((prev) => [
              ...prev,
              { provider: "", model: "", input: "", output: "", currency: defaultCurrency },
            ])
          }
        >
          <Plus size={12} /> 添加模型价格
        </Button>
        <Button size="sm" onClick={handleSave} disabled={saving || !dirty}>
          <Save size={12} /> {saving ? "保存中..." : "保存价格表"}
        </Button>
        {!dirty && <Badge tone="success">价格表已保存</Badge>}
        {error && <span className="text-[11px] text-danger">{error}</span>}
      </div>
    </div>
  );
}
