import { cn } from "cn";
import { ArrowUpRight } from "lucide-react";
import type { ReactNode } from "react";

import type { AdminFailure } from "@/lib/admin/api";
import { LOAD_FAILURE_COPY } from "@/lib/admin/copy";

export const FOCUS_RING =
  "rounded-sm outline-none focus-visible:ring-[3px] focus-visible:ring-ring/60";

export function PageHeading({
  title,
  description,
}: {
  title: string;
  description?: ReactNode;
}) {
  return (
    <header className="space-y-1">
      <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
      {description ? (
        <p className="text-sm leading-6 text-muted-foreground">{description}</p>
      ) : null}
    </header>
  );
}

export function Section({
  title,
  aside,
  children,
  className,
}: {
  title: string;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("rounded-lg border bg-card p-4 sm:p-5", className)}>
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 className="text-sm font-medium">{title}</h2>
        {aside ? <div className="text-xs text-muted-foreground">{aside}</div> : null}
      </div>
      {children}
    </section>
  );
}

export function ExternalLink({
  href,
  children,
  className,
}: {
  href: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className={cn(
        "inline-flex items-center gap-0.5 underline underline-offset-4 hover:text-foreground",
        FOCUS_RING,
        className,
      )}
    >
      {children}
      <ArrowUpRight aria-hidden className="size-3.5 shrink-0" />
      <span className="sr-only">（開新分頁）</span>
    </a>
  );
}

export function EmptyState({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <div className="rounded-lg border border-dashed px-4 py-10 text-center">
      <p className="text-sm font-medium">{title}</p>
      <div className="mx-auto mt-2 max-w-prose text-sm leading-6 text-muted-foreground">
        {children}
      </div>
    </div>
  );
}

export function LoadFailure({ failure }: { failure: AdminFailure }) {
  return (
    <div role="alert" className="rounded-lg border border-destructive/50 px-4 py-4">
      <p className="text-sm font-medium text-destructive">讀不到資料</p>
      <p className="mt-1 text-sm leading-6 text-muted-foreground">
        {LOAD_FAILURE_COPY[failure]}
      </p>
    </div>
  );
}

export function Code({ children }: { children: ReactNode }) {
  return (
    <code className="rounded-sm bg-muted px-1.5 py-0.5 font-mono text-[0.85em] break-all">
      {children}
    </code>
  );
}

export function Loading() {
  return (
    <p role="status" className="py-10 text-center text-sm text-muted-foreground">
      載入中…
    </p>
  );
}
