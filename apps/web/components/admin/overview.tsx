import Link from "next/link";
import type { ReactNode } from "react";

import {
  ANNOTATION_QUEUE_COPY,
  CASE_STATE_LABEL,
  FAILURE_TYPE_LABEL,
  needsOwner,
} from "@/lib/admin/copy";
import { formatDays, formatPercent, formatTaipeiTime } from "@/lib/admin/format";
import type { LinkHosts } from "@/lib/admin/links";
import type { CaseSummary, Overview } from "@/lib/admin/schema";
import { caseStateSchema, failureTypeSchema } from "@/lib/admin/schema";

import { FailureTypeBadge, WaitingFor } from "./badges";
import { Code, EmptyState, ExternalLink, FOCUS_RING, Section } from "./parts";

function Basis({ children }: { children: ReactNode }) {
  return <p className="mt-2 text-xs leading-5 text-muted-foreground">{children}</p>;
}

function Figure({ value, unit }: { value: string; unit?: string }) {
  return (
    <p className="flex items-baseline gap-1.5">
      <span className="text-3xl font-semibold tracking-tight tabular-nums">{value}</span>
      {unit ? <span className="text-sm text-muted-foreground">{unit}</span> : null}
    </p>
  );
}

function FailureTypes({ overview }: { overview: Overview }) {
  const total = Math.max(1, overview.case_count);
  return (
    <Section title="失敗類型分布" aside={`依 ${overview.case_count} 個案例計算`}>
      <table className="w-full text-sm">
        <caption className="sr-only">每種失敗類型的案例數</caption>
        <thead className="sr-only">
          <tr>
            <th scope="col">類型</th>
            <th scope="col">案例數</th>
          </tr>
        </thead>
        <tbody>
          {failureTypeSchema.options.map((type) => {
            const count = overview.failure_types[type];
            return (
              <tr key={type}>
                <th scope="row" className="w-32 py-1 text-left font-normal">
                  <span className="flex items-center gap-2">
                    <span
                      aria-hidden
                      className="inline-flex w-4 justify-center font-mono text-xs font-semibold"
                    >
                      {type}
                    </span>
                    <span className="sr-only">{type}</span>
                    <span className="text-muted-foreground">{FAILURE_TYPE_LABEL[type]}</span>
                  </span>
                </th>
                <td className="py-1">
                  <span className="flex items-center gap-3">
                    <span aria-hidden className="h-1.5 flex-1 rounded-full bg-muted">
                      <span
                        className="block h-full rounded-full bg-foreground/70"
                        style={{ width: `${(count / total) * 100}%` }}
                      />
                    </span>
                    <span className="w-6 text-right tabular-nums">{count}</span>
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Section>
  );
}

function Backlog({ overview, linkHosts }: { overview: Overview; linkHosts: LinkHosts }) {
  return (
    <Section title="待審積壓">
      <Link
        href="/admin/reviews"
        aria-label={`待審核 ${overview.review_backlog} 輪對話，到待審核頁`}
        className={`inline-block underline-offset-4 hover:underline ${FOCUS_RING}`}
      >
        <Figure value={String(overview.review_backlog)} unit="輪對話" />
      </Link>
      <Basis>
        已被標記、還沒有人審核的對話。
        {overview.oldest_unreviewed_at
          ? `最早的一輪標記於 ${formatTaipeiTime(overview.oldest_unreviewed_at)}。`
          : "目前沒有等待審核的對話。"}
      </Basis>
      {overview.annotation_queues_url ? (
        <p className="mt-2 text-xs leading-5 text-muted-foreground">
          {ANNOTATION_QUEUE_COPY}{" "}
          <ExternalLink url={overview.annotation_queues_url} hosts={linkHosts}>
            到 LangSmith 的標註佇列
          </ExternalLink>
        </p>
      ) : null}
    </Section>
  );
}

function LeadTime({ overview }: { overview: Overview }) {
  return (
    <Section title="修正前置時間" aside="從被標記到驗證通過">
      {overview.median_lead_time_days === null ? (
        <>
          <Figure value="—" />
          <Basis>還沒有驗證通過的案例，算不出來。</Basis>
        </>
      ) : (
        <>
          <Figure value={formatDays(overview.median_lead_time_days)} />
          <Basis>
            {overview.verified_count} 個已驗證案例的中位數
            {overview.verified_count < 5 ? "，樣本很少，只能當參考" : ""}。
          </Basis>
        </>
      )}
    </Section>
  );
}

function Recurrence({ overview }: { overview: Overview }) {
  return (
    <Section title="再發率" aside="修好的來源之後又被標記">
      {overview.recurrence_rate === null ? (
        <>
          <Figure value="—" />
          <Basis>還沒有驗證通過的案例，算不出來。</Basis>
        </>
      ) : (
        <>
          <Figure value={formatPercent(overview.recurrence_rate)} />
          <Basis>
            {overview.verified_count} 個修好的來源中有 {overview.recurred_count} 個再被標記
            {overview.verified_count < 5 ? "，樣本很少，只能當參考" : ""}。
          </Basis>
        </>
      )}
    </Section>
  );
}

function CaseStates({ overview }: { overview: Overview }) {
  return (
    <Section title="案例狀態" aside={`共 ${overview.case_count} 個案例`}>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-4 lg:grid-cols-7">
        {caseStateSchema.options.map((state) => (
          <div key={state}>
            <dt className="text-xs text-muted-foreground">{CASE_STATE_LABEL[state]}</dt>
            <dd className="text-lg font-semibold tabular-nums">{overview.states[state]}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}

function OwnerQueue({ cases }: { cases: CaseSummary[] }) {
  const waiting = cases.filter(needsOwner);
  if (waiting.length === 0) return null;
  return (
    <Section
      title={`等你處理的案例（${waiting.length}）`}
      className="border-attention/40"
    >
      <ul className="divide-y">
        {waiting.map((entry) => (
          <li key={entry.run_id} className="py-2 first:pt-0 last:pb-0">
            <Link
              href={`/admin/cases/${entry.run_id}`}
              className={`flex flex-wrap items-center gap-x-3 gap-y-1 ${FOCUS_RING}`}
            >
              <FailureTypeBadge type={entry.failure_type} />
              <span className="min-w-0 flex-1 basis-48 text-sm break-words underline-offset-4 hover:underline">
                {entry.question ?? "（問題尚未改寫）"}
              </span>
              <WaitingFor progress={entry} />
            </Link>
          </li>
        ))}
      </ul>
    </Section>
  );
}

export function OverviewPanel({
  overview,
  cases,
  linkHosts,
}: {
  overview: Overview;
  cases: CaseSummary[];
  linkHosts: LinkHosts;
}) {
  return (
    <div className="space-y-4">
      {overview.case_count === 0 ? (
        <EmptyState title="還沒有任何案例">
          在{" "}
          <Link href="/admin/reviews" className={`underline underline-offset-4 ${FOCUS_RING}`}>
            待審核
          </Link>{" "}
          確認一輪對話答錯之後，案例就會出現在這裡。下面的數字會跟著開始累積。
        </EmptyState>
      ) : null}
      <OwnerQueue cases={cases} />
      <div className="grid gap-4 md:grid-cols-2">
        <FailureTypes overview={overview} />
        <Backlog overview={overview} linkHosts={linkHosts} />
        <LeadTime overview={overview} />
        <Recurrence overview={overview} />
      </div>
      <CaseStates overview={overview} />
      <p className="text-sm text-muted-foreground">
        目前的 <Code>index_version</Code> 是{" "}
        <span className="font-semibold text-foreground tabular-nums">
          {overview.index_version}
        </span>
        。index 每次有內容變動就加一。
      </p>
    </div>
  );
}
