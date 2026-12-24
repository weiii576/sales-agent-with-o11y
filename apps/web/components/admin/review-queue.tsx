import Link from "next/link";

import { formatTaipeiTime, shortId } from "@/lib/admin/format";
import type { ReviewQueue } from "@/lib/admin/schema";

import { EmptyState, FOCUS_RING } from "./parts";
import type { SpotCheckAction } from "./spot-check-control";
import { SpotCheckControl } from "./spot-check-control";
import { TriggerList } from "./triggers";

export function ReviewQueueView({
  queue,
  spotCheck,
}: {
  queue: ReviewQueue;
  spotCheck: SpotCheckAction;
}) {
  return (
    <div className="space-y-4">
      {queue.pending.length === 0 ? (
        <EmptyState title="沒有等待審核的對話">
          被顧客倒讚、被評審判定有問題，或客服答不出來的對話會出現在這裡。
        </EmptyState>
      ) : (
        <section aria-labelledby="pending-reviews" className="space-y-3">
          <h2 id="pending-reviews" className="text-sm font-medium">
            等待審核（{queue.pending.length}）
            <span className="ml-2 text-xs font-normal text-muted-foreground">最早的在最上面</span>
          </h2>
          <ol aria-labelledby="pending-reviews" className="divide-y rounded-lg border bg-card">
            {queue.pending.map((pending) => (
              <li key={pending.run_id} className="grid gap-x-6 gap-y-2 px-4 py-3 md:grid-cols-2">
                <div className="min-w-0">
                  <Link
                    href={`/admin/reviews/${pending.run_id}`}
                    className={`block text-sm leading-6 font-medium break-words underline-offset-4 hover:underline ${FOCUS_RING}`}
                  >
                    {pending.message ?? "（沒有留下顧客的訊息）"}
                  </Link>
                  <p className="mt-0.5 line-clamp-2 text-sm leading-6 break-words text-muted-foreground">
                    {pending.answer ?? "（沒有留下回答）"}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    <span>標記於 </span>
                    <time dateTime={pending.flagged_at}>
                      {formatTaipeiTime(pending.flagged_at)}
                    </time>
                    <span className="ml-2 font-mono">{shortId(pending.run_id)}</span>
                  </p>
                </div>
                <div className="min-w-0">
                  <TriggerList triggers={pending.triggers} />
                </div>
              </li>
            ))}
          </ol>
        </section>
      )}
      <SpotCheckControl available={queue.spot_check_available} action={spotCheck} />
    </div>
  );
}
