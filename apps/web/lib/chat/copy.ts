import type { ToolName } from "./events";
import type { TurnFailure } from "./turn";

export const REPOSITORY_URL = "https://github.com/weiii576/sales-agent-with-o11y";

export const SAMPLE_QUESTIONS = [
  "耳機保固多久？",
  "滿多少錢可以免運費？",
  "AX-200 多少錢？還有貨嗎？",
  "AB-16 Game 電競筆電現在買得到嗎？",
  "公司想一次採購 30 支 AX-200，可以報價嗎？",
  "可以寄到日本嗎？",
] as const;

export const TOOL_STATUS: Record<ToolName, string> = {
  search_knowledge: "正在查詢知識庫",
  lookup_product: "正在查詢商品資料",
  create_lead: "正在儲存聯絡資料",
};

export function failureMessage(failure: TurnFailure): string {
  switch (failure.kind) {
    case "rate_limited":
      return failure.retryAfterSeconds === null
        ? "訊息傳得太頻繁了，請稍候再試。"
        : `訊息傳得太頻繁了，請等 ${failure.retryAfterSeconds} 秒後再試。`;
    case "network":
      return "連線失敗，請確認網路後再試一次。";
    case "http":
      return `客服服務暫時無法使用（HTTP ${failure.status}），請稍後再試。`;
    case "server":
      return failure.message;
    case "protocol":
      return `收到無法辨識的回應，已停止顯示這則回覆。${failure.detail}`;
    case "incomplete":
      return "回覆中斷了，沒有收到完整的答案。";
    case "stopped":
      return "已停止這則回覆。";
    case "interrupted":
      return "頁面重新載入時，這則回覆還沒完成。";
  }
}
