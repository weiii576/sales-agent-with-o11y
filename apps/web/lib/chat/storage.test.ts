import { beforeEach, describe, expect, it } from "vitest";

import {
  emptyConversation,
  loadClientId,
  loadConversation,
  saveConversation,
} from "./storage";
import type { Turn } from "./turn";

const RUN_ID = "0194f3a0-0000-7000-8000-000000000001";
const THREAD_ID = "0194f3a0-0000-7000-8000-0000000000aa";
const CONVERSATION_KEY = "aurora-chat.conversation.v1";
const CLIENT_ID_KEY = "aurora-chat.client-id";

const done: Turn = {
  phase: "done",
  id: "t1",
  question: "耳機保固多久？",
  runId: RUN_ID,
  answer: "12 個月 [K1]。",
  citations: [{ marker: "K1", doc_id: "kb/a.md", title: "耳機保固" }],
  abstained: false,
  feedback: { saved: { vote: "down", commented: true }, request: { state: "idle" } },
  escalation: "sent",
};

beforeEach(() => localStorage.clear());

describe("conversation storage", () => {
  it("restores what was saved", () => {
    saveConversation(localStorage, { threadId: THREAD_ID, turns: [done] });
    expect(loadConversation(localStorage)).toEqual({ threadId: THREAD_ID, turns: [done] });
  });

  it("starts empty when nothing is stored", () => {
    expect(loadConversation(localStorage)).toEqual(emptyConversation);
  });

  it("restores a turn that was still streaming as an interrupted failure", () => {
    const streaming: Turn = {
      phase: "streaming",
      id: "t2",
      question: "運費？",
      runId: RUN_ID,
      text: "滿",
    };
    saveConversation(localStorage, { threadId: THREAD_ID, turns: [done, streaming] });
    expect(loadConversation(localStorage).turns[1]).toEqual({
      phase: "failed",
      id: "t2",
      question: "運費？",
      runId: RUN_ID,
      failure: { kind: "interrupted" },
    });
  });

  it("does not restore a request that was in progress", () => {
    const saving: Turn = {
      ...done,
      feedback: { saved: null, request: { state: "saving", vote: "up" } },
      escalation: "sending",
    };
    saveConversation(localStorage, { threadId: THREAD_ID, turns: [saving] });
    expect(loadConversation(localStorage).turns[0]).toMatchObject({
      feedback: { saved: null, request: { state: "idle" } },
      escalation: "idle",
    });
  });

  it.each([
    ["text that is not JSON", "{oops"],
    ["JSON of another shape", JSON.stringify({ messages: [] })],
    ["a thread id that is not a UUID", JSON.stringify({ threadId: "1", turns: [] })],
    [
      "a turn in a phase that cannot be stored",
      JSON.stringify({ threadId: null, turns: [{ phase: "streaming", id: "t", question: "q" }] }),
    ],
    [
      "a done turn without a run id",
      JSON.stringify({
        threadId: null,
        turns: [{ phase: "done", id: "t", question: "q", answer: "a", citations: [], abstained: false, vote: null, escalated: false }],
      }),
    ],
  ])("starts empty and removes the entry when it holds %s", (_case, stored) => {
    localStorage.setItem(CONVERSATION_KEY, stored);
    expect(loadConversation(localStorage)).toEqual(emptyConversation);
    expect(localStorage.getItem(CONVERSATION_KEY)).toBeNull();
  });

  it("starts empty when storage cannot be read", () => {
    const blocked = {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
      removeItem: () => {
        throw new Error("blocked");
      },
    } as unknown as Storage;
    expect(loadConversation(blocked)).toEqual(emptyConversation);
    expect(() => saveConversation(blocked, emptyConversation)).not.toThrow();
    expect(loadClientId(blocked, () => THREAD_ID)).toBe(THREAD_ID);
  });
});

describe("client id storage", () => {
  it("creates an id once and returns the same one afterwards", () => {
    const first = loadClientId(localStorage);
    expect(first).toMatch(/^[0-9a-f-]{36}$/);
    expect(loadClientId(localStorage)).toBe(first);
  });

  it("replaces a stored value that is not a UUID", () => {
    localStorage.setItem(CLIENT_ID_KEY, JSON.stringify({ id: 1 }));
    expect(loadClientId(localStorage, () => THREAD_ID)).toBe(THREAD_ID);
    expect(loadClientId(localStorage)).toBe(THREAD_ID);
  });

  it("survives a conversation that could not be restored", () => {
    const clientId = loadClientId(localStorage);
    localStorage.setItem(CONVERSATION_KEY, "{oops");
    loadConversation(localStorage);
    expect(loadClientId(localStorage)).toBe(clientId);
  });
});
