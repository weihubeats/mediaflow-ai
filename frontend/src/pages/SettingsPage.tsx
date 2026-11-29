import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { DatabaseBackup, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { Card, CardContent, CardHeader, CardTitle, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Checkbox, Input, Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { formatBytes, formatTime } from "@/lib/utils";
import type { AISettings, BackupSettings, ProviderConfig, TrendingSettings } from "@/lib/types";

const PROVIDER_LABELS: Record<string, string> = {
  mock: "Mock（离线演示，无需配置）",
  openai: "OpenAI",
  anthropic: "Anthropic",
  openai_compatible: "OpenAI-Compatible（自定义接口）",
};

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <Card className="mb-4">
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="mb-3 flex items-center gap-3 text-[13px]">
      <span className="w-40 shrink-0 text-muted">{label}</span>
      {children}
    </label>
  );
}

export function SettingsPage() {
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<string | null>(null);

  const settings = useQuery({ queryKey: ["settings"], queryFn: api.getSettings });
  const providers = useQuery({ queryKey: ["ai", "providers"], queryFn: api.aiProviders });
  const sources = useQuery({ queryKey: ["trending", "sources"], queryFn: api.trendingSources });
  const system = useQuery({ queryKey: ["system", "info"], queryFn: api.systemInfo });
  const backups = useQuery({ queryKey: ["backups"], queryFn: api.listBackups });

  const [ai, setAi] = useState<AISettings | null>(null);
  const [trending, setTrending] = useState<TrendingSettings | null>(null);
  const [backup, setBackup] = useState<BackupSettings | null>(null);
  const [githubToken, setGithubToken] = useState("");
  const [reader, setReader] = useState<{ enabled: boolean; base_url: string; api_key: string } | null>(null);
  const [twitter, setTwitter] = useState<{ bearer_token: string; extract_base_url: string } | null>(null);

  useEffect(() => {
    if (settings.data) {
      setAi(settings.data.ai as AISettings);
      setTrending(settings.data.trending as TrendingSettings);
      setBackup(settings.data.backup as BackupSettings);
      const github = (settings.data.github ?? {}) as { token?: string };
      const readerCfg = (settings.data.reader ?? {}) as { enabled?: boolean; base_url?: string; api_key?: string };
      const twitterCfg = (settings.data.twitter ?? {}) as { bearer_token?: string; extract_base_url?: string };
      setGithubToken(github.token ?? "");
      setReader({
        enabled: readerCfg.enabled ?? true,
        base_url: readerCfg.base_url ?? "https://r.jina.ai",
        api_key: readerCfg.api_key ?? "",
      });
      setTwitter({
        bearer_token: twitterCfg.bearer_token ?? "",
        extract_base_url: twitterCfg.extract_base_url ?? "",
      });
    }
  }, [settings.data]);

  const saveGithub = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("github", patch),
    onSuccess: () => {
      setMessage("GitHub 设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveReader = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("reader", patch),
    onSuccess: () => {
      setMessage("Reader 设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveTwitter = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("twitter", patch),
    onSuccess: () => {
      setMessage("Twitter 设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveAi = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("ai", patch),
    onSuccess: () => {
      setMessage("AI 设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveTrending = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("trending", patch),
    onSuccess: () => {
      setMessage("热点设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["trending", "sources"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveBackup = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("backup", patch),
    onSuccess: () => {
      setMessage("备份设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const testAi = useMutation({
    mutationFn: () => api.aiTest(),
    onSuccess: (result) => setMessage(result.ok ? `连通正常：${result.message}` : `连通失败：${result.message}`),
    onError: (error) => setMessage(`测试失败：${(error as ApiError).message}`),
  });

  const backupNow = useMutation({
    mutationFn: () => api.createBackup(),
    onSuccess: (result) => {
      setMessage(`备份完成：${result.filename}（${result.integrity}）`);
      queryClient.invalidateQueries({ queryKey: ["backups"] });
    },
    onError: (error) => setMessage(`备份失败：${(error as ApiError).message}`),
  });

  const deleteBackup = useMutation({
    mutationFn: (filename: string) => api.deleteBackup(filename),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["backups"] }),
  });

  if (settings.isPending || !ai || !trending || !backup) {
    return (
      <div className="flex justify-center py-24">
        <Spinner />
      </div>
    );
  }

  const providerConfig = (name: string): ProviderConfig => {
    const sections = (ai as unknown as Record<string, ProviderConfig | Record<string, ProviderConfig>>);
    const section = sections[name];
    if (section && typeof section === "object" && "api_key" in section) {
      return section as ProviderConfig;
    }
    return { api_key: "", model: "", base_url: "" };
  };

  const updateProviderField = (name: string, field: keyof ProviderConfig, value: string) => {
    setAi({
      ...ai,
      [name]: { ...providerConfig(name), [field]: value },
    } as AISettings);
  };

  const info = system.data;

  return (
    <div className="mx-auto max-w-3xl p-6">
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-lg font-bold">设置</h1>
        {message && <span className="text-xs text-success">{message}</span>}
      </div>

      <Section title="AI 服务">
        <Field label="Provider">
          <Select
            value={ai.provider}
            onChange={(e) => setAi({ ...ai, provider: e.target.value })}
            className="max-w-72"
          >
            {providers.data?.providers.map((p) => (
              <option key={p.name} value={p.name}>
                {PROVIDER_LABELS[p.name] ?? p.label}
              </option>
            ))}
          </Select>
        </Field>
        {ai.provider !== "mock" && (
          <>
            <Field label="API Key">
              <Input
                className="max-w-72"
                type="password"
                placeholder="留空表示不修改；输入后点击保存"
                value={providerConfig(ai.provider).api_key}
                onChange={(e) => updateProviderField(ai.provider, "api_key", e.target.value)}
              />
            </Field>
            <Field label="模型">
              <Input
                className="max-w-72"
                placeholder={providers.data?.providers.find((p) => p.name === ai.provider)?.default_model ?? "model"}
                value={providerConfig(ai.provider).model}
                onChange={(e) => updateProviderField(ai.provider, "model", e.target.value)}
              />
            </Field>
            {(ai.provider === "openai" || ai.provider === "openai_compatible") && (
              <Field label="Base URL">
                <Input
                  className="max-w-72"
                  placeholder={ai.provider === "openai" ? "https://api.openai.com/v1" : "例如 http://127.0.0.1:11434/v1"}
                  value={providerConfig(ai.provider).base_url}
                  onChange={(e) => updateProviderField(ai.provider, "base_url", e.target.value)}
                />
              </Field>
            )}
          </>
        )}
        <div className="flex gap-2">
          <Button onClick={() => saveAi.mutate({ ...ai })} disabled={saveAi.isPending}>
            保存 AI 设置
          </Button>
          <Button variant="outline" onClick={() => testAi.mutate()} disabled={testAi.isPending}>
            测试连通
          </Button>
        </div>
        <p className="mt-2 text-[11px] text-muted/70">
          密钥保存在本地数据库（settings 表），API 返回时脱敏；不配置时使用 Mock 可离线体验。
        </p>
      </Section>

      <Section title="热点采集">
        <Field label="定时采集">
          <Checkbox
            checked={trending.enabled}
            onChange={(e) => setTrending({ ...trending, enabled: e.target.checked })}
          />
          <span className="text-xs text-muted">启用后按间隔自动入队</span>
        </Field>
        <Field label="来源">
          <div className="flex gap-3">
            {sources.data?.map((s) => (
              <label key={s.name} className="flex items-center gap-1.5 text-[13px]">
                <Checkbox
                  checked={trending.sources.includes(s.name)}
                  onChange={(e) => {
                    const next = e.target.checked
                      ? [...trending.sources, s.name]
                      : trending.sources.filter((name) => name !== s.name);
                    setTrending({ ...trending, sources: next });
                  }}
                />
                {s.label}
              </label>
            ))}
          </div>
        </Field>
        <Field label="每源条数上限">
          <Input
            type="number"
            className="w-24"
            value={trending.max_per_source}
            onChange={(e) => setTrending({ ...trending, max_per_source: Number(e.target.value) })}
          />
        </Field>
        <Field label="间隔（分钟）">
          <Input
            type="number"
            className="w-24"
            value={trending.schedule_interval_minutes}
            onChange={(e) =>
              setTrending({ ...trending, schedule_interval_minutes: Number(e.target.value) })
            }
          />
          <span className="text-xs text-muted">0 表示关闭定时采集</span>
        </Field>
        <Button onClick={() => saveTrending.mutate({ ...trending })} disabled={saveTrending.isPending}>
          保存热点设置
        </Button>
      </Section>

      <Section title="备份">
        <Field label="自动备份间隔">
          <Input
            type="number"
            className="w-24"
            value={backup.interval_hours}
            onChange={(e) => setBackup({ ...backup, interval_hours: Number(e.target.value) })}
          />
          <span className="text-xs text-muted">小时；0 表示关闭定时备份</span>
        </Field>
        <Field label="保留份数">
          <Input
            type="number"
            className="w-24"
            value={backup.retention}
            onChange={(e) => setBackup({ ...backup, retention: Number(e.target.value) })}
          />
        </Field>
        <div className="flex gap-2">
          <Button onClick={() => saveBackup.mutate({ ...backup })} disabled={saveBackup.isPending}>
            保存备份设置
          </Button>
          <Button variant="outline" onClick={() => backupNow.mutate()} disabled={backupNow.isPending}>
            <DatabaseBackup size={14} /> 立即备份
          </Button>
        </div>
        <ul className="mt-3 max-h-40 overflow-y-auto text-[12px]">
          {backups.data?.map((item) => (
            <li key={item.filename} className="flex items-center justify-between py-1.5">
              <span className="text-muted">
                {item.filename} · {formatBytes(item.size_bytes)} · {formatTime(item.created_at)}
              </span>
              <Button
                variant="ghost"
                size="icon"
                aria-label="删除备份"
                onClick={() => deleteBackup.mutate(item.filename)}
              >
                <Trash2 size={13} className="text-danger" />
              </Button>
            </li>
          ))}
        </ul>
      </Section>

      <Section title="GitHub 采集">
        <Field label="Token（可选）">
          <Input
            className="max-w-72"
            type="password"
            placeholder="不配置走匿名 API（60 次/小时）；配置后 5000 次/小时"
            value={githubToken}
            onChange={(e) => setGithubToken(e.target.value)}
          />
        </Field>
        <div className="flex gap-2">
          <Button onClick={() => saveGithub.mutate({ token: githubToken === "" ? null : githubToken })} disabled={saveGithub.isPending}>
            保存 GitHub 设置
          </Button>
          <Button variant="outline" onClick={() => saveGithub.mutate({ token: null })} disabled={saveGithub.isPending}>
            清除 Token
          </Button>
        </div>
        <p className="mt-2 text-[11px] text-muted/70">
          Token 保存在本地数据库，API 返回时脱敏；匿名限流用尽时抓取任务会给出重置时间提示。
        </p>
      </Section>

      <Section title="Reader / Wayback（博客降级）">
        <Field label="Reader API">
          <Checkbox
            checked={reader?.enabled ?? true}
            onChange={(e) => setReader({ ...(reader ?? { base_url: "https://r.jina.ai", api_key: "" }), enabled: e.target.checked })}
          />
          <Input
            className="max-w-56"
            placeholder="https://r.jina.ai"
            value={reader?.base_url ?? ""}
            onChange={(e) => setReader({ enabled: reader?.enabled ?? true, base_url: e.target.value, api_key: reader?.api_key ?? "" })}
          />
        </Field>
        <Field label="Reader Key（可选）">
          <Input
            className="max-w-72"
            type="password"
            placeholder="留空使用免费额度"
            value={reader?.api_key ?? ""}
            onChange={(e) => setReader({ enabled: reader?.enabled ?? true, base_url: reader?.base_url ?? "https://r.jina.ai", api_key: e.target.value })}
          />
        </Field>
        <Button onClick={() => saveReader.mutate({ ...reader })} disabled={saveReader.isPending}>
          保存 Reader 设置
        </Button>
        <p className="mt-2 text-[11px] text-muted/70">
          直连抓取失败时按 Reader → Wayback 存档 → 手动粘贴 降级。
        </p>
      </Section>

      <Section title="X / Twitter">
        <Field label="官方 API Token">
          <Input
            className="max-w-72"
            type="password"
            placeholder="Bearer Token（可选）"
            value={twitter?.bearer_token ?? ""}
            onChange={(e) => setTwitter({ ...(twitter ?? { extract_base_url: "" }), bearer_token: e.target.value })}
          />
        </Field>
        <Field label="提取服务">
          <Input
            className="max-w-72"
            placeholder="如 https://api.fxtwitter.com（空 = 关闭）"
            value={twitter?.extract_base_url ?? ""}
            onChange={(e) => setTwitter({ bearer_token: twitter?.bearer_token ?? "", extract_base_url: e.target.value })}
          />
        </Field>
        <Button onClick={() => saveTwitter.mutate({ ...twitter })} disabled={saveTwitter.isPending}>
          保存 Twitter 设置
        </Button>
        <p className="mt-2 text-[11px] text-muted/70">
          能力阶梯：官方 API → 提取服务 → 公开页面（通常不可行）→ 手动粘贴。
        </p>
      </Section>

      <Section title="数据目录">
        <div className="grid gap-y-1.5 text-[12px]">
          <span className="text-muted">根目录（MEDIAFLOW_DATA_HOME 可改）</span>
          <span className="break-all">{info?.data_home ?? "-"}</span>
          {Object.entries(info?.dirs ?? {}).map(([name, path]) => (
            <div key={name} className="contents">
              <span className="text-muted">{name}/</span>
              <span className="break-all">{path}</span>
            </div>
          ))}
        </div>
        <p className="mt-2 text-[11px] text-muted/70">
          数据库 {formatBytes(info?.database_size_bytes ?? 0)} · 素材 {info?.storage.files ?? 0} 个（
          {formatBytes(info?.storage.bytes ?? 0)}）
        </p>
      </Section>
    </div>
  );
}
