# 回饋系統：看完、聽完就按一下

2026-12-25 使用者指示：每一份報告看完、每一支影片看完就自動出現選項按鈕；各個社群也要想辦法鑲進去；全部存進資料庫，在皇宮看得到有沒有收到。
**目前只確保收得到資料，還不拿來調整網站。**

```mermaid
flowchart LR
    P[網站：報告、分析、精讀、影片] -->|捲到底或播完，自動出現| B[瀏覽器]
    X[社群貼文、YouTube、Podcast、信件] -->|連到 /feedback/管道/項目| B
    B -->|POST /api/market/feedback| F[前端伺服器<br/>檢查格式]
    F -->|/market/internal/feedback<br/>X-Internal-Secret| D[(maya_sawa_feedback)]
    L((LINE)) -->|按鈕 postback| H[/line/webhook/] --> D
    D --> A[/market/admin/feedback/]
    A --> C[皇宮：回饋收件]
    C -->|測試一下| F
```

## 存什麼、不存什麼

資料表 `maya_sawa_feedback`，一個人對一項內容在一個管道只有一列，改變心意就改那一列。

| 欄位 | 內容 |
|---|---|
| `visitor` | 網站是瀏覽器自己產生的隨機代號；LINE 是單向代碼，**每項內容都不同**，看不出兩則回饋是不是同一個人 |
| `channel` | `site`、`line`、`threads`、`facebook`、`instagram`、`linkedin`、`youtube`、`podcast`、`email` |
| `kind`、`target` | 看的是什麼：精讀日期、`2330.7`（個股與第幾版分析；不用 `@`，Threads 會當成提及）、`volume-week.2026-12-25`（資料卡與期別）、影片名稱。字串與前端 `src/scripts/feedback/feedback.ts` 一致，兩邊都有測試 |
| `answer` | `useful` 有幫助、`okay` 普通、`unclear` 不太懂；空的代表按鈕出現過但沒有按 |
| `reason` | 只在後兩個答案後問：太長、太難、都知道了、內容有誤、聲音不清楚。可以不答 |
| `votes` | 平常是 1；從平台讀回來的總數（投票、按讚）一列存一個數字 |
| `shown_at`、`answered_at` | 出現與回答的時間 |

不存姓名、帳號、LINE 使用者代號、IP、瀏覽器資訊、頁面網址，也沒有任何可以打字的欄位。`tests/api/test_feedback.py` 會檢查欄位清單；加欄位前先改測試並更新隱私權說明。

## 上限

一位訪客一天最多 80 列、全部一天最多 5,000 列，超過就不收。已經出現過的那一項，回答永遠收得到。

## 端點

| 方法與路徑 | 誰能用 | 說明 |
|---|---|---|
| `POST /market/internal/feedback` | 前端伺服器（`X-Internal-Secret`） | `visitor`、`channel`、`kind`、`target`，可加 `answer`、`reason`。只收固定的字，其他回 422 |
| `GET /market/admin/feedback?days=30` | 皇宮讀者 | 每個管道的出現、回答次數與最後一次時間；沒有資料的管道也列出來 |

`kind = test` 是皇宮的測試按鈕：走完整條路進資料庫，但不算進任何數字，只顯示最後一次測試的時間。

## 開發方法

1. 先寫資料規則的測試：同一列更新、換答案要清掉舊原因、上限、測試不計入、欄位清單、權限。
2. 讚不等於「有幫助」，另外算一欄，不混進回答數。
3. LINE 的代碼用 HMAC（channel secret＋內容＋使用者代號）算，存進去的東西沒有辦法倒推，也連不起兩則回饋。

執行：`poetry run python -m pytest tests/api/test_feedback.py tests/line/test_line_invitation.py -q`
