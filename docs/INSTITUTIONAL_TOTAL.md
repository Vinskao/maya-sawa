# 外資現貨買賣超（大買／大賣）

首頁和盤前訊息都要回答「外資有沒有大買大賣」。以前只有台指期口數，現在加上全市場現貨的買賣超金額（證交所三大法人買賣金額統計表 BFI82U），並用同一套規則判斷「大」。

```mermaid
flowchart LR
  T[證交所 BFI82U<br/>每交易日 17:45 台北] --> C[InstitutionalTotalCollector<br/>啟動補 45 天、之後補 3 天]
  C --> D[(maya_sawa_market_institutional_total)]
  D --> L[classify：大買超／買超／持平／賣超／大賣超]
  L --> A[GET /market/dashboard/institutional-total]
  L --> F[foreign_flow.current：現貨 + 台指期]
  F --> TW[台股盤前摘要「🏦 外資動向」]
  F --> US[美股盤前訊息與播報]
  A --> H[首頁條狀元件]
```

## 規則：什麼叫「大」
- 外資 = 外資及陸資（不含外資自營商）＋外資自營商的買賣差額；自營商 = 自行買賣＋避險。
- **大買超／大賣超**：單日淨額至少 **100 億元**，且至少是近 20 日平均單日淨額（取絕對值）的 **1.5 倍**。歷史不足 5 天時只看 **200 億元**。
- 淨額小於 1 億元算持平；其餘是買超／賣超。同時顯示連續買超或賣超的天數。
- 門檻是預設值，寫在 `institutional_total.py` 最上方，要調只改那裡並補測試。

## 開發方法
- 程式：`maya_sawa/services/institutional_total.py`（解析、分類、文字、收集器）、`databases/institutional_total_db.py`、`api/market.py` 的 `get_institutional_total`、`services/foreign_flow.py` 的 `combined`／`current`、`services/news_digest.py` 的 `foreign_section`。
- 測試：`tests/market/test_institutional_total.py`（真實回應 fixture `tests/fixtures/twse/bfi82u_20261204.json`）、`test_foreign_flow.py`、`test_news_digest.py`。
- 假日與未公布的日子回「沒有符合條件的資料」，不會寫入；週末不請求；已存的日子不重複請求。
- 任何一邊（現貨或期貨）讀不到、或最新資料超過 4 天，就只顯示另一邊，兩邊都沒有就不顯示這一段，不影響其他盤前內容。

## 限制
- 這是全市場金額，不是個股；個股外資買賣超在持股籌碼摘要。
- 證交所公布前（約 15:30 至 17:00）當天的值還拿不到，盤前訊息用的是前一個交易日。
- 「大」是相對最近 20 日的規模，不是絕對的好壞；不構成買賣建議。

2026-12-06：首頁跑馬燈下方改以相對大小為主（外資 `ratio`、投信 `trustRatio`，皆為相對近 20 日平均單日淨額的倍數）；歷史不足 5 日時才退回顯示億元金額。

## 外資現貨×期貨對照（2026-12-07）

`foreign_flow.cross` 在現貨與台指期最新日期相同時，於盤前「外資動向」最後加一段：當天兩邊方向是否相反、期貨未平倉淨部位比前一日增減幾 %（淨空單減少＝回補空單，不是翻多）、近 5 個共同交易日累計方向。期貨「交易口數淨額」是當天的買賣，「未平倉淨額」才是手上部位，兩者不可混用。
