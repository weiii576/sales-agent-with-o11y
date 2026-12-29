# AWS 部署

這個目錄用 Terraform 把整個系統放上 AWS。分成兩個 stack。`bootstrap` 一直留著，幾乎不花錢。`app` 要用時才建，用完就拆。

所有指令都從 repo 根目錄用 `make` 執行。`terraform apply` 與 `terraform destroy` 都會先列出計畫，等你輸入 `yes` 才動手。

## 兩個 stack 各建什麼

`infra/bootstrap`（常駐）：

- 放 Terraform state 的 S3 bucket。有版本、有加密、不公開。鎖定用 S3 原生的 lockfile。
- 放資料庫 dump 的 S3 bucket。設定相同。
- 三個 ECR repository：`sales-agent/web`、`sales-agent/api`、`sales-agent/worker`。
- 七個參數的容器，在 SSM Parameter Store，型別是 SecureString。四個是後端的金鑰，三個是後台登入的設定。Terraform 只建容器，值由你寫入。
- `sales.weiii576.com` 的 ACM 憑證，以及驗證用的 DNS 紀錄。
- GitHub OIDC provider 與一個 deploy role，只有這個 repo 的 `main` 分支能用。自動部署的 workflow 用它。
- 四個 CloudWatch log group，保留 14 天。

`infra/app`（可拆）：

- 一個 VPC，跨兩個 availability zone。各有一個 public subnet 與一個 private subnet。
- 一個 NAT gateway，讓 private subnet 裡的程式連外。
- 一個對外的 Application Load Balancer。HTTPS 用上面的憑證，HTTP 轉到 HTTPS。
- `sales.weiii576.com` 指向 load balancer 的 Route 53 紀錄。
- 一個 ECS Fargate cluster，三個 service：`web`、`api`、`worker`，都在 private subnet。
- 一台 RDS PostgreSQL 17，在 private subnet，不對外。
- 五個 security group 與它們之間的規則。
- 四個 Terraform 自己產生值的 SSM 參數：資料庫密碼、`DATABASE_URL`、`AUTH_SECRET`、`ADMIN_SERVICE_TOKEN`。
- 一次性工作用的三個 task definition：`ops`、`db-dump`、`db-restore`。

`weiii576.com` 的 hosted zone 是註冊網域時自動建的。兩個 stack 都只讀它，不管理它。拆掉任何一個 stack 都不會動到它。

`infra/modules/naming` 是兩個 stack 共用的命名規則。`app` 靠名稱找到 `bootstrap` 建的東西，`bootstrap` 的 deploy role 也靠名稱指到 `app` 的 cluster。名稱只在這裡定義一次。

`infra/` 底下的 shell script 不讀 Terraform state。它們從 `infra/deploy-names.json` 讀 cluster、service、task definition、log group、repository 的名稱與網址。三個 Terraform 測試會比對這個檔案和 stack 實際用的名稱，對不上就失敗，所以兩邊不會各走各的。

## 事前準備

需要 Terraform 1.15 以上、AWS CLI、Docker、jq。

```
cp infra/terraform.tfvars.example infra/terraform.tfvars
```

把 `aws_account_id` 改成你的 AWS 帳號 ID。這個檔案不進 git。

每個終端機先指定要用的 AWS profile：

```
export AWS_PROFILE=<個人帳號的 profile>
```

每個 `aws-` 開頭的 target 都會先檢查三件事：有沒有設 `AWS_PROFILE`、有沒有填帳號 ID、這個 profile 是不是那個帳號。不符合就停下來。Terraform 自己也用 `allowed_account_ids` 再擋一次。

## 第一次部署

### 1. 建 bootstrap

```
make aws-bootstrap-create
make aws-bootstrap-migrate-state
```

第一個指令用本機的 state 建立所有常駐資源，因為這時放 state 的 bucket 還不存在。第二個指令把 state 搬進剛建好的 bucket。

憑證要等 DNS 驗證通過才算完成，通常幾分鐘。

之後要改 bootstrap，用 `make aws-bootstrap-plan` 與 `make aws-bootstrap-apply`。

### 2. 建立正式環境的 GitHub OAuth App

後台用 GitHub 登入。GitHub 的 OAuth App 只能填一個 callback URL，所以本機和正式環境各要一個 App。本機那個的步驟在 [`docs/admin.md`](../docs/admin.md)。這裡建正式環境的。

1. 到 GitHub 的 Settings → Developer settings → OAuth Apps，按 New OAuth App。
2. Homepage URL 填 `https://sales.weiii576.com`。
3. Authorization callback URL 填 `https://sales.weiii576.com/admin/auth/callback/github`。要一字不差。
4. 不要勾 Enable Device Flow，按 Register application。
5. 按 Generate a new client secret。這個值只會顯示一次，下一步就要用。

| | 本機的 App | 正式環境的 App |
| --- | --- | --- |
| Homepage URL | `http://localhost:3000` | `https://sales.weiii576.com` |
| Authorization callback URL | `http://localhost:3000/admin/auth/callback/github` | `https://sales.weiii576.com/admin/auth/callback/github` |
| client ID 與 secret 放哪裡 | `apps/web/.env.local` | 下一步的 SSM 參數 |

### 3. 寫入金鑰與登入設定

```
make aws-secret-set NAME=DEEPINFRA_API_KEY
make aws-secret-set NAME=LANGSMITH_API_KEY
make aws-secret-set NAME=GITHUB_TOKEN
openssl rand -hex 32 | make aws-secret-set NAME=USER_ID_SALT
make aws-secret-set NAME=AUTH_GITHUB_ID
make aws-secret-set NAME=AUTH_GITHUB_SECRET
gh api user --jq '"\(.login):\(.id)"' | make aws-secret-set NAME=ADMIN_GITHUB_USERS
make aws-secrets-status
```

`make aws-secret-set` 把一個值寫進 SSM 參數。沒有用 `|` 接值的那幾行會請你貼上值，輸入時不顯示。值不會進 shell 的歷史紀錄，也不會進 Terraform state。

`gh api user` 那一行向 GitHub 查你自己的帳號名稱與數字 id，組成 `帳號:id` 再寫進去。

| 名稱 | 放什麼 | 誰會讀到 |
| --- | --- | --- |
| `DEEPINFRA_API_KEY` | AWS 專用的 DeepInfra key，和本機、CI 的分開 | api、worker、ops |
| `LANGSMITH_API_KEY` | LangSmith 的 service key | api、worker、ops |
| `GITHUB_TOKEN` | fine-grained PAT，只限這個 repo。需要 contents、pull requests、issues 的讀寫 | worker、ops |
| `USER_ID_SALT` | 隨機字串，用來把訪客位址雜湊成 `user_id` | api、ops |
| `AUTH_GITHUB_ID` | 正式環境那個 OAuth App 的 Client ID | web |
| `AUTH_GITHUB_SECRET` | 同一個 App 的 client secret | web |
| `ADMIN_GITHUB_USERS` | 可以進後台的人，格式是 `帳號:數字id`，多人用逗號分隔 | web |

`make aws-secrets-status` 列出每個參數的版本。版本是 1 代表還是佔位的值 `unset`，還沒寫入。

`ADMIN_GITHUB_USERS` 還是 `unset` 或格式寫錯時，後台對所有人關閉，登入頁會說是哪一項寫錯。之後要改名單，重新寫入這個參數，再跑 `make aws-redeploy`。

另外兩個值不用你寫。`make aws-up` 建 `app` 時 Terraform 會自己產生：

| 名稱 | 用途 | 誰會讀到 |
| --- | --- | --- |
| `AUTH_SECRET` | 簽登入 cookie 的金鑰 | web |
| `ADMIN_SERVICE_TOKEN` | web 的伺服器端呼叫 api 後台路徑時帶的憑證 | web、api |

`web` 只拿得到上面標了 web 的五個值。模型、LangSmith、開 PR 用的金鑰與資料庫連線它都拿不到。

### 4. 建 image 並推上 ECR

```
make aws-push
```

它建三個 `linux/arm64` 的 image，各推兩個 tag：目前的 git commit 與 `live`。service 一律跑 `live`。

### 5. 建 app

```
make aws-up
```

它依序做這些事：

1. `terraform apply`，service 的 task 數先設成 0。
2. bucket 裡有 dump 就還原，沒有就略過。
3. 跑 migration、寫入產品資料、建索引。
4. 再 `terraform apply` 一次，把 task 數設成 1。
5. 等三個 service 穩定，然後打一次聊天頁與 `/api/chat`。

先把 task 數設成 0，是因為 api 一啟動就會自己建 schema。還原要在那之前完成。

RDS 大約要 5 到 10 分鐘才建好。整個流程會問你兩次 `yes`。

### 6. 設定 LangSmith（只要一次）

```
make aws-langsmith-setup
```

### 7. 確認

```
make aws-smoke
make aws-logs PROCESS=api
```

`aws-smoke` 會印出六個結果：聊天頁是 200、HTTP 是 301、`/healthz` 從外面是 404、`/internal/admin/overview` 從外面是 404、沒登入開 `/admin` 是 307（轉到登入頁）、`/api/chat` 會串流回一段回答。

最後用瀏覽器開 `https://sales.weiii576.com/admin`，按「用 GitHub 登入」。這一步沒辦法自動檢查。

## 關掉與再開

```
make aws-down
make aws-up
```

`aws-down` 先把資料庫 dump 到 S3，確認檔案寫入後才 `terraform destroy`。dump 失敗就不會 destroy。

`aws-up` 發現 bucket 裡有 dump，就還原它，再補跑 migration 與索引同步。最後它會印出每個 service 正在跑哪一個 commit 的 image。

環境關著的時候合併進 `main` 的東西不會被部署，`live` 這個 tag 會停在關掉前的版本。所以 `make aws-up` 之前先跑一次 `make aws-push`，把目前的 commit 推成 `live`。忘了也沒關係：環境開起來之後，到 GitHub 的 Actions 頁手動執行 `deploy` workflow，或在本機跑 `make aws-deploy`。

不要直接跑 `terraform destroy`。那樣不會先 dump，資料庫的內容會消失。

### dump 與還原怎麼跑

資料庫在 private subnet，你的電腦連不到。所以 dump 與還原都是一次性的 ECS task，在 VPC 裡面跑。

每個 task 有兩個 container，共用一個暫存磁碟：

- `db-dump`：官方 `postgres` image 跑 `pg_dump`，成功後官方 `aws-cli` image 把檔案上傳到 S3。
- `db-restore`：`aws-cli` 先下載，成功後 `postgres` 跑 `pg_restore --clean --if-exists`。

只有這兩個 task 有 task role。它只能讀寫 dump 那一個檔案。

dump 固定寫到同一個 key。bucket 有版本，舊的 dump 保留 5 份，最多 30 天。

## 自動部署

`.github/workflows/deploy.yml` 負責。環境開著的時候，合併進 `main` 之後不用再做任何事，新版本會自己上線。

### 什麼時候會跑

- 有 commit 進到 `main`。
- 在 GitHub 的 Actions 頁選 `deploy`，按 Run workflow。只能選 `main`。選別的分支不會做任何事。

它不會在 pull request 上跑。它不合併任何東西，也不核准任何東西。知識庫修正的 PR 仍然由你合併，修正迴圈仍然由 AWS 上的 worker 自己跑。

### 環境沒開的時候

平常環境是關著的，這是正常狀態。workflow 第一步就是查環境在不在，只讀不寫，十幾秒結束：

| 查到的狀態 | 意思 | workflow 怎麼做 |
| --- | --- | --- |
| `absent` | cluster 不存在，或是已經拆掉 | 什麼都不建、什麼都不部署，這次執行算成功，摘要寫明跳過 |
| `up` | cluster 是 `ACTIVE`，三個 service 都是 `ACTIVE`，而且各自要求至少一個 task | 開始部署 |
| `partial` | cluster 在，但 service 還沒建好、正在拆，或 task 數被設成 0 | 不部署，這次執行算失敗 |

`partial` 會出現在 `make aws-up` 或 `make aws-down` 跑到一半的時候，也會出現在其中一個失敗、留下半套環境的時候。前者等它跑完再手動執行一次 workflow 就好。後者代表有東西還在收費，需要你去看，所以用失敗來提醒，不默默跳過。

還沒設定 `AWS_DEPLOY_ROLE_ARN` 時，workflow 連 AWS 都不會碰，在摘要寫「還沒設定」，這次執行也算成功。

你可以自己查：

```
make aws-environment
```

### 只要設定一次的事

1. 讓 deploy role 拿到這份 workflow 需要的權限。這會改 `bootstrap` 裡的一條 IAM policy，不動其他東西：

   ```
   make aws-bootstrap-plan
   make aws-bootstrap-apply
   ```

   計畫應該只有一行 `aws_iam_role_policy.deploy will be updated in-place`，`0 to add, 1 to change, 0 to destroy`。

2. 把 deploy role 的 ARN 設成 GitHub 的 repository variable。它是 variable 不是 secret，因為它不是密碼，但 workflow 會把帳號 ID 從 log 裡遮掉：

   ```
   gh variable set AWS_DEPLOY_ROLE_ARN --body "$(terraform -chdir=infra/bootstrap output -raw deploy_role_arn)"
   ```

GitHub 上不放任何長期的 AWS 金鑰。workflow 每次執行向 GitHub 要一張 OIDC token，拿它向 AWS 換一組一小時內失效的憑證。AWS 只認 `main` 分支換來的 token。區域寫在 workflow 裡，是 `us-east-1`。

### 部署時依序做什麼

| 步驟 | 指令 | 做什麼 | 失敗時 |
| --- | --- | --- | --- |
| 1 | `make aws-push` | 建三個 image，各推兩個 tag：這個 commit 與 `live` | 線上沒有任何改變 |
| 2 | `make aws-environment REQUIRE=up` | 再確認一次環境還開著 | 線上沒有任何改變。`live` 已經指向新 image |
| 3 | `make aws-migrate` | 用新 image 跑 `alembic upgrade head` | service 沒被碰，繼續跑舊版 |
| 4 | `make aws-redeploy` | 請三個 service 換成新 image，等到每一個都換完或失敗 | ECS 把失敗的 service 退回上一版，舊的 task 一直在服務 |
| 5 | `make aws-live-is-this-commit` | 確認三個 service 實際在跑的 image 就是這個 commit 的 | 新版已上線，但不是這個 commit |
| 6 | `make aws-reindex` | 讓 index 和 image 裡的知識庫、已核准的問答一致 | 新版程式已上線，index 還是舊的 |
| 7 | `make aws-smoke` | 從外面像訪客一樣打六個請求，結果不對就失敗 | 新版已上線，有東西不對 |

migration 一定在任何新版程式開始服務之前跑完。

第 6 步每次都跑，不看這次改了哪些檔案。原因有兩個。第一，沒有東西變的時候它很便宜：它比對每個 chunk 的雜湊，一樣的就不重算 embedding，只花一個跑一分鐘左右的 task，不到一美分。第二，「這次 push 改了什麼」不等於「線上的 index 差了什麼」。環境關著時合併的修正都沒被部署，下一次部署要一次補上，只有直接比對 index 才算得準。

workflow 不設路徑過濾。知識庫放在 image 裡，只改 `kb/` 的 commit 也必須部署。

### 部署中的請求會怎樣

- ECS 先啟動新的 task，等 load balancer 連續兩次健康檢查拿到 200，才把流量切過去，然後才停舊的。任何時候都有一個健康的 task 在服務。
- 舊的 task 被移出 load balancer 之後還有 30 秒可以把正在串流的回答講完。超過 30 秒還沒講完的回答會被切斷。
- worker 沒有 load balancer。新舊兩個 worker 會同時存在一小段時間，它們從同一個 Postgres 佇列領工作，不會重複領。舊 worker 被停掉時正在跑的工作會被標成卡住，新 worker 每分鐘檢查一次並重跑。

### migration 的限制

換版的那幾分鐘裡，**舊版程式會對著新版 schema 跑**。migration 在第 3 步就套用了，舊的 task 要到第 4 步結束才停。migration 成功但換版失敗時，舊版會一直對著新 schema 跑，直到下一次部署成功。

所以每一個 migration 都要讓上一版程式還能正常運作：

- 可以：新增表、新增可為空或有預設值的欄位、新增 index。
- 不可以在同一個 PR 做：刪掉或改名舊版還在讀寫的欄位或表、把舊版不會填的欄位設成 `NOT NULL` 而沒有預設值、改變舊版寫入的值的意義。
- 要刪或改名時分兩次部署。第一次讓程式不再使用它，第二次才在 migration 裡刪掉。

migration 不會自動退回。換版失敗時 ECS 退回的是程式，不是 schema。這也是為什麼舊版一定要能在新 schema 上跑。

### 自動退回什麼，不退回什麼

| 東西 | 失敗時 |
| --- | --- |
| service 的程式版本 | ECS 自動退回。新 task 起不來或健康檢查不過時，deployment circuit breaker 會停止換版，回到上一版的 image |
| 已經換成功的其他 service | 不退回。例如 api 成功、web 失敗，api 留在新版，web 留在舊版 |
| 資料庫 schema | 不退回 |
| ECR 的 `live` tag | 不退回，它已經指向新 image |
| index | 不退回 |

最後兩項的意思是：部署失敗後，在修好之前不要跑 `make aws-up` 或 `make aws-redeploy`，它們會把 `live` 指到的壞版本再換上去。

ECS 記得每個 service 上一版用的是哪個 image digest，不是 tag。所以 `live` 被推到新 image 之後，舊的 task 重啟時拿到的仍然是舊 image，退回時回到的也是舊 image。

### 部署失敗時怎麼辦

GitHub 的執行頁會標出是哪一步失敗。

| 失敗的步驟 | 線上狀態 | 先看什麼 | 怎麼處理 |
| --- | --- | --- | --- |
| 查環境，結果是 `partial` | 沒變 | `make aws-environment` 印出每個 service 的狀態 | 等 `make aws-up` 或 `make aws-down` 跑完，再手動執行 workflow |
| 建 image 或推 image | 沒變 | 那一步的 log | 修好後再合併，或重跑這次執行 |
| migration | 舊版在跑，schema 沒變 | 那一步印出的 task log。這次要套用的 migration 全部在同一個 transaction 裡，其中一個失敗就整批退回 | 修 migration，再合併一次 |
| 換版 | 失敗的 service 回到舊版，成功的留在新版 | 那一步印出的 ECS 事件，然後 `make aws-logs PROCESS=<service>` | 修好後再合併。要立刻回到一致的舊版，重跑上一次成功的部署 |
| 確認 image | 新版已上線，但 image 不是這個 commit | 那一步印出的 tag。通常是有人同時從本機推了 `live` | 手動執行 workflow |
| 同步 index | 新版程式配舊 index | 那一步印出的 task log | `make aws-reindex` |
| smoke | 新版已上線，有檢查不過 | 那一步列出哪一項不對，然後 `make aws-logs PROCESS=api` 與 `PROCESS=web` | 修好後再合併，或重跑上一次成功的部署 |

「重跑上一次成功的部署」：在 Actions 頁打開那一次執行，按 Re-run all jobs。它會重建那個 commit 的 image，再推成 `live` 並換版。這是退版的方法。注意它不會退回 schema。

### 手動部署

三種方式，做的事完全一樣：

- Actions 頁的 Run workflow。
- 重跑某一次執行，部署的是那一次的 commit。
- 在本機：

  ```
  make aws-deploy
  ```

`make aws-deploy` 先查環境是不是 `up`，再依序呼叫上面那七個 target。workflow 的每一步也只是呼叫同一個 target，`make infra-scripts-check` 會檢查兩邊的順序相同。

### 怎麼知道線上是哪一版

- `make aws-live`：列出每個 service 實際在跑的 image digest，以及 ECR 上那個 digest 掛著哪些 tag。tag 就是 git commit。
- 每一次部署的執行摘要有同一份清單。
- api 的 `/healthz` 會回 `app_version`，但它從外面連不到。LangSmith 上每個 trace 的 metadata 也有 `app_version`。

### 一次只跑一個

所有部署排成一列，不會同時跑兩個，也不會中斷正在跑的那一個。正在跑的時候又合併了兩次，GitHub 只留最新的那一次排隊，中間那一次會被取消。因為 `main` 是一條線，最新的 commit 已經包含中間那個。

### 和本機指令同時跑

| 情況 | 會怎樣 |
| --- | --- |
| 部署進行中，本機跑 `make aws-push` | 兩邊都在推 `live`，後推的贏。第 5 步會發現 service 跑的不是這個 commit，這次部署算失敗 |
| 部署進行中，本機跑 `make aws-redeploy` | ECS 用新的 deployment 取代 workflow 的那一個。workflow 會把它回報成失敗，但 service 會換到當時的 `live` |
| `make aws-up` 還沒跑完就合併 | 狀態是 `partial`，不部署，執行失敗。跑完後手動執行 workflow |
| `make aws-down` 正在 dump 時合併 | 這時環境看起來是開著的，workflow 會開始建 image。等它要跑 migration 時再查一次，環境已經在拆就停下來。就算搶在拆之前跑了 migration，dump 也已經開始，`pg_dump` 讀的是一致的快照，migration 會等它結束才拿得到鎖。最壞的結果是一次失敗的執行，以及 `live` 指向新 image，下次 `make aws-up` 會用它並補跑 migration |
| `make aws-down` 已經在拆 service 時合併 | 狀態是 `partial`，不部署，執行失敗。這次可以不理它 |

### Actions 的用量

repo 是私有的，Actions 的分鐘數超過免費額度就要付費。每個 job 不滿一分鐘算一分鐘。

| 情況 | 跑了什麼 | 計費分鐘 |
| --- | --- | --- |
| 環境沒開（最常見） | 一個 job，實際十幾秒 | 1 |
| 真的部署 | 查環境的 job 加部署的 job | 估計 10 到 14 |

部署的 job 用 `ubuntu-24.04-arm`，和 ECS 的 task 同樣是 ARM64，建 image 不用模擬。image 的 layer 快取放在 GitHub Actions 的 cache，只改知識庫或程式時不用重裝套件。在這個 PR 的 CI 上量到的數字：沒有快取時建三個 image 要 67 秒，快取命中時 32 秒，快取是空的或套件有變動、要重新寫入快取時超過 4 分 50 秒。所以快取平常每次省半分鐘，改 `uv.lock` 或 `pnpm-lock.yaml` 的那一次會多花幾分鐘。

真的部署的時間大部分不在建 image，而在等 AWS：兩個一次性 task 各一到兩分鐘，換版三到五分鐘。這是估計，第一次實際部署後才有數字。

## 日常操作

| 指令 | 做什麼 |
| --- | --- |
| `make aws-deploy` | 部署目前的 commit：建 image、推上去、跑 migration、換版、同步 index、檢查。和自動部署做的事一樣 |
| `make aws-environment` | 查環境是 `up`、`absent` 還是 `partial`。只讀 |
| `make aws-live` | 列出每個 service 實際在跑哪個 commit 的 image。只讀 |
| `make aws-redeploy` | 只請三個 service 重新拉 `live` 並換版，等到換完或失敗。改了 SSM 參數之後用它 |
| `make aws-migrate` | `alembic upgrade head` |
| `make aws-seed` | `python -m sales_core.seed seeds/products.yaml` |
| `make aws-reindex` | `python -m sales_core.index.cli`，可加 `DOC=<路徑>` |
| `make aws-loop` | `python -m sales_core.fixes.cli` |
| `make aws-langsmith-setup` | `python -m sales_core.feedback.review_setup` |
| `make aws-db-dump`、`make aws-db-restore` | 單獨 dump 或還原 |
| `make aws-logs PROCESS=web` | 看 log，可以是 `web`、`api`、`worker`、`ops` |
| `make aws-app-plan` | 只看計畫，不改東西 |

一次性工作都用 `ops` 這個 task definition。它跑的是 api 的 image，只換掉指令。`infra/run-task.sh` 負責啟動 task、等它結束、印出 log，exit code 不是 0 就失敗。task 要放進哪個 subnet 與 security group，它直接向 ECS 查 `worker` service 的設定來用，所以不需要 Terraform state。

知識庫放在 image 裡。環境開著時，合併一個知識庫修正的 PR 之後自動部署會建新 image、換版、同步 index，不用動手。`worker` 每十分鐘會自己跑一次修正迴圈，接著驗證那個修正，也可以用 `make aws-loop` 立刻跑。

## 檢查

| 指令 | 需要 AWS 憑證 | 做什麼 |
| --- | --- | --- |
| `make infra-check` | 不用 | `terraform fmt -check`、兩個 stack 的 `terraform validate`、命名規則與 deploy role 的 Terraform 測試 |
| `make infra-scripts-check` | 不用 | shellcheck 檢查 `infra/` 的 script，actionlint 檢查 workflow，再用假的 AWS CLI 跑部署 script 的測試 |
| `make infra-security` | 不用 | checkov 靜態安全檢查 |
| `make docker-lint` | 不用 | hadolint 檢查兩個 Dockerfile |
| `make images-env-check` | 不用 | 確認 `.env` 類的檔案進不了 image。要先跑過 `make images` |
| `make aws-app-test` | 要，只讀 | 對真的帳號算出 `app` 的計畫，並檢查對外暴露的規則 |

`make aws-app-test` 在 `bootstrap` 還沒建之前也能跑。它把四種要從 `bootstrap` 查的東西換成假值：憑證、ECR repository、log group、dump bucket。其餘都是真的。它檢查這幾件事：

- 資料庫不公開，而且有加密。
- 沒有任何 task 有 public IP。
- 只有 load balancer 接受來自網際網路的連線，而且只有 port 80 與 443。
- load balancer 只把三條聊天路由送到 api，而且只收 POST。
- `/internal` 底下的路徑由 load balancer 自己回 404，而且這條規則排在最前面。
- 送到 api 的路徑不能用萬用字元，也不能在 `/api/` 以外。把 `/api/*` 或 `/internal/...` 填進去，計畫會直接失敗。
- 後台登入的設定只給 web，`ADMIN_SERVICE_TOKEN` 只給 web 與 api。

- 換版失敗時會退回上一版：三個 service 都開了 deployment circuit breaker 與 rollback，先起新 task 才停舊 task，新 task 有一分鐘的啟動時間，健康檢查要連續兩次 200。
- `infra/deploy-names.json` 裡的 cluster、service、task definition、網址，和這個 stack 實際建的一樣。

表中前五個指令 CI 也會跑。`make aws-app-test` 需要憑證，所以 CI 不跑。

`make infra-check` 裡的兩個 Terraform 測試不需要憑證。一個檢查 `infra/deploy-names.json` 和命名規則一致。另一個檢查 deploy role：只信任這個 repo 的 `main` 分支、允許的 action 剛好是下面那張表列的十六個、每個資源都指到這個專案自己的東西、只有兩個 AWS 不提供資源層級限制的 action 用 `*`。

`make infra-scripts-check` 的 script 測試不連 AWS。它把 `aws` 換成一支回放固定 JSON 的假程式，檢查這些行為：拆掉的環境回報 `absent` 並成功、半套環境回報 `partial` 並失敗、換版在 deployment 完成時成功、circuit breaker 判定失敗時失敗、deployment 已經被 rollback 取代而 service 看起來穩定時也失敗、逾時失敗、一次性 task 的 exit code 不是 0 時失敗、環境已拆時不會呼叫 `run-task`。

`make images-env-check` 做兩件事。第一，它在一個暫存資料夾放十一個假的 `.env` 檔，套用 repo 的 `.dockerignore`，看有沒有任何一個進得了 build。第二，它列出三個 image 裡的所有檔案，找到 `.env` 開頭的檔案就失敗。

## 設計決定

### 路由

瀏覽器連 `sales.weiii576.com`，全部先到 load balancer。

- `/internal` 與 `/internal/*` 由 load balancer 自己回 404，不送給任何 service。這條規則最先比對。
- `POST /api/chat`、`POST /api/feedback`、`POST /api/escalate` 直接送到 api。串流不經過 Next.js。
- 其餘全部送到 web。`/admin` 與登入用的 `/admin/auth/*` 都在這裡。

其他 `/api/` 開頭的路徑不會從外面送到 api。`/healthz` 從外面也到不了 api。

web 要呼叫 api 時走內部位址 `http://api.sales-agent-dev.internal:8000`。這是 ECS service discovery 在 VPC 的私有 DNS 註冊的名稱，會放進 `API_ORIGIN`。

### 後台路徑的三層保護

api 的後台路徑都在 `/internal/admin/` 底下。它們能核准問答，所以不能從外面碰到。

1. load balancer 不轉送。上面的規則讓 `/internal/*` 在 load balancer 就得到 404。
2. api 拒絕任何經過 proxy 的請求。請求帶有 `X-Forwarded-For`、`X-Forwarded-Proto`、`X-Forwarded-Port`、`X-Forwarded-Host`、`X-Amzn-Trace-Id`、`Forwarded`、`Via` 其中任何一個，api 就回 404，連 token 對不對都不看。
3. 要帶 `ADMIN_SERVICE_TOKEN`。沒帶或帶錯是 401。

第二層為什麼從外面騙不過：Application Load Balancer 轉送每個請求時，一定會自己加上 `X-Forwarded-For`、`X-Forwarded-Proto`、`X-Forwarded-Port` 與 `X-Amzn-Trace-Id`。外面的人可以多塞 header，但沒辦法叫 load balancer 不要加。這一層只看「有沒有」，不看內容，所以假造內容沒有用。就算哪天有人把第一層的規則改錯，請求還是會帶著這些 header 到 api，然後被擋下。

api 的 task 沒有 public IP，security group 只收 load balancer 與 web 的連線。所以外面的請求要到 api，只有經過 load balancer 這一條路。

web 的伺服器端直接連 api 的私有位址，中間沒有 proxy，請求不帶這些 header。本機也一樣，Next.js 直接連 `localhost:8000`。

第二層擋不住的情況：VPC 裡面有別的程式直接連 api。這時只剩 token。目前能連到 api 的只有 load balancer 與 web 兩個 security group。

### web 到 api 是沒有加密的 HTTP

`ADMIN_SERVICE_TOKEN` 放在 `Authorization` header 裡，從 web 的 task 送到 api 的 task，走的是 VPC 內的 HTTP，沒有 TLS。load balancer 到兩個 service 也一樣。

這在這個專案可以接受：

- 兩邊都在 private subnet。流量不出 VPC，不經過 NAT gateway，也不經過 load balancer。
- security group 只讓 web 與 load balancer 連 api 的 port 8000。
- 這個 VPC 只有這個專案的東西，帳號只有一個人用。

要注意的是：能在這個 VPC 裡面抓封包的人就看得到 token。如果之後 VPC 要和別的系統共用，就該在 api 前面加一個內部的 load balancer 做 TLS，或改用 ECS Service Connect 的 TLS。

### SSE 串流

Application Load Balancer 不會暫存 response。它收到多少就往外送多少。

唯一會切斷串流的是 idle timeout：連線上一段時間沒有任何資料，load balancer 就關掉它。預設是 60 秒。API 不送心跳，而一次模型呼叫的逾時也是 60 秒，剛好卡在邊界。所以 idle timeout 設成 120 秒。

target group 的 deregistration delay 設成 30 秒。部署時，進行中的回答有 30 秒可以講完。預設的 300 秒會讓每次部署與拆除多等五分鐘。

### 訪客位址的信任邊界

限流與 `user_id` 都要用訪客真正的位址。在 load balancer 後面，API 看到的連線來源是 load balancer。

load balancer 會把它看到的來源位址加在 `X-Forwarded-For` 的最右邊。訪客可以自己先塞一個假的值，但那會在左邊。

API 的設定 `TRUSTED_PROXIES` 列出可信任的來源。規則是：

- 連線來源不在名單內，就完全忽略 `X-Forwarded-For`。
- 連線來源在名單內，就從右邊往左找第一個不在名單內的位址，當成訪客位址。

在 AWS 上，`TRUSTED_PROXIES` 是兩個 public subnet 的網段。load balancer 的節點只會在那裡。api 的 security group 只接受來自 load balancer 與 web 的連線，所以外人無法直接連到 api 去偽造 header。web 在 private subnet，不在名單內。

沒設 `TRUSTED_PROXIES` 時，行為和以前一樣，只看連線來源。本機就是這樣。

### 資料庫密碼

Terraform 在 `app` 裡產生一組隨機密碼，寫進 SSM 參數，再讀回來設給 RDS。同一組密碼也組成 `DATABASE_URL`，寫進另一個參數。

這裡用的是 Terraform 的 ephemeral 值與 write-only 屬性。密碼與 `DATABASE_URL` 都不會出現在 state 與 plan 裡。

`bootstrap` 的七個參數容器也用 write-only 屬性。這和「建立後忽略值的變動」不同：後者在下一次 refresh 時會把你寫入的真值讀進 state，前者不會。

### RDS

- 版本填 `17`，由 RDS 選目前預設的小版本，並自動升小版本。`vector` extension 在 RDS PostgreSQL 17 的每個小版本都有。
- `db.t4g.micro`，1 GB 記憶體。索引只有兩百多個 chunk，夠用。
- 20 GB 的 gp3，有加密，單一 availability zone，不公開。
- 用預設的 parameter group。pgvector 不需要預先載入，`rds.force_ssl` 在 PostgreSQL 17 預設就是 1。沒有要改的參數，就不多建一個。
- deletion protection 關閉，因為這個 stack 本來就要常拆。
- 拆除時不留 final snapshot。資料靠 S3 上的 dump 保存。snapshot 會留在 Terraform 之外繼續收費，第二次拆除還會撞名。dump 可以還原到任何一台新的資料庫，也和本機的做法一致。
- 自動備份保留 1 天，只在環境開著時有用，拆除時一起刪掉。

### ECS

| service | vCPU | 記憶體 | 理由 |
| --- | --- | --- | --- |
| web | 0.25 | 512 MB | 本機實測閒置時約 130 MB |
| api | 0.5 | 1 GB | 本機實測閒置時約 165 MB，留空間給同時進行的串流 |
| worker | 0.5 | 1 GB | 閒置時約 115 MB，但修正迴圈會另開 process 跑回歸閘門 |
| ops | 0.5 | 1 GB | 和 worker 跑同樣的工作 |

- 全部用 ARM64。比 x86 便宜約兩成，而且在 Apple Silicon 上建 image 不用模擬。
- 三個 service 沒有 task role。程式不呼叫任何 AWS API。
- execution role 只能拉這個專案的三個 image、寫這個專案的 log、讀 `/sales-agent/dev/` 底下的參數。
- 每個 process 只拿到它需要的金鑰。
- 換版失敗時 ECS 會自動退回上一版。換版時先起新的再停舊的（minimum healthy 100%，maximum 200%）。
- 修正迴圈由 worker 自己每十分鐘跑一次，所以不需要 EventBridge Scheduler。

### image tag

service 固定跑 `live` 這個 tag，所以 ECR 的 tag 是可覆寫的。部署就是推一個新的 `live`，再請 service 重啟。

這樣 task definition 只有 Terraform 會改，自動部署不用註冊新的 task definition，deploy role 也就不需要那個權限。每個 image 同時有 git commit 的 tag。要退版時重跑那個 commit 的部署，它會把那個 commit 重新推成 `live`。image 裡的 `APP_VERSION` 是建置時寫入的，所以 trace 上的版本跟著 image 走。

代價是 `live` 會動。ECS 在每次換版開始時把 tag 解析成 digest 並記住，同一次換版裡的 task 都用那個 digest，所以推了新的 `live` 不會讓正在跑的 service 悄悄換版。一次性的 `ops` task 不一樣，它每次啟動都拉當時的 `live`。

### deploy role

自動部署的 workflow 用它，沒有別人用。下表是 workflow 每一步呼叫的 AWS API，以及 `infra/bootstrap/deploy_role.tf` 裡允許它的那一條 statement。

| 步驟 | AWS action | 資源範圍 | statement |
| --- | --- | --- | --- |
| 換取憑證 | `sts:AssumeRoleWithWebIdentity` | trust policy：只有這個 repo 的 `main` | trust policy |
| 每個 target 開頭的帳號檢查 | `sts:GetCallerIdentity` | 不需要權限 | |
| 查環境 | `ecs:DescribeClusters` | 這個 cluster | `SeeWhetherTheEnvironmentIsUp` |
| 查環境、換版時輪詢、查一次性 task 要用的網路 | `ecs:DescribeServices` | 這個 cluster 的 `web`、`api`、`worker` | `RollProjectServices` |
| 登入 registry | `ecr:GetAuthorizationToken` | `*`，AWS 沒有更小的範圍 | `LogInToTheRegistry` |
| 推 image | `ecr:BatchCheckLayerAvailability`、`ecr:InitiateLayerUpload`、`ecr:UploadLayerPart`、`ecr:CompleteLayerUpload`、`ecr:PutImage`、`ecr:BatchGetImage` | 三個 repository | `PushProjectImages` |
| 跑 migration、同步 index | `ecs:RunTask` | `ops` 這個 task definition，而且只能在這個 cluster | `RunTheOpsTask` |
| 同上，把 execution role 交給 task | `iam:PassRole` | 只有 execution role，只能交給 `ecs-tasks.amazonaws.com` | `HandTheExecutionRoleToEcsTasks` |
| 等 task 結束、讀 exit code、讀 task 的 image digest | `ecs:DescribeTasks` | 這個 cluster 的 task | `WatchProjectTasks` |
| 印出 task 的 log | `logs:GetLogEvents` | `ops` log group 裡 `ops/` 開頭的 stream | `ReadTheLogOfOpsTasks` |
| 換版 | `ecs:UpdateService` | 這個 cluster 的三個 service | `RollProjectServices` |
| 找出每個 service 的 task | `ecs:ListTasks` | `*`，但條件限定這個 cluster。AWS 沒有更小的範圍 | `ListTheTasksOfProjectServices` |
| 查 digest 掛著哪些 tag | `ecr:DescribeImages` | 三個 repository | `NameTheCommitOfARunningImage` |
| smoke | 不呼叫 AWS | | |

image 的 layer 快取放在 GitHub，不放 ECR，所以不需要從 ECR 拉 image 的權限。

它做不到的事，都用 IAM policy simulator 對這份 policy 確認過：

- 跑 `db-dump`、`db-restore` 或任何 service 的 task definition，或在別的 cluster 跑 task。
- 把 `database-backup` 這個 role 交給 task。
- 註冊新的 task definition、刪 service、停 task、進 container 執行指令。
- 刪 image、推到別的 repository。
- 讀 service 的 log、讀 dump task 的 log。
- 直接讀 SSM 參數、Terraform state、資料庫 dump。
- 改自己的權限。

但要知道一件事：能推 image 又能換版的身分，等於能在有金鑰的 container 裡跑任意程式。能用任意指令跑 `ops` task 也一樣。這是部署權限本身的性質，IAM 擋不住。防線是 trust policy 只認這個 repo 的 `main` 分支，也就是只有合併進 `main` 的程式能用這個 role。所以誰能合併進 `main`，誰就有這些權限。

還有一件事：workflow 會把 `ops` task 的 log 印在 Actions 的 log 裡，migration 的錯誤訊息才看得到。repo 改成公開之後，這些 log 任何人都能讀。目前 migration 與索引同步的輸出沒有顧客資料，但把 repo 公開之前要再看一次。

### 其他

- log 保留 14 天，和 LangSmith 保留 trace 的天數一樣。log group 放在 `bootstrap`，所以拆掉 `app` 之後還查得到。
- 每個資源都有四個 tag：`Project`、`Environment`、`Stack`、`ManagedBy`。在帳單裡可以用 `Stack` 分開兩個 stack 的花費。
- Terraform 限定 `~> 1.15`，AWS provider 限定 `~> 6.75`。確切版本鎖在 `.terraform.lock.hcl`。write-only 屬性與 S3 原生鎖定需要 Terraform 1.11 以上。
- TLS policy 是 `ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09`，只接受 TLS 1.2 與 1.3。

## 費用估計

以下是估計，不是帳單。單價是 2026-12-23 從 AWS Price List API 查到的 `us-east-1` 隨需價格，不含稅，也不含免費額度。

`app` 開著的時候：

| 資源 | 單價 | 每小時 |
| --- | --- | --- |
| Fargate，三個 service 共 1.25 vCPU 與 2.5 GB | $0.03238 / vCPU 小時，$0.00356 / GB 小時 | $0.049 |
| NAT gateway | $0.045 / 小時，另加 $0.045 / GB | $0.045 |
| Application Load Balancer | $0.0225 / 小時，另加 $0.008 / LCU 小時 | $0.023 |
| RDS `db.t4g.micro` | $0.016 / 小時 | $0.016 |
| 三個 public IPv4（load balancer 兩個，NAT 一個） | $0.005 / 個 / 小時 | $0.015 |
| RDS 儲存 20 GB gp3 | $0.115 / GB 月 | $0.003 |
| 合計 | | 約 $0.15 |

一天約 $3.6。整個月不關約 $110。每月 20 美元的預算大約能開 5 天半。

另外有三筆小錢：

- service discovery 用的私有 hosted zone，每建一次且存在超過 12 小時就收 $0.50，不按比例。
- 流量費。示範的流量很小，估計一天不到幾分錢。
- 一次性 task 每次跑幾分鐘，每次不到一分錢。

最貴的三項是 Fargate、NAT gateway、load balancer，加上它們的 public IP 共佔八成五。

可以省的地方與代價：

| 做法 | 每小時省 | 代價 |
| --- | --- | --- |
| 拿掉 NAT gateway，task 改放 public subnet 並配 public IP | 約 $0.035 | task 直接有對外位址，只剩 security group 擋著。和「放 private subnet」的決定不同 |
| api 與 worker 各降到 0.25 vCPU 與 512 MB | 約 $0.020 | 回歸閘門可能記憶體不足，串流多時變慢 |
| worker 改用 Fargate Spot | 約 $0.014 | worker 可能被回收，工作會延後，佇列會重試 |

load balancer 拿不掉。HTTPS、固定網域、路徑分流都靠它。

`bootstrap` 留著的費用：一個月約 $0.05 到 $0.25。幾乎都是 ECR 的 image 儲存，每 GB 每月 $0.10，每個 repository 最多留 10 個 image。S3 上的 state 與 dump 只有幾 MB。SSM 標準參數、ACM 憑證、IAM 都免費。`weiii576.com` 的 hosted zone 每月 $0.50，它原本就在，不屬於這兩個 stack。

## 安全檢查略過的項目

`make infra-security` 用 checkov 檢查兩個 stack。`infra/.checkov.yaml` 略過下面這些，其餘全部通過。

| 檢查 | 內容 | 為什麼略過 |
| --- | --- | --- |
| CKV_AWS_150、CKV_AWS_293、CKV_AWS_157 | load balancer 與資料庫的 deletion protection、Multi-AZ | 這個 stack 就是要能隨時拆，單一 AZ 是決定 |
| CKV_AWS_51 | ECR tag 不可覆寫 | 部署靠覆寫 `live`，理由在上面 |
| CKV_AWS_260 | port 80 對外開放 | 只用來轉到 HTTPS |
| CKV_AWS_378 | target group 用 HTTP | TLS 在 load balancer 結束。後段在 VPC 內，由 security group 限制來源 |
| CKV_AWS_338 | log 至少保留一年 | 決定是短期保留 |
| CKV_AWS_136、CKV_AWS_145、CKV_AWS_158、CKV_AWS_337 | 用自己管理的 KMS key 加密 | 都已用 AWS 管理的 key 加密。自己的 key 每把每月 $1 |
| CKV2_AWS_28 | load balancer 前面加 WAF | 每月至少 $5。目前靠 API 的限流 |
| CKV2_AWS_11、CKV_AWS_91、CKV_AWS_18、CKV2_AWS_62 | VPC flow log、load balancer 與 S3 的存取紀錄、S3 事件通知 | 示範環境不需要，會增加費用與要清理的東西 |
| CKV2_AWS_30、CKV_AWS_129、CKV_AWS_118、CKV_AWS_353、CKV_AWS_65 | RDS 的查詢 log、enhanced monitoring、Performance Insights，ECS 的 Container Insights | 同上 |
| CKV_AWS_161 | RDS 用 IAM 驗證 | 程式用密碼連線 |
| CKV_AWS_144 | S3 跨區複寫 | 資料可以重建 |
| CKV2_AWS_5 | security group 沒有掛在任何資源上 | 誤判。它們掛在 ECS service 上，checkov 看不懂那個寫法 |

### `AUTH_SECRET` 與 `ADMIN_SERVICE_TOKEN` 由 Terraform 產生

這兩個值沒有人需要看到，也不需要和外面的系統對上，所以不請你手動寫入。寫法和資料庫密碼一樣：`app` 產生 64 個字元的隨機字串，用 write-only 屬性寫進 SSM 參數，不進 state。

好處是少兩個手動步驟，也不會有人把同一個值貼到別的地方。web 與 api 讀的是同一個參數，所以兩邊的 token 一定相同。

要知道的事：

- 每次 `make aws-down` 再 `make aws-up`，兩個值都會換新的。登入狀態本來就只有八小時，重建後要重新登入一次。
- 沒有單獨換掉它們的指令。懷疑 token 外洩時，`make aws-down` 再 `make aws-up`。
- GitHub OAuth 的 client ID 與 secret 是 GitHub 發的，允許名單是你決定的，這三個沒辦法產生，所以放在 `bootstrap`。

### 允許名單為什麼是 `帳號:id`

GitHub 的帳號名稱可以改。改掉之後，別人可以註冊同一個名稱。只比對名稱的話，那個人就進得了後台。數字 id 不會變，也不會重複使用。

所以名單的每一項是 `帳號:數字id`，登入時兩個都要和 GitHub 回報的一樣。只寫 id 也安全，但設定檔會變成一串看不出是誰的數字，寫錯了不容易發現。兩個都寫，名稱給人看，id 給程式認。

代價是：你改了 GitHub 帳號名稱之後會被擋在外面，要更新這個參數才能再登入。

核准人記的是帳號名稱。

## 還沒驗證的事

下面這些寫的時候還沒有實際跑過。2026-12-24 第一次 `make aws-up` 與 `make aws-down` 已經成功，驗到了建立順序、資料庫密碼、憑證、SSE 串流。還沒驗到的是還原、線上後台的 GitHub 登入，以及下一段的自動部署。

- 整個 `app` 的建立順序。`terraform plan` 通過，不代表 apply 時每個資源都建得起來。
- 資料庫密碼的寫法：先寫進 SSM 再讀回來給 RDS。這用到比較新的 Terraform 功能，是第一次 apply 最可能出錯的地方。
- 在 RDS 上的 `pg_restore`。本機用同樣的參數還原成功，但本機是 superuser，RDS 的主帳號不是。`vector` extension 的還原要實際跑過才算數。
- `db-dump` 與 `db-restore` 兩個 container 之間的先後與共用磁碟。
- 憑證的 DNS 驗證要多久。
- 第一次連 `sales.weiii576.com` 時，你的 DNS 可能還記著「這個名稱不存在」，最長十五分鐘。`aws-smoke` 在這段時間會失敗，晚點再跑就好。
- 經過真的 load balancer 的 SSE 串流。本機只驗過經過 Next.js 的串流。
- 經過真的 load balancer 與真的 GitHub 的後台登入。本機用正式版的 image 驗過：設了 `AUTH_URL` 之後，登入會導向 GitHub，而且帶的 callback 是 `https://sales.weiii576.com/admin/auth/callback/github`。GitHub 那一段要實際部署才驗得到。
- 用 `for_each` 一次產生兩個 ephemeral 密碼的寫法。計畫通過，apply 沒跑過。

### 自動部署還沒驗證的部分

自動部署寫好的時候環境是關著的。「環境沒開就跳過」對真的帳號跑過，其餘只在本機用假的 AWS CLI 與 IAM policy simulator 驗過。下一次 `make aws-up` 之後要實際部署一次才算數。依照最可能出錯的順序：

1. **改過的 `infra/run-task.sh`。** 它原本從 Terraform output 讀 task definition 與網路設定，現在改成讀 `infra/deploy-names.json` 並向 ECS 查 `worker` service 的網路。`make aws-up` 與 `make aws-down` 也走這條路，所以下一次 `make aws-up` 就會先驗到它，比自動部署還早。
2. **deploy role 的權限。** 從來沒有任何東西用過這個 role。simulator 說十六個 action 都允許，但 simulator 不會告訴你 AWS CLI 實際上還多呼叫了什麼。`ecs:RunTask` 只允許帶版本號的 task definition ARN，而 script 傳的是不帶版本號的名稱。如果第一次部署在 migration 那一步拿到 AccessDenied，就是這裡，要在 policy 加上不帶版本號的 ARN。
3. **Actions 上的 OIDC 換憑證。** trust policy 的 `sub` 要和 GitHub 實際送出的字串一字不差。
4. **確認 image 那一步。** 它假設 ECS 回報的 image digest 和 ECR 上的 digest 是同一個。在 runner 上建出來的 image 如果被推成 manifest list，兩個 digest 會不同，這一步會在部署其實成功時回報失敗。
5. **換版的判定。** 它讀 ECS 的 `rolloutState`。成功、失敗、被取代三種情況的 JSON 是照文件寫的，沒有對到真的失敗過。
6. **runner 上推 image。** 本機推過，runner 上的 Docker 版本與 buildx 設定不同。
7. **smoke 的 SSE 判定。** 它在串流裡找 `event: final`。本機的 fixture 是這個格式，經過 load balancer 的實際輸出要再看一次。

## 已知的限制

- 限流是每個 container 各算各的。api 只開一個 task 時沒有差別。
- execution role 可以讀 `/sales-agent/dev/` 底下的所有參數。三個 service 共用同一個 execution role，所以「web 拿不到模型金鑰」靠的是 task definition 沒有列出它，不是 IAM。要用 IAM 分開，得替每個 service 各建一個 execution role。
- 自動部署只在環境開著時生效。環境關著時合併的東西要等下次開環境時手動補上，見「關掉與再開」。
- 自動部署不會擋住和上一版不相容的 migration。那條限制靠寫 migration 的人遵守，見「migration 的限制」。
- 一次性 task 最多等四十分鐘。超過時那一步失敗，但 task 還在跑，不會被停掉。它結束之前不要重跑部署，否則會有兩個 migration 同時跑。
- worker 沒有健康檢查。worker 的 process 起得來但不做事的時候，ECS 會認為換版成功。
- 每次部署的 smoke 會真的問一次「耳機保固多久？」。那一輪會進 LangSmith，也會被評審。
