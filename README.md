# sales-agent-with-o11y

繁體中文的 3C 電商銷售客服，示範 RAG 的 closed-loop feedback：從 trace 偵測答錯的案例，人工審核，修正知識庫，增量 reindex，再用 eval 驗證。

開發中。

## 本機啟動

需要 Docker、uv、Node 24 與 pnpm。把 `.env.example` 複製成 `.env` 並填入金鑰。

```
make up
make migrate seed reindex
make api
make web
```

`make api` 在 8000 埠啟動 FastAPI，`make web` 在 3000 埠啟動聊天頁。瀏覽器只連聊天頁自己的網域，`/api/*` 由 Next.js 轉給 `API_ORIGIN`（預設 `http://localhost:8000`）。

`make check` 跑 Python 的檢查，`make web-check` 跑聊天頁的 lint、型別檢查、測試與 build。

`contracts/chat-sse/` 是後端測試錄下的 SSE 串流，前端測試用同一批檔案驗證解析。改了事件格式後用 `make sse-fixtures` 重錄。
