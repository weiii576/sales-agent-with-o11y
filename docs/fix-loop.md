# 修正迴圈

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

## 核准問答

```
make qa-list STATUS=draft
make qa-approve ID=<問答的 id> BY=<你的 GitHub 帳號>
make qa-retire ID=<問答的 id>
```

`make qa-list` 列出問答與每筆草稿的可能重複內容。`make qa-approve` 把草稿改成已核准，並只把這一筆問答寫進索引。`make qa-retire` 把問答下架，並從索引刪掉它。

### 核准前的檢索檢查

問答不經過 GitHub，CI 看不到它，所以核准的當下會先檢查一次。在後台按核准和執行 `make qa-approve` 都一樣。

檢查對 `evals/golden.yaml` 與 `evals/regression/` 裡有預期文件的每一題做兩次排序：一次用現在的 index，一次假設這筆草稿也在 index 裡。兩次用的是線上檢索同一套排序規則。草稿還沒有寫進 index，比的是模擬出來的結果。

| 結果 | 會怎樣 |
| --- | --- |
| 沒有任何一題變差 | 核准，寫進 index |
| 有題目的正確文件從第一名掉下來，或掉出結果 | 拒絕核准，列出是哪幾題、名次怎麼變。草稿維持草稿，index 不動 |
| 檢查用的模型呼叫失敗 | 拒絕核准，說明是檢查跑不起來，不算退步。草稿維持草稿，再按一次即可 |

被拒絕之後能做的是改寫草稿的問法或答案、下架它，或先處理被它影響的那一題。沒有略過檢查的按鈕。

一次檢查要打約 250 次模型 API（85 題，每題一次 embedding、兩次 rerank），實測約 50 秒。要關掉它，設 `APPROVAL_RUNS_RETRIEVAL_CHECK=false`。找不到 `evals/golden.yaml` 時也不會檢查，啟動時的 log 會寫明。

檢查假設草稿一定會進入向量檢索的前 30 名候選，所以它偏嚴：可能擋下一筆實際上排不進候選的草稿，不會放過一筆會搶名次的草稿。它只看檢索的名次，不看 agent 最後的答案，那一部分仍然由 `make loop` 的回歸閘門負責。

## 合併文件修正之後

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

## 回歸題目

每個確認答錯的案例都會變成 `evals/regression/` 底下的一個檔案，欄位和 `evals/golden.yaml` 相容，題目是改寫過的標準問法，不是顧客的原話。B 類的題目和文件修正放在同一個 PR，其他類型每次執行合開一個 PR。

`make eval-retrieval` 會一起讀這些題目，但只有 `evals/retrieval_baseline.json` 的 `pinned` 清單裡的題目會擋 CI。新加入的題目只會列出結果。修正上線之後執行 `make eval-retrieval-baseline`，把它們釘進清單，之後退步就會擋下來。

`sim/planted_failures.yaml` 只記錄當初埋了什麼錯。某個錯修掉了沒有，是在執行當下看文件裡還有沒有那句錯的話，所以修掉一個不會讓測試或 `make eval-agent` 失敗。
