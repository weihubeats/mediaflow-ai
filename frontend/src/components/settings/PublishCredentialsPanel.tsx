import {
  CheckCircle2,
  Eye,
  EyeOff,
  FileText,
  Globe,
  Info,
  KeyRound,
  MessageSquare,
  RotateCcw,
  Save,
  ShieldCheck,
} from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { Input, Select } from "@/components/ui/Input";
import { cn } from "@/lib/utils";

export interface PublishSettingsState {
  wechat: {
    app_id: string;
    app_secret: string;
    thumb_media_id: string;
    author: string;
    publish_mode: string;
  };
  twitter: {
    consumer_key: string;
    consumer_secret: string;
    access_token: string;
    access_token_secret: string;
  };
  wordpress: {
    base_url: string;
    username: string;
    application_password: string;
    default_status: string;
  };
}

export function normalizePublishSettings(raw: unknown): PublishSettingsState {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, Record<string, unknown>>;
  const text = (section: Record<string, unknown> | undefined, key: string, fallback = "") =>
    typeof section?.[key] === "string" ? (section[key] as string) : fallback;
  const wx = obj.wechat;
  const tw = obj.twitter;
  const wp = obj.wordpress;
  return {
    wechat: {
      app_id: text(wx, "app_id"),
      app_secret: text(wx, "app_secret"),
      thumb_media_id: text(wx, "thumb_media_id"),
      author: text(wx, "author"),
      publish_mode: text(wx, "publish_mode", "publish"),
    },
    twitter: {
      consumer_key: text(tw, "consumer_key"),
      consumer_secret: text(tw, "consumer_secret"),
      access_token: text(tw, "access_token"),
      access_token_secret: text(tw, "access_token_secret"),
    },
    wordpress: {
      base_url: text(wp, "base_url"),
      username: text(wp, "username"),
      application_password: text(wp, "application_password"),
      default_status: text(wp, "default_status", "publish"),
    },
  };
}

type PlatformKey = "wechat" | "twitter" | "wordpress";
const PLATFORM_ORDER: PlatformKey[] = ["wechat", "twitter", "wordpress"];

const PLATFORM_META: Record<
  PlatformKey,
  { title: string; subtitle: string; description: string; icon: typeof MessageSquare; accent: string }
> = {
  wechat: {
    title: "微信公众号",
    subtitle: "草稿箱 / 发布接口",
    description: "使用公众号 AppID / AppSecret 上传图片、创建草稿并提交发布。",
    icon: MessageSquare,
    accent: "bg-success-bg text-success",
  },
  twitter: {
    title: "X / Twitter",
    subtitle: "API v2 + OAuth 1.0a",
    description: "使用开发者应用的 4 项密钥以 OAuth 1.0a 发布推文。",
    icon: Globe,
    accent: "bg-muted-bg text-foreground",
  },
  wordpress: {
    title: "WordPress",
    subtitle: "REST API + 应用密码",
    description: "通过站点 REST API 上传媒体并创建文章，支持草稿或直接发布。",
    icon: FileText,
    accent: "bg-info-bg text-info",
  },
};

function isMasked(value: string): boolean {
  return value.includes("****") || (/^\*+$/.test(value) && value.length > 0);
}

function requiredFieldsOf(platform: PlatformKey, value: PublishSettingsState): string[] {
  if (platform === "wechat") {
    const out: string[] = [];
    if (!value.wechat.app_id.trim()) out.push("AppID");
    if (!value.wechat.app_secret.trim()) out.push("AppSecret");
    return out;
  }
  if (platform === "twitter") {
    const out: string[] = [];
    if (!value.twitter.consumer_key.trim()) out.push("Consumer Key");
    if (!value.twitter.consumer_secret.trim()) out.push("Consumer Secret");
    if (!value.twitter.access_token.trim()) out.push("Access Token");
    if (!value.twitter.access_token_secret.trim()) out.push("Access Token Secret");
    return out;
  }
  const out: string[] = [];
  if (!value.wordpress.base_url.trim()) out.push("站点地址");
  if (!value.wordpress.username.trim()) out.push("用户名");
  if (!value.wordpress.application_password.trim()) out.push("Application Password");
  return out;
}

function SecretField({
  id,
  label,
  value,
  onChange,
  placeholder,
  hint,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (next: string) => void;
  placeholder?: string;
  hint?: string;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="mb-3">
      <label htmlFor={id} className="mb-1 block text-[12px] font-medium">
        {label}
      </label>
      <div className="relative sm:max-w-md">
        <Input
          id={id}
          type={visible ? "text" : "password"}
          className="pr-9 font-mono text-[12px]"
          autoComplete="off"
          spellCheck={false}
          placeholder={placeholder}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
        <button
          type="button"
          aria-label={visible ? `隐藏 ${label}` : `显示 ${label}`}
          className="absolute top-1/2 right-1.5 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded text-muted transition-colors hover:bg-muted-bg hover:text-foreground cursor-pointer"
          onClick={() => setVisible((v) => !v)}
        >
          {visible ? <EyeOff size={14} /> : <Eye size={14} />}
        </button>
      </div>
      {hint && <div className="mt-1 text-[11px] leading-relaxed text-muted">{hint}</div>}
    </div>
  );
}

function PlainField({
  id,
  label,
  children,
  hint,
}: {
  id: string;
  label: string;
  children: React.ReactNode;
  hint?: string;
}) {
  return (
    <div className="mb-3">
      <label htmlFor={id} className="mb-1 block text-[12px] font-medium">
        {label}
      </label>
      <div className="sm:max-w-md">{children}</div>
      {hint && <div className="mt-1 text-[11px] leading-relaxed text-muted">{hint}</div>}
    </div>
  );
}

interface PublishCredentialsPanelProps {
  publish: PublishSettingsState;
  saved: PublishSettingsState;
  onChange: (next: PublishSettingsState) => void;
  onSave: () => void;
  onReset: () => void;
  saving: boolean;
}

export function PublishCredentialsPanel({
  publish,
  saved,
  onChange,
  onSave,
  onReset,
  saving,
}: PublishCredentialsPanelProps) {
  const [active, setActive] = useState<PlatformKey>("wechat");

  const configuredCount = PLATFORM_ORDER.filter(
    (key) => requiredFieldsOf(key, saved).length === 0,
  ).length;
  const dirty = JSON.stringify(publish) !== JSON.stringify(saved);
  const meta = PLATFORM_META[active];
  const ActiveIcon = meta.icon;
  const missing = requiredFieldsOf(active, publish);
  const savedMissing = requiredFieldsOf(active, saved);
  const savedHasAny =
    active === "wechat"
      ? Boolean(saved.wechat.app_id || saved.wechat.app_secret)
      : active === "twitter"
        ? Boolean(
            saved.twitter.consumer_key ||
              saved.twitter.consumer_secret ||
              saved.twitter.access_token,
          )
        : Boolean(saved.wordpress.base_url || saved.wordpress.username);

  return (
    <div>
      <p className="mb-3 text-[11px] leading-relaxed text-muted/80">
        凭证保存在本地数据库 settings 表，API 返回时脱敏、日志与发布失败记录不出现明文。
        未配置的平台在发布中心明确显示「需要用户授权」，不会模拟发布成功；密钥留空即可清除。
      </p>

      {/* 摘要 */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-muted-bg/50 px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
            <ShieldCheck size={16} />
          </span>
          <div className="min-w-0">
            <div className="text-[13px] font-medium">
              {configuredCount === 0
                ? "尚未配置真实发布平台"
                : `${configuredCount} / 3 个平台凭证完整`}
            </div>
            <div className="mt-0.5 text-[11px] text-muted">
              已实现真实发布；未配置的平台仅支持导出后手动发布，不会伪造发布成功。
            </div>
          </div>
        </div>
        <Badge tone={dirty ? "warning" : configuredCount > 0 ? "success" : "muted"}>
          {dirty ? "有未保存修改" : configuredCount > 0 ? "已保存" : "仅手动导出"}
        </Badge>
      </div>

      {/* 平台卡片 */}
      <div
        role="tablist"
        aria-label="发布平台"
        className="mb-4 grid grid-cols-1 gap-2 sm:grid-cols-3"
      >
        {PLATFORM_ORDER.map((key) => {
          const item = PLATFORM_META[key];
          const ItemIcon = item.icon;
          const missingFields = requiredFieldsOf(key, saved);
          const complete = missingFields.length === 0;
          const selected = active === key;
          return (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => setActive(key)}
              className={cn(
                "flex items-start gap-2.5 rounded-lg border p-3 text-left transition-all cursor-pointer",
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
                  {complete && <CheckCircle2 size={13} className="shrink-0 text-success" />}
                </div>
                <div className="mt-0.5 truncate text-[11px] text-muted">{item.subtitle}</div>
                <Badge tone={complete ? "success" : missingFields.length === 1 ? "warning" : "muted"} className="mt-1.5">
                  {complete ? "凭证完整" : `缺少 ${missingFields.length} 项`}
                </Badge>
              </div>
            </button>
          );
        })}
      </div>

      {/* 当前平台表单 */}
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
            <span className="truncate text-[11px] text-muted">{meta.description}</span>
          </div>
          <div className="flex items-center gap-2">
            <Badge tone="info">已实现真实发布</Badge>
            {missing.length === 0 ? (
              <Badge tone="success">凭证完整</Badge>
            ) : (
              <Badge tone="muted">缺少 {missing.length} 项</Badge>
            )}
          </div>
        </div>

        <div className="p-3.5">
          {active === "wechat" && (
            <>
              <PlainField id="publish-wechat-app-id" label="AppID">
                <Input
                  id="publish-wechat-app-id"
                  placeholder="wx 开头"
                  value={publish.wechat.app_id}
                  onChange={(e) =>
                    onChange({
                      ...publish,
                      wechat: { ...publish.wechat, app_id: e.target.value },
                    })
                  }
                />
              </PlainField>
              <SecretField
                id="publish-wechat-app-secret"
                label="AppSecret"
                value={publish.wechat.app_secret}
                onChange={(value) =>
                  onChange({
                    ...publish,
                    wechat: { ...publish.wechat, app_secret: value },
                  })
                }
                placeholder="已保存则显示脱敏，不修改请保留"
                hint={
                  isMasked(publish.wechat.app_secret)
                    ? "已保存密钥（脱敏显示），保持不动即可；输入新值会覆盖旧密钥。"
                    : "公众号后台「开发 → 基本配置」获取；仅保存在本地数据库。"
                }
              />
              <PlainField
                id="publish-wechat-thumb"
                label="封面 thumb_media_id"
                hint="留空时自动使用正文第一张本地图片上传作为封面。"
              >
                <Input
                  id="publish-wechat-thumb"
                  placeholder="留空时自动使用正文第一张本地图片上传为封面"
                  value={publish.wechat.thumb_media_id}
                  onChange={(e) =>
                    onChange({
                      ...publish,
                      wechat: { ...publish.wechat, thumb_media_id: e.target.value },
                    })
                  }
                />
              </PlainField>
              <div className="grid gap-3 sm:grid-cols-2 sm:max-w-md">
                <PlainField id="publish-wechat-author" label="作者">
                  <Input
                    id="publish-wechat-author"
                    placeholder="最多 16 字"
                    value={publish.wechat.author}
                    onChange={(e) =>
                      onChange({
                        ...publish,
                        wechat: { ...publish.wechat, author: e.target.value },
                      })
                    }
                  />
                </PlainField>
                <PlainField id="publish-wechat-mode" label="发布方式">
                  <Select
                    id="publish-wechat-mode"
                    value={publish.wechat.publish_mode}
                    onChange={(e) =>
                      onChange({
                        ...publish,
                        wechat: { ...publish.wechat, publish_mode: e.target.value },
                      })
                    }
                  >
                    <option value="publish">创建草稿并提交发布</option>
                    <option value="draft">仅保存到草稿箱</option>
                  </Select>
                </PlainField>
              </div>
            </>
          )}

          {active === "twitter" && (
            <>
              <div className="mb-1 grid gap-x-4 sm:grid-cols-2">
                <SecretField
                  id="publish-twitter-consumer-key"
                  label="Consumer Key"
                  value={publish.twitter.consumer_key}
                  onChange={(value) =>
                    onChange({
                      ...publish,
                      twitter: { ...publish.twitter, consumer_key: value },
                    })
                  }
                />
                <SecretField
                  id="publish-twitter-consumer-secret"
                  label="Consumer Secret"
                  value={publish.twitter.consumer_secret}
                  onChange={(value) =>
                    onChange({
                      ...publish,
                      twitter: { ...publish.twitter, consumer_secret: value },
                    })
                  }
                />
                <SecretField
                  id="publish-twitter-access-token"
                  label="Access Token"
                  value={publish.twitter.access_token}
                  onChange={(value) =>
                    onChange({
                      ...publish,
                      twitter: { ...publish.twitter, access_token: value },
                    })
                  }
                />
                <SecretField
                  id="publish-twitter-access-secret"
                  label="Access Token Secret"
                  value={publish.twitter.access_token_secret}
                  onChange={(value) =>
                    onChange({
                      ...publish,
                      twitter: { ...publish.twitter, access_token_secret: value },
                    })
                  }
                />
              </div>
              <div className="flex items-start gap-1.5 text-[11px] leading-relaxed text-muted">
                <KeyRound size={12} className="mt-0.5 shrink-0" />
                <span>
                  在 X 开发者后台创建应用并开启 Read and Write 权限，生成以上 4 项密钥；保存后接口仅返回脱敏值。
                </span>
              </div>
            </>
          )}

          {active === "wordpress" && (
            <>
              <PlainField id="publish-wp-base-url" label="站点地址">
                <Input
                  id="publish-wp-base-url"
                  placeholder="https://your-blog.example.com"
                  value={publish.wordpress.base_url}
                  onChange={(e) =>
                    onChange({
                      ...publish,
                      wordpress: { ...publish.wordpress, base_url: e.target.value },
                    })
                  }
                />
              </PlainField>
              <PlainField id="publish-wp-username" label="用户名">
                <Input
                  id="publish-wp-username"
                  placeholder="WordPress 登录用户名"
                  value={publish.wordpress.username}
                  onChange={(e) =>
                    onChange({
                      ...publish,
                      wordpress: { ...publish.wordpress, username: e.target.value },
                    })
                  }
                />
              </PlainField>
              <SecretField
                id="publish-wp-app-password"
                label="Application Password"
                value={publish.wordpress.application_password}
                onChange={(value) =>
                  onChange({
                    ...publish,
                    wordpress: { ...publish.wordpress, application_password: value },
                  })
                }
                placeholder="WordPress 应用密码（非登录密码）"
                hint={
                  isMasked(publish.wordpress.application_password)
                    ? "已保存应用密码（脱敏显示），保持不动即可。"
                    : "在 WordPress「用户 → 个人资料 → 应用程序密码」生成，不是登录密码。"
                }
              />
              <PlainField id="publish-wp-status" label="默认状态">
                <Select
                  id="publish-wp-status"
                  className="sm:max-w-48"
                  value={publish.wordpress.default_status}
                  onChange={(e) =>
                    onChange({
                      ...publish,
                      wordpress: { ...publish.wordpress, default_status: e.target.value },
                    })
                  }
                >
                  <option value="publish">直接发布</option>
                  <option value="draft">保存为草稿</option>
                </Select>
              </PlainField>
            </>
          )}

          {savedMissing.length > 0 && !savedHasAny && (
            <div className="mt-3 flex items-start gap-1.5 rounded-md border border-warning/30 bg-warning-bg/50 px-3 py-2 text-[11px] leading-relaxed text-foreground">
              <Info size={13} className="mt-0.5 shrink-0 text-warning" />
              <span>
                该平台尚未配置凭证，发布中心会显示「需要用户授权」并引导到本页配置；
                未授权时不会发起真实发布请求。
              </span>
            </div>
          )}

          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-border pt-3.5">
            <Button onClick={onSave} disabled={saving}>
              <Save size={14} />
              {saving ? "保存中..." : "保存发布平台凭证"}
            </Button>
            <Button variant="ghost" onClick={onReset} disabled={!dirty || saving}>
              <RotateCcw size={13} />
              恢复已保存
            </Button>
            <span className="ml-auto text-[11px] text-muted">
              {dirty ? "凭证有未保存修改" : "凭证已保存"}
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
