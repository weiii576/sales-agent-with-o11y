"use client";

import { ArrowUp, Square } from "lucide-react";
import { useState } from "react";
import type { KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { submitsMessage } from "@/lib/chat/ime";

const MESSAGE_MAX_LENGTH = 2000;

export function Composer({
  busy,
  onSend,
  onStop,
}: {
  busy: boolean;
  onSend: (message: string) => void;
  onStop: () => void;
}) {
  const [draft, setDraft] = useState("");
  const canSend = !busy && draft.trim() !== "";

  const send = () => {
    if (!canSend) return;
    onSend(draft);
    setDraft("");
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (
      !submitsMessage({
        key: event.key,
        shiftKey: event.shiftKey,
        isComposing: event.nativeEvent.isComposing,
        keyCode: event.keyCode,
      })
    ) {
      return;
    }
    event.preventDefault();
    send();
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
      className="flex items-end gap-2 rounded-2xl border border-input bg-input/30 p-2 pl-4 transition-[border-color,box-shadow] focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/50"
    >
      <textarea
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={onKeyDown}
        rows={1}
        maxLength={MESSAGE_MAX_LENGTH}
        aria-label="輸入訊息"
        placeholder="輸入你的問題"
        className="field-sizing-content max-h-40 min-h-9 flex-1 resize-none bg-transparent py-1.5 text-base leading-6 outline-none placeholder:text-muted-foreground"
      />
      {busy ? (
        <Button
          type="button"
          size="icon"
          aria-label="停止回覆"
          onClick={onStop}
          className="rounded-full"
        >
          <Square className="fill-current" />
        </Button>
      ) : (
        <Button
          type="submit"
          size="icon"
          aria-label="送出訊息"
          disabled={!canSend}
          className="rounded-full"
        >
          <ArrowUp />
        </Button>
      )}
    </form>
  );
}
