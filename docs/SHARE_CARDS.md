# 資料卡：網站上每一張有內容的表，都能單獨分享和發文

2026-12-25 使用者指示：像「本週爆大量」這種表，一組起來就是一篇貼文；把整個產品掃一遍，能發文的都做成模組、能分享、放進推廣名單。

一張資料卡 = 標題、一句結論、表格、資料日期、來源、由哪位 AI 研究員整理。它是**快照**：做好就不再改，分享出去的連結和貼文圖片永遠一致。

```mermaid
flowchart LR
  subgraph 公開資料
    A[產業分組、跨市場類股、強勢股清單] & B[總經序列與判讀] & C[法人、多空條件、法說會、營收、報告主張]
  end
  A & B & C --> R[share_cards.py<br/>每一種一個函式]
  R -->|6、17、21 點<br/>不夠寫就不做| D[(maya_sawa_share_card<br/>種類＋期別，不覆蓋)]
  D --> G[GET /market/share-cards]
  D --> P[post.png／preview.png<br/>card_promo.render]
  G --> W[前端 /tools/cards/種類/期別<br/>分享按鈕]
  P --> W
  D -->|18–22 點一天一張<br/>開關打開才發| K[card_promo.pick] --> O[(推廣系統 outbox)]
  O --> T[Threads、Facebook、Instagram、LinkedIn]
```

## 整個產品掃描結果（2026-12-25）

### 做成資料卡的 19 種

| 種類 | 內容 | 誰整理 | 哪天發 |
|---|---|---|---|
| `volume-week` | 本週爆大量的股票 | Maya | 週六 |
| `strong-tw` | 本週台股強勢股 | Maya | 週日（和美股輪流） |
| `strong-us` | 本週美股強勢股 | Maya | 週日（和台股輪流） |
| `institutional-week` | 三大法人五天買賣超 | Maya | 週五 |
| `market-levels` | 四個指數離均線多遠 | Maya | 週三（和下一項輪流） |
| `trend-six` | 台股多空六條件 | Maya | 週三 |
| `macro-winds` | 總經的順風與逆風 | 陳子晴 | 週一 |
| `thermometer` | 恐慌指數、融資、利差、實質利率 | 陳子晴 | 週二、週四 |
| `policy-rates` | 五個央行的利率 | 陳子晴 | 有央行調整時 |
| `us-economy` | 美國物價與就業 | 陳子晴 | 每月 |
| `exports` | 台灣與韓國出口 | 陳子晴 | 每月 |
| `cloud-capex` | 五大雲端的資本支出 | Uiobbeci | 每季 |
| `ai-financing` | NVIDIA 擔保與 CoreWeave 負債 | Uiobbeci | 每季 |
| `revenue` | 月營收年增排名 | Uiobbeci | 每月 |
| `conference` | 一家公司法說會的重點 | Uiobbeci | 有新簡報時 |
| `insiders` | 董監事加碼的公司 | Uiobbeci | 每月 |
| `market-sizes` | 題材的市場規模 | Uiobbeci | 每季 |
| `sector-pairs` | 美股對應的台股 | Uiobbeci | 每季 |
| `report-topics` | 本週研究報告在談什麼（只算數量） | Uiobbeci | 每週 |

週二、週四，以及當天沒有自己的卡時，發等最久的那一種。

### 原本就能分享、也已自動發的

個股分析、美國總經分析、個股研究圖、同業比較、每日精讀與技術文章（`/work`）、每個獨立工具（`/tools/*`）。跑步路線與影片有自己的分享按鈕。

### 不做的，和原因

| 內容 | 原因 |
|---|---|
| 持股、資產、報酬率、買賣紀錄 | 個人財務，不公開 |
| 首頁「近期公司事件」的原始清單 | 範圍含持股與本週買賣過的股票，每週發等於公開買賣。`volume-week` 改用公開的追蹤範圍 |
| 研究報告的原句、券商目標價 | 著作權；只發各產業順風與逆風的數量 |
| 會員資料、角色、日記、Palais、職缺與投遞 | 私人或限權限 |
| 創辦人的健康與跑步數字 | 個人資料；要不要自動發由創辦人決定，頁面上已能自己分享 |
| 盤中即時報價、期貨轉倉價差 | 發文時已經過時，或一般讀者用不到 |

## 規則

1. **只讀網站上本來就公開的資料**，`share_card_sources.py` 不可以碰持股、自訂清單或交易（有測試擋）。
2. 不夠寫就不做：少於三列、當天資料還沒收齊、公司還沒大多公布，就等下一輪。
3. 一期不覆蓋。盤中不做當天的卡，因為之後改不了。
4. 卡上印資料日期；月、季資料印月份或季度，不印製作日期。
5. 每個數字寫自己的時間。公司不一定每季都揭露同一項，不可把「上一次公布」寫成「前一季」（2026-12-25 用 SEC 原始資料核對 NVIDIA 擔保上限時發現）。
6. 沒有公布的月份寫「—」或「尚未公布」，不補 0。
7. 貼文文字由表格的列直接組成，不經模型，不喊單，不寫持股。
8. 中英文都要有；公司重點這種只有中文的內容要標明。

## 新增一種卡

1. 在 `tests/social/test_share_cards.py` 的 `DATA` 加一份假資料，跑測試，會紅。
2. 在 `services/share_cards.py` 寫一個函式回傳 `card(...)`，加進 `KINDS`（誰整理、哪天發、多久內還算新）。需要新資料時在 `share_card_sources.Sources` 加 `_名稱`。
3. 測試會自動檢查：兩種語言、貼文長度、圖片不超出邊界、沒資料時不做卡。
4. 用正式資料把圖畫出來看過再上線。本機沒有映像檔的字型，把 `_font` 換成 `C:/Windows/Fonts/NotoSansTC-VF.ttf`。
5. 前端不用改：清單、頁面、分享按鈕、推廣面板都讀 API。

## 位址

- `GET /market/share-cards`：清單。`GET /market/share-cards/{種類}/{期別}`：一期，`latest` 是最新。
- `GET /market/publishing/share-cards/{種類}/{期別}/post.png`（1080×1350）與 `preview.png`（1200×630）。
