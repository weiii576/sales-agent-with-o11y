import { z } from "zod";

import type { Access } from "./access";
import type { AdminApi, AdminFailure, DisplacedQuestion } from "./api";
import type { IndexSync } from "./schema";

const requestSchema = z.object({
  intent: z.enum(["approve", "retire"]),
  answerId: z.uuid(),
});
export type AnswerIntent = z.infer<typeof requestSchema>["intent"];

export type AnswerActionFailure =
  | AdminFailure
  | "signed_out"
  | "forbidden"
  | "invalid_request";

export type AnswerActionState =
  | { status: "idle" }
  | {
      status: "done";
      intent: AnswerIntent;
      answerId: string;
      approvedBy: string | null;
      index: IndexSync;
    }
  | {
      status: "failed";
      intent: AnswerIntent | null;
      answerId: string | null;
      failure: AnswerActionFailure;
      displaced?: DisplacedQuestion[];
    };

export const IDLE_ANSWER_ACTION: AnswerActionState = { status: "idle" };

export const FAILURE_BY_ACCESS = {
  anonymous: "signed_out",
  forbidden: "forbidden",
} as const;

export async function performAnswerAction(
  access: Access,
  api: Pick<AdminApi, "approveAnswer" | "retireAnswer">,
  formData: FormData,
): Promise<AnswerActionState> {
  const request = requestSchema.safeParse({
    intent: formData.get("intent"),
    answerId: formData.get("answerId"),
  });
  const intent = request.success ? request.data.intent : null;
  const answerId = request.success ? request.data.answerId : null;
  if (access.kind !== "admin") {
    return {
      status: "failed",
      intent,
      answerId,
      failure: FAILURE_BY_ACCESS[access.kind],
    };
  }
  if (!request.success) {
    return { status: "failed", intent, answerId, failure: "invalid_request" };
  }
  const result =
    request.data.intent === "approve"
      ? await api.approveAnswer(access, request.data.answerId)
      : await api.retireAnswer(access, request.data.answerId);
  if (!result.ok) {
    return {
      status: "failed",
      intent,
      answerId,
      failure: result.failure,
      ...(result.displaced ? { displaced: result.displaced } : {}),
    };
  }
  return {
    status: "done",
    intent: request.data.intent,
    answerId: request.data.answerId,
    approvedBy: result.data.answer.approved_by,
    index: result.data.index,
  };
}
