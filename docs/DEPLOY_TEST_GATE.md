# 部署前測試關卡

推到 `main` 後，GitHub Actions（`.github/workflows/test.yml`，含一個 Redis）跑整套 pytest；
Jenkins 第一步等同一個 commit 通過才繼續建置和部署。測試不在 Jenkins 節點上跑，因為節點很小。

```mermaid
flowchart LR
  P[push 到 main] --> A[GitHub Actions：pytest]
  P --> J[Jenkins：Wait for tests]
  J -- 斷線：20 秒後再問 --> J
  A -- success --> J
  J -- success --> B[建映像並部署]
  J -- 失敗／取消／40 分鐘沒結果 --> X[中止，不部署]
```

## 開發方法

- 等待時連線中斷、逾時或 GitHub 回 5xx／429，20 秒後再問，最多等 40 分鐘；憑證被拒則立刻中止。只有看到 success 才部署（2026-12-26 一次斷線讓建好的前端沒有上線）。
- 等待邏輯在 `scripts/wait_for_tests.py`，測試在 `tests/automation/test_wait_for_tests.py`。
- 測試要用的檔案必須進版控；`.gitignore` 的 `*.bin` 曾讓範例檔只存在本機。
- `ci/**` 分支與 pull request 只跑測試，不部署。

## 前後端共用範例資料

`contracts/market-status.json` 是首頁市場狀態列的範例回應。本 repo 測試確認後端仍輸出這個形狀；
frontend 的 `tests/fixtures/contracts/market-status.json` 是同一份，前端 CI 會比對兩邊，不一致就擋下部署。
改欄位時：先改這裡與後端測試，推上 `main`，再把檔案複製到 frontend。其他端點要共用時照同樣做法新增。

## 部署後冒煙檢查

`scripts/smoke.py` 只讀正式站：首頁、後端健康、行情、登入伺服器、Gateway 拒絕匿名、聊天路由。
不登入、不寫資料、不呼叫付費模型（所以只確認聊天路由活著，不確認回答內容）。
Jenkins 在 maya-sawa 部署完跑一次；GitHub Actions `Production smoke` 每 3 小時跑一次，涵蓋只部署前端的情況。
失敗代表正式站有問題，部署不會自動回滾。

```mermaid
flowchart LR
  D[maya-sawa 部署完成] --> S[smoke.py]
  C[每 3 小時] --> S
  S -- 失敗 --> N[Jenkins／GitHub 顯示紅燈，人工處理]
```
