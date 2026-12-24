import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fixture } from "@/lib/admin/fixtures";
import type { SpotCheckState } from "@/lib/admin/review-action";
import { reviewQueueSchema } from "@/lib/admin/schema";

import { ReviewQueueView } from "./review-queue";

afterEach(cleanup);

function show(name: string, result: SpotCheckState = { status: "idle" }) {
  const queue = reviewQueueSchema.parse(fixture(name));
  const spotCheck = vi.fn(async () => result);
  render(<ReviewQueueView queue={queue} spotCheck={spotCheck} />);
  return { queue, spotCheck };
}

function rows(): HTMLElement[] {
  const list = screen.getByRole("list", { name: /等待審核/ });
  return within(list)
    .getAllByRole("listitem")
    .filter((item) => item.parentElement === list);
}

describe("review queue", () => {
  it("lists the waiting turns oldest first with a count that is the backlog", () => {
    const { queue } = show("reviews");

    expect(screen.getByRole("heading", { name: /等待審核（3）/ })).toBeTruthy();
    expect(
      screen
        .getAllByRole("link")
        .map((link) => link.getAttribute("href")),
    ).toEqual(queue.pending.map((pending) => `/admin/reviews/${pending.run_id}`));
    const second = rows()[1];
    expect(second.textContent).toContain("那可以貨到付款嗎？回信到 [email 已遮蔽]");
    expect(second.textContent).toContain("很抱歉，目前的資料沒有提到貨到付款");
    expect(second.textContent).toContain("標記於 2026-12-21 06:00");
  });

  it("says every reason a turn was flagged in plain words", () => {
    show("reviews");
    const [unrecorded, gap, product] = rows().map((row) => row.textContent ?? "");

    expect(gap).toContain("顧客按了倒讚：「根本沒回答，請打 [電話已遮蔽]」");
    expect(gap).toContain("顧客換個說法又問了一次");
    expect(gap).toContain("顧客要求轉真人");
    expect(gap).toContain("客服表示答不出來");
    expect(gap).toContain("評審「資料足夠」未通過：段落沒有提到貨到付款。");
    expect(product).toContain("評審「有憑有據」未通過：段落寫 12 個月，回覆說 24 個月。");
    expect(product).toContain("評審「切題」未通過：回覆沒有回答顧客問的事。");
    expect(unrecorded).toContain("標記原因沒有紀錄");
  });

  it("shows a thumbs down without a comment as just the thumbs down", () => {
    const queue = reviewQueueSchema.parse(fixture("reviews"));
    queue.pending[0].triggers = [{ kind: "thumbs_down", reason: null }];
    render(<ReviewQueueView queue={queue} spotCheck={vi.fn()} />);
    const first = rows()[0];
    expect(within(first).getByText("顧客按了倒讚")).toBeTruthy();
    expect(first.textContent).not.toContain("：");
    expect(first.textContent).not.toContain("標記原因沒有紀錄");
  });

  it("says nothing waits and nothing can be spot checked on an empty queue", () => {
    show("reviews-empty");
    expect(screen.getByText("沒有等待審核的對話")).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText(/目前沒有可以抽查的對話/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "抽查一筆" })).toBeNull();
  });

  it("offers a spot check and says why spot checks exist", () => {
    const { spotCheck } = show("reviews");
    expect(screen.getByText(/評審會放行忠實引用錯誤文件的答案/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "抽查一筆" }));
    return waitFor(() => expect(spotCheck).toHaveBeenCalledOnce());
  });

  it("says nothing is eligible when the spot check finds no turn", async () => {
    show("reviews", { status: "none" });
    fireEvent.click(screen.getByRole("button", { name: "抽查一筆" }));
    expect(await screen.findByText(/目前沒有可以抽查的對話/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "抽查一筆" })).toBeNull();
  });

  it("says why a spot check failed", async () => {
    show("reviews", { status: "failed", failure: "signed_out" });
    fireEvent.click(screen.getByRole("button", { name: "抽查一筆" }));
    expect((await screen.findByRole("alert")).textContent).toContain("登入已失效");
  });

  it("stays on the list when the server refuses the spot check outright", async () => {
    const queue = reviewQueueSchema.parse(fixture("reviews"));
    const refused = vi.fn(async () => {
      throw new Error("An unexpected response was received from the server.");
    });
    render(<ReviewQueueView queue={queue} spotCheck={refused} />);
    fireEvent.click(screen.getByRole("button", { name: "抽查一筆" }));
    expect((await screen.findByRole("alert")).textContent).toContain("登入可能已經失效");
    expect(screen.getByRole("heading", { name: /等待審核（3）/ })).toBeTruthy();
  });
});
