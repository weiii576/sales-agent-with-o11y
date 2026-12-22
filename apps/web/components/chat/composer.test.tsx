import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Composer } from "@/components/chat/composer";

function renderComposer(busy = false) {
  const onSend = vi.fn();
  const onStop = vi.fn();
  render(<Composer busy={busy} onSend={onSend} onStop={onStop} />);
  const input = screen.getByRole("textbox", { name: "輸入訊息" });
  return { input: input as HTMLTextAreaElement, onSend, onStop };
}

afterEach(cleanup);

describe("Composer", () => {
  it("sends the draft on Enter and clears the input", () => {
    const { input, onSend } = renderComposer();
    fireEvent.change(input, { target: { value: "耳機保固多久？" } });
    fireEvent.keyDown(input, { key: "Enter", keyCode: 13 });
    expect(onSend).toHaveBeenCalledExactlyOnceWith("耳機保固多久？");
    expect(input.value).toBe("");
  });

  it("does not send on Shift+Enter", () => {
    const { input, onSend } = renderComposer();
    fireEvent.change(input, { target: { value: "第一行" } });
    const allowed = fireEvent.keyDown(input, { key: "Enter", keyCode: 13, shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();
    expect(allowed, "the browser default that inserts the newline is kept").toBe(true);
  });

  it("does not send when Enter confirms an IME candidate", () => {
    const { input, onSend } = renderComposer();
    fireEvent.compositionStart(input);
    fireEvent.change(input, { target: { value: "ㄦˇ ㄐㄧ" } });
    fireEvent.keyDown(input, { key: "Enter", keyCode: 229, isComposing: true });
    fireEvent.compositionEnd(input, { data: "耳機" });
    fireEvent.change(input, { target: { value: "耳機" } });
    expect(onSend).not.toHaveBeenCalled();
    expect(input.value).toBe("耳機");

    fireEvent.keyDown(input, { key: "Enter", keyCode: 13 });
    expect(onSend).toHaveBeenCalledExactlyOnceWith("耳機");
  });

  it("does not send an empty or whitespace-only draft", () => {
    const { input, onSend } = renderComposer();
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.keyDown(input, { key: "Enter", keyCode: 13 });
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "送出訊息" })).toHaveProperty("disabled", true);
  });

  it("offers stop and keeps the draft while a turn is in flight", () => {
    const { input, onSend, onStop } = renderComposer(true);
    fireEvent.change(input, { target: { value: "下一題" } });
    fireEvent.keyDown(input, { key: "Enter", keyCode: 13 });
    expect(onSend).not.toHaveBeenCalled();
    expect(input.value).toBe("下一題");
    expect(screen.queryByRole("button", { name: "送出訊息" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "停止回覆" }));
    expect(onStop).toHaveBeenCalledOnce();
  });
});
