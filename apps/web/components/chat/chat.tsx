"use client";

import { SquarePen } from "lucide-react";
import { useEffect, useRef } from "react";

import { Composer } from "@/components/chat/composer";
import { TurnView } from "@/components/chat/turn-view";
import { Button } from "@/components/ui/button";
import { REPOSITORY_URL, SAMPLE_QUESTIONS } from "@/lib/chat/copy";
import { useChat } from "@/lib/chat/store";
import { isInFlight } from "@/lib/chat/turn";

const STICK_TO_BOTTOM_WITHIN_PX = 96;

function DemoNotice() {
  return (
    <p className="border-b bg-card px-4 py-2 text-center text-xs leading-relaxed text-muted-foreground">
      作品集示範：公司與商品皆為虛構，部分答案刻意寫錯，用來展示錯誤如何被發現與修正。
      <a
        href={REPOSITORY_URL}
        target="_blank"
        rel="noopener noreferrer"
        className="ml-1 font-medium whitespace-nowrap text-foreground underline underline-offset-4"
      >
        GitHub 原始碼
      </a>
    </p>
  );
}

function EmptyState({ onAsk }: { onAsk: (question: string) => void }) {
  return (
    <div className="flex min-h-full flex-col justify-center py-10">
      <h2 className="text-xl font-semibold tracking-tight sm:text-2xl">
        你好，我是極光數位的線上客服。
      </h2>
      <p className="mt-2 text-muted-foreground">
        可以問我保固、運費、退換貨，或是查商品的價格與庫存。
      </p>
      <ul className="mt-8 grid gap-2 sm:grid-cols-2">
        {SAMPLE_QUESTIONS.map((question) => (
          <li key={question}>
            <Button
              variant="outline"
              onClick={() => onAsk(question)}
              className="h-auto w-full justify-start px-4 py-3 text-left font-normal whitespace-normal"
            >
              {question}
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Chat() {
  const hydrated = useChat((state) => state.hydrated);
  const turns = useChat((state) => state.turns);
  const hydrate = useChat((state) => state.hydrate);
  const send = useChat((state) => state.send);
  const stop = useChat((state) => state.stop);
  const startNewConversation = useChat((state) => state.startNewConversation);

  const scroller = useRef<HTMLDivElement>(null);
  const sticksToBottom = useRef(true);
  const busy = turns.some(isInFlight);

  useEffect(() => hydrate(), [hydrate]);

  useEffect(() => {
    const element = scroller.current;
    if (element !== null && sticksToBottom.current) {
      element.scrollTop = element.scrollHeight;
    }
  }, [turns]);

  const ask = (question: string) => {
    sticksToBottom.current = true;
    void send(question);
  };

  return (
    <div className="flex h-dvh flex-col">
      <DemoNotice />
      <header className="border-b">
        <div className="mx-auto flex h-14 w-full max-w-3xl items-center justify-between px-4">
          <h1 className="flex items-baseline gap-2 font-semibold">
            極光數位
            <span className="text-sm font-normal text-muted-foreground">
              線上客服
            </span>
          </h1>
          <Button
            variant="ghost"
            size="sm"
            disabled={turns.length === 0}
            onClick={startNewConversation}
          >
            <SquarePen />
            新對話
          </Button>
        </div>
      </header>
      <div
        ref={scroller}
        onScroll={(event) => {
          const element = event.currentTarget;
          sticksToBottom.current =
            element.scrollHeight - element.scrollTop - element.clientHeight <
            STICK_TO_BOTTOM_WITHIN_PX;
        }}
        className="min-h-0 flex-1 overflow-y-auto"
      >
        <main className="mx-auto h-full w-full max-w-3xl px-4">
          {hydrated && turns.length === 0 && <EmptyState onAsk={ask} />}
          {turns.length > 0 && (
            <div
              role="log"
              aria-label="對話內容"
              aria-live="polite"
              className="space-y-8 py-6"
            >
              {turns.map((turn) => (
                <TurnView key={turn.id} turn={turn} canRetry={!busy} />
              ))}
            </div>
          )}
        </main>
      </div>
      <footer className="mx-auto w-full max-w-3xl px-4 pt-2 pb-4">
        <Composer busy={busy} onSend={ask} onStop={stop} />
        <p className="mt-2 hidden text-center text-xs text-muted-foreground sm:block">
          Enter 送出，Shift + Enter 換行
        </p>
      </footer>
    </div>
  );
}
