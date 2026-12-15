import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QualityPanel } from "@/components/quality/QualityPanel";
import type { QualityReport, QualityReportData } from "@/lib/types";
import { useUiStore } from "@/stores/ui";

afterEach(() => {
  vi.unstubAllGlobals();
  useUiStore.setState({ toasts: [] });
});

function makeReportData(overrides: Partial<QualityReportData> = {}): QualityReportData {
  const dimension = (key: QualityReportData["dimensions"] extends Record<infer K, unknown> ? K : never, label: string, score: number) => ({
    dimension: key,
    label,
    weight: 0.1,
    score,
    issues: [],
    issue_count: 0,
    evidence: [`${label}证据：正文结构完整`],
    suggestions: [`${label}建议：保持`],
  });
  return {
    overall_score: 76.5,
    grade: "C",
    dimensions: {
      factual_accuracy: dimension("factual_accuracy", "事实准确性", 82),
      source_coverage: dimension("source_coverage", "来源覆盖", 80),
      technical_depth: dimension("technical_depth", "技术深度", 78),
      information_density: dimension("information_density", "信息密度", 74),
      readability: dimension("readability", "可读性", 72),
      logical_coherence: dimension("logical_coherence", "逻辑连贯", 80),
      originality: dimension("originality", "原创性", 70),
      style_consistency: dimension("style_consistency", "风格一致性", 78),
      structure_quality: dimension("structure_quality", "结构质量", 76),
      completeness: dimension("completeness", "完整性", 75),
    } as QualityReportData["dimensions"],
    issues: [
      {
        issue_id: "det-hollow_phrasing-1",
        dimension: "originality",
        dimension_label: "原创性",
        severity: "minor",
        issue_type: "hollow_phrasing",
        excerpt: "值得注意的是",
        line: 3,
        message: "检测到 3 处套话/模板化表达",
        why: "高频套话会削弱文章的个人判断",
        suggestion: "用具体事实替换空洞表达",
        need_regenerate: false,
        source: "deterministic",
        fixable: true,
        evidence: {},
      },
      {
        issue_id: "ai-1",
        dimension: "readability",
        dimension_label: "可读性",
        severity: "major",
        issue_type: "ai_review",
        excerpt: "本地缓存使用 LRU 淘汰策略，默认容量为 256 MB。",
        line: 5,
        message: "长句缺少停顿",
        why: "影响扫读",
        suggestion: "拆成两句",
        need_regenerate: false,
        source: "ai",
        fixable: true,
        evidence: {},
      },
    ],
    severity_counts: { critical: 0, major: 1, minor: 1, info: 0 },
    metrics: { word_count: 220 },
    deterministic: { checks_run: ["empty_article"], issue_count: 1, metrics: { word_count: 220 } },
    ai_review: {
      available: true,
      model: "mock-1",
      provider: "mock",
      summary: "结构完整，仍有可优化的表达问题。",
      dropped_invalid_excerpts: 1,
      accepted_issue_count: 1,
    },
    disclaimer: "评分由确定性规则检查与模型辅助判断共同得出，不代表任何 AI 检测工具结果。",
    ...overrides,
  };
}

function makeReport(overrides: Partial<QualityReport> = {}): QualityReport {
  return {
    id: "q-1",
    article_id: "a-1",
    run_id: null,
    parent_report_id: null,
    round: 1,
    revision_depth: 0,
    status: "EVALUATED",
    report: makeReportData(),
    overall_score: 76.5,
    grade: "C",
    content_hash: "h1",
    base_content_hash: "h1",
    version_no: 0,
    selected_issue_ids: [],
    revised_content: null,
    diff: null,
    fact_check: null,
    score_delta: null,
    original_version_no: null,
    result_version_no: null,
    model: "mock-1",
    provider_name: "mock",
    error_message: null,
    accepted_at: null,
    created_at: null,
    updated_at: null,
    can_revise: true,
    can_accept: false,
    max_revision_rounds: 3,
    ...overrides,
  };
}

function makeRevisedChild(): QualityReport {
  return makeReport({
    id: "q-2",
    parent_report_id: "q-1",
    round: 2,
    revision_depth: 1,
    status: "REVISED",
    report: makeReportData({ overall_score: 82.1, grade: "B" }),
    overall_score: 82.1,
    grade: "B",
    selected_issue_ids: ["det-hollow_phrasing-1"],
    revised_content: "## 缓存策略\n\n本地缓存使用 LRU 淘汰策略。",
    diff: [
      { op: "equal", before: ["## 缓存策略"], after: ["## 缓存策略"] },
      { op: "replace", before: ["值得注意的是，本地缓存"], after: ["本地缓存"] },
    ],
    fact_check: {
      passed: true,
      failures: [],
      warnings: [],
      has_context: true,
      before: {
        coverage_ratio: 1,
        facts_total: 2,
        facts_referenced: 2,
        unsupported_claims: 0,
        uncertain_claims: 0,
        unverified_facts: 0,
      },
      after: {
        coverage_ratio: 1,
        facts_total: 2,
        facts_referenced: 2,
        unsupported_claims: 0,
        uncertain_claims: 0,
        unverified_facts: 0,
      },
    },
    score_delta: 5.6,
    can_revise: false,
    can_accept: true,
  });
}

function renderPanel(props: Partial<React.ComponentProps<typeof QualityPanel>> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <QualityPanel articleId="a-1" {...props} />
    </QueryClientProvider>,
  );
}

function jsonResponse(data: unknown) {
  return new Response(JSON.stringify(data), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

describe("QualityPanel", () => {
  it("renders scores, dimensions, issues and locates excerpt", async () => {
    const fetchMock = vi.fn(async () => jsonResponse([makeReport()]));
    vi.stubGlobal("fetch", fetchMock);
    const onLocate = vi.fn();
    renderPanel({ onLocate });

    await screen.findByText("76.5");
    expect(screen.getByText("C 级")).toBeInTheDocument();
    expect(screen.getByText("事实准确性")).toBeInTheDocument();
    expect(screen.getByText("十维度评分（点击维度可筛选下方问题）")).toBeInTheDocument();
    expect(screen.getByText("结构完整，仍有可优化的表达问题。")).toBeInTheDocument();
    expect(screen.getByText(/已丢弃 1 条无法逐字定位的 AI 摘录/)).toBeInTheDocument();
    expect(screen.getByText("检测到 3 处套话/模板化表达")).toBeInTheDocument();
    expect(screen.getByText("长句缺少停顿")).toBeInTheDocument();
    expect(
      screen.getByText(/评分由确定性规则检查与模型辅助判断共同得出/),
    ).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "定位原文" })[0]);
    expect(onLocate).toHaveBeenCalledWith(expect.objectContaining({ issue_id: "det-hollow_phrasing-1" }));

    // 点击维度筛选问题
    fireEvent.click(screen.getByRole("button", { name: /可读性/ }));
    expect(screen.getByText("长句缺少停顿")).toBeInTheDocument();
    expect(screen.queryByText("检测到 3 处套话/模板化表达")).not.toBeInTheDocument();
  });

  it("fixes a single issue via API and shows diff after revise", async () => {
    const child = makeRevisedChild();
    const reports: QualityReport[] = [makeReport()];
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).includes("/fix")) {
        reports.unshift(child);
        return jsonResponse(child);
      }
      if (String(url).includes("/revise")) {
        reports.unshift(child);
        return jsonResponse(child);
      }
      if (String(url).includes("/accept")) {
        return jsonResponse({
          ...child,
          status: "ACCEPTED",
          original_version_no: 1,
          result_version_no: 2,
        });
      }
      void init;
      return jsonResponse(reports);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPanel();

    await screen.findByText("检测到 3 处套话/模板化表达");
    fireEvent.click(screen.getAllByRole("button", { name: /一键修复/ })[0]);
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) =>
          String(url).endsWith("/api/v1/quality/reports/q-1/issues/det-hollow_phrasing-1/fix"),
        ),
      ).toBe(true),
    );

    // 新报告：显示 Diff、分数变化与接受按钮
    await screen.findByText(/修订前后 Diff（第 2 轮/);
    expect(screen.getByText(/评分变化 \+5.6/)).toBeInTheDocument();
    expect(screen.getAllByText("事实保护校验通过：数字/版本号/日期/链接/代码块/表格/引用保持一致").length).toBeGreaterThan(0);

    fireEvent.click(screen.getAllByRole("button", { name: /接受修订并写入文章/ })[0]);
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) =>
          String(url).endsWith("/api/v1/quality/reports/q-2/accept"),
        ),
      ).toBe(true),
    );
  });

  it("sends selected issue ids when revising selected issues", async () => {
    const child = makeRevisedChild();
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).includes("/revise")) return jsonResponse(child);
      void init;
      return jsonResponse([makeReport()]);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPanel();

    await screen.findByText("检测到 3 处套话/模板化表达");
    // 默认已全选可修复问题（2 项）
    fireEvent.click(screen.getByRole("button", { name: /修订所选问题（2）/ }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).endsWith("/api/v1/quality/reports/q-1/revise")),
      ).toBe(true),
    );
    const reviseCall = fetchMock.mock.calls.find(([url]) =>
      String(url).endsWith("/api/v1/quality/reports/q-1/revise"),
    ) as unknown as [string, RequestInit];
    const body = JSON.parse(String(reviseCall[1].body)) as { issue_ids: string[] };
    expect(body.issue_ids.sort()).toEqual(["ai-1", "det-hollow_phrasing-1"]);
  });
});
