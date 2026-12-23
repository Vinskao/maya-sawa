# 同業比較

同一個產業分組的公司放在一張表橫著比，看得出「同一個題材，根本差異在哪」（使用者 2026-12-23 指定，範例是 Lattice 對台灣後量子概念股）。

```mermaid
flowchart LR
  G[(產業分組<br/>market_industry_group)] --> T[固定表格]
  P[(股價 price_bars)] --> N[數字列<br/>系統自動填]
  F[(月營收、季報)] --> N
  N --> T
  R[排程「同業比較」每天 15:40] -->|讀 due 清單| W[AI 查來源、寫文字列與差異]
  W -->|PUT productType=peer| V{格式檢查}
  V -->|缺格、沒來源、太長| W
  V -->|通過| A[(ai_analysis<br/>保留每一版)]
  A --> T
  T --> S["/stocks 同業比較區塊"]
  T --> D[個股「研究」分頁]
```

- **表格一開始就有內容**：列是固定的，數字列不靠 AI，新分組馬上能看；AI 還沒寫的只有文字列。
- **每格標示根據**：`fact` 來源寫明、`inference` AI 推論、`unknown` 查不到。畫面上推論與查不到要看得出來。
- **更新時機**：沒寫過、滿 7 天、或成員有變（`is_due`）。
- AI 可以補分組以外的競爭對手（`companies`），不會動到分組。這些公司的股價也會自動開始收集（`comparison_instruments`）。
- 沒有財報來源的海外公司，營收與毛利率是空的，畫面寫「尚無資料」，不可以填 0。

## 檔案

| 檔案 | 內容 |
|---|---|
| `maya_sawa/services/peer_comparison.py` | 固定列、格式檢查、數字計算、待寫清單 |
| `GET /market/dashboard/peers`、`/peers/{id}` | 清單（due 在前）、單組表格 |
| `PUT /market/dashboard/analysis/{id}?productType=peer` | 寫入；沿用版本與 409 規則 |
| `routines/peer-comparison.md` | 排程指示 |
| 前端 `src/scripts/market/peerComparison.ts` | 表格畫面 |

## 開發方法

1. 先盤點現成資料：12 個分組、日線、月營收與季報都已在資料庫，所以只新增一種分析類型，不新增資料表。
2. 先寫 `tests/market/test_peer_comparison.py`：每一種不合格內容都要退回並指名哪一格，排程才改得動。
3. 新排程第一次跑完要讀執行紀錄：第一輪只寫 1 組，而且只看搜尋摘要沒打開來源，所以指示加了「寫滿 4 組」。第二輪改要求打開來源，結果雲端環境連不到公司官網，一組都沒寫；現在以站內資料與搜尋回傳的文字為準，沒明寫的標「推論」。加規則前先確認執行環境做得到。
4. 新增一列要同時改 `TEXT_ROWS`／`FIGURE_ROWS`、排程指示的格式範例；前端讀 API 給的列，不用改。

## 英文公司名（2026-12-23）

台灣公司的 `nameEn` 來自交易所公開資料的英文簡稱（`services/english_names.py`，每天更新一次；抓不到就沿用舊的，表格不受影響）。排程照抄，不自己翻：曾把聯茂（ITEQ）寫成 EMC、大量（TA LIANG）寫成 Tripod，都是別家上市公司，而且叫模型自己檢查也沒抓出來。
