import {
  AtSign,
  CheckCircle2,
  Eye,
  EyeOff,
  Github,
  Globe,
  Info,
  KeyRound,
  Radio,
  RotateCcw,
  Save,
  ShieldCheck,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { cn } from "@/lib/utils";

export const PUBLIC_READER_URL = "https://r.jina.ai";
export const PUBLIC_TWITTER_EXTRACT_URL = "https://api.fxtwitter.com";

export interface GithubSettingsState {
  token: string;
}

export interface ReaderSettingsState {
  enabled: boolean;
  base_url: string;
  api_key: string;
}

export interface TwitterSettingsState {
  bearer_token: string;
  extract_base_url: string;
}

export function normalizeGithubSettings(raw: unknown): GithubSettingsState {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return { token: typeof obj.token === "string" ? obj.token : "" };
}

export function normalizeReaderSettings(raw: unknown): ReaderSettingsState {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return {
    enabled: typeof obj.enabled === "boolean" ? obj.enabled : true,
    base_url: typeof obj.base_url === "string" ? obj.base_url : PUBLIC_READER_URL,
    api_key: typeof obj.api_key === "string" ? obj.api_key : "",
  };
}

export function normalizeTwitterSettings(raw: unknown): TwitterSettingsState {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return {
    bearer_token: typeof obj.bearer_token === "string" ? obj.bearer_token : "",
    extract_base_url:
      typeof obj.extract_base_url === "string" ? obj.extract_base_url : PUBLIC_TWITTER_EXTRACT_URL,
  };
}

function isMasked(value: string): boolean {
  return value.includes("****") || (/^\*+$/.test(value) && value.length > 0);
}

function isPublicUrl(value: string, publicUrl: string): boolean {
  return value.trim().replace(/\/+$/, "") === publicUrl;
}

function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors cursor-pointer",
        checked ? "bg-primary" : "bg-border",
      )}
    >
      <span
        className={cn(
          "absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform",
          checked ? "translate-x-[18px]" : "translate-x-[2px]",
        )}
      />
    </button>
  );
}

function SecretInput({
  id,
  value,
  onChange,
  placeholder,
  autoComplete = "off",
  ariaLabel,
}: {
  id: string;
  value: string;
  onChange: (next: string) => void;
  placeholder?: string;
  autoComplete?: string;
  ariaLabel?: string;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="relative">
      <Input
        id={id}
        type={visible ? "text" : "password"}
        className="pr-9 font-mono text-[12px]"
        autoComplete={autoComplete}
        spellCheck={false}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <button
        type="button"
        aria-label={ariaLabel ?? (visible ? "隐藏密钥" : "显示密钥")}
        className="absolute top-1/2 right-1.5 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded text-muted transition-colors hover:bg-muted-bg hover:text-foreground cursor-pointer"
        onClick={() => setVisible((v) => !v)}
      >
        {visible ? <EyeOff size={14} /> : <Eye size={14} />}
      </button>
    </div>
  );
}

type ServiceKey = "github" | "reader" | "twitter";

const SERVICE_ORDER: ServiceKey[] = ["github", "reader", "twitter"];

const SERVICE_META: Record<
  ServiceKey,
  { title: string; subtitle: string; icon: LucideIcon; accent: string }
> = {
  github: {
    title: "GitHub 采集",
    subtitle: "仓库 / README / 目录树",
    icon: Github,
    accent: "bg-muted-bg text-foreground",
  },
  reader: {
    title: "Reader / Wayback",
    subtitle: "博客正文降级抓取",
    icon: Globe,
    accent: "bg-info-bg text-info",
  },
  twitter: {
    title: "X / Twitter",
    subtitle: "推文与线程抓取",
    icon: AtSign,
    accent: "bg-muted-bg text-foreground",
  },
};

interface ExternalServicesPanelProps {
  github: GithubSettingsState;
  savedGithub: GithubSettingsState;
  reader: ReaderSettingsState;
  savedReader: ReaderSettingsState;
  twitter: TwitterSettingsState;
  savedTwitter: TwitterSettingsState;
  onChangeGithub: (next: GithubSettingsState) => void;
  onChangeReader: (next: ReaderSettingsState) => void;
  onChangeTwitter: (next: TwitterSettingsState) => void;
  onSaveGithub: (patch: Record<string, unknown>) => void;
  onSaveReader: (patch: Record<string, unknown>) => void;
  onSaveTwitter: (patch: Record<string, unknown>) => void;
  savingGithub: boolean;
  savingReader: boolean;
  savingTwitter: boolean;
}

export function ExternalServicesPanel({
  github,
  savedGithub,
  reader,
  savedReader,
  twitter,
  savedTwitter,
  onChangeGithub,
  onChangeReader,
  onChangeTwitter,
  onSaveGithub,
  onSaveReader,
  onSaveTwitter,
  savingGithub,
  savingReader,
  savingTwitter,
}: ExternalServicesPanelProps) {
  const [active, setActive] = useState<ServiceKey>("github");

  useEffect(() => {
    const syncFromHash = () => {
      const hash = window.location.hash;
      if (hash === "#settings-github") setActive("github");
      else if (hash === "#settings-reader") setActive("reader");
      else if (hash === "#settings-twitter") setActive("twitter");
    };
    syncFromHash();
    window.addEventListener("hashchange", syncFromHash);
    return () => window.removeEventListener("hashchange", syncFromHash);
  }, []);

  const githubConfigured = Boolean(savedGithub.token.trim());
  const readerPublic = !reader.base_url.trim() || isPublicUrl(reader.base_url, PUBLIC_READER_URL);
  const twitterOfficial = Boolean(savedTwitter.bearer_token.trim());
  const twitterExtractPublic = isPublicUrl(
    savedTwitter.extract_base_url,
    PUBLIC_TWITTER_EXTRACT_URL,
  );
  const twitterExtractCustom = Boolean(savedTwitter.extract_base_url.trim()) && !twitterExtractPublic;

  const serviceStatus: Record<
    ServiceKey,
    { tone: "success" | "info" | "warning" | "muted"; label: string }
  > = {
    github: githubConfigured
      ? { tone: "success", label: "Token 已配置" }
      : { tone: "info", label: "公共匿名 API" },
    reader: savedReader.enabled
      ? savedReader.api_key.trim()
        ? { tone: "success", label: "已配置 Key" }
        : { tone: "info", label: "公共 Reader" }
      : { tone: "muted", label: "已关闭" },
    twitter: twitterOfficial
      ? { tone: "success", label: "官方 API 已配置" }
      : savedTwitter.extract_base_url.trim()
        ? twitterExtractPublic
          ? { tone: "info", label: "公共提取服务" }
          : { tone: "success", label: "自建提取服务" }
        : { tone: "muted", label: "仅手动粘贴" },
  };

  const publicDefaultCount =
    (githubConfigured ? 0 : 1) +
    (savedReader.enabled && !savedReader.api_key.trim() ? 1 : 0) +
    (twitterOfficial ? 0 : savedTwitter.extract_base_url.trim() ? 1 : 0);

  const githubDirty = github.token !== savedGithub.token;
  const readerDirty =
    reader.enabled !== savedReader.enabled ||
    reader.base_url !== savedReader.base_url ||
    reader.api_key !== savedReader.api_key;
  const twitterDirty =
    twitter.bearer_token !== savedTwitter.bearer_token ||
    twitter.extract_base_url !== savedTwitter.extract_base_url;

  const meta = SERVICE_META[active];
  const ActiveIcon = meta.icon;
  const activeDirty =
    active === "github" ? githubDirty : active === "reader" ? readerDirty : twitterDirty;
  const activeSaving =
    active === "github" ? savingGithub : active === "reader" ? savingReader : savingTwitter;

  return (
    <div>
      {/* 摘要栏 */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-muted-bg/50 px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-info-bg text-info">
            <Radio size={16} />
          </span>
          <div className="min-w-0">
            <div className="text-[13px] font-medium">公共数据源优先，缺失凭证才需自行配置</div>
            <div className="mt-0.5 text-[11px] leading-relaxed text-muted">
              GitHub 匿名 API、公共 Reader 节点（r.jina.ai）与公共 X 提取服务（fxtwitter）可直接使用；
              密钥只保存在本地数据库，接口返回时脱敏。
            </div>
          </div>
        </div>
        <Badge tone={publicDefaultCount > 0 ? "info" : "success"}>
          {publicDefaultCount > 0 ? `${publicDefaultCount} 项使用公共默认` : "全部使用自定义配置"}
        </Badge>
      </div>

      {/* 服务选择卡片 */}
      <div
        role="tablist"
        aria-label="外部服务"
        className="mb-4 grid grid-cols-1 gap-2 sm:grid-cols-3"
      >
        {SERVICE_ORDER.map((key) => {
          const item = SERVICE_META[key];
          const ItemIcon = item.icon;
          const status = serviceStatus[key];
          const selected = active === key;
          const dirty =
            key === "github" ? githubDirty : key === "reader" ? readerDirty : twitterDirty;
          return (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => setActive(key)}
              className={cn(
                "group relative flex items-start gap-2.5 rounded-lg border p-3 text-left transition-all cursor-pointer",
                selected
                  ? "border-primary bg-primary/5 ring-1 ring-primary"
                  : "border-border bg-white hover:border-primary/40 hover:bg-muted-bg/40",
              )}
            >
              <span
                className={cn(
                  "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-md",
                  item.accent,
                )}
              >
                <ItemIcon size={16} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-[13px] font-semibold">{item.title}</span>
                  {dirty && (
                    <span
                      className="h-1.5 w-1.5 shrink-0 rounded-full bg-warning"
                      title="有未保存修改"
                    />
                  )}
                </div>
                <div className="mt-0.5 truncate text-[11px] text-muted">{item.subtitle}</div>
                <Badge tone={status.tone} className="mt-1.5">
                  {status.label}
                </Badge>
              </div>
            </button>
          );
        })}
      </div>

      {/* 当前服务配置 */}
      <div className="overflow-hidden rounded-lg border border-border bg-white">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <span
              className={cn(
                "flex h-6 w-6 shrink-0 items-center justify-center rounded-md",
                meta.accent,
              )}
            >
              <ActiveIcon size={13} />
            </span>
            <span className="text-[13px] font-semibold">{meta.title}</span>
            <span className="truncate text-[11px] text-muted">{meta.subtitle}</span>
          </div>
          <div className="flex items-center gap-2">
            {activeDirty && <Badge tone="warning">有未保存修改</Badge>}
            <Badge tone={serviceStatus[active].tone}>{serviceStatus[active].label}</Badge>
          </div>
        </div>

        <div className="p-3.5">
          {active === "github" && (
            <>
              <div className="mb-1 flex items-center justify-between gap-2">
                <label htmlFor="github-token" className="text-[12px] font-medium">
                  Personal Access Token（可选）
                </label>
                {github.token && (
                  <button
                    type="button"
                    className="text-[11px] text-muted underline-offset-2 hover:text-danger hover:underline cursor-pointer"
                    onClick={() => onChangeGithub({ token: "" })}
                  >
                    清除 Token
                  </button>
                )}
              </div>
              <SecretInput
                id="github-token"
                value={github.token}
                onChange={(value) => onChangeGithub({ token: value })}
                placeholder="留空即使用公共匿名 API（60 次/小时）"
                ariaLabel="显示或隐藏 GitHub Token"
              />
              <div className="mt-2 flex items-start gap-1.5 text-[11px] leading-relaxed text-muted">
                {isMasked(github.token) ? (
                  <>
                    <ShieldCheck size={12} className="mt-0.5 shrink-0 text-success" />
                    <span>
                      已保存 Token（脱敏显示），保持不动即可；输入新值会覆盖旧 Token。
                    </span>
                  </>
                ) : (
                  <>
                    <Info size={12} className="mt-0.5 shrink-0" />
                    <span>
                      公共匿名 API 每小时 60 次，无需配置；配置 Token 后提升到 5,000 次/小时，
                      匿名限流用尽时抓取任务会给出重置时间提示。
                    </span>
                  </>
                )}
              </div>
              <div className="mt-3 grid grid-cols-2 gap-2 sm:max-w-md">
                <div className="rounded-md border border-border bg-muted-bg/40 px-2.5 py-2">
                  <div className="flex items-center gap-1.5 text-[11px] text-muted">
                    <Globe size={12} /> 公共匿名 API
                  </div>
                  <div className="mt-0.5 text-[12px] font-medium">60 次 / 小时</div>
                </div>
                <div className="rounded-md border border-border bg-muted-bg/40 px-2.5 py-2">
                  <div className="flex items-center gap-1.5 text-[11px] text-muted">
                    <KeyRound size={12} /> 配置 Token 后
                  </div>
                  <div className="mt-0.5 text-[12px] font-medium">5,000 次 / 小时</div>
                </div>
              </div>
            </>
          )}

          {active === "reader" && (
            <>
              <div className="mb-3 flex items-center justify-between gap-2 rounded-md border border-border bg-muted-bg/40 px-3 py-2">
                <div className="flex items-center gap-2">
                  <UserRound size={14} className="text-info" />
                  <div>
                    <div className="text-[12px] font-medium">启用 Reader 降级抓取</div>
                    <div className="text-[11px] text-muted">
                      直连失败时按 Reader → Wayback 存档 → 手动粘贴 降级
                    </div>
                  </div>
                </div>
                <Toggle
                  checked={reader.enabled}
                  onChange={(next) => onChangeReader({ ...reader, enabled: next })}
                  label="启用 Reader 降级抓取"
                />
              </div>

              <div className="mb-3">
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="reader-base-url" className="flex items-center gap-1.5 text-[12px] font-medium">
                    Reader API 地址
                    {readerPublic ? (
                      <Badge tone="info" className="font-normal">
                        公共默认
                      </Badge>
                    ) : (
                      <Badge tone="success" className="font-normal">
                        自定义
                      </Badge>
                    )}
                  </label>
                  {!readerPublic && (
                    <button
                      type="button"
                      className="text-[11px] text-primary underline-offset-2 hover:underline cursor-pointer"
                      onClick={() =>
                        onChangeReader({ ...reader, base_url: PUBLIC_READER_URL })
                      }
                    >
                      使用公共 Reader
                    </button>
                  )}
                </div>
                <div className="relative">
                  <Globe
                    size={13}
                    className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted"
                  />
                  <Input
                    id="reader-base-url"
                    className="pl-7 font-mono text-[12px]"
                    placeholder={PUBLIC_READER_URL}
                    value={reader.base_url}
                    onChange={(e) => onChangeReader({ ...reader, base_url: e.target.value })}
                  />
                </div>
                <div className="mt-1.5 text-[11px] leading-relaxed text-muted">
                  默认使用公共 Reader 节点；如自建 Reader 或使用代理服务，可替换为自定义地址。
                </div>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="reader-api-key" className="text-[12px] font-medium">
                    Reader Key（可选）
                  </label>
                  {reader.api_key && (
                    <button
                      type="button"
                      className="text-[11px] text-muted underline-offset-2 hover:text-danger hover:underline cursor-pointer"
                      onClick={() => onChangeReader({ ...reader, api_key: "" })}
                    >
                      清除 Key
                    </button>
                  )}
                </div>
                <SecretInput
                  id="reader-api-key"
                  value={reader.api_key}
                  onChange={(value) => onChangeReader({ ...reader, api_key: value })}
                  placeholder="留空使用公共免费额度"
                  ariaLabel="显示或隐藏 Reader Key"
                />
                <div className="mt-1.5 flex items-start gap-1.5 text-[11px] leading-relaxed text-muted">
                  {isMasked(reader.api_key) ? (
                    <>
                      <ShieldCheck size={12} className="mt-0.5 shrink-0 text-success" />
                      <span>已保存 Key（脱敏显示），接口返回与日志均不出现明文。</span>
                    </>
                  ) : (
                    <>
                      <Info size={12} className="mt-0.5 shrink-0" />
                      <span>公共节点通常有免费额度；留空即可直接使用公共额度。</span>
                    </>
                  )}
                </div>
              </div>
            </>
          )}

          {active === "twitter" && (
            <>
              <div className="mb-3">
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="twitter-bearer-token" className="text-[12px] font-medium">
                    官方 API Bearer Token（可选）
                  </label>
                  {twitter.bearer_token && (
                    <button
                      type="button"
                      className="text-[11px] text-muted underline-offset-2 hover:text-danger hover:underline cursor-pointer"
                      onClick={() => onChangeTwitter({ ...twitter, bearer_token: "" })}
                    >
                      清除 Token
                    </button>
                  )}
                </div>
                <SecretInput
                  id="twitter-bearer-token"
                  value={twitter.bearer_token}
                  onChange={(value) => onChangeTwitter({ ...twitter, bearer_token: value })}
                  placeholder="留空则优先走公共提取服务"
                  ariaLabel="显示或隐藏 Twitter Bearer Token"
                />
                <div className="mt-1.5 flex items-start gap-1.5 text-[11px] leading-relaxed text-muted">
                  {isMasked(twitter.bearer_token) ? (
                    <>
                      <ShieldCheck size={12} className="mt-0.5 shrink-0 text-success" />
                      <span>已保存官方 API Token（脱敏显示）；抓取时优先调用官方接口。</span>
                    </>
                  ) : (
                    <>
                      <Info size={12} className="mt-0.5 shrink-0" />
                      <span>官方 API 需要 X 开发者账号；未配置时自动降级到公共提取服务。</span>
                    </>
                  )}
                </div>
              </div>

              <div className="mb-3">
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="twitter-extract-url" className="flex items-center gap-1.5 text-[12px] font-medium">
                    提取服务地址
                    {twitterExtractPublic ? (
                      <Badge tone="info" className="font-normal">
                        公共默认
                      </Badge>
                    ) : twitterExtractCustom ? (
                      <Badge tone="success" className="font-normal">
                        自定义
                      </Badge>
                    ) : (
                      <Badge tone="muted" className="font-normal">
                        已关闭
                      </Badge>
                    )}
                  </label>
                  {!twitterExtractPublic && (
                    <button
                      type="button"
                      className="text-[11px] text-primary underline-offset-2 hover:underline cursor-pointer"
                      onClick={() =>
                        onChangeTwitter({
                          ...twitter,
                          extract_base_url: PUBLIC_TWITTER_EXTRACT_URL,
                        })
                      }
                    >
                      使用公共提取服务
                    </button>
                  )}
                </div>
                <div className="relative">
                  <Globe
                    size={13}
                    className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted"
                  />
                  <Input
                    id="twitter-extract-url"
                    className="pl-7 font-mono text-[12px]"
                    placeholder={PUBLIC_TWITTER_EXTRACT_URL}
                    value={twitter.extract_base_url}
                    onChange={(e) =>
                      onChangeTwitter({ ...twitter, extract_base_url: e.target.value })
                    }
                  />
                </div>
                <div className="mt-1.5 text-[11px] leading-relaxed text-muted">
                  默认使用公共 fxtwitter 兼容接口；留空则关闭提取服务，仅尝试公开页面与手动粘贴。
                </div>
              </div>

              <div className="rounded-md border border-border bg-muted-bg/40 px-3 py-2.5">
                <div className="mb-2 text-[11px] font-medium text-muted">抓取能力阶梯</div>
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span
                    className={cn(
                      "inline-flex items-center gap-1 rounded-full border px-2 py-0.5",
                      twitterOfficial
                        ? "border-success/30 bg-success-bg text-success"
                        : "border-border text-muted",
                    )}
                  >
                    {twitterOfficial ? <CheckCircle2 size={11} /> : null}
                    官方 API{twitterOfficial ? "已配置" : "未配置"}
                  </span>
                  <span className="text-muted">→</span>
                  <span
                    className={cn(
                      "inline-flex items-center gap-1 rounded-full border px-2 py-0.5",
                      twitterExtractPublic || twitterExtractCustom
                        ? "border-success/30 bg-success-bg text-success"
                        : "border-border text-muted",
                    )}
                  >
                    {(twitterExtractPublic || twitterExtractCustom) && <CheckCircle2 size={11} />}
                    提取服务{twitterExtractPublic ? "（公共）" : twitterExtractCustom ? "（自建）" : "已关闭"}
                  </span>
                  <span className="text-muted">→</span>
                  <span className="rounded-full border border-border px-2 py-0.5 text-muted">
                    公开页面（通常不可用）
                  </span>
                  <span className="text-muted">→</span>
                  <span className="rounded-full border border-border px-2 py-0.5 text-muted">
                    手动粘贴
                  </span>
                </div>
              </div>
            </>
          )}

          {/* 操作栏 */}
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-border pt-3.5">
            {active === "github" && (
              <Button
                onClick={() =>
                  onSaveGithub({ token: github.token === "" ? null : github.token })
                }
                disabled={savingGithub}
              >
                <Save size={14} />
                {savingGithub ? "保存中..." : "保存 GitHub 设置"}
              </Button>
            )}
            {active === "reader" && (
              <Button onClick={() => onSaveReader({ ...reader })} disabled={savingReader}>
                <Save size={14} />
                {savingReader ? "保存中..." : "保存 Reader 设置"}
              </Button>
            )}
            {active === "twitter" && (
              <Button onClick={() => onSaveTwitter({ ...twitter })} disabled={savingTwitter}>
                <Save size={14} />
                {savingTwitter ? "保存中..." : "保存 Twitter 设置"}
              </Button>
            )}
            <Button
              variant="ghost"
              onClick={() => {
                if (active === "github") onChangeGithub(savedGithub);
                if (active === "reader") onChangeReader(savedReader);
                if (active === "twitter") onChangeTwitter(savedTwitter);
              }}
              disabled={!activeDirty || activeSaving}
            >
              <RotateCcw size={13} />
              恢复已保存
            </Button>
            <span className="ml-auto text-[11px] text-muted">
              {activeDirty ? "当前服务有未保存修改" : "修改后请保存"}
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
