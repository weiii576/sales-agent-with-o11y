# sales-agent-with-o11y

繁體中文的 3C 電商銷售客服，示範 RAG 的 closed-loop feedback：從 trace 偵測答錯的案例，人工審核，修正知識庫，增量 reindex，再用 eval 驗證。

## 示範影片

![修正迴圈走一圈：顧客問了知識庫沒有的問題，審核後補上問答，再問一次就答得出來](docs/demo/closed-loop.gif)

不到一分鐘，沒有聲音。比較清楚的版本是 [`docs/demo/closed-loop.mp4`](docs/demo/closed-loop.mp4)。

| 步驟 | 畫面 |
| --- | --- |
| 1 到 2 | 顧客問「買來送人的，可以幫忙包裝嗎？」。知識庫沒有這項資料，客服說查不到，顧客按倒讚 |
| 3 到 4 | 後台的待審核頁出現這輪對話。審核者判定為 A 類知識缺口，寫下正確答案 |
| 5 到 6 | worker 依審核結果起草問答。人工核准後才寫進 index |
| 7 到 8 | `make loop` 重問同一題，答對了就把案例標成已驗證，之後才跑兩個回歸閘門 |
| 9 到 10 | 同一個問題再問一次，客服答得出來，並引用剛核准的問答 |

影片是在本機錄的：Docker Compose 的資料庫從空的開始，模型呼叫是真的，沒有接 LangSmith，也沒有給 GitHub token。後台用開發用登入進去。

影片和實際操作不同的地方：

- 剪掉了等待：倒讚之後等評審跑完的 30 秒、`make loop` 執行的兩分多鐘，以及畫面靜止超過 2 秒的部分。實際走完一圈約五分鐘。
- 第 7 步的終端機畫面，是把那次 `make loop` 的實際輸出重新排上去的，案例編號只留前八碼。
- 畫面下方的說明列與游標圓點是錄影時加的，不是產品的一部分。

## 流程

```mermaid
flowchart TD
    ask["顧客在聊天頁提問"] --> answer["agent 回答<br/>查知識庫、查產品、留聯絡方式"]
    answer --> flagged{"這一輪被標記了嗎"}
    flagged -- "沒有" --> done["結束"]
    flagged -- "倒讚、重問、轉真人、拒答<br/>或 LLM 評審沒過" --> queue["後台的待審核頁"]
    queue --> review["人審核<br/>有沒有答錯、哪一類、正確答案"]
    review -- "沒有答錯" --> done
    review -- "A 知識缺口" --> draft["worker 起草問答"]
    review -- "B 內容錯誤" --> pull["機器人開文件修正 PR"]
    review -- "C D E 工程問題" --> issue["機器人開 issue"]
    draft --> approve["人核准問答"]
    pull --> merge["人合併 PR"]
    approve --> index["寫進 index"]
    merge --> index
    index --> verify["make loop<br/>重問同一題"]
    verify -- "答對" --> verified["已驗證<br/>下次問就答得出來"]
    verify -- "答錯" --> review
    verified --> gates["跑兩個回歸閘門<br/>結果記在案例上"]
    gates -- "別的題目退步了" --> decide["人決定調整或下架這次修正"]

    classDef human stroke-width:3px
    class review,approve,merge,decide human
```

粗框的步驟只有人能做：審核、核准問答、合併 PR，以及閘門退步時決定怎麼辦。其餘由 API、worker 與 `make loop` 完成。

順序要看清楚：**已驗證在前，回歸閘門在後。** 已驗證只代表「這一題重問之後答對了」。回歸閘門接著檢查這次修正有沒有害別的題目變差，結果記在案例上。閘門沒過不會把案例退回，也不會自動撤掉修正，修正這時已經在 index 裡。後台會把案例列為等人處理。

### 五種失敗類型

審核者判定答錯時，要選它錯在哪一類。類型決定修正走哪一條路。

| 類型 | 意思 | 怎麼修 | 誰放行 |
| --- | --- | --- | --- |
| A 知識缺口 | 知識庫沒有這個資訊 | worker 把審核者寫的正確答案起草成一筆問答 | 人核准問答 |
| B 內容錯誤 | 有撈到文件，但文件本身寫錯或過時 | 機器人對原文件開修正 PR | 人合併 PR |
| C 檢索失誤 | 知識庫有這個資訊，但沒被撈出來 | 機器人開 issue。要改切塊、查詢改寫或補問法 | 不改知識庫 |
| D 生成錯誤 | 撈到的內容正確，模型仍然答錯 | 機器人開 issue。要改 prompt 或模型 | 不改知識庫 |
| E 超出範圍 | 這題本來就該拒答 | 機器人開 issue。要改 prompt 或護欄 | 不改知識庫 |

只有 A 與 B 會改到 index。

A 與 B 上線的路不一樣，被檢查的時間點也不一樣：

| | A 問答 | B 文件 |
| --- | --- | --- |
| 修正存在哪裡 | 資料庫的 `qa_entries` 表 | git 裡的 `kb/` |
| 人怎麼放行 | 在後台按核准 | 在 GitHub 合併 PR |
| 什麼時候進 index | 按下核准的當下 | 合併之後執行 `make reindex` |
| 上線前有沒有跑 eval | **沒有**。問答不經過 GitHub，CI 看不到它 | 有。PR 改到 `kb/`，CI 會跑 `retrieval-eval` 與 `agent-eval` |
| 上線後有沒有跑 eval | 有。`make loop` 的回歸閘門 | 有。`make loop` 的回歸閘門 |

所以回歸閘門對 B 是第二道檢查，對 A 是唯一的一道，而且是事後的：一筆問答害別的題目變差時，它已經在線上了。

### 增量 reindex

知識庫文件（`kb/`）和已核准的問答進 index，走的是同一支程式。`make reindex`、在後台核准或下架問答、`make qa-approve`、`make qa-retire` 都呼叫它。

它每次做四件事：

1. 把 `kb/` 的每份文件和每筆已核准的問答切成段落，算出現在「應該有」哪些段落。
2. 每個段落的編號是由來源路徑、內容與 embedding 模型算出的雜湊，所以這三樣沒變，編號就不變。拿這份清單和 index 裡現有的編號比對。
3. 只有 index 裡沒有的段落才送去算 embedding 並寫入。index 裡多出來的段落刪掉。兩邊都有的不動，也不花 API 費用。
4. 新增與刪除在同一個 transaction 裡完成。有變動時 `index_version` 加一，沒有變動就不加。

所以改一份文件只會重算那份文件裡改到的段落，核准一筆問答只會新增那筆問答的段落。文件被刪除或改名、問答被下架，也是同一次比對處理掉的。

`make reindex` 印出的一行就是這次的結果。第一次建 index 是 `index_version=1 added=246 removed=0 kept=0`。什麼都沒改再跑一次，`added` 與 `removed` 都是 0，`index_version` 不變。換 embedding 模型時每個編號都會變，等於全部重建。

### 每個階段的細節

| 階段 | 細節 |
| --- | --- |
| 偵測與送審 | [`docs/detection.md`](docs/detection.md) |
| 審核、後台、登入設定 | [`docs/admin.md`](docs/admin.md) |
| 修正、驗證、回歸題目 | [`docs/fix-loop.md`](docs/fix-loop.md) |
| 模擬顧客與完整示範的步驟 | [`docs/simulator.md`](docs/simulator.md) |
| AWS 與自動部署 | [`docs/deploy.md`](docs/deploy.md)、[`infra/README.md`](infra/README.md) |

## 指令

需要 Docker、uv、Node 24 與 pnpm。把 `.env.example` 複製成 `.env` 並填入金鑰。只有 `DEEPINFRA_API_KEY` 是必要的。

### 第一次啟動

```
make up
make migrate seed reindex
make admin-env
make api
make worker
make web
```

`make api`、`make worker`、`make web` 各占一個終端機。聊天頁在 `http://localhost:3000`，後台在 `http://localhost:3000/admin`。

| 指令 | 做什麼 |
| --- | --- |
| `make up`、`make down` | 啟動、停止 Docker Compose 的 Postgres |
| `make migrate` | 套用資料庫 migration |
| `make seed` | 放入 30 個產品 |
| `make reindex` | 把 `kb/` 與已核准的問答寫進 index |
| `make admin-env` | 產生後台登入需要的設定，只要跑一次 |
| `make langsmith-setup` | 建立 LangSmith 的標註佇列。有設定 `LANGSMITH_API_KEY` 才需要 |
| `make api` | FastAPI，port 8000 |
| `make worker` | 背景 worker：LLM 評審、起草修正 |
| `make web` | 聊天頁與後台，port 3000 |
| `make db-shell` | 進資料庫的 psql |

### 跑迴圈

| 指令 | 做什麼 |
| --- | --- |
| `make sim-plan` | 印出模擬顧客這次會跑哪些對話，不送請求 |
| `make sim` | 模擬顧客實際對話、倒讚、轉真人 |
| `make loop` | 把每個案例推到它能到的地方：起草、確認 index、驗證、跑回歸閘門 |
| `make qa-list STATUS=draft` | 列出問答草稿 |
| `make qa-approve ID=<id> BY=<帳號>` | 核准一筆問答並寫進 index |
| `make qa-retire ID=<id>` | 下架一筆問答並從 index 移除 |

`make loop` 在登入過 `gh` 的機器上會真的開 PR 與 issue。細節在 [`docs/fix-loop.md`](docs/fix-loop.md)。

### 檢查與評估

| 指令 | 做什麼 |
| --- | --- |
| `make check` | Python 的 lint、型別檢查、測試 |
| `make web-check` | 網頁的 lint、型別檢查、測試、build |
| `make fmt` | 自動修正 Python 的格式 |
| `make eval-retrieval` | 檢索對 84 題題庫的分數，退步就失敗 |
| `make eval-agent` | agent 對 37 段對話的分數，退步就失敗 |
| `make eval-judges` | LLM 評審與人工標記的一致率 |
| `make secrets-scan` | 用 gitleaks 掃目前的檔案 |
| `make hooks` | 安裝 pre-commit hook |

三個 eval 都要打模型 API。改了分數的基準之後，用對應的 `-baseline` 指令重寫基準檔，例如 `make eval-retrieval-baseline`。

### 前後端共用的範例檔

| 指令 | 做什麼 |
| --- | --- |
| `make sse-fixtures` | 重新產生 `contracts/chat-sse/`，後端實際送出的 SSE 事件 |
| `make admin-fixtures` | 重新產生 `contracts/admin/`，後台 API 實際回傳的 JSON |

前端測試讀同一批檔案。一邊改了格式而另一邊沒改，測試會失敗。刻意改格式之後重新產生，再一起 commit。

### AWS

| 指令 | 做什麼 |
| --- | --- |
| `make images` | 建出 web、api、worker 三個 container image |
| `make aws-up` | 開環境，並還原上次的資料庫 |
| `make aws-down` | 把資料庫 dump 到 S3，再拆掉環境 |
| `make aws-environment` | 看環境開著沒 |
| `make aws-live` | 看線上是哪一版 |
| `make aws-deploy` | 手動部署目前的 commit |

開著的時候每小時要花錢，用完要 `make aws-down`。第一次部署的步驟與費用估計在 [`infra/README.md`](infra/README.md)。
