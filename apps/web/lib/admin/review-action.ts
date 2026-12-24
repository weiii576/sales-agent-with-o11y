import { z } from "zod";

import type { Access } from "./access";
import type { AnswerActionFailure } from "./answer-action";
import { FAILURE_BY_ACCESS } from "./answer-action";
import type { AdminApi } from "./api";
import type {
  CaseState,
  KnowledgePassage,
  ReviewSubmitted,
  ReviewVerdict,
} from "./schema";
import {
  correctionNeededTypeSchema,
  DOCUMENT_ID_LIMIT,
  failureTypeSchema,
  REVIEW_TEXT_LIMIT,
} from "./schema";

export type ReviewActionFailure = AnswerActionFailure | "interrupted";

export type ReviewFieldErrors = {
  verdict?: "missing";
  failure_type?: "missing";
  correction?: "missing" | "too_long";
  expected_doc?: "too_long";
};
export type ReviewField = keyof ReviewFieldErrors;

export type ParsedReview =
  | { ok: true; verdict: ReviewVerdict }
  | { ok: false; errors: ReviewFieldErrors };

const verdictChoiceSchema = z.enum(["wrong", "not_wrong"]);

function enteredText(value: FormDataEntryValue | null): string | undefined {
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  return trimmed === "" ? undefined : trimmed;
}

export function parseReviewForm(formData: FormData): ParsedReview {
  const choice = verdictChoiceSchema.safeParse(formData.get("verdict"));
  if (!choice.success) return { ok: false, errors: { verdict: "missing" } };
  if (choice.data === "not_wrong") return { ok: true, verdict: { verdict: "not_wrong" } };

  const failureType = failureTypeSchema.safeParse(formData.get("failure_type"));
  const correction = enteredText(formData.get("correction"));
  const expectedDoc = enteredText(formData.get("expected_doc"));
  const errors: ReviewFieldErrors = {};
  if (!failureType.success) errors.failure_type = "missing";
  if (correction !== undefined && correction.length > REVIEW_TEXT_LIMIT) {
    errors.correction = "too_long";
  }
  if (expectedDoc !== undefined && expectedDoc.length > DOCUMENT_ID_LIMIT) {
    errors.expected_doc = "too_long";
  }
  if (!failureType.success) return { ok: false, errors };

  const correctionNeeded = correctionNeededTypeSchema.safeParse(failureType.data);
  if (correctionNeeded.success && correction === undefined) errors.correction = "missing";
  if (Object.keys(errors).length > 0) return { ok: false, errors };

  const optional = expectedDoc === undefined ? {} : { expected_doc: expectedDoc };
  if (correctionNeeded.success && correction !== undefined) {
    return {
      ok: true,
      verdict: {
        verdict: "wrong",
        failure_type: correctionNeeded.data,
        correction,
        ...optional,
      },
    };
  }
  const otherType = failureTypeSchema.exclude(["A", "B"]).parse(failureType.data);
  return {
    ok: true,
    verdict: {
      verdict: "wrong",
      failure_type: otherType,
      ...(correction === undefined ? {} : { correction }),
      ...optional,
    },
  };
}

export type CaseEffect =
  | { kind: "opened" | "revised" | "withdrawn" | "kept"; caseState: CaseState }
  | { kind: "closed" }
  | { kind: "recorded" };

export type ReviewOutcome = {
  runId: string;
  effect: CaseEffect;
  reviewedBy: string | null;
  nextRunId: string | null;
};

export function caseEffectOf(submitted: ReviewSubmitted): CaseEffect {
  if (submitted.case_state === null) {
    return submitted.review.is_wrong ? { kind: "recorded" } : { kind: "closed" };
  }
  return {
    kind: submitted.applied === "unchanged" ? "kept" : submitted.applied,
    caseState: submitted.case_state,
  };
}

export type ReviewActionState =
  | { status: "idle" }
  | { status: "invalid"; errors: ReviewFieldErrors }
  | { status: "failed"; failure: ReviewActionFailure }
  | { status: "done"; outcome: ReviewOutcome };

export const IDLE_REVIEW_ACTION: ReviewActionState = { status: "idle" };
export const INTERRUPTED_ACTION = { status: "failed", failure: "interrupted" } as const;

export async function performReview(
  access: Access,
  api: Pick<AdminApi, "submitReview">,
  formData: FormData,
): Promise<ReviewActionState> {
  if (access.kind !== "admin") {
    return { status: "failed", failure: FAILURE_BY_ACCESS[access.kind] };
  }
  const runId = z.uuid().safeParse(formData.get("runId"));
  if (!runId.success) return { status: "failed", failure: "invalid_request" };
  const parsed = parseReviewForm(formData);
  if (!parsed.ok) return { status: "invalid", errors: parsed.errors };
  const result = await api.submitReview(access, runId.data, parsed.verdict);
  if (!result.ok) return { status: "failed", failure: result.failure };
  return {
    status: "done",
    outcome: {
      runId: runId.data,
      effect: caseEffectOf(result.data),
      reviewedBy: result.data.review.reviewed_by,
      nextRunId: result.data.next_run_id,
    },
  };
}

export type KnowledgeSearchState =
  | { status: "idle" }
  | { status: "failed"; failure: ReviewActionFailure }
  | { status: "done"; query: string; passages: KnowledgePassage[] };

export const IDLE_KNOWLEDGE_SEARCH: KnowledgeSearchState = { status: "idle" };

export async function performKnowledgeSearch(
  access: Access,
  api: Pick<AdminApi, "knowledgeSearch">,
  formData: FormData,
): Promise<KnowledgeSearchState> {
  if (access.kind !== "admin") {
    return { status: "failed", failure: FAILURE_BY_ACCESS[access.kind] };
  }
  const query = enteredText(formData.get("query"));
  if (query === undefined || query.length > REVIEW_TEXT_LIMIT) {
    return { status: "failed", failure: "invalid_request" };
  }
  const result = await api.knowledgeSearch(access, query);
  if (!result.ok) return { status: "failed", failure: result.failure };
  return { status: "done", query: result.data.query, passages: result.data.passages };
}

export type SpotCheckState =
  | { status: "idle" }
  | { status: "found"; runId: string }
  | { status: "none" }
  | { status: "failed"; failure: ReviewActionFailure };

export const IDLE_SPOT_CHECK: SpotCheckState = { status: "idle" };

export async function performSpotCheck(
  access: Access,
  api: Pick<AdminApi, "spotCheck">,
): Promise<SpotCheckState> {
  if (access.kind !== "admin") {
    return { status: "failed", failure: FAILURE_BY_ACCESS[access.kind] };
  }
  const result = await api.spotCheck(access);
  if (!result.ok) return { status: "failed", failure: result.failure };
  return result.data.run_id === null
    ? { status: "none" }
    : { status: "found", runId: result.data.run_id };
}
