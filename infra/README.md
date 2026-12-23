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
- GitHub OIDC provider 與一個 deploy role，只有這個 repo 的 `main` 分支能用。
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

後台用 GitHub 登入。GitHub 的 OAuth App 只能填一個 callback URL，所以本機和正式環境各要一個 App。本機那個的步驟在根目錄 README 的「後台」一節。這裡建正式環境的。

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

`aws-up` 發現 bucket 裡有 dump，就還原它，再補跑 migration 與索引同步。

不要直接跑 `terraform destroy`。那樣不會先 dump，資料庫的內容會消失。

### dump 與還原怎麼跑

資料庫在 private subnet，你的電腦連不到。所以 dump 與還原都是一次性的 ECS task，在 VPC 裡面跑。

每個 task 有兩個 container，共用一個暫存磁碟：

- `db-dump`：官方 `postgres` image 跑 `pg_dump`，成功後官方 `aws-cli` image 把檔案上傳到 S3。
- `db-restore`：`aws-cli` 先下載，成功後 `postgres` 跑 `pg_restore --clean --if-exists`。

只有這兩個 task 有 task role。它只能讀寫 dump 那一個檔案。

dump 固定寫到同一個 key。bucket 有版本，舊的 dump 保留 5 份，最多 30 天。

## 日常操作

| 指令 | 做什麼 |
| --- | --- |
| `make aws-push` 然後 `make aws-redeploy` | 部署新版程式或新的知識庫內容 |
| `make aws-migrate` | `alembic upgrade head` |
| `make aws-seed` | `python -m sales_core.seed seeds/products.yaml` |
| `make aws-reindex` | `python -m sales_core.index.cli`，可加 `DOC=<路徑>` |
| `make aws-loop` | `python -m sales_core.fixes.cli` |
| `make aws-langsmith-setup` | `python -m sales_core.feedback.review_setup` |
| `make aws-db-dump`、`make aws-db-restore` | 單獨 dump 或還原 |
| `make aws-logs PROCESS=web` | 看 log，可以是 `web`、`api`、`worker`、`ops` |
| `make aws-app-plan` | 只看計畫，不改東西 |

一次性工作都用 `ops` 這個 task definition。它跑的是 api 的 image，只換掉指令。`infra/run-task.sh` 負責啟動 task、等它結束、印出 log，exit code 不是 0 就失敗。

知識庫放在 image 裡。合併一個知識庫修正的 PR 之後，要 `git pull`、`make aws-push`、`make aws-redeploy`、`make aws-reindex`。`worker` 每十分鐘會自己跑一次修正迴圈，也可以用 `make aws-loop` 立刻跑。

## 檢查

| 指令 | 需要 AWS 憑證 | 做什麼 |
| --- | --- | --- |
| `make infra-check` | 不用 | `terraform fmt -check` 與兩個 stack 的 `terraform validate` |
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

表中前四個指令 CI 也會跑。`make aws-app-test` 需要憑證，所以 CI 不跑。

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
- 部署失敗時 ECS 會自動退回上一版。
- 修正迴圈由 worker 自己每十分鐘跑一次，所以不需要 EventBridge Scheduler。

### image tag

service 固定跑 `live` 這個 tag，所以 ECR 的 tag 是可覆寫的。部署就是推一個新的 `live`，再請 service 重啟。

這樣 task definition 只有 Terraform 會改，CD 不用註冊新的 task definition，deploy role 也就不需要那個權限。每個 image 同時有 git commit 的 tag，要退版時把舊的 commit 重新標成 `live`。image 裡的 `APP_VERSION` 是建置時寫入的，所以 trace 上的版本跟著 image 走。

### deploy role

給之後的 CD 用。現在還沒有任何 workflow 用它。它能做的事：

- 推 image 到這三個 repository。
- 查看與重啟這個 cluster 的 service。
- 在這個 cluster 跑 `ops` task，並查看 task。

它不能改 Terraform 管的任何東西，也不能直接讀金鑰。但要知道一件事：能推 image 又能重啟 service 的身分，等於能在有金鑰的 container 裡跑任意程式。這是部署權限本身的性質。防線是 trust policy 只認這個 repo 的 `main` 分支。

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

到目前為止沒有執行過 `terraform apply`。下面這些只有實際建一次才知道。

- 整個 `app` 的建立順序。`terraform plan` 通過，不代表 apply 時每個資源都建得起來。
- 資料庫密碼的寫法：先寫進 SSM 再讀回來給 RDS。這用到比較新的 Terraform 功能，是第一次 apply 最可能出錯的地方。
- 在 RDS 上的 `pg_restore`。本機用同樣的參數還原成功，但本機是 superuser，RDS 的主帳號不是。`vector` extension 的還原要實際跑過才算數。
- `db-dump` 與 `db-restore` 兩個 container 之間的先後與共用磁碟。
- 憑證的 DNS 驗證要多久。
- 第一次連 `sales.weiii576.com` 時，你的 DNS 可能還記著「這個名稱不存在」，最長十五分鐘。`aws-smoke` 在這段時間會失敗，晚點再跑就好。
- deploy role 的權限夠不夠。還沒有 workflow 用過它。
- 經過真的 load balancer 的 SSE 串流。本機只驗過經過 Next.js 的串流。
- 經過真的 load balancer 與真的 GitHub 的後台登入。本機用正式版的 image 驗過：設了 `AUTH_URL` 之後，登入會導向 GitHub，而且帶的 callback 是 `https://sales.weiii576.com/admin/auth/callback/github`。GitHub 那一段要實際部署才驗得到。
- 用 `for_each` 一次產生兩個 ephemeral 密碼的寫法。計畫通過，apply 沒跑過。

## 已知的限制

- 限流是每個 container 各算各的。api 只開一個 task 時沒有差別。
- execution role 可以讀 `/sales-agent/dev/` 底下的所有參數。三個 service 共用同一個 execution role，所以「web 拿不到模型金鑰」靠的是 task definition 沒有列出它，不是 IAM。要用 IAM 分開，得替每個 service 各建一個 execution role。
- 還沒有自動部署。合併到 `main` 之後要自己跑 `make aws-push` 與 `make aws-redeploy`。
