# 服務推廣系統

2026-12-24 使用者指示：**以後每一個服務都透過這套系統推廣。** 每個服務在前端有一個獨立入口（`/tools/<id>`，免登入），這裡每天挑一個服務發一篇，並記錄哪一篇真的帶人來。

入口頁、貼文文字與圖片放在前端倉庫（`docs/STANDALONE_TOOLS.md`）；發送、重試、絕不重發沿用 [SOCIAL_PUBLISHING.md](SOCIAL_PUBLISHING.md) 的 outbox。

## 流程

```mermaid
flowchart TD
  C[前端 promos.ts<br/>每個服務至少三個角度] -->|/api/tools/promos.json| P{今天發過了嗎}
  P -->|發過，或不在 12–22 點| X[等下一輪]
  P -->|還沒| K[service_promo.pick<br/>挑一篇]
  V[(近 90 天訪客<br/>tool_open)] --> K
  K --> O[(outbox<br/>service:服務.角度:輪次)]
  O --> T[Threads] & F[Facebook] & I[Instagram] & L[LinkedIn]
  T & F & I & L -->|連結帶 utm| E[獨立入口]
  E -->|從哪來、哪一篇| V
  T & F & I -->|每 6 小時讀瀏覽、讚、回覆| R[有新回覆就 Telegram 通知]
  V --> D[Palais 推廣表]
  O --> D
```

## 怎麼挑

1. 發過最少次的服務先發，所以**新服務一上線就排第一個**。
2. 次數一樣時，帶來最多人的服務先發；第一輪還沒有成效可看，照網站清單的順序。「帶來」只算從社群、搜尋等來源進來的人，直接開啟頁面的不算（包含我們自己測試）。
3. 先用沒發過的角度。全部用完後，只重發曾帶人來的那一篇，而且隔 30 天以上。
4. 發了三篇都沒有人點的服務，休息 28 天再試。

一天一篇，台北時間 12:00 之後的第一輪送出。網站或統計讀不到時，那一輪跳過，不影響個股分析的發文。

## 開關與設定

| 名稱 | 說明 |
|---|---|
| `SERVICE_PROMOTION_ENABLED` | `k8s/deployment.yaml`，`true` 才會挑新貼文。關掉後，已排入的也不再送。使用者看過 21 則文字後，2026-12-24 同意開啟 |
| `SOCIAL_PUBLISH_ENABLED` | 整個發文系統的總開關（Jenkins） |
| `SERVICE_PROMOTION_SITE` | 測試用，預設正式站 |

## 看結果

`GET /market/admin/north-star`（擁有者）多了兩段，Palais 的面板直接顯示：

- `tools`：近 7 天每個入口的訪客數、有操作的人數、來源、哪一篇帶來的。
- `promotion`：每一篇的狀態、連結、瀏覽、讚、回覆、帶來幾人，以及下一篇是什麼。

讀不到的數字不顯示，不當成 0。LinkedIn 個人檔案的反應需要額外權限，讀不到。Instagram 說明欄不能放連結，所以那裡帶來的人會算在「直接進入」。

## 開發方法

1. 規則是純函式（`pick`），先寫 `tests/social/test_service_promo.py`：輪流、新服務插隊、一天一篇、沒人看就休息、只重發有效的。
2. 平台與網站以假物件代替，測試不連網。前端給的清單先驗證（只准本站路徑、長度限制）才會發。
3. 新增服務不用改這個倉庫；只改前端的 `catalog.ts` 與 `promos.ts`。
4. 改挑選規則前，先看 `promotion` 的實際數字。
