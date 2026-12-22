import { describe, expect, it } from "vitest";

import { feedSse, readSse } from "./sse";
import type { SseMessage } from "./sse";

function feedAll(chunks: string[]): { messages: SseMessage[]; rest: string } {
  let rest = "";
  const messages: SseMessage[] = [];
  for (const chunk of chunks) {
    const fed = feedSse(rest, chunk);
    rest = fed.rest;
    messages.push(...fed.messages);
  }
  return { messages, rest };
}

function streamOf(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk);
      controller.close();
    },
  });
}

async function collect(body: ReadableStream<Uint8Array>): Promise<SseMessage[]> {
  const messages: SseMessage[] = [];
  for await (const message of readSse(body)) messages.push(message);
  return messages;
}

const TWO_EVENTS =
  'event: token\ndata: {"text":"耳"}\n\nevent: token\ndata: {"text":"機"}\n\n';
const TWO_MESSAGES = [
  { event: "token", data: '{"text":"耳"}' },
  { event: "token", data: '{"text":"機"}' },
];

describe("feedSse", () => {
  it("returns every event when one chunk holds several", () => {
    expect(feedSse("", TWO_EVENTS)).toEqual({ messages: TWO_MESSAGES, rest: "" });
  });

  it("returns the same events wherever the chunk boundary falls", () => {
    for (let cut = 0; cut <= TWO_EVENTS.length; cut += 1) {
      const fed = feedAll([TWO_EVENTS.slice(0, cut), TWO_EVENTS.slice(cut)]);
      expect(fed, `cut at ${cut}`).toEqual({ messages: TWO_MESSAGES, rest: "" });
    }
  });

  it("returns the same events when fed one character at a time", () => {
    expect(feedAll([...TWO_EVENTS]).messages).toEqual(TWO_MESSAGES);
  });

  it("keeps a trailing partial event in the rest and does not emit it", () => {
    const fed = feedSse("", 'event: token\ndata: {"text":"耳"}\n\nevent: final\ndata: {"ans');
    expect(fed.messages).toEqual([TWO_MESSAGES[0]]);
    expect(fed.rest).toBe('event: final\ndata: {"ans');
  });

  it("accepts CRLF line endings, also when a chunk ends between CR and LF", () => {
    const crlf = TWO_EVENTS.replaceAll("\n", "\r\n");
    for (let cut = 0; cut <= crlf.length; cut += 1) {
      const fed = feedAll([crlf.slice(0, cut), crlf.slice(cut)]);
      expect(fed.messages, `cut at ${cut}`).toEqual(TWO_MESSAGES);
    }
  });

  it("joins several data lines and ignores comments and unknown fields", () => {
    const fed = feedSse("", ": keep-alive\nid: 7\nevent: note\ndata: one\ndata:two\n\n");
    expect(fed.messages).toEqual([{ event: "note", data: "one\ntwo" }]);
  });

  it("names an event without an event field message and skips blocks without data", () => {
    const fed = feedSse("", "data: plain\n\nevent: empty\n\n: comment only\n\n");
    expect(fed.messages).toEqual([{ event: "message", data: "plain" }]);
  });
});

describe("readSse", () => {
  it("decodes a multi-byte character split across network chunks", async () => {
    const bytes = new TextEncoder().encode(TWO_EVENTS);
    for (let cut = 0; cut <= bytes.length; cut += 1) {
      const messages = await collect(
        streamOf([bytes.slice(0, cut), bytes.slice(cut)]),
      );
      expect(messages, `cut at byte ${cut}`).toEqual(TWO_MESSAGES);
    }
  });

  it("drops an event that the stream ends in the middle of", async () => {
    const bytes = new TextEncoder().encode(TWO_EVENTS.slice(0, -1));
    expect(await collect(streamOf([bytes]))).toEqual([TWO_MESSAGES[0]]);
  });
});
