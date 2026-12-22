import type { ChatEvent } from "./events";
import { parseChatEvent } from "./events";
import { readSse } from "./sse";
import type { TurnFailure, Vote } from "./turn";

export type ChatStreamItem =
  | { kind: "event"; event: ChatEvent }
  | { kind: "failure"; failure: TurnFailure };

export type ChatRequest = {
  message: string;
  threadId: string | null;
  clientId: string;
};

type Fetcher = typeof fetch;

const JSON_HEADERS = { "Content-Type": "application/json" };

export async function* streamChat(
  request: ChatRequest,
  signal: AbortSignal,
  fetcher: Fetcher = fetch,
): AsyncGenerator<ChatStreamItem> {
  let streamOpened = false;
  try {
    const response = await fetcher("/api/chat", {
      method: "POST",
      headers: { ...JSON_HEADERS, Accept: "text/event-stream" },
      body: JSON.stringify({
        message: request.message,
        client_id: request.clientId,
        ...(request.threadId === null ? {} : { thread_id: request.threadId }),
      }),
      signal,
    });
    if (!response.ok || response.body === null) {
      yield { kind: "failure", failure: failureFromResponse(response) };
      return;
    }
    streamOpened = true;
    for await (const message of readSse(response.body)) {
      const parsed = parseChatEvent(message);
      if (!parsed.ok) {
        yield {
          kind: "failure",
          failure: { kind: "protocol", detail: parsed.detail },
        };
        return;
      }
      yield { kind: "event", event: parsed.event };
    }
  } catch {
    yield { kind: "failure", failure: interruption(signal, streamOpened) };
  }
}

function interruption(signal: AbortSignal, streamOpened: boolean): TurnFailure {
  if (signal.aborted) return { kind: "stopped" };
  return streamOpened ? { kind: "incomplete" } : { kind: "network" };
}

function failureFromResponse(response: Response): TurnFailure {
  if (response.status !== 429) {
    return { kind: "http", status: response.status };
  }
  const retryAfter = Number(response.headers.get("Retry-After"));
  return {
    kind: "rate_limited",
    retryAfterSeconds:
      Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null,
  };
}

export async function sendFeedback(
  feedback: { runId: string; vote: Vote; comment: string | null },
  fetcher: Fetcher = fetch,
): Promise<boolean> {
  return postJson(
    "/api/feedback",
    {
      run_id: feedback.runId,
      score: feedback.vote === "up" ? 1 : 0,
      ...(feedback.comment === null ? {} : { comment: feedback.comment }),
    },
    fetcher,
  );
}

export async function sendEscalation(
  runId: string,
  fetcher: Fetcher = fetch,
): Promise<boolean> {
  return postJson("/api/escalate", { run_id: runId }, fetcher);
}

async function postJson(
  path: string,
  body: unknown,
  fetcher: Fetcher,
): Promise<boolean> {
  try {
    const response = await fetcher(path, {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(body),
    });
    return response.ok;
  } catch {
    return false;
  }
}
