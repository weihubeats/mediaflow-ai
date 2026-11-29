import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useUiStore } from "@/stores/ui";

describe("ui store (zustand)", () => {
  it("toggles sidebar", () => {
    const { result } = renderHook(() => useUiStore());
    const initial = result.current.sidebarOpen;
    act(() => result.current.toggleSidebar());
    expect(result.current.sidebarOpen).toBe(!initial);
    act(() => result.current.toggleSidebar());
    expect(result.current.sidebarOpen).toBe(initial);
  });
});
