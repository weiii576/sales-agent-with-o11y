import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fixture } from "@/lib/admin/fixtures";
import { readLinkHosts } from "@/lib/admin/links";
import type { CaseDetail } from "@/lib/admin/schema";
import { caseDetailSchema } from "@/lib/admin/schema";

import { CaseDetailView } from "./case-detail";

const NOW = "2026-12-21T02:00:00Z";
const LINK_HOSTS = readLinkHosts({});

afterEach(cleanup);

function show(name: string, change: (detail: CaseDetail) => CaseDetail = (detail) => detail) {
  const detail = change(caseDetailSchema.parse(fixture(name)));
  render(<CaseDetailView detail={detail} now={NOW} linkHosts={LINK_HOSTS} />);
  return detail;
}

function withPassingGates(detail: CaseDetail): CaseDetail {
  return {
    ...detail,
    gate_failed: false,
    gates: detail.gates.map((gate) => ({ ...gate, passed: true })),
  };
}

function section(title: string): HTMLElement {
  const found = screen.getByRole("heading", { name: title }).closest("section");
  if (found === null) throw new Error(`no section titled ${title}`);
  return found;
}

describe("case detail", () => {
  it.each([
    ["case-confirmed", "make loop", "等 make loop 起草修正"],
    ["case-proposed-answer", "你", "等你核准問答"],
    ["case-proposed-answer-approved", "make loop", "等 make loop 確認 index"],
    ["case-proposed-answer-retired", "make loop", "等 make loop 退回案例"],
    ["case-proposed-document", "你", "等你合併 PR"],
    ["case-approved-answer", "make loop", "等 make loop 確認 index"],
    ["case-approved-document", "你", "等 make reindex"],
    ["case-indexed", "make loop", "等 make loop 驗證"],
    ["case-returned", "審核者", "等審核者重新審核"],
  ])("%s says the next step is for %s: %s", (name, actor, summary) => {
    show(name);
    expect(screen.getByText(summary)).toBeTruthy();
    const callout = screen.getByText(summary).parentElement;
    expect(callout?.textContent).toContain(`下一步由 ${actor} 處理`);
  });

  it.each([
    ["case-verified", "已完成，不需要動作"],
    ["case-ticketed", "已開 issue，知識庫不需要修改"],
  ])("%s says nothing is left to do", (name, summary) => {
    show(name, withPassingGates);
    expect(screen.getByText(summary)).toBeTruthy();
    expect(screen.queryByText(/下一步由/)).toBeNull();
  });

  it("says a verified case needs the owner when a regression gate failed after it", () => {
    show("case-verified");
    const callout = screen.getByText("回歸閘門未通過").parentElement;
    expect(callout?.textContent).toContain("下一步由 你 處理");
    expect(callout?.textContent).toContain("整體評估比基準線退步了");
    expect(screen.queryByText("已完成，不需要動作")).toBeNull();
  });

  it("links a case that waits for a merge to its pull request", () => {
    show("case-proposed-document");
    const link = screen.getByRole("link", { name: /到 GitHub 看這個 PR/ });
    expect(link.getAttribute("href")).toBe(
      "https://github.com/weiii576/sales-agent-with-o11y/pull/12",
    );
  });

  it("links a case that waits for approval to its draft answer", () => {
    show("case-proposed-answer");
    const link = screen.getByRole("link", { name: "到問答頁核准這筆草稿" });
    expect(link.getAttribute("href")).toBe(
      "/admin/answers#answer-0194f3a0-0000-7000-8000-000000000101",
    );
  });

  it("marks a case whose review the simulator wrote, and says who still decides", () => {
    show("case-proposed-answer");
    expect(screen.getByText("模擬審核", { selector: "span" })).toBeTruthy();
    expect(screen.getByText(/沒有人審過那一輪對話/).textContent).toContain(
      "合併 PR 與核准問答仍然由你決定",
    );
    expect(within(section("時間軸")).getByText("模擬審核")).toBeTruthy();
    expect(within(section("時間軸")).queryByText("人工審核")).toBeNull();
    expect(within(section("審核結果")).getByText("模擬器填的正確答案")).toBeTruthy();
  });

  it("shows no simulated mark on a case a person reviewed", () => {
    show("case-verified");
    expect(screen.queryByText("模擬審核")).toBeNull();
    expect(within(section("時間軸")).getByText("人工審核")).toBeTruthy();
    expect(within(section("審核結果")).getByText("審核者寫的正確答案")).toBeTruthy();
  });

  it("shows the whole timeline of a verified case in order, in Taipei time", () => {
    show("case-verified");
    const steps = within(section("時間軸")).getAllByRole("listitem");
    expect(steps.map((step) => step.textContent)).toEqual([
      expect.stringContaining("已確認confirmed2026-12-20 13:00，30 分鐘後到下一步"),
      expect.stringContaining("已提案proposed2026-12-20 13:30，9 小時 30 分鐘後到下一步"),
      expect.stringContaining("已核准approved2026-12-20 23:00"),
      expect.stringContaining("已進 indexindexed2026-12-20 23:30"),
      expect.stringContaining("已驗證verified目前2026-12-21 00:00，已停留 10 小時"),
    ]);
  });

  it("shows the correction, the document edit, the verification, the gates, and the links", () => {
    const detail = show("case-verified");
    expect(within(section("審核結果")).getByText("耳機類產品保固 18 個月。")).toBeTruthy();
    const target = within(section("修正目標"));
    expect(target.getByText("耳機類產品保固 12 個月。")).toBeTruthy();
    expect(target.getByRole("link").getAttribute("href")).toContain("/pull/12");
    const verification = within(section("驗證結果"));
    expect(verification.getByText("回覆指出保固 18 個月，與正確答案一致。")).toBeTruthy();
    const gates = within(section("回歸閘門")).getAllByRole("row");
    expect(gates[1].textContent).toContain("retrieval通過");
    expect(gates[2].textContent).toContain("agent未通過");
    const links = within(section("連結")).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      `/admin/reviews/${detail.run_id}`,
      expect.stringContaining("https://aws.smith.langchain.com/o/"),
      "https://github.com/weiii576/sales-agent-with-o11y/pull/12",
    ]);
    expect(links.slice(1).every((link) => link.getAttribute("rel") === "noreferrer")).toBe(true);
  });

  it("shows why a case was returned and the verification that failed", () => {
    show("case-returned");
    expect(within(section("退回原因")).getByText(/the answer does not match/)).toBeTruthy();
    expect(within(section("驗證結果")).getAllByText("未通過").length).toBeGreaterThan(0);
    expect(screen.queryByRole("heading", { name: "修正目標" })).toBeNull();
  });

  it.each(["javascript:alert(document.cookie)", "https://github.com.evil.example/pull/12"])(
    "shows %s as text and never as a link",
    (url) => {
      const detail = show("case-verified", (detail) => ({
        ...detail,
        trace_url: url,
        regression_pull_request_url: url,
        target:
          detail.target?.kind === "document"
            ? { ...detail.target, pull_request_url: url }
            : detail.target,
      }));
      expect(screen.queryAllByRole("link").map((link) => link.getAttribute("href"))).toEqual([
        "/admin/cases",
        `/admin/reviews/${detail.run_id}`,
      ]);
      expect(document.querySelector(`[href="${url}"]`)).toBeNull();
      expect(within(section("連結")).getAllByText(url)).toHaveLength(2);
      expect(within(section("修正目標")).getAllByText(url).length).toBeGreaterThan(0);
    },
  );

  it("shows a javascript URL of an issue or of a waiting pull request as text", () => {
    const url = "javascript:alert(1)";
    show("case-ticketed", (detail) => ({ ...detail, target: { kind: "issue", issue_url: url } }));
    expect(within(section("修正目標")).queryByRole("link")).toBeNull();
    expect(within(section("修正目標")).getByText(url)).toBeTruthy();
    cleanup();
    show("case-proposed-document", (detail) => ({
      ...detail,
      target:
        detail.target?.kind === "document"
          ? { ...detail.target, pull_request_url: url }
          : detail.target,
    }));
    expect(screen.queryByRole("link", { name: /到 GitHub 看這個 PR/ })).toBeNull();
    expect(document.querySelector('a[href^="javascript"]')).toBeNull();
  });

  it("links a ticketed case to its issue", () => {
    show("case-ticketed");
    expect(
      within(section("修正目標")).getByRole("link", { name: /GitHub issue/ }).getAttribute("href"),
    ).toBe("https://github.com/weiii576/sales-agent-with-o11y/issues/13");
  });

  it("renders a case whose question is not rewritten yet", () => {
    show("case-confirmed");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("問題尚未改寫的案例");
    expect(screen.queryByRole("heading", { name: "驗證結果" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "回歸閘門" })).toBeNull();
  });

  it.each([
    ["case-proposed-document", "後台", "weiii576"],
    ["case-confirmed", "LangSmith", null],
    ["case-proposed-answer", "模擬器", null],
  ])("%s says the review came from %s by %s", (name, source, reviewer) => {
    show(name);
    const header = screen.getByRole("heading", { level: 1 }).closest("header")?.textContent;
    expect(header).toContain(`審核來源 ${source}`);
    if (reviewer === null) expect(header).not.toContain("審核人");
    else expect(header).toContain(`審核人 ${reviewer}`);
  });

  it("marks only a case that came from a spot check", () => {
    show("case-ticketed");
    expect(screen.getByText("抽查")).toBeTruthy();
    cleanup();
    show("case-verified");
    expect(screen.queryByText("抽查")).toBeNull();
  });

  it.each(["case-confirmed", "case-proposed-answer", "case-verified", "case-returned"])(
    "offers to review %s again on the review page of its turn",
    (name) => {
      const detail = show(name);
      expect(screen.getByRole("link", { name: "再審一次" }).getAttribute("href")).toBe(
        `/admin/reviews/${detail.run_id}`,
      );
    },
  );

  it("says there is no trace link when the API has no LangSmith", () => {
    show("case-confirmed", (detail) => ({ ...detail, trace_url: null }));
    const links = within(section("連結"));
    expect(links.getByText("沒有 trace 連結，API 沒有設定 LangSmith。")).toBeTruthy();
    expect(links.queryByRole("link", { name: /trace/ })).toBeNull();
  });

  it("says a confirmed case waits for the owner to set the GitHub token", () => {
    show("case-confirmed", (detail) => ({
      ...detail,
      failure_type: "B",
      next_step: "owner_sets_github_token",
    }));
    const callout = screen.getByText("等你設定 GITHUB_TOKEN").parentElement;
    expect(callout?.textContent).toContain("下一步由 你 處理");
    expect(callout?.textContent).toContain("worker 沒有 GITHUB_TOKEN，開不了 PR 或 issue");
    expect(callout?.textContent).toContain("停在已確認");
    expect(callout?.textContent).toContain("make loop");
  });
});
