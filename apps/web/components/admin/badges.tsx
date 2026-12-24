import { cn } from "cn";

import {
  ANSWER_STATUS_LABEL,
  CASE_STATE_LABEL,
  FAILURE_TYPE_LABEL,
  REVIEW_SOURCE_LABEL,
  SIMULATED_REVIEW_COPY,
  SPOT_CHECK_COPY,
  standingOf,
} from "@/lib/admin/copy";
import type { Standing } from "@/lib/admin/copy";
import type {
  AnswerStatus,
  CaseState,
  CaseSummary,
  FailureType,
  ReviewSource,
} from "@/lib/admin/schema";

const BADGE =
  "inline-flex h-6 items-center rounded-md border px-2 text-xs font-medium whitespace-nowrap";

const STATE_STYLE: Readonly<Record<CaseState, string>> = {
  confirmed: "border-border text-muted-foreground",
  proposed: "border-foreground/40 text-foreground",
  approved: "border-foreground/40 text-foreground",
  indexed: "border-foreground/40 text-foreground",
  verified: "border-transparent bg-primary text-primary-foreground",
  returned: "border-destructive/60 text-destructive",
  ticketed: "border-transparent bg-secondary text-secondary-foreground",
};

const ANSWER_STATUS_STYLE: Readonly<Record<AnswerStatus, string>> = {
  draft: "border-foreground/40 text-foreground",
  approved: "border-transparent bg-primary text-primary-foreground",
  retired: "border-border text-muted-foreground",
};

export function FailureTypeBadge({
  type,
  withLabel = false,
}: {
  type: FailureType;
  withLabel?: boolean;
}) {
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <span
        aria-hidden={withLabel ? undefined : true}
        className="inline-flex size-6 items-center justify-center rounded-md border border-foreground/40 font-mono text-xs font-semibold"
      >
        {type}
      </span>
      <span className={withLabel ? "text-sm" : "sr-only"}>
        {withLabel ? FAILURE_TYPE_LABEL[type] : `${type} ${FAILURE_TYPE_LABEL[type]}`}
      </span>
    </span>
  );
}

export function StateBadge({ state }: { state: CaseState }) {
  return <span className={cn(BADGE, STATE_STYLE[state])}>{CASE_STATE_LABEL[state]}</span>;
}

export function SimulatedReviewBadge() {
  return (
    <span className={cn(BADGE, "border-dashed border-attention/70 text-attention")}>
      {SIMULATED_REVIEW_COPY.label}
    </span>
  );
}

export function SpotCheckBadge() {
  return (
    <span className={cn(BADGE, "border-dashed border-foreground/40 text-foreground")}>
      {SPOT_CHECK_COPY.label}
    </span>
  );
}

export function ReviewOrigin({
  source,
  reviewedBy,
  className,
}: {
  source: ReviewSource;
  reviewedBy: string | null;
  className?: string;
}) {
  return (
    <span className={cn("text-xs text-muted-foreground", className)}>
      <span className="sr-only">審核來源 </span>
      {REVIEW_SOURCE_LABEL[source]}
      {reviewedBy ? (
        <>
          {" · "}
          <span className="sr-only">審核人 </span>
          <span className="font-mono">{reviewedBy}</span>
        </>
      ) : null}
    </span>
  );
}

export function AnswerStatusBadge({ status }: { status: AnswerStatus }) {
  return (
    <span className={cn(BADGE, ANSWER_STATUS_STYLE[status])}>
      {ANSWER_STATUS_LABEL[status]}
    </span>
  );
}

const TONE_STYLE: Readonly<Record<Standing["tone"], string>> = {
  attention: "font-medium text-attention",
  failed: "font-medium text-destructive",
  quiet: "text-muted-foreground",
};

const TONE_DOT: Readonly<Record<Standing["tone"], string | null>> = {
  attention: "bg-attention",
  failed: "bg-destructive",
  quiet: null,
};

export function WaitingFor({
  progress,
  className,
}: {
  progress: Pick<CaseSummary, "state" | "next_step" | "gate_failed">;
  className?: string;
}) {
  const standing = standingOf(progress);
  const dot = TONE_DOT[standing.tone];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 text-sm",
        TONE_STYLE[standing.tone],
        className,
      )}
    >
      {dot ? <span aria-hidden className={cn("size-1.5 shrink-0 rounded-full", dot)} /> : null}
      {standing.summary}
    </span>
  );
}

export function PassBadge({ passed }: { passed: boolean }) {
  return (
    <span
      className={cn(
        BADGE,
        passed
          ? "border-foreground/40 text-foreground"
          : "border-destructive/60 text-destructive",
      )}
    >
      {passed ? "通過" : "未通過"}
    </span>
  );
}
