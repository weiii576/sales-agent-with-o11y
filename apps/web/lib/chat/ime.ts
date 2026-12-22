export type SubmitKey = {
  key: string;
  shiftKey: boolean;
  isComposing: boolean;
  keyCode: number;
};

const IME_PROCESSING_KEY_CODE = 229;

export function submitsMessage(key: SubmitKey): boolean {
  return (
    key.key === "Enter" &&
    !key.shiftKey &&
    !key.isComposing &&
    key.keyCode !== IME_PROCESSING_KEY_CODE
  );
}
