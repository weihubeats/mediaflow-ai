import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  MultiSourceInput,
  type QueuedSourceEntry,
} from "@/components/studio/MultiSourceInput";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

function Harness() {
  const [entries, setEntries] = useState<QueuedSourceEntry[]>([]);
  const [manualTitle, setManualTitle] = useState("");
  const [manualText, setManualText] = useState("");
  return (
    <MultiSourceInput
      entries={entries}
      setEntries={setEntries}
      manualTitle={manualTitle}
      setManualTitle={setManualTitle}
      manualText={manualText}
      setManualText={setManualText}
    />
  );
}

describe("创作中心 URL 自动识别", () => {
  it("不再需要手动选择 GitHub/博客/X 标签，粘贴后自动识别类型", () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ items: [], total: 0, limit: 60, offset: 0 })),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <Harness />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(screen.queryByRole("tab", { name: "GitHub URL" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "博客 URL" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "X URL" })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "URL 自动识别" })).toBeInTheDocument();

    const textarea = screen.getByRole("textbox");
    fireEvent.change(textarea, {
      target: {
        value: [
          "https://github.com/owner/repo",
          "https://x.com/user/status/123",
          "https://juejin.cn/post/123",
          "https://example.com/about",
        ].join("\n"),
      },
    });

    expect(screen.getByText(/自动识别到 4 条链接/)).toBeInTheDocument();
    const preview = screen.getAllByTestId("url-preview-item");
    expect(preview).toHaveLength(4);
    expect(within(preview[0]).getByText("GitHub 仓库")).toBeInTheDocument();
    expect(within(preview[1]).getByText("X / Twitter")).toBeInTheDocument();
    expect(within(preview[2]).getByText("博客文章")).toBeInTheDocument();
    expect(within(preview[3]).getByText("普通网页")).toBeInTheDocument();
  });
});
