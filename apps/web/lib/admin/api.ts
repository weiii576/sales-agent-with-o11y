import { z } from "zod";

import type { AdminAccess } from "./access";
import type {
  AnswerChange,
  Answers,
  CaseDetail,
  Cases,
  KnowledgeSearch,
  Overview,
  ReviewQueue,
  ReviewSubmitted,
  ReviewTurn,
  ReviewVerdict,
  SpotCheck,
} from "./schema";
import {
  answerChangeSchema,
  answersSchema,
  caseDetailSchema,
  casesSchema,
  knowledgeSearchSchema,
  overviewSchema,
  reviewQueueSchema,
  reviewSubmittedSchema,
  reviewTurnSchema,
  spotCheckSchema,
} from "./schema";

export const ADMIN_API_PREFIX = "/internal/admin";

export type AdminFailure =
  | "not_configured"
  | "unreachable"
  | "rejected"
  | "not_found"
  | "conflict"
  | "unprocessable"
  | "index_sync_failed"
  | "would_regress"
  | "check_unavailable"
  | "malformed"
  | "failed";

export const displacedQuestionSchema = z.object({
  id: z.string(),
  question: z.string(),
  rank_before: z.number().int().positive(),
  rank_after: z.number().int().positive().nullable(),
});
export type DisplacedQuestion = z.infer<typeof displacedQuestionSchema>;

export const approvalRefusedSchema = z.object({
  detail: z.object({
    code: z.literal("answer_would_regress"),
    questions: z.array(displacedQuestionSchema).min(1),
  }),
});

type Failure = { failure: AdminFailure; displaced?: DisplacedQuestion[] };

export type AdminResult<T> = { ok: true; data: T } | ({ ok: false } & Failure);

export type AdminApiConfig = {
  origin: string;
  token: string | undefined;
  fetch: typeof fetch;
};

export type AdminApi = {
  overview(admin: AdminAccess): Promise<AdminResult<Overview>>;
  cases(admin: AdminAccess): Promise<AdminResult<Cases>>;
  caseDetail(admin: AdminAccess, runId: string): Promise<AdminResult<CaseDetail>>;
  answers(admin: AdminAccess): Promise<AdminResult<Answers>>;
  approveAnswer(admin: AdminAccess, answerId: string): Promise<AdminResult<AnswerChange>>;
  retireAnswer(admin: AdminAccess, answerId: string): Promise<AdminResult<AnswerChange>>;
  reviews(admin: AdminAccess): Promise<AdminResult<ReviewQueue>>;
  spotCheck(admin: AdminAccess): Promise<AdminResult<SpotCheck>>;
  reviewTurn(admin: AdminAccess, runId: string): Promise<AdminResult<ReviewTurn>>;
  submitReview(
    admin: AdminAccess,
    runId: string,
    verdict: ReviewVerdict,
  ): Promise<AdminResult<ReviewSubmitted>>;
  knowledgeSearch(admin: AdminAccess, query: string): Promise<AdminResult<KnowledgeSearch>>;
};

const FAILURE_BY_STATUS: Readonly<Record<number, AdminFailure>> = {
  401: "rejected",
  404: "not_found",
  409: "conflict",
  422: "unprocessable",
  503: "not_configured",
};

const errorBodySchema = z.object({ detail: z.string() });

const FAILURE_BY_BAD_GATEWAY_DETAIL: Readonly<Record<string, AdminFailure>> = {
  index_sync_failed: "index_sync_failed",
  approval_check_unavailable: "check_unavailable",
};

async function failureOf(response: Response): Promise<Failure> {
  if (response.status === 502) {
    const body = errorBodySchema.safeParse(await response.json().catch(() => null));
    const known = body.success ? FAILURE_BY_BAD_GATEWAY_DETAIL[body.data.detail] : undefined;
    return { failure: known ?? "failed" };
  }
  if (response.status === 409) {
    const refused = approvalRefusedSchema.safeParse(await response.json().catch(() => null));
    if (refused.success) {
      return { failure: "would_regress", displaced: refused.data.detail.questions };
    }
  }
  return { failure: FAILURE_BY_STATUS[response.status] ?? "failed" };
}

export function createAdminApi(config: AdminApiConfig): AdminApi {
  async function call<T>(
    schema: z.ZodType<T>,
    path: string,
    body?: unknown,
  ): Promise<AdminResult<T>> {
    if (!config.token) return { ok: false, failure: "not_configured" };
    let response: Response;
    try {
      response = await config.fetch(new URL(ADMIN_API_PREFIX + path, config.origin), {
        method: body === undefined ? "GET" : "POST",
        headers: {
          Authorization: `Bearer ${config.token}`,
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
        cache: "no-store",
      });
    } catch {
      return { ok: false, failure: "unreachable" };
    }
    if (!response.ok) return { ok: false, ...(await failureOf(response)) };
    const parsed = schema.safeParse(await response.json().catch(() => null));
    return parsed.success
      ? { ok: true, data: parsed.data }
      : { ok: false, failure: "malformed" };
  }

  return {
    overview: () => call(overviewSchema, "/overview"),
    cases: () => call(casesSchema, "/cases"),
    caseDetail: (_admin, runId) =>
      call(caseDetailSchema, `/cases/${encodeURIComponent(runId)}`),
    answers: () => call(answersSchema, "/answers"),
    approveAnswer: (admin, answerId) =>
      call(answerChangeSchema, `/answers/${encodeURIComponent(answerId)}/approve`, {
        approved_by: admin.login,
      }),
    retireAnswer: (_admin, answerId) =>
      call(answerChangeSchema, `/answers/${encodeURIComponent(answerId)}/retire`, {}),
    reviews: () => call(reviewQueueSchema, "/reviews"),
    spotCheck: () => call(spotCheckSchema, "/reviews/spot-check"),
    reviewTurn: (_admin, runId) =>
      call(reviewTurnSchema, `/reviews/${encodeURIComponent(runId)}`),
    submitReview: (admin, runId, verdict) =>
      call(reviewSubmittedSchema, `/reviews/${encodeURIComponent(runId)}`, {
        reviewed_by: admin.login,
        review: verdict,
      }),
    knowledgeSearch: (_admin, query) =>
      call(knowledgeSearchSchema, "/knowledge-search", { query }),
  };
}
