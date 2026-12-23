import { describe, expect, it } from "vitest";
import type { z } from "zod";

import { fixture, fixtureNames } from "./fixtures";
import {
  answerChangeSchema,
  answersSchema,
  caseDetailSchema,
  casesSchema,
  overviewSchema,
} from "./schema";

const SCHEMA_OF: Readonly<Record<string, z.ZodType>> = {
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

  it("rejects a case state the web does not know", () => {
    const recorded = { ...(fixture("case-verified") as object), state: "archived" };
    expect(caseDetailSchema.safeParse(recorded).success).toBe(false);
  });
});
