import type { AnswerActionFailure } from "./answer-action";
import type { AdminFailure } from "./api";
import type { AnswerStatus, CaseState, FailureType, NextStep } from "./schema";

export const FAILURE_TYPE_LABEL: Readonly<Record<FailureType, string>> = {
  A: "知識缺口",
  B: "內容錯誤",
  C: "檢索失誤",
  D: "生成錯誤",
  E: "超出範圍",
};

export const SIMULATED_REVIEW_COPY = {
  label: "模擬審核",
  detail:
    "這個案例的審核結果是模擬器依埋錯清單的標準答案寫的，沒有人審過那一輪對話。合併 PR 與核准問答仍然由你決定。",
} as const;

export const CASE_STATE_LABEL: Readonly<Record<CaseState, string>> = {
  confirmed: "已確認",
  proposed: "已提案",
  approved: "已核准",
  indexed: "已進 index",
  verified: "已驗證",
  returned: "已退回",
  ticketed: "已開 issue",
};

export const ANSWER_STATUS_LABEL: Readonly<Record<AnswerStatus, string>> = {
  draft: "草稿",
  approved: "已核准",
  retired: "已下架",
};

export type Actor = "owner" | "loop" | "reviewer";

export type NextStepCopy = { actor: Actor; summary: string; detail: string };

export const NEXT_STEP_COPY: Readonly<Record<NextStep, NextStepCopy>> = {
  loop_drafts_fix: {
    actor: "loop",
    summary: "等 make loop 起草修正",
    detail: "下一次 make loop 會依失敗類型起草問答、開 PR 或開 issue。",
  },
  owner_approves_answer: {
    actor: "owner",
    summary: "等你核准問答",
    detail: "到「問答」頁看草稿，核准後這筆問答會寫進 index。",
  },
  owner_merges_pull_request: {
    actor: "owner",
    summary: "等你合併 PR",
    detail: "在 GitHub 檢查修正內容並合併。機器人不會自己合併。",
  },
  owner_reindexes: {
    actor: "owner",
    summary: "等 make reindex",
    detail: "PR 已合併。先 git pull，執行 make reindex，再執行 make loop。",
  },
  loop_confirms_index: {
    actor: "loop",
    summary: "等 make loop 確認 index",
    detail: "問答已核准。下一次 make loop 確認它在 index 裡，接著驗證。",
  },
  loop_returns_case: {
    actor: "loop",
    summary: "等 make loop 退回案例",
    detail: "問答草稿沒有被採用。下一次 make loop 會把案例退回審核者。",
  },
  loop_verifies: {
    actor: "loop",
    summary: "等 make loop 驗證",
    detail: "修正已進 index。下一次 make loop 會重問一次並判斷答案。",
  },
  reviewer_reviews_again: {
    actor: "reviewer",
    summary: "等審核者重新審核",
    detail: "在 LangSmith 的標註佇列重新填寫這個 trace，下一次 make loop 會重開案例。",
  },
};

export const ACTOR_LABEL: Readonly<Record<Actor, string>> = {
  owner: "你",
  loop: "make loop",
  reviewer: "審核者",
};

export const FINISHED_COPY: Readonly<Record<"verified" | "ticketed", string>> = {
  verified: "已完成，不需要動作",
  ticketed: "已開 issue，知識庫不需要修改",
};

export const GATE_FAILED_COPY = {
  summary: "回歸閘門未通過",
  detail:
    "這個修正上線後，整體評估比基準線退步了。先看下方的回歸閘門是哪一項沒過，再決定要調整還是下架這次的修正。",
} as const;

export type Standing = {
  tone: "attention" | "failed" | "quiet";
  summary: string;
};

type Progress = {
  state: CaseState;
  next_step: NextStep | null;
  gate_failed: boolean;
};

export function standingOf(progress: Progress): Standing {
  if (progress.gate_failed) return { tone: "failed", summary: GATE_FAILED_COPY.summary };
  if (progress.next_step !== null) {
    const copy = NEXT_STEP_COPY[progress.next_step];
    return { tone: copy.actor === "owner" ? "attention" : "quiet", summary: copy.summary };
  }
  return {
    tone: "quiet",
    summary:
      progress.state === "verified" || progress.state === "ticketed"
        ? FINISHED_COPY[progress.state]
        : "沒有下一步",
  };
}

export function needsOwner(progress: Progress): boolean {
  return standingOf(progress).tone !== "quiet";
}

export const LOAD_FAILURE_COPY: Readonly<Record<AdminFailure, string>> = {
  not_configured:
    "後台 API 沒有啟用。API 與網頁兩邊都要設定同一個 ADMIN_SERVICE_TOKEN。",
  unreachable: "連不上 API。確認 make api 正在執行，以及 API_ORIGIN 設定正確。",
  rejected: "API 拒絕了這個請求。網頁與 API 的 ADMIN_SERVICE_TOKEN 不一致。",
  not_found: "找不到這筆資料。",
  conflict: "這筆資料的狀態已經改變，請重新整理。",
  index_sync_failed: "index 同步失敗。",
  malformed: "API 回傳的格式和網頁預期的不同。兩邊的版本可能不一致。",
  failed: "API 發生錯誤，請稍後再試。",
};

export const ANSWER_ACTION_FAILURE_COPY: Readonly<Record<AnswerActionFailure, string>> = {
  ...LOAD_FAILURE_COPY,
  conflict: "這筆問答的狀態已經被改過，畫面已更新成最新狀態。",
  index_sync_failed:
    "問答的狀態已經改了，但 index 同步失敗。執行 make reindex 讓 index 跟上。",
  not_found: "找不到這筆問答。",
  signed_out: "登入已失效，請重新登入後再試。",
  forbidden: "這個帳號不在後台的允許名單內。",
  invalid_request: "請求的內容不正確，請重新整理後再試。",
};
