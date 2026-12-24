import { TRIGGER_COPY, TRIGGERS_NOT_RECORDED } from "@/lib/admin/copy";
import type { Trigger } from "@/lib/admin/schema";

export function TriggerList({ triggers }: { triggers: Trigger[] }) {
  if (triggers.length === 0) {
    return <p className="text-sm leading-6 text-muted-foreground">{TRIGGERS_NOT_RECORDED}</p>;
  }
  return (
    <ul className="space-y-1 text-sm leading-6">
      {triggers.map((trigger) => (
        <li key={trigger.kind} className="break-words">
          <span className="font-medium">{TRIGGER_COPY[trigger.kind].summary}</span>
          {trigger.reason ? (
            <span className="text-muted-foreground">
              {"："}
              {trigger.kind === "thumbs_down" ? `「${trigger.reason}」` : trigger.reason}
            </span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
