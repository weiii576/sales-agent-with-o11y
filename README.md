# sales-agent-with-o11y

繁體中文的 3C 電商銷售客服，示範 RAG 的 closed-loop feedback：從 trace 偵測答錯的案例，人工審核，修正知識庫，增量 reindex，再用 eval 驗證。

開發中。

## 本機啟動

需要 Docker、uv、Node 24 與 pnpm。把 `.env.example` 複製成 `.env` 並填入金鑰。

```
make up
make migrate seed reindex
make langsmith-setup
make api
make worker
make web
```

`make api` 在 port 8000 啟動 FastAPI，`make worker` 啟動背景 worker，`make web` 在 port 3000 啟動聊天頁。三個指令各占一個終端機。瀏覽器只連聊天頁自己的網域，`/api/*` 由 Next.js 轉給 `API_ORIGIN`（預設 `http://localhost:8000`）。

`make check` 跑 Python 的檢查，`make web-check` 跑聊天頁的 lint、型別檢查、測試與 build。

`contracts/chat-sse/` 放的是後端實際送出的 SSE 事件範例，由後端測試產生。前端測試讀同一批檔案，確認自己解析得了。兩邊格式對不上時測試會失敗。刻意改了事件格式之後，執行 `make sse-fixtures` 重新產生這些檔案，再把它們一起 commit。

## 偵測與送審

每一輪對話結束後，API 把顧客的問題、工具回傳的內容與答案放進 Postgres 的工作佇列（Procrastinate）。`make worker` 啟動的 worker 取出工作，用三個 LLM 評審各判一件事：

| key | 評審看什麼 | 判什麼 |
| --- | --- | --- |
| `context_sufficiency` | 問題與工具回傳的內容 | 內容夠不夠回答問題 |
| `groundedness` | 工具回傳的內容與答案 | 答案的每一項主張是否都有內容支持 |
| `answer_relevance` | 問題與答案 | 答案有沒有回應問題 |

分數寫進 LangSmith 的 feedback，1 代表通過。每筆分數帶著評審模型與 prompt 版本。評審不通過，或使用者倒讚、重問、轉真人、模型拒答時，這一輪會被標上 `needs_review`，並由 worker 加進 LangSmith 的標註佇列「待審核」，同一輪只會進佇列一次。

`make langsmith-setup` 建立標註佇列、rubric 與審核欄位，可以重複執行。沒有設定 `LANGSMITH_API_KEY` 時，評審照跑，結果存在資料庫的 `judge_verdicts` 表，不送審。

評審有盲區：知識庫本身寫錯時，答案忠實引用了錯誤內容，三項都會通過。這類案例要靠使用者回饋與人工抽查。

`make eval-judges` 用 `evals/judge_cases.yaml` 的人工標記案例檢查評審與人的一致率。
