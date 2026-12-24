# 每週技術探討文

每週一 09:00（台北）由 Claude 雲端排程寫一篇技術文章，發到 `/work`。指示只有一份：[`routines/weekly-tech-article.md`](../routines/weekly-tech-article.md)；撰稿規範只有一份：前端 `src/scripts/work/writingGuide.ts`（使用者 2026-10-27、10-29 指定：一篇一個技術問題，不要開發日記）。這份文件只記設定、原因與開發方法。

```mermaid
flowchart TD
  C[週一 09:00] --> D{本週已發過？}
  D -->|是| E[停止]
  D -->|否，或連不到網站| T[列三個題目打分，選一個]
  T --> N[先收集證據 notes.md]
  N --> O[三行大綱] --> W[寫 article.md]
  W --> K{check_article.mjs<br/>跑網站同一套檢查}
  K -->|NG| W
  K -->|OK| P{POST /blog/agent/weekly}
  P -->|200| V[核對公開文章]
  P -->|401 或連不到| M[回報附完整 Markdown<br/>使用者從 /work/manage 貼上]
```

## 設定

- Routine：`trig_01FtMQHUTxGJZtX6vwYHT3pY`，`CRON_TZ=Asia/Taipei 0 9 * * 1`，模型 Claude Sonnet 5.5，環境「TY Blog Weekly」，來源 repo 是 maya-sawa 與 ty-multiverse，沒有 connector。
- 寫入端點 `POST /maya-sawa/blog/agent/weekly`，body `{"markdown":"完整內容"}`：只能建立並發布 `weekly-tech-YYYY-wNN`；其他 slug 回 422，已存在回 409。不覆蓋、不更新、不刪除。key 沿用 `MARKET_AGENT_KEY_SHA256`，由環境的代理加上。
- **待使用者做一次**（在「TY Blog Weekly」環境）：
  1. 網路允許清單加入 `tymultiverse.cc`。
  2. 網路密鑰：header `X-Market-Agent-Key`、host `tymultiverse.cc`、路徑 `/maya-sawa/`、前綴留空，值和 Default 環境那組相同。
  沒設定之前，排程照樣把文章寫完，只是交 Markdown，不會自動發布。

## 2026-12-25：為什麼連三週沒有文章，改了什麼

| 日期 | 結果 | 原因 |
|---|---|---|
| 12-07、12-14 | 文章寫完，發布回 401 | 環境沒有 key |
| 12-21 | 一個字都沒寫 | 提示寫死已停用的網址，憑證過期就停止 |

另外，舊提示和網站的規範互相矛盾：它要求的標題「限制與下一步」會被 `auditArticle` 當成開發日記退回；網站必備的流程圖它完全沒提；12-14 那篇少了「敏感度與反例」也沒有被發現，因為檢查只靠模型自己說「通過」。

- 指示搬進 `routines/weekly-tech-article.md`，網址換成 `tymultiverse.cc`；連不到網站也先寫完再處理發布。
- 寫作分成選題打分、收集證據、三行大綱、撰寫、檢查、重寫。文章只能用 notes.md 裡查得到的程式碼、數字與測試名稱。
- `maya_sawa/public_scripts/check_article.mjs` 直接載入前端的 `writingGuide.ts` 執行，規範不必在兩個 repo 各寫一份。
- 模型與排程時間沒有改。

## 開發方法

1. 改撰稿規範：只改前端 `writingGuide.ts` 與 `tests/work/writingGuide.test.ts`。這裡的檢查會自動跟上。
2. 改寫作步驟：改 `routines/weekly-tech-article.md`，跑 `poetry run python -m pytest tests/automation/test_routine_prompts.py -q`。標題清單改了，就照新標題做一篇空文章，用 `check_article.mjs` 確認規範會收。
3. 本機檢查一篇文章：`node --experimental-strip-types maya_sawa/public_scripts/check_article.mjs ../ty-multiverse-frontend article.md`（Node 22.6 以上，不用安裝套件）。
4. 指示檔推上 `main` 之後，才把 routine 的提示換成「讀 routines/weekly-tech-article.md，完整照做」。
5. 向量化是另一件事：入庫成功後由後端背景處理，額度不足時文章仍算已發布，不要重複建立。
