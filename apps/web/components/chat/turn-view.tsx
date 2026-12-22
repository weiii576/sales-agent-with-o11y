"use client";

import { CircleAlert, Info, LoaderCircle, RotateCcw } from "lucide-react";

import { Answer, Sources } from "@/components/chat/answer";
import { AnswerActions } from "@/components/chat/answer-actions";
import { Button } from "@/components/ui/button";
import { TOOL_STATUS, failureMessage } from "@/lib/chat/copy";
import { useChat } from "@/lib/chat/store";
import type { FailedTurn, Turn } from "@/lib/chat/turn";
import { isInFlight } from "@/lib/chat/turn";

function Working({ label }: { label: string }) {
  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground">
      <LoaderCircle className="size-3.5 animate-spin" aria-hidden />
      {label}
    </p>
  );
}

function Failure({ turn, canRetry }: { turn: FailedTurn; canRetry: boolean }) {
  const retry = useChat((state) => state.retry);
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border px-3 py-2.5 text-sm"
    >
      <CircleAlert className="size-4 shrink-0 text-muted-foreground" aria-hidden />
      <p className="min-w-0 flex-1 basis-48 break-words">
        {failureMessage(turn.failure)}
      </p>
      <Button
        variant="outline"
        size="sm"
        disabled={!canRetry}
        onClick={() => void retry(turn.id)}
      >
        <RotateCcw />
        重試
      </Button>
    </div>
  );
}

function Reply({ turn, canRetry }: { turn: Turn; canRetry: boolean }) {
  switch (turn.phase) {
    case "sending":
      return <Working label="正在連線" />;
    case "tool":
      return <Working label={TOOL_STATUS[turn.tool]} />;
    case "streaming":
      return turn.text === "" ? (
        <Working label="正在思考" />
      ) : (
        <Answer markdown={turn.text} />
      );
    case "done":
      return (
        <>
          <Answer markdown={turn.answer} citations={turn.citations} />
          {turn.abstained && (
            <p className="mt-3 flex items-start gap-2 text-xs text-muted-foreground">
              <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
              客服在知識庫裡找不到這個問題的資料。
            </p>
          )}
          <Sources citations={turn.citations} />
          <AnswerActions turn={turn} />
        </>
      );
    case "failed":
      return <Failure turn={turn} canRetry={canRetry} />;
  }
}

export function TurnView({ turn, canRetry }: { turn: Turn; canRetry: boolean }) {
  return (
    <article className="space-y-5">
      <div className="flex justify-end">
        <p className="max-w-[85%] rounded-2xl bg-secondary px-4 py-2.5 text-[0.9375rem] leading-relaxed break-words whitespace-pre-wrap">
          <span className="sr-only">你：</span>
          {turn.question}
        </p>
      </div>
      <div aria-busy={isInFlight(turn)} className="min-w-0">
        <span className="sr-only">客服：</span>
        <Reply turn={turn} canRetry={canRetry} />
      </div>
    </article>
  );
}
