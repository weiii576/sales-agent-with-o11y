import { z } from "zod";

import type { SseMessage } from "./sse";

export const toolNameSchema = z.enum([
  "search_knowledge",
  "lookup_product",
  "create_lead",
]);
export type ToolName = z.infer<typeof toolNameSchema>;

export const citationSchema = z.object({
  marker: z.string().min(1),
  doc_id: z.string().min(1),
  title: z.string(),
});
export type Citation = z.infer<typeof citationSchema>;

export const chatEventSchema = z.discriminatedUnion("event", [
  z.object({
    event: z.literal("started"),
    run_id: z.uuid(),
    thread_id: z.uuid(),
  }),
  z.object({ event: z.literal("token"), text: z.string() }),
  z.object({ event: z.literal("tool"), name: toolNameSchema }),
  z.object({
    event: z.literal("final"),
    answer: z.string(),
    citations: z.array(citationSchema),
    abstained: z.boolean(),
  }),
  z.object({ event: z.literal("error"), message: z.string() }),
]);
export type ChatEvent = z.infer<typeof chatEventSchema>;

export type ParsedChatEvent =
  | { ok: true; event: ChatEvent }
  | { ok: false; detail: string };

export function parseChatEvent(message: SseMessage): ParsedChatEvent {
  let data: unknown;
  try {
    data = JSON.parse(message.data);
  } catch {
    return { ok: false, detail: `${message.event} 事件的資料不是 JSON` };
  }
  if (typeof data !== "object" || data === null || Array.isArray(data)) {
    return { ok: false, detail: `${message.event} 事件的資料不是物件` };
  }
  const parsed = chatEventSchema.safeParse({ ...data, event: message.event });
  if (!parsed.success) {
    return {
      ok: false,
      detail: `${message.event} 事件格式不符：${z.prettifyError(parsed.error)}`,
    };
  }
  return { ok: true, event: parsed.data };
}
