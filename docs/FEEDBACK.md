# 回饋系統：看完、聽完就按一下

2026-12-25 使用者指示：每一份報告看完、每一支影片看完就自動出現選項按鈕；各個社群也要想辦法鑲進去；全部存進資料庫，在皇宮看得到有沒有收到。
**目前只確保收得到資料，還不拿來調整網站。**

```mermaid
flowchart LR
    P[網站：報告、分析、精讀、影片] -->|捲到底或播完，自動出現| B[瀏覽器]
    X[社群貼文、YouTube、Podcast、信件] -->|連到 /feedback/管道/項目| B
    B -->|POST /api/market/feedback| F[前端伺服器<br/>檢查格式]
    F -->|/market/internal/feedback<br/>X-Internal-Secret| D[(maya_sawa_feedback)]
    K[Threads、Instagram 按讚數] -->|每 6 小時讀回| D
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

## 每個管道怎麼收

| 管道 | 做法 | 程式 |
|---|---|---|
| 網站 | 看完自動跳出 | 前端 `docs/FEEDBACK.md` |
| LINE | 回覆與邀請函下面的按鈕 | `services/line/invite.py` |
| Threads、Facebook、LinkedIn | 個股分析與總經貼文的最後一行連結 | `social/post_text.py` |
| Threads、Instagram | 讀回最近 14 天貼文的讚（每 6 小時） | `social/likes.py` |
| YouTube、Podcast | 說明欄、節目筆記的連結（日文集數不放） | `youtube_daily.py`、`podcast_feed.py` |
| 每日信件 | 三個連結，按一下就存 | `brief_mailer.py` |

- 連結由 `services/feedback_links.py` 產生：`https://tymultiverse.cc/feedback/<管道>/<種類>-<代號>`。
- **不為了連結刪掉分析內容**：Threads 放不下時就不放連結。
- 推廣貼文與文章貼文維持一篇一個連結，點進去看完網站會問。
- Instagram 的說明文字連結不能點，所以只讀讚。
- **Facebook 的讚目前讀不到**（2026-12-25 實測）：現有授權少一個讀取權限（`pages_read_user_content`），要重新授權才會有；皇宮會寫「讀不到」。LinkedIn 個人貼文的數字只開放給登記公司。

`feedback:reads`（`maya_sawa_social_state`）記著每個管道上次讀讚的結果，讓皇宮分得出「讀得到，還沒有讚」和「讀不到」。原因有三種：`permission`（平台沒給權限）、`token`（登入過期或沒設定）、`failed`（這一輪一篇都沒讀到）。
**已刪除的貼文**，平台的錯誤訊息也會提到 permissions（2026-12-25 Threads 實例），只跳過那一篇，不算沒有權限。

## 端點

| 方法與路徑 | 誰能用 | 說明 |
|---|---|---|
| `POST /market/internal/feedback` | 前端伺服器（`X-Internal-Secret`） | `visitor`、`channel`、`kind`、`target`，可加 `answer`、`reason`。只收固定的字，其他回 422 |
| `GET /market/admin/feedback?days=30` | 皇宮讀者 | 每個管道的出現、回答次數與最後一次時間；沒有資料的管道也列出來。`read` 是上次讀讚的結果（`ok`、讀了幾篇、讀不到的原因） |

`kind = test` 是皇宮的測試按鈕：走完整條路進資料庫，但不算進任何數字，只顯示最後一次測試的時間。

## 開發方法

1. 先寫資料規則的測試：同一列更新、換答案要清掉舊原因、上限、測試不計入、欄位清單、權限。
2. 讚不等於「有幫助」，另外算一欄，不混進回答數。
3. LINE 的代碼用 HMAC（channel secret＋內容＋使用者代號）算，存進去的東西沒有辦法倒推，也連不起兩則回饋。

4. 讀平台數字前先用正式授權唯讀試一次，不要照文件猜：Facebook 有 `pages_read_engagement` 仍被拒絕。
5. 連結要等網站的落地頁上線後才放進貼文，不然會有人點到不存在的頁面。

執行：`poetry run python -m pytest tests/api/test_feedback.py tests/line/test_line_invitation.py tests/social/test_feedback_ways.py -q`
