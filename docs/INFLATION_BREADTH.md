# 美國通膨擴散指標

2027-01-01 使用者要求「做通膨擴散指標系統」。回答一個問題：通膨是少數東西在漲，還是大多數東西都在漲？

指標＝美國個人消費（PCE）的細項裡，價格比一年前高 3% 以上的有多少。每月算一次，不經 AI，也不用 Gemini。

```mermaid
flowchart LR
  B[BEA 細項工作簿<br/>Section2All，每月一份] -->|有新檔才下載| R[read_table<br/>2.4.4U 物價、2.4.5U 支出]
  R --> T[tree、basket<br/>用縮排找出最細的項目]
  T --> C{項目加總＝PCE 總額？<br/>誤差 0.5% 內}
  C -->|否| X[整份不用，留著上個月的<br/>原因寫進來源狀態]
  C -->|是| M[measure<br/>每月佔比、分組、每一項]
  M --> P[(maya_sawa_macro_cached_series<br/>US_PCE_BREADTH_DETAIL)]
  M --> S[總經序列 US_PCE_*]
  P --> A[GET /market/dashboard/inflation-breadth] --> F[前端 /tools/inflation]
  S --> D[總經 API、AI 分析、研究 MCP]
```

## 怎麼算

| 欄位 | 意思 |
|---|---|
| `count` | 年漲 3% 以上的項目 ÷ 全部項目，每項算一票 |
| `weight` | 同樣的項目，改用花費金額加權 |
| `coreCount`、`coreWeight` | 去掉食品和能源後再算一次 |
| `faster` | 年增率比三個月前高的項目佔比，看方向用 |
| `pce`、`core`、`coreMonth` | 整體、核心年增率與核心月增率 |
| `services`、`goods`、`housing` | 核心服務（不含能源）、核心商品、居住的年增率 |

- **最細的項目**：表上沒有下一層的那幾列。底下有「Less:」的列是淨額，直接拿那一列當項目（例如保險、非營利機構）。國外旅遊例外：淨額是兩個大數字相減，所以用美國人出國的花費，外國人來美的花費不算項目。
- **3% 含剛好 3%**，用沒有四捨五入的數字比。
- 資料從 2000 年開始。BEA 每次公布都會修正過去幾個月，所以整段歷史每次重算，不保留舊版。

## 和新聞裡的 56% 為什麼會不一樣

2026 年 12 月流傳的「11 月有 56% 的項目漲 3% 以上」來自達拉斯聯準銀行截尾平均 PCE 的項目清單（177 或 178 項）。BEA 表上最細的項目比較多，而且兩邊對小項目的合併方式不同，所以數字接近，但不會相同。要比的是同一套算法自己的前後期。

## 更新

隨總經更新每 6 小時跑一次，距離上次檢查不到 11 小時就跳過。下載時帶 `If-Modified-Since`，沒有新檔時只更新檢查時間。BEA 大約每月下旬公布上個月的資料。

BEA 的檔案放在公開的下載頁（Interactive Data → File Download），不用金鑰。該網域的 robots.txt 不歡迎爬蟲，所以只抓這一個檔案，而且有新檔才抓。

## 測試

`poetry run python -m pytest tests/market/macro/test_inflation_breadth.py -q`

工作簿由測試依 BEA 的格式組出來，價格是編的，答案可以用手算。涵蓋：項目與淨額、核心、剛好 3%、分組、兩種表頭、加總不符就拒絕、沒有新檔、壞檔時留著舊資料、路由。

## 開發方法

1. 先在 BEA 的互動表看過 2.4.5U 的列名、縮排、「Less:」列與「Additional aggregates」，才寫讀取程式。開發機連不到 BEA，所以格式靠寬鬆的讀取加上加總核對來保護。
2. 加總核對是最重要的一道：項目加起來要等於 PCE 總額，核心項目加起來要等於 BEA 公布的核心支出。對不上時寧可不更新。
3. 上線後看 `/market/dashboard/macro` 的 `sources` 裡 `BEAPrices` 的 `errorCode`，就知道卡在哪一步。
4. 不寫買進、賣出。
