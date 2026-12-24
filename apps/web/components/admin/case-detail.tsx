import Link from "next/link";
import type { ReactNode } from "react";

import {
  ACTOR_LABEL,
  CASE_STATE_LABEL,
  FINISHED_COPY,
  GATE_FAILED_COPY,
  NEXT_STEP_COPY,
  SIMULATED_REVIEW_COPY,
} from "@/lib/admin/copy";
import { elapsedBetween, formatTaipeiTime } from "@/lib/admin/format";
import type { LinkHosts } from "@/lib/admin/links";
import type { CaseDetail, Gate, Target, Verification } from "@/lib/admin/schema";

import {
  FailureTypeBadge,
  PassBadge,
  ReviewOrigin,
  SimulatedReviewBadge,
  SpotCheckBadge,
  StateBadge,
} from "./badges";
import { Code, ExternalLink, FOCUS_RING, Section } from "./parts";

function NextStepCallout({ detail, linkHosts }: { detail: CaseDetail; linkHosts: LinkHosts }) {
  if (detail.gate_failed) {
    return (
      <div className="rounded-lg border border-destructive/50 px-4 py-3">
        <p className="text-xs text-muted-foreground">
          下一步由<span className="font-medium text-foreground"> {ACTOR_LABEL.owner} </span>
          處理
        </p>
        <p className="mt-1 text-base font-semibold text-destructive">
          {GATE_FAILED_COPY.summary}
        </p>
        <p className="mt-1 text-sm leading-6 text-muted-foreground">{GATE_FAILED_COPY.detail}</p>
      </div>
    );
  }
  if (detail.next_step === null) {
    const finished =
      detail.state === "verified" || detail.state === "ticketed"
        ? FINISHED_COPY[detail.state]
        : "沒有下一步";
    return (
      <div className="rounded-lg border px-4 py-3">
        <p className="text-xs text-muted-foreground">下一步</p>
        <p className="mt-1 text-sm font-medium">{finished}</p>
      </div>
    );
  }
  const copy = NEXT_STEP_COPY[detail.next_step];
  const owner = copy.actor === "owner";
  return (
    <div
      className={`rounded-lg border px-4 py-3 ${owner ? "border-attention/50" : ""}`}
    >
      <p className="text-xs text-muted-foreground">
        下一步由<span className="font-medium text-foreground"> {ACTOR_LABEL[copy.actor]} </span>
        處理
      </p>
      <p className={`mt-1 text-base font-semibold ${owner ? "text-attention" : ""}`}>
        {copy.summary}
      </p>
      <p className="mt-1 text-sm leading-6 text-muted-foreground">{copy.detail}</p>
      <NextStepLink detail={detail} linkHosts={linkHosts} />
    </div>
  );
}

function NextStepLink({ detail, linkHosts }: { detail: CaseDetail; linkHosts: LinkHosts }) {
  const target = detail.target;
  if (detail.next_step === "owner_merges_pull_request" && target?.kind === "document") {
    return (
      <p className="mt-2 text-sm">
        <ExternalLink url={target.pull_request_url} hosts={linkHosts}>到 GitHub 看這個 PR</ExternalLink>
      </p>
    );
  }
  if (detail.next_step === "owner_approves_answer" && target?.kind === "answer") {
    return (
      <p className="mt-2 text-sm">
        <Link
          href={`/admin/answers#answer-${target.answer_id}`}
          className={`underline underline-offset-4 ${FOCUS_RING}`}
        >
          到問答頁核准這筆草稿
        </Link>
      </p>
    );
  }
  return null;
}

function Timeline({ detail, now }: { detail: CaseDetail; now: string }) {
  return (
    <Section title="時間軸" aside="台北時間">
      <ol className="space-y-0">
        {detail.timeline.map((step, index) => {
          const next = detail.timeline[index + 1];
          const last = next === undefined;
          return (
            <li key={step.state} className="relative flex gap-3 pb-4 last:pb-0">
              {last ? null : (
                <span
                  aria-hidden
                  className="absolute top-3 bottom-0 left-[0.3125rem] w-px bg-border"
                />
              )}
              <span
                aria-hidden
                className={`relative mt-1.5 size-[0.6875rem] shrink-0 rounded-full border ${
                  last ? "border-foreground bg-foreground" : "border-foreground/50 bg-card"
                }`}
              />
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-baseline gap-x-2 text-sm">
                  <span className="font-medium">{CASE_STATE_LABEL[step.state]}</span>
                  <span className="font-mono text-xs text-muted-foreground">{step.state}</span>
                  {last ? <span className="text-xs text-muted-foreground">目前</span> : null}
                </p>
                <p className="text-xs leading-5 text-muted-foreground">
                  <time dateTime={step.at}>{formatTaipeiTime(step.at)}</time>
                  {"，"}
                  {last
                    ? `已停留 ${elapsedBetween(step.at, now)}`
                    : `${elapsedBetween(step.at, next.at)}後到下一步`}
                </p>
              </div>
            </li>
          );
        })}
      </ol>
      <dl className="mt-4 grid gap-x-6 gap-y-1 border-t pt-3 text-xs text-muted-foreground sm:grid-cols-2">
        <div className="flex gap-2">
          <dt>被標記</dt>
          <dd>{detail.flagged_at ? formatTaipeiTime(detail.flagged_at) : "沒有紀錄"}</dd>
        </div>
        <div className="flex gap-2">
          <dt>{detail.simulated_review ? SIMULATED_REVIEW_COPY.label : "人工審核"}</dt>
          <dd>{formatTaipeiTime(detail.reviewed_at)}</dd>
        </div>
      </dl>
    </Section>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 text-sm leading-6 break-words">{children}</dd>
    </div>
  );
}

function Review({ detail }: { detail: CaseDetail }) {
  return (
    <Section title="審核結果">
      <dl className="space-y-3">
        <Field label="改寫後的問題">{detail.question ?? "尚未改寫"}</Field>
        <Field label={detail.simulated_review ? "模擬器填的正確答案" : "審核者寫的正確答案"}>
          {detail.correction ?? "審核者沒有填寫"}
        </Field>
        {detail.expected_doc ? (
          <Field label="應該引用的文件">
            <Code>{detail.expected_doc}</Code>
          </Field>
        ) : null}
        {detail.cited_doc_ids.length > 0 ? (
          <Field label="當時引用的來源">
            <ul className="space-y-1">
              {detail.cited_doc_ids.map((docId) => (
                <li key={docId}>
                  <Code>{docId}</Code>
                </li>
              ))}
            </ul>
          </Field>
        ) : null}
      </dl>
    </Section>
  );
}

function TargetSection({ target, linkHosts }: { target: Target; linkHosts: LinkHosts }) {
  if (target.kind === "answer") {
    return (
      <Section title="修正目標" aside="問答">
        <p className="text-sm">
          <Link
            href={`/admin/answers#answer-${target.answer_id}`}
            className={`underline underline-offset-4 ${FOCUS_RING}`}
          >
            看這筆問答
          </Link>
        </p>
        <p className="mt-1 font-mono text-xs break-all text-muted-foreground">
          {target.answer_id}
        </p>
      </Section>
    );
  }
  if (target.kind === "issue") {
    return (
      <Section title="修正目標" aside="issue">
        <p className="text-sm">
          <ExternalLink url={target.issue_url} hosts={linkHosts}>GitHub issue</ExternalLink>
        </p>
        <p className="mt-1 text-sm leading-6 text-muted-foreground">
          這類失敗不是知識庫內容的問題，交給工程處理。
        </p>
      </Section>
    );
  }
  return (
    <Section title="修正目標" aside="文件修改">
      <dl className="space-y-3">
        <Field label="PR">
          <ExternalLink url={target.pull_request_url} hosts={linkHosts}>
            {target.pull_request_url.replace("https://github.com/", "")}
          </ExternalLink>
        </Field>
        <Field label="文件">
          <Code>{target.doc_id}</Code>
        </Field>
        <Field label="原文">
          <span className="text-muted-foreground line-through">{target.old_text}</span>
        </Field>
        <Field label="改成">{target.new_text}</Field>
      </dl>
    </Section>
  );
}

function VerificationSection({ verification }: { verification: Verification }) {
  return (
    <Section title="驗證結果" aside={<PassBadge passed={verification.passed} />}>
      <dl className="space-y-3">
        <Field label="檢索有沒有找到修正後的來源">
          <span className="flex flex-wrap items-center gap-2">
            <PassBadge passed={verification.retrieval_passed} />
            <Code>{verification.expected_doc_id}</Code>
          </span>
        </Field>
        <Field label="答案是否和正確答案一致">
          <span className="flex flex-wrap items-start gap-2">
            <PassBadge passed={verification.correctness_passed} />
            <span className="min-w-0 flex-1 basis-48">{verification.correctness_reason}</span>
          </span>
        </Field>
        <Field label="重問時客服的回答">
          <span className="whitespace-pre-wrap">{verification.answer}</span>
        </Field>
        <Field label="重問時檢索到的來源">
          <ul className="space-y-1">
            {verification.retrieved_doc_ids.map((docId) => (
              <li key={docId}>
                <Code>{docId}</Code>
              </li>
            ))}
          </ul>
        </Field>
        <Field label="判斷依據">
          評審模型 <Code>{verification.judge_model}</Code>，
          <Code>index_version</Code> {verification.index_version}
        </Field>
      </dl>
    </Section>
  );
}

function Gates({ gates }: { gates: Gate[] }) {
  return (
    <Section title="回歸閘門" aside="驗證後跑的整體評估">
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <caption className="sr-only">回歸閘門的結果</caption>
          <thead>
            <tr className="border-b text-left text-xs text-muted-foreground">
              <th scope="col" className="py-2 pr-3 font-medium">
                閘門
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                結果
              </th>
              <th scope="col" className="py-2 pl-3 font-medium">
                摘要
              </th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {gates.map((gate) => (
              <tr key={gate.name} className="align-top">
                <th scope="row" className="py-2 pr-3 text-left font-mono text-xs font-normal">
                  {gate.name}
                </th>
                <td className="px-3 py-2">
                  <PassBadge passed={gate.passed} />
                </td>
                <td className="py-2 pl-3 break-words text-muted-foreground">{gate.summary}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Section>
  );
}

export function CaseDetailView({
  detail,
  now,
  linkHosts,
}: {
  detail: CaseDetail;
  now: string;
  linkHosts: LinkHosts;
}) {
  return (
    <article className="space-y-4">
      <header className="space-y-3">
        <p className="text-sm">
          <Link
            href="/admin/cases"
            className={`text-muted-foreground underline-offset-4 hover:underline ${FOCUS_RING}`}
          >
            ← 所有案例
          </Link>
        </p>
        <h1 className="text-xl leading-8 font-semibold tracking-tight break-words">
          {detail.question ?? "問題尚未改寫的案例"}
        </h1>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <FailureTypeBadge type={detail.failure_type} withLabel />
          <StateBadge state={detail.state} />
          {detail.simulated_review ? <SimulatedReviewBadge /> : null}
          {detail.spot_check ? <SpotCheckBadge /> : null}
          <ReviewOrigin source={detail.review_source} reviewedBy={detail.reviewed_by} />
          {detail.revision > 1 ? (
            <span className="text-xs text-muted-foreground">第 {detail.revision} 次審核</span>
          ) : null}
        </div>
        <p className="font-mono text-xs break-all text-muted-foreground">{detail.run_id}</p>
        {detail.simulated_review ? (
          <p className="text-sm leading-6 text-muted-foreground">{SIMULATED_REVIEW_COPY.detail}</p>
        ) : null}
      </header>

      <NextStepCallout detail={detail} linkHosts={linkHosts} />

      {detail.returned_reason !== null ? (
        <Section title="退回原因" className="border-destructive/50">
          <p className="text-sm leading-6 break-words">{detail.returned_reason}</p>
        </Section>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-2">
        <Timeline detail={detail} now={now} />
        <Review detail={detail} />
      </div>

      {detail.target ? <TargetSection target={detail.target} linkHosts={linkHosts} /> : null}
      {detail.verification ? <VerificationSection verification={detail.verification} /> : null}
      {detail.gates.length > 0 ? <Gates gates={detail.gates} /> : null}

      <Section title="連結">
        <ul className="space-y-2 text-sm">
          <li>
            <Link
              href={`/admin/reviews/${detail.run_id}`}
              className={`underline underline-offset-4 ${FOCUS_RING}`}
            >
              再審一次
            </Link>
          </li>
          <li>
            {detail.trace_url === null ? (
              <span className="text-muted-foreground">
                沒有 trace 連結，API 沒有設定 LangSmith。
              </span>
            ) : (
              <ExternalLink url={detail.trace_url} hosts={linkHosts}>
                LangSmith 上的 trace
              </ExternalLink>
            )}
          </li>
          {detail.regression_pull_request_url ? (
            <li>
              <ExternalLink url={detail.regression_pull_request_url} hosts={linkHosts}>
                加入回歸題目的 PR
              </ExternalLink>
            </li>
          ) : null}
        </ul>
      </Section>
    </article>
  );
}
