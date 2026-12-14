# 部署前測試關卡

推到 `main` 後，GitHub Actions（`.github/workflows/test.yml`，含一個 Redis）跑整套 pytest；
Jenkins 第一步等同一個 commit 通過才繼續建置和部署。測試不在 Jenkins 節點上跑，因為節點很小。

```mermaid
flowchart LR
  P[push 到 main] --> A[GitHub Actions：pytest]
  P --> J[Jenkins：Wait for tests]
  A -- success --> J
  J -- success --> B[建映像並部署]
  J -- 失敗／取消／40 分鐘沒結果 --> X[中止，不部署]
```

## 開發方法

- 等待邏輯在 `scripts/wait_for_tests.py`，測試在 `tests/automation/test_wait_for_tests.py`。
- 測試要用的檔案必須進版控；`.gitignore` 的 `*.bin` 曾讓範例檔只存在本機。
- `ci/**` 分支與 pull request 只跑測試，不部署。
