/** 把同源本地图片下载到用户设备，保留原始文件字节与可读文件名。 */

function defaultFilename(src: string): string {
  const clean = src.split("?")[0] || "";
  const base = clean.split("/").pop() || "image.png";
  try {
    return decodeURIComponent(base);
  } catch {
    return base;
  }
}

function triggerAnchor(href: string, filename: string): void {
  const anchor = document.createElement("a");
  anchor.href = href;
  anchor.download = filename;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

export async function downloadImageFile(src: string, filename?: string): Promise<void> {
  const name = filename || defaultFilename(src);
  try {
    const response = await fetch(src);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    if (typeof URL.createObjectURL === "function") {
      const url = URL.createObjectURL(blob);
      triggerAnchor(url, name);
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      return;
    }
  } catch {
    // 跨域或网络异常时退回直接链接下载
  }
  triggerAnchor(src, name);
}
