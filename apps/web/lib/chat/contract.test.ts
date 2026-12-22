import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import type { ChatEvent } from "./events";
import { parseChatEvent } from "./events";
import { readSse } from "./sse";
import type { SseMessage } from "./sse";
import type { Turn } from "./turn";
import { applyChatEvent, endStream, newTurn } from "./turn";

const FIXTURES = join(import.meta.dirname, "../../../../contracts/chat-sse");

function inChunksOf(size: number, bytes: Uint8Array): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (let offset = 0; offset < bytes.length; offset += size) {
        controller.enqueue(bytes.slice(offset, offset + size));
      }
      controller.close();
    },
  });
}

async function recorded(name: string, chunkSize: number): Promise<SseMessage[]> {
  const bytes = new Uint8Array(readFileSync(join(FIXTURES, `${name}.sse`)));
  const messages: SseMessage[] = [];
  for await (const message of readSse(inChunksOf(chunkSize, bytes))) {
    messages.push(message);
  }
  return messages;
}

function parsed(messages: SseMessage[]): ChatEvent[] {
  return messages.map((message) => {
    const result = parseChatEvent(message);
    if (!result.ok) throw new Error(result.detail);
    return result.event;
  });
}

async function turnsOf(name: string): Promise<Turn[]> {
  const turns: Turn[] = [newTurn("t1", "問題")];
  for (const event of parsed(await recorded(name, 4096))) {
    turns.push(applyChatEvent(turns[turns.length - 1], event));
  }
  turns.push(endStream(turns[turns.length - 1]));
  return turns;
}

const RECORDED = ["abstained", "error", "knowledge", "preamble", "product"];

describe("SSE streams recorded from the API", () => {
  it("has a test for every recorded stream", () => {
    const files = readdirSync(FIXTURES).filter((file) => file.endsWith(".sse"));
    expect(files.sort()).toEqual(RECORDED.map((name) => `${name}.sse`));
  });

  it.each(RECORDED)("%s parses the same at any network chunk size", async (name) => {
    const whole = await recorded(name, 1_000_000);
    expect(whole.length).toBeGreaterThan(1);
    for (const chunkSize of [1, 2, 3, 7, 64]) {
      expect(await recorded(name, chunkSize), `chunks of ${chunkSize}`).toEqual(whole);
    }
  });

  it.each(RECORDED)("%s holds only events and fields the web schema knows", async (name) => {
    const messages = await recorded(name, 4096);
    const events = parsed(messages);
    expect(events).toEqual(
      messages.map((message) => ({ event: message.event, ...JSON.parse(message.data) })),
    );
  });

  it("knowledge ends done with its citation and shows the tool on the way", async () => {
    const turns = await turnsOf("knowledge");
    expect(turns.some((turn) => turn.phase === "tool" && turn.tool === "search_knowledge")).toBe(true);
    expect(turns.at(-1)).toMatchObject({
      phase: "done",
      abstained: false,
      citations: [
        {
          marker: "K1",
          doc_id: "kb/policies/warranty-earphones.md",
          title: "耳機類產品保固｜保固期限",
        },
      ],
    });
  });

  it("product ends done without citations after a product lookup", async () => {
    const turns = await turnsOf("product");
    expect(turns.some((turn) => turn.phase === "tool" && turn.tool === "lookup_product")).toBe(true);
    expect(turns.at(-1)).toMatchObject({ phase: "done", citations: [], abstained: false });
  });

  it("abstained ends done with abstained set", async () => {
    expect((await turnsOf("abstained")).at(-1)).toMatchObject({
      phase: "done",
      abstained: true,
    });
  });

  it("preamble text is streamed, then gone once the tool starts and absent from the answer", async () => {
    const turns = await turnsOf("preamble");
    const toolAt = turns.findIndex((turn) => turn.phase === "tool");
    expect(turns[toolAt - 1]).toMatchObject({ phase: "streaming", text: "我幫您查一下。" });
    expect(turns[toolAt + 1]).toMatchObject({ phase: "streaming", text: "耳" });
    const done = turns.at(-1);
    expect(done).toMatchObject({ phase: "done", answer: "耳機保固 12 個月 [K1]。" });
  });

  it("error ends failed with the message the API sent and the run id", async () => {
    expect((await turnsOf("error")).at(-1)).toMatchObject({
      phase: "failed",
      runId: "0194f3a0-0000-7000-8000-000000000001",
      failure: { kind: "server", message: "暫時無法回覆，請稍後再試。" },
    });
  });
});
