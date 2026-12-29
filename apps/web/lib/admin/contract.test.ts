import { describe, expect, it } from "vitest";
import type { z } from "zod";

import { approvalRefusedSchema } from "./api";
import { fixture, fixtureNames } from "./fixtures";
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

const SCHEMA_OF: Readonly<Record<string, z.ZodType>> = {
  "answer-approval-refused": approvalRefusedSchema,
  "answer-change-approved": answerChangeSchema,
  "answer-change-retired": answerChangeSchema,
  answers: answersSchema,
  "answers-empty": answersSchema,
  "case-approved-answer": caseDetailSchema,
  "case-approved-document": caseDetailSchema,
  "case-confirmed": caseDetailSchema,
  "case-indexed": caseDetailSchema,
  "case-proposed-answer": caseDetailSchema,
  "case-proposed-answer-approved": caseDetailSchema,
  "case-proposed-answer-retired": caseDetailSchema,
  "case-proposed-document": caseDetailSchema,
  "case-returned": caseDetailSchema,
  "case-ticketed": caseDetailSchema,
  "case-verified": caseDetailSchema,
  cases: casesSchema,
  "cases-empty": casesSchema,
  overview: overviewSchema,
  "overview-empty": overviewSchema,
  "knowledge-search": knowledgeSearchSchema,
  "review-submitted-not-wrong": reviewSubmittedSchema,
  "review-submitted-wrong": reviewSubmittedSchema,
  "review-turn-flagged": reviewTurnSchema,
  "review-turn-product": reviewTurnSchema,
  "review-turn-spot-check": reviewTurnSchema,
  "review-turn-without-evidence": reviewTurnSchema,
  reviews: reviewQueueSchema,
  "reviews-empty": reviewQueueSchema,
  "spot-check": spotCheckSchema,
  "spot-check-none": spotCheckSchema,
};

describe("admin JSON recorded from the API", () => {
  it("has a schema for every recorded response", () => {
    expect(fixtureNames()).toEqual(Object.keys(SCHEMA_OF).sort());
  });

  it.each(Object.keys(SCHEMA_OF))(
    "%s holds only fields and values the web schema knows",
    (name) => {
      const recorded = fixture(name);
      expect(SCHEMA_OF[name].parse(recorded)).toEqual(recorded);
    },
  );

  it("drops a field the web does not know instead of failing at runtime", () => {
    const recorded = { ...(fixture("overview") as object), added_later: 1 };
    expect(overviewSchema.parse(recorded)).toEqual(fixture("overview"));
  });

  it.each([
    ["a trigger kind", "reviews", (queue: { pending: { triggers: object[] }[] }) => {
      queue.pending[1].triggers[0] = { kind: "flagged_by_owner", reason: null };
    }],
    ["a review source", "review-submitted-wrong", (submitted: { review: { source: string } }) => {
      submitted.review.source = "import";
    }],
    ["what a review did to its case", "review-submitted-wrong", (submitted: { applied: string }) => {
      submitted.applied = "reopened";
    }],
  ])("rejects %s the web does not know", (_what, name, change) => {
    const recorded = structuredClone(fixture(name));
    (change as (recorded: unknown) => void)(recorded);
    expect(SCHEMA_OF[name].safeParse(recorded).success).toBe(false);
  });

  it("reads a case without a trace link and a case that waits for the GitHub token", () => {
    const recorded = {
      ...(fixture("case-confirmed") as object),
      trace_url: null,
      next_step: "owner_sets_github_token",
    };
    expect(caseDetailSchema.parse(recorded)).toEqual(recorded);
  });

  it("rejects a case state the web does not know", () => {
    const recorded = { ...(fixture("case-verified") as object), state: "archived" };
    expect(caseDetailSchema.safeParse(recorded).success).toBe(false);
  });
});
