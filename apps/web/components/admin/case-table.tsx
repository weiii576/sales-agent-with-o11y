import Link from "next/link";

import { elapsedBetween, formatTaipeiTime, shortId } from "@/lib/admin/format";
import type { CaseSummary } from "@/lib/admin/schema";

import {
  FailureTypeBadge,
  ReviewOrigin,
  SimulatedReviewBadge,
  SpotCheckBadge,
  StateBadge,
  WaitingFor,
} from "./badges";
import { EmptyState, FOCUS_RING } from "./parts";

export function CaseTable({ cases, now }: { cases: CaseSummary[]; now: string }) {
  if (cases.length === 0) {
    return (
      <EmptyState title="還沒有任何案例">
        每個被審核者確認答錯的對話會變成一個案例。到{" "}
        <Link href="/admin/reviews" className={`underline underline-offset-4 ${FOCUS_RING}`}>
          待審核
        </Link>{" "}
        判定被標記的對話，判成答錯就會出現在這裡。
      </EmptyState>
    );
  }
  return (
    <div className="overflow-x-auto rounded-lg border bg-card">
      <table className="w-full text-sm">
        <caption className="sr-only">審核案例，最新的在最上面</caption>
        <thead>
          <tr className="border-b text-left text-xs text-muted-foreground">
            <th scope="col" className="px-3 py-2 font-medium sm:px-4">
              類型
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              案例
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              狀態
            </th>
            <th scope="col" className="hidden px-3 py-2 font-medium md:table-cell">
              在此狀態
            </th>
            <th scope="col" className="hidden px-3 py-2 font-medium sm:table-cell sm:pr-4">
              下一步
            </th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {cases.map((entry) => (
            <tr key={entry.run_id} className="align-top">
              <td className="px-3 py-3 sm:px-4">
                <FailureTypeBadge type={entry.failure_type} />
              </td>
              <th scope="row" className="min-w-0 px-3 py-3 text-left font-normal">
                <Link
                  href={`/admin/cases/${entry.run_id}`}
                  className={`block break-words underline-offset-4 hover:underline ${FOCUS_RING}`}
                >
                  {entry.question ?? "（問題尚未改寫）"}
                </Link>
                <span className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span className="font-mono">{shortId(entry.run_id)}</span>
                  <ReviewOrigin source={entry.review_source} reviewedBy={entry.reviewed_by} />
                  {entry.simulated_review ? <SimulatedReviewBadge /> : null}
                  {entry.spot_check ? <SpotCheckBadge /> : null}
                </span>
                <WaitingFor progress={entry} className="mt-1 text-xs sm:hidden" />
                <span className="mt-1 block text-xs text-muted-foreground md:hidden">
                  在此狀態 {elapsedBetween(entry.state_since, now)}
                </span>
              </th>
              <td className="px-3 py-3">
                <StateBadge state={entry.state} />
              </td>
              <td className="hidden px-3 py-3 whitespace-nowrap md:table-cell">
                {elapsedBetween(entry.state_since, now)}
                <span className="block text-xs text-muted-foreground">
                  自 {formatTaipeiTime(entry.state_since)}
                </span>
              </td>
              <td className="hidden px-3 py-3 sm:table-cell sm:pr-4">
                <WaitingFor progress={entry} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
