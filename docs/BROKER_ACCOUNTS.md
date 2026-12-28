# 所有帳戶的總資產與報酬率（含嘉信與場外現金）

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

目前的總資產依序加上：永豐 → IBKR → 幣安 → 嘉信 → 場外現金。

- 嘉信 `merge_schwab_into_portfolio()`：最新一筆 × USD/TWD（取 IBKR 匯率，沒有就用幣安的），放進 `regions.overseas`。超過 30 天沒更新就不加，免得忘了更新的數字一直算在裡面。
- 場外現金 `merge_cash_into_portfolio()`：不在任何券商的錢（銀行、現金），新台幣，自己一區 `regions.cash`。金額不會自己變，所以沒有期限，要改就在 Palais 再輸入一次。

淨曝險、槓桿與「避險後 Beta」見 `docs/PORTFOLIO_BETA.md`。

## 每日總值與報酬率（`services/account_series.py`）

```mermaid
flowchart TD
  TW[永豐每日總值] --> S
  IB[IBKR 自己的每日淨值<br/>POST /pa/performance，一天讀一次] --> S
  IBS[每天最後一次合併快照的 IBKR] -->|補 IBKR 還沒給的日子| S
  BN[每天最後一次合併快照的幣安] --> S
  HAND[人工輸入：嘉信、場外現金] --> S
  FX[當天的美元匯率] --> S
  S[每一天：全部帳戶換成新台幣相加] --> G{這個帳戶那天有紀錄？}
  G -->|有| V[用當天或之前最近一筆]
  G -->|比第一筆還早| E[用第一筆往前推，並標示為估計]
  V & E --> R[報酬率＝當天總值 ÷ 第一天總值 − 1]
```

- **每個帳戶都從第一天算起。** 2026-12-25 使用者指出報酬率只反映一個帳戶：以前帳戶第一次出現那天才算入金，較晚才有紀錄的帳戶，本金就沒有算進去。
- 帳戶之間互相轉帳會抵銷，不影響報酬率。從外面存進來或提走的錢仍然會看起來像賺賠；IBKR 近一年沒有這種進出（起始值 ×（1＋累積報酬）每天都等於淨值）。
- `returnBasis.estimated` 列出哪些帳戶在哪一天以前是估計值。要變準確：在 Palais 對應的卡片輸入那段時間的金額，「資料時間」填當時的日期（最多一年前）。
- 任何一個帳戶讀不到就回 503，不用少一個帳戶的數字頂著。
- 公開範圍只有 `GET /market/portfolio/returns`：要登入，只有百分比、日期與帳戶名稱，沒有金額（docs/PUBLIC_API.md）。

## 開發方法

- 驗證在 `broker_snapshot_values()`：數字非負、現金不可大於總值、帳號只留末 4 碼；`BROKERS` 白名單決定幣別。
- 每次同步新增一列（不覆蓋），時間由伺服器記錄，之後可畫歷史曲線。
- 測試：`tests/market/test_broker_snapshot_values.py`、`tests/market/test_combined_return.py`、`tests/market/portfolio/test_all_accounts.py`。
- 2026-12-25 重算報酬率：先拿 IBKR 一年的每日淨值核對有沒有出入金，再改算法；金額只在資料庫，不寫進程式、文件與測試。
- API 核准後：排程呼叫 Trader API，用同一個函式寫入，`source="api"`；前端不用改。
