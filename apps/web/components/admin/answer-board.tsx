"use client";

import Link from "next/link";
import { useActionState, useState } from "react";

import { Button } from "@/components/ui/button";
import type { AnswerActionState, AnswerIntent } from "@/lib/admin/answer-action";
import { IDLE_ANSWER_ACTION } from "@/lib/admin/answer-action";
import { ANSWER_ACTION_FAILURE_COPY, ANSWER_STATUS_LABEL } from "@/lib/admin/copy";
import { formatTaipeiTime } from "@/lib/admin/format";
import type { Answer, AnswerStatus } from "@/lib/admin/schema";
import { answerStatusSchema } from "@/lib/admin/schema";

import { AnswerStatusBadge } from "./badges";
import { Code, EmptyState, FOCUS_RING } from "./parts";

export type AnswerAction = (
  state: AnswerActionState,
  formData: FormData,
) => Promise<AnswerActionState>;

const INTENT_DONE: Readonly<Record<AnswerIntent, string>> = {
  approve: "已核准",
  retire: "已下架",
};

const INTENT_FAILED: Readonly<Record<AnswerIntent, string>> = {
  approve: "核准沒有完成",
  retire: "下架沒有完成",
};

const SECTION_NOTE: Readonly<Record<AnswerStatus, string>> = {
  draft: "由修正流程起草，還沒有進 index，顧客問不到。",
  approved: "已在 index 裡，檢索時會優先於文件。",
  retired: "已從 index 移除，留作紀錄。",
};

function ActionResult({ state }: { state: AnswerActionState }) {
  if (state.status === "idle") return null;
  if (state.status === "failed") {
    return (
      <div role="alert" className="rounded-lg border border-destructive/50 px-4 py-3">
        <p className="text-sm font-medium text-destructive">
          {state.intent ? INTENT_FAILED[state.intent] : "動作沒有完成"}
        </p>
        <p className="mt-1 text-sm leading-6 text-muted-foreground">
          {ANSWER_ACTION_FAILURE_COPY[state.failure]}
        </p>
        {state.displaced ? (
          <ul aria-label="會退步的題目" className="mt-2 space-y-1 text-sm leading-6">
            {state.displaced.map((question) => (
              <li key={question.id}>
                <Code>{question.id}</Code> {question.question}
                <span className="ml-2 text-muted-foreground">
                  正確文件由第 {question.rank_before} 名
                  {question.rank_after === null ? "掉出結果" : `掉到第 ${question.rank_after} 名`}
                </span>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    );
  }
  return (
    <div role="status" className="rounded-lg border border-foreground/40 px-4 py-3">
      <p className="text-sm font-medium">
        {INTENT_DONE[state.intent]}
        {state.intent === "approve" && state.approvedBy
          ? `，approved_by 記為 ${state.approvedBy}`
          : ""}
      </p>
      <p className="mt-1 text-sm leading-6 text-muted-foreground">
        index 同步結果：新增 {state.index.added} 段，移除 {state.index.removed} 段，
        <Code>index_version</Code> 現在是 {state.index.index_version}。
      </p>
      <p className="mt-1 font-mono text-xs break-all text-muted-foreground">{state.answerId}</p>
    </div>
  );
}

function IntentButton({
  answer,
  intent,
  label,
  pending,
  variant,
}: {
  answer: Answer;
  intent: AnswerIntent;
  label: string;
  pending: boolean;
  variant: "default" | "outline";
}) {
  return (
    <Button
      type="submit"
      name="intent"
      value={intent}
      size="sm"
      variant={variant}
      disabled={pending}
      aria-label={`${label}：${answer.question_variants[0]}`}
    >
      {label}
    </Button>
  );
}

function AnswerControls({
  answer,
  action,
  pending,
  signedInAs,
}: {
  answer: Answer;
  action: (formData: FormData) => void;
  pending: boolean;
  signedInAs: string;
}) {
  const [confirmingRetire, setConfirmingRetire] = useState(false);
  if (answer.status === "retired") return null;
  const retireLabel = answer.status === "draft" ? "不採用" : "下架";
  return (
    <form action={action} className="mt-4 border-t pt-4">
      <input type="hidden" name="answerId" value={answer.id} />
      {confirmingRetire ? (
        <div className="flex flex-wrap items-center gap-2">
          <p className="mr-auto text-sm leading-6">
            {answer.status === "draft"
              ? "不採用這筆草稿？對應的案例會退回審核者。這個動作不能復原。"
              : "下架這筆問答？它會從 index 移除，顧客不會再檢索到。這個動作不能復原。"}
          </p>
          <IntentButton
            answer={answer}
            intent="retire"
            label={`確定${retireLabel}`}
            pending={pending}
            variant="default"
          />
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={pending}
            onClick={() => setConfirmingRetire(false)}
          >
            取消
          </Button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          {answer.status === "draft" ? (
            <>
              <IntentButton
                answer={answer}
                intent="approve"
                label="核准"
                pending={pending}
                variant="default"
              />
              <p className="mr-auto text-xs leading-5 text-muted-foreground">
                核准人會記為你登入的帳號 <span className="font-mono">{signedInAs}</span>
              </p>
            </>
          ) : (
            <span className="mr-auto" />
          )}
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={pending}
            onClick={() => setConfirmingRetire(true)}
            aria-label={`${retireLabel}：${answer.question_variants[0]}`}
          >
            {retireLabel}
          </Button>
        </div>
      )}
    </form>
  );
}

function AnswerCard({
  answer,
  action,
  pending,
  signedInAs,
}: {
  answer: Answer;
  action: (formData: FormData) => void;
  pending: boolean;
  signedInAs: string;
}) {
  return (
    <li
      id={`answer-${answer.id}`}
      className="scroll-mt-24 rounded-lg border bg-card p-4 target:border-foreground/50 sm:p-5"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <AnswerStatusBadge status={answer.status} />
        <span className="font-mono text-xs break-all text-muted-foreground">{answer.id}</span>
      </div>
      <dl className="mt-3 space-y-3">
        <div>
          <dt className="text-xs text-muted-foreground">問法</dt>
          <dd>
            <ul className="mt-0.5 space-y-0.5 text-sm leading-6">
              {answer.question_variants.map((variant) => (
                <li key={variant} className="break-words">
                  {variant}
                </li>
              ))}
            </ul>
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">答案</dt>
          <dd className="mt-0.5 text-sm leading-6 break-words whitespace-pre-wrap">
            {answer.answer}
          </dd>
        </div>
        {answer.status === "draft" ? (
          <div>
            <dt className="text-xs text-muted-foreground">
              起草時找到的相近內容（{answer.possible_duplicates.length}）
            </dt>
            <dd className="mt-1">
              {answer.possible_duplicates.length === 0 ? (
                <p className="text-sm text-muted-foreground">沒有找到相近的既有內容。</p>
              ) : (
                <ul className="space-y-2">
                  {answer.possible_duplicates.map((found) => (
                    <li
                      key={`${found.doc_id}:${found.excerpt}`}
                      className="rounded-md border px-3 py-2"
                    >
                      <p className="flex flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground">
                        <span className="tabular-nums">相似度 {found.score.toFixed(2)}</span>
                        <span className="font-mono break-all">{found.doc_id}</span>
                      </p>
                      <p className="mt-1 text-sm leading-6 break-words text-muted-foreground">
                        {found.excerpt}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </dd>
          </div>
        ) : null}
      </dl>
      <p className="mt-3 text-xs leading-5 text-muted-foreground">
        由 {answer.created_by} 建立於 {formatTaipeiTime(answer.created_at)}
        {answer.approved_by && answer.approved_at
          ? `，由 ${answer.approved_by} 核准於 ${formatTaipeiTime(answer.approved_at)}`
          : ""}
        {answer.source_case_run_id ? (
          <>
            {"。"}
            <Link
              href={`/admin/cases/${answer.source_case_run_id}`}
              className={`underline underline-offset-4 ${FOCUS_RING}`}
            >
              來源案例
            </Link>
          </>
        ) : null}
      </p>
      <AnswerControls
        key={answer.status}
        answer={answer}
        action={action}
        pending={pending}
        signedInAs={signedInAs}
      />
    </li>
  );
}

export function AnswerBoard({
  answers,
  action,
  signedInAs,
}: {
  answers: Answer[];
  action: AnswerAction;
  signedInAs: string;
}) {
  const [state, submit, pending] = useActionState(action, IDLE_ANSWER_ACTION);
  return (
    <div className="space-y-6">
      <div aria-live="polite">
        {pending ? (
          <p role="status" className="text-sm text-muted-foreground">
            處理中。核准會先用題庫檢查檢索有沒有退步，大約一分鐘，之後才同步 index…
          </p>
        ) : (
          <ActionResult state={state} />
        )}
      </div>
      {answers.length === 0 ? (
        <EmptyState title="還沒有任何問答">
          審核者把一個案例判成 A 類（知識缺口）之後，<Code>make loop</Code>{" "}
          會依審核者寫的正確答案起草一筆問答，放在這裡等你核准。
        </EmptyState>
      ) : (
        answerStatusSchema.options.map((status) => {
          const inStatus = answers
            .filter((answer) => answer.status === status)
            .sort((a, b) => b.created_at.localeCompare(a.created_at));
          return (
            <section key={status} aria-labelledby={`answers-${status}`}>
              <div className="mb-3 flex flex-wrap items-baseline gap-x-3">
                <h2 id={`answers-${status}`} className="text-sm font-medium">
                  {ANSWER_STATUS_LABEL[status]}（{inStatus.length}）
                </h2>
                <p className="text-xs text-muted-foreground">{SECTION_NOTE[status]}</p>
              </div>
              {inStatus.length === 0 ? (
                <p className="rounded-lg border border-dashed px-4 py-4 text-sm text-muted-foreground">
                  {status === "draft" ? "沒有等你核准的草稿。" : "目前沒有。"}
                </p>
              ) : (
                <ul className="space-y-3">
                  {inStatus.map((answer) => (
                    <AnswerCard
                      key={answer.id}
                      answer={answer}
                      action={submit}
                      pending={pending}
                      signedInAs={signedInAs}
                    />
                  ))}
                </ul>
              )}
            </section>
          );
        })
      )}
    </div>
  );
}
