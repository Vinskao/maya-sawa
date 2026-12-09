# 外部券商帳戶快照（嘉信 Schwab）

Palais 的「嘉信帳戶」窗口只存三個數字：資料時間、總值、現金部位。持股由兩者相減算出。

```mermaid
flowchart LR
  U[TY 在 Palais 輸入<br/>總值＋現金] -->|POST /api/market/broker-accounts/schwab| A[Astro 代理<br/>帶 Bearer]
  A -->|POST /market/broker-accounts/schwab/snapshots<br/>需 manage-users 角色| M[maya-sawa]
  M --> DB[(maya_sawa_broker_account_snapshot)]
  P[Palais 讀取<br/>palais-checker 也可讀] -->|GET /market/broker-accounts/schwab| M
  API[(未來：Schwab Trader API)] -.->|source=api 寫同一張表| M
```

## 數字對應（2026-12-09 依 App 畫面確認）

| 欄位 | Schwab App「賬戶總結」 | Trader API（待接） |
|---|---|---|
| 總值 | 淨清倉價值 | `liquidationValue` |
| 現金 | **現金轉存計劃賬戶**（Cash sweep）。「現金餘額」可能是 0，不要用 | `cashBalance` ＋ sweep／`totalCash` |
| 持股 | 買入股票價值（＝總值−現金） | `longMarketValue` |

不放：可用於交易的資金、各種購買力（是額度不是資產）。此帳戶「融資餘額」為正值、等於現金轉存，代表貸方餘額，不是借款。

## 開發方法

- 驗證在 `broker_snapshot_values()`：數字非負、現金不可大於總值、帳號只留末 4 碼；`BROKERS` 白名單決定幣別。
- 每次同步新增一列（不覆蓋），時間由伺服器記錄，之後可畫歷史曲線。
- 測試：`tests/market/test_broker_snapshot_values.py`。
- API 核准後：排程呼叫 Trader API，用同一個函式寫入，`source="api"`；前端不用改。
