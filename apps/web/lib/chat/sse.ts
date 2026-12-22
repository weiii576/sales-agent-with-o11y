export type SseMessage = { event: string; data: string };

export type SseFeed = { messages: SseMessage[]; rest: string };

export function feedSse(rest: string, chunk: string): SseFeed {
  const text = rest + chunk;
  const heldBack = text.endsWith("\r") ? "\r" : "";
  const normalized = text
    .slice(0, text.length - heldBack.length)
    .replace(/\r\n?/g, "\n");
  const blocks = normalized.split("\n\n");
  const unfinished = blocks.pop() ?? "";
  return {
    messages: blocks.flatMap(messageFromBlock),
    rest: unfinished + heldBack,
  };
}

function messageFromBlock(block: string): SseMessage[] {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line === "" || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    const rawValue = colon === -1 ? "" : line.slice(colon + 1);
    const value = rawValue.startsWith(" ") ? rawValue.slice(1) : rawValue;
    if (field === "event") event = value;
    if (field === "data") data.push(value);
  }
  return data.length === 0 ? [] : [{ event, data: data.join("\n") }];
}

export async function* readSse(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<SseMessage> {
  const decoder = new TextDecoder("utf-8");
  const reader = body.getReader();
  let rest = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      const fed = feedSse(rest, decoder.decode(value, { stream: true }));
      rest = fed.rest;
      yield* fed.messages;
    }
  } finally {
    reader.releaseLock();
  }
}
