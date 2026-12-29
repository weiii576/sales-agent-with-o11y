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
| 7 到 8 | `make loop` 重問同一題並跑兩個回歸閘門，案例走到已驗證 |
| 9 到 10 | 同一個問題再問一次，客服答得出來，並引用剛核准的問答 |

影片是在本機錄的：Docker Compose 的資料庫從空的開始，模型呼叫是真的，沒有接 LangSmith，也沒有給 GitHub token。後台用開發用登入進去。

影片和實際操作不同的地方：

- 剪掉了等待：倒讚之後等評審跑完的 30 秒、`make loop` 執行的兩分多鐘，以及畫面靜止超過 2 秒的部分。實際走完一圈約五分鐘。
- 第 7 步的終端機畫面，是把那次 `make loop` 的實際輸出重新排上去的，案例編號只留前八碼。
- 畫面下方的說明列與游標圓點是錄影時加的，不是產品的一部分。

## 線上環境

沒有常駐的線上環境。AWS 上的那一套只在示範時用 `make aws-up` 開起來，結束就用 `make aws-down` 拆掉，所以 `https://sales.weiii576.com` 平常連不上。要看它怎麼運作，看上面的影片，或照下面的指令在本機跑。整個迴圈在本機就能完整走完。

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
    index --> verify["make loop<br/>重問同一題，跑兩個回歸閘門"]
    verify -- "通過" --> verified["已驗證<br/>下次問就答得出來"]
    verify -- "沒過" --> review

    classDef human stroke-width:3px
    class review,approve,merge human
```

粗框的三步只有人能做：審核、核准問答、合併 PR。其餘由 API、worker 與 `make loop` 完成。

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
