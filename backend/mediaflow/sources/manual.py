"""ManualTextProvider：用户手动粘贴正文（所有来源的最终降级路径）。"""

from __future__ import annotations

from mediaflow.sources.base import SourceDocument, SourceProvider
from mediaflow.sources.twitter.provider import extract_public_images
from mediaflow.sources.urls import normalize_url


class ManualTextProvider(SourceProvider):
    source_type = "manual"

    async def inspect(self, url: str) -> dict:
        return {"source_type": self.source_type, "target_kind": "manual_text"}

    async def fetch(self, url: str, *, options: dict | None = None,
                    manual_text: str | None = None) -> SourceDocument:
        options = options or {}
        title = (options.get("title") or "").strip()
        normalized = normalize_url(url) if url else ""
        text = manual_text or ""
        first_line = next((line.strip() for line in text.split("\n") if line.strip()), "")
        return SourceDocument(
            source_type=self.source_type,
            original_url=url or "",
            normalized_url=normalized,
            title=title or first_line[:80] or "手动粘贴内容",
            content=text,
            markdown_content=text,
            images=extract_public_images(text, normalized)[:15],
            metadata={"target_kind": "manual_text", "fetcher": "manual", "chars": len(text)},
            fetch_status="fetched",
        )
