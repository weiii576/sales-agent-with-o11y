import { z } from "zod";

export const failureTypeSchema = z.enum(["A", "B", "C", "D", "E"]);
export type FailureType = z.infer<typeof failureTypeSchema>;

export const caseStateSchema = z.enum([
  "confirmed",
  "proposed",
  "approved",
  "indexed",
  "verified",
  "returned",
  "ticketed",
]);
export type CaseState = z.infer<typeof caseStateSchema>;

export const nextStepSchema = z.enum([
  "loop_drafts_fix",
  "owner_approves_answer",
  "owner_merges_pull_request",
  "owner_reindexes",
  "loop_confirms_index",
  "loop_returns_case",
  "loop_verifies",
  "reviewer_reviews_again",
]);
export type NextStep = z.infer<typeof nextStepSchema>;

export const answerStatusSchema = z.enum(["draft", "approved", "retired"]);
export type AnswerStatus = z.infer<typeof answerStatusSchema>;

const timestamp = z.iso.datetime({ offset: true });
const count = z.number().int().nonnegative();

export const overviewSchema = z.object({
  index_version: count,
  case_count: count,
  failure_types: z.record(failureTypeSchema, count),
  states: z.record(caseStateSchema, count),
  review_backlog: count,
  oldest_unreviewed_at: timestamp.nullable(),
  verified_count: count,
  median_lead_time_days: z.number().nullable(),
  recurred_count: count,
  recurrence_rate: z.number().nullable(),
  annotation_queues_url: z.string().nullable(),
});
export type Overview = z.infer<typeof overviewSchema>;

const caseSummaryShape = {
  run_id: z.uuid(),
  failure_type: failureTypeSchema,
  state: caseStateSchema,
  state_since: timestamp,
  question: z.string().nullable(),
  next_step: nextStepSchema.nullable(),
  gate_failed: z.boolean(),
  simulated_review: z.boolean(),
};

export const caseSummarySchema = z.object(caseSummaryShape);
export type CaseSummary = z.infer<typeof caseSummarySchema>;

export const casesSchema = z.object({ cases: z.array(caseSummarySchema) });
export type Cases = z.infer<typeof casesSchema>;

export const targetSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("answer"), answer_id: z.uuid() }),
  z.object({
    kind: z.literal("document"),
    doc_id: z.string(),
    old_text: z.string(),
    new_text: z.string(),
    pull_request_url: z.string(),
  }),
  z.object({ kind: z.literal("issue"), issue_url: z.string() }),
]);
export type Target = z.infer<typeof targetSchema>;

export const verificationSchema = z.object({
  passed: z.boolean(),
  retrieval_passed: z.boolean(),
  correctness_passed: z.boolean(),
  correctness_reason: z.string(),
  question: z.string(),
  answer: z.string(),
  expected_doc_id: z.string(),
  retrieved_doc_ids: z.array(z.string()),
  judge_model: z.string(),
  index_version: count,
});
export type Verification = z.infer<typeof verificationSchema>;

export const gateSchema = z.object({
  name: z.string(),
  passed: z.boolean(),
  summary: z.string(),
});
export type Gate = z.infer<typeof gateSchema>;

export const caseDetailSchema = z.object({
  ...caseSummaryShape,
  revision: z.number().int().positive(),
  correction: z.string().nullable(),
  expected_doc: z.string().nullable(),
  trace_url: z.string(),
  cited_doc_ids: z.array(z.string()),
  flagged_at: timestamp.nullable(),
  reviewed_at: timestamp,
  timeline: z.array(z.object({ state: caseStateSchema, at: timestamp })),
  target: targetSchema.nullable(),
  regression_pull_request_url: z.string().nullable(),
  verification: verificationSchema.nullable(),
  gates: z.array(gateSchema),
  returned_reason: z.string().nullable(),
});
export type CaseDetail = z.infer<typeof caseDetailSchema>;

export const answerSchema = z.object({
  id: z.uuid(),
  status: answerStatusSchema,
  question_variants: z.array(z.string()).min(1),
  answer: z.string(),
  possible_duplicates: z.array(
    z.object({ doc_id: z.string(), score: z.number(), excerpt: z.string() }),
  ),
  source_case_run_id: z.uuid().nullable(),
  created_by: z.string(),
  created_at: timestamp,
  approved_by: z.string().nullable(),
  approved_at: timestamp.nullable(),
  updated_at: timestamp,
});
export type Answer = z.infer<typeof answerSchema>;

export const answersSchema = z.object({ answers: z.array(answerSchema) });
export type Answers = z.infer<typeof answersSchema>;

export const indexSyncSchema = z.object({
  added: count,
  removed: count,
  index_version: count,
});
export type IndexSync = z.infer<typeof indexSyncSchema>;

export const answerChangeSchema = z.object({
  answer: answerSchema,
  index: indexSyncSchema,
});
export type AnswerChange = z.infer<typeof answerChangeSchema>;
