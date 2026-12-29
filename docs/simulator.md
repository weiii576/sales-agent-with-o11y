# 模擬顧客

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

## 一次執行會用掉多少 trace

一輪對話就是一個 LangSmith trace。`make sim` 與 `make sim-plan` 開頭都會印出「這次最多產生幾個 trace」，這個數字不會超過 `TURNS`。預設的 `make sim` 最多 10 個。模擬顧客自己呼叫的兩個模型不經過 LangSmith，不算 trace。伺服器沒有設定 `LANGSMITH_API_KEY` 時不會有 trace，對話與回饋照常運作。

## 情境從哪裡來

情境都是 repo 裡的資料，不是模型臨場發明的：

| 種類 | 來源 | 預期 |
| --- | --- | --- |
| 內容錯誤 | `sim/planted_failures.yaml` 的 `content_errors`。文件裡已經沒有那句錯話的項目會自動跳過，判斷方式和測試相同 | 客服照著錯的文件回答，失敗類型 B |
| 知識缺口 | 同一個檔案的 `knowledge_gaps` | 客服查不到而拒答，失敗類型 A |
| 一般問題、產品與庫存、缺貨、大量採購、超出範圍 | `sim/scenarios.yaml` | 答得出來，或該拒答的有拒答 |

大量採購的情境會在第二輪留下聯絡方式。那組資料寫在 `sim/scenarios.yaml`，一看就知道是假的。

## 顧客怎麼講話、怎麼反應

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

## 上限

- 輪數上限（`TURNS`）與對話數上限。超過上限的對話在排計畫時就不排進去。
- 每分鐘最多 15 個聊天請求，低於 API 每個位址每分鐘 20 個的限制。收到 HTTP 429 時照 `Retry-After` 等待後重送，連續四次都是 429 就停止。
- 時間上限，預設 900 秒。
- 每次執行在 `sim/output/` 寫一份 JSON 報告並印出摘要：跑了哪些情境、幾輪、預期的失敗類型實際出現幾個、送出哪些反應、幾輪會被送審、幾個 trace、模擬顧客自己的模型呼叫次數與花費。`sim/output/` 不進 git，裡面的電話與 email 已遮蔽。

模擬顧客打的字在系統裡和真的顧客文字一樣處理：送進 trace 前照樣遮蔽，機器人開的 PR 與 issue 照樣不寫顧客的原話。

## 模擬審核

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

## 從空的環境到驗證完成的完整示範

前六個指令各自的作用寫在 [README](../README.md) 的「指令」一節。`make api`、`make worker`、`make web` 各占一個終端機。第一次開後台之前還要執行 `make admin-env`，見 [後台](admin.md)。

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
