import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Button } from "@/components/ui/Button";
import { Badge, EmptyState, ProgressBar } from "@/components/ui/Card";

describe("ui components", () => {
  it("Button applies variant classes", () => {
    render(<Button variant="danger">删除</Button>);
    const button = screen.getByRole("button", { name: "删除" });
    expect(button).toBeInTheDocument();
    expect(button.className).toContain("bg-danger");
  });

  it("Badge renders tone class", () => {
    render(<Badge tone="success">SUCCESS</Badge>);
    expect(screen.getByText("SUCCESS").className).toContain("bg-success-bg");
  });

  it("ProgressBar clamps value", () => {
    const { container } = render(<ProgressBar value={150} />);
    const bar = container.firstElementChild?.firstElementChild as HTMLElement;
    expect(bar.style.width).toBe("100%");
  });

  it("EmptyState shows title and hint", () => {
    render(<EmptyState title="没有任务" hint="提示文字" />);
    expect(screen.getByText("没有任务")).toBeInTheDocument();
    expect(screen.getByText("提示文字")).toBeInTheDocument();
  });
});
