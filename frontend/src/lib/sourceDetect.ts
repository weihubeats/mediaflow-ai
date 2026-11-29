/** 客户端快速来源识别（纯 URL 判断，服务端 inspect 才做网络探测）。 */

export type DetectedType = "github" | "twitter" | "blog" | "web" | "empty";

const KNOWN_BLOG_HOSTS = [
  "medium.com", "juejin.cn", "zhihu.com", "jianshu.com", "csdn.net",
  "cnblogs.com", "sspai.com", "segmentfault.com", "oschina.net", "v2ex.com",
  "substack.com", "hashnode.dev", "dev.to", "jikipedia.com",
];

export function detectSourceType(input: string): DetectedType {
  const value = input.trim();
  if (!value) return "empty";
  let host = "";
  try {
    const raw = /^https?:\/\//i.test(value) ? value : `https://${value}`;
    host = new URL(raw).hostname.toLowerCase();
  } catch {
    return "web";
  }
  if (host === "twitter.com" || host === "x.com" || host.endsWith(".twitter.com")) return "twitter";
  if (host === "github.com" || host.endsWith(".github.com")) return "github";
  if (KNOWN_BLOG_HOSTS.some((h) => host === h || host.endsWith(`.${h}`))) return "blog";
  return "web";
}

export function detectLabel(type: DetectedType): string {
  switch (type) {
    case "github":
      return "GitHub 仓库";
    case "twitter":
      return "X / Twitter";
    case "blog":
      return "博客文章";
    case "web":
      return "网页";
    case "empty":
      return "";
  }
}

export function isPlausibleUrl(input: string): boolean {
  const value = input.trim();
  if (!value) return false;
  try {
    const raw = /^https?:\/\//i.test(value) ? value : `https://${value}`;
    const parsed = new URL(raw);
    return parsed.hostname.includes(".") && !parsed.hostname.includes(" ");
  } catch {
    return false;
  }
}
