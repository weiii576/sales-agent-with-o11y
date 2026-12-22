import { create } from "zustand";

import { sendEscalation, sendFeedback, streamChat } from "./api";
import type { Conversation } from "./storage";
import {
  emptyConversation,
  loadClientId,
  loadConversation,
  saveConversation,
} from "./storage";
import type { DoneTurn, Turn, Vote } from "./turn";
import {
  applyChatEvent,
  endStream,
  failTurn,
  isInFlight,
  newTurn,
} from "./turn";

type ChatState = Conversation & {
  hydrated: boolean;
  clientId: string;
  hydrate: () => void;
  send: (question: string) => Promise<void>;
  retry: (turnId: string) => Promise<void>;
  stop: () => void;
  vote: (turnId: string, vote: Vote, comment: string | null) => Promise<void>;
  escalate: (turnId: string) => Promise<void>;
  startNewConversation: () => void;
};

let inFlightRequest: AbortController | null = null;

export const useChat = create<ChatState>()((set, get) => {
  const updateTurn = (turnId: string, change: (turn: Turn) => Turn) =>
    set((state) => ({
      turns: state.turns.map((turn) =>
        turn.id === turnId ? change(turn) : turn,
      ),
    }));

  const updateDoneTurn = (
    turnId: string,
    change: (turn: DoneTurn) => DoneTurn,
  ) => updateTurn(turnId, (turn) => (turn.phase === "done" ? change(turn) : turn));

  const run = async (question: string) => {
    const turn = newTurn(crypto.randomUUID(), question);
    const request = new AbortController();
    inFlightRequest = request;
    set((state) => ({ turns: [...state.turns, turn] }));
    const { threadId, clientId } = get();
    for await (const item of streamChat(
      { message: question, threadId, clientId },
      request.signal,
    )) {
      if (item.kind === "failure") {
        updateTurn(turn.id, (current) => failTurn(current, item.failure));
        break;
      }
      if (item.event.event === "started") {
        set({ threadId: item.event.thread_id });
      }
      updateTurn(turn.id, (current) => applyChatEvent(current, item.event));
    }
    updateTurn(turn.id, endStream);
    if (inFlightRequest === request) inFlightRequest = null;
  };

  return {
    ...emptyConversation,
    hydrated: false,
    clientId: "",

    hydrate: () => {
      if (get().hydrated) return;
      set({
        ...loadConversation(window.localStorage),
        clientId: loadClientId(window.localStorage),
        hydrated: true,
      });
    },

    send: async (question) => {
      const message = question.trim();
      if (message === "" || !get().hydrated || get().turns.some(isInFlight)) {
        return;
      }
      await run(message);
    },

    retry: async (turnId) => {
      const failed = get().turns.find((turn) => turn.id === turnId);
      if (failed?.phase !== "failed" || get().turns.some(isInFlight)) return;
      set((state) => ({
        turns: state.turns.filter((turn) => turn.id !== turnId),
      }));
      await run(failed.question);
    },

    stop: () => inFlightRequest?.abort(),

    vote: async (turnId, vote, comment) => {
      const turn = get().turns.find((candidate) => candidate.id === turnId);
      if (turn?.phase !== "done" || turn.feedback.request.state === "saving") {
        return;
      }
      updateDoneTurn(turnId, (current) => ({
        ...current,
        feedback: { ...current.feedback, request: { state: "saving", vote } },
      }));
      const saved = await sendFeedback({ runId: turn.runId, vote, comment });
      updateDoneTurn(turnId, (current) => ({
        ...current,
        feedback: saved
          ? {
              saved: { vote, commented: comment !== null },
              request: { state: "idle" },
            }
          : { ...current.feedback, request: { state: "failed", vote } },
      }));
    },

    escalate: async (turnId) => {
      const turn = get().turns.find((candidate) => candidate.id === turnId);
      if (
        turn?.phase !== "done" ||
        turn.escalation === "sending" ||
        turn.escalation === "sent"
      ) {
        return;
      }
      updateDoneTurn(turnId, (current) => ({
        ...current,
        escalation: "sending",
      }));
      const sent = await sendEscalation(turn.runId);
      updateDoneTurn(turnId, (current) => ({
        ...current,
        escalation: sent ? "sent" : "failed",
      }));
    },

    startNewConversation: () => {
      inFlightRequest?.abort();
      set(emptyConversation);
    },
  };
});

useChat.subscribe((state, previous) => {
  if (!state.hydrated) return;
  if (state.turns === previous.turns && state.threadId === previous.threadId) {
    return;
  }
  saveConversation(window.localStorage, {
    threadId: state.threadId,
    turns: state.turns,
  });
});
