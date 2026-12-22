import { describe, expect, it } from "vitest";

import { parseChatEvent } from "./events";

const RUN_ID = "0194f3a0-0000-7000-8000-000000000001";
const THREAD_ID = "0194f3a0-0000-7000-8000-0000000000aa";

function parse(event: string, data: unknown) {
  return parseChatEvent({ event, data: JSON.stringify(data) });
}

describe("parseChatEvent", () => {
  it.each([
    ["started", { run_id: RUN_ID, thread_id: THREAD_ID }],
    ["token", { text: "耳" }],
    ["tool", { name: "search_knowledge" }],
    ["tool", { name: "lookup_product" }],
    ["tool", { name: "create_lead" }],
    [
      "final",
      {
        answer: "保固 12 個月 [K1]。",
        citations: [{ marker: "K1", doc_id: "kb/a.md", title: "保固" }],
        abstained: false,
      },
    ],
    ["error", { message: "暫時無法回覆" }],
  ])("accepts a %s event", (event, data) => {
    expect(parse(event, data)).toEqual({ ok: true, event: { event, ...data } });
  });

  it.each([
    ["an unknown event name", "progress", { text: "x" }],
    ["a started event without a run id", "started", { thread_id: THREAD_ID }],
    ["a run id that is not a UUID", "started", { run_id: "7", thread_id: THREAD_ID }],
    ["a token whose text is a number", "token", { text: 1 }],
    ["a tool the client does not know", "tool", { name: "delete_everything" }],
    ["a final event without abstained", "final", { answer: "x", citations: [] }],
    ["a citation without a title", "final", {
      answer: "x",
      citations: [{ marker: "K1", doc_id: "kb/a.md" }],
      abstained: false,
    }],
    ["data that is an array", "token", ["x"]],
    ["data that is null", "token", null],
  ])("rejects %s", (_case, event, data) => {
    const parsed = parse(event, data);
    expect(parsed.ok).toBe(false);
  });

  it("rejects data that is not JSON and says which event it was", () => {
    expect(parseChatEvent({ event: "token", data: '{"text":' })).toEqual({
      ok: false,
      detail: "token 事件的資料不是 JSON",
    });
  });

  it("does not let the data override the event name", () => {
    const parsed = parse("token", { event: "final", text: "x" });
    expect(parsed).toEqual({ ok: true, event: { event: "token", text: "x" } });
  });
});
