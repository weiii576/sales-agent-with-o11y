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

後台在 `http://localhost:3000/admin`。第一次使用前要先執行 `make admin-env`，步驟寫在下面的「後台」一節。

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

## 後台

`/admin` 是看修正迴圈進度與核准問答的地方，只有允許名單內的 GitHub 帳號進得去。聊天頁不受影響，仍然不用登入。

| 頁面 | 內容 |
| --- | --- |
| 總覽 | 失敗類型分布、待審積壓、修正前置時間、再發率、各狀態的案例數與目前的 `index_version`。每個數字都寫明是從幾個案例算出來的 |
| 案例 | 每個案例的失敗類型、狀態、停在這個狀態多久、下一步由誰做。點進去是時間軸、審核者的正確答案、修正的 PR 或 issue、驗證結果、回歸閘門與 trace 連結 |
| 問答 | 草稿、已核准與已下架的問答。草稿會列出起草時找到的相近內容 |

判定答錯與失敗類型仍然在 LangSmith 的標註佇列做，後台不重做那一段。

在問答頁按「核准」和執行 `make qa-approve` 是同一件事，按「下架」和執行 `make qa-retire` 是同一件事，index 也會同步更新。核准人記的是登入的 GitHub 帳號，畫面上沒有欄位可以改。

### 本機第一次設定

```
make admin-env LOGIN=<你的 GitHub 帳號>
```

這個指令做兩件事：在 `.env` 補上 `ADMIN_SERVICE_TOKEN`，並建立 `apps/web/.env.local`。兩個檔案都不會進 git。做完之後重新啟動 `make api` 與 `make web`，再開 `http://localhost:3000/admin`。

還沒有建立 GitHub OAuth App 時，登入頁會出現「開發用登入」的按鈕，按下去就以 `ADMIN_DEV_LOGIN` 寫的帳號登入，畫面右上角會一直標示這是開發用登入。這個按鈕只在 `make web`（`next dev`）出現。`next build` 加 `next start` 的正式版一律忽略 `ADMIN_DEV_LOGIN`，在開發模式簽出的登入狀態拿到正式版也無效。

### 環境變數

| 變數 | 放哪裡 | 用途 |
| --- | --- | --- |
| `ADMIN_SERVICE_TOKEN` | API 與網頁兩邊，值要相同，至少 32 個字元 | 網頁的伺服器端呼叫 API 的後台路徑時帶的憑證。API 沒設定時，後台路徑一律回 503 |
| `AUTH_SECRET` | 網頁 | 簽登入 cookie 用的金鑰。用 `openssl rand -hex 32` 產生 |
| `ADMIN_GITHUB_LOGINS` | 網頁 | 允許進後台的 GitHub 帳號，用逗號分隔。留空就沒有人進得去 |
| `AUTH_GITHUB_ID`、`AUTH_GITHUB_SECRET` | 網頁 | GitHub OAuth App 的 client ID 與 client secret |
| `AUTH_URL` | 網頁，只有正式環境需要 | 網站對外的網址，例如 `https://sales.example.com` |
| `ADMIN_DEV_LOGIN` | 網頁，只在本機 | 開發用登入的帳號 |
| `API_ORIGIN` | 網頁 | API 的位址，預設 `http://localhost:8000` |

本機的網頁變數放在 `apps/web/.env.local`，API 的放在專案根目錄的 `.env`。`apps/web/.env.example` 列出網頁用到的每一個變數。

### 建立 GitHub OAuth App

GitHub 的 OAuth App 只能填一個 callback URL，所以本機和正式環境各建一個。

1. 到 GitHub 的 Settings → Developer settings → OAuth Apps，按 New OAuth App。
2. Homepage URL 填網站的網址。本機是 `http://localhost:3000`，正式環境是網站的 `https://` 網址。
3. Authorization callback URL 填網站網址加上 `/admin/auth/callback/github`。本機是 `http://localhost:3000/admin/auth/callback/github`。
4. 不要勾 Enable Device Flow，按 Register application。
5. 在 App 的頁面按 Generate a new client secret。這個值只會顯示一次。
6. 把 Client ID 填進 `AUTH_GITHUB_ID`，client secret 填進 `AUTH_GITHUB_SECRET`。本機寫在 `apps/web/.env.local`，正式環境放進密鑰管理服務再注入網頁的容器。
7. 確認 `ADMIN_GITHUB_LOGINS` 有你的帳號。正式環境另外設定 `AUTH_URL`。
8. 重新啟動網頁，登入頁會出現「用 GitHub 登入」。本機可以把 `ADMIN_DEV_LOGIN` 那一行刪掉。

登入只讀取 GitHub 帳號的基本資料，用來比對允許名單。不需要任何 repo 權限。

### 存取控制怎麼分工

- 瀏覽器只連網頁自己的網域。`/admin` 底下每個請求都先檢查登入狀態與允許名單，沒通過就導向登入頁，改資料的請求直接回 401 或 403。
- 後台的資料由 Next.js 的伺服器端向 API 拿。API 的後台路徑全部在 `/internal/admin/` 底下，要帶 `ADMIN_SERVICE_TOKEN` 才會回應。瀏覽器拿不到這個憑證，也不會直接呼叫這些路徑。
- 對外的負載平衡器只該把 `/api/chat`、`/api/feedback`、`/api/escalate` 轉給 API。`/internal/` 開頭的路徑不要對外開放。
- 登入用的路徑在 `/admin/auth/` 底下，不在 `/api/` 底下，所以把 `/api/*` 轉給 API 的規則不會攔走它。
- 核准與下架走 Next.js 的 server action，只接受 POST，並且會比對請求的來源網域。登入 cookie 是 `SameSite=Lax`。
- API 回給後台的文字會先遮蔽電話與 email。

### 後台的資料格式

`contracts/admin/` 放的是 API 後台路徑實際回傳的 JSON，由 `apps/api/tests/test_admin_api.py` 產生。前端測試用 `apps/web/lib/admin/schema.ts` 的 zod schema 解析同一批檔案。任何一邊改了欄位而另一邊沒改，測試會失敗。刻意改了格式之後，執行 `make admin-fixtures` 重新產生，再一起 commit。

## 部署到 AWS

`make images` 建出 web、api、worker 三個 container image。`infra/` 用 Terraform 把它們放上 ECS Fargate，前面是 Application Load Balancer，資料庫是 RDS PostgreSQL。

```
make aws-up
make aws-down
```

`make aws-down` 會先把資料庫 dump 到 S3 再拆掉環境，`make aws-up` 會還原它。第一次部署的完整步驟、設計決定、費用估計都在 [`infra/README.md`](infra/README.md)。
