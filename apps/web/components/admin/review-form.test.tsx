import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fixture } from "@/lib/admin/fixtures";
import type {
  CaseEffect,
  KnowledgeSearchState,
  ReviewActionState,
} from "@/lib/admin/review-action";
import type { CaseState } from "@/lib/admin/schema";
import { knowledgeSearchSchema } from "@/lib/admin/schema";

import { ReviewForm } from "./review-form";

const RUN_ID = "0194f3a0-0000-7000-8000-000000000301";
const NEXT_RUN_ID = "0194f3a0-0000-7000-8000-000000000303";
const FOUND = knowledgeSearchSchema.parse(fixture("knowledge-search"));

afterEach(cleanup);

function show({
  result = { status: "idle" },
  found = { status: "idle" },
  caseState = null,
  reviewed = false,
}: {
  result?: ReviewActionState;
  found?: KnowledgeSearchState;
  caseState?: CaseState | null;
  reviewed?: boolean;
} = {}) {
  const submit = vi.fn(async (_state: ReviewActionState, formData: FormData) => {
    void formData;
    return result;
  });
  const search = vi.fn(async (_state: KnowledgeSearchState, formData: FormData) => {
    void formData;
    return found;
  });
  render(
    <ReviewForm
      runId={RUN_ID}
      retrievedDocIds={["kb/policies/payment.md", "kb/policies/shipping.md"]}
      caseState={caseState}
      reviewed={reviewed}
      signedInAs="weiii576"
      submit={submit}
      search={search}
    />,
  );
  return { submit, search };
}

function choose(name: RegExp) {
  fireEvent.click(screen.getByRole("radio", { name }));
}

function send() {
  fireEvent.click(screen.getByRole("button", { name: "送出審核" }));
}

function sent(submit: ReturnType<typeof show>["submit"]): Record<string, FormDataEntryValue> {
  return Object.fromEntries(submit.mock.calls[0][1].entries());
}

function done(effect: CaseEffect, nextRunId: string | null = NEXT_RUN_ID): ReviewActionState {
  return {
    status: "done",
    outcome: { runId: RUN_ID, effect, reviewedBy: "weiii576", nextRunId },
  };
}

async function outcomeAfter(result: ReviewActionState): Promise<HTMLElement> {
  show({ result });
  choose(/沒有答錯/);
  send();
  return screen.findByRole("status", { name: "審核結果" });
}

describe("review form", () => {
  it("asks only whether the answer is wrong until that is chosen", () => {
    show();
    expect(screen.getAllByRole("radio")).toHaveLength(2);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("weiii576")).toBeTruthy();
  });

  it("blocks a submit with nothing chosen", () => {
    const { submit } = show();
    send();
    expect(screen.getByRole("alert").textContent).toBe("先選答案有沒有錯。");
    expect(submit).not.toHaveBeenCalled();
  });

  it("shows the five types with their definitions and the five questions, collapsed", () => {
    show();
    choose(/答錯或不足/);

    expect(screen.getByRole("radio", { name: /A 知識缺口.*要新增一筆問答/ })).toBeTruthy();
    expect(screen.getByRole("radio", { name: /B 內容錯誤.*要修改原文件/ })).toBeTruthy();
    expect(screen.getByRole("radio", { name: /C 檢索失誤.*沒有被撈出來/ })).toBeTruthy();
    expect(screen.getByRole("radio", { name: /D 生成錯誤.*模型仍然答錯/ })).toBeTruthy();
    expect(screen.getByRole("radio", { name: /E 超出範圍.*本來就該拒答/ })).toBeTruthy();
    const guide = screen.getByText(/照順序問這 5 個問題/).closest("details")!;
    expect(guide.open).toBe(false);
    expect(within(guide).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "答案真的錯或不足嗎？不是就選「沒有答錯」，結束。",
      "這題該回答嗎？不該就是 E。",
      "檢索片段裡有回答所需的資訊嗎？沒有就跳到第 5 步。",
      "片段裡的資訊正確嗎？不正確是 B，正確是 D。",
      "知識庫其他地方有這個資訊嗎？有是 C，沒有是 A。",
    ]);
  });

  it("blocks a wrong answer without a type", () => {
    const { submit } = show();
    choose(/答錯或不足/);
    send();
    expect(screen.getByRole("alert").textContent).toBe("選一個失敗類型。");
    expect(submit).not.toHaveBeenCalled();
  });

  it.each([/A 知識缺口/, /B 內容錯誤/])("blocks type %s without the correction", (type) => {
    const { submit } = show();
    choose(/答錯或不足/);
    choose(type);
    fireEvent.change(screen.getByRole("textbox", { name: /正確答案/ }), {
      target: { value: "   " },
    });
    send();
    expect(screen.getByRole("alert").textContent).toBe(
      "A 類與 B 類要填正確答案，修正會依它起草。",
    );
    expect(screen.getByRole("textbox", { name: /正確答案/ }).getAttribute("aria-invalid")).toBe(
      "true",
    );
    expect(submit).not.toHaveBeenCalled();
  });

  it("clears the message once the reviewer fixes the field", () => {
    show();
    choose(/答錯或不足/);
    choose(/A 知識缺口/);
    send();
    fireEvent.change(screen.getByRole("textbox", { name: /正確答案/ }), {
      target: { value: "可以。" },
    });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([/C 檢索失誤/, /D 生成錯誤/, /E 超出範圍/])(
    "sends type %s without the correction and says it is still encouraged",
    async (type) => {
      const { submit } = show();
      choose(/答錯或不足/);
      choose(type);
      expect(screen.getByText(/C、D、E 類選填，建議還是寫/)).toBeTruthy();
      send();
      await vi.waitFor(() => expect(submit).toHaveBeenCalledOnce());
      expect(screen.queryByRole("alert")).toBeNull();
    },
  );

  it("sends the run, the type, the correction, and the expected document", async () => {
    const { submit } = show();
    choose(/答錯或不足/);
    choose(/B 內容錯誤/);
    fireEvent.change(screen.getByRole("textbox", { name: /正確答案/ }), {
      target: { value: "行動電源保固 12 個月。" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: /應該被撈到的文件 ID/ }), {
      target: { value: "kb/policies/warranty.md" },
    });
    send();

    await vi.waitFor(() => expect(submit).toHaveBeenCalledOnce());
    expect(sent(submit)).toEqual({
      runId: RUN_ID,
      verdict: "wrong",
      failure_type: "B",
      correction: "行動電源保固 12 個月。",
      expected_doc: "kb/policies/warranty.md",
    });
  });

  it("suggests the retrieved documents for the expected document", () => {
    show();
    choose(/答錯或不足/);
    const field = screen.getByRole("combobox", { name: /應該被撈到的文件 ID/ });
    const suggestions = document.getElementById(field.getAttribute("list") ?? "");
    expect(
      Array.from(suggestions?.querySelectorAll("option") ?? []).map((option) => option.value),
    ).toEqual(["kb/policies/payment.md", "kb/policies/shipping.md"]);
  });

  it("shows and sends nothing but the verdict when the answer is not wrong", async () => {
    const { submit } = show();
    choose(/答錯或不足/);
    choose(/A 知識缺口/);
    fireEvent.change(screen.getByRole("textbox", { name: /正確答案/ }), {
      target: { value: "可以。" },
    });
    choose(/沒有答錯/);

    expect(screen.getAllByRole("radio")).toHaveLength(2);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
    send();
    await vi.waitFor(() => expect(submit).toHaveBeenCalledOnce());
    expect(sent(submit)).toEqual({ runId: RUN_ID, verdict: "not_wrong" });
  });

  it("shows the field errors the server found", async () => {
    show({ result: { status: "invalid", errors: { correction: "too_long" } } });
    choose(/答錯或不足/);
    choose(/C 檢索失誤/);
    send();
    expect((await screen.findByRole("alert")).textContent).toBe("正確答案最多 4000 個字。");
  });

  it("says the API refused the review", async () => {
    show({ result: { status: "failed", failure: "unprocessable" } });
    choose(/沒有答錯/);
    send();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("審核沒有送出");
    expect(alert.textContent).toContain("API 不接受這次審核的內容");
    expect(await screen.findByRole("button", { name: "送出審核" })).toBeTruthy();
  });

  it("keeps what was typed when the server refuses the request outright", async () => {
    const refused = vi.fn(async () => {
      throw new Error("An unexpected response was received from the server.");
    });
    render(
      <ReviewForm
        runId={RUN_ID}
        retrievedDocIds={[]}
        caseState={null}
        reviewed={false}
        signedInAs="weiii576"
        submit={refused}
        search={refused}
      />,
    );
    choose(/答錯或不足/);
    choose(/A 知識缺口/);
    fireEvent.change(screen.getByRole("textbox", { name: /正確答案/ }), {
      target: { value: "可以貨到付款。" },
    });
    send();

    expect((await screen.findByRole("alert")).textContent).toContain("登入可能已經失效");
    expect(screen.getByRole<HTMLTextAreaElement>("textbox", { name: /正確答案/ }).value).toBe(
      "可以貨到付款。",
    );
    fireEvent.click(screen.getByRole("button", { name: "查知識庫有沒有這個答案" }));
    await vi.waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(2));
  });

  it.each([
    [{ kind: "opened", caseState: "confirmed" }, "已開案例", "案例現在是已確認"],
    [{ kind: "revised", caseState: "confirmed" }, "案例已依這次審核更新", "重新走一次修正流程"],
    [{ kind: "withdrawn", caseState: "returned" }, "案例已撤回", "案例改為已退回"],
    [
      { kind: "kept", caseState: "proposed" },
      "審核已記錄，案例沒有變動",
      "案例維持已提案，修正已經在進行。要改方向：先關閉 PR 或下架草稿，等案例退回後再審一次。",
    ],
    [{ kind: "kept", caseState: "verified" }, "審核已記錄，案例沒有變動", "案例維持已驗證。"],
  ] as const)("after %j says %s and links to the case", async (effect, summary, detail) => {
    const outcome = await outcomeAfter(done(effect));

    expect(outcome.textContent).toContain(summary);
    expect(outcome.textContent).toContain(detail);
    expect(outcome.textContent).toContain("審核人記為 weiii576");
    expect(within(outcome).getByRole("link", { name: "看這個案例" }).getAttribute("href")).toBe(
      `/admin/cases/${RUN_ID}`,
    );
    expect(within(outcome).getByRole("link", { name: "審下一筆" }).getAttribute("href")).toBe(
      `/admin/reviews/${NEXT_RUN_ID}`,
    );
    expect(screen.queryByRole("button", { name: "送出審核" })).toBeNull();
  });

  it("after a not wrong review says the item is closed and goes back to the list", async () => {
    const outcome = await outcomeAfter(done({ kind: "closed" }, null));

    expect(outcome.textContent).toContain("這一筆已結案");
    expect(outcome.textContent).toContain("留作評審的校準資料");
    expect(outcome.textContent).toContain("審核人記為 weiii576");
    expect(within(outcome).queryByRole("link", { name: "看這個案例" })).toBeNull();
    expect(within(outcome).getByRole("link", { name: /回清單/ }).getAttribute("href")).toBe(
      "/admin/reviews",
    );
  });

  it.each([
    [null, false, null],
    [null, true, "這一輪已經審過。再送出一次，會以新的審核為準。"],
    ["confirmed", true, "判成答錯會更新案例並重新走一次流程，判成沒有答錯會撤回案例。"],
    ["returned", true, "判成答錯會依新的審核重開案例，判成沒有答錯只會留下紀錄。"],
    ["proposed", true, "新的審核只會留下紀錄，案例不會變動。要改方向：先關閉 PR 或下架草稿"],
    ["approved", true, "新的審核只會留下紀錄，案例不會變動。要改方向：先關閉 PR 或下架草稿"],
    ["indexed", true, "新的審核只會留下紀錄，案例不會變動。要改方向：先關閉 PR 或下架草稿"],
    ["verified", true, "已經結束。新的審核只會留下紀錄，案例不會變動。"],
    ["ticketed", true, "已經結束。新的審核只會留下紀錄，案例不會變動。"],
  ] as const)(
    "with the case %s (reviewed before: %s) says what a new review will do",
    (caseState, reviewed, notice) => {
      show({ caseState, reviewed });
      const form = screen.getByRole("form", { name: "審核" });
      if (notice === null) expect(form.textContent).not.toContain("審過");
      else expect(form.textContent).toContain(notice);
    },
  );

  describe("the knowledge search beside the correction", () => {
    function typeCorrection(text: string) {
      choose(/答錯或不足/);
      fireEvent.change(screen.getByRole("textbox", { name: /正確答案/ }), {
        target: { value: text },
      });
    }

    it("explains what the result means and waits for a correction to search for", () => {
      show();
      choose(/答錯或不足/);
      expect(screen.getByText(/知識庫已經有這個答案就是 C（檢索沒撈到），沒有就是 A/)).toBeTruthy();
      expect(
        screen.getByRole<HTMLButtonElement>("button", { name: "查知識庫有沒有這個答案" }).disabled,
      ).toBe(true);
    });

    it("searches for the typed correction and lists the closest passages, collapsed", async () => {
      const { search, submit } = show({
        found: { status: "done", query: FOUND.query, passages: FOUND.passages },
      });
      typeCorrection("單筆訂單 10,000 元以下可選擇宅配貨到付款。");
      fireEvent.click(screen.getByRole("button", { name: "查知識庫有沒有這個答案" }));

      const found = await screen.findByRole("status", { name: "知識庫裡最接近的段落" });
      expect(Object.fromEntries(search.mock.calls[0][1].entries())).toEqual({
        query: "單筆訂單 10,000 元以下可選擇宅配貨到付款。",
      });
      const [closest, next] = within(found).getAllByRole("listitem");
      expect(closest.textContent).toContain("相似度 0.72");
      expect(closest.textContent).toContain("kb/policies/shipping.md");
      expect(closest.textContent).toContain("單筆訂單滿新台幣 1,000 元免運費。客服信箱 [email 已遮蔽]");
      expect(closest.querySelector("details")?.open).toBe(false);
      expect(next.textContent).toContain("相似度 0.31");
      expect(submit).not.toHaveBeenCalled();
    });

    it("never picks the type for the reviewer", async () => {
      show({ found: { status: "done", query: FOUND.query, passages: FOUND.passages } });
      typeCorrection("可以貨到付款。");
      fireEvent.click(screen.getByRole("button", { name: "查知識庫有沒有這個答案" }));
      await screen.findByRole("status", { name: "知識庫裡最接近的段落" });

      const types = screen.getAllByRole<HTMLInputElement>("radio", { name: /^[A-E] / });
      expect(types.map((type) => type.checked)).toEqual([false, false, false, false, false]);
    });

    it("says so when the knowledge base holds nothing close", async () => {
      show({ found: { status: "done", query: "可以貨到付款。", passages: [] } });
      typeCorrection("可以貨到付款。");
      fireEvent.click(screen.getByRole("button", { name: "查知識庫有沒有這個答案" }));
      expect(await screen.findByText("知識庫沒有找到相近的段落。")).toBeTruthy();
    });

    it("says why the search failed", async () => {
      show({ found: { status: "failed", failure: "forbidden" } });
      typeCorrection("可以貨到付款。");
      fireEvent.click(screen.getByRole("button", { name: "查知識庫有沒有這個答案" }));
      expect((await screen.findByRole("alert")).textContent).toContain("不在後台的允許名單內");
    });
  });
});
