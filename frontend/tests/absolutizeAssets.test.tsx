import { describe, expect, it } from "vitest";
import { absolutizeAssetHtml } from "@/lib/render";

describe("preview local asset urls", () => {
  it("给 iframe 预览 HTML 的本地图片补站点前缀", () => {
    const html = '<p><img src="/files/a.png"><img src="https://x.dev/b.png"></p>';
    const out = absolutizeAssetHtml(html);
    expect(out).toContain('src="http');
    expect(out).toContain("/files/a.png");
    expect(out).toContain("https://x.dev/b.png");
  });

  it("没有 /files 图片时不改动 HTML", () => {
    const html = "<p>纯文本</p>";
    expect(absolutizeAssetHtml(html)).toBe(html);
  });
});
