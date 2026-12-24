import { describe, expect, it, vi } from "vitest";

import type { Access, AdminAccess } from "./access";
import type { AdminApi, AdminResult } from "./api";
import { fixture } from "./fixtures";
import {
  caseEffectOf,
  parseReviewForm,
  performKnowledgeSearch,
  performReview,
  performSpotCheck,
} from "./review-action";
import type { ReviewSubmitted } from "./schema";
import { knowledgeSearchSchema, reviewSubmittedSchema, spotCheckSchema } from "./schema";

const ADMIN: AdminAccess = { kind: "admin", login: "weiii576", development: false };
const RUN_ID = "0194f3a0-0000-7000-8000-000000000301";
const WRONG = reviewSubmittedSchema.parse(fixture("review-submitted-wrong"));
const NOT_WRONG = reviewSubmittedSchema.parse(fixture("review-submitted-not-wrong"));
const FOUND = knowledgeSearchSchema.parse(fixture("knowledge-search"));
const REFUSED = [
  [{ kind: "anonymous" }, "signed_out"],
  [{ kind: "forbidden", login: "stranger", githubId: 7 }, "forbidden"],
] as const;

function form(fields: Record<string, string>): FormData {
  const data = new FormData();
  data.set("runId", RUN_ID);
  for (const [name, value] of Object.entries(fields)) data.set(name, value);
  return data;
}

function reviewApi(result: AdminResult<ReviewSubmitted> = { ok: true, data: WRONG }) {
  return { submitReview: vi.fn<AdminApi["submitReview"]>(async () => result) };
}

describe("what the review form may send", () => {
  it("sends only the verdict when the answer is not wrong", () => {
    const filled = form({
      verdict: "not_wrong",
      failure_type: "B",
      correction: "保固 12 個月。",
      expected_doc: "kb/policies/warranty.md",
    });
    expect(parseReviewForm(filled)).toEqual({ ok: true, verdict: { verdict: "not_wrong" } });
  });

  it("needs the verdict first", () => {
    expect(parseReviewForm(form({ failure_type: "A", correction: "可以。" }))).toEqual({
      ok: false,
      errors: { verdict: "missing" },
    });
  });

  it("blocks a wrong answer without a failure type", () => {
    expect(parseReviewForm(form({ verdict: "wrong", correction: "可以。" }))).toEqual({
      ok: false,
      errors: { failure_type: "missing" },
    });
    expect(parseReviewForm(form({ verdict: "wrong", failure_type: "F" }))).toEqual({
      ok: false,
      errors: { failure_type: "missing" },
    });
  });

  it.each(["A", "B"])("blocks type %s without the correction", (type) => {
    expect(parseReviewForm(form({ verdict: "wrong", failure_type: type }))).toEqual({
      ok: false,
      errors: { correction: "missing" },
    });
  });

  it.each(["A", "B"])("treats a correction of only spaces as missing for type %s", (type) => {
    const blank = form({ verdict: "wrong", failure_type: type, correction: " \n\t　" });
    expect(parseReviewForm(blank)).toEqual({ ok: false, errors: { correction: "missing" } });
  });

  it.each(["C", "D", "E"])("lets type %s through without the correction", (type) => {
    const bare = form({ verdict: "wrong", failure_type: type, correction: "  ", expected_doc: "" });
    expect(parseReviewForm(bare)).toEqual({
      ok: true,
      verdict: { verdict: "wrong", failure_type: type },
    });
  });

  it("trims what was typed and leaves out what was not", () => {
    const typed = form({
      verdict: "wrong",
      failure_type: "B",
      correction: "  行動電源保固 12 個月。 ",
      expected_doc: " kb/policies/warranty.md ",
    });
    expect(parseReviewForm(typed)).toEqual({
      ok: true,
      verdict: {
        verdict: "wrong",
        failure_type: "B",
        correction: "行動電源保固 12 個月。",
        expected_doc: "kb/policies/warranty.md",
      },
    });
    const withoutDocument = form({ verdict: "wrong", failure_type: "A", correction: "可以。" });
    expect(parseReviewForm(withoutDocument)).toEqual({
      ok: true,
      verdict: { verdict: "wrong", failure_type: "A", correction: "可以。" },
    });
  });

  it("blocks text longer than the API accepts", () => {
    const long = form({
      verdict: "wrong",
      failure_type: "C",
      correction: "字".repeat(4001),
      expected_doc: "d".repeat(301),
    });
    expect(parseReviewForm(long)).toEqual({
      ok: false,
      errors: { correction: "too_long", expected_doc: "too_long" },
    });
  });
});

describe("submitting a review", () => {
  it("sends the parsed verdict as the signed-in admin and reports where the case went", async () => {
    const api = reviewApi();
    const filled = form({ verdict: "wrong", failure_type: "A", correction: "可以貨到付款。" });

    const state = await performReview(ADMIN, api, filled);

    expect(api.submitReview).toHaveBeenCalledExactlyOnceWith(ADMIN, RUN_ID, {
      verdict: "wrong",
      failure_type: "A",
      correction: "可以貨到付款。",
    });
    expect(state).toEqual({
      status: "done",
      outcome: {
        runId: RUN_ID,
        effect: { kind: "opened", caseState: "confirmed" },
        reviewedBy: "weiii576",
        nextRunId: "0194f3a0-0000-7000-8000-000000000303",
      },
    });
  });

  it("ignores a reviewer sent by the browser", async () => {
    const api = reviewApi({ ok: true, data: NOT_WRONG });
    const forged = form({
      verdict: "not_wrong",
      reviewed_by: "someone-else",
      reviewedBy: "someone-else",
    });

    await performReview(ADMIN, api, forged);

    expect(api.submitReview).toHaveBeenCalledExactlyOnceWith(ADMIN, RUN_ID, {
      verdict: "not_wrong",
    });
  });

  it.each(REFUSED)("does nothing for %j", async (access: Access, failure) => {
    const api = reviewApi();
    const state = await performReview(access, api, form({ verdict: "not_wrong" }));
    expect(state).toEqual({ status: "failed", failure });
    expect(api.submitReview).not.toHaveBeenCalled();
  });

  it("returns the field errors without calling the API", async () => {
    const api = reviewApi();
    const state = await performReview(ADMIN, api, form({ verdict: "wrong", failure_type: "B" }));
    expect(state).toEqual({ status: "invalid", errors: { correction: "missing" } });
    expect(api.submitReview).not.toHaveBeenCalled();
  });

  it("rejects a run id that is not one without calling the API", async () => {
    const api = reviewApi();
    const data = form({ verdict: "not_wrong" });
    data.set("runId", "../answers");
    expect(await performReview(ADMIN, api, data)).toEqual({
      status: "failed",
      failure: "invalid_request",
    });
    expect(api.submitReview).not.toHaveBeenCalled();
  });

  it.each(["unprocessable", "not_found", "unreachable"] as const)(
    "passes on the %s failure from the API",
    async (failure) => {
      const api = reviewApi({ ok: false, failure });
      expect(await performReview(ADMIN, api, form({ verdict: "not_wrong" }))).toEqual({
        status: "failed",
        failure,
      });
    },
  );
});

describe("what a recorded review did to the case", () => {
  it.each([
    ["opened", "confirmed", { kind: "opened", caseState: "confirmed" }],
    ["revised", "confirmed", { kind: "revised", caseState: "confirmed" }],
    ["withdrawn", "returned", { kind: "withdrawn", caseState: "returned" }],
    ["unchanged", "proposed", { kind: "kept", caseState: "proposed" }],
  ] as const)("%s with the case %s", (applied, caseState, effect) => {
    expect(caseEffectOf({ ...WRONG, applied, case_state: caseState })).toEqual(effect);
  });

  it("closes the item when the answer is not wrong and there is no case", () => {
    expect(caseEffectOf(NOT_WRONG)).toEqual({ kind: "closed" });
  });
});

describe("searching the knowledge base for the correction", () => {
  function searchApi() {
    return {
      knowledgeSearch: vi.fn<AdminApi["knowledgeSearch"]>(async () => ({ ok: true, data: FOUND })),
    };
  }

  function query(text: string): FormData {
    const data = new FormData();
    data.set("query", text);
    return data;
  }

  it("searches for what the reviewer typed and returns the closest passages", async () => {
    const api = searchApi();
    const state = await performKnowledgeSearch(ADMIN, api, query("  可以貨到付款 "));
    expect(api.knowledgeSearch).toHaveBeenCalledExactlyOnceWith(ADMIN, "可以貨到付款");
    expect(state).toEqual({ status: "done", query: FOUND.query, passages: FOUND.passages });
  });

  it.each(REFUSED)("does nothing for %j", async (access: Access, failure) => {
    const api = searchApi();
    expect(await performKnowledgeSearch(access, api, query("可以貨到付款"))).toEqual({
      status: "failed",
      failure,
    });
    expect(api.knowledgeSearch).not.toHaveBeenCalled();
  });

  it("does not search for nothing", async () => {
    const api = searchApi();
    expect(await performKnowledgeSearch(ADMIN, api, query("   "))).toEqual({
      status: "failed",
      failure: "invalid_request",
    });
    expect(api.knowledgeSearch).not.toHaveBeenCalled();
  });
});

describe("picking a turn for a spot check", () => {
  function spotCheckApi(name: string) {
    const data = spotCheckSchema.parse(fixture(name));
    return { spotCheck: vi.fn<AdminApi["spotCheck"]>(async () => ({ ok: true, data })) };
  }

  it("returns the turn the API picked", async () => {
    expect(await performSpotCheck(ADMIN, spotCheckApi("spot-check"))).toEqual({
      status: "found",
      runId: "0194f3a0-0000-7000-8000-000000000300",
    });
  });

  it("says so when no turn is eligible", async () => {
    expect(await performSpotCheck(ADMIN, spotCheckApi("spot-check-none"))).toEqual({
      status: "none",
    });
  });

  it.each(REFUSED)("does nothing for %j", async (access: Access, failure) => {
    const api = spotCheckApi("spot-check");
    expect(await performSpotCheck(access, api)).toEqual({ status: "failed", failure });
    expect(api.spotCheck).not.toHaveBeenCalled();
  });
});
