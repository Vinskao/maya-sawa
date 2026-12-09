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

## 併入總資產

`merge_schwab_into_portfolio()`（`services/schwab_account.py`）在 IBKR、Binance 之後執行：最新一筆快照 × USD/TWD（取 IBKR 匯率，沒有就用 Binance 的）加進 `totalAssetsEstimated`、`cashBalance`、`regions.overseas` 與 `regions.total`，公式字串加上 `Schwab N`，原始數字放 `portfolio.schwab`。超過 30 天的快照或拿不到匯率時跳過。總覽在下一次投資組合刷新後才反映新的同步。

## 歷史圖表（每日總值＝台股＋IBKR＋嘉信）

`_portfolio_history` 的 `totalAssets` 是三者相加，`taiwanAssets`、`ibkrAssets`、`schwabAssets` 是各自的明細：
- 台股：`maya_sawa_taiwan_portfolio_daily_history`。
- IBKR：`ibkr_daily_twd()` 取 `maya_sawa_portfolio_history` 每個台北日最後一筆快照的 `snapshot.ibkr.twd.netLiquidation`，資料從開始記錄合併快照的那天起才有。
- 嘉信：`schwab_daily_twd()` 用每筆快照乘上最新匯率換算。
- 各帳戶在沒有新資料的日子沿用最近一筆。

`returnHistory` 是串接每日報酬算出的累積報酬率。帳戶第一次出現的那天視為入金，不算報酬。公開的報酬率圖只用這個欄位。

## 開發方法

- 驗證在 `broker_snapshot_values()`：數字非負、現金不可大於總值、帳號只留末 4 碼；`BROKERS` 白名單決定幣別。
- 每次同步新增一列（不覆蓋），時間由伺服器記錄，之後可畫歷史曲線。
- 測試：`tests/market/test_broker_snapshot_values.py`。
- API 核准後：排程呼叫 Trader API，用同一個函式寫入，`source="api"`；前端不用改。
