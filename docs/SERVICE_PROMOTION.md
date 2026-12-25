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
  Q[(同業比較的結論<br/>market_ai_analysis: peer)] -->|台北 8–12 點，一天一組| M[comparison_promo.pick] --> O
  S[(資料卡快照<br/>maya_sawa_share_card)] -->|台北 18–22 點，一天一張| N[card_promo.pick] --> O
  G[(當天的精讀與錄音)] -->|台北 10–18 點，一天一篇| Y[invitation_promo.pick] --> O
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

## 同業比較系列

2026-12-24 使用者同意上線。每一組同業比較（`/tools/peers/<組>`）自己發一篇，和「一天一個服務」分開排，不佔服務的輪次。

1. 台北 08:00–12:00 的第一輪，一天一組；服務貼文 12:00 之後才發，兩者不會撞在一起。
2. 沒發過的先發，公司多的優先。全部發過後，隔 28 天而且結論改過才再發。
3. 文字是比較表已經存好的結論加固定開頭與結尾，發文時不經模型。
4. 圖片由 `GET /market/publishing/comparisons/{組}/post.png`（貼文）與 `preview.png`（分享連結的預覽）即時畫出；`GET /market/publishing/cards/stock/{代號}/latest.png` 是單檔股票的預覽。前端 `/api/share-image` 轉接，畫不出來時用固定圖。
5. 開關同 `SERVICE_PROMOTION_ENABLED`。LINE 週報提到的那一組也附上比較表連結。

## 資料卡系列

2026-12-25 使用者指示：把整個產品掃一遍，能發文的內容都做成模組、能分享、放進推廣名單。每一種資料卡（`/tools/cards/<種類>/<期別>`）一天發一張，和服務、同業比較分開排。種類、規則與開發方法見 [SHARE_CARDS.md](SHARE_CARDS.md)。開關是 `SHARE_CARD_PROMOTION_ENABLED`，使用者看過文字與圖片後才開。

## 有影片的服務

2026-12-25 使用者指示：介紹影片也要可分享、可推廣。前端 `promos.json` 裡的服務多一個 `video`（只准本站 `/assets/media/*.mp4`），那個服務的貼文就用**真的影片**發，不用圖片。

```mermaid
flowchart TD
  P[promos.json<br/>服務有 video] --> S{影片開關}
  S -->|關| W[這個服務跳過，先挑別的]
  S -->|開| O[(outbox)]
  O --> T[Threads<br/>VIDEO 容器] & I[Instagram<br/>REELS 容器]
  T & I --> Z{處理好了嗎<br/>每 10 秒看一次，最多 5 分鐘}
  Z -->|FINISHED| G[發布]
  Z -->|ERROR 或太久| R[沒有發出，下一輪再試]
  O --> F[Facebook<br/>/videos 帶影片網址] --> G
  O --> L[LinkedIn<br/>下載影片再上傳] --> G
```

| 平台 | 發法 | 檔案規定（官方文件，2026-12-25 查） |
|---|---|---|
| Threads | `media_type=VIDEO`、`video_url`、`text`，等 `status` 變 `FINISHED` | MP4、不能有 edit list、moov 在檔頭、H.264 4:2:0、23–60 fps、5 分鐘內 |
| Instagram | `media_type=REELS`、`video_url`、`caption`、`share_to_feed`；封面用 `thumb_offset`（`cover_url` 只收 JPEG） | 同上，3 秒到 15 分鐘、300 MB 內 |
| Facebook 粉專 | `POST /{page}/videos`，`file_url` 與 `description` 一次完成 | 文件沒寫大小與處理時間；逾時算「結果不明」，不重送 |
| LinkedIn | `/v2/assets` 用 `feedshare-video`，`PUT` 上傳且不帶 token，貼文 `shareMediaCategory: VIDEO` | 文件沒寫 `/v2` 的影片上限；新版是 `/rest/videos` |

- 影片節點沒有 `shares` 欄位，Facebook 影片的分享數讀不到，記為 0。
- 還沒真的發過。第一次發出後要到四個平台各看一次，並用 `tests/social/test_social_video.py` 補上真實回應。
- 後端要比前端先上線：不認得 `video` 的舊版會把它當圖片貼文。

## 分享會邀請函系列

2026-12-25 使用者指示：每日精讀包裝成研討會邀請函。錄音做好後（台北 10–18 點）一天一篇，只發當天的，連到 `/tools/reading/<日期>`；過了當天就算排進去也不再送。
內容、圖片與 LINE 的發送日見 [INVITATIONS.md](INVITATIONS.md)。

## 開關與設定

| 名稱 | 說明 |
|---|---|
| `SERVICE_PROMOTION_ENABLED` | `k8s/deployment.yaml`，`true` 才會挑新貼文。關掉後，已排入的也不再送。使用者看過 21 則文字後，2026-12-24 同意開啟 |
| `SERVICE_PROMOTION_VIDEO_ENABLED` | `k8s/deployment.yaml`，`true` 才會發有影片的服務。關著時那個服務不排，其他服務照發；已排入還沒送的也不再送。使用者看過影片與文字後，2026-12-25 同意開啟 |
| `SHARE_CARD_PROMOTION_ENABLED` | `k8s/deployment.yaml`，`true` 才會發資料卡。關著的時候，資料卡照樣每天做、可以分享，只是不自動發。使用者看過 16 張圖與文字後，2026-12-25 同意開啟 |
| `INVITATION_PROMOTION_ENABLED` | `k8s/deployment.yaml`，`true` 才會發分享會邀請函。使用者 2026-12-25 看過文字與圖片後同意，已開 |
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
4. 同業比較的規則與圖片在 `comparison_promo.py`，測試是 `tests/social/test_comparison_promo.py`；換行、字級用假的量字函式測，成品再用真實資料畫一張人工看。
5. 影片發法的測試是 `tests/social/test_social_video.py`：處理中要等、處理失敗要寫出原因、逾時不重送、沒有影片的貼文和以前一樣。
6. 改挑選規則前，先看 `promotion` 的實際數字。
