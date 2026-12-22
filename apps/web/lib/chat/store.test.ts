import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { loadConversation } from "./storage";
import { useChat } from "./store";

const FIXTURES = join(import.meta.dirname, "../../../../contracts/chat-sse");
const RUN_ID = "0194f3a0-0000-7000-8000-000000000001";
const THREAD_ID = "0194f3a0-0000-7000-8000-0000000000aa";
const STARTED = `event: started\ndata: {"run_id":"${RUN_ID}","thread_id":"${THREAD_ID}"}\n\n`;

const initialState = useChat.getState();

function recordedStream(name: string): Response {
  return new Response(readFileSync(join(FIXTURES, `${name}.sse`)), {
    headers: { "Content-Type": "text/event-stream" },
  });
}

function streamOf(text: string): Response {
  return new Response(text, { headers: { "Content-Type": "text/event-stream" } });
}

function serve(...responses: Array<Response | Error>) {
  const fetcher = vi.fn(async () => {
    const next = responses.shift();
    if (next === undefined) throw new Error("the test served no more responses");
    if (next instanceof Error) throw next;
    return next;
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

function sent(fetcher: ReturnType<typeof serve>, call: number) {
  const [path, init] = fetcher.mock.calls[call] as unknown as [string, RequestInit];
  return { path, body: JSON.parse(String(init.body)) as unknown };
}

function sentBody(fetcher: ReturnType<typeof serve>, call: number): unknown {
  return sent(fetcher, call).body;
}

function lastTurn() {
  const turn = useChat.getState().turns.at(-1);
  if (turn === undefined) throw new Error("the conversation has no turns");
  return turn;
}

beforeEach(() => {
  localStorage.clear();
  useChat.setState(initialState, true);
  useChat.getState().hydrate();
});

afterEach(() => vi.unstubAllGlobals());

describe("sending a message", () => {
  it("ends with the final answer and keeps the thread for the next message", async () => {
    const fetcher = serve(recordedStream("knowledge"), recordedStream("product"));
    await useChat.getState().send("  耳機保固多久？  ");
    expect(lastTurn()).toMatchObject({
      phase: "done",
      question: "耳機保固多久？",
      runId: RUN_ID,
      answer: "耳機保固 **12 個月** [K1]。\n\n- 自發票日起算\n- 人為損壞不在範圍內",
    });

    await useChat.getState().send("AX-200 多少錢？");
    const { clientId } = useChat.getState();
    expect(clientId).toMatch(/^[0-9a-f-]{36}$/);
    expect(sentBody(fetcher, 0)).toEqual({ message: "耳機保固多久？", client_id: clientId });
    expect(sentBody(fetcher, 1)).toEqual({
      message: "AX-200 多少錢？",
      client_id: clientId,
      thread_id: THREAD_ID,
    });
  });

  it("stores the conversation so a reload restores it", async () => {
    serve(recordedStream("knowledge"));
    await useChat.getState().send("耳機保固多久？");
    const restored = loadConversation(localStorage);
    expect(restored.threadId).toBe(THREAD_ID);
    expect(restored.turns).toEqual(useChat.getState().turns);
  });

  it("does not start a second turn while one is in flight", async () => {
    const fetcher = serve(recordedStream("knowledge"));
    const first = useChat.getState().send("耳機保固多久？");
    await useChat.getState().send("第二題");
    await first;
    expect(fetcher).toHaveBeenCalledOnce();
    expect(useChat.getState().turns).toHaveLength(1);
  });
});

describe("a failed turn", () => {
  it.each([
    [
      "a rate limit",
      () => new Response("{}", { status: 429, headers: { "Retry-After": "60" } }),
      { kind: "rate_limited", retryAfterSeconds: 60 },
      null,
    ],
    ["a server error status", () => new Response("{}", { status: 502 }), { kind: "http", status: 502 }, null],
    ["a network failure", () => new TypeError("Failed to fetch"), { kind: "network" }, null],
    [
      "an error event mid-stream",
      () => streamOf(`${STARTED}event: token\ndata: {"text":"耳"}\n\nevent: error\ndata: {"message":"暫時無法回覆，請稍後再試。"}\n\n`),
      { kind: "server", message: "暫時無法回覆，請稍後再試。" },
      RUN_ID,
    ],
    [
      "a stream that ends without a final event",
      () => streamOf(`${STARTED}event: token\ndata: {"text":"耳"}\n\n`),
      { kind: "incomplete" },
      RUN_ID,
    ],
    [
      "a stream cut in the middle of the final event",
      () => streamOf(`${STARTED}event: final\ndata: {"answer":"耳機`),
      { kind: "incomplete" },
      RUN_ID,
    ],
    [
      "a connection that drops after the stream started",
      () =>
        new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              controller.enqueue(new TextEncoder().encode(STARTED));
            },
            pull(controller) {
              controller.error(new TypeError("network error"));
            },
          }),
        ),
      { kind: "incomplete" },
      RUN_ID,
    ],
  ])("from %s can be retried and the retry replaces it", async (_case, response, failure, runId) => {
    serve(response(), recordedStream("knowledge"));
    await useChat.getState().send("耳機保固多久？");
    const failed = lastTurn();
    expect(failed).toMatchObject({ phase: "failed", question: "耳機保固多久？", runId, failure });

    await useChat.getState().retry(failed.id);
    expect(useChat.getState().turns).toHaveLength(1);
    expect(lastTurn()).toMatchObject({ phase: "done", question: "耳機保固多久？" });
  });

  it("from an event that fails validation is shown as a failure, not dropped", async () => {
    serve(streamOf(`${STARTED}event: token\ndata: {"text":"耳"}\n\nevent: final\ndata: {"answer":"耳機","citations":"none","abstained":false}\n\n`));
    await useChat.getState().send("耳機保固多久？");
    const failed = lastTurn();
    expect(failed).toMatchObject({ phase: "failed", runId: RUN_ID, failure: { kind: "protocol" } });
    expect(failed.phase === "failed" && failed.failure.kind === "protocol" && failed.failure.detail).toContain("final 事件格式不符");
  });

  it("from stop aborts the request and can be retried", async () => {
    const fetcher = vi.fn(
      (_url: string, init: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init.signal?.addEventListener("abort", () =>
            reject(new DOMException("aborted", "AbortError")),
          );
        }),
    );
    vi.stubGlobal("fetch", fetcher);
    const sending = useChat.getState().send("耳機保固多久？");
    expect(lastTurn().phase).toBe("sending");
    useChat.getState().stop();
    await sending;
    expect(lastTurn()).toMatchObject({ phase: "failed", failure: { kind: "stopped" } });
  });
});

describe("feedback on a finished answer", () => {
  async function finishedTurn(...responses: Response[]) {
    const fetcher = serve(recordedStream("knowledge"), ...responses);
    await useChat.getState().send("耳機保固多久？");
    return { fetcher, turnId: lastTurn().id };
  }

  const noContent = () => new Response(null, { status: 204 });

  it("saves a thumbs down, then a comment, then a changed vote", async () => {
    const { fetcher, turnId } = await finishedTurn(noContent(), noContent(), noContent());

    await useChat.getState().vote(turnId, "down", null);
    expect(sent(fetcher, 1)).toEqual({ path: "/api/feedback", body: { run_id: RUN_ID, score: 0 } });
    expect(lastTurn()).toMatchObject({
      feedback: { saved: { vote: "down", commented: false }, request: { state: "idle" } },
    });

    await useChat.getState().vote(turnId, "down", "沒有回答到");
    expect(sentBody(fetcher, 2)).toEqual({ run_id: RUN_ID, score: 0, comment: "沒有回答到" });
    expect(lastTurn()).toMatchObject({ feedback: { saved: { vote: "down", commented: true } } });

    await useChat.getState().vote(turnId, "up", null);
    expect(sentBody(fetcher, 3)).toEqual({ run_id: RUN_ID, score: 1 });
    expect(lastTurn()).toMatchObject({ feedback: { saved: { vote: "up", commented: false } } });
  });

  it("keeps the last saved vote and reports the failure when a vote is rejected", async () => {
    const { turnId } = await finishedTurn(noContent(), new Response("{}", { status: 404 }));
    await useChat.getState().vote(turnId, "up", null);
    await useChat.getState().vote(turnId, "down", null);
    expect(lastTurn()).toMatchObject({
      feedback: { saved: { vote: "up" }, request: { state: "failed", vote: "down" } },
    });
  });

  it("records an escalation once", async () => {
    const { fetcher, turnId } = await finishedTurn(noContent());
    await useChat.getState().escalate(turnId);
    await useChat.getState().escalate(turnId);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(sent(fetcher, 1)).toEqual({ path: "/api/escalate", body: { run_id: RUN_ID } });
    expect(lastTurn()).toMatchObject({ escalation: "sent" });
  });

  it("reports a failed escalation and lets it be sent again", async () => {
    const { turnId } = await finishedTurn(new Response("{}", { status: 500 }), noContent());
    await useChat.getState().escalate(turnId);
    expect(lastTurn()).toMatchObject({ escalation: "failed" });
    await useChat.getState().escalate(turnId);
    expect(lastTurn()).toMatchObject({ escalation: "sent" });
  });
});

describe("starting a new conversation", () => {
  it("clears the turns and the thread, and keeps the client id", async () => {
    const fetcher = serve(recordedStream("knowledge"), recordedStream("product"));
    await useChat.getState().send("耳機保固多久？");
    const { clientId } = useChat.getState();

    useChat.getState().startNewConversation();
    expect(useChat.getState()).toMatchObject({ turns: [], threadId: null, clientId });
    expect(loadConversation(localStorage)).toEqual({ threadId: null, turns: [] });

    await useChat.getState().send("AX-200 多少錢？");
    expect(sentBody(fetcher, 1)).toEqual({ message: "AX-200 多少錢？", client_id: clientId });
  });
});
