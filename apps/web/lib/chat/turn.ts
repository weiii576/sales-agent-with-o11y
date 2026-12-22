import type { ChatEvent, Citation, ToolName } from "./events";

export type Vote = "up" | "down";

export type TurnFailure =
  | { kind: "rate_limited"; retryAfterSeconds: number | null }
  | { kind: "network" }
  | { kind: "http"; status: number }
  | { kind: "server"; message: string }
  | { kind: "protocol"; detail: string }
  | { kind: "incomplete" }
  | { kind: "stopped" }
  | { kind: "interrupted" };

export type Feedback = {
  saved: { vote: Vote; commented: boolean } | null;
  request:
    | { state: "idle" }
    | { state: "saving"; vote: Vote }
    | { state: "failed"; vote: Vote };
};

export type Escalation = "idle" | "sending" | "sent" | "failed";

type TurnBase = { id: string; question: string };

export type SendingTurn = TurnBase & { phase: "sending" };
export type StreamingTurn = TurnBase & {
  phase: "streaming";
  runId: string;
  text: string;
};
export type ToolTurn = TurnBase & {
  phase: "tool";
  runId: string;
  tool: ToolName;
};
export type DoneTurn = TurnBase & {
  phase: "done";
  runId: string;
  answer: string;
  citations: Citation[];
  abstained: boolean;
  feedback: Feedback;
  escalation: Escalation;
};
export type FailedTurn = TurnBase & {
  phase: "failed";
  runId: string | null;
  failure: TurnFailure;
};

export type InFlightTurn = SendingTurn | StreamingTurn | ToolTurn;
export type SettledTurn = DoneTurn | FailedTurn;
export type Turn = InFlightTurn | SettledTurn;

export function newTurn(id: string, question: string): SendingTurn {
  return { phase: "sending", id, question };
}

export function isInFlight(turn: Turn): turn is InFlightTurn {
  return turn.phase !== "done" && turn.phase !== "failed";
}

export function failTurn(turn: Turn, failure: TurnFailure): Turn {
  if (!isInFlight(turn)) return turn;
  return {
    phase: "failed",
    id: turn.id,
    question: turn.question,
    runId: turn.phase === "sending" ? null : turn.runId,
    failure,
  };
}

export function endStream(turn: Turn): Turn {
  return failTurn(turn, { kind: "incomplete" });
}

export function applyChatEvent(turn: Turn, event: ChatEvent): Turn {
  if (!isInFlight(turn)) return turn;
  if (event.event === "error") {
    return failTurn(turn, { kind: "server", message: event.message });
  }
  if (turn.phase === "sending") {
    if (event.event !== "started") return outOfOrder(turn, event);
    return {
      phase: "streaming",
      id: turn.id,
      question: turn.question,
      runId: event.run_id,
      text: "",
    };
  }
  const base = { id: turn.id, question: turn.question, runId: turn.runId };
  switch (event.event) {
    case "started":
      return outOfOrder(turn, event);
    case "token":
      return {
        ...base,
        phase: "streaming",
        text: (turn.phase === "streaming" ? turn.text : "") + event.text,
      };
    case "tool":
      return { ...base, phase: "tool", tool: event.name };
    case "final":
      return {
        ...base,
        phase: "done",
        answer: event.answer,
        citations: event.citations,
        abstained: event.abstained,
        feedback: { saved: null, request: { state: "idle" } },
        escalation: "idle",
      };
  }
}

function outOfOrder(turn: InFlightTurn, event: ChatEvent): Turn {
  return failTurn(turn, {
    kind: "protocol",
    detail: `在 ${turn.phase} 階段收到 ${event.event} 事件`,
  });
}
