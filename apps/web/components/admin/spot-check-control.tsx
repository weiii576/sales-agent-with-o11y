"use client";

import { Button } from "@/components/ui/button";
import { REVIEW_ACTION_FAILURE_COPY, SPOT_CHECK_COPY } from "@/lib/admin/copy";
import type { SpotCheckState } from "@/lib/admin/review-action";
import { IDLE_SPOT_CHECK, INTERRUPTED_ACTION } from "@/lib/admin/review-action";

import { useAdminAction } from "./use-admin-action";

export type SpotCheckAction = (state: SpotCheckState) => Promise<SpotCheckState>;

export function SpotCheckControl({
  available,
  action,
}: {
  available: boolean;
  action: SpotCheckAction;
}) {
  const [state, open, pending] = useAdminAction(action, IDLE_SPOT_CHECK, INTERRUPTED_ACTION);
  const exhausted = !available || state.status === "none";
  return (
    <section
      aria-labelledby="spot-check"
      className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border bg-card px-4 py-3"
    >
      <div className="min-w-0 flex-1 basis-64">
        <h2 id="spot-check" className="text-sm font-medium">
          {SPOT_CHECK_COPY.label}
        </h2>
        <p className="mt-0.5 text-xs leading-5 text-muted-foreground">{SPOT_CHECK_COPY.why}</p>
      </div>
      {exhausted ? (
        <p role="status" className="text-sm text-muted-foreground">
          {SPOT_CHECK_COPY.unavailable}
        </p>
      ) : (
        <form action={open}>
          <Button type="submit" size="sm" variant="outline" disabled={pending}>
            {pending ? "抽查中…" : SPOT_CHECK_COPY.action}
          </Button>
        </form>
      )}
      {state.status === "failed" ? (
        <p role="alert" className="basis-full text-sm text-destructive">
          {REVIEW_ACTION_FAILURE_COPY[state.failure]}
        </p>
      ) : null}
    </section>
  );
}
