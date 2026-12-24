import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fixture } from "@/lib/admin/fixtures";
import { readLinkHosts } from "@/lib/admin/links";
import type { ReviewTurn } from "@/lib/admin/schema";
import { reviewTurnSchema } from "@/lib/admin/schema";

import { ReviewTurnView } from "./review-turn";

afterEach(cleanup);

function show(name: string, change: (turn: ReviewTurn) => ReviewTurn = (turn) => turn) {
  const turn = change(reviewTurnSchema.parse(fixture(name)));
  render(
    <ReviewTurnView turn={turn} linkHosts={readLinkHosts({})}>
      <p>the form</p>
    </ReviewTurnView>,
  );
  return turn;
}

function section(title: string): HTMLElement {
  const found = screen.getByRole("heading", { name: title }).closest("section");
  if (found === null) throw new Error(`no section titled ${title}`);
  return found;
}

function collapsed(summary: RegExp): HTMLDetailsElement {
  const found = screen.getByText(summary).closest("details");
  if (found === null) throw new Error(`nothing collapsed under ${summary}`);
  return found;
}

describe("a turn under review", () => {
  it("puts the question, the answer, and the reasons it was flagged in plain sight", () => {
    show("review-turn-flagged");

    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "那可以貨到付款嗎？回信到 [email 已遮蔽]",
    );
    expect(screen.getByText("待審核", { selector: "span" })).toBeTruthy();
    const answer = section("客服的回答");
    expect(answer.textContent).toContain("很抱歉，目前的資料沒有提到貨到付款");
    expect(answer.textContent).toContain("表示答不出來");
    expect(answer.closest("details")).toBeNull();
    const reasons = section("為什麼被標記");
    expect(reasons.textContent).toContain("顧客按了倒讚：「根本沒回答，請打 [電話已遮蔽]」");
    expect(reasons.textContent).toContain("評審「資料足夠」未通過：段落沒有提到貨到付款。");
    expect(reasons.closest("details")).toBeNull();
    expect(screen.getByText("the form")).toBeTruthy();
  });

  it("keeps the long context one click away", () => {
    show("review-turn-flagged");

    const judges = collapsed(/^評審$/);
    expect(judges.open).toBe(false);
    expect(judges.querySelector("summary")?.textContent).toBe(
      "評審資料足夠未通過有憑有據通過切題通過",
    );
    expect(judges.textContent).toContain("段落沒有提到貨到付款。");
    expect(judges.textContent).toContain("回覆沒有超出段落。");

    const evidence = collapsed(/回答依據的工具輸出（1）/);
    expect(evidence.open).toBe(false);
    expect(evidence.textContent).toContain("search_knowledge");
    expect(evidence.textContent).toContain('{"query": "是否提供貨到付款"}');
    expect(evidence.textContent).toContain("單筆訂單滿新台幣 1,000 元免運費。");
    const passages = within(evidence).getByRole("list", { name: "檢索到的段落" });
    expect(within(passages).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "K1kb/policies/payment.md相似度 0.41答案沒引用",
      "K2kb/policies/shipping.md相似度 0.12答案沒引用",
    ]);

    const conversation = collapsed(/這段對話先前的訊息（1）/);
    expect(conversation.open).toBe(false);
    expect(conversation.textContent).toContain("我叫王小明，電話 [電話已遮蔽]，想問付款方式");

    const earlier = collapsed(/這段對話先前的工具輸出（1）/);
    expect(earlier.open).toBe(false);
    expect(earlier.textContent).toContain('{"query": "付款方式"}');
  });

  it("shows the answer with its citation markers, the cited passage, and product rows", () => {
    show("review-turn-product");

    expect(section("客服的回答").textContent).toContain("保固 24 個月 [K1]。");
    expect(section("客服的回答").textContent).toContain("有作答");
    const evidence = collapsed(/回答依據的工具輸出（2）/);
    expect(evidence.textContent).toContain("lookup_product");
    expect(evidence.textContent).toContain('"型號": "AX-200"');
    expect(evidence.textContent).toContain('"價格（新台幣）": 3290');
    expect(evidence.textContent).toContain(
      "K1kb/policies/warranty-earphones.md相似度 0.93答案有引用",
    );
    expect(screen.queryByText(/這段對話先前/)).toBeNull();
  });

  it("says a turn that was not flagged is a spot check", () => {
    show("review-turn-spot-check");

    expect(screen.getByText("抽查", { selector: "span" })).toBeTruthy();
    expect(section("為什麼看這一輪").textContent).toContain("這一輪沒有被標記，是抽查");
    expect(screen.queryByRole("heading", { name: "為什麼被標記" })).toBeNull();
    expect(screen.queryByText(/標記原因沒有紀錄/)).toBeNull();
  });

  it("says the reasons were not recorded and the evidence was not stored for an old turn", () => {
    show("review-turn-without-evidence");

    expect(section("為什麼被標記").textContent).toContain("標記原因沒有紀錄");
    expect(screen.getByText(/工具輸出只有 trace 裡看得到/)).toBeTruthy();
    expect(screen.queryByText(/回答依據的工具輸出/)).toBeNull();
    expect(screen.queryByText(/^評審$/)).toBeNull();
  });

  it("links to the trace only when the API has one, and only on an expected host", () => {
    const turn = show("review-turn-flagged");
    expect(screen.getByRole("link", { name: /LangSmith 上的 trace/ }).getAttribute("href")).toBe(
      turn.trace_url,
    );
    cleanup();

    show("review-turn-without-evidence");
    expect(screen.queryByText(/trace$/)).toBeNull();
    expect(screen.queryByRole("link", { name: /trace/ })).toBeNull();
    cleanup();

    show("review-turn-flagged", (flagged) => ({ ...flagged, trace_url: "javascript:alert(1)" }));
    expect(screen.queryByRole("link", { name: /trace/ })).toBeNull();
    expect(document.querySelector('a[href^="javascript"]')).toBeNull();
  });

  it("lists the earlier reviews of a turn that already has a case", () => {
    const turn = show("review-turn-flagged", (flagged) => ({
      ...flagged,
      waits_for_review: false,
      case_state: "proposed",
      reviews: [
        {
          source: "admin",
          reviewed_by: "weiii576",
          reviewed_at: "2026-12-21T04:00:00Z",
          simulated: false,
          spot_check: true,
          is_wrong: true,
          failure_type: "B",
          correction: "保固 12 個月。",
          expected_doc: null,
        },
        {
          source: "simulator",
          reviewed_by: null,
          reviewed_at: "2026-12-21T03:00:00Z",
          simulated: true,
          spot_check: false,
          is_wrong: false,
          failure_type: null,
          correction: null,
          expected_doc: null,
        },
      ],
    }));

    expect(screen.getByText("已審核")).toBeTruthy();
    const [latest, first] = within(section("審核紀錄（2）")).getAllByRole("listitem");
    expect(latest.textContent).toContain("答錯：B 內容錯誤");
    expect(latest.textContent).toContain("後台 · weiii576 · 2026-12-21 12:00");
    expect(within(latest).getByText("抽查")).toBeTruthy();
    expect(within(latest).queryByText("模擬審核")).toBeNull();
    expect(first.textContent).toContain("沒有答錯");
    expect(first.textContent).toContain("模擬器 · 2026-12-21 11:00");
    expect(within(first).getByText("模擬審核")).toBeTruthy();
    expect(screen.getByRole("link", { name: "這一輪的案例" }).getAttribute("href")).toBe(
      `/admin/cases/${turn.run_id}`,
    );
  });
});
