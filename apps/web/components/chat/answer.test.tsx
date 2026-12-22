import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { Answer, Sources } from "@/components/chat/answer";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { Citation } from "@/lib/chat/events";

const WARRANTY: Citation = {
  marker: "K1",
  doc_id: "kb/policies/warranty-earphones.md",
  title: "耳機類產品保固｜保固期限",
};
const REPAIR: Citation = {
  marker: "K3",
  doc_id: "kb/policies/repair.md",
  title: "送修流程｜寄件方式",
};

function renderAnswer(markdown: string, citations: Citation[] = []) {
  return render(
    <TooltipProvider>
      <Answer markdown={markdown} citations={citations} />
    </TooltipProvider>,
  ).container;
}

afterEach(cleanup);

describe("Answer markdown", () => {
  it("renders paragraphs, lists, bold text, and inline code", () => {
    const container = renderAnswer(
      "第一段。\n\n第二段有 **粗體** 與 `AX-200`。\n\n- 甲\n- 乙\n\n1. 一\n2. 二",
    );
    expect(container.querySelectorAll("p")).toHaveLength(2);
    expect(container.querySelector("strong")?.textContent).toBe("粗體");
    expect(container.querySelector("code")?.textContent).toBe("AX-200");
    expect(container.querySelectorAll("ul > li")).toHaveLength(2);
    expect(container.querySelectorAll("ol > li")).toHaveLength(2);
  });

  it("renders a comparison table, with citation chips inside cells", () => {
    const container = renderAnswer(
      "| 項目 | AX-200 |\n|---|---|\n| 保固 | 12 個月 [K1] |\n| 價格 | 3,290 元 |",
      [WARRANTY],
    );
    expect(container.querySelectorAll("th")).toHaveLength(2);
    expect(container.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(within(container.querySelector("tbody") as HTMLElement).getAllByRole("button")).toHaveLength(1);
  });

  it("shows a script tag from the model as text and creates no script element", () => {
    const container = renderAnswer('好的。<script>window.hacked = true</script>');
    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).toContain("<script>window.hacked = true</script>");
    expect((window as { hacked?: boolean }).hacked).toBeUndefined();
  });

  it("shows an img onerror payload as text and creates no img element", () => {
    const payload = '<img src="x" onerror="window.hacked = true">';
    const container = renderAnswer(`看這張圖：\n\n${payload}`);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("[onerror]")).toBeNull();
    expect(container.textContent).toContain(payload);
  });

  it("does not load an image written in markdown", () => {
    const container = renderAnswer("![追蹤](https://tracker.example/pixel.png)");
    expect(container.querySelector("img")).toBeNull();
  });

  it("drops a javascript link target and keeps the link text", () => {
    const container = renderAnswer("[點我](javascript:alert(1))");
    const link = container.querySelector("a");
    expect(link?.textContent).toBe("點我");
    expect(link?.getAttribute("href") ?? "").toBe("");
  });

  it("opens an http link in a new tab without giving it the opener", () => {
    const link = renderAnswer("[官網](https://example.com/a)").querySelector("a");
    expect(link?.getAttribute("href")).toBe("https://example.com/a");
    expect(link?.getAttribute("target")).toBe("_blank");
    expect(link?.getAttribute("rel")).toContain("noopener");
  });
});

describe("Answer citations", () => {
  it("renders each known marker as a chip labelled with its source title", () => {
    renderAnswer("保固 12 個月 [K1]。送修請寄回 [K3][K1]。", [WARRANTY, REPAIR]);
    expect(
      screen.getAllByRole("button", { name: "來源 K1：耳機類產品保固｜保固期限" }),
    ).toHaveLength(2);
    expect(
      screen.getAllByRole("button", { name: "來源 K3：送修流程｜寄件方式" }),
    ).toHaveLength(1);
  });

  it("leaves a marker with no matching citation as plain text", () => {
    const container = renderAnswer("保固 12 個月 [K1]，另見 [K9]。", [WARRANTY]);
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(container.textContent).toContain("另見 [K9]。");
  });

  it("renders no chips while there are no citations yet", () => {
    const container = renderAnswer("保固 12 個月 [K1]。");
    expect(screen.queryByRole("button")).toBeNull();
    expect(container.textContent).toBe("保固 12 個月 [K1]。");
  });

  it("does not turn a marker inside inline code into a chip", () => {
    renderAnswer("標記寫成 `[K1]`。", [WARRANTY]);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("does not link to the knowledge-base document", () => {
    const container = renderAnswer("保固 12 個月 [K1]。", [WARRANTY]);
    expect(container.querySelector("a")).toBeNull();
  });
});

describe("Sources", () => {
  it("lists each cited source once, with every marker that points at it", () => {
    render(
      <Sources
        citations={[WARRANTY, REPAIR, { ...WARRANTY, marker: "K2" }, WARRANTY]}
      />,
    );
    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      "K1K2耳機類產品保固｜保固期限",
      "K3送修流程｜寄件方式",
    ]);
  });

  it("renders nothing when the answer cites nothing", () => {
    const { container } = render(<Sources citations={[]} />);
    expect(container.innerHTML).toBe("");
  });
});
