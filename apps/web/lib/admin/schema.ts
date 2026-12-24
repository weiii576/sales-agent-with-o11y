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
  "owner_sets_github_token",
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

export const reviewSourceSchema = z.enum(["admin", "langsmith", "simulator"]);
export type ReviewSource = z.infer<typeof reviewSourceSchema>;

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
  review_source: reviewSourceSchema,
  reviewed_by: z.string().nullable(),
  spot_check: z.boolean(),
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
  trace_url: z.string().nullable(),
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

export const triggerKindSchema = z.enum([
  "thumbs_down",
  "rephrased",
  "escalated",
  "abstained",
  "context_insufficient",
  "ungrounded",
  "irrelevant",
]);
export type TriggerKind = z.infer<typeof triggerKindSchema>;

export const triggerSchema = z.object({
  kind: triggerKindSchema,
  reason: z.string().nullable(),
});
export type Trigger = z.infer<typeof triggerSchema>;

export const pendingReviewSchema = z.object({
  run_id: z.uuid(),
  flagged_at: timestamp,
  message: z.string().nullable(),
  answer: z.string().nullable(),
  triggers: z.array(triggerSchema),
});
export type PendingReview = z.infer<typeof pendingReviewSchema>;

export const reviewQueueSchema = z.object({
  pending: z.array(pendingReviewSchema),
  spot_check_available: z.boolean(),
});
export type ReviewQueue = z.infer<typeof reviewQueueSchema>;

export const spotCheckSchema = z.object({ run_id: z.uuid().nullable() });
export type SpotCheck = z.infer<typeof spotCheckSchema>;

export const toolOutputSchema = z.object({
  tool: z.string(),
  arguments: z.string(),
  content: z.string(),
});
export type ToolOutput = z.infer<typeof toolOutputSchema>;

export const passageRefSchema = z.object({
  marker: z.string(),
  doc_id: z.string(),
  chunk_id: z.string(),
  title: z.string(),
  score: z.number(),
  cited: z.boolean(),
});
export type PassageRef = z.infer<typeof passageRefSchema>;

export const judgeSchema = z.enum(["context_sufficiency", "groundedness", "answer_relevance"]);
export type Judge = z.infer<typeof judgeSchema>;

export const judgeOpinionSchema = z.object({
  judge: judgeSchema,
  passed: z.boolean(),
  reason: z.string(),
  judge_model: z.string(),
});
export type JudgeOpinion = z.infer<typeof judgeOpinionSchema>;

export const recordedReviewSchema = z.object({
  source: reviewSourceSchema,
  reviewed_by: z.string().nullable(),
  reviewed_at: timestamp,
  simulated: z.boolean(),
  spot_check: z.boolean(),
  is_wrong: z.boolean(),
  failure_type: failureTypeSchema.nullable(),
  correction: z.string().nullable(),
  expected_doc: z.string().nullable(),
});
export type RecordedReview = z.infer<typeof recordedReviewSchema>;

export const reviewTurnSchema = z.object({
  run_id: z.uuid(),
  asked_at: timestamp,
  flagged_at: timestamp.nullable(),
  waits_for_review: z.boolean(),
  message: z.string(),
  earlier_messages: z.array(z.string()),
  answer: z.string().nullable(),
  abstained: z.boolean().nullable(),
  cited_doc_ids: z.array(z.string()),
  retrieved_doc_ids: z.array(z.string()),
  evidence_stored: z.boolean(),
  tool_outputs: z.array(toolOutputSchema),
  earlier_tool_outputs: z.array(toolOutputSchema),
  passages: z.array(passageRefSchema),
  opinions: z.array(judgeOpinionSchema),
  triggers: z.array(triggerSchema),
  trace_url: z.string().nullable(),
  reviews: z.array(recordedReviewSchema),
  case_state: caseStateSchema.nullable(),
});
export type ReviewTurn = z.infer<typeof reviewTurnSchema>;

export const appliedSchema = z.enum(["opened", "revised", "withdrawn", "unchanged"]);
export type Applied = z.infer<typeof appliedSchema>;

export const reviewSubmittedSchema = z.object({
  review: recordedReviewSchema,
  applied: appliedSchema,
  case_state: caseStateSchema.nullable(),
  next_run_id: z.uuid().nullable(),
});
export type ReviewSubmitted = z.infer<typeof reviewSubmittedSchema>;

export const knowledgePassageSchema = z.object({
  doc_id: z.string(),
  chunk_id: z.string(),
  source_type: z.enum(["doc", "qa"]),
  score: z.number(),
  content: z.string(),
});
export type KnowledgePassage = z.infer<typeof knowledgePassageSchema>;

export const knowledgeSearchSchema = z.object({
  query: z.string(),
  passages: z.array(knowledgePassageSchema),
});
export type KnowledgeSearch = z.infer<typeof knowledgeSearchSchema>;

export const correctionNeededTypeSchema = failureTypeSchema.extract(["A", "B"]);
export type CorrectionNeededType = z.infer<typeof correctionNeededTypeSchema>;

export const REVIEW_TEXT_LIMIT = 4000;
export const DOCUMENT_ID_LIMIT = 300;

export type ReviewVerdict =
  | { verdict: "not_wrong" }
  | {
      verdict: "wrong";
      failure_type: CorrectionNeededType;
      correction: string;
      expected_doc?: string;
    }
  | {
      verdict: "wrong";
      failure_type: Exclude<FailureType, CorrectionNeededType>;
      correction?: string;
      expected_doc?: string;
    };
