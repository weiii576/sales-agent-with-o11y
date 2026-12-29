# 偵測與送審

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
