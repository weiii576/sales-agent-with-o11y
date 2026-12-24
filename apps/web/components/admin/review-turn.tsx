import Link from "next/link";
import type { ReactNode } from "react";

import {
  EVIDENCE_NOT_STORED,
  FAILURE_TYPE_LABEL,
  JUDGE_LABEL,
  REVIEW_SOURCE_LABEL,
  SPOT_CHECK_COPY,
} from "@/lib/admin/copy";
import { formatTaipeiTime, readableToolContent } from "@/lib/admin/format";
import type { LinkHosts } from "@/lib/admin/links";
import type {
  PassageRef,
  RecordedReview,
  ReviewTurn,
  ToolOutput,
} from "@/lib/admin/schema";

import { PassBadge, SimulatedReviewBadge, SpotCheckBadge } from "./badges";
import { Disclosure, ExternalLink, FOCUS_RING, Section } from "./parts";
import { TriggerList } from "./triggers";

const MARK =
  "inline-flex h-6 items-center rounded-md border px-2 text-xs font-medium whitespace-nowrap";

function TurnStanding({ turn }: { turn: ReviewTurn }) {
  if (turn.waits_for_review) {
    return <span className={`${MARK} border-attention/60 text-attention`}>待審核</span>;
  }
  if (turn.flagged_at === null && turn.reviews.length === 0) return <SpotCheckBadge />;
  return <span className={`${MARK} text-muted-foreground`}>已審核</span>;
}

function Passages({ passages }: { passages: PassageRef[] }) {
  return (
    <ul aria-label="檢索到的段落" className="divide-y rounded-md border">
      {passages.map((passage) => (
        <li
          key={passage.chunk_id}
          className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-xs"
        >
          <span className="citation-chip">{passage.marker}</span>
          <span className="min-w-0 flex-1 basis-40 font-mono break-all">{passage.doc_id}</span>
          <span className="text-muted-foreground tabular-nums">
            相似度 {passage.score.toFixed(2)}
          </span>
          <span className={passage.cited ? "font-medium" : "text-muted-foreground"}>
            {passage.cited ? "答案有引用" : "答案沒引用"}
          </span>
        </li>
      ))}
    </ul>
  );
}

function ToolOutputs({ outputs }: { outputs: ToolOutput[] }) {
  return (
    <ol className="space-y-3">
      {outputs.map((output, index) => (
        <li key={`${index}:${output.tool}`} className="min-w-0">
          <p className="flex flex-wrap items-baseline gap-x-2 text-xs">
            <span className="font-mono font-medium">{output.tool}</span>
            <span className="min-w-0 font-mono break-all text-muted-foreground">
              {output.arguments}
            </span>
          </p>
          <pre className="mt-1 max-h-96 overflow-auto rounded-md bg-muted px-3 py-2 font-mono text-xs leading-5 break-words whitespace-pre-wrap">
            {readableToolContent(output.content)}
          </pre>
        </li>
      ))}
    </ol>
  );
}

function EarlierReview({ review }: { review: RecordedReview }) {
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
      <span className="font-medium">
        {review.is_wrong
          ? `答錯${review.failure_type ? `：${review.failure_type} ${FAILURE_TYPE_LABEL[review.failure_type]}` : ""}`
          : "沒有答錯"}
      </span>
      <span className="text-xs text-muted-foreground">
        {REVIEW_SOURCE_LABEL[review.source]}
        {review.reviewed_by ? (
          <>
            {" · "}
            <span className="font-mono">{review.reviewed_by}</span>
          </>
        ) : null}
        {" · "}
        <time dateTime={review.reviewed_at}>{formatTaipeiTime(review.reviewed_at)}</time>
      </span>
      {review.simulated ? <SimulatedReviewBadge /> : null}
      {review.spot_check ? <SpotCheckBadge /> : null}
    </li>
  );
}

export function ReviewTurnView({
  turn,
  linkHosts,
  children,
}: {
  turn: ReviewTurn;
  linkHosts: LinkHosts;
  children: ReactNode;
}) {
  const spotCheck = turn.flagged_at === null;
  return (
    <article className="space-y-4">
      <header className="space-y-2">
        <p className="text-sm">
          <Link
            href="/admin/reviews"
            className={`text-muted-foreground underline-offset-4 hover:underline ${FOCUS_RING}`}
          >
            ← 待審核
          </Link>
        </p>
        <p className="text-xs text-muted-foreground">顧客問</p>
        <h1 className="text-xl leading-8 font-semibold tracking-tight break-words">
          {turn.message}
        </h1>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <TurnStanding turn={turn} />
          <span className="text-xs text-muted-foreground">
            <time dateTime={turn.asked_at}>{formatTaipeiTime(turn.asked_at)}</time>
          </span>
          <span className="font-mono text-xs break-all text-muted-foreground">{turn.run_id}</span>
        </div>
      </header>

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
        <div className="min-w-0 space-y-4">
          <Section
            title="客服的回答"
            aside={
              turn.abstained === null ? null : turn.abstained ? "表示答不出來" : "有作答"
            }
          >
            {turn.answer === null ? (
              <p className="text-sm text-muted-foreground">沒有留下回答的紀錄。</p>
            ) : (
              <p className="text-[0.9375rem] leading-7 break-words whitespace-pre-wrap">
                {turn.answer}
              </p>
            )}
          </Section>

          <Section title={spotCheck ? "為什麼看這一輪" : "為什麼被標記"}>
            {spotCheck ? (
              <p className="text-sm leading-6 text-muted-foreground">{SPOT_CHECK_COPY.turn}</p>
            ) : (
              <TriggerList triggers={turn.triggers} />
            )}
          </Section>

          {turn.opinions.length > 0 ? (
            <Disclosure
              summary={
                <span className="leading-8">
                  <span>評審</span>
                  {turn.opinions.map((opinion) => (
                    <span
                      key={opinion.judge}
                      className="ml-3 inline-flex items-center gap-1.5 align-middle"
                    >
                      <span className="font-normal text-muted-foreground">
                        {JUDGE_LABEL[opinion.judge]}
                      </span>
                      <PassBadge passed={opinion.passed} />
                    </span>
                  ))}
                </span>
              }
            >
              <dl className="space-y-2 text-sm leading-6">
                {turn.opinions.map((opinion) => (
                  <div key={opinion.judge}>
                    <dt className="font-medium">
                      {JUDGE_LABEL[opinion.judge]}
                      <span className="ml-2 font-mono text-xs font-normal text-muted-foreground">
                        {opinion.judge}
                      </span>
                    </dt>
                    <dd className="break-words text-muted-foreground">{opinion.reason}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-3 text-xs text-muted-foreground">
                評審的結果是初步診斷，不是結論。
              </p>
            </Disclosure>
          ) : null}

          {turn.evidence_stored ? null : (
            <p className="rounded-lg border border-dashed px-4 py-3 text-sm leading-6 text-muted-foreground">
              {EVIDENCE_NOT_STORED}
            </p>
          )}

          {turn.tool_outputs.length > 0 ? (
            <Disclosure summary={`回答依據的工具輸出（${turn.tool_outputs.length}）`}>
              <div className="space-y-3">
                {turn.passages.length > 0 ? <Passages passages={turn.passages} /> : null}
                <ToolOutputs outputs={turn.tool_outputs} />
              </div>
            </Disclosure>
          ) : null}

          {turn.earlier_messages.length > 0 ? (
            <Disclosure summary={`這段對話先前的訊息（${turn.earlier_messages.length}）`}>
              <ol className="space-y-2 text-sm leading-6">
                {turn.earlier_messages.map((message, index) => (
                  <li key={`${index}:${message}`} className="break-words whitespace-pre-wrap">
                    {message}
                  </li>
                ))}
              </ol>
            </Disclosure>
          ) : null}

          {turn.earlier_tool_outputs.length > 0 ? (
            <Disclosure summary={`這段對話先前的工具輸出（${turn.earlier_tool_outputs.length}）`}>
              <ToolOutputs outputs={turn.earlier_tool_outputs} />
            </Disclosure>
          ) : null}

          {turn.reviews.length > 0 ? (
            <Section title={`審核紀錄（${turn.reviews.length}）`} aside="最新的在最上面">
              <ul className="space-y-2">
                {turn.reviews.map((review) => (
                  <EarlierReview key={`${review.source}:${review.reviewed_at}`} review={review} />
                ))}
              </ul>
            </Section>
          ) : null}

          {turn.trace_url === null && turn.case_state === null ? null : (
            <ul className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
              {turn.trace_url === null ? null : (
                <li>
                  <ExternalLink url={turn.trace_url} hosts={linkHosts}>
                    LangSmith 上的 trace
                  </ExternalLink>
                </li>
              )}
              {turn.case_state === null ? null : (
                <li>
                  <Link
                    href={`/admin/cases/${turn.run_id}`}
                    className={`underline underline-offset-4 ${FOCUS_RING}`}
                  >
                    這一輪的案例
                  </Link>
                </li>
              )}
            </ul>
          )}
        </div>

        <div className="min-w-0 lg:sticky lg:top-20 lg:max-h-[calc(100vh-6rem)] lg:overflow-y-auto">
          {children}
        </div>
      </div>
    </article>
  );
}
