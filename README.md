# sales-agent-with-o11y

繁體中文的 3C 電商銷售客服，示範 RAG 的 closed-loop feedback：從 trace 偵測答錯的案例，人工審核，修正知識庫，增量 reindex，再用 eval 驗證。

## 示範影片

![修正迴圈走一圈：顧客問了知識庫沒有的問題，審核後補上問答，再問一次就答得出來](docs/demo/closed-loop.gif)

兩分鐘，沒有聲音。比較清楚的版本是 [`docs/demo/closed-loop.mp4`](docs/demo/closed-loop.mp4)。

| 步驟 | 畫面 |
| --- | --- |
| 1 到 2 | 顧客問「買來送人的，可以幫忙包裝嗎？」。知識庫沒有這項資料，客服說查不到，顧客按倒讚 |
| 3 到 4 | 後台的待審核頁出現這輪對話。審核者判定為 A 類知識缺口，寫下正確答案 |
| 5 到 6 | worker 依審核結果起草問答。人工核准後才寫進 index |
| 7 到 8 | `make loop` 重問同一題並跑兩個回歸閘門，案例走到已驗證 |
| 9 到 10 | 同一個問題再問一次，客服答得出來，並引用剛核准的問答 |

影片是在本機錄的：Docker Compose 的資料庫從空的開始，模型呼叫是真的，沒有接 LangSmith，也沒有給 GitHub token。後台用開發用登入進去。

影片和實際操作不同的地方：

- 剪掉了兩段等待：倒讚之後等評審跑完的 30 秒，以及 `make loop` 執行的兩分多鐘。
- 第 7 步的終端機畫面，是把那次 `make loop` 的實際輸出重新排上去的，案例編號只留前八碼。
- 畫面下方的說明列與游標圓點是錄影時加的，不是產品的一部分。

## 線上環境

沒有常駐的線上環境。AWS 上的那一套只在示範時用 `make aws-up` 開起來，結束就用 `make aws-down` 拆掉，所以 `https://sales.weiii576.com` 平常連不上。要看它怎麼運作，看上面的影片，或照下面的步驟在本機跑。整個迴圈在本機就能完整走完。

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

評審結果存在資料庫的 `judge_verdicts` 表，同時寫成 LangSmith 的 feedback，1 代表通過。每筆分數帶著評審模型與 prompt 版本。評審不通過，或使用者倒讚、重問、轉真人、模型拒答時，這一輪會被標記為待審核。被標記的原因（哪一種訊號、倒讚的留言、哪個評審沒過與它的理由）存在 `review_triggers` 表，這一輪就會出現在後台的「待審核」頁。有設定 LangSmith 時，worker 也會把它加進 LangSmith 的標註佇列「待審核」，同一輪只會進佇列一次。

每一輪結束時，API 也把這個答案依據的工具回傳內容存在 `turns.evidence`，審核者在後台看得到客服當時看到的段落與產品資料，不必回 LangSmith 找。

`make langsmith-setup` 建立標註佇列、rubric 與審核欄位，可以重複執行。沒有設定 `LANGSMITH_API_KEY` 時不需要執行它：評審照跑，被標記的對話照樣出現在後台的「待審核」頁。

評審有盲區：知識庫本身寫錯時，答案忠實引用了錯誤內容，三項都會通過。這類案例要靠使用者回饋與人工抽查。

`make eval-judges` 用 `evals/judge_cases.yaml` 的人工標記案例檢查評審與人的一致率。

## 修正迴圈

審核者在後台的「待審核」頁填完四個欄位（`is_wrong`、`failure_type`、`correction`、`expected_doc`）之後，由 `make loop` 接手。它可以重複執行，每次把每個案例推到目前能到的地方，等人核准時就停在原地。在後台送出審核時，API 會馬上請 worker 處理那一個案例，不必等。

審核紀錄存在自己的資料庫（`reviews` 表），`make loop` 只看這張表決定要不要建立或重開案例。它每次執行先做兩件事：

1. 把 LangSmith 上的審核結果（人在標註佇列填的，或模擬審核寫的）匯入 `reviews` 表。同一筆重複匯入不會多一列。
2. 把後台審核的結果抄一份回 LangSmith，寫成那個 run 的四筆 feedback，並把那個 run 從 LangSmith 的佇列移除。抄回去的那四筆不會再被匯入。LangSmith 連不上時審核照樣成立，下一次執行再補抄。

同一輪對話被審了不只一次時，以審核時間最晚的那一筆為準，不管它是在哪裡審的。

```
make loop
```

每個確認答錯的案例是 `review_cases` 表的一列，以 run ID 為唯一鍵，並記著它依據的是哪一筆審核。有設定 LangSmith 時，每前進一步 `make loop` 會在原本的 trace 上寫一筆 `kb_fix_status` feedback。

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

`make loop` 看到 PR 已合併，就把案例標成 `approved`。索引裡那份文件的每一段都和 `main` 上合併後的版本相同時，標成 `indexed`。接著它關掉 tracing，用改寫過的問題重問一次客服，檢查兩件事：檢索結果有沒有那份文件（或那筆問答），以及另一個模型判斷答案是否和審核者的正確答案一致。兩項都通過標成 `verified`，任何一項沒過就退回審核者並寫明原因。審核者在案例頁按「再審一次」重新填寫後（或在 LangSmith 重填），案例會重開。

再審一次的規則：案例還停在「已確認」或「已退回」時，新的審核會取代舊的，案例從頭再走一次。新的審核判定「沒有答錯」而案例還停在「已確認」時，案例會被撤回。修正已經提出之後（草稿、PR 或 issue 已經存在），新的審核只會被記錄，不會改動案例。要換方向，先關掉 PR 或下架草稿，等案例退回後再審一次。

驗證之後 `make loop` 會跑 `make eval-retrieval` 與 `make eval-agent` 兩個回歸閘門，把結果記在案例上。兩個閘門一共約 85 次檢索與 37 段對話，要打模型 API，約需兩分鐘。

`make loop` 一定要有 `DEEPINFRA_API_KEY`，沒有的話它只會印出缺什麼，然後結束。另外兩把是選用的：

| 少了什麼 | `make loop` 還做什麼 | 不做什麼 |
| --- | --- | --- |
| `LANGSMITH_API_KEY` | 用後台審核的結果建立案例並往前推 | 不匯入、不抄回 LangSmith，不寫 `kb_fix_status`，案例沒有 trace 連結 |
| `GITHUB_TOKEN` | 每個審核都建立案例。A 類不需要 GitHub，照樣起草問答、等核准、確認 index、驗證 | B 類不開 PR，C、D、E 不開 issue，回歸題目不開 PR。這些案例停在「已確認」，後台會寫明在等 token，補上 token 後下一次執行就會繼續 |

`make loop` 沒有設定 `GITHUB_TOKEN` 時會改用 `gh auth token`，所以在登入過 `gh` 的機器上它會真的開 PR 與 issue。`make worker` 啟動的 worker 每十分鐘跑同一件事，後台送出審核時也會馬上跑那一個案例，但 worker 只讀環境變數裡的 `GITHUB_TOKEN`，不會用 `gh` 的登入。

`make loop` 結束時印出四個數字：失敗類型分布、待審積壓（已標記、尚未審核）、從被標記到 `verified` 的天數、再發率（修好的來源之後又被標記的比例）。

### 回歸題目

每個確認答錯的案例都會變成 `evals/regression/` 底下的一個檔案，欄位和 `evals/golden.yaml` 相容，題目是改寫過的標準問法，不是顧客的原話。B 類的題目和文件修正放在同一個 PR，其他類型每次執行合開一個 PR。

`make eval-retrieval` 會一起讀這些題目，但只有 `evals/retrieval_baseline.json` 的 `pinned` 清單裡的題目會擋 CI。新加入的題目只會列出結果。修正上線之後執行 `make eval-retrieval-baseline`，把它們釘進清單，之後退步就會擋下來。

`sim/planted_failures.yaml` 只記錄當初埋了什麼錯。某個錯修掉了沒有，是在執行當下看文件裡還有沒有那句錯的話，所以修掉一個不會讓測試或 `make eval-agent` 失敗。

## 模擬顧客

這個專案沒有真實使用者。偵測、審核、修正三個階段需要流量才有東西可看，所以流量是模擬的，而且是故意的：`sim/` 裡的模擬顧客像瀏覽器一樣，透過公開的 HTTP API（`POST /api/chat`、`/api/feedback`、`/api/escalate`）和客服對話。它不 import agent，也不碰資料庫，所以同一支程式可以打本機，也可以打部署好的環境。

```
make sim-plan
make sim
```

`make sim-plan` 只印出這次會跑哪些對話、最多幾輪，不送任何請求，也不呼叫模型。`make sim` 先印同一份計畫，再實際執行。

| 變數 | 預設 | 用途 |
| --- | --- | --- |
| `BASE_URL` | `http://localhost:8000` | API 的位址 |
| `TURNS` | `10` | 這次最多幾輪對話。不帶這個變數直接執行程式時上限是 30 |
| `SEED` | `1` | 同一個 seed 會排出同一份計畫 |
| `ONLY` | 空 | 只跑指定的情境，用逗號分隔，例如 `ONLY=B07,A03` |
| `VERBATIM` | 空 | 設成 `1` 時顧客的訊息照情境原文送出，不呼叫顧客模型 |
| `NO_TRUTH_CHECK` | 空 | 設成 `1` 時不比對標準答案，也就不會有倒讚 |
| `SIMULATE_REVIEW` | 空 | 設成 `1` 時開啟模擬審核，見下面的說明 |

### 一次執行會用掉多少 trace

一輪對話就是一個 LangSmith trace。`make sim` 與 `make sim-plan` 開頭都會印出「這次最多產生幾個 trace」，這個數字不會超過 `TURNS`。預設的 `make sim` 最多 10 個。模擬顧客自己呼叫的兩個模型不經過 LangSmith，不算 trace。伺服器沒有設定 `LANGSMITH_API_KEY` 時不會有 trace，對話與回饋照常運作。

### 情境從哪裡來

情境都是 repo 裡的資料，不是模型臨場發明的：

| 種類 | 來源 | 預期 |
| --- | --- | --- |
| 內容錯誤 | `sim/planted_failures.yaml` 的 `content_errors`。文件裡已經沒有那句錯話的項目會自動跳過，判斷方式和測試相同 | 客服照著錯的文件回答，失敗類型 B |
| 知識缺口 | 同一個檔案的 `knowledge_gaps` | 客服查不到而拒答，失敗類型 A |
| 一般問題、產品與庫存、缺貨、大量採購、超出範圍 | `sim/scenarios.yaml` | 答得出來，或該拒答的有拒答 |

大量採購的情境會在第二輪留下聯絡方式。那組資料寫在 `sim/scenarios.yaml`，一看就知道是假的。

### 顧客怎麼講話、怎麼反應

- 顧客模型（預設 `google/gemini-2.5-flash`）把情境的問題改寫成台灣顧客會打的口語訊息。它和客服的主模型不同家，而且只看得到「想問什麼」，看不到標準答案，所以不會把答案漏進問題裡。
- 另一個模型（預設和評審同一個）比對客服的回答與標準答案，只回答一致或不一致。這一步是在代替「剛好知道正確答案的顧客」：知識庫本身寫錯時，三個 LLM 評審都會通過，只有顧客倒讚才會讓這種錯被看見。
- 顧客的反應照下面的機率決定。每段對話的骰子在開始前就用 seed 擲好，所以計畫印得出這段對話最多幾輪。

| 情況 | 反應 | 預設機率 | 參數 |
| --- | --- | --- | --- |
| 回答和標準答案不一致 | 倒讚並留一句短評 | 0.7 | `--thumbs-down` |
| 客服拒答 | 換個說法再問一次 | 0.4 | `--rephrase` |
| 客服拒答 | 按轉真人 | 0.3 | `--escalate` |
| 客服拒答 | 什麼都不做就離開 | 剩下的 0.3 | |
| 重問之後還是拒答 | 按轉真人 | 一定 | |
| 回答正確 | 按讚 | 0.2 | `--thumbs-up` |
| 情境有準備接續的問題 | 多問一輪，例如「那筆電呢？」 | 0.35 | `--follow-up` |

要改機率或模型時直接執行 `PYTHONPATH=sim:evals uv run python -m sales_sim --help` 看全部參數。

### 上限

- 輪數上限（`TURNS`）與對話數上限。超過上限的對話在排計畫時就不排進去。
- 每分鐘最多 15 個聊天請求，低於 API 每個位址每分鐘 20 個的限制。收到 HTTP 429 時照 `Retry-After` 等待後重送，連續四次都是 429 就停止。
- 時間上限，預設 900 秒。
- 每次執行在 `sim/output/` 寫一份 JSON 報告並印出摘要：跑了哪些情境、幾輪、預期的失敗類型實際出現幾個、送出哪些反應、幾輪會被送審、幾個 trace、模擬顧客自己的模型呼叫次數與花費。`sim/output/` 不進 git，裡面的電話與 email 已遮蔽。

模擬顧客打的字在系統裡和真的顧客文字一樣處理：送進 trace 前照樣遮蔽，機器人開的 PR 與 issue 照樣不寫顧客的原話。

### 模擬審核

人工審核是在後台的「待審核」頁填四個欄位。示範時如果不想自己填，可以加上 `SIMULATE_REVIEW=1`。預設是關的。

```
make sim SIMULATE_REVIEW=1
```

開啟後，對話全部結束時模擬顧客會等 45 秒讓評審跑完，再做這件事：

- 只看**這一次執行自己製造的 run**，而且只看其中被系統標上 `needs_review` 的。
- 只審有標準答案的情境，也就是埋錯清單裡的題目。其他 run 留給人審。
- 把 `is_wrong`、`failure_type`、`correction`、`expected_doc` 寫成 LangSmith 的 feedback，格式和人在 LangSmith 標註佇列填的一樣。`make loop` 會把它匯入 `reviews` 表，來源記為模擬器。
- 客服其實答對時（例如那個錯已經修掉了），`is_wrong` 寫「否」。
- 無法用埋錯清單佐證的不寫。例如回答和標準答案不一致，卻沒有引用那份埋了錯的文件。
- 同一段對話重問了兩次也只寫一筆，避免同一個缺口變成兩個案例。
- 每一筆都帶著以「模擬審核」開頭的註記，寫明是模擬器寫的、不是人審的，以及依據埋錯清單的哪一項。

它不會做的事：不合併 PR，不核准問答，不審別人的 run。`make loop` 匯入帶有這個註記的審核時，會記下這是模擬審核，不會記成任何人審的。後台的案例列表與案例頁會顯示「模擬審核」標記，機器人開的修正 PR 與 issue 的第一段也會寫明審核結果來自模擬器。

模擬審核是寫在 LangSmith 上的，所以伺服器沒有開 tracing 時這一步沒有地方可以寫，會印出一行說明然後正常結束。這時被標記的對話仍然在後台的「待審核」頁，可以自己審。

### 從空的環境到驗證完成的完整示範

前六個指令各自的作用寫在「本機啟動」一節。`make api`、`make worker`、`make web` 各占一個終端機。第一次開後台之前還要執行 `make admin-env`，見「後台」一節。

```
make up
make migrate seed reindex
make langsmith-setup
make api
make worker
make web
make sim-plan TURNS=20 SEED=7
make sim TURNS=20 SEED=7 SIMULATE_REVIEW=1
make loop
```

| 步驟 | 做什麼 | 誰做 |
| --- | --- | --- |
| `make sim-plan TURNS=20 SEED=7` | 先看這次會跑哪些情境、最多幾個 trace，不送請求 | 你或 Claude |
| `make sim TURNS=20 SEED=7 SIMULATE_REVIEW=1` | 模擬顧客實際對話、倒讚、轉真人，結束後寫入模擬審核 | 你或 Claude |
| 開 `http://localhost:3000/admin/reviews` | 看還有哪些被標記的對話沒審，逐筆判定有沒有答錯、是哪一類、正確答案是什麼。也可以按「抽查一筆」看一筆沒被標記的對話 | **只有你** |
| `make loop` | 匯入模擬審核，建立案例。A 類起草問答，B 類在 GitHub 開修正 PR | 你或 Claude |
| 在 GitHub 看過並合併修正 PR | 決定文件要不要照這樣改 | **只有你** |
| 在後台的問答頁按核准，或執行 `make qa-approve ID=<id> BY=<你的帳號>` | 決定這筆問答要不要上線 | **只有你** |
| `git checkout main && git pull`，再 `make reindex` | 把合併後的文件寫進 index | 你或 Claude |
| `make loop` | 確認 index 已更新，重問一次客服，通過就把案例標成 `verified` | 你或 Claude |
| 開 `http://localhost:3000/admin/cases` | 看每個案例的時間軸與「模擬審核」標記 | 你 |

不加 `SIMULATE_REVIEW=1` 時，所有被標記的對話都由你在後台的「待審核」頁審。在後台送出後 worker 會馬上處理那個案例，不必另外執行 `make loop`。

`make langsmith-setup` 只在有設定 `LANGSMITH_API_KEY` 時需要。沒有 LangSmith 時跳過它，也不能用 `SIMULATE_REVIEW=1`，其餘步驟不變。

`make loop` 少了 `GITHUB_TOKEN` 時仍然會建立案例，A 類照常進行，B、C、D、E 類停在「已確認」等 token。

## 後台

`/admin` 是審核被標記的答案、看修正迴圈進度與核准問答的地方，只有允許名單內的 GitHub 帳號進得去。聊天頁不受影響，仍然不用登入。

| 頁面 | 內容 |
| --- | --- |
| 總覽 | 失敗類型分布、待審積壓、修正前置時間、再發率、各狀態的案例數與目前的 `index_version`。每個數字都寫明是從幾個案例算出來的 |
| 待審核 | 被標記、還沒審的對話，最舊的在前面，每筆寫明被標記的原因。筆數和總覽的待審積壓是同一個數字。點進去審核 |
| 案例 | 每個案例的失敗類型、狀態、停在這個狀態多久、下一步由誰做，以及審核是在哪裡做的、誰審的。點進去是時間軸、審核者的正確答案、修正的 PR 或 issue、驗證結果、回歸閘門、trace 連結與「再審一次」 |
| 問答 | 草稿、已核准與已下架的問答。草稿會列出起草時找到的相近內容 |

### 審核

審核在「待審核」頁做，不必離開後台。點進一筆會看到顧客的問題、客服的答案、被標記的原因、三個評審各自的判定與理由。答案依據的工具內容（知識庫段落與它的文件、產品資料）與同一段對話先前的訊息預設收合，點一下展開。

表單是四個欄位：

| 欄位 | 規則 |
| --- | --- |
| 有沒有答錯 | 必填。選「沒有答錯」就結束，這一筆離開待審核清單，紀錄留著當評審誤判的校準資料 |
| 失敗類型 | 答錯時必填。A 到 E 各有一句定義，頁面上附判定順序的五個問題 |
| 正確答案 | A 與 B 必填，因為修正是照它起草的。C、D、E 選填 |
| 應該被撈到的文件 | 選填。會列出這一輪撈到的文件供選，也可以自己輸入 |

分不出 A 還是 C 時，填好正確答案後按「查知識庫有沒有這個答案」。它拿正確答案去知識庫找最接近的段落：段落裡有這個答案就是 C（知識庫有，檢索沒撈到），沒有就是 A（知識庫沒有）。相似度高不代表有答案，要看內容。它只列出段落，不會替你選。

送出後頁面會寫案例去了哪裡，並給下一筆的連結。審核人記的是登入的 GitHub 帳號，畫面上沒有欄位可以改。

**抽查。** 知識庫本身寫錯時，答案忠實引用了錯的內容，三個評審都會通過，這一輪不會被標記。除了顧客倒讚，只有人工抽看才找得到。「抽查一筆」會從最近 50 筆沒被標記、也沒被審過的對話裡隨機挑一筆，用同一張表單審。審過的不會再被抽到，案例上會註明來自抽查。

**LangSmith 的佇列還有什麼用。** 有設定 LangSmith 時，被標記的對話仍然會進 LangSmith 的「待審核」佇列，在那裡審也可以，`make loop` 會把結果匯入。兩邊都審了就以最晚的那一筆為準。在後台審過的會從 LangSmith 的佇列移除，審核結果也會寫回那個 run，所以 LangSmith 的 trace 與圖表上仍然看得到人的判定。總覽頁在有設定 LangSmith 時會顯示佇列的連結，不必等到有第一個案例。

**這個功能上線前的資料。** 之前就被標記的對話，倒讚、重問、轉真人這三種原因當時只寫在 LangSmith，後台會顯示「原因未記錄」。評審沒過與拒答的原因會從既有資料補上。工具內容是從這一版才開始存的，更早的對話要看 trace。

在問答頁按「核准」和執行 `make qa-approve` 是同一件事，按「下架」和執行 `make qa-retire` 是同一件事，index 也會同步更新。核准人記的是登入的 GitHub 帳號，畫面上沒有欄位可以改。

### 本機第一次設定

```
make admin-env
```

這個指令用 `gh` 查你的 GitHub 帳號名稱與數字 id，然後做三件事：

- 在 `.env` 補上 `ADMIN_SERVICE_TOKEN`。這是網頁呼叫 API 後台路徑用的憑證。
- 在 `apps/web/.env.local` 寫入同一個 `ADMIN_SERVICE_TOKEN`、新產生的 `AUTH_SECRET`、允許名單 `ADMIN_GITHUB_USERS`、開發用登入的帳號 `ADMIN_DEV_LOGIN`。
- 把舊的 `ADMIN_GITHUB_LOGINS` 那一行刪掉。

它不會印出任何金鑰。已經有值的項目不會被覆蓋，所以可以重複執行。兩個檔案都不會進 git。要替別人產生名單項目時用 `make admin-env LOGIN=<對方的帳號>`。

做完之後重新啟動 `make api` 與 `make web`，再開 `http://localhost:3000/admin`。

還沒有建立 GitHub OAuth App 時，登入頁會出現「開發用登入」的按鈕，按下去就以 `ADMIN_DEV_LOGIN` 寫的帳號登入，畫面右上角會一直標示這是開發用登入。

開發用登入有三個條件，少一個就不存在：

- 只在 `make web`（`next dev`）出現。`next build` 的產物在 build 當下就把這個功能關掉了，執行時不管 `NODE_ENV` 設成什麼都打不開。
- `ADMIN_DEV_LOGIN` 的帳號要在 `ADMIN_GITHUB_USERS` 裡。
- 允許名單的格式要正確。

### 允許名單

`ADMIN_GITHUB_USERS` 的每一項是 `帳號:數字id`，多人用逗號分隔。例如 `octocat:583231`。

登入時，GitHub 回報的帳號名稱與數字 id 兩個都要和名單裡的同一項相符。只比對名稱不夠：GitHub 帳號可以改名，改掉之後別人可以註冊同一個名稱。數字 id 不會變。

查自己的那一項：

```
gh api user --jq '"\(.login):\(.id)"'
```

名單只要有一項格式不對，整份名單就作廢，後台對所有人關閉，登入頁會說是第幾項寫錯。這是故意的：寫錯時寧可沒有人進得去，也不要悄悄略過那一項。舊的 `ADMIN_GITHUB_LOGINS` 已經不讀了，還留著的話也會讓後台關閉，提醒你改掉。

### 環境變數

| 變數 | 放哪裡 | 用途 |
| --- | --- | --- |
| `ADMIN_SERVICE_TOKEN` | API 與網頁兩邊，值要相同，至少 32 個字元 | 網頁的伺服器端呼叫 API 的後台路徑時帶的憑證。API 沒設定時，後台路徑一律回 503 |
| `AUTH_SECRET` | 網頁 | 簽登入 cookie 用的金鑰。用 `openssl rand -hex 32` 產生 |
| `ADMIN_GITHUB_USERS` | 網頁 | 允許進後台的人，格式見上一節。留空就沒有人進得去 |
| `AUTH_GITHUB_ID`、`AUTH_GITHUB_SECRET` | 網頁 | GitHub OAuth App 的 client ID 與 client secret |
| `AUTH_URL` | 網頁，只有正式環境需要 | 網站對外的網址，`https://sales.weiii576.com` |
| `ADMIN_DEV_LOGIN` | 網頁，只在本機 | 開發用登入的帳號 |
| `API_ORIGIN` | 網頁 | API 的位址，預設 `http://localhost:8000` |
| `LANGSMITH_ENDPOINT` | 網頁，和 API 用同一個值 | 用來判斷哪個網域是 LangSmith。預設 `https://aws.api.smith.langchain.com` |

本機的網頁變數放在 `apps/web/.env.local`，API 的放在專案根目錄的 `.env`。`apps/web/.env.example` 列出網頁用到的每一個變數。

在 AWS 上這些值的來源寫在 [`infra/README.md`](infra/README.md)。`AUTH_SECRET` 與 `ADMIN_SERVICE_TOKEN` 由 Terraform 產生，其餘三個登入設定用 `make aws-secret-set` 寫入。

### 建立 GitHub OAuth App

GitHub 的 OAuth App 只能填一個 callback URL，所以要建兩個 App：本機一個，正式環境一個。

| | 本機的 App | 正式環境的 App |
| --- | --- | --- |
| Homepage URL | `http://localhost:3000` | `https://sales.weiii576.com` |
| Authorization callback URL | `http://localhost:3000/admin/auth/callback/github` | `https://sales.weiii576.com/admin/auth/callback/github` |
| client ID 與 secret 放哪裡 | `apps/web/.env.local` 的 `AUTH_GITHUB_ID`、`AUTH_GITHUB_SECRET` | `make aws-secret-set NAME=AUTH_GITHUB_ID` 與 `NAME=AUTH_GITHUB_SECRET` |

兩個 App 的步驟相同：

1. 到 GitHub 的 Settings → Developer settings → OAuth Apps，按 New OAuth App。
2. 照上表填 Homepage URL 與 Authorization callback URL。callback URL 要一字不差。
3. 不要勾 Enable Device Flow，按 Register application。
4. 在 App 的頁面按 Generate a new client secret。這個值只會顯示一次。
5. 把 Client ID 與 client secret 放到上表寫的地方。
6. 確認 `ADMIN_GITHUB_USERS` 有你的那一項。
7. 重新啟動網頁，登入頁會出現「用 GitHub 登入」。本機可以把 `ADMIN_DEV_LOGIN` 那一行刪掉。

登入只讀取 GitHub 帳號的基本資料，用來比對允許名單。不需要任何 repo 權限。

### 存取控制怎麼分工

- 瀏覽器只連網頁自己的網域。`/admin` 底下每個請求都先檢查登入狀態與允許名單，沒通過就導向登入頁，改資料的請求直接回 401 或 403。
- 後台的資料由 Next.js 的伺服器端向 API 拿。API 的後台路徑全部在 `/internal/admin/` 底下，要帶 `ADMIN_SERVICE_TOKEN` 才會回應。瀏覽器拿不到這個憑證，也不會直接呼叫這些路徑。
- API 另外拒絕任何經過 proxy 的後台請求。請求只要帶有 `X-Forwarded-For` 這類 proxy 會加的 header，就回 404，不看 token。load balancer 轉送的請求一定帶著這些 header，外面的人拿不掉。Next.js 的伺服器端是直接連 API，不帶這些 header。
- 對外的 load balancer 只把 `/api/chat`、`/api/feedback`、`/api/escalate` 轉給 API，`/internal/` 開頭的路徑由它自己回 404。
- 登入用的路徑在 `/admin/auth/` 底下，不在 `/api/` 底下，所以把 `/api/*` 轉給 API 的規則不會攔走它。
- 核准與下架走 Next.js 的 server action，只接受 POST，並且會比對請求的來源網域。登入 cookie 是 `SameSite=Lax`。
- API 回給後台的文字會先遮蔽電話與 email。
- 後台只把 `https://` 開頭、而且網域是 `github.com` 或 LangSmith 的網址做成連結。其他的一律當成純文字顯示。

### 後台的資料格式

`contracts/admin/` 放的是 API 後台路徑實際回傳的 JSON，由 `apps/api/tests/test_admin_api.py` 產生。前端測試用 `apps/web/lib/admin/schema.ts` 的 zod schema 解析同一批檔案。任何一邊改了欄位而另一邊沒改，測試會失敗。刻意改了格式之後，執行 `make admin-fixtures` 重新產生，再一起 commit。

## 部署到 AWS

`make images` 建出 web、api、worker 三個 container image。`infra/` 用 Terraform 把它們放上 ECS Fargate，前面是 Application Load Balancer，資料庫是 RDS PostgreSQL。

```
make aws-up
make aws-down
```

這個環境不常駐，只在示範時開。`make aws-down` 會先把資料庫 dump 到 S3 再拆掉環境，`make aws-up` 會還原它。第一次部署的完整步驟、設計決定、費用估計都在 [`infra/README.md`](infra/README.md)。

### 自動部署

環境開著的時候，commit 一進 `main` 就會自動部署，不用再動手。`.github/workflows/deploy.yml` 依序做這些事：建三個 image 並推上 ECR、用新 image 跑資料庫 migration、把三個 service 換成新 image 並等它們穩定、讓 index 和知識庫與已核准的問答一致、最後從外面打幾個請求檢查。

這把迴圈接起來了：你合併一個知識庫修正的 PR，修正被部署、被寫進 index，worker 的修正迴圈接著驗證它。合併與核准仍然只有你能做。

環境關著的時候，workflow 查到環境不在就結束，十幾秒，不建任何東西，也不算失敗。

| 想做的事 | 指令 |
| --- | --- |
| 手動部署目前的 commit | `make aws-deploy`，或在 GitHub 的 Actions 頁執行 `deploy` |
| 看線上是哪一版 | `make aws-live` |
| 看環境開著沒 | `make aws-environment` |

部署失敗時 ECS 會讓舊版繼續服務。migration 不會自動退回，所以每個 migration 都要讓上一版程式還能跑。只要設定一次的步驟、每一步失敗時怎麼處理、migration 的限制，都在 [`infra/README.md`](infra/README.md) 的「自動部署」一節。
