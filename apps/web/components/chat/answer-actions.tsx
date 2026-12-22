"use client";

import { Headset, ThumbsDown, ThumbsUp } from "lucide-react";
import { useState } from "react";
import type { FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { useChat } from "@/lib/chat/store";
import type { DoneTurn, Escalation, Feedback } from "@/lib/chat/turn";

const COMMENT_MAX_LENGTH = 1000;

function feedbackStatus(feedback: Feedback): string | null {
  if (feedback.request.state === "saving") return "正在送出評價";
  if (feedback.request.state === "failed") return "評價沒有送出，請再按一次。";
  if (feedback.saved === null) return null;
  if (feedback.saved.commented) return "已收到你的意見，謝謝。";
  return feedback.saved.vote === "up" ? "已記錄：有幫助。" : "已記錄：沒有幫助。";
}

const ESCALATION_STATUS: Record<Escalation, string | null> = {
  idle: null,
  sending: "正在送出轉真人請求",
  sent: "已記錄你的轉真人請求。這是示範站，沒有真人客服，不會有人接手。",
  failed: "轉真人請求沒有送出，請再按一次。",
};

export function AnswerActions({ turn }: { turn: DoneTurn }) {
  const vote = useChat((state) => state.vote);
  const escalate = useChat((state) => state.escalate);
  const [comment, setComment] = useState("");

  const { feedback, escalation } = turn;
  const saving = feedback.request.state === "saving";
  const shownVote =
    feedback.request.state === "saving"
      ? feedback.request.vote
      : (feedback.saved?.vote ?? null);
  const asksForComment =
    feedback.saved?.vote === "down" && !feedback.saved.commented;

  const submitComment = (event: FormEvent) => {
    event.preventDefault();
    const text = comment.trim();
    if (text === "") return;
    void vote(turn.id, "down", text);
  };

  const statusLines = [
    feedbackStatus(feedback),
    ESCALATION_STATUS[escalation],
  ].filter((line) => line !== null);

  return (
    <div className="mt-3">
      <div className="-ml-2 flex items-center gap-0.5">
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="這則回覆有幫助"
          aria-pressed={shownVote === "up"}
          disabled={saving}
          onClick={() => void vote(turn.id, "up", null)}
          className="text-muted-foreground aria-pressed:bg-accent aria-pressed:text-foreground aria-pressed:[&_svg]:fill-current"
        >
          <ThumbsUp />
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="這則回覆沒有幫助"
          aria-pressed={shownVote === "down"}
          disabled={saving}
          onClick={() => void vote(turn.id, "down", null)}
          className="text-muted-foreground aria-pressed:bg-accent aria-pressed:text-foreground aria-pressed:[&_svg]:fill-current"
        >
          <ThumbsDown />
        </Button>
        <Button
          variant="ghost"
          size="sm"
          disabled={escalation === "sending" || escalation === "sent"}
          onClick={() => void escalate(turn.id)}
          className="text-muted-foreground"
        >
          <Headset />
          轉真人
        </Button>
      </div>
      {asksForComment && (
        <form onSubmit={submitComment} className="mt-2 flex max-w-md gap-2">
          <input
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            maxLength={COMMENT_MAX_LENGTH}
            aria-label="哪裡沒有幫助（選填）"
            placeholder="哪裡沒有幫助？（選填）"
            className="h-8 min-w-0 flex-1 rounded-md border border-input bg-input/30 px-3 text-sm outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
          />
          <Button
            type="submit"
            variant="secondary"
            size="sm"
            disabled={saving || comment.trim() === ""}
          >
            送出
          </Button>
        </form>
      )}
      <div role="status" className="space-y-1 text-xs text-muted-foreground">
        {statusLines.map((line) => (
          <p key={line} className="first:mt-1.5">
            {line}
          </p>
        ))}
      </div>
    </div>
  );
}
