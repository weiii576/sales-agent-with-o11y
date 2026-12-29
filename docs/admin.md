# 後台

`/admin` 是審核被標記的答案、看修正迴圈進度與核准問答的地方，只有允許名單內的 GitHub 帳號進得去。聊天頁不受影響，仍然不用登入。

| 頁面 | 內容 |
| --- | --- |
| 總覽 | 失敗類型分布、待審積壓、修正前置時間、再發率、各狀態的案例數與目前的 `index_version`。每個數字都寫明是從幾個案例算出來的 |
| 待審核 | 被標記、還沒審的對話，最舊的在前面，每筆寫明被標記的原因。筆數和總覽的待審積壓是同一個數字。點進去審核 |
| 案例 | 每個案例的失敗類型、狀態、停在這個狀態多久、下一步由誰做，以及審核是在哪裡做的、誰審的。點進去是時間軸、審核者的正確答案、修正的 PR 或 issue、驗證結果、回歸閘門、trace 連結與「再審一次」 |
| 問答 | 草稿、已核准與已下架的問答。草稿會列出起草時找到的相近內容 |

## 審核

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

在問答頁按「核准」和執行 `make qa-approve` 是同一件事，按「下架」和執行 `make qa-retire` 是同一件事，index 也會同步更新。核准會先用題庫檢查這筆問答會不會讓別的題目的檢索變差，大約一分鐘，變差就不能核准，頁面會列出是哪幾題。細節在 [修正迴圈](fix-loop.md) 的「核准前的檢索檢查」。核准人記的是登入的 GitHub 帳號，畫面上沒有欄位可以改。

## 本機第一次設定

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

## 允許名單

`ADMIN_GITHUB_USERS` 的每一項是 `帳號:數字id`，多人用逗號分隔。例如 `octocat:583231`。

登入時，GitHub 回報的帳號名稱與數字 id 兩個都要和名單裡的同一項相符。只比對名稱不夠：GitHub 帳號可以改名，改掉之後別人可以註冊同一個名稱。數字 id 不會變。

查自己的那一項：

```
gh api user --jq '"\(.login):\(.id)"'
```

名單只要有一項格式不對，整份名單就作廢，後台對所有人關閉，登入頁會說是第幾項寫錯。這是故意的：寫錯時寧可沒有人進得去，也不要悄悄略過那一項。舊的 `ADMIN_GITHUB_LOGINS` 已經不讀了，還留著的話也會讓後台關閉，提醒你改掉。

## 環境變數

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

在 AWS 上這些值的來源寫在 [`infra/README.md`](../infra/README.md)。`AUTH_SECRET` 與 `ADMIN_SERVICE_TOKEN` 由 Terraform 產生，其餘三個登入設定用 `make aws-secret-set` 寫入。

## 建立 GitHub OAuth App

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

## 存取控制怎麼分工

- 瀏覽器只連網頁自己的網域。`/admin` 底下每個請求都先檢查登入狀態與允許名單，沒通過就導向登入頁，改資料的請求直接回 401 或 403。
- 後台的資料由 Next.js 的伺服器端向 API 拿。API 的後台路徑全部在 `/internal/admin/` 底下，要帶 `ADMIN_SERVICE_TOKEN` 才會回應。瀏覽器拿不到這個憑證，也不會直接呼叫這些路徑。
- API 另外拒絕任何經過 proxy 的後台請求。請求只要帶有 `X-Forwarded-For` 這類 proxy 會加的 header，就回 404，不看 token。load balancer 轉送的請求一定帶著這些 header，外面的人拿不掉。Next.js 的伺服器端是直接連 API，不帶這些 header。
- 對外的 load balancer 只把 `/api/chat`、`/api/feedback`、`/api/escalate` 轉給 API，`/internal/` 開頭的路徑由它自己回 404。
- 登入用的路徑在 `/admin/auth/` 底下，不在 `/api/` 底下，所以把 `/api/*` 轉給 API 的規則不會攔走它。
- 核准與下架走 Next.js 的 server action，只接受 POST，並且會比對請求的來源網域。登入 cookie 是 `SameSite=Lax`。
- API 回給後台的文字會先遮蔽電話與 email。
- 後台只把 `https://` 開頭、而且網域是 `github.com` 或 LangSmith 的網址做成連結。其他的一律當成純文字顯示。

## 後台的資料格式

`contracts/admin/` 放的是 API 後台路徑實際回傳的 JSON，由 `apps/api/tests/test_admin_api.py` 產生。前端測試用 `apps/web/lib/admin/schema.ts` 的 zod schema 解析同一批檔案。任何一邊改了欄位而另一邊沒改，測試會失敗。刻意改了格式之後，執行 `make admin-fixtures` 重新產生，再一起 commit。
