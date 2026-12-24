import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fixture } from "@/lib/admin/fixtures";
import { readLinkHosts } from "@/lib/admin/links";
import { casesSchema, overviewSchema } from "@/lib/admin/schema";

import { OverviewPanel } from "./overview";

afterEach(cleanup);

function show(overviewName: string, casesName: string, annotationQueuesUrl?: string) {
  const overview = overviewSchema.parse(fixture(overviewName));
  render(
    <OverviewPanel
      overview={
        annotationQueuesUrl === undefined
          ? overview
          : { ...overview, annotation_queues_url: annotationQueuesUrl }
      }
      cases={casesSchema.parse(fixture(casesName)).cases}
      linkHosts={readLinkHosts({})}
    />,
  );
}

function section(title: string | RegExp): HTMLElement {
  const found = screen.getByRole("heading", { name: title }).closest("section");
  if (found === null) throw new Error(`no section titled ${title}`);
  return found;
}

describe("overview", () => {
  it("shows each metric with the number of cases behind it", () => {
    show("overview", "cases");

    const types = section("失敗類型分布");
    expect(types.textContent).toContain("依 9 個案例計算");
    expect(within(types).getAllByRole("row").map((row) => row.textContent)).toEqual([
      "類型案例數",
      "AA知識缺口3",
      "BB內容錯誤5",
      "CC檢索失誤0",
      "DD生成錯誤1",
      "EE超出範圍0",
    ]);
    const backlog = section("待審積壓");
    expect(backlog.textContent).toContain("2輪對話");
    expect(backlog.textContent).toContain("最早的一輪標記於 2026-12-21 01:30");
    const leadTime = section("修正前置時間");
    expect(leadTime.textContent).toContain("12 小時");
    expect(leadTime.textContent).toContain("1 個已驗證案例的中位數，樣本很少，只能當參考");
    const recurrence = section("再發率");
    expect(recurrence.textContent).toContain("0%");
    expect(recurrence.textContent).toContain("1 個修好的來源中有 0 個再被標記，樣本很少");
    expect(section("案例狀態").textContent).toContain("已提案2");
    expect(screen.getByText("index_version").parentElement?.textContent).toContain("是 0。");
  });

  it("shows an annotation queue URL with a javascript scheme as text", () => {
    show("overview", "cases", "javascript:alert(1)");
    expect(screen.queryByRole("link", { name: /LangSmith/ })).toBeNull();
    expect(document.querySelector('a[href^="javascript"]')).toBeNull();
    expect(screen.getByText("javascript:alert(1)")).toBeTruthy();
  });

  it("links to the LangSmith annotation queues and says what they are still for", () => {
    show("overview", "cases");
    expect(
      screen.getByRole("link", { name: /到 LangSmith 的標註佇列/ }).getAttribute("href"),
    ).toBe(
      "https://aws.smith.langchain.com/o/00000000-0000-4000-8000-0000000000aa/annotation-queues",
    );
    const backlog = section("待審積壓").textContent;
    expect(backlog).toContain("第二個入口");
    expect(backlog).toContain("會被匯入");
    expect(backlog).toContain("以最新的一次審核為準");
  });

  it("links the backlog number to the review list", () => {
    show("overview", "cases");
    const link = within(section("待審積壓")).getByRole("link", { name: /待審核 2 輪對話/ });
    expect(link.getAttribute("href")).toBe("/admin/reviews");
    expect(link.textContent).toContain("2");
  });

  it("lists the cases that wait for the owner, and only those", () => {
    show("overview", "cases");
    const queue = within(section(/等你處理的案例（4）/));
    expect(queue.getAllByRole("link")).toHaveLength(4);
    expect(queue.getByText("回歸閘門未通過")).toBeTruthy();
    expect(queue.getByText("等你核准問答")).toBeTruthy();
    expect(queue.getByText("等你合併 PR")).toBeTruthy();
    expect(queue.getByText("等 make reindex")).toBeTruthy();
  });

  it("says a fresh database has no cases and no computable metrics", () => {
    show("overview-empty", "cases-empty");

    expect(screen.getByText("還沒有任何案例")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /等你處理/ })).toBeNull();
    expect(section("修正前置時間").textContent).toContain("還沒有驗證通過的案例，算不出來");
    expect(section("再發率").textContent).toContain("還沒有驗證通過的案例，算不出來");
    expect(section("待審積壓").textContent).toContain("目前沒有等待審核的對話");
    expect(screen.queryByRole("link", { name: /LangSmith/ })).toBeNull();
  });
});
