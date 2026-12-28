# 避險後 Beta 與淨曝險

首頁「帳戶」區的「避險後 Beta」：永豐與 IBKR 合起來，指數空單拿掉了多少大盤曝險。2026-12-28 使用者要求。

```mermaid
flowchart LR
  P[合併後的部位<br/>永豐＋IBKR] --> V[每個部位的新台幣市值<br/>空單為負]
  B[(maya_sawa_price_bars<br/>一年日線，含加權指數)] --> S[每檔對加權指數的 Beta]
  V & S --> E[多單曝險＝市值 × Beta 相加<br/>空單曝險同樣相加]
  E --> R[避險前＝多單曝險 ÷ 淨值<br/>避險後＝（多單＋空單）÷ 淨值]
```

## 規則

- **Beta**：近一年日報酬對加權指數的斜率，少於 60 筆不算。股票期貨用標的股票；台指、小台、微台固定是 1。
- **美股**對的是台北當天之前的那個紐約收盤，因為紐約比台北晚收。日股與台股用同一天。
- **淨值**：永豐總資產＋IBKR 淨清算價值。嘉信只有總值、沒有個別持股，幣安與場外現金也不算。
- 算不出來的部位（剛上市、選擇權、電子期與金融期）列在 `missing`，畫面會寫「沒算進去」。
- IBKR 沒登入時用最後一次的部位，畫面會寫是哪一天的。
- 這是估計值，不是保證：Beta 會變，日股用台指只能避掉一部分。

## 市值與槓桿（同一天修正）

- 指數期貨市值＝口數 × 點數 × 每點金額（`INDEX_POINT_VALUES`：台指 200、小台 50、微台 10、電子 4000、小電 500、金融 1000、小金 250）。以前漏乘每點金額。
- `futuresContractExposure`、`totalPositionExposure`、`leverageRatio` 是**多單減空單**。以前空單也用加的，避險反而讓槓桿變高。每筆的 `marketValue`、`allocationValue` 仍是正數，方向看 `signedQuantity`。
- 公開的持股名單（`public_selection_from_portfolio`）把指數期貨排在最後：那是避險或看大盤，不是持有的公司，不佔訪客看得到的前三大。

## 開發方法

- 程式：`services/portfolio_beta.py`，在 `/market/portfolio` 合併完所有帳戶後掛上 `beta`；只隨私有端點回傳。算不出來就是 `null`，不影響其他數字。
- 日線由 `price_fallback.py` 每天收盤後收，2026-12-28 起也收加權指數（代號 `TAIEX`）與永豐持有的台股、股期標的。
- 測試：`tests/market/portfolio/test_portfolio_beta.py`、`tests/integrations/test_shioaji_market.py`。倉庫是公開的，只能用假金額。
- 前端：`src/scripts/market/portfolioBeta.ts`。
