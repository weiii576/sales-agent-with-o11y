import { describe, expect, it } from "vitest";

import { submitsMessage } from "./ime";

const enter = { key: "Enter", shiftKey: false, isComposing: false, keyCode: 13 };

describe("submitsMessage", () => {
  it("sends on Enter", () => {
    expect(submitsMessage(enter)).toBe(true);
  });

  it("does not send on Shift+Enter, which makes a newline", () => {
    expect(submitsMessage({ ...enter, shiftKey: true })).toBe(false);
  });

  it("does not send the Enter that confirms an IME candidate", () => {
    expect(submitsMessage({ ...enter, isComposing: true })).toBe(false);
  });

  it("does not send the Enter Safari reports with keyCode 229 after composition ends", () => {
    expect(submitsMessage({ ...enter, keyCode: 229 })).toBe(false);
  });

  it("does not send on other keys", () => {
    expect(submitsMessage({ ...enter, key: "a", keyCode: 65 })).toBe(false);
  });
});
