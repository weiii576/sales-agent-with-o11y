import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fixture } from "@/lib/admin/fixtures";
import { casesSchema } from "@/lib/admin/schema";

import { CaseTable } from "./case-table";

const NOW = "2026-12-21T02:00:00Z";

afterEach(cleanup);

describe("case table", () => {
  it("lists each case with its type, state, time in state, and next step", () => {
    const { cases } = casesSchema.parse(fixture("cases"));
    render(<CaseTable cases={cases} now={NOW} />);

    const rows = screen.getAllByRole("row").slice(1);
    expect(rows).toHaveLength(cases.length);
    const first = within(rows[0]);
    expect(first.getByText("A 知識缺口")).toBeTruthy();
    expect(first.getByText("已確認")).toBeTruthy();
    expect(first.getAllByText("等 make loop 起草修正").length).toBeGreaterThan(0);
    expect(first.getByRole("link").getAttribute("href")).toBe(
      "/admin/cases/0194f3a0-0000-7000-8000-000000000001",
    );
    const verified = within(rows.find((row) => row.textContent?.includes("已驗證"))!);
    expect(verified.getAllByText("回歸閘門未通過").length).toBeGreaterThan(0);
    expect(verified.getByText("10 小時")).toBeTruthy();
  });

  it("marks only the cases whose review the simulator wrote", () => {
    const { cases } = casesSchema.parse(fixture("cases"));
    render(<CaseTable cases={cases} now={NOW} />);

    const marked = screen
      .getAllByRole("row")
      .slice(1)
      .filter((row) => within(row).queryByText("模擬審核") !== null);
    expect(marked.map((row) => within(row).getByRole("link").getAttribute("href"))).toEqual(
      cases
        .filter((entry) => entry.simulated_review)
        .map((entry) => `/admin/cases/${entry.run_id}`),
    );
    expect(marked).toHaveLength(1);
  });

  it("refuses a case list that does not say whether each review was simulated", () => {
    const recorded = fixture("cases") as { cases: Record<string, unknown>[] };
    const withoutMark = {
      cases: recorded.cases.map(({ simulated_review: _dropped, ...rest }) => rest),
    };
    expect(casesSchema.safeParse(withoutMark).success).toBe(false);
  });

  it.each([
    ["proposed", "A", "等你核准問答"],
    ["proposed", "B", "等你合併 PR"],
    ["approved", "B", "等 make reindex"],
    ["returned", "B", "等審核者重新審核"],
    ["ticketed", "D", "已開 issue，知識庫不需要修改"],
  ])("a %s type %s case says %s", (state, type, summary) => {
    const { cases } = casesSchema.parse(fixture("cases"));
    const one = cases.filter((entry) => entry.state === state && entry.failure_type === type);
    render(<CaseTable cases={one.slice(0, 1)} now={NOW} />);
    expect(screen.getAllByText(summary).length).toBeGreaterThan(0);
  });

  it("a verified case whose gates passed says nothing is left to do", () => {
    const { cases } = casesSchema.parse(fixture("cases"));
    const verified = cases
      .filter((entry) => entry.state === "verified")
      .map((entry) => ({ ...entry, gate_failed: false }));
    render(<CaseTable cases={verified} now={NOW} />);
    expect(screen.getAllByText("已完成，不需要動作").length).toBeGreaterThan(0);
  });

  it("explains how cases appear when there are none", () => {
    const { cases } = casesSchema.parse(fixture("cases-empty"));
    render(<CaseTable cases={cases} now={NOW} />);

    expect(screen.getByText("還沒有任何案例")).toBeTruthy();
    expect(screen.getByRole("link", { name: "待審核" }).getAttribute("href")).toBe(
      "/admin/reviews",
    );
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("says where each review came from, who wrote it, and whether it was a spot check", () => {
    const { cases } = casesSchema.parse(fixture("cases"));
    render(<CaseTable cases={cases} now={NOW} />);

    const rows = screen.getAllByRole("row").slice(1);
    const described = rows.map((row, index) => ({
      source: cases[index].review_source,
      shown: within(row).getByRole("rowheader").textContent ?? "",
    }));
    const LABEL = { admin: "後台", langsmith: "LangSmith", simulator: "模擬器" } as const;
    for (const { source, shown } of described) expect(shown).toContain(LABEL[source]);
    const byAdmin = rows.filter((row) => within(row).queryByText("weiii576") !== null);
    expect(byAdmin).toHaveLength(cases.filter((entry) => entry.reviewed_by !== null).length);
    const spotChecked = rows.filter((row) => within(row).queryByText("抽查") !== null);
    expect(spotChecked.map((row) => within(row).getByRole("link").getAttribute("href"))).toEqual(
      cases.filter((entry) => entry.spot_check).map((entry) => `/admin/cases/${entry.run_id}`),
    );
    expect(spotChecked).toHaveLength(1);
  });

  it("says a case waits for the GitHub token", () => {
    const { cases } = casesSchema.parse(fixture("cases"));
    const waiting = { ...cases[0], failure_type: "B", next_step: "owner_sets_github_token" } as const;
    render(<CaseTable cases={[waiting]} now={NOW} />);
    expect(screen.getAllByText("等你設定 GITHUB_TOKEN").length).toBeGreaterThan(0);
  });
});
