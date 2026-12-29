import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AnswerActionState } from "@/lib/admin/answer-action";
import { fixture } from "@/lib/admin/fixtures";
import { answersSchema } from "@/lib/admin/schema";

import type { AnswerAction } from "./answer-board";
import { AnswerBoard } from "./answer-board";

const DRAFT_ID = "0194f3a0-0000-7000-8000-000000000101";
const APPROVED_ID = "0194f3a0-0000-7000-8000-000000000102";
const ANSWERS = answersSchema.parse(fixture("answers")).answers;

afterEach(cleanup);

function board(result: AnswerActionState, answers = ANSWERS) {
  const action = vi.fn<AnswerAction>(async () => result);
  render(<AnswerBoard answers={answers} action={action} signedInAs="weiii576" />);
  return action;
}

function card(answerId: string): HTMLElement {
  const found = document.getElementById(`answer-${answerId}`);
  if (found === null) throw new Error(`no card for ${answerId}`);
  return found;
}

async function click(element: HTMLElement) {
  await act(async () => {
    fireEvent.click(element);
  });
}

function submitted(action: ReturnType<typeof board>): Record<string, FormDataEntryValue> {
  return Object.fromEntries(action.mock.calls[0][1].entries());
}

describe("answer board", () => {
  it("groups answers by status and shows a draft with its duplicates and source case", () => {
    board({ status: "idle" });

    expect(screen.getByRole("heading", { name: "草稿（1）" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "已核准（1）" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "已下架（1）" })).toBeTruthy();
    const draft = within(card(DRAFT_ID));
    expect(draft.getByText("可以貨到付款嗎？")).toBeTruthy();
    expect(draft.getByText("請問訂單可以選擇宅配貨到付款嗎？")).toBeTruthy();
    expect(draft.getByText(/單筆訂單 10,000 元以下/)).toBeTruthy();
    expect(draft.getByText("相似度 0.81")).toBeTruthy();
    expect(draft.getByText("kb/policies/payment.md")).toBeTruthy();
    expect(draft.getByRole("link", { name: "來源案例" }).getAttribute("href")).toBe(
      "/admin/cases/0194f3a0-0000-7000-8000-000000000002",
    );
    expect(card(APPROVED_ID).textContent).toContain("由 weiii576 核准於 2026-12-20 20:00");
  });

  it("offers approval only on drafts and no action on retired answers", () => {
    board({ status: "idle" });

    expect(screen.getAllByRole("button", { name: /^核准：/ })).toHaveLength(1);
    expect(within(card(APPROVED_ID)).getByRole("button", { name: /^下架：/ })).toBeTruthy();
    expect(
      within(card("0194f3a0-0000-7000-8000-000000000103")).queryAllByRole("button"),
    ).toHaveLength(0);
  });

  it("has no field for the approver and names the signed-in login instead", () => {
    board({ status: "idle" });

    expect(screen.queryAllByRole("textbox")).toHaveLength(0);
    expect(card(DRAFT_ID).textContent).toContain("核准人會記為你登入的帳號 weiii576");
  });

  it("approves a draft and shows the index sync result", async () => {
    const action = board({
      status: "done",
      intent: "approve",
      answerId: DRAFT_ID,
      approvedBy: "weiii576",
      index: { added: 2, removed: 0, index_version: 3 },
    });

    await click(within(card(DRAFT_ID)).getByRole("button", { name: /^核准：/ }));

    expect(action).toHaveBeenCalledOnce();
    expect(submitted(action)).toEqual({ answerId: DRAFT_ID, intent: "approve" });
    const result = screen.getByRole("status");
    expect(result.textContent).toContain("已核准，approved_by 記為 weiii576");
    expect(result.textContent).toContain("新增 2 段，移除 0 段，index_version 現在是 3");
  });

  it("asks before it retires, and cancelling sends nothing", async () => {
    const action = board({ status: "idle" });
    const approved = within(card(APPROVED_ID));

    await click(approved.getByRole("button", { name: /^下架：/ }));
    expect(approved.getByText(/下架這筆問答？它會從 index 移除/)).toBeTruthy();
    await click(approved.getByRole("button", { name: "取消" }));

    expect(action).not.toHaveBeenCalled();
    expect(approved.queryByText(/下架這筆問答？/)).toBeNull();
  });

  it("retires after confirmation and shows what left the index", async () => {
    const action = board({
      status: "done",
      intent: "retire",
      answerId: APPROVED_ID,
      approvedBy: "weiii576",
      index: { added: 0, removed: 1, index_version: 4 },
    });
    const approved = within(card(APPROVED_ID));

    await click(approved.getByRole("button", { name: /^下架：/ }));
    await click(approved.getByRole("button", { name: /^確定下架：/ }));

    expect(submitted(action)).toEqual({ answerId: APPROVED_ID, intent: "retire" });
    const result = screen.getByRole("status");
    expect(result.textContent).toContain("已下架");
    expect(result.textContent).not.toContain("approved_by");
    expect(result.textContent).toContain("新增 0 段，移除 1 段，index_version 現在是 4");
  });

  it.each([
    ["conflict", "這筆問答的狀態已經被改過"],
    ["index_sync_failed", "執行 make reindex 讓 index 跟上"],
    ["unreachable", "連不上 API"],
    ["signed_out", "登入已失效"],
    ["forbidden", "不在後台的允許名單內"],
  ] as const)("reports a failed approval: %s", async (failure, message) => {
    board({ status: "failed", intent: "approve", answerId: DRAFT_ID, failure });

    await click(within(card(DRAFT_ID)).getByRole("button", { name: /^核准：/ }));

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("核准沒有完成");
    expect(alert.textContent).toContain(message);
    expect(screen.queryByText(/index 同步結果/)).toBeNull();
  });

  it("lists the golden questions a refused approval would have made worse", async () => {
    board({
      status: "failed",
      intent: "approve",
      answerId: DRAFT_ID,
      failure: "would_regress",
      displaced: [
        { id: "G20", question: "買多少錢可以免運？", rank_before: 1, rank_after: 2 },
        { id: "G32", question: "還能加購 AuroraCare 嗎？", rank_before: 3, rank_after: null },
      ],
    });

    await click(within(card(DRAFT_ID)).getByRole("button", { name: /^核准：/ }));

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("沒有被核准，仍然是草稿");
    const listed = within(alert)
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(listed).toEqual([
      "G20 買多少錢可以免運？正確文件由第 1 名掉到第 2 名",
      "G32 還能加購 AuroraCare 嗎？正確文件由第 3 名掉出結果",
    ]);
  });

  it("says nothing changed when the check before approval could not run", async () => {
    board({ status: "failed", intent: "approve", answerId: DRAFT_ID, failure: "check_unavailable" });

    await click(within(card(DRAFT_ID)).getByRole("button", { name: /^核准：/ }));

    expect(screen.getByRole("alert").textContent).toContain("仍然是草稿，沒有任何變更");
  });

  it("explains where answers come from when there are none", () => {
    board({ status: "idle" }, answersSchema.parse(fixture("answers-empty")).answers);

    expect(screen.getByText("還沒有任何問答")).toBeTruthy();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });
});
