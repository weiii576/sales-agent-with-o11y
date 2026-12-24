"use client";

import Link from "next/link";
import type { FormEvent, ReactNode } from "react";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  caseEffectCopy,
  FAILURE_TYPE_DEFINITION,
  FAILURE_TYPE_LABEL,
  JUDGEMENT_ORDER,
  KNOWLEDGE_ASSIST_COPY,
  REVIEW_ACTION_FAILURE_COPY,
  REVIEW_FIELD_ERROR_COPY,
  reviewAgainNotice,
} from "@/lib/admin/copy";
import type {
  KnowledgeSearchState,
  ReviewActionState,
  ReviewFieldErrors,
  ReviewOutcome,
} from "@/lib/admin/review-action";
import {
  IDLE_KNOWLEDGE_SEARCH,
  IDLE_REVIEW_ACTION,
  INTERRUPTED_ACTION,
  parseReviewForm,
} from "@/lib/admin/review-action";
import type { CaseState, FailureType, KnowledgePassage } from "@/lib/admin/schema";
import { correctionNeededTypeSchema, failureTypeSchema } from "@/lib/admin/schema";

import { FOCUS_RING } from "./parts";
import { useAdminAction } from "./use-admin-action";

export type ReviewAction = (
  state: ReviewActionState,
  formData: FormData,
) => Promise<ReviewActionState>;

export type KnowledgeSearchAction = (
  state: KnowledgeSearchState,
  formData: FormData,
) => Promise<KnowledgeSearchState>;

type Verdict = "wrong" | "not_wrong";

const VERDICT_LABEL: Readonly<Record<Verdict, string>> = {
  wrong: "答錯或不足",
  not_wrong: "沒有答錯",
};

const CHOICE =
  "flex cursor-pointer items-start gap-2 rounded-md border px-3 py-2 text-sm has-checked:border-foreground/60 has-checked:bg-secondary has-focus-visible:ring-[3px] has-focus-visible:ring-ring/60";

const TEXT_FIELD =
  "w-full rounded-md border border-input bg-background px-3 py-2 text-sm leading-6 outline-none placeholder:text-muted-foreground focus-visible:ring-[3px] focus-visible:ring-ring/60 aria-invalid:border-destructive";

const INTERNAL_LINK = `underline underline-offset-4 ${FOCUS_RING}`;

function FieldError({ id, children }: { id: string; children: ReactNode }) {
  return (
    <p id={id} role="alert" className="mt-1 text-sm text-destructive">
      {children}
    </p>
  );
}

function Outcome({ outcome }: { outcome: ReviewOutcome }) {
  const copy = caseEffectCopy(outcome.effect);
  return (
    <section
      role="status"
      aria-label="審核結果"
      className="space-y-3 rounded-lg border border-foreground/40 bg-card p-4 sm:p-5"
    >
      <div>
        <p className="text-base font-semibold">{copy.summary}</p>
        <p className="mt-1 text-sm leading-6 text-muted-foreground">{copy.detail}</p>
      </div>
      {outcome.reviewedBy ? (
        <p className="text-xs text-muted-foreground">
          審核人記為 <span className="font-mono">{outcome.reviewedBy}</span>
        </p>
      ) : null}
      <ul className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
        {"caseState" in outcome.effect ? (
          <li>
            <Link href={`/admin/cases/${outcome.runId}`} className={INTERNAL_LINK}>
              看這個案例
            </Link>
          </li>
        ) : null}
        <li>
          {outcome.nextRunId ? (
            <Link href={`/admin/reviews/${outcome.nextRunId}`} className={INTERNAL_LINK}>
              審下一筆
            </Link>
          ) : (
            <Link href="/admin/reviews" className={INTERNAL_LINK}>
              沒有待審核的了，回清單
            </Link>
          )}
        </li>
      </ul>
    </section>
  );
}

const CLOSEST_SHOWN = 3;

function FoundPassages({ passages }: { passages: KnowledgePassage[] }) {
  return (
    <ul className="divide-y rounded-md border">
      {passages.map((passage) => (
        <li key={passage.chunk_id}>
          <details>
            <summary
              className={`flex cursor-pointer flex-wrap items-baseline gap-x-3 gap-y-0.5 px-3 py-2 text-xs ${FOCUS_RING}`}
            >
              <span className="tabular-nums">相似度 {passage.score.toFixed(2)}</span>
              <span className="min-w-0 font-mono break-all">{passage.doc_id}</span>
              <span className="text-muted-foreground">
                {passage.source_type === "qa" ? "問答" : "文件"}
              </span>
              <span className="line-clamp-1 basis-full text-muted-foreground">
                {passage.content}
              </span>
            </summary>
            <p className="border-t px-3 py-2 text-sm leading-6 break-words whitespace-pre-wrap">
              {passage.content}
            </p>
          </details>
        </li>
      ))}
    </ul>
  );
}

function KnowledgeAssist({
  correction,
  action,
}: {
  correction: string;
  action: KnowledgeSearchAction;
}) {
  const [state, search, pending] = useAdminAction(
    action,
    IDLE_KNOWLEDGE_SEARCH,
    INTERRUPTED_ACTION,
  );
  function searchForCorrection() {
    const formData = new FormData();
    formData.set("query", correction);
    search(formData);
  }
  return (
    <div className="mt-2 space-y-2">
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={pending || correction.trim() === ""}
        onClick={searchForCorrection}
      >
        {pending ? "查詢中…" : KNOWLEDGE_ASSIST_COPY.action}
      </Button>
      <p className="text-xs leading-5 text-muted-foreground">{KNOWLEDGE_ASSIST_COPY.why}</p>
      {state.status === "failed" ? (
        <p role="alert" className="text-sm text-destructive">
          {REVIEW_ACTION_FAILURE_COPY[state.failure]}
        </p>
      ) : null}
      {state.status === "done" ? (
        <div role="status" aria-label="知識庫裡最接近的段落">
          {state.passages.length === 0 ? (
            <p className="text-sm text-muted-foreground">{KNOWLEDGE_ASSIST_COPY.empty}</p>
          ) : (
            <>
              <FoundPassages passages={state.passages.slice(0, CLOSEST_SHOWN)} />
              {state.passages.length > CLOSEST_SHOWN ? (
                <details className="mt-2">
                  <summary className={`cursor-pointer text-xs text-muted-foreground ${FOCUS_RING}`}>
                    其餘 {state.passages.length - CLOSEST_SHOWN} 段，相似度較低
                  </summary>
                  <div className="mt-2">
                    <FoundPassages passages={state.passages.slice(CLOSEST_SHOWN)} />
                  </div>
                </details>
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}

export function ReviewForm({
  runId,
  retrievedDocIds,
  caseState,
  reviewed,
  signedInAs,
  submit,
  search,
}: {
  runId: string;
  retrievedDocIds: string[];
  caseState: CaseState | null;
  reviewed: boolean;
  signedInAs: string;
  submit: ReviewAction;
  search: KnowledgeSearchAction;
}) {
  const id = useId();
  const [state, send, pending] = useAdminAction(submit, IDLE_REVIEW_ACTION, INTERRUPTED_ACTION);
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const [failureType, setFailureType] = useState<FailureType | null>(null);
  const [correction, setCorrection] = useState("");
  const [expectedDoc, setExpectedDoc] = useState("");
  const [checked, setChecked] = useState<ReviewFieldErrors | null>(null);

  if (state.status === "done") return <Outcome outcome={state.outcome} />;

  const errors: ReviewFieldErrors =
    checked ?? (state.status === "invalid" ? state.errors : {});
  const correctionNeeded = correctionNeededTypeSchema.safeParse(failureType).success;
  const notice = reviewAgainNotice(caseState, reviewed);

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formData = new FormData(event.currentTarget);
    const parsed = parseReviewForm(formData);
    if (!parsed.ok) {
      setChecked(parsed.errors);
      return;
    }
    setChecked(null);
    send(formData);
  }

  return (
    <form
      onSubmit={onSubmit}
      noValidate
      aria-label="審核"
      className="space-y-4 rounded-lg border bg-card p-4 sm:p-5"
    >
      <input type="hidden" name="runId" value={runId} />
      <h2 className="text-sm font-medium">你的判定</h2>
      {notice ? (
        <p className="rounded-md border border-attention/50 px-3 py-2 text-sm leading-6">
          {notice}
        </p>
      ) : null}

      <fieldset aria-describedby={errors.verdict ? `${id}-verdict-error` : undefined}>
        <legend className="text-xs text-muted-foreground">答案真的錯或不足嗎？</legend>
        <div className="mt-1 grid grid-cols-2 gap-2">
          {(["wrong", "not_wrong"] as const).map((choice) => (
            <label key={choice} className={CHOICE}>
              <input
                type="radio"
                name="verdict"
                value={choice}
                checked={verdict === choice}
                onChange={() => {
                  setVerdict(choice);
                  setChecked({});
                }}
                className="mt-1"
              />
              <span className="font-medium">{VERDICT_LABEL[choice]}</span>
            </label>
          ))}
        </div>
        {errors.verdict ? (
          <FieldError id={`${id}-verdict-error`}>
            {REVIEW_FIELD_ERROR_COPY.verdict[errors.verdict]}
          </FieldError>
        ) : null}
      </fieldset>

      {verdict === "not_wrong" ? (
        <p className="text-sm leading-6 text-muted-foreground">
          不用填其他欄位。這一筆會留作評審的校準資料。
        </p>
      ) : null}

      {verdict === "wrong" ? (
        <>
          <fieldset aria-describedby={errors.failure_type ? `${id}-type-error` : undefined}>
            <legend className="text-xs text-muted-foreground">失敗類型</legend>
            <div className="mt-1 space-y-2">
              {failureTypeSchema.options.map((type) => (
                <label key={type} className={CHOICE}>
                  <input
                    type="radio"
                    name="failure_type"
                    value={type}
                    checked={failureType === type}
                    onChange={() => {
                      setFailureType(type);
                      setChecked({});
                    }}
                    className="mt-1"
                  />
                  <span className="min-w-0">
                    <span className="font-medium">
                      {type} {FAILURE_TYPE_LABEL[type]}
                    </span>
                    <span className="block text-xs leading-5 text-muted-foreground">
                      {FAILURE_TYPE_DEFINITION[type]}
                    </span>
                  </span>
                </label>
              ))}
            </div>
            {errors.failure_type ? (
              <FieldError id={`${id}-type-error`}>
                {REVIEW_FIELD_ERROR_COPY.failure_type[errors.failure_type]}
              </FieldError>
            ) : null}
            <details className="mt-2 text-sm">
              <summary className={`cursor-pointer text-xs text-muted-foreground ${FOCUS_RING}`}>
                不確定是哪一類？照順序問這 5 個問題
              </summary>
              <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm leading-6">
                {JUDGEMENT_ORDER.map((question) => (
                  <li key={question}>{question}</li>
                ))}
              </ol>
            </details>
          </fieldset>

          <div>
            <label htmlFor={`${id}-correction`} className="text-xs text-muted-foreground">
              正確答案
              <span className="ml-2">
                {correctionNeeded
                  ? "必填，修正會依它起草"
                  : "A、B 類必填。C、D、E 類選填，建議還是寫"}
              </span>
            </label>
            <textarea
              id={`${id}-correction`}
              name="correction"
              rows={3}
              value={correction}
              onChange={(event) => {
                setCorrection(event.target.value);
                setChecked({});
              }}
              aria-invalid={errors.correction ? true : undefined}
              aria-describedby={errors.correction ? `${id}-correction-error` : undefined}
              className={`mt-1 ${TEXT_FIELD}`}
            />
            {errors.correction ? (
              <FieldError id={`${id}-correction-error`}>
                {REVIEW_FIELD_ERROR_COPY.correction[errors.correction]}
              </FieldError>
            ) : null}
            <KnowledgeAssist correction={correction} action={search} />
          </div>

          <div>
            <label htmlFor={`${id}-expected-doc`} className="text-xs text-muted-foreground">
              應該被撈到的文件 ID
              <span className="ml-2">選填</span>
            </label>
            <input
              id={`${id}-expected-doc`}
              name="expected_doc"
              list={`${id}-retrieved-docs`}
              value={expectedDoc}
              onChange={(event) => {
                setExpectedDoc(event.target.value);
                setChecked({});
              }}
              placeholder="kb/policies/…"
              autoComplete="off"
              aria-invalid={errors.expected_doc ? true : undefined}
              aria-describedby={errors.expected_doc ? `${id}-expected-doc-error` : undefined}
              className={`mt-1 font-mono ${TEXT_FIELD}`}
            />
            <datalist id={`${id}-retrieved-docs`}>
              {retrievedDocIds.map((docId) => (
                <option key={docId} value={docId} />
              ))}
            </datalist>
            {errors.expected_doc ? (
              <FieldError id={`${id}-expected-doc-error`}>
                {REVIEW_FIELD_ERROR_COPY.expected_doc[errors.expected_doc]}
              </FieldError>
            ) : null}
          </div>
        </>
      ) : null}

      {state.status === "failed" ? (
        <div role="alert" className="rounded-md border border-destructive/50 px-3 py-2">
          <p className="text-sm font-medium text-destructive">審核沒有送出</p>
          <p className="mt-1 text-sm leading-6 text-muted-foreground">
            {REVIEW_ACTION_FAILURE_COPY[state.failure]}
          </p>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t pt-4">
        <Button type="submit" size="sm" disabled={pending}>
          {pending ? "送出中…" : "送出審核"}
        </Button>
        <p className="text-xs leading-5 text-muted-foreground">
          審核人會記為你登入的帳號 <span className="font-mono">{signedInAs}</span>
        </p>
      </div>
    </form>
  );
}
