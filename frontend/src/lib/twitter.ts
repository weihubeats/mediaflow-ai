/** X/Twitter 加权长度（与后端 formatting.twitter_weighted_length 保持同一口径）。 */

const URL_RE = /https?:\/\/[^\s\u3000-\u303F\uFF00-\uFFEF]+/g;

function isEmojiCodePoint(cp: number): boolean {
  return (
    (cp >= 0x1f000 && cp <= 0x1faff) ||
    (cp >= 0x2600 && cp <= 0x27bf) ||
    (cp >= 0x2b00 && cp <= 0x2bff) ||
    (cp >= 0x2190 && cp <= 0x21ff) ||
    (cp >= 0x2300 && cp <= 0x23ff) ||
    (cp >= 0x25a0 && cp <= 0x25ff) ||
    (cp >= 0x2934 && cp <= 0x2935) ||
    [
      0x00a9, 0x00ae, 0x203c, 0x2049, 0x2122, 0x2139, 0x3030, 0x303d, 0x3297, 0x3299,
    ].includes(cp)
  );
}

function isRegional(cp: number): boolean {
  return cp >= 0x1f1e6 && cp <= 0x1f1ff;
}

function isSkinTone(cp: number): boolean {
  return cp >= 0x1f3fb && cp <= 0x1f3ff;
}

function isTag(cp: number): boolean {
  return cp >= 0xe0020 && cp <= 0xe007f;
}

function isCjkWide(cp: number): boolean {
  return (
    (cp >= 0x1100 && cp <= 0x115f) ||
    (cp >= 0x2e80 && cp <= 0xa4cf) ||
    (cp >= 0xac00 && cp <= 0xd7a3) ||
    (cp >= 0xf900 && cp <= 0xfaff) ||
    (cp >= 0xfe30 && cp <= 0xfe4f) ||
    (cp >= 0xff00 && cp <= 0xff60) ||
    (cp >= 0xffe0 && cp <= 0xffe6)
  );
}

export function twitterWeightedLength(text: string): number {
  const value = text ?? "";
  const urls = value.match(URL_RE) ?? [];
  let stripped = value;
  for (const url of urls) {
    stripped = stripped.replace(url, "");
  }
  let weight = 23 * urls.length;
  const chars = Array.from(stripped);
  let index = 0;
  while (index < chars.length) {
    const char = chars[index];
    const cp = char.codePointAt(0) ?? 0;
    if ("#*0123456789".includes(char)) {
      let cursor = index + 1;
      if (cursor < chars.length && chars[cursor] === "\ufe0f") cursor += 1;
      if (cursor < chars.length && chars[cursor] === "\u20e3") {
        weight += 2;
        index = cursor + 1;
        continue;
      }
    }
    if (isRegional(cp)) {
      let cursor = index + 1;
      if (cursor < chars.length && isRegional(chars[cursor].codePointAt(0) ?? 0)) cursor += 1;
      weight += 2;
      index = cursor;
      continue;
    }
    if (isEmojiCodePoint(cp)) {
      let cursor = index + 1;
      while (cursor < chars.length) {
        const nxt = chars[cursor];
        const nxtCode = nxt.codePointAt(0) ?? 0;
        if (nxt === "\ufe0f" || nxt === "\ufe0e" || isSkinTone(nxtCode) || isTag(nxtCode)) {
          cursor += 1;
        } else if (
          nxt === "\u200d" &&
          cursor + 1 < chars.length &&
          (isEmojiCodePoint(chars[cursor + 1].codePointAt(0) ?? 0) ||
            isRegional(chars[cursor + 1].codePointAt(0) ?? 0) ||
            "#*0123456789".includes(chars[cursor + 1]))
        ) {
          cursor += 2;
        } else {
          break;
        }
      }
      weight += 2;
      index = cursor;
      continue;
    }
    weight += isCjkWide(cp) ? 2 : 1;
    index += 1;
  }
  return weight;
}

export function makeRequestId(): string {
  try {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
  } catch {
    // 回退到时间戳 + 随机数
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}-${Math.random()
    .toString(36)
    .slice(2, 10)}`;
}
