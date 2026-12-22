import { z } from "zod";

import { citationSchema } from "./events";
import type { SettledTurn, Turn, TurnFailure } from "./turn";
import { failTurn, isInFlight } from "./turn";

const CLIENT_ID_KEY = "aurora-chat.client-id";
const CONVERSATION_KEY = "aurora-chat.conversation.v1";

const voteSchema = z.enum(["up", "down"]);

const failureSchema = z.discriminatedUnion("kind", [
  z.object({
    kind: z.literal("rate_limited"),
    retryAfterSeconds: z.number().nullable(),
  }),
  z.object({ kind: z.literal("network") }),
  z.object({ kind: z.literal("http"), status: z.number() }),
  z.object({ kind: z.literal("server"), message: z.string() }),
  z.object({ kind: z.literal("protocol"), detail: z.string() }),
  z.object({ kind: z.literal("incomplete") }),
  z.object({ kind: z.literal("stopped") }),
  z.object({ kind: z.literal("interrupted") }),
]) satisfies z.ZodType<TurnFailure>;

const storedTurnSchema = z.discriminatedUnion("phase", [
  z.object({
    phase: z.literal("done"),
    id: z.string().min(1),
    question: z.string(),
    runId: z.uuid(),
    answer: z.string(),
    citations: z.array(citationSchema),
    abstained: z.boolean(),
    vote: z.object({ vote: voteSchema, commented: z.boolean() }).nullable(),
    escalated: z.boolean(),
  }),
  z.object({
    phase: z.literal("failed"),
    id: z.string().min(1),
    question: z.string(),
    runId: z.uuid().nullable(),
    failure: failureSchema,
  }),
]);
type StoredTurn = z.infer<typeof storedTurnSchema>;

const storedConversationSchema = z.object({
  threadId: z.uuid().nullable(),
  turns: z.array(storedTurnSchema),
});

export type Conversation = { threadId: string | null; turns: Turn[] };

export const emptyConversation: Conversation = { threadId: null, turns: [] };

function toStored(turn: Turn): StoredTurn {
  const settled = (
    isInFlight(turn) ? failTurn(turn, { kind: "interrupted" }) : turn
  ) as SettledTurn;
  if (settled.phase === "failed") return settled;
  return {
    phase: "done",
    id: settled.id,
    question: settled.question,
    runId: settled.runId,
    answer: settled.answer,
    citations: settled.citations,
    abstained: settled.abstained,
    vote: settled.feedback.saved,
    escalated: settled.escalation === "sent",
  };
}

function fromStored(stored: StoredTurn): SettledTurn {
  if (stored.phase === "failed") return stored;
  return {
    phase: "done",
    id: stored.id,
    question: stored.question,
    runId: stored.runId,
    answer: stored.answer,
    citations: stored.citations,
    abstained: stored.abstained,
    feedback: { saved: stored.vote, request: { state: "idle" } },
    escalation: stored.escalated ? "sent" : "idle",
  };
}

export function loadConversation(storage: Storage): Conversation {
  const parsed = storedConversationSchema.safeParse(
    readJson(storage, CONVERSATION_KEY),
  );
  if (!parsed.success) {
    remove(storage, CONVERSATION_KEY);
    return emptyConversation;
  }
  return {
    threadId: parsed.data.threadId,
    turns: parsed.data.turns.map(fromStored),
  };
}

export function saveConversation(
  storage: Storage,
  conversation: Conversation,
): void {
  write(
    storage,
    CONVERSATION_KEY,
    JSON.stringify({
      threadId: conversation.threadId,
      turns: conversation.turns.map(toStored),
    }),
  );
}

export function loadClientId(
  storage: Storage,
  generate: () => string = () => crypto.randomUUID(),
): string {
  const stored = z.uuid().safeParse(readJson(storage, CLIENT_ID_KEY));
  if (stored.success) return stored.data;
  const clientId = generate();
  write(storage, CLIENT_ID_KEY, JSON.stringify(clientId));
  return clientId;
}

function readJson(storage: Storage, key: string): unknown {
  try {
    const raw = storage.getItem(key);
    return raw === null ? null : JSON.parse(raw);
  } catch {
    return null;
  }
}

function write(storage: Storage, key: string, value: string): void {
  try {
    storage.setItem(key, value);
  } catch {
    return;
  }
}

function remove(storage: Storage, key: string): void {
  try {
    storage.removeItem(key);
  } catch {
    return;
  }
}
