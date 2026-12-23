import { describe, expect, it, vi } from "vitest";

import type { Access, AdminAccess } from "./access";
import { performAnswerAction } from "./answer-action";
import type { AdminApi, AdminResult } from "./api";
import { fixture } from "./fixtures";
import type { AnswerChange } from "./schema";
import { answerChangeSchema } from "./schema";

const ADMIN: AdminAccess = { kind: "admin", login: "weiii576", development: false };
const ANSWER_ID = "0194f3a0-0000-7000-8000-000000000101";
const APPROVED = answerChangeSchema.parse(fixture("answer-change-approved"));
const RETIRED = answerChangeSchema.parse(fixture("answer-change-retired"));

function form(intent: string, answerId: string = ANSWER_ID): FormData {
  const data = new FormData();
  data.set("intent", intent);
  data.set("answerId", answerId);
  return data;
}

function apiReturning(result: AdminResult<AnswerChange>) {
  return {
    approveAnswer: vi.fn<AdminApi["approveAnswer"]>(async () => result),
    retireAnswer: vi.fn<AdminApi["retireAnswer"]>(async () => result),
  };
}

describe("approving and retiring an answer", () => {
  it("approves through the API as the signed-in admin and reports the index sync", async () => {
    const api = apiReturning({ ok: true, data: APPROVED });

    const state = await performAnswerAction(ADMIN, api, form("approve"));

    expect(api.approveAnswer).toHaveBeenCalledExactlyOnceWith(ADMIN, ANSWER_ID);
    expect(api.retireAnswer).not.toHaveBeenCalled();
    expect(state).toEqual({
      status: "done",
      intent: "approve",
      answerId: ANSWER_ID,
      approvedBy: "weiii576",
      index: { added: 2, removed: 0, index_version: 1 },
    });
  });

  it("retires through the API and reports what left the index", async () => {
    const api = apiReturning({ ok: true, data: RETIRED });

    const state = await performAnswerAction(ADMIN, api, form("retire"));

    expect(api.retireAnswer).toHaveBeenCalledExactlyOnceWith(ADMIN, ANSWER_ID);
    expect(state).toMatchObject({
      status: "done",
      intent: "retire",
      index: { added: 0, removed: 2, index_version: 2 },
    });
  });

  it("ignores an approver sent by the browser", async () => {
    const api = apiReturning({ ok: true, data: APPROVED });
    const data = form("approve");
    data.set("approved_by", "someone-else");
    data.set("approvedBy", "someone-else");

    await performAnswerAction(ADMIN, api, data);

    expect(api.approveAnswer).toHaveBeenCalledExactlyOnceWith(ADMIN, ANSWER_ID);
  });

  it.each([
    [{ kind: "anonymous" }, "signed_out"],
    [{ kind: "forbidden", login: "stranger", githubId: 7 }, "forbidden"],
  ] as const)("does nothing for %j", async (access: Access, failure) => {
    const api = apiReturning({ ok: true, data: APPROVED });

    const state = await performAnswerAction(access, api, form("approve"));

    expect(state).toEqual({ status: "failed", intent: "approve", answerId: ANSWER_ID, failure });
    expect(api.approveAnswer).not.toHaveBeenCalled();
    expect(api.retireAnswer).not.toHaveBeenCalled();
  });

  it.each([
    ["delete", ANSWER_ID],
    ["approve", "not-a-uuid"],
  ])("rejects intent %s on %s without calling the API", async (intent, answerId) => {
    const api = apiReturning({ ok: true, data: APPROVED });

    const state = await performAnswerAction(ADMIN, api, form(intent, answerId));

    expect(state).toMatchObject({ status: "failed", failure: "invalid_request" });
    expect(api.approveAnswer).not.toHaveBeenCalled();
    expect(api.retireAnswer).not.toHaveBeenCalled();
  });

  it.each(["conflict", "index_sync_failed", "unreachable"] as const)(
    "passes on the %s failure from the API",
    async (failure) => {
      const api = apiReturning({ ok: false, failure });

      expect(await performAnswerAction(ADMIN, api, form("approve"))).toEqual({
        status: "failed",
        intent: "approve",
        answerId: ANSWER_ID,
        failure,
      });
    },
  );
});
