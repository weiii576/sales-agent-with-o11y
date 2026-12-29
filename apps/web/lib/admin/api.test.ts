import { describe, expect, it, vi } from "vitest";

import type { AdminAccess } from "./access";
import { createAdminApi } from "./api";
import { fixture } from "./fixtures";

const ADMIN: AdminAccess = { kind: "admin", login: "weiii576", development: false };
const ANSWER_ID = "0194f3a0-0000-7000-8000-000000000101";
const RUN_ID = "0194f3a0-0000-7000-8000-000000000301";

function respondingWith(status: number, body: unknown) {
  return vi.fn<typeof fetch>(async () => Response.json(body, { status }));
}

function apiWith(fetcher: typeof fetch, token: string | undefined = "service-token") {
  return createAdminApi({ origin: "http://api.internal:8000", token, fetch: fetcher });
}

describe("admin API client", () => {
  it("calls the internal prefix with the service credential and parses the answer", async () => {
    const fetcher = respondingWith(200, fixture("overview"));
    const result = await apiWith(fetcher).overview(ADMIN);

    expect(result).toEqual({ ok: true, data: fixture("overview") });
    const [url, init] = fetcher.mock.calls[0];
    expect(String(url)).toBe("http://api.internal:8000/internal/admin/overview");
    expect(init?.method).toBe("GET");
    expect(new Headers(init?.headers).get("authorization")).toBe("Bearer service-token");
  });

  it("approves as the signed-in login", async () => {
    const fetcher = respondingWith(200, fixture("answer-change-approved"));
    const result = await apiWith(fetcher).approveAnswer(ADMIN, ANSWER_ID);

    expect(result.ok).toBe(true);
    const [url, init] = fetcher.mock.calls[0];
    expect(String(url)).toBe(
      `http://api.internal:8000/internal/admin/answers/${ANSWER_ID}/approve`,
    );
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ approved_by: "weiii576" });
  });

  it("does not call the API at all when the web server has no service credential", async () => {
    const fetcher = respondingWith(200, fixture("overview"));

    expect(await apiWith(fetcher, "").overview(ADMIN)).toEqual({
      ok: false,
      failure: "not_configured",
    });
    expect(fetcher).not.toHaveBeenCalled();
  });

  it.each([
    [401, { detail: "the admin API needs the service credential" }, "rejected"],
    [404, { detail: "there is no such case" }, "not_found"],
    [409, { detail: "answer is approved" }, "conflict"],
    [503, { detail: "the admin API is off" }, "not_configured"],
    [502, { detail: "index_sync_failed" }, "index_sync_failed"],
    [502, { detail: "approval_check_unavailable" }, "check_unavailable"],
    [502, { detail: "bad gateway" }, "failed"],
    [500, { detail: "boom" }, "failed"],
  ] as const)("reports HTTP %i %j as %s", async (status, body, failure) => {
    const result = await apiWith(respondingWith(status, body)).retireAnswer(ADMIN, ANSWER_ID);
    expect(result).toEqual({ ok: false, failure });
  });

  it("reports an approval refused by the retrieval check with the questions it would hurt", async () => {
    const fetcher = respondingWith(409, fixture("answer-approval-refused"));
    const result = await apiWith(fetcher).approveAnswer(ADMIN, ANSWER_ID);

    expect(result).toEqual({
      ok: false,
      failure: "would_regress",
      displaced: [{ id: "G20", question: "買多少錢可以免運？", rank_before: 1, rank_after: 2 }],
    });
  });

  it("reports an API it cannot reach", async () => {
    const fetcher = vi.fn<typeof fetch>(async () => {
      throw new TypeError("fetch failed");
    });
    expect(await apiWith(fetcher).cases(ADMIN)).toEqual({ ok: false, failure: "unreachable" });
  });

  it("reports a response in a shape it does not know", async () => {
    const result = await apiWith(respondingWith(200, { cases: [{ state: "archived" }] })).cases(
      ADMIN,
    );
    expect(result).toEqual({ ok: false, failure: "malformed" });
  });

  it("tolerates a field added on the API side", async () => {
    const body = { ...(fixture("cases") as object), added_later: true };
    const result = await apiWith(respondingWith(200, body)).cases(ADMIN);
    expect(result).toEqual({ ok: true, data: fixture("cases") });
  });

  it("submits a review as the signed-in login", async () => {
    const fetcher = respondingWith(200, fixture("review-submitted-wrong"));
    const verdict = { verdict: "wrong", failure_type: "A", correction: "可以。" } as const;
    const result = await apiWith(fetcher).submitReview(ADMIN, RUN_ID, verdict);

    expect(result).toEqual({ ok: true, data: fixture("review-submitted-wrong") });
    const [url, init] = fetcher.mock.calls[0];
    expect(String(url)).toBe(`http://api.internal:8000/internal/admin/reviews/${RUN_ID}`);
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ reviewed_by: "weiii576", review: verdict });
  });

  it("reports a review the API does not accept", async () => {
    const fetcher = respondingWith(422, { detail: [{ msg: "a type A review needs the correction" }] });
    const result = await apiWith(fetcher).submitReview(ADMIN, RUN_ID, { verdict: "not_wrong" });
    expect(result).toEqual({ ok: false, failure: "unprocessable" });
  });

  it.each([
    ["reviews", "/reviews", "reviews"],
    ["spotCheck", "/reviews/spot-check", "spot-check"],
  ] as const)("reads %s from %s", async (method, path, name) => {
    const fetcher = respondingWith(200, fixture(name));
    expect(await apiWith(fetcher)[method](ADMIN)).toEqual({ ok: true, data: fixture(name) });
    const [url, init] = fetcher.mock.calls[0];
    expect(String(url)).toBe(`http://api.internal:8000/internal/admin${path}`);
    expect(init?.method).toBe("GET");
  });

  it("reads one turn under review", async () => {
    const fetcher = respondingWith(200, fixture("review-turn-flagged"));
    const result = await apiWith(fetcher).reviewTurn(ADMIN, RUN_ID);
    expect(result).toEqual({ ok: true, data: fixture("review-turn-flagged") });
    expect(String(fetcher.mock.calls[0][0])).toBe(
      `http://api.internal:8000/internal/admin/reviews/${RUN_ID}`,
    );
    expect(fetcher.mock.calls[0][1]?.method).toBe("GET");
  });

  it("searches the knowledge base with the query alone", async () => {
    const fetcher = respondingWith(200, fixture("knowledge-search"));
    const result = await apiWith(fetcher).knowledgeSearch(ADMIN, "可以貨到付款");
    expect(result).toEqual({ ok: true, data: fixture("knowledge-search") });
    const [url, init] = fetcher.mock.calls[0];
    expect(String(url)).toBe("http://api.internal:8000/internal/admin/knowledge-search");
    expect(JSON.parse(String(init?.body))).toEqual({ query: "可以貨到付款" });
  });
});
