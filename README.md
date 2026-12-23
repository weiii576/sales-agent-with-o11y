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

## 修正迴圈

審核者在 LangSmith 的「待審核」佇列填完四個欄位（`is_wrong`、`failure_type`、`correction`、`expected_doc`）之後，由 `make loop` 接手。它可以重複執行，每次把每個案例推到目前能到的地方，等人核准時就停在原地。

```
make loop
```

每個確認答錯的案例是 `review_cases` 表的一列，以 run ID 為唯一鍵。每前進一步，`make loop` 會在原本的 trace 上寫一筆 `kb_fix_status` feedback。

| 失敗類型 | `make loop` 做什麼 | 誰核准 |
| --- | --- | --- |
| A 知識缺口 | 把審核者的正確答案寫成一筆問答草稿，存進 `qa_entries`，並附上知識庫裡相近的既有內容。既有文件和正確答案矛盾時不起草，退回審核者 | 你執行 `make qa-approve` |
| B 內容錯誤 | 找出原文件，起草最小的修改，在 GitHub 開一個 PR | 你在 GitHub 合併 PR |
| C、D、E | 在 GitHub 開一張 issue，不改知識庫 | 不需要 |

機器人不會合併 PR，也不會核准問答。PR 與 issue 的內容只有 trace 連結、失敗類型、文件與審核者寫的正確答案，沒有顧客的原話與客服的回答。

### 核准問答

```
make qa-list STATUS=draft
make qa-approve ID=<問答的 id> BY=<你的 GitHub 帳號>
make qa-retire ID=<問答的 id>
```

`make qa-list` 列出問答與每筆草稿的可能重複內容。`make qa-approve` 把草稿改成已核准，並只把這一筆問答寫進索引。`make qa-retire` 把問答下架，並從索引刪掉它。

### 合併文件修正之後

```
git checkout main && git pull
make reindex
make loop
```

`make loop` 看到 PR 已合併，就把案例標成 `approved`。索引裡那份文件的每一段都和 `main` 上合併後的版本相同時，標成 `indexed`。接著它關掉 tracing，用改寫過的問題重問一次客服，檢查兩件事：檢索結果有沒有那份文件（或那筆問答），以及另一個模型判斷答案是否和審核者的正確答案一致。兩項都通過標成 `verified`，任何一項沒過就退回審核者並寫明原因。審核者在 LangSmith 重新填寫後，下一次 `make loop` 會重開這個案例。

驗證之後 `make loop` 會跑 `make eval-retrieval` 與 `make eval-agent` 兩個回歸閘門，把結果記在案例上。兩個閘門一共約 85 次檢索與 37 段對話，要打模型 API，約需兩分鐘。

`make loop` 需要 `LANGSMITH_API_KEY`、`DEEPINFRA_API_KEY` 與 `GITHUB_TOKEN`。少了任何一把，它只會印出缺什麼，然後結束。`make loop` 沒有設定 `GITHUB_TOKEN` 時會改用 `gh auth token`。`make worker` 啟動的 worker 每十分鐘也會跑同一件事，但只有在環境變數裡有 `GITHUB_TOKEN` 時才會動作。

`make loop` 結束時印出四個數字：失敗類型分布、待審積壓（已標記、尚未審核）、從被標記到 `verified` 的天數、再發率（修好的來源之後又被標記的比例）。

### 回歸題目

每個確認答錯的案例都會變成 `evals/regression/` 底下的一個檔案，欄位和 `evals/golden.yaml` 相容，題目是改寫過的標準問法，不是顧客的原話。B 類的題目和文件修正放在同一個 PR，其他類型每次執行合開一個 PR。

`make eval-retrieval` 會一起讀這些題目，但只有 `evals/retrieval_baseline.json` 的 `pinned` 清單裡的題目會擋 CI。新加入的題目只會列出結果。修正上線之後執行 `make eval-retrieval-baseline`，把它們釘進清單，之後退步就會擋下來。

`sim/planted_failures.yaml` 只記錄當初埋了什麼錯。某個錯修掉了沒有，是在執行當下看文件裡還有沒有那句錯的話，所以修掉一個不會讓測試或 `make eval-agent` 失敗。

## 部署到 AWS

`make images` 建出 web、api、worker 三個 container image。`infra/` 用 Terraform 把它們放上 ECS Fargate，前面是 Application Load Balancer，資料庫是 RDS PostgreSQL。

```
make aws-up
make aws-down
```

`make aws-down` 會先把資料庫 dump 到 S3 再拆掉環境，`make aws-up` 會還原它。第一次部署的完整步驟、設計決定、費用估計都在 [`infra/README.md`](infra/README.md)。
