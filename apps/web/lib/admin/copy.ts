import type { AnswerActionFailure } from "./answer-action";
import type { AdminFailure } from "./api";
import type {
  CaseEffect,
  ReviewActionFailure,
  ReviewField,
  ReviewFieldErrors,
} from "./review-action";
import type {
  AnswerStatus,
  CaseState,
  FailureType,
  Judge,
  NextStep,
  ReviewSource,
  TriggerKind,
} from "./schema";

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
  owner_sets_github_token: {
    actor: "owner",
    summary: "等你設定 GITHUB_TOKEN",
    detail:
      "worker 沒有 GITHUB_TOKEN，開不了 PR 或 issue。案例會停在已確認，設定好 token 並執行 make loop 之後才會繼續。",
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
    detail: "用下方的「再審一次」重新判定這一輪對話，案例會依新的審核重開。",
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
  unprocessable: "API 不接受這個請求的內容。",
  unreachable: "連不上 API。確認 make api 正在執行，以及 API_ORIGIN 設定正確。",
  rejected: "API 拒絕了這個請求。網頁與 API 的 ADMIN_SERVICE_TOKEN 不一致。",
  not_found: "找不到這筆資料。",
  conflict: "這筆資料的狀態已經改變，請重新整理。",
  index_sync_failed: "index 同步失敗。",
  would_regress: "這個變更會讓題庫裡的題目退步，沒有套用。",
  check_unavailable: "檢查用的模型呼叫失敗，沒有套用任何變更。請稍後再試。",
  malformed: "API 回傳的格式和網頁預期的不同。兩邊的版本可能不一致。",
  failed: "API 發生錯誤，請稍後再試。",
};

export const ANSWER_ACTION_FAILURE_COPY: Readonly<Record<AnswerActionFailure, string>> = {
  ...LOAD_FAILURE_COPY,
  conflict: "這筆問答的狀態已經被改過，畫面已更新成最新狀態。",
  index_sync_failed:
    "問答的狀態已經改了，但 index 同步失敗。執行 make reindex 讓 index 跟上。",
  not_found: "找不到這筆問答。",
  would_regress:
    "這筆問答沒有被核准，仍然是草稿。把它放進 index 的話，下面這些題庫題目的檢索結果會變差。改寫問法或答案後再核准，或是不採用。",
  check_unavailable:
    "核准前的檢索檢查跑不起來，模型呼叫失敗。這筆問答仍然是草稿，沒有任何變更。請稍後再按一次。",
  signed_out: "登入已失效，請重新登入後再試。",
  forbidden: "這個帳號不在後台的允許名單內。",
  invalid_request: "請求的內容不正確，請重新整理後再試。",
};

export const REVIEW_SOURCE_LABEL: Readonly<Record<ReviewSource, string>> = {
  admin: "後台",
  langsmith: "LangSmith",
  simulator: "模擬器",
};

export const SPOT_CHECK_COPY = {
  label: "抽查",
  action: "抽查一筆",
  why: "評審會放行忠實引用錯誤文件的答案。知識庫寫錯時，只有顧客倒讚或抽查找得到。",
  unavailable: "目前沒有可以抽查的對話。沒被標記、也還沒審過的對話都抽完了。",
  turn: "這一輪沒有被標記，是抽查。對照事實判斷，不要因為評審通過就當成沒問題。",
} as const;

export const FAILURE_TYPE_DEFINITION: Readonly<Record<FailureType, string>> = {
  A: "知識庫沒有這個資訊，要新增一筆問答。",
  B: "有撈到，但文件本身寫錯或過時，要修改原文件。",
  C: "知識庫有這個資訊，但沒有被撈出來，要改切塊、查詢改寫或補問法變體。",
  D: "撈到的內容正確，模型仍然答錯，要改 prompt 或模型。",
  E: "這題本來就該拒答，要改 prompt 或護欄。",
};

export const JUDGEMENT_ORDER: readonly string[] = [
  "答案真的錯或不足嗎？不是就選「沒有答錯」，結束。",
  "這題該回答嗎？不該就是 E。",
  "檢索片段裡有回答所需的資訊嗎？沒有就跳到第 5 步。",
  "片段裡的資訊正確嗎？不正確是 B，正確是 D。",
  "知識庫其他地方有這個資訊嗎？有是 C，沒有是 A。",
];

export const JUDGE_LABEL: Readonly<Record<Judge, string>> = {
  context_sufficiency: "資料足夠",
  groundedness: "有憑有據",
  answer_relevance: "切題",
};

export type TriggerCopy = { summary: string; judge: Judge | null };

export const TRIGGER_COPY: Readonly<Record<TriggerKind, TriggerCopy>> = {
  thumbs_down: { summary: "顧客按了倒讚", judge: null },
  rephrased: { summary: "顧客換個說法又問了一次", judge: null },
  escalated: { summary: "顧客要求轉真人", judge: null },
  abstained: { summary: "客服表示答不出來", judge: null },
  context_insufficient: { summary: "評審「資料足夠」未通過", judge: "context_sufficiency" },
  ungrounded: { summary: "評審「有憑有據」未通過", judge: "groundedness" },
  irrelevant: { summary: "評審「切題」未通過", judge: "answer_relevance" },
};

export const TRIGGERS_NOT_RECORDED = "標記原因沒有紀錄。這一輪是在後台開始記錄原因之前被標記的。";

export const EVIDENCE_NOT_STORED =
  "這一輪發生在後台開始保存工具輸出之前，工具輸出只有 trace 裡看得到。";

export const ANNOTATION_QUEUE_COPY =
  "LangSmith 的標註佇列仍然可以用，是第二個入口：在那裡填的審核會被匯入，同一輪對話以最新的一次審核為準。";

const FIX_UNDERWAY: ReadonlySet<CaseState> = new Set(["proposed", "approved", "indexed"]);
const CHANGE_DIRECTION =
  "要改方向：先關閉 PR 或下架草稿，等案例退回後再審一次。";

export function reviewAgainNotice(caseState: CaseState | null, reviewed: boolean): string | null {
  if (caseState === null) {
    return reviewed ? "這一輪已經審過。再送出一次，會以新的審核為準。" : null;
  }
  const state = CASE_STATE_LABEL[caseState];
  if (caseState === "confirmed") {
    return `這一輪已經有案例（${state}）。判成答錯會更新案例並重新走一次流程，判成沒有答錯會撤回案例。`;
  }
  if (caseState === "returned") {
    return `這一輪的案例${state}。判成答錯會依新的審核重開案例，判成沒有答錯只會留下紀錄。`;
  }
  if (FIX_UNDERWAY.has(caseState)) {
    return `這一輪的案例${state}，修正已經在進行。新的審核只會留下紀錄，案例不會變動。${CHANGE_DIRECTION}`;
  }
  return `這一輪的案例${state}，已經結束。新的審核只會留下紀錄，案例不會變動。`;
}

export type CaseEffectCopy = { summary: string; detail: string };

export function caseEffectCopy(effect: CaseEffect): CaseEffectCopy {
  switch (effect.kind) {
    case "opened":
      return {
        summary: "已開案例",
        detail: `案例現在是${CASE_STATE_LABEL[effect.caseState]}。下一步寫在案例頁。`,
      };
    case "revised":
      return {
        summary: "案例已依這次審核更新",
        detail: `案例回到${CASE_STATE_LABEL[effect.caseState]}，會重新走一次修正流程。`,
      };
    case "withdrawn":
      return {
        summary: "案例已撤回",
        detail: `判定為沒有答錯，案例改為${CASE_STATE_LABEL[effect.caseState]}，不會再起草修正。`,
      };
    case "kept":
      return {
        summary: "審核已記錄，案例沒有變動",
        detail: FIX_UNDERWAY.has(effect.caseState)
          ? `案例維持${CASE_STATE_LABEL[effect.caseState]}，修正已經在進行。${CHANGE_DIRECTION}`
          : `案例維持${CASE_STATE_LABEL[effect.caseState]}。`,
      };
    case "closed":
      return {
        summary: "這一筆已結案",
        detail: "判定為沒有答錯，不會開案例。這筆審核會留作評審的校準資料。",
      };
    case "recorded":
      return {
        summary: "審核已記錄",
        detail: "這一輪目前沒有案例。重新整理後再確認一次。",
      };
  }
}

export const REVIEW_FIELD_ERROR_COPY: {
  readonly [Field in ReviewField]: Readonly<
    Record<NonNullable<ReviewFieldErrors[Field]>, string>
  >;
} = {
  verdict: { missing: "先選答案有沒有錯。" },
  failure_type: { missing: "選一個失敗類型。" },
  correction: {
    missing: "A 類與 B 類要填正確答案，修正會依它起草。",
    too_long: "正確答案最多 4000 個字。",
  },
  expected_doc: { too_long: "文件 ID 最多 300 個字。" },
};

export const REVIEW_ACTION_FAILURE_COPY: Readonly<Record<ReviewActionFailure, string>> = {
  ...LOAD_FAILURE_COPY,
  not_found: "找不到這一輪對話。",
  unprocessable: "API 不接受這次審核的內容。檢查每個欄位後再送出一次。",
  signed_out: "登入已失效，請重新登入後再試。",
  forbidden: "這個帳號不在後台的允許名單內。",
  invalid_request: "請求的內容不正確，請重新整理後再試。",
  interrupted:
    "伺服器沒有接受這個請求，登入可能已經失效。在另一個分頁重新登入後再試一次，這裡填的內容還在。",
};

export const KNOWLEDGE_ASSIST_COPY = {
  action: "查知識庫有沒有這個答案",
  why: "知識庫已經有這個答案就是 C（檢索沒撈到），沒有就是 A。相似度高不代表有答案，要看內容。類型還是由你選。",
  empty: "知識庫沒有找到相近的段落。",
} as const;
