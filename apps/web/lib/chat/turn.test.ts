import { describe, expect, it } from "vitest";

import type { ChatEvent } from "./events";
import type { Turn } from "./turn";
import { applyChatEvent, endStream, failTurn, newTurn } from "./turn";

const RUN_ID = "0194f3a0-0000-7000-8000-000000000001";
const THREAD_ID = "0194f3a0-0000-7000-8000-0000000000aa";

const started: ChatEvent = { event: "started", run_id: RUN_ID, thread_id: THREAD_ID };
const token = (text: string): ChatEvent => ({ event: "token", text });
const tool: ChatEvent = { event: "tool", name: "search_knowledge" };
const final: ChatEvent = {
  event: "final",
  answer: "耳機保固 12 個月 [K1]。",
  citations: [{ marker: "K1", doc_id: "kb/a.md", title: "耳機保固" }],
  abstained: false,
};

function after(...events: ChatEvent[]): Turn {
  return events.reduce<Turn>(applyChatEvent, newTurn("t1", "耳機保固多久？"));
}

describe("applyChatEvent", () => {
  it("starts in sending and has no run id until the stream starts", () => {
    expect(after()).toEqual({ phase: "sending", id: "t1", question: "耳機保固多久？" });
    expect(after(started)).toMatchObject({ phase: "streaming", runId: RUN_ID, text: "" });
  });

  it("appends tokens in order", () => {
    expect(after(started, token("耳"), token("機"))).toMatchObject({
      phase: "streaming",
      text: "耳機",
    });
  });

  it("shows the running tool and clears the preamble streamed before it", () => {
    const running = after(started, token("我幫您查一下。"), tool);
    expect(running).toEqual({
      phase: "tool",
      id: "t1",
      question: "耳機保固多久？",
      runId: RUN_ID,
      tool: "search_knowledge",
    });
    expect(after(started, token("我幫您查一下。"), tool, token("耳"))).toMatchObject({
      phase: "streaming",
      text: "耳",
    });
  });

  it("replaces the streamed text with the final answer", () => {
    const done = after(started, tool, token("耳機保固十二個月"), final);
    expect(done).toEqual({
      phase: "done",
      id: "t1",
      question: "耳機保固多久？",
      runId: RUN_ID,
      answer: "耳機保固 12 個月 [K1]。",
      citations: [{ marker: "K1", doc_id: "kb/a.md", title: "耳機保固" }],
      abstained: false,
      feedback: { saved: null, request: { state: "idle" } },
      escalation: "idle",
    });
  });

  it("finishes a turn whose final event arrives while a tool is shown", () => {
    expect(after(started, tool, final)).toMatchObject({ phase: "done" });
  });

  it("fails with the server message on an error event and keeps the run id", () => {
    const failed = after(started, token("耳"), { event: "error", message: "暫時無法回覆" });
    expect(failed).toEqual({
      phase: "failed",
      id: "t1",
      question: "耳機保固多久？",
      runId: RUN_ID,
      failure: { kind: "server", message: "暫時無法回覆" },
    });
  });

  it("fails without a run id when the error comes before the stream starts", () => {
    expect(after({ event: "error", message: "x" })).toMatchObject({
      phase: "failed",
      runId: null,
    });
  });

  it.each([
    ["a token before started", [token("耳")]],
    ["a final before started", [final]],
    ["a second started", [started, started]],
  ])("fails as a protocol error on %s", (_case, events) => {
    expect(after(...events)).toMatchObject({
      phase: "failed",
      failure: { kind: "protocol" },
    });
  });

  it("ignores events that arrive after the turn settled", () => {
    const done = after(started, final);
    expect(applyChatEvent(done, token("更多"))).toBe(done);
    const failed = after(started, { event: "error", message: "x" });
    expect(applyChatEvent(failed, final)).toBe(failed);
  });
});

describe("endStream", () => {
  it("fails a turn whose stream ended without a final event", () => {
    expect(endStream(after(started, token("耳")))).toMatchObject({
      phase: "failed",
      runId: RUN_ID,
      failure: { kind: "incomplete" },
    });
  });

  it("leaves a finished turn alone", () => {
    const done = after(started, final);
    expect(endStream(done)).toBe(done);
  });
});

describe("failTurn", () => {
  it("does not overwrite the first failure", () => {
    const stopped = failTurn(after(started), { kind: "stopped" });
    expect(failTurn(stopped, { kind: "network" })).toBe(stopped);
  });
});
