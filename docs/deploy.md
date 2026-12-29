# 部署到 AWS

`make images` 建出 web、api、worker 三個 container image。`infra/` 用 Terraform 把它們放上 ECS Fargate，前面是 Application Load Balancer，資料庫是 RDS PostgreSQL。

```
make aws-up
make aws-down
```

這個環境不常駐，只在示範時開。`make aws-down` 會先把資料庫 dump 到 S3 再拆掉環境，`make aws-up` 會還原它。第一次部署的完整步驟、設計決定、費用估計都在 [`infra/README.md`](../infra/README.md)。

## 自動部署

環境開著的時候，commit 一進 `main` 就會自動部署，不用再動手。`.github/workflows/deploy.yml` 依序做這些事：建三個 image 並推上 ECR、用新 image 跑資料庫 migration、把三個 service 換成新 image 並等它們穩定、讓 index 和知識庫與已核准的問答一致、最後從外面打幾個請求檢查。

這把迴圈接起來了：你合併一個知識庫修正的 PR，修正被部署、被寫進 index，worker 的修正迴圈接著驗證它。合併與核准仍然只有你能做。

環境關著的時候，workflow 查到環境不在就結束，十幾秒，不建任何東西，也不算失敗。

| 想做的事 | 指令 |
| --- | --- |
| 手動部署目前的 commit | `make aws-deploy`，或在 GitHub 的 Actions 頁執行 `deploy` |
| 看線上是哪一版 | `make aws-live` |
| 看環境開著沒 | `make aws-environment` |

部署失敗時 ECS 會讓舊版繼續服務。migration 不會自動退回，所以每個 migration 都要讓上一版程式還能跑。只要設定一次的步驟、每一步失敗時怎麼處理、migration 的限制，都在 [`infra/README.md`](../infra/README.md) 的「自動部署」一節。
