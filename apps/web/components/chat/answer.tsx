"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { ComponentProps } from "react";
import Markdown from "react-markdown";
import type { Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { citedSources, remarkCitationMarkers } from "@/lib/chat/citations";
import type { Citation } from "@/lib/chat/events";

function CitationChip({ marker, title }: { marker: string; title: string }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const closeWhenTappedElsewhere = (event: PointerEvent) => {
      if (!trigger.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", closeWhenTappedElsewhere);
    return () =>
      document.removeEventListener("pointerdown", closeWhenTappedElsewhere);
  }, [open]);

  return (
    <Tooltip open={open} onOpenChange={setOpen}>
      <TooltipTrigger asChild>
        <button
          ref={trigger}
          type="button"
          className="citation-chip"
          aria-label={`來源 ${marker}：${title}`}
          onClick={() => setOpen(true)}
        >
          {marker}
        </button>
      </TooltipTrigger>
      <TooltipContent className="max-w-72">{title}</TooltipContent>
    </Tooltip>
  );
}

function answerComponents(citations: readonly Citation[]): Components {
  const titles = new Map(
    citations.map((citation) => [citation.marker, citation.title]),
  );
  return {
    sup: (props) => {
      const marker = (props as { "data-citation"?: string })["data-citation"];
      const title = marker === undefined ? undefined : titles.get(marker);
      if (marker === undefined || title === undefined) {
        return <>{props.children}</>;
      }
      return <CitationChip marker={marker} title={title} />;
    },
    a: ({ href, children }: ComponentProps<"a">) => (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow">
        {children}
      </a>
    ),
    table: ({ children }: ComponentProps<"table">) => (
      <div className="overflow-x-auto">
        <table>{children}</table>
      </div>
    ),
  };
}

const NO_CITATIONS: readonly Citation[] = [];

export function Answer({
  markdown,
  citations = NO_CITATIONS,
}: {
  markdown: string;
  citations?: readonly Citation[];
}) {
  const components = useMemo(() => answerComponents(citations), [citations]);
  const plugins = useMemo(
    () => [
      remarkGfm,
      remarkCitationMarkers(
        new Set(citations.map((citation) => citation.marker)),
      ),
    ],
    [citations],
  );
  return (
    <div className="answer">
      <Markdown
        remarkPlugins={plugins}
        components={components}
        disallowedElements={["img"]}
      >
        {markdown}
      </Markdown>
    </div>
  );
}

export function Sources({ citations }: { citations: readonly Citation[] }) {
  const sources = citedSources(citations);
  if (sources.length === 0) return null;
  return (
    <section aria-label="引用來源" className="mt-4 border-t pt-3">
      <h3 className="text-xs font-medium text-muted-foreground">引用來源</h3>
      <ul className="mt-1.5 space-y-1">
        {sources.map((source) => (
          <li
            key={source.title}
            className="flex items-baseline gap-2 text-xs text-muted-foreground"
          >
            <span className="flex shrink-0 gap-1">
              {source.markers.map((marker) => (
                <span key={marker} className="citation-chip mx-0">
                  {marker}
                </span>
              ))}
            </span>
            <span className="text-foreground/80">{source.title}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
